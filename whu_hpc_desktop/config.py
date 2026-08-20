from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


APP_DIR = Path.home() / ".whu_hpc_desktop"
CONFIG_FILE = APP_DIR / "profiles.json"
SERVICE_NAME = "WHU_HPC_Desktop"


@dataclass
class Profile:
    name: str = "WHU-HPC"
    username: str = ""
    ssh_host: str = "hpc.whu.edu.cn"
    ssh_port: int = 22
    sftp_host: str = "hpc.whu.edu.cn"
    sftp_port: int = 22
    remote_workdir: str = "~/work"
    local_workdir: str = ""
    xshell_path: str = ""
    xftp_path: str = ""
    auth_mode: str = "password"
    key_path: str = ""
    log_keywords: str = "ERROR,FAILED,Traceback,Exception,Segmentation fault"
    auto_load_secret: bool = True

    @property
    def credential_account(self) -> str:
        return f"{self.name}:{self.username}"


def load_profiles() -> list[Profile]:
    if not CONFIG_FILE.exists():
        return [Profile()]
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        profiles = []
        for item in raw.get("profiles", []):
            known = {field.name for field in Profile.__dataclass_fields__.values()}
            filtered = {key: value for key, value in item.items() if key in known}
            profiles.append(Profile(**filtered))
        return profiles or [Profile()]
    except (json.JSONDecodeError, TypeError):
        return [Profile()]


def save_profiles(profiles: list[Profile]) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    data = {"profiles": [asdict(profile) for profile in profiles]}
    CONFIG_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
