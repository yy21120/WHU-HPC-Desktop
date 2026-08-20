from __future__ import annotations

import os
import posixpath
import shlex
import socket
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import paramiko

from .config import Profile


@dataclass
class CommandResult:
    command: str
    exit_status: int
    stdout: str
    stderr: str


class HPCConnection:
    def __init__(self, profile: Profile, password: str = ""):
        self.profile = profile
        self.password = password
        self.ssh: paramiko.SSHClient | None = None
        self.sftp: paramiko.SFTPClient | None = None
        self._sftp_transport: paramiko.Transport | None = None
        self._sftp_lock = threading.RLock()

    def connect_ssh(self) -> None:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=self.profile.ssh_host,
            port=int(self.profile.ssh_port),
            username=self.profile.username,
            password=self.password or None,
            key_filename=self.profile.key_path or None,
            passphrase=self.password or None,
            timeout=20,
            banner_timeout=20,
            auth_timeout=20,
            look_for_keys=True,
            allow_agent=True,
        )
        self.ssh = client

    def connect_sftp(self) -> None:
        transport = paramiko.Transport((self.profile.sftp_host, int(self.profile.sftp_port)))
        transport.banner_timeout = 20
        transport.set_keepalive(30)
        pkey = self._load_private_key() if self.profile.key_path else None
        transport.connect(username=self.profile.username, password=self.password or None, pkey=pkey)
        self._sftp_transport = transport
        self.sftp = paramiko.SFTPClient.from_transport(transport)

    def _load_private_key(self) -> paramiko.PKey | None:
        if not self.profile.key_path:
            return None
        for loader in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey, paramiko.DSSKey):
            try:
                return loader.from_private_key_file(self.profile.key_path, password=self.password or None)
            except paramiko.PasswordRequiredException:
                raise
            except Exception:
                continue
        return None

    def ensure_ssh(self) -> None:
        if self.ssh is None:
            self.connect_ssh()

    def ensure_sftp(self) -> None:
        if self.sftp is None or self._sftp_transport is None or not self._sftp_transport.is_active():
            self._close_sftp_only()
            self.connect_sftp()

    def _close_sftp_only(self) -> None:
        for obj in (self.sftp, self._sftp_transport):
            try:
                if obj is not None:
                    obj.close()
            except (OSError, socket.error):
                pass
        self.sftp = None
        self._sftp_transport = None

    def _is_recoverable_sftp_error(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return any(
            marker in text
            for marker in (
                "garbage packet received",
                "socket is closed",
                "server connection dropped",
                "channel closed",
                "connection reset",
                "eof",
            )
        )

    def _sftp_operation(self, fn):
        last_error: Exception | None = None
        for attempt in range(2):
            with self._sftp_lock:
                try:
                    self.ensure_sftp()
                    return fn()
                except Exception as exc:
                    last_error = exc
                    if attempt == 0 and self._is_recoverable_sftp_error(exc):
                        self._close_sftp_only()
                        continue
                    if self._is_recoverable_sftp_error(exc):
                        break
                    raise
        raise RuntimeError(
            "SFTP 通道异常，已自动重连但仍失败。请检查 SFTP 主机/端口是否填写为 SSH/SFTP 端口，"
            "并避免在传输过程中使用同一个连接并发操作。原始错误: "
            f"{last_error}"
        ) from last_error

    def run(self, command: str, timeout: int | None = None) -> CommandResult:
        self.ensure_ssh()
        assert self.ssh is not None
        stdin, stdout, stderr = self.ssh.exec_command(command, timeout=timeout)
        exit_status = stdout.channel.recv_exit_status()
        return CommandResult(
            command=command,
            exit_status=exit_status,
            stdout=stdout.read().decode("utf-8", errors="replace"),
            stderr=stderr.read().decode("utf-8", errors="replace"),
        )

    def listdir(self, remote_path: str) -> list[dict[str, str | int]]:
        def work():
            assert self.sftp is not None
            expanded = self.expand_remote(remote_path)
            rows = []
            if expanded != "/":
                parent = posixpath.dirname(expanded.rstrip("/")) or "/"
                rows.append({"name": "..", "size": 0, "mode": "d", "mtime": 0, "path": parent})
            for item in self.sftp.listdir_attr(expanded):
                is_dir = stat.S_ISDIR(item.st_mode)
                rows.append(
                    {
                        "name": item.filename,
                        "size": int(item.st_size),
                        "mode": "d" if is_dir else "-",
                        "mtime": int(item.st_mtime),
                        "path": posixpath.join(expanded, item.filename),
                    }
                )
            return sorted(rows, key=lambda row: (row["mode"] != "d", str(row["name"]).lower()))

        return self._sftp_operation(work)

    def upload(self, local_path: str, remote_dir: str, callback: Callable[[int, int], None] | None = None) -> str:
        def work():
            assert self.sftp is not None
            local = Path(local_path)
            remote = posixpath.join(self.expand_remote(remote_dir), local.name)
            self.sftp.put(str(local), remote, callback=callback)
            return remote

        return self._sftp_operation(work)

    def upload_to(self, local_path: str, remote_path: str, callback: Callable[[int, int], None] | None = None) -> str:
        def work():
            assert self.sftp is not None
            remote = self.expand_remote(remote_path)
            self._makedirs_locked(posixpath.dirname(remote))
            self.sftp.put(str(local_path), remote, callback=callback)
            return remote

        return self._sftp_operation(work)

    def upload_dir(
        self,
        local_dir: str,
        remote_dir: str,
        callback_factory: Callable[[str], Callable[[int, int], None]] | None = None,
    ) -> int:
        def work():
            assert self.sftp is not None
            root = Path(local_dir)
            remote_root = posixpath.join(self.expand_remote(remote_dir), root.name)
            count = 0
            for path in root.rglob("*"):
                rel = path.relative_to(root).as_posix()
                target = posixpath.join(remote_root, rel)
                if path.is_dir():
                    self._makedirs_locked(target)
                else:
                    self._makedirs_locked(posixpath.dirname(target))
                    callback = callback_factory(path.name) if callback_factory else None
                    self.sftp.put(str(path), target, callback=callback)
                    count += 1
            return count

        return self._sftp_operation(work)

    def download(
        self,
        remote_path: str,
        local_dir: str,
        callback: Callable[[int, int], None] | None = None,
        callback_factory: Callable[[str], Callable[[int, int], None]] | None = None,
    ) -> str:
        def work():
            assert self.sftp is not None
            remote = self.expand_remote(remote_path)
            local = Path(local_dir) / posixpath.basename(remote)
            if self._is_dir_locked(remote):
                return self._download_dir_locked(remote, str(local), callback_factory=callback_factory)
            local.parent.mkdir(parents=True, exist_ok=True)
            self.sftp.get(remote, str(local), callback=callback)
            return str(local)

        return self._sftp_operation(work)

    def download_dir(
        self,
        remote_dir: str,
        local_dir: str,
        callback_factory: Callable[[str], Callable[[int, int], None]] | None = None,
    ) -> str:
        return self._sftp_operation(lambda: self._download_dir_locked(self.expand_remote(remote_dir), local_dir, callback_factory=callback_factory))

    def _download_dir_locked(
        self,
        remote_dir: str,
        local_dir: str,
        callback_factory: Callable[[str], Callable[[int, int], None]] | None = None,
    ) -> str:
        assert self.sftp is not None
        local_root = Path(local_dir)
        local_root.mkdir(parents=True, exist_ok=True)
        for item in self.sftp.listdir_attr(remote_dir):
            remote_child = posixpath.join(remote_dir, item.filename)
            local_child = local_root / item.filename
            if stat.S_ISDIR(item.st_mode):
                self._download_dir_locked(remote_child, str(local_child), callback_factory=callback_factory)
            else:
                local_child.parent.mkdir(parents=True, exist_ok=True)
                callback = callback_factory(item.filename) if callback_factory else None
                self.sftp.get(remote_child, str(local_child), callback=callback)
        return str(local_root)

    def sync_local_to_remote(
        self,
        local_dir: str,
        remote_dir: str,
        callback_factory: Callable[[str], Callable[[int, int], None]] | None = None,
    ) -> int:
        def work():
            assert self.sftp is not None
            root = Path(local_dir)
            count = 0
            for path in root.rglob("*"):
                rel = path.relative_to(root).as_posix()
                target = posixpath.join(self.expand_remote(remote_dir), rel)
                if path.is_dir():
                    self._makedirs_locked(target)
                    continue
                if self._needs_upload_locked(path, target):
                    self._makedirs_locked(posixpath.dirname(target))
                    callback = callback_factory(path.name) if callback_factory else None
                    self.sftp.put(str(path), target, callback=callback)
                    count += 1
            return count

        return self._sftp_operation(work)

    def sync_remote_to_local(
        self,
        remote_dir: str,
        local_dir: str,
        callback_factory: Callable[[str], Callable[[int, int], None]] | None = None,
    ) -> int:
        return self._sftp_operation(lambda: self._sync_remote_tree_locked(self.expand_remote(remote_dir), Path(local_dir), callback_factory=callback_factory))

    def _sync_remote_tree_locked(
        self,
        remote_dir: str,
        local_dir: Path,
        callback_factory: Callable[[str], Callable[[int, int], None]] | None = None,
    ) -> int:
        assert self.sftp is not None
        local_dir.mkdir(parents=True, exist_ok=True)
        count = 0
        for item in self.sftp.listdir_attr(remote_dir):
            remote_child = posixpath.join(remote_dir, item.filename)
            local_child = local_dir / item.filename
            if stat.S_ISDIR(item.st_mode):
                count += self._sync_remote_tree_locked(remote_child, local_child, callback_factory=callback_factory)
            elif not local_child.exists() or local_child.stat().st_size != item.st_size:
                local_child.parent.mkdir(parents=True, exist_ok=True)
                callback = callback_factory(item.filename) if callback_factory else None
                self.sftp.get(remote_child, str(local_child), callback=callback)
                count += 1
        return count

    def _needs_upload(self, local: Path, remote: str) -> bool:
        return self._sftp_operation(lambda: self._needs_upload_locked(local, remote))

    def _needs_upload_locked(self, local: Path, remote: str) -> bool:
        assert self.sftp is not None
        try:
            info = self.sftp.stat(remote)
            return int(info.st_size) != local.stat().st_size
        except OSError:
            return True

    def is_dir(self, remote_path: str) -> bool:
        return self._sftp_operation(lambda: self._is_dir_locked(self.expand_remote(remote_path)))

    def _is_dir_locked(self, remote_path: str) -> bool:
        assert self.sftp is not None
        return stat.S_ISDIR(self.sftp.stat(remote_path).st_mode)

    def makedirs(self, remote_path: str) -> None:
        self._sftp_operation(lambda: self._makedirs_locked(remote_path))

    def _makedirs_locked(self, remote_path: str) -> None:
        assert self.sftp is not None
        expanded = self.expand_remote(remote_path)
        parts = [part for part in expanded.split("/") if part]
        current = "/" if expanded.startswith("/") else ""
        for part in parts:
            current = posixpath.join(current, part)
            try:
                self.sftp.stat(current)
            except OSError:
                self.sftp.mkdir(current)

    def mkdir(self, remote_path: str) -> None:
        self.makedirs(remote_path)

    def remove(self, remote_path: str) -> None:
        def work():
            assert self.sftp is not None
            remote = self.expand_remote(remote_path)
            if self._is_dir_locked(remote):
                self._remove_dir_locked(remote)
            else:
                self.sftp.remove(remote)

        self._sftp_operation(work)

    def _remove_dir_locked(self, remote_dir: str) -> None:
        assert self.sftp is not None
        for item in self.sftp.listdir_attr(remote_dir):
            child = posixpath.join(remote_dir, item.filename)
            if stat.S_ISDIR(item.st_mode):
                self._remove_dir_locked(child)
            else:
                self.sftp.remove(child)
        self.sftp.rmdir(remote_dir)

    def move(self, source: str, destination: str) -> str:
        def work():
            assert self.sftp is not None
            src = self.expand_remote(source)
            dst = self.expand_remote(destination)
            self._makedirs_locked(posixpath.dirname(dst))
            self.sftp.rename(src, dst)
            return dst

        return self._sftp_operation(work)

    def copy(self, source: str, destination: str) -> CommandResult:
        src = self.expand_remote(source)
        dst = self.expand_remote(destination)
        return self.run(f"mkdir -p {self.quote(posixpath.dirname(dst))}; cp -a {self.quote(src)} {self.quote(dst)}")

    def write_remote_file(self, remote_path: str, content: str) -> str:
        def work():
            assert self.sftp is not None
            target = self.expand_remote(remote_path)
            self._makedirs_locked(posixpath.dirname(target))
            with self.sftp.file(target, "w") as handle:
                handle.write(content.encode("utf-8"))
            return target

        return self._sftp_operation(work)

    def read_text(self, remote_path: str, limit_bytes: int = 200_000) -> str:
        def work():
            assert self.sftp is not None
            remote = self.expand_remote(remote_path)
            with self.sftp.file(remote, "rb") as handle:
                data = handle.read(limit_bytes)
            return data.decode("utf-8", errors="replace")

        return self._sftp_operation(work)

    def shell_session(self):
        self.ensure_ssh()
        assert self.ssh is not None
        channel = self.ssh.invoke_shell(term="xterm", width=120, height=32)
        channel.settimeout(0.0)
        time.sleep(0.2)
        return channel

    def submit_job(self, remote_script_path: str) -> CommandResult:
        return self.run(f"sbatch {self.quote(remote_script_path)}")

    def submit_job_with_diagnostics(self, remote_script_path: str) -> CommandResult:
        script = self.expand_remote(remote_script_path)
        script_dir = posixpath.dirname(script)
        script_name = posixpath.basename(script)
        command = (
            f"dos2unix {self.quote(script)} >/dev/null 2>&1 || "
            f"sed -i 's/\\r$//' {self.quote(script)}; "
            f"mkdir -p {self.quote(script_dir + '/logs')}; "
            f"cd {self.quote(script_dir)} && "
            f"sbatch {self.quote(script_name)}"
        )
        return self.run(command)

    def squeue(self) -> CommandResult:
        user = self.profile.username
        fmt = "%.18i %.9P %.40j %.8u %.2t %.10M %.6D %R"
        return self.run(f"squeue -u {self.quote(user)} -o {self.quote(fmt)}")

    def sacct_recent(self) -> CommandResult:
        fmt = "JobID,JobName,State,Elapsed,ExitCode,Submit,Start,End"
        return self.run(f"sacct -u {self.quote(self.profile.username)} --format={fmt} -S now-7days")

    def sacct_job(self, job_id: str) -> CommandResult:
        fmt = "JobID,JobName,Partition,State,Elapsed,ExitCode,ReqCPUS,ReqMem,NodeList"
        return self.run(f"sacct -j {self.quote(job_id)} --format={fmt}")

    def cancel_jobs(self, job_ids: list[str]) -> CommandResult:
        ids = " ".join(self.quote(job_id) for job_id in job_ids if job_id)
        return self.run(f"scancel {ids}")

    def job_diagnostics(self, job_id: str, remote_workdir: str) -> CommandResult:
        scratch_logs = posixpath.join(self.expand_remote(remote_workdir), "logs")
        home_logs = posixpath.join(self.expand_remote("~"), "logs")
        jid = shlex.quote(job_id)
        log_pattern = self.quote(f"*{job_id}*")
        command = (
            f"echo '=== sacct ==='; "
            f"sacct -j {jid} --format=JobID,JobName,Partition,State,Elapsed,ExitCode,Submit,Start,End,NodeList; "
            f"echo; echo '=== submit/current dirs ==='; "
            f"echo 'remote_workdir={self.expand_remote(remote_workdir)}'; echo 'home={self.expand_remote('~')}'; "
            f"echo; echo '=== logs ==='; "
            f"find {self.quote(scratch_logs)} {self.quote(home_logs)} -maxdepth 1 -type f -name {log_pattern} -print 2>/dev/null; "
            f"echo; echo '=== log tail ==='; "
            f"for f in $(find {self.quote(scratch_logs)} {self.quote(home_logs)} -maxdepth 1 -type f -name {log_pattern} 2>/dev/null); do "
            f"echo '---' $f; tail -80 \"$f\"; done"
        )
        return self.run(command)

    def sinfo(self) -> CommandResult:
        fmt = "%20P %8a %10l %6D %6t %N"
        return self.run(f"sinfo -o {self.quote(fmt)}")

    def expand_remote(self, path: str) -> str:
        if path.startswith("~/"):
            return posixpath.join(f"/home/{self.profile.username}", path[2:])
        if path == "~":
            return f"/home/{self.profile.username}"
        return path

    @staticmethod
    def quote(value: str) -> str:
        return "'" + value.replace("'", "'\"'\"'") + "'"

    def close(self) -> None:
        self._close_sftp_only()
        for obj in (self.ssh,):
            try:
                if obj is not None:
                    obj.close()
            except (OSError, socket.error):
                pass
        self.ssh = None
