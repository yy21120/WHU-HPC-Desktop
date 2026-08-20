from __future__ import annotations

import os
import posixpath
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path


def _bootstrap_tcl_paths() -> None:
    if getattr(sys, "frozen", False):
        bundle_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        if str(bundle_dir) not in sys.path:
            sys.path.insert(0, str(bundle_dir))
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(bundle_dir))
    if os.environ.get("TCL_LIBRARY") and os.environ.get("TK_LIBRARY"):
        return
    roots = [Path(sys.prefix), Path(sys.base_prefix)]
    if getattr(sys, "frozen", False):
        roots.extend([Path(sys.executable).resolve().parent, Path(getattr(sys, "_MEIPASS", ""))])
    for root in roots:
        tcl_root = root / "tcl"
        tcl_init = tcl_root / "tcl8.6" / "init.tcl"
        tk_init = tcl_root / "tk8.6" / "tk.tcl"
        if tcl_init.exists() and tk_init.exists():
            os.environ.setdefault("TCL_LIBRARY", str(tcl_init.parent))
            os.environ.setdefault("TK_LIBRARY", str(tk_init.parent))
            return


_bootstrap_tcl_paths()

from tkinter import BOTH, END, LEFT, RIGHT, X, filedialog, messagebox, simpledialog, ttk
import tkinter as tk
import tkinter.font as tkfont

try:
    import keyring
except Exception:
    keyring = None

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    BaseTk = TkinterDnD.Tk
except Exception:
    DND_FILES = None
    BaseTk = tk.Tk

from .config import APP_DIR, SERVICE_NAME, Profile, load_profiles, save_profiles
from .hpc_client import CommandResult, HPCConnection


SUCCESS_STATES = {"COMPLETED"}
FAILED_STATES = {"FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "PREEMPTED", "BOOT_FAIL", "DEADLINE"}
DONE_STATES = SUCCESS_STATES | FAILED_STATES


class TransferCancelled(Exception):
    pass


@dataclass
class TransferTask:
    task_id: str
    kind: str
    label: str
    source: str
    destination: str
    status: str = "等待"
    progress: float = 0.0
    speed: str = ""
    pause_event: threading.Event = field(default_factory=threading.Event)
    cancel_event: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.pause_event.set()


@dataclass
class BatchTerminalSession:
    session_id: str
    index: int
    name: str
    profile_name: str
    frame: object
    text_widget: object
    channel: object | None = None
    running: bool = False
    pending_commands: list[str] = field(default_factory=list)


@dataclass
class InteractiveShellSession:
    profile_name: str
    channel: object | None = None
    running: bool = False
    buffer: list[str] = field(default_factory=list)


class LoginDialog(tk.Toplevel):
    def __init__(self, app: "App") -> None:
        super().__init__(app)
        self.app = app
        self.title("登录 WHU HPC")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.profile_choice = tk.StringVar(value=app.active_profile.name)
        self.profile_name = tk.StringVar()
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.auth_mode = tk.StringVar(value="password")
        self.ssh_host = tk.StringVar()
        self.ssh_port = tk.IntVar(value=22)
        self.sftp_host = tk.StringVar()
        self.sftp_port = tk.IntVar(value=22)
        self.remote_workdir = tk.StringVar(value="~/work")
        self.local_workdir = tk.StringVar()
        self.key_path = tk.StringVar()
        self.log_keywords = tk.StringVar(value="ERROR,FAILED,Traceback,Exception")
        self.xshell_path = tk.StringVar()
        self.xftp_path = tk.StringVar()
        self.remember_password = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="请选择账户并登录。")

        body = ttk.Frame(self, padding=18)
        body.pack(fill=BOTH, expand=True)
        ttk.Label(body, text="账户").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        self.profile_combo = ttk.Combobox(body, textvariable=self.profile_choice, values=app._profile_names(), width=34, state="readonly")
        self.profile_combo.grid(row=0, column=1, columnspan=2, sticky="ew", padx=4, pady=4)
        self.profile_combo.bind("<<ComboboxSelected>>", lambda event: self._load_selected_profile())
        ttk.Button(body, text="保存修改", command=self._save_profile).grid(row=0, column=3, sticky="ew", padx=4, pady=4)
        ttk.Button(body, text="新建", command=self._new_profile).grid(row=0, column=4, sticky="ew", padx=4, pady=4)

        fields = [
            ("配置名", self.profile_name, 1, 0),
            ("用户名", self.username, 1, 2),
            ("SSH 主机", self.ssh_host, 2, 0),
            ("SSH 端口", self.ssh_port, 2, 2),
            ("SFTP 主机", self.sftp_host, 3, 0),
            ("SFTP 端口", self.sftp_port, 3, 2),
            ("远程目录", self.remote_workdir, 4, 0),
            ("本地目录", self.local_workdir, 4, 2),
            ("SSH 私钥", self.key_path, 5, 0),
            ("日志关键词", self.log_keywords, 5, 2),
            ("Xshell 路径", self.xshell_path, 6, 0),
            ("Xftp 路径", self.xftp_path, 6, 2),
        ]
        for label, var, row, col in fields:
            ttk.Label(body, text=label).grid(row=row, column=col, sticky="w", padx=4, pady=4)
            ttk.Entry(body, textvariable=var, width=26).grid(row=row, column=col + 1, sticky="ew", padx=4, pady=4)

        ttk.Label(body, text="认证方式").grid(row=7, column=0, sticky="w", padx=4, pady=4)
        ttk.Combobox(body, textvariable=self.auth_mode, values=("password", "key", "key+password"), width=23, state="readonly").grid(row=7, column=1, sticky="ew", padx=4, pady=4)
        ttk.Button(body, text="选择私钥", command=self._pick_key).grid(row=7, column=3, sticky="ew", padx=4, pady=4)

        ttk.Label(body, text="密码/私钥口令").grid(row=8, column=0, sticky="w", padx=4, pady=4)
        password_entry = ttk.Entry(body, textvariable=self.password, show="*", width=26)
        password_entry.grid(row=8, column=1, sticky="ew", padx=4, pady=4)
        ttk.Checkbutton(body, text="保存密码", variable=self.remember_password).grid(row=8, column=2, sticky="w", padx=4, pady=4)
        ttk.Button(body, text="读取已保存密码", command=self._load_secret).grid(row=8, column=3, sticky="ew", padx=4, pady=4)

        ttk.Label(body, textvariable=self.status).grid(row=9, column=0, columnspan=5, sticky="w", padx=4, pady=(10, 4))
        buttons = ttk.Frame(body)
        buttons.grid(row=10, column=0, columnspan=5, sticky="e", pady=(8, 0))
        ttk.Button(buttons, text="取消", command=self._cancel).pack(side=RIGHT, padx=4)
        ttk.Button(buttons, text="登录并打开主界面", command=self._login).pack(side=RIGHT, padx=4)
        ttk.Button(buttons, text="删除账户", command=self._delete_profile).pack(side=RIGHT, padx=4)

        for idx in (1, 3):
            body.columnconfigure(idx, weight=1)
        self._load_profile(app.active_profile)
        password_entry.focus_set()
        self.update_idletasks()
        x = app.winfo_screenwidth() // 2 - self.winfo_width() // 2
        y = app.winfo_screenheight() // 2 - self.winfo_height() // 2
        self.geometry(f"+{x}+{y}")
        self.deiconify()
        self.lift()
        self.focus_set()

    def _load_selected_profile(self) -> None:
        for profile in self.app.profiles:
            if profile.name == self.profile_choice.get():
                self._load_profile(profile)
                return

    def _load_profile(self, profile: Profile) -> None:
        self.profile_name.set(profile.name)
        self.username.set(profile.username)
        self.ssh_host.set(profile.ssh_host)
        self.ssh_port.set(profile.ssh_port)
        self.sftp_host.set(profile.sftp_host)
        self.sftp_port.set(profile.sftp_port)
        self.remote_workdir.set(profile.remote_workdir)
        self.local_workdir.set(profile.local_workdir)
        self.auth_mode.set(profile.auth_mode)
        self.key_path.set(profile.key_path)
        self.log_keywords.set(profile.log_keywords)
        self.xshell_path.set(profile.xshell_path)
        self.xftp_path.set(profile.xftp_path)
        self.profile_choice.set(profile.name)
        self.password.set("")
        if profile.auto_load_secret:
            self._load_secret(silent=True)

    def _new_profile(self) -> None:
        self._load_profile(Profile(name=f"WHU-HPC-{len(self.app.profiles) + 1}"))

    def _save_profile(self) -> None:
        old_name = self.profile_choice.get().strip()
        profile = self._profile_from_form()
        if old_name in self.app.connections and old_name != profile.name:
            messagebox.showwarning("账户正在连接", "该账户当前已连接，不能直接改名。请先断开该账户，或使用新配置名另存。", parent=self)
            return
        self.app.save_profile_object(profile, old_name=old_name, password=self.password.get(), remember_secret=self.remember_password.get())
        self.profile_choice.set(profile.name)
        self.profile_combo.configure(values=self.app._profile_names())
        self.status.set("账户配置已保存。")

    def _delete_profile(self) -> None:
        if self.app.delete_profile_by_name(self.profile_choice.get(), parent=self):
            self.profile_combo.configure(values=self.app._profile_names())
            self._load_profile(self.app.active_profile)
            self.status.set("账户配置已删除。")

    def _profile_from_form(self) -> Profile:
        return Profile(
            name=self.profile_name.get().strip() or "WHU-HPC",
            username=self.username.get().strip(),
            ssh_host=self.ssh_host.get().strip(),
            ssh_port=int(self.ssh_port.get()),
            sftp_host=self.sftp_host.get().strip(),
            sftp_port=int(self.sftp_port.get()),
            remote_workdir=self.remote_workdir.get().strip() or "~/work",
            local_workdir=self.local_workdir.get().strip(),
            auth_mode=self.auth_mode.get(),
            key_path=self.key_path.get().strip(),
            log_keywords=self.log_keywords.get().strip(),
            xshell_path=self.xshell_path.get().strip(),
            xftp_path=self.xftp_path.get().strip(),
            auto_load_secret=True,
        )

    def _load_secret(self, silent: bool = False) -> None:
        profile = self._profile_from_form()
        if keyring is None:
            if not silent:
                messagebox.showerror("凭据管理器", "请先安装 keyring: pip install keyring", parent=self)
            return
        secret = keyring.get_password(SERVICE_NAME, profile.credential_account)
        if secret:
            self.password.set(secret)
            if not silent:
                self.status.set("已读取保存的密码。")
        elif not silent:
            self.status.set("当前账户没有保存过密码。")

    def _pick_key(self) -> None:
        path = filedialog.askopenfilename(title="选择 SSH 私钥文件", parent=self)
        if path:
            self.key_path.set(path)

    def _login(self) -> None:
        profile = self._profile_from_form()
        self.status.set("正在连接 SSH/SFTP，请稍候...")
        self.app.login_with_profile(profile, self.password.get(), self.remember_password.get())

    def _cancel(self) -> None:
        if not self.app.connections and self.app.login_pending:
            self.app.destroy()
        else:
            self.destroy()


class App(BaseTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("武大超算桌面控制器")
        self.geometry("1380x880")
        self.minsize(1180, 760)

        self.profiles = load_profiles()
        self.active_profile = self.profiles[0]
        self.connection: HPCConnection | None = None
        self.connections: dict[str, HPCConnection] = {}
        self.connection_passwords: dict[str, str] = {}
        self.active_connection_name = tk.StringVar()
        self.status_text = tk.StringVar(value="未登录")
        self.login_pending = True
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.monitoring = False
        self.tracked_jobs: set[str] = set()
        self.finished_jobs: set[str] = set()
        self.job_chain: dict[str, str] = {}
        self.shell_channel = None
        self.shell_running = False
        self.shell_profile_name: str | None = None
        self.shell_sessions: dict[str, InteractiveShellSession] = {}
        self.batch_terminals: dict[str, BatchTerminalSession] = {}
        self.batch_terminal_by_index: dict[tuple[str, int], str] = {}
        self.batch_terminal_counter = 0
        self.batch_close_hover_session_id: str | None = None
        self.batch_close_pressed_tab: int | None = None
        self.batch_close_tooltip: tk.Toplevel | None = None
        self.batch_close_style_ready = False
        self.batch_close_images: dict[str, tk.PhotoImage] = {}
        self.dashboard_last_stdout = ""
        self.remote_clipboard_paths: list[str] = []
        self.remote_selection_anchor: str | None = None
        self.remote_sort_column: str | None = None
        self.remote_sort_reverse = False
        self.transfer_tasks: dict[str, TransferTask] = {}
        self.transfer_task_counter = 0

        self.script_dir = Path(__file__).resolve().parents[1] / "job_scripts"
        self.selected_template_path: Path | None = None

        self._configure_style()
        self._build_ui()
        self._load_profile_to_form(self.active_profile)
        self.after(250, self._drain_events)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._hide_main_for_login()
        self.after(80, self.show_login_dialog)

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=("Microsoft YaHei UI", 9))
        style.configure("TButton", padding=(10, 5))
        style.configure("TEntry", padding=(4, 3))
        style.configure("TCombobox", padding=(4, 3))
        style.configure("TLabelframe", padding=8)
        style.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("TNotebook.Tab", padding=(14, 6))
        self._configure_batch_close_tab_style(style)

    def _configure_batch_close_tab_style(self, style: ttk.Style) -> None:
        self.batch_close_images = {
            "normal": self._make_batch_close_image(None, "#555555"),
            "active": self._make_batch_close_image("#f5f5f5", "#222222", border="#9a9a9a"),
            "pressed": self._make_batch_close_image("#d8d8d8", "#111111", border="#777777", offset=1),
        }
        try:
            style.element_create(
                "BatchClose.close",
                "image",
                self.batch_close_images["normal"],
                ("pressed", self.batch_close_images["pressed"]),
                ("active", self.batch_close_images["active"]),
                sticky="",
            )
            close_element = "BatchClose.close"
        except tk.TclError:
            close_element = "close"
        try:
            tab_layout = self._add_close_to_tab_layout(style.layout("TNotebook.Tab"), close_element)
            style.layout("BatchClose.TNotebook.Tab", tab_layout)
            style.configure("BatchClose.TNotebook.Tab", padding=(14, 6))
            self.batch_close_style_ready = True
        except tk.TclError:
            self.batch_close_style_ready = False

    def _make_batch_close_image(
        self,
        background: str | None,
        foreground: str,
        border: str | None = None,
        offset: int = 0,
    ) -> tk.PhotoImage:
        image = tk.PhotoImage(width=14, height=14)
        if background:
            image.put(background, to=(0, 0, 14, 14))
        if border:
            image.put(border, to=(0, 0, 14, 1))
            image.put(border, to=(0, 13, 14, 14))
            image.put(border, to=(0, 0, 1, 14))
            image.put(border, to=(13, 0, 14, 14))
        for step in range(5):
            x1 = 4 + step + offset
            y1 = 4 + step + offset
            x2 = 9 - step + offset
            y2 = 4 + step + offset
            for x, y in ((x1, y1), (x1 + 1, y1), (x2, y2), (x2 + 1, y2)):
                if 0 <= x < 14 and 0 <= y < 14:
                    image.put(foreground, to=(x, y, x + 1, y + 1))
        return image

    def _add_close_to_tab_layout(self, layout: list[tuple[str, dict]], close_element: str) -> list[tuple[str, dict]]:
        updated: list[tuple[str, dict]] = []
        for element, options in layout:
            new_options = dict(options)
            children = new_options.get("children")
            if children:
                new_options["children"] = self._add_close_to_tab_layout(children, close_element)
            if element.endswith(".label"):
                new_options["side"] = "left"
                updated.append((element, new_options))
                updated.append((close_element, {"side": "left", "sticky": ""}))
            else:
                updated.append((element, new_options))
        return updated

    def _hide_main_for_login(self) -> None:
        try:
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        self.overrideredirect(False)
        self.withdraw()

    def _show_main_after_login(self) -> None:
        self.login_pending = False
        self.overrideredirect(False)
        try:
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        self.geometry("1380x880")
        self.deiconify()
        self.lift()

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=10)
        root.pack(fill=BOTH, expand=True)
        self._build_connection_panel(root)

        panes = ttk.PanedWindow(root, orient=tk.HORIZONTAL)
        panes.pack(fill=BOTH, expand=True, pady=(10, 0))
        left = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left, weight=2)
        panes.add(right, weight=3)
        self._build_left_tabs(left)
        self._build_right_tabs(right)

    def _build_connection_panel(self, parent: ttk.Frame) -> None:
        self.profile_name = tk.StringVar()
        self.profile_choice = tk.StringVar(value=self.active_profile.name)
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.auth_mode = tk.StringVar(value="password")
        self.key_path = tk.StringVar()
        self.ssh_host = tk.StringVar()
        self.ssh_port = tk.IntVar(value=22)
        self.sftp_host = tk.StringVar()
        self.sftp_port = tk.IntVar(value=22)
        self.remote_workdir = tk.StringVar(value="~/work")
        self.local_workdir = tk.StringVar()
        self.xshell_path = tk.StringVar()
        self.xftp_path = tk.StringVar()
        self.log_keywords = tk.StringVar(value="ERROR,FAILED,Traceback,Exception")
        self.auto_load_secret = tk.BooleanVar(value=True)

        buttons = ttk.Frame(parent)
        buttons.pack(fill=X)
        self.profile_combo = ttk.Combobox(buttons, textvariable=self.profile_choice, values=self._profile_names(), width=22, state="readonly")
        self.profile_combo.pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="载入配置", command=self.load_selected_profile).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="新建配置", command=self.new_profile).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="保存配置", command=self.save_profile).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="删除配置", command=self.delete_selected_profile).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="连接/添加账户", command=self.connect).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="编辑/登录", command=self.show_login_dialog).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="Xshell8", command=lambda: self.launch_external(self.xshell_path.get())).pack(side=RIGHT, padx=3)
        ttk.Button(buttons, text="Xftp8", command=lambda: self.launch_external(self.xftp_path.get())).pack(side=RIGHT, padx=3)

        connection_bar = ttk.Frame(parent)
        connection_bar.pack(fill=X, pady=(4, 0))
        ttk.Label(connection_bar, text="当前连接").pack(side=LEFT, padx=(2, 4))
        self.connection_combo = ttk.Combobox(connection_bar, textvariable=self.active_connection_name, values=[], width=28, state="readonly")
        self.connection_combo.pack(side=LEFT, padx=3)
        self.connection_combo.bind("<<ComboboxSelected>>", lambda event: self.switch_connection())
        ttk.Button(connection_bar, text="切换", command=self.switch_connection).pack(side=LEFT, padx=3)
        ttk.Button(connection_bar, text="断开当前", command=self.disconnect_current).pack(side=LEFT, padx=3)
        ttk.Label(connection_bar, textvariable=self.status_text).pack(side=RIGHT, padx=6)

    def _build_left_tabs(self, parent: ttk.Frame) -> None:
        tabs = ttk.Notebook(parent)
        tabs.pack(fill=BOTH, expand=True)
        files = ttk.Frame(tabs, padding=8)
        scripts = ttk.Frame(tabs, padding=8)
        tabs.add(files, text="文件管理")
        tabs.add(scripts, text="作业脚本")
        self._build_files_tab(files)
        self._build_scripts_tab(scripts)

    def _build_files_tab(self, parent: ttk.Frame) -> None:
        parent.rowconfigure(1, weight=1)
        parent.columnconfigure(0, weight=1)
        self.file_icons = self._build_file_icons()
        nav = ttk.Frame(parent)
        nav.grid(row=0, column=0, sticky="ew")
        nav.columnconfigure(0, weight=1)
        self.remote_path_entry = ttk.Entry(nav, textvariable=self.remote_workdir)
        self.remote_path_entry.grid(row=0, column=0, sticky="ew")
        self.remote_path_entry.bind("<Return>", lambda event: self.refresh_remote_files())
        ttk.Button(nav, text="跳转/刷新", command=self.refresh_remote_files).grid(row=0, column=1, padx=4)
        ttk.Button(nav, text="新建目录", command=self.mkdir_remote).grid(row=0, column=2, padx=2)

        tree_frame = ttk.Frame(parent)
        tree_frame.grid(row=1, column=0, sticky="nsew", pady=6)
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        columns = ("name", "mode", "size", "mtime", "path", "raw_size", "raw_mtime")
        visible_columns = ("name", "mode", "size", "mtime", "path")
        self.remote_tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            displaycolumns=visible_columns,
            show="tree headings",
            height=12,
            selectmode="extended",
        )
        self.remote_tree.heading("#0", text="图标")
        self.remote_tree.column("#0", width=46, minwidth=42, anchor="center", stretch=False)
        for key, label, width in [
            ("name", "名称", 180),
            ("mode", "类型", 72),
            ("size", "大小", 86),
            ("mtime", "修改日期", 148),
            ("path", "远程路径", 360),
        ]:
            if key in {"name", "mode", "size", "mtime"}:
                self.remote_tree.heading(key, text=label, command=lambda col=key: self.sort_remote_tree(col))
            else:
                self.remote_tree.heading(key, text=label)
            self.remote_tree.column(key, width=width, minwidth=40, anchor="w", stretch=(key in ("name", "path")))
        self.remote_tree.column("raw_size", width=0, stretch=False)
        self.remote_tree.column("raw_mtime", width=0, stretch=False)
        tree_y = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.remote_tree.yview)
        tree_x = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.remote_tree.xview)
        self.remote_tree.configure(yscrollcommand=tree_y.set, xscrollcommand=tree_x.set)
        self.remote_tree.grid(row=0, column=0, sticky="nsew")
        tree_y.grid(row=0, column=1, sticky="ns")
        tree_x.grid(row=1, column=0, sticky="ew")
        self.remote_tree.bind("<Double-1>", self.open_selected_remote)
        self.remote_tree.bind("<Button-1>", self.remember_remote_anchor)
        self.remote_tree.bind("<Shift-Button-1>", self.select_remote_range)
        self.remote_tree.bind("<Control-Shift-Button-1>", self.select_remote_range)
        self.remote_tree.bind("<Button-3>", self.show_file_menu)
        if DND_FILES:
            self.remote_tree.drop_target_register(DND_FILES)
            self.remote_tree.dnd_bind("<<Drop>>", self.drop_upload)
            parent.drop_target_register(DND_FILES)
            parent.dnd_bind("<<Drop>>", self.drop_upload)

        self.file_menu = tk.Menu(self, tearoff=0)
        self.file_menu.add_command(label="上传文件到当前目录", command=self.upload_files)
        self.file_menu.add_command(label="上传脚本到当前目录", command=self.upload_many_scripts)
        self.file_menu.add_command(label="上传文件夹到当前目录", command=self.upload_folder)
        self.file_menu.add_command(label="下载选中到本地", command=self.download_selected_many)
        self.file_menu.add_command(label="同步本地到远程", command=self.sync_local_to_remote)
        self.file_menu.add_command(label="同步远程到本地", command=self.sync_remote_to_local)
        self.new_file_menu = tk.Menu(self.file_menu, tearoff=0)
        self.new_file_menu.add_command(label="新建文件夹", command=self.mkdir_remote)
        self.new_file_menu.add_command(label="新建文件", command=self.create_remote_file)
        self.file_menu.add_cascade(label="新建", menu=self.new_file_menu)
        self.file_menu.add_separator()
        self.file_menu.add_command(label="用记事本编辑/查看", command=self.edit_selected_remote_file)
        self.file_menu.add_command(label="提交选中脚本", command=self.submit_selected_remote)
        self.file_menu.add_command(label="设为接续脚本并绑定JobID", command=self.set_selected_as_next_script)
        self.file_menu.add_separator()
        self.file_menu.add_command(label="删除选中", command=self.delete_selected_remote)
        self.file_menu.add_command(label="移动选中到目录", command=self.move_selected_remote)
        self.file_menu.add_command(label="重命名", command=self.rename_selected_remote)
        self.file_menu.add_command(label="复制选中", command=self.copy_selected_remote)
        self.file_menu.add_command(label="粘贴到当前目录", command=self.paste_remote_clipboard)

        transfer = ttk.Frame(parent)
        transfer.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        transfer.columnconfigure(0, weight=1)
        self.transfer_progress = tk.DoubleVar(value=0)
        self.transfer_status = tk.StringVar(value="传输状态：空闲")
        ttk.Progressbar(transfer, variable=self.transfer_progress, maximum=100).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Label(transfer, textvariable=self.transfer_status, width=36).grid(row=0, column=1, sticky="e")

        task_box = ttk.LabelFrame(parent, text="传输任务")
        task_box.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        task_box.columnconfigure(0, weight=1)
        task_columns = ("kind", "status", "progress", "speed", "source", "destination")
        self.transfer_tree = ttk.Treeview(task_box, columns=task_columns, show="headings", height=4, selectmode="browse")
        for key, label, width in [
            ("kind", "类型", 58),
            ("status", "状态", 70),
            ("progress", "进度", 72),
            ("speed", "速度", 78),
            ("source", "来源", 170),
            ("destination", "目标", 210),
        ]:
            self.transfer_tree.heading(key, text=label)
            self.transfer_tree.column(key, width=width, minwidth=50, anchor="w", stretch=(key in {"source", "destination"}))
        transfer_y = ttk.Scrollbar(task_box, orient=tk.VERTICAL, command=self.transfer_tree.yview)
        self.transfer_tree.configure(yscrollcommand=transfer_y.set)
        self.transfer_tree.grid(row=0, column=0, sticky="ew")
        transfer_y.grid(row=0, column=1, sticky="ns")
        self.transfer_tree.bind("<Button-3>", self.show_transfer_task_menu)
        self.transfer_task_menu = tk.Menu(self, tearoff=0)
        self.transfer_task_menu.add_command(label="暂停", command=self.pause_selected_transfer_task)
        self.transfer_task_menu.add_command(label="继续", command=self.resume_selected_transfer_task)
        self.transfer_task_menu.add_command(label="删除任务", command=self.delete_selected_transfer_task)

    def _build_scripts_tab(self, parent: ttk.Frame) -> None:
        parent.rowconfigure(3, weight=1)
        parent.columnconfigure(0, weight=1)
        ttk.Label(parent, text="预设脚本").grid(row=0, column=0, sticky="w")
        self.script_list = tk.Listbox(parent, height=5, exportselection=False)
        self.script_list.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        self.script_list.bind("<<ListboxSelect>>", self.load_selected_template)

        editor_top = ttk.Frame(parent)
        editor_top.grid(row=2, column=0, sticky="ew")
        editor_top.columnconfigure(1, weight=1)
        ttk.Label(editor_top, text="远程保存路径").grid(row=0, column=0, sticky="w")
        self.script_remote_path = tk.StringVar(value="/scratch/your_username/job.sbatch")
        ttk.Entry(editor_top, textvariable=self.script_remote_path).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(editor_top, text="保存到服务器", command=self.save_script_to_server).grid(row=0, column=2, padx=2)
        ttk.Button(editor_top, text="保存本地副本", command=self.save_script_local_copy).grid(row=0, column=3, padx=2)

        editor_frame = ttk.Frame(parent)
        editor_frame.grid(row=3, column=0, sticky="nsew", pady=6)
        editor_frame.rowconfigure(0, weight=1)
        editor_frame.columnconfigure(0, weight=1)
        self.script_editor = tk.Text(editor_frame, wrap="none", height=10)
        script_y = ttk.Scrollbar(editor_frame, orient=tk.VERTICAL, command=self.script_editor.yview)
        script_x = ttk.Scrollbar(editor_frame, orient=tk.HORIZONTAL, command=self.script_editor.xview)
        self.script_editor.configure(yscrollcommand=script_y.set, xscrollcommand=script_x.set)
        self.script_editor.grid(row=0, column=0, sticky="nsew")
        script_y.grid(row=0, column=1, sticky="ns")
        script_x.grid(row=1, column=0, sticky="ew")

        queue_box = ttk.LabelFrame(parent, text="接续脚本")
        queue_box.grid(row=4, column=0, sticky="ew")
        queue_box.columnconfigure(0, weight=1)
        self.next_script_path = tk.StringVar()
        ttk.Entry(queue_box, textvariable=self.next_script_path).grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        ttk.Button(queue_box, text="选择接续脚本", command=self.pick_next_script).grid(row=0, column=1, padx=2, pady=4)
        ttk.Button(queue_box, text="追踪JobID并绑定接续脚本", command=self.track_with_next_script).grid(row=0, column=2, padx=2, pady=4)
        self.refresh_scripts()

    def _build_right_tabs(self, parent: ttk.Frame) -> None:
        tabs = ttk.Notebook(parent)
        tabs.pack(fill=BOTH, expand=True)
        shell = ttk.Frame(tabs, padding=8)
        batch_shell = ttk.Frame(tabs, padding=8)
        command = ttk.Frame(tabs, padding=8)
        jobs = ttk.Frame(tabs, padding=8)
        logs = ttk.Frame(tabs, padding=8)
        dash = ttk.Frame(tabs, padding=8)
        tabs.add(shell, text="交互终端")
        tabs.add(batch_shell, text="批量终端")
        tabs.add(command, text="命令执行")
        tabs.add(jobs, text="任务追踪")
        tabs.add(logs, text="日志报警")
        tabs.add(dash, text="队列仪表盘")
        self._build_shell_tab(shell)
        self._build_batch_terminal_tab(batch_shell)
        self._build_command_tab(command)
        self._build_jobs_tab(jobs)
        self._build_logs_tab(logs)
        self._build_dashboard_tab(dash)

    def _build_shell_tab(self, parent: ttk.Frame) -> None:
        parent.rowconfigure(1, weight=1)
        parent.columnconfigure(0, weight=1)
        buttons = ttk.Frame(parent)
        buttons.grid(row=0, column=0, sticky="ew")
        ttk.Button(buttons, text="打开交互终端", command=self.open_shell).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="关闭终端", command=self.close_shell).pack(side=LEFT, padx=3)
        ttk.Button(buttons, text="清屏", command=lambda: self.shell_output.delete("1.0", END)).pack(side=LEFT, padx=3)
        self.shell_hint = tk.StringVar(value="提示：点击终端区域后可直接输入；Enter 发送，Ctrl+V 粘贴，Ctrl+C 复制选中文本或中断程序。")
        ttk.Label(buttons, textvariable=self.shell_hint).pack(side=LEFT, padx=10)

        output_frame = ttk.Frame(parent)
        output_frame.grid(row=1, column=0, sticky="nsew", pady=6)
        output_frame.rowconfigure(0, weight=1)
        output_frame.columnconfigure(0, weight=1)
        self.shell_output = tk.Text(output_frame, wrap="none", height=12)
        shell_y = ttk.Scrollbar(output_frame, orient=tk.VERTICAL, command=self.shell_output.yview)
        shell_x = ttk.Scrollbar(output_frame, orient=tk.HORIZONTAL, command=self.shell_output.xview)
        self.shell_output.configure(yscrollcommand=shell_y.set, xscrollcommand=shell_x.set)
        self.shell_output.grid(row=0, column=0, sticky="nsew")
        shell_y.grid(row=0, column=1, sticky="ns")
        shell_x.grid(row=1, column=0, sticky="ew")
        self.shell_output.bind("<KeyPress>", self.shell_keypress)
        self.shell_output.bind("<Control-c>", self.shell_copy_or_interrupt)
        self.shell_output.bind("<Control-C>", self.shell_copy_or_interrupt)
        self.shell_output.bind("<Control-v>", self.shell_paste_send)
        self.shell_output.bind("<Control-V>", self.shell_paste_send)
        self.shell_output.bind("<Shift-Insert>", self.shell_paste_send)
        self.shell_output.bind("<Button-3>", self.show_shell_menu)
        self.shell_menu = tk.Menu(self, tearoff=0)
        self.shell_menu.add_command(label="复制", command=self.shell_copy_selection)
        self.shell_menu.add_command(label="粘贴到终端", command=self.shell_paste_send)
        self.shell_menu.add_separator()
        self.shell_menu.add_command(label="清屏", command=lambda: self.shell_output.delete("1.0", END))

    def _build_batch_terminal_tab(self, parent: ttk.Frame) -> None:
        parent.rowconfigure(2, weight=1)
        parent.columnconfigure(0, weight=1)

        top = ttk.Frame(parent)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="起始").pack(side=LEFT, padx=(0, 2))
        self.batch_start_index = tk.IntVar(value=1)
        ttk.Spinbox(top, from_=1, to=999, textvariable=self.batch_start_index, width=5).pack(side=LEFT, padx=2)
        ttk.Label(top, text="结束").pack(side=LEFT, padx=(8, 2))
        self.batch_end_index = tk.IntVar(value=8)
        ttk.Spinbox(top, from_=1, to=999, textvariable=self.batch_end_index, width=5).pack(side=LEFT, padx=2)
        ttk.Button(top, text="打开编号终端", command=self.open_batch_terminals).pack(side=LEFT, padx=6)
        ttk.Button(top, text="发送模板到编号终端", command=self.send_batch_template).pack(side=LEFT, padx=3)
        ttk.Button(top, text="中断选中", command=self.interrupt_selected_batch_terminal).pack(side=LEFT, padx=3)
        ttk.Button(top, text="中断当前账号全部", command=self.interrupt_all_batch_terminals).pack(side=LEFT, padx=3)
        ttk.Button(top, text="关闭当前账号全部", command=self.close_current_batch_terminals).pack(side=LEFT, padx=3)
        ttk.Button(top, text="保存输出", command=self.save_batch_terminal_outputs).pack(side=RIGHT, padx=3)

        commands = ttk.Frame(parent)
        commands.grid(row=1, column=0, sticky="ew", pady=(6, 4))
        commands.columnconfigure(1, weight=1)
        self.batch_common_command = tk.StringVar(value="matlab2021b activations")
        self.batch_command_template = tk.StringVar(value="run('/data62/your_username/Match/Main_GGMMN_Match_Classify{i}.m');")
        ttk.Label(commands, text="公共命令").grid(row=0, column=0, sticky="w", padx=(0, 4), pady=2)
        ttk.Entry(commands, textvariable=self.batch_common_command).grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Button(commands, text="发送到全部", command=self.send_batch_common_command).grid(row=0, column=2, padx=4, pady=2)
        ttk.Label(commands, text="编号模板").grid(row=1, column=0, sticky="w", padx=(0, 4), pady=2)
        ttk.Entry(commands, textvariable=self.batch_command_template).grid(row=1, column=1, sticky="ew", pady=2)
        ttk.Button(commands, text="发送到编号范围", command=self.send_batch_template).grid(row=1, column=2, padx=4, pady=2)

        self.batch_terminal_notebook = ttk.Notebook(parent)
        self.batch_terminal_notebook.grid(row=2, column=0, sticky="nsew", pady=(4, 0))
        self.batch_terminal_notebook.bind("<Button-3>", self.show_batch_terminal_menu)
        self.batch_terminal_notebook.bind("<Control-w>", lambda event: self.close_selected_batch_terminal())
        self.batch_terminal_menu = tk.Menu(self, tearoff=0)
        self.batch_terminal_menu.add_command(label="中断当前", command=self.interrupt_selected_batch_terminal)
        self.batch_terminal_menu.add_command(label="关闭当前", command=self.close_selected_batch_terminal)
        self.batch_terminal_menu.add_separator()
        self.batch_terminal_menu.add_command(label="中断所有", command=self.interrupt_every_batch_terminal)
        self.batch_terminal_menu.add_command(label="关闭所有", command=self.close_all_batch_terminals)

    def _batch_indices(self) -> list[int]:
        start = int(self.batch_start_index.get())
        end = int(self.batch_end_index.get())
        if start > end:
            start, end = end, start
        return list(range(start, end + 1))

    def _build_command_tab(self, parent: ttk.Frame) -> None:
        self.command = tk.StringVar(value="squeue -u $USER")
        row = ttk.Frame(parent)
        row.pack(fill=X)
        ttk.Entry(row, textvariable=self.command).pack(side=LEFT, fill=X, expand=True)
        ttk.Button(row, text="执行", command=self.run_command).pack(side=LEFT, padx=4)
        ttk.Button(row, text="清屏", command=lambda: self.output.delete("1.0", END)).pack(side=LEFT)
        self.output = tk.Text(parent, wrap="word", height=28)
        self.output.pack(fill=BOTH, expand=True, pady=6)

    def _build_jobs_tab(self, parent: ttk.Frame) -> None:
        row = ttk.Frame(parent)
        row.pack(fill=X)
        ttk.Button(row, text="刷新squeue", command=self.refresh_jobs).pack(side=LEFT, padx=3)
        ttk.Button(row, text="查询近7天sacct", command=self.refresh_accounting).pack(side=LEFT, padx=3)
        ttk.Button(row, text="追踪多个JobID", command=self.track_many_jobs).pack(side=LEFT, padx=3)
        ttk.Button(row, text="诊断失败作业", command=self.diagnose_manual_job).pack(side=LEFT, padx=3)
        ttk.Button(row, text="停止已提交任务", command=self.cancel_submitted_jobs).pack(side=LEFT, padx=3)
        ttk.Button(row, text="开始自动追踪", command=self.start_monitor).pack(side=LEFT, padx=3)
        ttk.Button(row, text="停止", command=self.stop_monitor).pack(side=LEFT, padx=3)
        self.jobs_output = tk.Text(parent, wrap="none", height=30)
        self.jobs_output.pack(fill=BOTH, expand=True, pady=6)

    def _build_logs_tab(self, parent: ttk.Frame) -> None:
        row = ttk.Frame(parent)
        row.pack(fill=X)
        ttk.Button(row, text="按JobID拉取日志", command=self.pull_manual_logs).pack(side=LEFT, padx=3)
        ttk.Button(row, text="扫描当前日志目录", command=self.scan_current_logs).pack(side=LEFT, padx=3)
        self.logs_output = tk.Text(parent, wrap="word", height=30)
        self.logs_output.pack(fill=BOTH, expand=True, pady=6)

    def _build_dashboard_tab(self, parent: ttk.Frame) -> None:
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill=X)
        ttk.Button(toolbar, text="刷新队列仪表盘", command=self.refresh_dashboard).pack(side=LEFT)
        self.dashboard_summary = tk.StringVar(value="未刷新")
        ttk.Label(toolbar, textvariable=self.dashboard_summary).pack(side=LEFT, padx=10)

        self.dashboard_canvas = tk.Canvas(parent, height=122, bg="white", highlightthickness=1, highlightbackground="#c8c8c8")
        self.dashboard_canvas.pack(fill=X, pady=(8, 6))
        self.dashboard_canvas.bind("<Configure>", lambda event: self._draw_dashboard_bars(self.dashboard_last_stdout))

        panes = ttk.PanedWindow(parent, orient=tk.VERTICAL)
        panes.pack(fill=BOTH, expand=True)

        table_frame = ttk.Frame(panes)
        text_frame = ttk.Frame(panes)
        panes.add(table_frame, weight=3)
        panes.add(text_frame, weight=2)

        self.dashboard_tree = ttk.Treeview(table_frame, columns=("partition", "avail", "timelimit", "nodes", "state", "nodelist"), show="headings", height=8)
        for key, label, width in [("partition", "分区", 130), ("avail", "可用", 70), ("timelimit", "时限", 100), ("nodes", "节点数", 70), ("state", "状态", 80), ("nodelist", "节点列表", 340)]:
            self.dashboard_tree.heading(key, text=label)
            self.dashboard_tree.column(key, width=width, minwidth=60, anchor="w", stretch=(key == "nodelist"))
        tree_y = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.dashboard_tree.yview)
        tree_x = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL, command=self.dashboard_tree.xview)
        self.dashboard_tree.configure(yscrollcommand=tree_y.set, xscrollcommand=tree_x.set)
        self.dashboard_tree.grid(row=0, column=0, sticky="nsew")
        tree_y.grid(row=0, column=1, sticky="ns")
        tree_x.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        ttk.Label(text_frame, text="原始 sinfo 输出").grid(row=0, column=0, sticky="w")
        self.dashboard_text = tk.Text(text_frame, wrap="none", height=7)
        text_y = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.dashboard_text.yview)
        text_x = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self.dashboard_text.xview)
        self.dashboard_text.configure(yscrollcommand=text_y.set, xscrollcommand=text_x.set)
        self.dashboard_text.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        text_y.grid(row=1, column=1, sticky="ns", pady=(4, 0))
        text_x.grid(row=2, column=0, sticky="ew")
        text_frame.rowconfigure(1, weight=1)
        text_frame.columnconfigure(0, weight=1)

    def _profile_from_form(self) -> Profile:
        return Profile(
            name=self.profile_name.get().strip() or "WHU-HPC",
            username=self.username.get().strip(),
            ssh_host=self.ssh_host.get().strip(),
            ssh_port=int(self.ssh_port.get()),
            sftp_host=self.sftp_host.get().strip(),
            sftp_port=int(self.sftp_port.get()),
            remote_workdir=self.remote_workdir.get().strip() or "~/work",
            local_workdir=self.local_workdir.get().strip(),
            xshell_path=self.xshell_path.get().strip(),
            xftp_path=self.xftp_path.get().strip(),
            auth_mode=self.auth_mode.get(),
            key_path=self.key_path.get().strip(),
            log_keywords=self.log_keywords.get().strip(),
            auto_load_secret=bool(self.auto_load_secret.get()),
        )

    def _load_profile_to_form(self, profile: Profile) -> None:
        self.profile_name.set(profile.name)
        self.username.set(profile.username)
        self.ssh_host.set(profile.ssh_host)
        self.ssh_port.set(profile.ssh_port)
        self.sftp_host.set(profile.sftp_host)
        self.sftp_port.set(profile.sftp_port)
        self.remote_workdir.set(profile.remote_workdir)
        self.local_workdir.set(profile.local_workdir)
        self.xshell_path.set(profile.xshell_path)
        self.xftp_path.set(profile.xftp_path)
        self.auth_mode.set(profile.auth_mode)
        self.key_path.set(profile.key_path)
        self.log_keywords.set(profile.log_keywords)
        self.auto_load_secret.set(profile.auto_load_secret)
        self.profile_choice.set(profile.name)
        if profile.auto_load_secret:
            self.load_secret(silent=True)

    def _profile_names(self) -> list[str]:
        return [profile.name for profile in self.profiles]

    def _build_file_icons(self) -> dict[str, tk.PhotoImage]:
        def icon_base(border: str, fill: str) -> tk.PhotoImage:
            image = tk.PhotoImage(width=16, height=16)
            image.put("#ffffff", to=(0, 0, 16, 16))
            image.put(border, to=(2, 2, 14, 15))
            image.put(fill, to=(3, 3, 13, 14))
            return image

        folder = tk.PhotoImage(width=16, height=16)
        folder.put("#ffffff", to=(0, 0, 16, 16))
        folder.put("#a46f00", to=(1, 5, 15, 14))
        folder.put("#f2b632", to=(2, 6, 14, 13))
        folder.put("#c98700", to=(3, 3, 8, 6))
        folder.put("#ffd264", to=(4, 4, 9, 6))

        up = tk.PhotoImage(width=16, height=16)
        up.put("#ffffff", to=(0, 0, 16, 16))
        up.put("#6b7280", to=(7, 2, 9, 13))
        up.put("#6b7280", to=(5, 4, 11, 6))
        up.put("#6b7280", to=(4, 5, 12, 7))

        icons = {
            "UP": up,
            "DIR": folder,
            "TXT": icon_base("#3b82f6", "#dbeafe"),
            "MAT": icon_base("#d97706", "#ffedd5"),
            "PY": icon_base("#2563eb", "#facc15"),
            "SH": icon_base("#16a34a", "#dcfce7"),
            "FILE": icon_base("#6b7280", "#f3f4f6"),
        }
        return icons

    def _format_size(self, size: int, is_dir: bool = False) -> str:
        if is_dir:
            return ""
        value = float(size)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if value < 1024 or unit == "TB":
                return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
            value /= 1024
        return f"{size} B"

    def _format_mtime(self, mtime: int) -> str:
        if not mtime:
            return ""
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))

    def _remote_file_kind(self, item: dict[str, str | int]) -> tuple[str, str]:
        name = str(item["name"])
        mode = str(item["mode"])
        if name == "..":
            return ("UP", "上级")
        if mode == "d":
            return ("DIR", "文件夹")
        suffix = posixpath.splitext(name.lower())[1]
        if suffix in {".txt", ".log", ".out", ".err", ".csv", ".md"}:
            return ("TXT", "文本")
        if suffix in {".m", ".mat"}:
            return ("MAT", "MATLAB")
        if suffix == ".py":
            return ("PY", "Python")
        if suffix in {".sh", ".sbatch"}:
            return ("SH", "脚本")
        return ("FILE", "文件")

    def _new_transfer_task(self, kind: str, label: str, source: str, destination: str) -> TransferTask:
        self.transfer_task_counter += 1
        task = TransferTask(
            task_id=f"transfer-{self.transfer_task_counter}",
            kind=kind,
            label=label,
            source=source,
            destination=destination,
        )
        self.transfer_tasks[task.task_id] = task
        self._update_transfer_task_row(task)
        return task

    def _update_transfer_task_row(self, task: TransferTask) -> None:
        values = (
            task.kind,
            task.status,
            f"{task.progress:.1f}%",
            task.speed,
            task.source,
            task.destination,
        )
        if hasattr(self, "transfer_tree") and self.transfer_tree.exists(task.task_id):
            self.transfer_tree.item(task.task_id, values=values)
        elif hasattr(self, "transfer_tree"):
            self.transfer_tree.insert("", END, iid=task.task_id, values=values)

    def _selected_transfer_task(self) -> TransferTask | None:
        if not hasattr(self, "transfer_tree"):
            return None
        selected = self.transfer_tree.selection()
        if not selected:
            messagebox.showinfo("未选择任务", "请先在传输任务列表中选择一个任务。")
            return None
        return self.transfer_tasks.get(selected[0])

    def show_transfer_task_menu(self, event) -> None:
        item = self.transfer_tree.identify_row(event.y)
        if item:
            self.transfer_tree.selection_set(item)
        self.transfer_task_menu.tk_popup(event.x_root, event.y_root)

    def pause_selected_transfer_task(self) -> None:
        task = self._selected_transfer_task()
        if not task:
            return
        if task.status in {"完成", "失败", "已取消"}:
            return
        task.pause_event.clear()
        task.status = "已暂停"
        self._update_transfer_task_row(task)

    def resume_selected_transfer_task(self) -> None:
        task = self._selected_transfer_task()
        if not task:
            return
        if task.status in {"完成", "失败", "已取消"}:
            return
        task.pause_event.set()
        task.status = "传输中"
        self._update_transfer_task_row(task)

    def delete_selected_transfer_task(self) -> None:
        task = self._selected_transfer_task()
        if not task:
            return
        task.cancel_event.set()
        task.pause_event.set()
        self.transfer_tasks.pop(task.task_id, None)
        if self.transfer_tree.exists(task.task_id):
            self.transfer_tree.delete(task.task_id)
        self.transfer_status.set(f"已取消任务: {task.label}")

    def _wait_transfer_task(self, task: TransferTask) -> None:
        while not task.pause_event.is_set():
            if task.cancel_event.is_set():
                raise TransferCancelled()
            time.sleep(0.2)
        if task.cancel_event.is_set():
            raise TransferCancelled()

    def _start_transfer_task(self, task: TransferTask, worker) -> None:
        task.status = "传输中"
        self._update_transfer_task_row(task)
        threading.Thread(target=self._transfer_worker, args=(task.task_id, worker), daemon=True).start()

    def _transfer_worker(self, task_id: str, worker) -> None:
        task = self.transfer_tasks.get(task_id)
        if not task:
            return
        try:
            result = worker(task)
            self.events.put(("transfer_task_done", (task_id, "完成", 100.0, result)))
        except TransferCancelled:
            self.events.put(("transfer_task_done", (task_id, "已取消", 0.0, "传输任务已取消。")))
        except Exception as exc:
            self.events.put(("transfer_task_done", (task_id, "失败", task.progress, str(exc))))

    def _make_transfer_callback(self, label: str, task: TransferTask | None = None):
        started = time.time()
        last_emit = [0.0]

        def callback(transferred: int, total: int) -> None:
            if task:
                self._wait_transfer_task(task)
            now = time.time()
            if now - last_emit[0] < 0.2 and transferred < total:
                return
            last_emit[0] = now
            elapsed = max(now - started, 0.001)
            percent = (transferred / total * 100) if total else 0
            speed = self._format_size(int(transferred / elapsed)) + "/S"
            text = f"{label} {percent:.1f}%  {self._format_size(transferred)}/{self._format_size(total)}  {speed}"
            self.events.put(("transfer", (min(percent, 100), text)))
            if task:
                self.events.put(("transfer_task_update", (task.task_id, "传输中", min(percent, 100), speed, text)))

        return callback

    def sort_remote_tree(self, column: str) -> None:
        reverse = False if self.remote_sort_column != column else not self.remote_sort_reverse
        self.remote_sort_column = column
        self.remote_sort_reverse = reverse
        index = {"name": 0, "mode": 1, "size": 5, "mtime": 6}[column]

        parent_items = []
        rows = []
        for item in self.remote_tree.get_children():
            values = self.remote_tree.item(item, "values")
            if values and values[0] == "..":
                parent_items.append(item)
            else:
                rows.append(item)

        def sort_key(item_id: str):
            values = self.remote_tree.item(item_id, "values")
            value = values[index]
            if column in {"size", "mtime"}:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return 0
            return str(value).lower()

        rows.sort(key=sort_key, reverse=reverse)
        for position, item in enumerate(parent_items + rows):
            self.remote_tree.move(item, "", position)

    def save_profile(self, silent: bool = False) -> None:
        self.active_profile = self._profile_from_form()
        self.save_profile_object(self.active_profile)
        if not silent:
            messagebox.showinfo("已保存", "配置已保存。")

    def save_profile_object(
        self,
        profile: Profile,
        old_name: str | None = None,
        password: str = "",
        remember_secret: bool = False,
    ) -> None:
        names_to_replace = {profile.name}
        if old_name:
            names_to_replace.add(old_name)
        self.profiles = [p for p in self.profiles if p.name not in names_to_replace]
        self.profiles.insert(0, profile)
        self.active_profile = profile
        save_profiles(self.profiles)
        self.profile_combo.configure(values=self._profile_names())
        self.profile_choice.set(profile.name)
        self._load_profile_to_form(profile)
        if remember_secret and password and keyring is not None:
            keyring.set_password(SERVICE_NAME, profile.credential_account, password)

    def delete_selected_profile(self) -> None:
        self.delete_profile_by_name(self.profile_choice.get(), parent=self)

    def delete_profile_by_name(self, name: str, parent=None) -> bool:
        name = name.strip()
        profile = next((p for p in self.profiles if p.name == name), None)
        if not profile:
            messagebox.showinfo("未找到", "没有找到要删除的账户配置。", parent=parent)
            return False
        if name in self.connections:
            messagebox.showwarning("账户正在连接", "请先断开该账户，再删除账户配置。", parent=parent)
            return False
        if not messagebox.askyesno("确认删除", f"确认删除账户配置“{name}”？\n这不会删除服务器账户。", parent=parent):
            return False
        self.profiles = [p for p in self.profiles if p.name != name]
        if not self.profiles:
            self.profiles = [Profile()]
        save_profiles(self.profiles)
        if keyring is not None:
            try:
                keyring.delete_password(SERVICE_NAME, profile.credential_account)
            except Exception:
                pass
        self.active_profile = self.profiles[0]
        self.profile_combo.configure(values=self._profile_names())
        self.profile_choice.set(self.active_profile.name)
        self.password.set("")
        self._load_profile_to_form(self.active_profile)
        return True

    def load_selected_profile(self) -> None:
        for profile in self.profiles:
            if profile.name == self.profile_choice.get():
                self.active_profile = profile
                self.password.set("")
                self._load_profile_to_form(profile)
                return
        messagebox.showwarning("未找到", "没有找到该配置。")

    def new_profile(self) -> None:
        self.active_profile = Profile(name=f"WHU-HPC-{len(self.profiles) + 1}")
        self.password.set("")
        self._load_profile_to_form(self.active_profile)

    def save_secret(self) -> None:
        self.save_profile()
        if keyring is None:
            messagebox.showerror("凭据管理器", "请先安装 keyring: pip install keyring")
            return
        keyring.set_password(SERVICE_NAME, self.active_profile.credential_account, self.password.get())
        messagebox.showinfo("凭据管理器", "密码/密钥口令已保存，下次会自动读取。")

    def load_secret(self, silent: bool = False) -> None:
        self.active_profile = self._profile_from_form()
        if keyring is None:
            if not silent:
                messagebox.showerror("凭据管理器", "请先安装 keyring: pip install keyring")
            return
        secret = keyring.get_password(SERVICE_NAME, self.active_profile.credential_account)
        if secret is None:
            if not silent:
                messagebox.showwarning("凭据管理器", "当前配置/用户没有保存过密码。")
            return
        self.password.set(secret)
        if not silent:
            messagebox.showinfo("凭据管理器", "已读取保存的密码/密钥口令。")

    def connect(self) -> None:
        self.save_profile(silent=True)
        if self.active_profile.auto_load_secret and not self.password.get():
            self.load_secret(silent=True)
        if not self._validate_login(self.active_profile, self.password.get()):
            return
        self._run_bg("connect", lambda: self._connect_worker(self.active_profile, self.password.get()))

    def _validate_login(self, profile: Profile, password: str) -> bool:
        if not profile.username:
            messagebox.showwarning("缺少用户名", "请填写超算用户名。")
            return False
        if profile.auth_mode != "key" and not password:
            messagebox.showwarning("缺少密码", "请填写密码，或读取已保存密码。")
            return False
        return True

    def _connect_worker(self, profile: Profile, password: str) -> str:
        connection = HPCConnection(profile, password)
        connection.connect_ssh()
        connection.connect_sftp()
        old = self.connections.get(profile.name)
        if old:
            self.close_shell(profile_name=profile.name, announce=False)
            self.close_batch_terminals_for_profile(profile.name)
            old.close()
        self.connections[profile.name] = connection
        self.connection_passwords[profile.name] = password
        self.connection = connection
        self.active_profile = profile
        self.active_connection_name.set(profile.name)
        return f"{profile.name} 已连接 SSH 和 SFTP。"

    def login_with_profile(self, profile: Profile, password: str, remember_password: bool) -> None:
        self.active_profile = profile
        self.password.set(password)
        self._load_profile_to_form(profile)
        self.password.set(password)
        self.save_profile(silent=True)
        if remember_password and password:
            if keyring is None:
                messagebox.showwarning("凭据管理器", "未安装 keyring，无法保存密码。")
            else:
                keyring.set_password(SERVICE_NAME, profile.credential_account, password)
        if self._validate_login(profile, password):
            self._run_bg("connect", lambda: self._connect_worker(profile, password))

    def show_login_dialog(self) -> None:
        if getattr(self, "login_dialog", None) and self.login_dialog.winfo_exists():
            self.login_dialog.lift()
            return
        self.login_dialog = LoginDialog(self)

    def _refresh_connection_combo(self) -> None:
        names = list(self.connections.keys())
        self.connection_combo.configure(values=names)
        if self.connection and self.active_profile.name in names:
            self.active_connection_name.set(self.active_profile.name)
            self.status_text.set(f"已连接: {self.active_profile.name} ({self.active_profile.username})")
        elif names:
            self.active_connection_name.set(names[0])
            self.switch_connection(refresh=False)
        else:
            self.active_connection_name.set("")
            self.status_text.set("未连接")

    def switch_connection(self, refresh: bool = True) -> None:
        name = self.active_connection_name.get()
        connection = self.connections.get(name)
        if not connection:
            return
        self.connection = connection
        self.active_profile = connection.profile
        self.password.set(self.connection_passwords.get(name, ""))
        self._load_profile_to_form(connection.profile)
        self.password.set(self.connection_passwords.get(name, ""))
        self.status_text.set(f"已切换: {connection.profile.name} ({connection.profile.username})")
        self._show_shell_for_profile(connection.profile.name)
        if refresh:
            self.refresh_remote_files()
            self.refresh_dashboard()

    def disconnect_current(self) -> None:
        name = self.active_connection_name.get()
        connection = self.connections.pop(name, None)
        self.connection_passwords.pop(name, None)
        if connection:
            self.close_shell(profile_name=name, announce=False)
            self.close_batch_terminals_for_profile(name)
            connection.close()
        self.connection = None
        if self.connections:
            self.active_connection_name.set(next(iter(self.connections)))
            self.switch_connection()
        else:
            self._refresh_connection_combo()

    def on_close(self) -> None:
        self.monitoring = False
        for profile_name in list(self.shell_sessions.keys()):
            self.close_shell(profile_name=profile_name, announce=False)
        self.close_all_batch_terminals(announce=False, confirm=False)
        for connection in list(self.connections.values()):
            connection.close()
        self.destroy()

    def refresh_remote_files(self) -> None:
        self._run_bg("remote_files", lambda: self.connection.listdir(self.remote_workdir.get()))

    def open_selected_remote(self, event=None) -> None:
        values = self._selected_remote_values()
        if values and values[1] in {"文件夹", "上级"}:
            self.remote_workdir.set(values[4])
            self.refresh_remote_files()

    def remember_remote_anchor(self, event) -> None:
        item = self.remote_tree.identify_row(event.y)
        if item:
            self.remote_selection_anchor = item

    def select_remote_range(self, event):
        target = self.remote_tree.identify_row(event.y)
        if not target:
            return "break"
        children = list(self.remote_tree.get_children())
        anchor = self.remote_selection_anchor if self.remote_selection_anchor in children else (self.remote_tree.selection()[0] if self.remote_tree.selection() else target)
        start = children.index(anchor)
        end = children.index(target)
        if start > end:
            start, end = end, start
        selection = children[start : end + 1]
        if event.state & 0x0004:
            current = set(self.remote_tree.selection())
            current.update(selection)
            self.remote_tree.selection_set(tuple(current))
        else:
            self.remote_tree.selection_set(selection)
        self.remote_selection_anchor = anchor
        return "break"

    def show_file_menu(self, event) -> None:
        item = self.remote_tree.identify_row(event.y)
        if item:
            if item not in self.remote_tree.selection():
                self.remote_tree.selection_set(item)
            self.remote_selection_anchor = item
        self.file_menu.tk_popup(event.x_root, event.y_root)

    def upload_files(self) -> None:
        paths = filedialog.askopenfilenames()
        if paths:
            self._queue_upload_task(paths, "上传")

    def upload_many_scripts(self) -> None:
        paths = filedialog.askopenfilenames(filetypes=[("脚本文件", "*.sh *.sbatch"), ("所有文件", "*.*")])
        if paths:
            self._queue_upload_task(paths, "上传脚本")

    def _queue_upload_task(self, paths, kind: str) -> None:
        paths = list(paths)
        label = f"{kind} {len(paths)} 项"
        source = paths[0] if len(paths) == 1 else f"{paths[0]} 等 {len(paths)} 项"
        task = self._new_transfer_task("上传", label, source, self.remote_workdir.get())
        self._start_transfer_task(task, lambda transfer_task: self._upload_many(paths, transfer_task))

    def _upload_many(self, paths, task: TransferTask | None = None) -> str:
        self.events.put(("transfer", (0, "开始上传...")))
        uploaded = []
        for path in paths:
            if task:
                self._wait_transfer_task(task)
            local = Path(path)
            if Path(path).is_dir():
                count = self.connection.upload_dir(
                    path,
                    self.remote_workdir.get(),
                    callback_factory=lambda name: self._make_transfer_callback(f"上传 {name}", task),
                )
                uploaded.append(f"{path} -> {count} 个文件")
            else:
                uploaded.append(self.connection.upload(path, self.remote_workdir.get(), callback=self._make_transfer_callback(f"上传 {local.name}", task)))
        self.events.put(("refresh_files", ""))
        self.events.put(("transfer", (100, "上传完成")))
        return "已上传:\n" + "\n".join(uploaded)

    def upload_folder(self) -> None:
        path = filedialog.askdirectory()
        if path:
            self._queue_upload_task([path], "上传文件夹")

    def drop_upload(self, event) -> None:
        paths = self.tk.splitlist(event.data)
        self._queue_upload_task(paths, "拖拽上传")

    def download_selected_many(self) -> None:
        paths = self._selected_remote_paths(skip_parent=True)
        if not paths:
            return
        local_dir = self.local_workdir.get() or filedialog.askdirectory()
        if local_dir:
            label = f"下载 {len(paths)} 项"
            source = paths[0] if len(paths) == 1 else f"{paths[0]} 等 {len(paths)} 项"
            task = self._new_transfer_task("下载", label, source, local_dir)
            self._start_transfer_task(task, lambda transfer_task: self._download_many(paths, local_dir, transfer_task))

    def _download_many(self, paths: list[str], local_dir: str, task: TransferTask | None = None) -> str:
        self.events.put(("transfer", (0, "开始下载...")))
        downloaded = []
        for remote in paths:
            if task:
                self._wait_transfer_task(task)
            callback = self._make_transfer_callback(f"下载 {posixpath.basename(remote)}", task)
            downloaded.append(
                self.connection.download(
                    remote,
                    local_dir,
                    callback=callback,
                    callback_factory=lambda name: self._make_transfer_callback(f"下载 {name}", task),
                )
            )
        self.events.put(("transfer", (100, "下载完成")))
        return "已下载:\n" + "\n".join(downloaded)

    def sync_local_to_remote(self) -> None:
        local_dir = self.local_workdir.get() or filedialog.askdirectory()
        if local_dir:
            task = self._new_transfer_task("同步上传", "同步本地到远程", local_dir, self.remote_workdir.get())
            self._start_transfer_task(task, lambda transfer_task: self._sync_local_to_remote_worker(local_dir, transfer_task))

    def _sync_local_to_remote_worker(self, local_dir: str, task: TransferTask | None = None) -> str:
        self.events.put(("transfer", (0, "开始同步上传...")))
        count = self.connection.sync_local_to_remote(
            local_dir,
            self.remote_workdir.get(),
            callback_factory=lambda name: self._make_transfer_callback(f"上传 {name}", task),
        )
        self.events.put(("refresh_files", ""))
        self.events.put(("transfer", (100, "同步上传完成")))
        return f"已同步 {count} 个变更文件到远程。"

    def sync_remote_to_local(self) -> None:
        local_dir = self.local_workdir.get() or filedialog.askdirectory()
        if local_dir:
            task = self._new_transfer_task("同步下载", "同步远程到本地", self.remote_workdir.get(), local_dir)
            self._start_transfer_task(task, lambda transfer_task: self._sync_remote_to_local_worker(local_dir, transfer_task))

    def _sync_remote_to_local_worker(self, local_dir: str, task: TransferTask | None = None) -> str:
        self.events.put(("transfer", (0, "开始同步下载...")))
        count = self.connection.sync_remote_to_local(
            self.remote_workdir.get(),
            local_dir,
            callback_factory=lambda name: self._make_transfer_callback(f"下载 {name}", task),
        )
        self.events.put(("transfer", (100, "同步下载完成")))
        return f"已同步 {count} 个变更文件到本地。"

    def mkdir_remote(self) -> None:
        name = simpledialog.askstring("新建目录", "远程目录名")
        if name:
            target = f"{self.remote_workdir.get().rstrip('/')}/{name}"
            self._run_bg("refresh_message", lambda: f"已创建 {target}" if self.connection.mkdir(target) is None else "")

    def create_remote_file(self) -> None:
        name = simpledialog.askstring("新建文件", "远程文件名", initialvalue="new_file.txt")
        if not name:
            return
        target = f"{self.remote_workdir.get().rstrip('/')}/{name}"
        self._run_bg("refresh_message", lambda: f"已创建文件 {self.connection.write_remote_file(target, '')}")

    def delete_selected_remote(self) -> None:
        paths = self._selected_remote_paths(skip_parent=True)
        if paths and messagebox.askyesno("确认删除", "确认删除选中的远程文件/目录？目录会递归删除。"):
            self._run_bg("refresh_message", lambda: self._delete_paths(paths))

    def _delete_paths(self, paths: list[str]) -> str:
        for path in paths:
            self.connection.remove(path)
        return f"已删除 {len(paths)} 项。"

    def move_selected_remote(self) -> None:
        paths = self._selected_remote_paths(skip_parent=True)
        if not paths:
            return
        if len(paths) == 1:
            destination = simpledialog.askstring("移动/重命名", "目标远程路径", initialvalue=paths[0])
            if destination:
                self._run_bg("refresh_message", lambda: f"已移动到 {self.connection.move(paths[0], destination)}")
            return
        destination_dir = simpledialog.askstring("批量移动", "目标远程目录", initialvalue=self.remote_workdir.get())
        if destination_dir:
            self._run_bg("refresh_message", lambda: self._move_many(paths, destination_dir))

    def _move_many(self, paths: list[str], destination_dir: str) -> str:
        moved = []
        for source in paths:
            target = posixpath.join(destination_dir.rstrip("/"), posixpath.basename(source))
            moved.append(self.connection.move(source, target))
        return f"已移动 {len(moved)} 项到 {destination_dir}"

    def rename_selected_remote(self) -> None:
        paths = self._selected_remote_paths(skip_parent=True)
        if not paths:
            return
        if len(paths) == 1:
            destination = simpledialog.askstring("重命名", "新的远程路径", initialvalue=paths[0])
            if destination:
                self._run_bg("refresh_message", lambda: f"已重命名为 {self.connection.move(paths[0], destination)}")
            return
        prefix = simpledialog.askstring("批量重命名", "请输入新文件名前缀", initialvalue="renamed")
        if prefix:
            self._run_bg("refresh_message", lambda: self._rename_many(paths, prefix))

    def _rename_many(self, paths: list[str], prefix: str) -> str:
        for idx, source in enumerate(paths, start=1):
            directory = posixpath.dirname(source)
            base = posixpath.basename(source)
            stem, ext = posixpath.splitext(base)
            target = posixpath.join(directory, f"{prefix}_{idx:03d}{ext}")
            self.connection.move(source, target)
        return f"已批量重命名 {len(paths)} 项。"

    def copy_selected_remote(self) -> None:
        paths = self._selected_remote_paths(skip_parent=True)
        if not paths:
            return
        self.remote_clipboard_paths = paths
        messagebox.showinfo("已复制", f"已复制 {len(paths)} 项到远程剪贴板，请在目标目录右键选择“粘贴到当前目录”。")

    def paste_remote_clipboard(self) -> None:
        if not self.remote_clipboard_paths:
            messagebox.showinfo("远程剪贴板为空", "请先在文件列表中选择文件并右键“复制选中”。")
            return
        destination_dir = self.remote_workdir.get()
        self._run_bg("command_refresh", lambda: self._paste_remote_paths(self.remote_clipboard_paths, destination_dir))

    def _paste_remote_paths(self, paths: list[str], destination_dir: str) -> CommandResult:
        commands = []
        for source in paths:
            target = posixpath.join(destination_dir.rstrip("/"), posixpath.basename(source))
            if target == source:
                target = f"{source}.copy"
            commands.append(f"cp -a {HPCConnection.quote(source)} {HPCConnection.quote(target)}")
        command = " && ".join(commands)
        return self.connection.run(command)

    def set_selected_as_next_script(self) -> None:
        paths = [path for path in self._selected_remote_paths(skip_parent=True) if path.endswith((".sh", ".sbatch"))]
        if not paths:
            messagebox.showinfo("请选择脚本", "请在远程文件列表中选择 .sh 或 .sbatch 脚本。")
            return
        self._bind_next_script_to_jobs(paths[0])

    def edit_selected_remote_file(self) -> None:
        remote = self._selected_remote_path()
        values = self._selected_remote_values()
        if not remote or (values and values[1] in {"文件夹", "上级"}):
            messagebox.showinfo("无法编辑", "请选择一个远程文件。")
            return
        self._run_bg("message", lambda: self._edit_remote_file_worker(remote))

    def _edit_remote_file_worker(self, remote: str) -> str:
        local_dir = Path(tempfile.gettempdir()) / "whu_hpc_desktop_edit"
        local_dir.mkdir(parents=True, exist_ok=True)
        local_path = local_dir / Path(remote).name
        self.connection.download(remote, str(local_dir))
        before = local_path.stat().st_mtime
        process = subprocess.Popen(["notepad.exe", str(local_path)])
        process.wait()
        if local_path.exists() and local_path.stat().st_mtime != before:
            self.connection.upload_to(str(local_path), remote)
            return f"已保存并覆盖上传: {remote}"
        return f"未检测到修改: {remote}"

    def submit_selected_remote(self) -> None:
        for remote in self._selected_remote_paths():
            if remote.endswith((".sh", ".sbatch")):
                self._run_bg("command", lambda remote=remote: self.connection.submit_job_with_diagnostics(remote))

    def refresh_scripts(self) -> None:
        self.script_list.delete(0, END)
        scripts = sorted(list(self.script_dir.rglob("*.sh")) + list(self.script_dir.rglob("*.sbatch")))
        for path in scripts:
            self.script_list.insert(END, str(path.relative_to(self.script_dir)))
        if not scripts:
            self.script_list.insert(END, "未找到预设脚本，请检查 job_scripts 目录")

    def load_selected_template(self, event=None) -> None:
        idx = self.script_list.curselection()
        if not idx:
            return
        item = self.script_list.get(idx[0])
        path = self.script_dir / item
        if not path.exists():
            return
        self.selected_template_path = path
        text = path.read_text(encoding="utf-8", errors="replace")
        self.script_editor.delete("1.0", END)
        self.script_editor.insert("1.0", text)
        default_name = path.name.replace(".sh", ".sbatch")
        self.script_remote_path.set(f"{self.remote_workdir.get().rstrip('/')}/{default_name}")

    def save_script_to_server(self) -> None:
        remote = self.script_remote_path.get().strip()
        content = self.script_editor.get("1.0", END).rstrip() + "\n"
        if not remote:
            messagebox.showwarning("缺少路径", "请填写远程保存路径。")
            return
        self._run_bg("refresh_message", lambda: f"已保存到服务器: {self.connection.write_remote_file(remote, content)}")

    def save_script_local_copy(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".sbatch")
        if path:
            Path(path).write_text(self.script_editor.get("1.0", END), encoding="utf-8")
            messagebox.showinfo("已保存", f"已保存本地副本: {path}")

    def pick_next_script(self) -> None:
        remote = self._selected_remote_path()
        if remote and remote.endswith((".sh", ".sbatch")):
            self.next_script_path.set(remote)
            return
        remote = simpledialog.askstring("选择远程接续脚本", "请输入远程脚本路径", initialvalue=f"{self.remote_workdir.get().rstrip('/')}/job.sbatch")
        if remote:
            self.next_script_path.set(remote)

    def track_with_next_script(self) -> None:
        next_script = self.next_script_path.get().strip()
        if not next_script:
            messagebox.showwarning("缺少信息", "请先选择服务器上的接续脚本。")
            return
        self._bind_next_script_to_jobs(next_script)

    def _bind_next_script_to_jobs(self, next_script: str) -> None:
        job_ids = simpledialog.askstring("绑定接续脚本", f"接续脚本:\n{next_script}\n\n请输入一个或多个 JobID，用空格或逗号分隔")
        if not job_ids:
            return
        self.next_script_path.set(next_script)
        for job_id in self._split_job_ids(job_ids):
            self.tracked_jobs.add(job_id)
            self.job_chain[job_id] = next_script
        messagebox.showinfo("已绑定", f"已将 {len(self._split_job_ids(job_ids))} 个 JobID 绑定到接续脚本。")
        self.start_monitor()

    def track_many_jobs(self) -> None:
        job_ids = simpledialog.askstring("追踪多个JobID", "请输入多个 JobID，用空格或逗号分隔")
        if job_ids:
            self.tracked_jobs.update(self._split_job_ids(job_ids))
            self.start_monitor()

    def _split_job_ids(self, text: str) -> list[str]:
        return [part for part in re.split(r"[\s,;]+", text.strip()) if part]

    def run_command(self) -> None:
        command = self.command.get().strip()
        if command:
            self._run_bg("command", lambda: self.connection.run(command))

    def _clean_terminal_text(self, text: str) -> str:
        text = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", text)
        text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
        text = re.sub(r"\x1b[()][A-Za-z0-9]", "", text)
        text = text.replace("\x07", "")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)

    def open_shell(self) -> None:
        if not self.connection:
            messagebox.showwarning("未连接", "请先连接 SSH/SFTP。")
            return
        current_name = self.active_profile.name
        session = self.shell_sessions.get(current_name)
        if session and session.running and session.channel:
            self._show_shell_for_profile(current_name)
            self._append_shell_buffer(current_name, f"\n[{current_name}] 交互终端已打开，正在持续追踪输出。\n")
            return
        session = InteractiveShellSession(profile_name=current_name)
        self.shell_sessions[current_name] = session
        channel = self.connection.shell_session()
        session.channel = channel
        session.running = True
        self.shell_profile_name = current_name
        self.shell_channel = channel
        self.shell_running = True
        self._append_shell_buffer(current_name, f"\n[{current_name}] 已打开交互终端，命令会发送到当前账户；切换账号后会继续后台运行。\n")
        self._show_shell_for_profile(current_name)
        self.shell_output.focus_set()
        threading.Thread(target=self._shell_reader, args=(current_name, channel), daemon=True).start()

    def _current_shell_session(self) -> InteractiveShellSession | None:
        return self.shell_sessions.get(self.active_profile.name)

    def _append_shell_buffer(self, profile_name: str, text: str, create: bool = True) -> None:
        text = self._clean_terminal_text(text)
        if not text:
            return
        session = self.shell_sessions.get(profile_name)
        if not session:
            if not create:
                return
            session = InteractiveShellSession(profile_name=profile_name)
            self.shell_sessions[profile_name] = session
        session.buffer.append(text)
        if len(session.buffer) > 2000:
            session.buffer = session.buffer[-2000:]
        if hasattr(self, "shell_output") and self.active_profile.name == profile_name:
            self.shell_output.insert(END, text)
            self.shell_output.see(END)

    def _show_shell_for_profile(self, profile_name: str) -> None:
        if not hasattr(self, "shell_output"):
            return
        self.shell_output.delete("1.0", END)
        session = self.shell_sessions.get(profile_name)
        if session:
            self.shell_profile_name = profile_name
            self.shell_channel = session.channel
            self.shell_running = session.running
            self.shell_output.insert(END, "".join(session.buffer))
            if session.running:
                self.shell_hint.set(f"当前终端: {profile_name}，切换账号不会停止该终端。")
            else:
                self.shell_hint.set(f"当前终端: {profile_name} 已断开。")
        else:
            self.shell_profile_name = None
            self.shell_channel = None
            self.shell_running = False
            self.shell_hint.set("提示：点击终端区域后可直接输入；Enter 发送，Ctrl+V 粘贴，Ctrl+C 复制选中文本或中断程序。")
        self.shell_output.see(END)

    def close_shell(self, profile_name: str | None = None, announce: bool = True) -> None:
        target = profile_name or self.active_profile.name
        session = self.shell_sessions.pop(target, None)
        if not session:
            return
        session.running = False
        try:
            if session.channel:
                session.channel.close()
        except Exception:
            pass
        if self.shell_profile_name == target:
            self.shell_channel = None
            self.shell_running = False
            self.shell_profile_name = None
        if announce and hasattr(self, "shell_output") and self.active_profile.name == target:
            self.shell_output.insert(END, f"\n[{target}] 交互终端已关闭。\n")
            self.shell_output.see(END)

    def _shell_reader(self, profile_name: str, channel) -> None:
        while True:
            session = self.shell_sessions.get(profile_name)
            if not session or not session.running or session.channel is not channel:
                break
            try:
                if channel.recv_ready():
                    data = channel.recv(4096).decode("utf-8", errors="replace")
                    self.events.put(("shell", (profile_name, data)))
                time.sleep(0.08)
            except Exception as exc:
                self.events.put(("shell_error", (profile_name, f"{profile_name} 交互终端断开: {exc}")))
                break

    def _clipboard_text(self) -> str:
        try:
            return self.clipboard_get()
        except tk.TclError:
            return ""

    def _send_shell_data(self, data: str) -> bool:
        session = self._current_shell_session()
        if not session or not session.channel or not session.running:
            messagebox.showwarning("终端未打开", "请先点击“打开交互终端”。")
            return False
        if data == "":
            return False
        session.channel.send(data)
        return True

    def shell_paste_send(self, event=None):
        text = self._clipboard_text()
        if text:
            data = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r")
            self._send_shell_data(data)
        return "break"

    def shell_copy_selection(self, event=None):
        try:
            text = self.shell_output.get("sel.first", "sel.last")
        except tk.TclError:
            return "break"
        self.clipboard_clear()
        self.clipboard_append(text)
        return "break"

    def shell_copy_or_interrupt(self, event=None):
        if self.shell_output.tag_ranges("sel"):
            return self.shell_copy_selection(event)
        session = self._current_shell_session()
        if session and session.channel:
            session.channel.send("\x03")
        return "break"

    def show_shell_menu(self, event) -> None:
        self.shell_menu.tk_popup(event.x_root, event.y_root)

    def shell_keypress(self, event=None):
        if event is None:
            return "break"
        session = self._current_shell_session()
        if not session or not session.channel or not session.running:
            return "break"
        if event.state & 0x0004 and event.keysym.lower() in {"c", "v"}:
            return None
        special = {
            "Return": "\r",
            "KP_Enter": "\r",
            "BackSpace": "\x7f",
            "Tab": "\t",
            "Escape": "\x1b",
            "Up": "\x1b[A",
            "Down": "\x1b[B",
            "Right": "\x1b[C",
            "Left": "\x1b[D",
            "Home": "\x1b[H",
            "End": "\x1b[F",
            "Delete": "\x1b[3~",
            "Prior": "\x1b[5~",
            "Next": "\x1b[6~",
        }
        data = special.get(event.keysym)
        if data is None:
            data = event.char
        if data:
            self._send_shell_data(data)
        return "break"

    def open_batch_terminals(self) -> None:
        if not self.connection:
            messagebox.showwarning("未连接", "请先连接 SSH/SFTP。")
            return
        for index in self._batch_indices():
            self._ensure_batch_terminal(index)

    def _ensure_batch_terminal(self, index: int) -> BatchTerminalSession:
        profile_name = self.active_profile.name
        terminal_key = (profile_name, index)
        existing_id = self.batch_terminal_by_index.get(terminal_key)
        if existing_id and existing_id in self.batch_terminals:
            session = self.batch_terminals[existing_id]
            self.batch_terminal_notebook.select(session.frame)
            return session

        self.batch_terminal_counter += 1
        session_id = f"batch-{self.batch_terminal_counter}"
        name = f"{index} {profile_name}"
        frame = ttk.Frame(self.batch_terminal_notebook)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        text = tk.Text(frame, wrap="none", height=20)
        yscroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
        xscroll = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=text.xview)
        text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        text.insert(END, f"[{name}] 正在打开 SSH 终端...\n")
        text.bind("<KeyPress>", lambda event, sid=session_id: self.batch_terminal_keypress(event, sid))
        text.bind("<Control-c>", lambda event, sid=session_id: self.batch_copy_or_interrupt(event, sid))
        text.bind("<Control-C>", lambda event, sid=session_id: self.batch_copy_or_interrupt(event, sid))
        text.bind("<Control-v>", lambda event, sid=session_id: self.batch_paste_send(event, sid))
        text.bind("<Control-V>", lambda event, sid=session_id: self.batch_paste_send(event, sid))
        text.bind("<Shift-Insert>", lambda event, sid=session_id: self.batch_paste_send(event, sid))

        self.batch_terminal_notebook.add(frame, text=self._batch_terminal_tab_text(name))
        self.batch_terminal_notebook.select(frame)
        session = BatchTerminalSession(
            session_id=session_id,
            index=index,
            name=name,
            profile_name=profile_name,
            frame=frame,
            text_widget=text,
        )
        self.batch_terminals[session_id] = session
        self.batch_terminal_by_index[terminal_key] = session_id
        connection = self.connection
        threading.Thread(target=self._open_batch_terminal_worker, args=(session_id, connection), daemon=True).start()
        return session

    def _open_batch_terminal_worker(self, session_id: str, connection: HPCConnection) -> None:
        try:
            channel = connection.shell_session()
            self.events.put(("batch_shell_opened", (session_id, channel)))
        except Exception as exc:
            self.events.put(("batch_shell_error", (session_id, f"打开终端失败: {exc}")))

    def _batch_shell_reader(self, session_id: str, channel) -> None:
        while True:
            session = self.batch_terminals.get(session_id)
            if not session or not session.running or session.channel is not channel:
                break
            try:
                if channel.recv_ready():
                    data = channel.recv(4096).decode("utf-8", errors="replace")
                    self.events.put(("batch_shell", (session_id, data)))
                time.sleep(0.08)
            except Exception as exc:
                self.events.put(("batch_shell_error", (session_id, f"终端断开: {exc}")))
                break

    def _selected_batch_terminal(self) -> BatchTerminalSession | None:
        if not hasattr(self, "batch_terminal_notebook"):
            return None
        selected = self.batch_terminal_notebook.select()
        for session in self.batch_terminals.values():
            if str(session.frame) == selected:
                return session
        return None

    def _batch_terminal_tab_text(self, name: str, hover: bool = False) -> str:
        return name

    def _set_batch_close_hover(self, session_id: str | None) -> None:
        if session_id == self.batch_close_hover_session_id:
            return
        old_id = self.batch_close_hover_session_id
        self.batch_close_hover_session_id = session_id
        if self.batch_close_style_ready:
            return
        for item_id, hover in ((old_id, False), (session_id, True)):
            if not item_id:
                continue
            session = self.batch_terminals.get(item_id)
            if session and hasattr(self, "batch_terminal_notebook"):
                try:
                    self.batch_terminal_notebook.tab(session.frame, text=self._batch_terminal_tab_text(session.name, hover=hover))
                except tk.TclError:
                    pass

    def _batch_tab_index_at(self, x_pos: int, y_pos: int) -> int | None:
        try:
            return self.batch_terminal_notebook.index(f"@{x_pos},{y_pos}")
        except tk.TclError:
            return None

    def _batch_tab_session_by_index(self, tab_index: int | None) -> BatchTerminalSession | None:
        if tab_index is None:
            return None
        tabs = self.batch_terminal_notebook.tabs()
        if tab_index < 0 or tab_index >= len(tabs):
            return None
        tab_id = tabs[tab_index]
        for session in self.batch_terminals.values():
            if str(session.frame) == tab_id:
                return session
        return None

    def _batch_tab_close_session_at(self, x_pos: int, y_pos: int) -> BatchTerminalSession | None:
        tab_index = self._batch_tab_index_at(x_pos, y_pos)
        if tab_index is None:
            return None
        try:
            x, y, width, height = self.batch_terminal_notebook.bbox(tab_index)
        except tk.TclError:
            return None
        if width <= 0 or height <= 0:
            return None
        if x_pos < x or x_pos > x + width or y_pos < y or y_pos > y + height:
            return None
        session = self._batch_tab_session_by_index(tab_index)
        if not session:
            return None
        if self.batch_close_style_ready:
            element = str(self.batch_terminal_notebook.identify(x_pos, y_pos)).lower()
            return session if "close" in element else None
        tab_text = self.batch_terminal_notebook.tab(session.frame, "text")
        if self._is_batch_tab_close_hit(str(tab_text), x, width, x_pos):
            return session
        return None

    def _batch_tab_font(self) -> tkfont.Font:
        style = ttk.Style(self)
        font = style.lookup("TNotebook.Tab", "font") or style.lookup(".", "font")
        try:
            return tkfont.nametofont(font)
        except tk.TclError:
            try:
                return tkfont.Font(font=font)
            except tk.TclError:
                return tkfont.nametofont("TkDefaultFont")

    def _is_batch_tab_close_hit(self, tab_text: str, tab_x: int, tab_width: int, click_x: int) -> bool:
        close_index = tab_text.rfind("x")
        if close_index < 0:
            return False
        font = self._batch_tab_font()
        full_width = font.measure(tab_text)
        prefix_width = font.measure(tab_text[:close_index])
        close_width = max(font.measure(tab_text[close_index]), 1)
        text_x = tab_x + max((tab_width - full_width) // 2, 0)
        close_left = text_x + prefix_width
        close_right = close_left + close_width
        hit_padding = 8
        text_hit = close_left - hit_padding <= click_x <= close_right + hit_padding
        right_edge_hit = tab_x + tab_width - 24 <= click_x <= tab_x + tab_width
        return text_hit or right_edge_hit

    def show_batch_terminal_menu(self, event) -> None:
        tab_index = self._batch_tab_index_at(event.x, event.y)
        if tab_index is None:
            return
        self.batch_terminal_notebook.select(tab_index)
        self.batch_terminal_menu.tk_popup(event.x_root, event.y_root)

    def batch_terminal_tab_motion(self, event):
        session = self._batch_tab_close_session_at(event.x, event.y)
        self._set_batch_close_hover(session.session_id if session else None)
        if session:
            self.batch_terminal_notebook.configure(cursor="hand2")
            self._show_batch_close_tooltip(event)
        else:
            self.batch_terminal_notebook.configure(cursor="")
            self._hide_batch_close_tooltip()
        return None

    def batch_terminal_tab_leave(self, event):
        self._set_batch_close_hover(None)
        self.batch_close_pressed_tab = None
        self.batch_terminal_notebook.state(["!pressed"])
        self.batch_terminal_notebook.configure(cursor="")
        self._hide_batch_close_tooltip()
        return None

    def batch_terminal_tab_press(self, event):
        session = self._batch_tab_close_session_at(event.x, event.y)
        if not session:
            self.batch_close_pressed_tab = None
            return None
        try:
            self.batch_close_pressed_tab = self.batch_terminal_notebook.index(session.frame)
        except tk.TclError:
            self.batch_close_pressed_tab = None
        self.batch_terminal_notebook.state(["pressed"])
        self._hide_batch_close_tooltip()
        return "break"

    def batch_terminal_tab_release(self, event):
        pressed_tab = self.batch_close_pressed_tab
        self.batch_close_pressed_tab = None
        self.batch_terminal_notebook.state(["!pressed"])
        if pressed_tab is None:
            return None
        session = self._batch_tab_close_session_at(event.x, event.y)
        if not session:
            return "break"
        try:
            released_tab = self.batch_terminal_notebook.index(session.frame)
        except tk.TclError:
            return "break"
        if released_tab != pressed_tab:
            return "break"
        self._hide_batch_close_tooltip()
        if self.close_batch_terminal(session.session_id, confirm=True):
            self._set_batch_close_hover(None)
        return "break"

    def _show_batch_close_tooltip(self, event) -> None:
        x = event.x_root + 12
        y = event.y_root + 18
        if self.batch_close_tooltip and self.batch_close_tooltip.winfo_exists():
            self.batch_close_tooltip.geometry(f"+{x}+{y}")
            return
        tip = tk.Toplevel(self)
        tip.wm_overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(
            tip,
            text="关闭",
            background="#ffffe1",
            foreground="#222222",
            relief="solid",
            borderwidth=1,
            padx=5,
            pady=2,
        ).pack()
        tip.geometry(f"+{x}+{y}")
        self.batch_close_tooltip = tip

    def _hide_batch_close_tooltip(self) -> None:
        if self.batch_close_tooltip:
            try:
                self.batch_close_tooltip.destroy()
            except tk.TclError:
                pass
            self.batch_close_tooltip = None

    def _send_batch_data(self, session: BatchTerminalSession, data: str) -> bool:
        if not data:
            return False
        if session.channel and session.running:
            session.channel.send(data)
            return True
        session.pending_commands.append(data)
        text = session.text_widget
        text.insert(END, f"\n[{session.name}] 终端尚未打开，命令已排队。\n")
        text.see(END)
        return False

    def send_batch_common_command(self) -> None:
        command = self.batch_common_command.get().strip()
        if not command:
            return
        self.open_batch_terminals()
        profile_name = self.active_profile.name
        for index in self._batch_indices():
            session_id = self.batch_terminal_by_index.get((profile_name, index))
            session = self.batch_terminals.get(session_id or "")
            if session:
                self._send_batch_data(session, command.rstrip("\r\n") + "\r")

    def send_batch_template(self) -> None:
        template = self.batch_command_template.get().strip()
        if not template:
            return
        self.open_batch_terminals()
        profile_name = self.active_profile.name
        for index in self._batch_indices():
            session_id = self.batch_terminal_by_index.get((profile_name, index))
            session = self.batch_terminals.get(session_id or "")
            if not session:
                continue
            try:
                command = template.format(i=index, n=index, index=index)
            except (KeyError, IndexError, ValueError) as exc:
                messagebox.showerror("模板错误", f"编号模板格式错误: {exc}\n请使用 {{i}} 表示编号。")
                return
            self._send_batch_data(session, command.rstrip("\r\n") + "\r")

    def interrupt_selected_batch_terminal(self) -> None:
        session = self._selected_batch_terminal()
        if session and session.channel:
            session.channel.send("\x03")

    def interrupt_all_batch_terminals(self) -> None:
        current_profile = self.active_profile.name
        for session in list(self.batch_terminals.values()):
            if session.profile_name == current_profile and session.channel:
                session.channel.send("\x03")

    def interrupt_every_batch_terminal(self) -> None:
        for session in list(self.batch_terminals.values()):
            if session.channel:
                session.channel.send("\x03")

    def close_selected_batch_terminal(self) -> None:
        session = self._selected_batch_terminal()
        if session:
            self.close_batch_terminal(session.session_id, confirm=True)

    def close_batch_terminal(self, session_id: str, announce: bool = True, confirm: bool = False) -> bool:
        session = self.batch_terminals.get(session_id)
        if not session:
            return False
        if confirm and not messagebox.askyesno("确认关闭终端", f"确认关闭批量终端“{session.name}”？\n正在运行的远端程序可能会随 SSH 终端一起中断。"):
            return False
        self.batch_terminals.pop(session_id, None)
        self.batch_terminal_by_index.pop((session.profile_name, session.index), None)
        if self.batch_close_hover_session_id == session_id:
            self.batch_close_hover_session_id = None
        session.running = False
        try:
            if session.channel:
                session.channel.close()
        except Exception:
            pass
        if hasattr(self, "batch_terminal_notebook"):
            try:
                self.batch_terminal_notebook.forget(session.frame)
            except tk.TclError:
                pass
        return True

    def close_all_batch_terminals(self, announce: bool = True, confirm: bool = True) -> None:
        if confirm and self.batch_terminals:
            if not messagebox.askyesno("确认关闭全部终端", f"确认关闭全部 {len(self.batch_terminals)} 个批量终端？\n正在运行的远端程序可能会随 SSH 终端一起中断。"):
                return
        for session_id in list(self.batch_terminals.keys()):
            self.close_batch_terminal(session_id, announce=announce, confirm=False)

    def close_current_batch_terminals(self) -> None:
        current = [session for session in self.batch_terminals.values() if session.profile_name == self.active_profile.name]
        if current and not messagebox.askyesno("确认关闭当前账号终端", f"确认关闭当前账号的 {len(current)} 个批量终端？"):
            return
        self.close_batch_terminals_for_profile(self.active_profile.name)

    def close_batch_terminals_for_profile(self, profile_name: str) -> None:
        for session_id, session in list(self.batch_terminals.items()):
            if session.profile_name == profile_name:
                self.close_batch_terminal(session_id, announce=False, confirm=False)

    def batch_terminal_keypress(self, event=None, session_id: str | None = None):
        if event is None or session_id is None:
            return "break"
        session = self.batch_terminals.get(session_id)
        if not session:
            return "break"
        if event.state & 0x0004 and event.keysym.lower() in {"c", "v"}:
            return None
        special = {
            "Return": "\r",
            "KP_Enter": "\r",
            "BackSpace": "\x7f",
            "Tab": "\t",
            "Escape": "\x1b",
            "Up": "\x1b[A",
            "Down": "\x1b[B",
            "Right": "\x1b[C",
            "Left": "\x1b[D",
            "Home": "\x1b[H",
            "End": "\x1b[F",
            "Delete": "\x1b[3~",
            "Prior": "\x1b[5~",
            "Next": "\x1b[6~",
        }
        data = special.get(event.keysym)
        if data is None:
            data = event.char
        self._send_batch_data(session, data)
        return "break"

    def batch_paste_send(self, event=None, session_id: str | None = None):
        if session_id is None:
            return "break"
        session = self.batch_terminals.get(session_id)
        text = self._clipboard_text()
        if session and text:
            data = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r")
            self._send_batch_data(session, data)
        return "break"

    def batch_copy_or_interrupt(self, event=None, session_id: str | None = None):
        if session_id is None:
            return "break"
        session = self.batch_terminals.get(session_id)
        if not session:
            return "break"
        widget = session.text_widget
        if widget.tag_ranges("sel"):
            try:
                text = widget.get("sel.first", "sel.last")
                self.clipboard_clear()
                self.clipboard_append(text)
            except tk.TclError:
                pass
            return "break"
        if session.channel:
            session.channel.send("\x03")
        return "break"

    def save_batch_terminal_outputs(self) -> None:
        if not self.batch_terminals:
            messagebox.showinfo("没有输出", "当前没有批量终端。")
            return
        directory = filedialog.askdirectory(title="选择输出保存目录") or self.local_workdir.get()
        if not directory:
            return
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        for session in self.batch_terminals.values():
            text = session.text_widget.get("1.0", END)
            safe_name = re.sub(r"[^0-9A-Za-z._-]+", "_", session.name)
            (root / f"{safe_name}.log").write_text(text, encoding="utf-8", errors="replace")
        messagebox.showinfo("已保存", f"已保存 {len(self.batch_terminals)} 个终端输出到 {root}")

    def refresh_jobs(self) -> None:
        self._run_bg("jobs", lambda: self.connection.squeue())

    def refresh_accounting(self) -> None:
        self._run_bg("jobs", lambda: self.connection.sacct_recent())

    def refresh_dashboard(self) -> None:
        self._run_bg("dashboard", lambda: self.connection.sinfo())

    def diagnose_manual_job(self) -> None:
        job_id = simpledialog.askstring("诊断失败作业", "请输入 JobID")
        if job_id:
            self._run_bg("diagnostics", lambda: self.connection.job_diagnostics(job_id.strip(), self.remote_workdir.get()))

    def cancel_submitted_jobs(self) -> None:
        text = simpledialog.askstring("停止已提交任务", "请输入要停止的 JobID，可用空格或逗号分隔")
        if not text:
            return
        job_ids = self._split_job_ids(text)
        if not job_ids:
            return
        if not messagebox.askyesno("确认停止任务", f"确认在超算服务器上执行 scancel 停止 {len(job_ids)} 个任务？"):
            return
        for job_id in job_ids:
            self.tracked_jobs.discard(job_id)
            self.finished_jobs.discard(job_id)
            self.job_chain.pop(job_id, None)
        self._run_bg("cancel_jobs", lambda job_ids=job_ids: self.connection.cancel_jobs(job_ids))

    def start_monitor(self) -> None:
        if self.monitoring:
            return
        self.monitoring = True
        threading.Thread(target=self._monitor_loop, daemon=True).start()
        self.jobs_output.insert(END, "已开始每20秒自动追踪；结束后会弹窗提醒。\n")

    def stop_monitor(self) -> None:
        self.monitoring = False

    def _monitor_loop(self) -> None:
        while self.monitoring:
            try:
                if self.connection:
                    self.events.put(("jobs", self.connection.squeue()))
                    self._check_tracked_jobs()
            except Exception as exc:
                self.events.put(("error", f"任务追踪失败: {exc}"))
            time.sleep(20)

    def _check_tracked_jobs(self) -> None:
        for job_id in list(self.tracked_jobs):
            if job_id in self.finished_jobs:
                continue
            result = self.connection.sacct_job(job_id)
            state = self._extract_sacct_state(result.stdout)
            if state in DONE_STATES:
                self.finished_jobs.add(job_id)
                if state in SUCCESS_STATES:
                    self.events.put(("job_success", f"作业 {job_id} 运行成功，状态 {state}。"))
                    self._submit_next_script_if_needed(job_id)
                else:
                    self.events.put(("job_failure", f"作业 {job_id} 运行失败，状态 {state}。\n请查看日志报警页或诊断失败作业。"))
                self.events.put(("pull_logs", job_id))

    def _submit_next_script_if_needed(self, job_id: str) -> None:
        next_script = self.job_chain.get(job_id)
        if not next_script:
            return
        def work():
            return self.connection.submit_job_with_diagnostics(next_script)
        self.events.put(("message", f"作业 {job_id} 成功结束，正在提交远程接续脚本: {next_script}"))
        threading.Thread(target=self._worker, args=("command", work), daemon=True).start()

    def _extract_sacct_state(self, text: str) -> str:
        for line in text.splitlines():
            if re.match(r"^\d+", line.strip()):
                parts = line.split()
                if len(parts) >= 4 and "." not in parts[0]:
                    return parts[3].split("+")[0] if parts[2] not in DONE_STATES else parts[2].split("+")[0]
        return ""

    def pull_manual_logs(self) -> None:
        job_id = simpledialog.askstring("拉取日志", "请输入 JobID")
        if job_id:
            self._run_bg("logs", lambda: self._pull_logs_for_job(job_id.strip()))

    def scan_current_logs(self) -> None:
        self._run_bg("logs", lambda: self._scan_logs_command())

    def _pull_logs_for_job(self, job_id: str) -> str:
        local = Path(self.local_workdir.get() or APP_DIR / "logs") / f"job_{job_id}_logs"
        local.mkdir(parents=True, exist_ok=True)
        remote_logs = f"{self.remote_workdir.get().rstrip('/')}/logs"
        home_logs = self.connection.expand_remote("~/logs")
        listing = self.connection.run(
            f"find {HPCConnection.quote(remote_logs)} {HPCConnection.quote(home_logs)} "
            f"-maxdepth 1 -type f -name {HPCConnection.quote(f'*{job_id}*')} 2>/dev/null"
        )
        pulled = []
        for remote in listing.stdout.splitlines():
            if remote.strip():
                pulled.append(self.connection.download(remote.strip(), str(local)))
        return f"已拉取 {len(pulled)} 个日志文件到 {local}\n{self._scan_local_files(pulled)}"

    def _scan_logs_command(self) -> str:
        remote_logs = f"{self.remote_workdir.get().rstrip('/')}/logs"
        keywords = [kw.strip() for kw in self.log_keywords.get().split(",") if kw.strip()]
        pattern = "|".join(re.escape(kw) for kw in keywords) or "ERROR"
        result = self.connection.run(f"grep -RniE {HPCConnection.quote(pattern)} {HPCConnection.quote(remote_logs)} 2>/dev/null | tail -200")
        return result.stdout or result.stderr or "没有命中关键词。"

    def _scan_local_files(self, paths: list[str]) -> str:
        keywords = [kw.strip() for kw in self.log_keywords.get().split(",") if kw.strip()]
        hits = []
        for path in paths:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), start=1):
                if any(keyword in line for keyword in keywords):
                    hits.append(f"{path}:{idx}: {line}")
        if hits:
            self.events.put(("alert", f"日志关键词命中 {len(hits)} 条。"))
            return "关键词命中:\n" + "\n".join(hits[:200])
        return "没有命中关键词。"

    def pick_local_dir(self) -> None:
        directory = filedialog.askdirectory()
        if directory:
            self.local_workdir.set(directory)

    def pick_key(self) -> None:
        path = filedialog.askopenfilename(title="选择 SSH 私钥文件")
        if path:
            self.key_path.set(path)

    def launch_external(self, path: str) -> None:
        if not path:
            messagebox.showinfo("未配置", "请先填写 Xshell8/Xftp8 的 exe 路径。")
            return
        subprocess.Popen([path])

    def _selected_remote_values(self):
        selected = self.remote_tree.selection()
        return tuple(self.remote_tree.item(selected[0], "values")) if selected else None

    def _selected_remote_path(self) -> str | None:
        values = self._selected_remote_values()
        if not values:
            messagebox.showinfo("未选择", "请选择远程文件或目录。")
            return None
        return values[4]

    def _selected_remote_paths(self, skip_parent: bool = False) -> list[str]:
        selections = self.remote_tree.selection()
        if not selections:
            messagebox.showinfo("未选择", "请选择远程文件或目录。")
            return []
        paths = []
        for item in selections:
            values = self.remote_tree.item(item, "values")
            if skip_parent and values[0] == "..":
                continue
            paths.append(values[4])
        return paths

    def _run_bg(self, kind: str, fn) -> None:
        if not self.connection and kind != "connect":
            messagebox.showwarning("未连接", "请先连接 SSH/SFTP。")
            return
        threading.Thread(target=self._worker, args=(kind, fn), daemon=True).start()

    def _worker(self, kind: str, fn) -> None:
        try:
            self.events.put((kind, fn()))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "connect":
                self._refresh_connection_combo()
                if getattr(self, "login_dialog", None) and self.login_dialog.winfo_exists():
                    self.login_dialog.destroy()
                    self.login_dialog = None
                self._show_main_after_login()
                self.output.insert(END, f"{payload}\n")
                self.refresh_remote_files()
                self.refresh_dashboard()
            elif kind == "remote_files":
                self.remote_tree.delete(*self.remote_tree.get_children())
                for item in payload:
                    icon, kind_label = self._remote_file_kind(item)
                    is_dir = str(item["mode"]) == "d"
                    self.remote_tree.insert(
                        "",
                        END,
                        text="",
                        image=self.file_icons.get(icon),
                        values=(
                            item["name"],
                            kind_label,
                            self._format_size(int(item["size"]), is_dir=is_dir),
                            self._format_mtime(int(item.get("mtime", 0))),
                            item["path"],
                            int(item["size"]),
                            int(item.get("mtime", 0)),
                        ),
                    )
            elif kind == "command":
                self._show_command(payload)
            elif kind == "command_refresh":
                self._show_command(payload)
                self.refresh_remote_files()
            elif kind == "jobs":
                self.jobs_output.delete("1.0", END)
                self.jobs_output.insert(END, payload.stdout + payload.stderr)
            elif kind == "cancel_jobs":
                self._show_command(payload)
                self.refresh_jobs()
            elif kind == "dashboard":
                self._show_dashboard(payload)
            elif kind == "logs":
                self.logs_output.delete("1.0", END)
                self.logs_output.insert(END, str(payload))
            elif kind == "diagnostics":
                self.logs_output.delete("1.0", END)
                self.logs_output.insert(END, payload.stdout + payload.stderr)
            elif kind == "shell":
                profile_name, data = payload
                self._append_shell_buffer(str(profile_name), str(data), create=False)
            elif kind == "shell_error":
                profile_name, text = payload
                session = self.shell_sessions.get(str(profile_name))
                if session:
                    session.running = False
                    self._append_shell_buffer(str(profile_name), f"\n{text}\n", create=False)
            elif kind == "batch_shell_opened":
                session_id, channel = payload
                session = self.batch_terminals.get(session_id)
                if session:
                    session.channel = channel
                    session.running = True
                    session.text_widget.insert(END, f"[{session.name}] SSH 终端已打开。\n")
                    session.text_widget.see(END)
                    threading.Thread(target=self._batch_shell_reader, args=(session_id, channel), daemon=True).start()
                    pending = list(session.pending_commands)
                    session.pending_commands.clear()
                    for command in pending:
                        self._send_batch_data(session, command)
                else:
                    try:
                        channel.close()
                    except Exception:
                        pass
            elif kind == "batch_shell":
                session_id, data = payload
                session = self.batch_terminals.get(session_id)
                if session:
                    cleaned = self._clean_terminal_text(str(data))
                    if cleaned:
                        session.text_widget.insert(END, cleaned)
                    session.text_widget.see(END)
            elif kind == "batch_shell_error":
                session_id, text = payload
                session = self.batch_terminals.get(session_id)
                if session:
                    session.running = False
                    session.text_widget.insert(END, self._clean_terminal_text(f"\n[{session.name}] {text}\n"))
                    session.text_widget.see(END)
            elif kind == "transfer":
                percent, text = payload
                self.transfer_progress.set(float(percent))
                self.transfer_status.set(str(text))
            elif kind == "transfer_task_update":
                task_id, status, percent, speed, text = payload
                task = self.transfer_tasks.get(task_id)
                if task:
                    task.status = status
                    task.progress = float(percent)
                    task.speed = str(speed)
                    self._update_transfer_task_row(task)
                    self.transfer_progress.set(float(percent))
                    self.transfer_status.set(str(text))
            elif kind == "transfer_task_done":
                task_id, status, percent, text = payload
                task = self.transfer_tasks.get(task_id)
                if task:
                    task.status = status
                    task.progress = float(percent)
                    task.speed = ""
                    self._update_transfer_task_row(task)
                    self.transfer_progress.set(float(percent))
                    self.transfer_status.set(str(text).splitlines()[0] if text else status)
                    self.output.insert(END, f"{text}\n")
            elif kind == "message":
                self.output.insert(END, f"{payload}\n")
            elif kind == "refresh_message":
                self.output.insert(END, f"{payload}\n")
                self.refresh_remote_files()
            elif kind == "refresh_files":
                self.refresh_remote_files()
            elif kind == "alert":
                messagebox.showinfo("超算提醒", str(payload))
            elif kind == "job_success":
                messagebox.showinfo("作业成功", str(payload))
            elif kind == "job_failure":
                messagebox.showerror("作业失败", str(payload))
            elif kind == "pull_logs":
                self._run_bg("logs", lambda job_id=payload: self._pull_logs_for_job(str(job_id)))
            elif kind == "error":
                if getattr(self, "login_dialog", None) and self.login_dialog.winfo_exists():
                    self.login_dialog.status.set(f"连接失败: {payload}")
                    self.login_dialog.lift()
                    continue
                messagebox.showerror("错误", str(payload))
        self.after(250, self._drain_events)

    def _show_command(self, payload: CommandResult) -> None:
        self.output.insert(END, f"$ {payload.command}\n{payload.stdout}{payload.stderr}\n")
        match = re.search(r"Submitted batch job\s+(\d+)", payload.stdout + payload.stderr)
        if match:
            job_id = match.group(1)
            self.tracked_jobs.add(job_id)
            self.start_monitor()
            messagebox.showinfo("提交成功", f"作业已提交成功。\nJobID: {job_id}\n软件将自动追踪运行结果。")
        if payload.exit_status != 0:
            messagebox.showwarning("命令失败", payload.stderr or f"退出码: {payload.exit_status}")

    def _show_dashboard(self, payload: CommandResult) -> None:
        self.dashboard_last_stdout = payload.stdout
        self.dashboard_tree.delete(*self.dashboard_tree.get_children())
        row_count = 0
        total_nodes = 0
        for line in payload.stdout.splitlines()[1:]:
            parts = line.split(maxsplit=5)
            if len(parts) == 6:
                row_count += 1
                try:
                    total_nodes += int(parts[3])
                except ValueError:
                    pass
                self.dashboard_tree.insert("", END, values=tuple(parts))
        self.dashboard_summary.set(f"分区/状态行: {row_count}    节点合计: {total_nodes}    当前账户: {self.active_profile.name}")
        self.dashboard_text.delete("1.0", END)
        self.dashboard_text.insert(END, payload.stdout + payload.stderr)
        self._draw_dashboard_bars(payload.stdout)

    def _draw_dashboard_bars(self, text: str) -> None:
        counts: dict[str, int] = {}
        for line in text.splitlines()[1:]:
            parts = line.split(maxsplit=5)
            if len(parts) == 6:
                try:
                    nodes = int(parts[3])
                except ValueError:
                    nodes = 1
                counts[parts[4]] = counts.get(parts[4], 0) + nodes
        self.dashboard_canvas.delete("all")
        if not counts:
            self.dashboard_canvas.create_text(12, 55, text="没有 sinfo 数据", anchor="w", fill="#555")
            return
        colors = {"idle": "#2e7d32", "alloc": "#1565c0", "mix": "#ef6c00", "down": "#b71c1c", "drain": "#6a1b9a"}
        total = max(sum(counts.values()), 1)
        width = max(self.dashboard_canvas.winfo_width(), 600) - 24
        x = 12
        self.dashboard_canvas.create_text(12, 12, text=f"节点状态分布，共 {total} 个节点", anchor="w", fill="#333")
        for state, count in sorted(counts.items()):
            bar_width = max(int(width * count / total), 2)
            color = colors.get(state.lower().split("*")[0], "#546e7a")
            self.dashboard_canvas.create_rectangle(x, 30, x + bar_width, 56, fill=color, outline="")
            x += bar_width
        legend_x = 12
        legend_y = 76
        item_width = 150
        columns = max(1, width // item_width)
        for idx, (state, count) in enumerate(sorted(counts.items())):
            col = idx % columns
            row = idx // columns
            lx = legend_x + col * item_width
            ly = legend_y + row * 24
            color = colors.get(state.lower().split("*")[0], "#546e7a")
            self.dashboard_canvas.create_rectangle(lx, ly - 8, lx + 16, ly + 8, fill=color, outline="")
            self.dashboard_canvas.create_text(lx + 22, ly, text=f"{state}: {count}", anchor="w", fill="#222")


def main() -> None:
    App().mainloop()
