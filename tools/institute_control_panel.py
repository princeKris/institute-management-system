"""Tkinter operations console for the Institute Management System.

The panel supervises one local server process, streams bounded logs, runs the
existing backup and verification commands, creates retained restore drills, and
offers a separately guarded offline live-data recovery command.
"""

from __future__ import annotations

import getpass
import http.client
import importlib.util
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import platform
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from tkinter import (
    BooleanVar,
    StringVar,
    Tk,
    filedialog,
    messagebox,
    simpledialog,
)
from tkinter import scrolledtext, ttk


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.recovery import pending_recovery_directories  # noqa: E402
from core.system_lock import SystemLockError, SystemOperationLock  # noqa: E402


MANAGE_PY = PROJECT_ROOT / "manage.py"
SERVER_RUNNER = PROJECT_ROOT / "tools" / "run_institute_server.py"
VENV_PYTHON = (
    PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if os.name == "nt"
    else PROJECT_ROOT / ".venv" / "bin" / "python"
)
PYTHON = VENV_PYTHON if VENV_PYTHON.is_file() else Path(sys.executable)
CONFIG_PATH = PROJECT_ROOT / ".institute-control.json"
LOCK_PATH = PROJECT_ROOT / ".institute-operation.lock"
LOG_DIRECTORY = PROJECT_ROOT / "logs"
LOG_PATH = LOG_DIRECTORY / "control-panel.log"
DEFAULT_BACKUP_ROOT = PROJECT_ROOT / "backups"
RESTORE_CONFIRMATION = "RESTORE LIVE DATA"
MAX_VISIBLE_LOG_LINES = 4000


class CommandFailure(RuntimeError):
    def __init__(self, message, returncode=None):
        super().__init__(message)
        self.returncode = returncode


@dataclass(frozen=True)
class ServerSpec:
    mode: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    threads: int = 8


@dataclass(frozen=True)
class BackupRecord:
    path: Path
    created_at: str
    database_bytes: int
    media_bytes: int
    media_files: int
    manifest_version: int | str
    usable: bool
    status: str


def parse_bool(value, default=False):
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def human_bytes(value):
    size = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def display_datetime(value):
    if not value:
        return "Unknown"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone().strftime("%d %b %Y, %I:%M:%S %p")
    except (ValueError, TypeError):
        return str(value)


def directory_size_and_count(root):
    root = Path(root)
    total = 0
    count = 0
    if not root.exists():
        return total, count
    for path in root.rglob("*"):
        if path.is_file():
            try:
                total += path.stat().st_size
                count += 1
            except OSError:
                continue
    return total, count


def load_panel_config():
    default_mode = (
        "production"
        if os.environ.get("INSTITUTE_ENVIRONMENT", "").strip().lower() == "production"
        else "development"
    )
    defaults = {
        "mode": default_mode,
        "host": "127.0.0.1",
        "port": 8000,
        "threads": 8,
        "backup_root": str(DEFAULT_BACKUP_ROOT),
        "verify_after_backup": True,
    }
    try:
        saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeError):
        return defaults
    if not isinstance(saved, dict):
        return defaults
    merged = {**defaults, **saved}
    if merged["mode"] not in {"development", "production"}:
        merged["mode"] = default_mode
    if merged["host"] not in {"127.0.0.1", "0.0.0.0"}:
        merged["host"] = "127.0.0.1"
    try:
        merged["port"] = min(65535, max(1, int(merged["port"])))
        merged["threads"] = min(64, max(1, int(merged["threads"])))
    except (TypeError, ValueError):
        merged["port"] = 8000
        merged["threads"] = 8
    merged["verify_after_backup"] = bool(merged["verify_after_backup"])
    return merged


def save_panel_config(value):
    temporary = CONFIG_PATH.with_name(f".{CONFIG_PATH.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
        os.replace(temporary, CONFIG_PATH)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def production_preflight_issues(spec):
    issues = []
    if importlib.util.find_spec("waitress") is None:
        issues.append("Waitress is not installed in the control panel environment.")
    environment = os.environ.get("INSTITUTE_ENVIRONMENT", "development").strip().lower()
    if environment != "production":
        issues.append("INSTITUTE_ENVIRONMENT is not set to production.")
    if parse_bool(os.environ.get("INSTITUTE_DEBUG"), default=True):
        issues.append("INSTITUTE_DEBUG must be False.")
    secret = os.environ.get("INSTITUTE_SECRET_KEY", "").strip()
    if len(secret) < 50:
        issues.append("INSTITUTE_SECRET_KEY is missing or shorter than 50 characters.")
    allowed = [
        item.strip()
        for item in os.environ.get("INSTITUTE_ALLOWED_HOSTS", "").split(",")
        if item.strip()
    ]
    if not allowed or "*" in allowed:
        issues.append("INSTITUTE_ALLOWED_HOSTS must contain explicit hosts and no wildcard.")
    if not (PROJECT_ROOT / "staticfiles" / "staticfiles.json").is_file():
        issues.append("Collected static assets are missing; run Collect Static Files.")
    trust_forwarded = parse_bool(os.environ.get("INSTITUTE_TRUST_X_FORWARDED_PROTO"))
    trusted_proxy = os.environ.get("INSTITUTE_WAITRESS_TRUSTED_PROXY", "").strip()
    if trust_forwarded and not trusted_proxy:
        issues.append(
            "Forwarded-proto trust is enabled, but INSTITUTE_WAITRESS_TRUSTED_PROXY is missing."
        )
    if trusted_proxy:
        try:
            ipaddress.ip_address(trusted_proxy)
        except ValueError:
            issues.append(
                "INSTITUTE_WAITRESS_TRUSTED_PROXY must be one exact IP address, not a wildcard."
            )
    if trusted_proxy and not trust_forwarded:
        issues.append(
            "INSTITUTE_WAITRESS_TRUSTED_PROXY is set while forwarded-proto trust is disabled."
        )
    if spec.host == "0.0.0.0" and parse_bool(os.environ.get("INSTITUTE_SECURE_SSL")):
        issues.append(
            "Secure-SSL redirect is enabled while Waitress is directly exposed on all interfaces."
        )
    return issues


def validate_server_spec(spec):
    if spec.mode not in {"development", "production"}:
        raise ValueError("Unknown server mode.")
    if spec.host not in {"127.0.0.1", "0.0.0.0"}:
        raise ValueError("Choose loopback or all IPv4 interfaces.")
    if not 1 <= spec.port <= 65535:
        raise ValueError("Port must be between 1 and 65535.")
    if not 1 <= spec.threads <= 64:
        raise ValueError("Threads must be between 1 and 64.")
    if spec.mode == "development" and spec.host != "127.0.0.1":
        raise ValueError("Development mode is restricted to 127.0.0.1.")
    if not PYTHON.is_file():
        raise ValueError(f"Python executable was not found: {PYTHON}")
    if not SERVER_RUNNER.is_file():
        raise ValueError(f"Server runner was not found: {SERVER_RUNNER}")
    if spec.mode == "production":
        issues = production_preflight_issues(spec)
        if issues:
            raise ValueError("Production preflight failed:\n\n- " + "\n- ".join(issues))


def build_server_command(spec):
    validate_server_spec(spec)
    command = [
        str(PYTHON),
        str(SERVER_RUNNER),
        "--mode",
        spec.mode,
        "--listen",
        spec.host,
        "--port",
        str(spec.port),
        "--threads",
        str(spec.threads),
    ]
    trusted_proxy = os.environ.get("INSTITUTE_WAITRESS_TRUSTED_PROXY", "").strip()
    if spec.mode == "production" and trusted_proxy:
        command.extend(["--trusted-proxy", trusted_proxy])
    return command


def port_is_open(port, timeout=0.2):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def probe_backend(port, timeout=0.7):
    allowed_hosts = [
        host.strip()
        for host in os.environ.get(
            "INSTITUTE_ALLOWED_HOSTS", "127.0.0.1,localhost"
        ).split(",")
        if host.strip() and host.strip() != "*"
    ]
    host_header = allowed_hosts[0] if allowed_hosts else "127.0.0.1"
    connection = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
    try:
        connection.request("GET", "/accounts/login/", headers={"Host": host_header})
        response = connection.getresponse()
        response.read(512)
        return 200 <= response.status < 400, response.status
    except OSError:
        return False, None
    finally:
        connection.close()


def browser_url(port):
    return f"http://127.0.0.1:{int(port)}/accounts/login/"


def discover_backups(root):
    root = Path(root).expanduser()
    if not root.is_dir():
        return []
    records = []
    for path in root.iterdir():
        if not path.is_dir() or not path.name.startswith("institute_backup_"):
            continue
        manifest_path = path / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("manifest is not an object")
            required = {
                "created_at",
                "database_bytes",
                "media_bytes",
                "media_file_count",
                "manifest_version",
            }
            missing = sorted(required.difference(manifest))
            if missing:
                raise ValueError("missing " + ", ".join(missing))
            version = manifest.get("manifest_version", 1)
            usable = version == 2
            status = "Ready for verification" if usable else "Legacy: verification only"
            records.append(
                BackupRecord(
                    path=path.resolve(),
                    created_at=str(manifest.get("created_at", "")),
                    database_bytes=int(manifest.get("database_bytes", 0)),
                    media_bytes=int(manifest.get("media_bytes", 0)),
                    media_files=int(manifest.get("media_file_count", 0)),
                    manifest_version=version,
                    usable=usable,
                    status=status,
                )
            )
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as error:
            records.append(
                BackupRecord(
                    path=path.resolve(),
                    created_at="",
                    database_bytes=0,
                    media_bytes=0,
                    media_files=0,
                    manifest_version="?",
                    usable=False,
                    status=f"Incomplete or invalid: {error}",
                )
            )
    return sorted(records, key=lambda record: record.created_at, reverse=True)


def subprocess_creation_flags():
    if os.name != "nt":
        return 0
    return subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW


def current_lock_owner():
    """Return the active lock owner and remove metadata left by a killed process."""

    probe = SystemOperationLock(LOCK_PATH, "lock status probe")
    try:
        probe.acquire()
    except SystemLockError:
        return probe.read_owner()
    probe.release()
    return None


def run_streaming_command(arguments, on_line):
    on_line("$ " + subprocess.list2cmdline([str(item) for item in arguments]), "COMMAND")
    process = subprocess.Popen(
        [str(item) for item in arguments],
        cwd=PROJECT_ROOT,
        env=os.environ.copy(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=subprocess_creation_flags(),
    )
    output = []
    assert process.stdout is not None
    for line in iter(process.stdout.readline, ""):
        clean = line.rstrip("\r\n")
        if clean:
            output.append(clean)
            on_line(clean, "OUTPUT")
    returncode = process.wait()
    if returncode:
        raise CommandFailure(
            f"Command exited with code {returncode}.", returncode=returncode
        )
    return output


class ServerSupervisor:
    def __init__(self):
        self._lock = threading.RLock()
        self.process = None
        self.spec = None
        self.started_at = None
        self.last_exit_code = None
        self._reader = None
        self._stop_requested = False

    def is_running(self):
        with self._lock:
            return self.process is not None and self.process.poll() is None

    def pid(self):
        with self._lock:
            return self.process.pid if self.is_running() else None

    def start(self, spec, on_line, timeout=30):
        with self._lock:
            if self.is_running():
                raise CommandFailure("The control panel already owns a running server.")
            if port_is_open(spec.port):
                raise CommandFailure(
                    f"Port {spec.port} is already in use by an unowned process."
                )
            command = build_server_command(spec)
            on_line("$ " + subprocess.list2cmdline(command), "COMMAND")
            process = subprocess.Popen(
                command,
                cwd=PROJECT_ROOT,
                env=os.environ.copy(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=subprocess_creation_flags(),
            )
            self.process = process
            self.spec = spec
            self.started_at = time.monotonic()
            self.last_exit_code = None
            self._stop_requested = False
            self._reader = threading.Thread(
                target=self._drain_output,
                args=(process, on_line),
                daemon=True,
            )
            self._reader.start()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.last_exit_code = process.returncode
                raise CommandFailure(
                    f"Server exited during startup with code {process.returncode}.",
                    returncode=process.returncode,
                )
            ready, status = probe_backend(spec.port)
            if ready:
                on_line(
                    f"Local backend readiness probe succeeded (HTTP {status}).",
                    "INFO",
                )
                return process.pid
            time.sleep(0.35)
        self.stop(timeout=5)
        raise CommandFailure("Server did not pass its local readiness probe in 30 seconds.")

    def _drain_output(self, process, on_line):
        assert process.stdout is not None
        for line in iter(process.stdout.readline, ""):
            clean = line.rstrip("\r\n")
            if clean:
                on_line(clean, "SERVER")
        returncode = process.wait()
        with self._lock:
            self.last_exit_code = returncode
            expected_stop = self._stop_requested
        if expected_stop:
            on_line(f"Server process stopped (exit code {returncode}).", "SERVER")
        else:
            on_line(f"Server process exited with code {returncode}.", "SERVER")

    def stop(self, timeout=10):
        with self._lock:
            process = self.process
            if process is None or process.poll() is not None:
                return True
            self._stop_requested = True
            process.terminate()
        try:
            process.wait(timeout=timeout)
            self._wait_for_listener_to_close()
            current_lock_owner()
            return True
        except subprocess.TimeoutExpired:
            return False

    def force_stop(self):
        with self._lock:
            process = self.process
            if process is None or process.poll() is not None:
                return True
            self._stop_requested = True
            process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return False
        self._wait_for_listener_to_close()
        current_lock_owner()
        return True

    def _wait_for_listener_to_close(self, timeout=3):
        spec = self.spec
        if not spec:
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and port_is_open(spec.port):
            time.sleep(0.1)


def configure_logger():
    LOG_DIRECTORY.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("institute.control-panel")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = RotatingFileHandler(
            LOG_PATH,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        logger.addHandler(handler)
    return logger


class InstituteControlPanel:
    STATUS_STYLES = {
        "Stopped": "Status.Neutral.TLabel",
        "Starting": "Status.Warning.TLabel",
        "Running": "Status.Good.TLabel",
        "Degraded": "Status.Warning.TLabel",
        "Stopping": "Status.Warning.TLabel",
        "Port conflict": "Status.Bad.TLabel",
        "Failed": "Status.Bad.TLabel",
    }

    def __init__(self, root):
        self.root = root
        self.root.title("Institute Server Control Panel")
        self.root.geometry("1120x760")
        self.root.minsize(960, 650)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.logger = configure_logger()
        self.events = queue.Queue()
        self.supervisor = ServerSupervisor()
        self.busy_operation = None
        self.exit_after_stop = False
        self.backup_records = {}
        self.paused_logs = BooleanVar(value=False)

        saved = load_panel_config()
        self.mode_var = StringVar(value=saved["mode"])
        self.host_var = StringVar(value=saved["host"])
        self.port_var = StringVar(value=str(saved["port"]))
        self.threads_var = StringVar(value=str(saved["threads"]))
        self.backup_root_var = StringVar(value=saved["backup_root"])
        self.verify_after_backup_var = BooleanVar(value=saved["verify_after_backup"])
        self.status_var = StringVar(value="Stopped")
        self.status_detail_var = StringVar(value="No panel-managed server process.")
        self.operation_var = StringVar(value="Ready")
        self.pid_var = StringVar(value="—")
        self.probe_var = StringVar(value="Not responding")
        self.uptime_var = StringVar(value="—")
        self.selected_backup_var = StringVar(value="Select a backup to see details.")

        self._configure_styles()
        self._build_ui()
        self.refresh_backups()
        self.refresh_system_details()
        self.emit_log("Institute Server Control Panel opened.", "INFO")
        self.root.after(120, self._process_events)
        self.root.after(600, self._poll_status)

    def _configure_styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Title.TLabel", font=("Segoe UI", 18, "bold"))
        style.configure("Subtitle.TLabel", foreground="#536273")
        style.configure("Section.TLabel", font=("Segoe UI", 11, "bold"))
        style.configure("Status.Good.TLabel", foreground="#176b3a", font=("Segoe UI", 11, "bold"))
        style.configure("Status.Warning.TLabel", foreground="#9a5b00", font=("Segoe UI", 11, "bold"))
        style.configure("Status.Bad.TLabel", foreground="#a12622", font=("Segoe UI", 11, "bold"))
        style.configure("Status.Neutral.TLabel", foreground="#536273", font=("Segoe UI", 11, "bold"))
        style.configure("Danger.TButton", foreground="#9a1d1d")

    def _build_ui(self):
        container = ttk.Frame(self.root, padding=16)
        container.pack(fill="both", expand=True)

        header = ttk.Frame(container)
        header.pack(fill="x", pady=(0, 12))
        title_block = ttk.Frame(header)
        title_block.pack(side="left", fill="x", expand=True)
        ttk.Label(title_block, text="Institute Server Control Panel", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            title_block,
            text="Local server supervision, operational checks, and guarded data recovery",
            style="Subtitle.TLabel",
        ).pack(anchor="w")
        status_block = ttk.Frame(header)
        status_block.pack(side="right", padx=(20, 0))
        self.header_status = ttk.Label(
            status_block,
            textvariable=self.status_var,
            style="Status.Neutral.TLabel",
        )
        self.header_status.pack(anchor="e")
        ttk.Label(status_block, textvariable=self.status_detail_var, style="Subtitle.TLabel").pack(anchor="e")

        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill="both", expand=True)
        self.overview_tab = ttk.Frame(self.notebook, padding=14)
        self.logs_tab = ttk.Frame(self.notebook, padding=14)
        self.backups_tab = ttk.Frame(self.notebook, padding=14)
        self.system_tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(self.overview_tab, text="Overview")
        self.notebook.add(self.logs_tab, text="Logs")
        self.notebook.add(self.backups_tab, text="Backup & Restore")
        self.notebook.add(self.system_tab, text="System Details")

        self._build_overview()
        self._build_logs()
        self._build_backups()
        self._build_system()

        footer = ttk.Frame(container)
        footer.pack(fill="x", pady=(10, 0))
        self.progress = ttk.Progressbar(footer, mode="indeterminate", length=180)
        self.progress.pack(side="left")
        self.operation_label = ttk.Label(
            footer,
            textvariable=self.operation_var,
            style="Subtitle.TLabel",
        )
        self.operation_label.pack(side="left", padx=10)
        ttk.Label(
            footer,
            text="The panel is not a Windows service or HTTPS proxy.",
            style="Subtitle.TLabel",
        ).pack(side="right")

    def _build_overview(self):
        self.overview_tab.columnconfigure(0, weight=1)
        self.overview_tab.columnconfigure(1, weight=1)
        self.overview_tab.rowconfigure(1, weight=1)

        control = ttk.LabelFrame(self.overview_tab, text="Server control", padding=14)
        control.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(0, 10))
        details = ttk.LabelFrame(self.overview_tab, text="Live status", padding=14)
        details.grid(row=0, column=1, sticky="nsew", padx=(8, 0), pady=(0, 10))

        labels = ("Mode", "Bind address", "Port", "Waitress threads")
        for row, label in enumerate(labels):
            ttk.Label(control, text=label).grid(row=row, column=0, sticky="w", pady=4)
        self.mode_box = ttk.Combobox(
            control,
            textvariable=self.mode_var,
            state="readonly",
            values=("development", "production"),
            width=22,
        )
        self.mode_box.grid(row=0, column=1, sticky="ew", pady=4)
        self.mode_box.bind("<<ComboboxSelected>>", self._mode_changed)
        self.host_box = ttk.Combobox(
            control,
            textvariable=self.host_var,
            state="readonly",
            values=("127.0.0.1", "0.0.0.0"),
            width=22,
        )
        self.host_box.grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Spinbox(control, from_=1, to=65535, textvariable=self.port_var, width=12).grid(
            row=2, column=1, sticky="w", pady=4
        )
        ttk.Spinbox(control, from_=1, to=64, textvariable=self.threads_var, width=12).grid(
            row=3, column=1, sticky="w", pady=4
        )
        control.columnconfigure(1, weight=1)

        button_row = ttk.Frame(control)
        button_row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(14, 4))
        self.start_button = ttk.Button(button_row, text="Start Server", command=self.start_server)
        self.start_button.pack(side="left", padx=(0, 8))
        self.stop_button = ttk.Button(button_row, text="Stop Server", command=self.stop_server)
        self.stop_button.pack(side="left", padx=(0, 8))
        self.open_site_button = ttk.Button(button_row, text="Open Local Site", command=self.open_site)
        self.open_site_button.pack(side="left")

        warning = ttk.Label(
            control,
            text=(
                "Development mode is loopback-only. Production mode uses Waitress and "
                "requires protected environment settings and collected static files."
            ),
            style="Subtitle.TLabel",
            wraplength=430,
            justify="left",
        )
        warning.grid(row=5, column=0, columnspan=2, sticky="w", pady=(12, 0))

        status_rows = (
            ("State", self.status_var),
            ("Owned process PID", self.pid_var),
            ("Local readiness", self.probe_var),
            ("Uptime", self.uptime_var),
        )
        for row, (label, variable) in enumerate(status_rows):
            ttk.Label(details, text=label).grid(row=row, column=0, sticky="w", pady=6)
            ttk.Label(details, textvariable=variable).grid(row=row, column=1, sticky="e", pady=6)
        details.columnconfigure(1, weight=1)
        ttk.Separator(details).grid(row=4, column=0, columnspan=2, sticky="ew", pady=10)
        ttk.Label(
            details,
            text=(
                "Running means the panel owns the process and the local Django login "
                "endpoint responded. It does not prove LAN or HTTPS reachability."
            ),
            style="Subtitle.TLabel",
            wraplength=430,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w")

        quick = ttk.LabelFrame(self.overview_tab, text="Operational summary", padding=14)
        quick.grid(row=1, column=0, columnspan=2, sticky="nsew")
        quick.rowconfigure(0, weight=1)
        quick.columnconfigure(0, weight=1)
        self.summary_text = scrolledtext.ScrolledText(
            quick,
            height=12,
            wrap="word",
            state="disabled",
            font=("Consolas", 10),
        )
        self.summary_text.grid(row=0, column=0, sticky="nsew")

    def _build_logs(self):
        toolbar = ttk.Frame(self.logs_tab)
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Label(toolbar, text="Control and server output", style="Section.TLabel").pack(side="left")
        ttk.Checkbutton(toolbar, text="Pause autoscroll", variable=self.paused_logs).pack(side="right")
        ttk.Button(toolbar, text="Open Log Folder", command=lambda: self.open_folder(LOG_DIRECTORY)).pack(side="right", padx=8)
        ttk.Button(toolbar, text="Clear View", command=self.clear_logs).pack(side="right")
        self.log_text = scrolledtext.ScrolledText(
            self.logs_tab,
            wrap="word",
            state="disabled",
            background="#111827",
            foreground="#d7e0ea",
            insertbackground="white",
            font=("Consolas", 9),
        )
        self.log_text.pack(fill="both", expand=True)
        ttk.Label(
            self.logs_tab,
            text=(
                "Logs may contain local paths or operational details. They remain local "
                "and rotate at 5 MB; do not upload them without review."
            ),
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(8, 0))

    def _build_backups(self):
        path_row = ttk.Frame(self.backups_tab)
        path_row.pack(fill="x", pady=(0, 10))
        ttk.Label(path_row, text="Backup root").pack(side="left")
        ttk.Entry(path_row, textvariable=self.backup_root_var).pack(
            side="left", fill="x", expand=True, padx=8
        )
        ttk.Button(path_row, text="Browse", command=self.choose_backup_root).pack(side="left")
        ttk.Button(path_row, text="Open", command=lambda: self.open_folder(Path(self.backup_root_var.get()))).pack(side="left", padx=(8, 0))

        columns = ("created", "database", "media", "files", "version", "status")
        self.backup_tree = ttk.Treeview(
            self.backups_tab,
            columns=columns,
            show="headings",
            height=12,
            selectmode="browse",
        )
        headings = {
            "created": "Created",
            "database": "Database",
            "media": "Media",
            "files": "Files",
            "version": "Manifest",
            "status": "State",
        }
        widths = {
            "created": 180,
            "database": 90,
            "media": 90,
            "files": 60,
            "version": 70,
            "status": 250,
        }
        for column in columns:
            self.backup_tree.heading(column, text=headings[column])
            self.backup_tree.column(column, width=widths[column], anchor="w")
        self.backup_tree.pack(fill="both", expand=True)
        self.backup_tree.bind("<<TreeviewSelect>>", self._backup_selected)

        ttk.Label(
            self.backups_tab,
            textvariable=self.selected_backup_var,
            style="Subtitle.TLabel",
            wraplength=1000,
        ).pack(fill="x", pady=(8, 8))

        actions = ttk.Frame(self.backups_tab)
        actions.pack(fill="x")
        self.create_backup_button = ttk.Button(actions, text="Create Data Backup", command=self.create_backup)
        self.create_backup_button.pack(side="left", padx=(0, 7))
        self.verify_backup_button = ttk.Button(actions, text="Verify Integrity", command=self.verify_selected_backup)
        self.verify_backup_button.pack(side="left", padx=(0, 7))
        self.drill_button = ttk.Button(actions, text="Create Isolated Restore Drill", command=self.create_restore_drill)
        self.drill_button.pack(side="left", padx=(0, 7))
        self.live_restore_button = ttk.Button(
            actions,
            text="Restore Live Data (Offline)",
            command=self.restore_live_data,
            style="Danger.TButton",
        )
        self.live_restore_button.pack(side="left", padx=(0, 7))
        ttk.Button(actions, text="Refresh", command=self.refresh_backups).pack(side="right")
        ttk.Checkbutton(
            actions,
            text="Verify after creating",
            variable=self.verify_after_backup_var,
        ).pack(side="right", padx=12)

        ttk.Label(
            self.backups_tab,
            text=(
                "A data backup contains SQLite and media only—not source code, Windows, "
                "IIS, or protected environment settings. Live restore always re-verifies "
                "the source, requires the server lock, creates a cold safety backup, and "
                "invalidates restored login sessions."
            ),
            style="Subtitle.TLabel",
            wraplength=1000,
            justify="left",
        ).pack(anchor="w", pady=(12, 0))

    def _build_system(self):
        toolbar = ttk.Frame(self.system_tab)
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Label(toolbar, text="Effective local configuration", style="Section.TLabel").pack(side="left")
        ttk.Button(toolbar, text="Refresh", command=self.refresh_system_details).pack(side="right")
        ttk.Button(toolbar, text="Collect Static Files", command=self.collect_static).pack(side="right", padx=8)
        ttk.Button(toolbar, text="Run Deployment Check", command=self.run_deployment_check).pack(side="right")
        ttk.Button(toolbar, text="Run System Check", command=self.run_system_check).pack(side="right", padx=8)
        self.system_text = scrolledtext.ScrolledText(
            self.system_tab,
            wrap="word",
            state="disabled",
            font=("Consolas", 10),
        )
        self.system_text.pack(fill="both", expand=True)
        ttk.Label(
            self.system_tab,
            text=(
                "Secrets are never displayed. Environment changes are inherited only when "
                "the panel/server process is restarted."
            ),
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(8, 0))

    def current_spec(self):
        try:
            return ServerSpec(
                mode=self.mode_var.get().strip(),
                host=self.host_var.get().strip(),
                port=int(self.port_var.get()),
                threads=int(self.threads_var.get()),
            )
        except ValueError as error:
            raise ValueError("Port and threads must be whole numbers.") from error

    def _mode_changed(self, _event=None):
        if self.mode_var.get() == "development":
            self.host_var.set("127.0.0.1")
        self.save_config()
        self.refresh_system_details()

    def save_config(self):
        try:
            spec = self.current_spec()
        except ValueError:
            return
        save_panel_config(
            {
                **asdict(spec),
                "backup_root": self.backup_root_var.get(),
                "verify_after_backup": self.verify_after_backup_var.get(),
            }
        )

    def emit_log(self, message, kind="INFO"):
        clean = str(message).rstrip()
        if not clean:
            return
        self.logger.info("[%s] %s", kind, clean)
        self.events.put(("log", datetime.now().strftime("%H:%M:%S"), kind, clean))

    def _append_log(self, timestamp, kind, message):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"{timestamp} [{kind}] {message}\n")
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > MAX_VISIBLE_LOG_LINES:
            self.log_text.delete("1.0", f"{line_count - MAX_VISIBLE_LOG_LINES + 200}.0")
        self.log_text.configure(state="disabled")
        if not self.paused_logs.get():
            self.log_text.see("end")

    def clear_logs(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _run_job(self, name, function, on_success=None):
        if self.busy_operation:
            messagebox.showinfo(
                "Operation in progress",
                f"Wait for this operation to finish: {self.busy_operation}",
                parent=self.root,
            )
            return False
        self.busy_operation = name
        self.operation_var.set(name)
        self.progress.start(12)
        self._update_button_states()

        def worker():
            try:
                result = function()
            except Exception as error:
                self.events.put(("job_error", name, error))
            else:
                self.events.put(("job_done", name, result, on_success))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _process_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "log":
                    _, timestamp, kind, message = event
                    self._append_log(timestamp, kind, message)
                elif event[0] == "job_error":
                    _, name, error = event
                    self.busy_operation = None
                    self.progress.stop()
                    self.operation_var.set("Ready")
                    self.emit_log(f"{name} failed: {error}", "ERROR")
                    self.notebook.select(self.logs_tab)
                    messagebox.showerror(name, str(error), parent=self.root)
                    self.refresh_system_details()
                    self._update_button_states()
                elif event[0] == "job_done":
                    _, name, result, callback = event
                    self.busy_operation = None
                    self.progress.stop()
                    self.operation_var.set("Ready")
                    self.emit_log(f"{name} completed.", "INFO")
                    self._update_button_states()
                    if callback:
                        callback(result)
        except queue.Empty:
            pass
        self.root.after(120, self._process_events)

    def _poll_status(self):
        try:
            spec = self.current_spec()
        except ValueError:
            spec = ServerSpec()
        owned = self.supervisor.is_running()
        port_open = port_is_open(spec.port)
        ready, http_status = probe_backend(spec.port) if port_open else (False, None)

        if owned:
            if ready:
                state = "Running"
                detail = f"Panel-managed {self.supervisor.spec.mode} server is responding locally."
                self.probe_var.set(f"Ready (HTTP {http_status})")
            else:
                elapsed = time.monotonic() - (self.supervisor.started_at or time.monotonic())
                state = "Starting" if elapsed < 30 else "Degraded"
                detail = "Owned process is alive, but the local readiness probe is failing."
                self.probe_var.set("No healthy HTTP response")
            self.pid_var.set(str(self.supervisor.pid()))
            elapsed = max(0, int(time.monotonic() - self.supervisor.started_at))
            hours, remainder = divmod(elapsed, 3600)
            minutes, seconds = divmod(remainder, 60)
            self.uptime_var.set(f"{hours:02d}:{minutes:02d}:{seconds:02d}")
        elif port_open:
            state = "Port conflict"
            detail = f"Port {spec.port} is used by a process this panel does not own."
            self.pid_var.set("Unowned")
            self.probe_var.set(f"HTTP {http_status}" if http_status else "TCP listener only")
            self.uptime_var.set("Unknown")
        else:
            state = "Stopped"
            detail = "No panel-managed server process or listener on the selected port."
            self.pid_var.set("—")
            self.probe_var.set("Not responding")
            self.uptime_var.set("—")

        if self.busy_operation == "Starting server":
            state = "Starting"
            detail = "Running preflight checks and waiting for local readiness."
        elif self.busy_operation == "Stopping server":
            state = "Stopping"
            detail = "Waiting for the owned server process to exit."
        self.set_status(state, detail)
        self._update_button_states()
        self.root.after(900, self._poll_status)

    def set_status(self, state, detail):
        self.status_var.set(state)
        self.status_detail_var.set(detail)
        self.header_status.configure(
            style=self.STATUS_STYLES.get(state, "Status.Neutral.TLabel")
        )

    def _update_button_states(self):
        busy = bool(self.busy_operation)
        running = self.supervisor.is_running()
        try:
            spec = self.current_spec()
            conflict = port_is_open(spec.port) and not running
        except ValueError:
            conflict = True
        self.start_button.configure(state="disabled" if busy or running or conflict else "normal")
        self.stop_button.configure(state="normal" if running and not busy else "disabled")
        backup_state = "disabled" if busy else "normal"
        self.create_backup_button.configure(state=backup_state)
        selection = self.selected_backup()
        selected_usable = selection is not None and selection.usable
        selected_any = selection is not None
        self.verify_backup_button.configure(
            state="normal" if selected_any and not busy else "disabled"
        )
        self.drill_button.configure(
            state="normal" if selected_any and not busy else "disabled"
        )
        self.live_restore_button.configure(
            state="normal"
            if selected_usable and not busy and not running and not conflict
            else "disabled"
        )

    def start_server(self):
        try:
            spec = self.current_spec()
            validate_server_spec(spec)
        except ValueError as error:
            messagebox.showerror("Cannot start server", str(error), parent=self.root)
            return
        if spec.mode == "production" and spec.host == "0.0.0.0":
            proceed = messagebox.askyesno(
                "Expose Waitress to the LAN?",
                "Binding to 0.0.0.0 exposes Waitress on all IPv4 interfaces.\n\n"
                "Continue only for a reviewed direct-LAN setup. HTTPS through a local "
                "reverse proxy should normally bind to 127.0.0.1. Continue?",
                icon="warning",
                parent=self.root,
            )
            if not proceed:
                return
        self.save_config()
        self.notebook.select(self.logs_tab)
        self._run_job(
            "Starting server",
            lambda: self.supervisor.start(spec, self.emit_log),
            lambda pid: messagebox.showinfo(
                "Server started",
                f"The local backend is responding. Owned PID: {pid}",
                parent=self.root,
            ),
        )

    def stop_server(self, exit_after=False):
        if not self.supervisor.is_running():
            if exit_after:
                self._destroy()
            return
        proceed = messagebox.askyesno(
            "Stop server",
            "Stopping can interrupt active requests. Stop the panel-managed server now?",
            icon="warning",
            parent=self.root,
        )
        if not proceed:
            self.exit_after_stop = False
            return
        self.exit_after_stop = exit_after

        def completed(stopped):
            if not stopped:
                force = messagebox.askyesno(
                    "Server did not stop",
                    "The owned process did not exit within 10 seconds. Force it to stop?",
                    icon="warning",
                    parent=self.root,
                )
                if force:
                    self._run_job(
                        "Force stopping server",
                        self.supervisor.force_stop,
                        lambda _result: self._after_stop(),
                    )
                return
            self._after_stop()

        self._run_job("Stopping server", self.supervisor.stop, completed)

    def _after_stop(self):
        if self.exit_after_stop:
            self._destroy()

    def open_site(self):
        try:
            port = self.current_spec().port
        except ValueError as error:
            messagebox.showerror("Invalid port", str(error), parent=self.root)
            return
        webbrowser.open(browser_url(port))

    def choose_backup_root(self):
        selected = filedialog.askdirectory(
            title="Choose backup parent directory",
            initialdir=self.backup_root_var.get() or str(PROJECT_ROOT),
            mustexist=False,
            parent=self.root,
        )
        if selected:
            self.backup_root_var.set(selected)
            self.save_config()
            self.refresh_backups()
            self.refresh_system_details()

    def refresh_backups(self):
        root = Path(self.backup_root_var.get()).expanduser()
        records = discover_backups(root)
        self.backup_tree.delete(*self.backup_tree.get_children())
        self.backup_records.clear()
        for index, record in enumerate(records):
            item = f"backup-{index}"
            self.backup_records[item] = record
            self.backup_tree.insert(
                "",
                "end",
                iid=item,
                values=(
                    display_datetime(record.created_at),
                    human_bytes(record.database_bytes),
                    human_bytes(record.media_bytes),
                    record.media_files,
                    record.manifest_version,
                    record.status,
                ),
            )
        if records:
            self.backup_tree.selection_set("backup-0")
            self.backup_tree.focus("backup-0")
            self._backup_selected()
        else:
            self.selected_backup_var.set("No completed backup manifests found in this root.")
        self._update_button_states()

    def selected_backup(self):
        selection = self.backup_tree.selection()
        return self.backup_records.get(selection[0]) if selection else None

    def _backup_selected(self, _event=None):
        record = self.selected_backup()
        if not record:
            self.selected_backup_var.set("Select a backup to see details.")
        else:
            self.selected_backup_var.set(
                f"{record.path}  |  {record.status}  |  "
                f"Total data: {human_bytes(record.database_bytes + record.media_bytes)}"
            )
        self._update_button_states()

    def _backup_root(self):
        value = self.backup_root_var.get().strip()
        if not value:
            raise ValueError("Choose a backup root.")
        root = Path(value).expanduser().resolve()
        try:
            root.relative_to(PROJECT_ROOT)
        except ValueError:
            return root
        try:
            root.relative_to(DEFAULT_BACKUP_ROOT.resolve())
        except ValueError as error:
            raise ValueError(
                "A backup stored inside the project must be under the ignored "
                f"backup directory: {DEFAULT_BACKUP_ROOT}"
            ) from error
        return root

    def create_backup(self):
        try:
            root = self._backup_root()
        except ValueError as error:
            messagebox.showerror("Backup", str(error), parent=self.root)
            return
        root.mkdir(parents=True, exist_ok=True)
        database_drive = Path(PROJECT_ROOT / "db.sqlite3").drive.lower()
        same_drive = database_drive and root.drive.lower() == database_drive
        if same_drive:
            proceed = messagebox.askyesno(
                "Same-disk backup",
                "This backup root is on the same drive as the live database. It is useful "
                "for local recovery but is not an off-server disaster-recovery copy.\n\n"
                "Create it anyway?",
                icon="warning",
                parent=self.root,
            )
            if not proceed:
                return
        command = [str(PYTHON), str(MANAGE_PY), "backup_institute", "--output", str(root)]

        def completed(_output):
            self.refresh_backups()
            self.refresh_system_details()
            record = self.selected_backup()
            if self.verify_after_backup_var.get() and record:
                self.root.after(100, self.verify_selected_backup)
            else:
                messagebox.showinfo(
                    "Backup created",
                    "Data backup created. Verification is a separate operation.",
                    parent=self.root,
                )

        self._run_job(
            "Creating data backup",
            lambda: run_streaming_command(command, self.emit_log),
            completed,
        )

    def verify_selected_backup(self):
        record = self.selected_backup()
        if not record:
            return
        command = [
            str(PYTHON),
            str(MANAGE_PY),
            "verify_institute_backup",
            str(record.path),
        ]
        self._run_job(
            "Verifying backup integrity",
            lambda: run_streaming_command(command, self.emit_log),
            lambda _output: messagebox.showinfo(
                "Backup verified",
                "The backup passed checksum, SQLite, row-count, media-inventory, "
                "and isolated-copy verification. Re-verify immediately before recovery.",
                parent=self.root,
            ),
        )

    def create_restore_drill(self):
        record = self.selected_backup()
        if not record:
            return
        parent = filedialog.askdirectory(
            title="Choose parent for retained restore drill",
            initialdir=str(record.path.parent),
            mustexist=True,
            parent=self.root,
        )
        if not parent:
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        destination = Path(parent) / f"restore_drill_{stamp}"
        command = [
            str(PYTHON),
            str(MANAGE_PY),
            "verify_institute_backup",
            str(record.path),
            "--restore-to",
            str(destination),
        ]
        self._run_job(
            "Creating isolated restore drill",
            lambda: run_streaming_command(command, self.emit_log),
            lambda _output: messagebox.showinfo(
                "Restore drill created",
                f"Verified isolated copy created at:\n{destination}\n\n"
                "The live database and media were not changed.",
                parent=self.root,
            ),
        )

    def restore_live_data(self):
        record = self.selected_backup()
        if not record or not record.usable:
            return
        if self.supervisor.is_running():
            messagebox.showerror(
                "Stop server first",
                "Stop the panel-managed server before live recovery.",
                parent=self.root,
            )
            return
        try:
            spec = self.current_spec()
        except ValueError as error:
            messagebox.showerror("Restore", str(error), parent=self.root)
            return
        if port_is_open(spec.port):
            messagebox.showerror(
                "External listener detected",
                f"Port {spec.port} is still in use by a process this panel does not own. "
                "Stop every application server and worker before recovery.",
                parent=self.root,
            )
            return
        pending = pending_recovery_directories(PROJECT_ROOT)
        if pending:
            messagebox.showerror(
                "Recovery workspace requires review",
                "A previous recovery workspace exists. Keep the server stopped and review:\n\n"
                + "\n".join(str(path) for path in pending),
                parent=self.root,
            )
            return
        warning = (
            "OFFLINE LIVE DATA RESTORE\n\n"
            f"Source: {record.path}\n"
            f"Backup created: {display_datetime(record.created_at)}\n"
            f"Live database: {PROJECT_ROOT / 'db.sqlite3'}\n"
            f"Live media: {PROJECT_ROOT / 'media'}\n\n"
            "Before continuing, stop IIS/reverse-proxy traffic, Waitress services, "
            "Task Scheduler jobs, and every process that can access this project.\n\n"
            "The command will re-verify the backup, require matching migration history, "
            "create and verify a cold pre-restore safety backup, stage both payloads, "
            "swap them offline, validate the result, invalidate restored login sessions, "
            "and roll back on an ordinary failure. Power loss during filesystem swaps "
            "still requires manual recovery from the safety backup.\n\n"
            "Continue to typed confirmation?"
        )
        if not messagebox.askyesno(
            "Restore live institute data?", warning, icon="warning", parent=self.root
        ):
            return
        confirmation = simpledialog.askstring(
            "Type confirmation",
            f'Type exactly: {RESTORE_CONFIRMATION}',
            parent=self.root,
        )
        if confirmation != RESTORE_CONFIRMATION:
            messagebox.showerror(
                "Restore cancelled",
                "The confirmation phrase did not match. No restore was started.",
                parent=self.root,
            )
            return
        try:
            safety_root = self._backup_root()
        except ValueError as error:
            messagebox.showerror("Restore", str(error), parent=self.root)
            return
        command = [
            str(PYTHON),
            str(MANAGE_PY),
            "restore_institute_backup",
            str(record.path),
            "--safety-output",
            str(safety_root),
            "--confirm",
            RESTORE_CONFIRMATION,
        ]

        def completed(_output):
            self.refresh_backups()
            self.refresh_system_details()
            messagebox.showinfo(
                "Live data restored",
                "The restored database and media passed offline validation. Restored "
                "sessions were invalidated. Review the logs and business totals, then "
                "start the server and perform a smoke test.",
                parent=self.root,
            )

        self.notebook.select(self.logs_tab)
        self._run_job(
            "Restoring live data offline",
            lambda: run_streaming_command(command, self.emit_log),
            completed,
        )

    def run_system_check(self):
        command = [str(PYTHON), str(MANAGE_PY), "check"]
        self.notebook.select(self.logs_tab)
        self._run_job(
            "Running Django system check",
            lambda: run_streaming_command(command, self.emit_log),
            lambda _output: messagebox.showinfo(
                "System check", "Django system checks completed.", parent=self.root
            ),
        )

    def run_deployment_check(self):
        command = [str(PYTHON), str(MANAGE_PY), "check", "--deploy"]
        self.notebook.select(self.logs_tab)
        self._run_job(
            "Running deployment check",
            lambda: run_streaming_command(command, self.emit_log),
            lambda _output: messagebox.showinfo(
                "Deployment check",
                "Deployment checks completed. Review all warnings in the log; an exit "
                "code of zero does not mean warnings are absent.",
                parent=self.root,
            ),
        )

    def collect_static(self):
        if self.supervisor.is_running():
            messagebox.showerror(
                "Stop server first",
                "Stop the panel-managed server before replacing collected static assets.",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "Collect static files",
            "Replace the generated staticfiles directory from the authored assets?",
            parent=self.root,
        ):
            return
        command = [str(PYTHON), str(MANAGE_PY), "collectstatic", "--noinput"]
        self.notebook.select(self.logs_tab)
        self._run_job(
            "Collecting static files",
            lambda: run_streaming_command(command, self.emit_log),
            lambda _output: self.refresh_system_details(),
        )

    def refresh_system_details(self):
        try:
            import django

            django_version = django.get_version()
        except ImportError:
            django_version = "Not installed"
        database = PROJECT_ROOT / "db.sqlite3"
        database_size = database.stat().st_size if database.is_file() else 0
        database_modified = (
            datetime.fromtimestamp(database.stat().st_mtime).strftime("%d %b %Y, %I:%M:%S %p")
            if database.is_file()
            else "Missing"
        )
        media_size, media_files = directory_size_and_count(PROJECT_ROOT / "media")
        static_manifest = PROJECT_ROOT / "staticfiles" / "staticfiles.json"
        backup_root = Path(self.backup_root_var.get()).expanduser()
        try:
            free = shutil.disk_usage(backup_root if backup_root.exists() else backup_root.parent).free
            free_display = human_bytes(free)
        except OSError:
            free_display = "Unknown"
        records = discover_backups(backup_root)
        newest = records[0] if records else None
        secret = os.environ.get("INSTITUTE_SECRET_KEY", "").strip()
        secret_status = "Configured" if len(secret) >= 50 else ("Invalid/short" if secret else "Missing")
        owner = current_lock_owner()
        owner_text = (
            f"{owner.get('operation')} (PID {owner.get('pid')})" if owner else "No recorded owner"
        )
        pending = pending_recovery_directories(PROJECT_ROOT)
        details = [
            "RUNTIME",
            f"  Windows account       : {getpass.getuser()}",
            f"  Operating system      : {platform.platform()}",
            f"  Python                : {platform.python_version()} ({PYTHON})",
            f"  Django                : {django_version}",
            f"  Tk                    : {self.root.tk.call('info', 'patchlevel')}",
            f"  Project root          : {PROJECT_ROOT}",
            "",
            "EFFECTIVE ENVIRONMENT",
            f"  Environment           : {os.environ.get('INSTITUTE_ENVIRONMENT', 'development')}",
            f"  Debug                 : {os.environ.get('INSTITUTE_DEBUG', '(development default)')}",
            f"  Allowed hosts         : {os.environ.get('INSTITUTE_ALLOWED_HOSTS', '127.0.0.1,localhost')}",
            f"  Secret key            : {secret_status}",
            f"  Secure SSL redirect   : {os.environ.get('INSTITUTE_SECURE_SSL', 'False')}",
            f"  Trust forwarded proto : {os.environ.get('INSTITUTE_TRUST_X_FORWARDED_PROTO', 'False')}",
            f"  Waitress trusted proxy: {os.environ.get('INSTITUTE_WAITRESS_TRUSTED_PROXY', '(not set)')}",
            f"  Session timeout       : {os.environ.get('INSTITUTE_SESSION_TIMEOUT', '28800')} seconds",
            "",
            "LIVE DATA",
            f"  Database              : {database}",
            f"  Database size         : {human_bytes(database_size)}",
            f"  Database modified     : {database_modified}",
            f"  Media                 : {human_bytes(media_size)} across {media_files} file(s)",
            f"  Static manifest       : {'Ready' if static_manifest.is_file() else 'Missing'}",
            "",
            "BACKUP AND RECOVERY",
            f"  Backup root           : {backup_root}",
            f"  Free space            : {free_display}",
            f"  Latest backup         : {display_datetime(newest.created_at) if newest else 'None found'}",
            f"  Shared lock           : {owner_text}",
            f"  Recovery workspaces   : {len(pending)}",
        ]
        if pending:
            details.extend(f"    REVIEW: {path}" for path in pending)
        try:
            spec = self.current_spec()
            if spec.mode == "production":
                issues = production_preflight_issues(spec)
                details.extend(["", "PRODUCTION PREFLIGHT"])
                if issues:
                    details.extend(f"  - {issue}" for issue in issues)
                else:
                    details.append("  No file/environment preflight blockers detected.")
        except ValueError as error:
            details.extend(["", "CONFIGURATION ERROR", f"  {error}"])

        text = "\n".join(details)
        self.system_text.configure(state="normal")
        self.system_text.delete("1.0", "end")
        self.system_text.insert("1.0", text)
        self.system_text.configure(state="disabled")
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", "end")
        self.summary_text.insert(
            "1.0",
            "\n".join(
                [
                    f"Database       {human_bytes(database_size)}  |  modified {database_modified}",
                    f"Protected media {human_bytes(media_size)}  |  {media_files} file(s)",
                    f"Static assets  {'ready' if static_manifest.is_file() else 'MISSING'}",
                    f"Latest backup  {display_datetime(newest.created_at) if newest else 'none found'}",
                    f"Backup free    {free_display}",
                    f"Recovery state {'review required' if pending else 'no pending workspace'}",
                    "",
                    "Use Backup & Restore to create and verify data backups. Keep a verified,",
                    "encrypted copy off the server; local same-disk backups are not disaster recovery.",
                ]
            ),
        )
        self.summary_text.configure(state="disabled")

    def open_folder(self, path):
        path = Path(path).expanduser()
        try:
            path.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(path)  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as error:
            messagebox.showerror("Open folder", str(error), parent=self.root)

    def on_close(self):
        if self.busy_operation:
            messagebox.showinfo(
                "Operation in progress",
                f"Wait for this operation to finish before closing: {self.busy_operation}",
                parent=self.root,
            )
            return
        if self.supervisor.is_running():
            self.stop_server(exit_after=True)
            return
        self._destroy()

    def _destroy(self):
        self.save_config()
        self.emit_log("Institute Server Control Panel closed.", "INFO")
        self.root.destroy()


def main():
    root = Tk()
    InstituteControlPanel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
