from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from persistence import CURRENT_SCHEMA_VERSION, PersistenceUnitOfWork
from persistence.errors import PersistenceConfigurationError
from persistence.sqlite_safety import (
    SQLiteSafetyError,
    create_watermarked_online_backup,
    reject_recovery_only_database,
    verify_database_watermark,
)
from persistence.sqlite_store import SQLiteDatabaseBinding, inspect_sqlite_database
from runtime_paths import (
    RuntimePathError,
    fingerprint_path,
    physical_file_identity,
    resolve_database_path,
    resolve_database_source_mode,
)

DEFAULT_STARTUP_TIMEOUTS = {"backend": 30.0, "frontend": 60.0}
HEALTH_CHECK_INTERVAL_SECONDS = 2.0
HEALTH_FAILURE_LIMIT = 2
MAX_RESTARTS = 3
RESTART_BACKOFF_SECONDS = 0.5
DUPLICATE_STARTUP_WAIT_SECONDS = 10.0
DATABASE_BACKUP_INTERVAL_SECONDS = 300.0


class StudioError(RuntimeError):
    """Raised for a clear, user-actionable Studio startup failure."""


class StudioCleanupError(StudioError):
    """Raised when an owned child process cannot be confirmed stopped."""


def _is_windows() -> bool:
    return os.name == "nt"


@dataclass(frozen=True)
class StudioConfig:
    repository_root: Path
    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    frontend_host: str = "127.0.0.1"
    frontend_port: int = 3000
    db_path: str | Path | None = None
    no_browser: bool = False
    development: bool = False
    open_api_docs: bool = False


def is_port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            # WHY: On Windows, SO_REUSEADDR can allow this probe to bind over an active listener.
            listener.bind((host, port))
        except OSError:
            return False
    return True


def find_node_executable() -> str | None:
    return shutil.which("node") or shutil.which("node.exe")


def build_backend_command(config: StudioConfig) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "web.app:create_production_app",
        "--factory",
        "--host",
        config.backend_host,
        "--port",
        str(config.backend_port),
    ]
    if config.development:
        command.append("--reload")
        command.extend(["--reload-dir", str(config.repository_root / "src")])
    return command


def build_frontend_command(config: StudioConfig, node_executable: str) -> list[str]:
    script = "dev" if config.development else "start"
    next_cli = config.repository_root / "web" / "node_modules" / "next" / "dist" / "bin" / "next"
    return [
        node_executable,
        str(next_cli),
        script,
        "--hostname",
        config.frontend_host,
        "--port",
        str(config.frontend_port),
    ]


def build_child_environment(
    config: StudioConfig,
    *,
    instance_id: str | None = None,
    database_file_identity: str | None = None,
) -> dict[str, str]:
    environment = os.environ.copy()
    environment["BACKEND_API_URL"] = f"http://{config.backend_host}:{config.backend_port}"
    # Resolve once in the launcher and pass the same absolute path to the
    # backend. Child processes may have a different app-data environment.
    resolved_database_path = resolve_database_path(config.db_path).absolute()
    environment["GAME_AI_AGENT_DB_PATH"] = str(resolved_database_path)
    if database_file_identity:
        environment["GAME_AI_AGENT_DB_FILE_IDENTITY"] = database_file_identity
    environment["GAME_AI_AGENT_STUDIO_INSTANCE_ID"] = instance_id or uuid4().hex
    environment["GAME_AI_AGENT_STUDIO_PROJECT_FINGERPRINT"] = fingerprint_path(
        config.repository_root.resolve()
    )
    environment["GAME_AI_AGENT_DB_SOURCE_MODE"] = resolve_database_source_mode(config.db_path)
    source_root = str(config.repository_root / "src")
    repository_root = str(config.repository_root)
    # The read-only calculator reuses candidate formulas in the root experiments package.
    environment["PYTHONPATH"] = os.pathsep.join(
        path
        for path in (source_root, repository_root, environment.get("PYTHONPATH"))
        if path
    )
    return environment


def _validate_existing_database(database_path: Path) -> SQLiteDatabaseBinding:
    """Inspect the selected existing database before launching child services."""

    try:
        binding = inspect_sqlite_database(database_path)
    except PersistenceConfigurationError as error:
        raise StudioError(
            "Configured Studio database is missing or cannot be identified read-only; "
            "startup did not create or select another database."
        ) from error
    if binding.schema_version != CURRENT_SCHEMA_VERSION:
        raise StudioError(
            "Configured Studio database schema is not current; no automatic migration was attempted."
        )
    return binding


def _validate_database_safety_configuration(
    database_path: Path,
) -> tuple[Path | None, Path | None]:
    """Require a production watermark and backup directory as one opt-in pair."""

    watermark_value = os.environ.get("GAME_AI_AGENT_DB_WATERMARK_PATH")
    backup_directory_value = os.environ.get("GAME_AI_AGENT_DB_BACKUP_DIRECTORY")
    if bool(watermark_value) != bool(backup_directory_value):
        raise StudioError(
            "Database safety requires both GAME_AI_AGENT_DB_WATERMARK_PATH and "
            "GAME_AI_AGENT_DB_BACKUP_DIRECTORY; startup stopped without changing the database."
        )
    if not watermark_value:
        return None, None
    watermark_path = Path(watermark_value)
    try:
        verify_database_watermark(
            database_path,
            watermark_path,
            require_production_eligible=True,
        )
    except SQLiteSafetyError as error:
        raise StudioError(
            "Configured Studio database does not match its production recovery watermark; "
            "startup stopped before launching services."
        ) from error
    return watermark_path, Path(backup_directory_value)


class _OwnedProcessJob:
    """Windows job object that kills only this launcher's children when it dies.

    WHY: a monitor loop cannot outlive its own process. Without a kernel-level
    ownership boundary, `taskkill /PID launcher /F` leaves a healthy but
    unmanaged backend/frontend pair that holds the ports and blocks restart.
    Children (and their descendants) join the job; closing the last handle
    terminates the whole tree. External processes are never assigned.
    """

    def __init__(self) -> None:
        self._handle = None
        self._kernel32 = None

    def create(self) -> bool:
        if not _is_windows():
            return False
        try:
            import ctypes
            from ctypes import wintypes

            class _BasicLimits(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class _IoCounters(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_ulonglong),
                    ("WriteOperationCount", ctypes.c_ulonglong),
                    ("OtherOperationCount", ctypes.c_ulonglong),
                    ("ReadTransferCount", ctypes.c_ulonglong),
                    ("WriteTransferCount", ctypes.c_ulonglong),
                    ("OtherTransferCount", ctypes.c_ulonglong),
                ]

            class _ExtendedLimits(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _BasicLimits),
                    ("IoInfo", _IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            kernel32.SetInformationJobObject.restype = wintypes.BOOL
            kernel32.SetInformationJobObject.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ]
            kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
            kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

            handle = kernel32.CreateJobObjectW(None, None)
            if not handle:
                return False
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(
                handle, 9, ctypes.byref(limits), ctypes.sizeof(limits),  # JobObjectExtendedLimitInformation
            ):
                kernel32.CloseHandle(handle)
                return False
            self._kernel32 = kernel32
            self._handle = handle
            return True
        except (OSError, AttributeError, ValueError):
            return False

    def assign(self, process: subprocess.Popen[bytes]) -> bool:
        if self._kernel32 is None or not self._handle:
            return False
        # Only the exact Popen PID is opened; this never touches a foreign process.
        handle = self._kernel32.OpenProcess(0x0100 | 0x0001, False, process.pid)  # SET_QUOTA | TERMINATE
        if not handle:
            return False
        try:
            return bool(self._kernel32.AssignProcessToJobObject(self._handle, handle))
        finally:
            self._kernel32.CloseHandle(handle)

    def close(self) -> None:
        if self._kernel32 is not None and self._handle:
            self._kernel32.CloseHandle(self._handle)
        self._handle = None
        self._kernel32 = None


class _StudioInstanceLock:
    """Hold one cross-process lifecycle lock and expose a safe instance manifest."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._stream = None
        self._locked = False

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = self.path.open("a+b")
        self._stream.seek(0, os.SEEK_END)
        if self._stream.tell() == 0:
            self._stream.write(b"\0")
            self._stream.flush()
        self._stream.seek(0)
        try:
            if _is_windows():
                import msvcrt

                msvcrt.locking(self._stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError):
            self._stream.close()
            self._stream = None
            return False
        self._locked = True
        return True

    def write_manifest(self, manifest: dict[str, object]) -> None:
        if not self._locked or self._stream is None:
            raise StudioError("Studio lifecycle lock is not held.")
        manifest_path = self.path.with_suffix(".json")
        temporary_path = manifest_path.with_name(
            f"{manifest_path.name}.{os.getpid()}.tmp"
        )
        encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
        try:
            with temporary_path.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_path, manifest_path)
        except OSError:
            temporary_path.unlink(missing_ok=True)
            raise

    def release(self) -> None:
        if self._stream is None:
            return
        try:
            if self._locked:
                self._stream.seek(0)
                if _is_windows():
                    import msvcrt

                    msvcrt.locking(self._stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self._stream.fileno(), fcntl.LOCK_UN)
        finally:
            self._locked = False
            self._stream.close()
            self._stream = None


def _read_instance_manifest(path: Path) -> dict[str, object] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _instance_lock_path(config: StudioConfig) -> Path:
    project = fingerprint_path(config.repository_root.resolve())[:16]
    return Path(tempfile.gettempdir()) / (
        f"game-ai-agent-studio-{project}-{config.backend_port}-{config.frontend_port}.lock"
    )


def _popen(command: list[str], *, cwd: Path, environment: dict[str, str]) -> subprocess.Popen[bytes]:
    if _is_windows():
        return subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            shell=False,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    return subprocess.Popen(command, cwd=cwd, env=environment, shell=False, start_new_session=True)


def _wait_for_url(process: subprocess.Popen[bytes], url: str, timeout: float, label: str) -> None:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        exit_code = process.poll()
        if exit_code is not None:
            raise StudioError(f"{label} exited before readiness with code {exit_code}.")
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if 200 <= response.status < 300:
                    return
                last_error = f"HTTP {response.status}"
        except urllib.error.HTTPError as error:
            last_error = f"HTTP {error.code}"
        except (OSError, urllib.error.URLError) as error:
            last_error = str(error)
        time.sleep(0.25)
    raise StudioError(f"Timed out waiting for {label} readiness at {url}: {last_error}")


def _request_json(url: str) -> tuple[int | None, dict[str, object] | None, str]:
    """Read a local JSON response while retaining HTTP and transport failures."""

    try:
        with urllib.request.urlopen(url, timeout=1) as response:
            status = response.status
            body = response.read()
    except urllib.error.HTTPError as error:
        status = error.code
        body = error.read()
    except (OSError, urllib.error.URLError) as error:
        return None, None, str(error)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None, f"HTTP {status} with a non-JSON response"
    if not isinstance(payload, dict):
        return status, None, f"HTTP {status} with an invalid JSON object"
    return status, payload, f"HTTP {status}"


def _readiness_matches(url: str, identity: dict[str, object]) -> tuple[bool, str]:
    status, payload, detail = _request_json(url)
    if status != 200 or payload is None:
        return False, detail
    if payload.get("ready") is not True:
        return False, "backend reports not ready"
    for field in (
        "service_instance_id",
        "project_fingerprint",
        "database_file_identity",
    ):
        if payload.get(field) != identity.get(field):
            return False, f"{field} does not match the managed instance"
    return True, detail


def _studio_page_ready(url: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=1) as response:
            return 200 <= response.status < 300, f"HTTP {response.status}"
    except urllib.error.HTTPError as error:
        return False, f"HTTP {error.code}"
    except (OSError, urllib.error.URLError) as error:
        return False, str(error)


def _wait_for_readiness(
    process: subprocess.Popen[bytes],
    url: str,
    timeout: float,
    label: str,
    identity: dict[str, object],
) -> None:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        exit_code = process.poll()
        if exit_code is not None:
            raise StudioError(f"{label} exited before readiness with code {exit_code}.")
        ready, last_error = _readiness_matches(url, identity)
        if ready:
            return
        time.sleep(0.25)
    raise StudioError(f"Timed out waiting for {label} readiness at {url}: {last_error}")


def _expected_instance_identity(
    config: StudioConfig,
    *,
    instance_id: str,
    database_binding: SQLiteDatabaseBinding,
) -> dict[str, object]:
    return {
        "service_instance_id": instance_id,
        "project_fingerprint": fingerprint_path(config.repository_root.resolve()),
        "database_fingerprint": fingerprint_path(database_binding.opened_path),
        "database_file_identity": database_binding.physical_file_identity,
    }


def _manifest_matches_config(
    manifest: dict[str, object],
    config: StudioConfig,
    database_path: Path,
) -> bool:
    try:
        configured_file_identity = physical_file_identity(database_path)
    except (OSError, RuntimePathError):
        return False
    return (
        manifest.get("project_fingerprint") == fingerprint_path(config.repository_root.resolve())
        and manifest.get("database_file_identity") == configured_file_identity
        and manifest.get("backend_host") == config.backend_host
        and manifest.get("backend_port") == config.backend_port
        and manifest.get("frontend_host") == config.frontend_host
        and manifest.get("frontend_port") == config.frontend_port
        and isinstance(manifest.get("service_instance_id"), str)
    )


def _wait_for_matching_instance(
    config: StudioConfig,
    manifest: dict[str, object],
    *,
    backend_url: str,
    frontend_url: str,
    timeout: float,
) -> bool:
    if not _manifest_matches_config(manifest, config, resolve_database_path(config.db_path)):
        return False
    identity = {
        "service_instance_id": manifest["service_instance_id"],
        "project_fingerprint": manifest["project_fingerprint"],
        "database_fingerprint": manifest["database_fingerprint"],
        "database_file_identity": manifest["database_file_identity"],
    }
    deadline = time.monotonic() + timeout
    last_state = "services are still starting"
    while time.monotonic() < deadline:
        backend_ready, backend_detail = _readiness_matches(
            f"{backend_url}/api/system/readiness", identity
        )
        frontend_ready, frontend_detail = _readiness_matches(
            f"{frontend_url}/api/system/readiness", identity
        )
        page_ready, page_detail = _studio_page_ready(f"{frontend_url}/studio")
        if backend_ready and frontend_ready and page_ready:
            return True
        last_state = (
            f"backend={backend_detail}, frontend proxy={frontend_detail}, "
            f"Studio page={page_detail}"
        )
        time.sleep(0.25)
    print(f"Studio duplicate check did not find the same ready instance: {last_state}")
    return False


def _open_studio_url(config: StudioConfig, studio_url: str, *, already_running: bool) -> None:
    """Open the requested pages after new or reused services have passed readiness."""
    if config.no_browser:
        if already_running:
            print(f"Studio is already running at {studio_url}")
        return
    urls = []
    if config.open_api_docs:
        urls.append(f"http://{config.backend_host}:{config.backend_port}/docs")
    # Keep Studio in the foreground when the optional API docs page is opened.
    urls.append(studio_url)
    for url in urls:
        try:
            opened = webbrowser.open(url)
        except webbrowser.Error as error:
            raise StudioError(f"Studio is ready, but the browser could not open {url}: {error}") from error
        if not opened:
            raise StudioError(f"Studio is ready, but the browser could not open {url}.")
    if already_running:
        print(f"Studio is already running. Opened {', '.join(urls)}")


def _terminate(process: subprocess.Popen[bytes] | None) -> str | None:
    if process is None or process.poll() is not None:
        return None
    try:
        if _is_windows():
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            killpg = getattr(os, "killpg")
            killpg(process.pid, signal.SIGTERM)
    except (OSError, ValueError):
        process.terminate()
    try:
        process.wait(timeout=5)
        return None
    except subprocess.TimeoutExpired:
        pass
    if _is_windows():
        # WHY: direct Node/Python children are owned by this launcher. taskkill is
        # a bounded process-tree fallback only for that exact Popen PID.
        try:
            result = subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
        except OSError as error:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                return f"owned child PID {process.pid} did not exit after taskkill failed: {error}"
            return None
        if result.returncode != 0:
            print(
                f"Shutdown: taskkill failed for owned child PID {process.pid} "
                f"with exit code {result.returncode}: {result.stderr.strip()}"
            )
            try:
                process.kill()
            except OSError as error:
                return f"could not stop owned child PID {process.pid}: {error}"
    else:
        try:
            killpg = getattr(os, "killpg")
            killpg(process.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        except (OSError, ValueError):
            process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        return f"owned child PID {process.pid} did not exit after forced cleanup"
    return None


def _shutdown_children(
    frontend: subprocess.Popen[bytes] | None,
    backend: subprocess.Popen[bytes] | None,
) -> list[str]:
    failures = []
    for process in (frontend, backend):
        failure = _terminate(process)
        if failure is not None:
            failures.append(failure)
    return failures


def _start_owned_services(
    config: StudioConfig,
    *,
    root: Path,
    web_root: Path,
    node: str,
    environment: dict[str, str],
    identity: dict[str, object],
    manifest: dict[str, object],
    lock: _StudioInstanceLock,
    job: _OwnedProcessJob | None = None,
) -> tuple[subprocess.Popen[bytes], subprocess.Popen[bytes]]:
    backend_url = f"http://{config.backend_host}:{config.backend_port}"
    frontend_url = f"http://{config.frontend_host}:{config.frontend_port}"
    backend = None
    frontend = None
    try:
        backend_command = build_backend_command(config)
        print(f"Backend: {' '.join(backend_command)}")
        print("Startup: starting owned backend")
        backend = _popen(backend_command, cwd=root, environment=environment)
        if job is not None and not job.assign(backend):
            print(
                "Warning: could not add the owned backend to the kill-on-close job; "
                "it may survive an abrupt launcher termination.",
                file=sys.stderr,
            )
        _wait_for_readiness(
            backend,
            f"{backend_url}/api/system/readiness",
            DEFAULT_STARTUP_TIMEOUTS["backend"],
            "Backend",
            identity,
        )
        print("Startup: backend ready and database readable")

        frontend_command = build_frontend_command(config, node)
        print(f"Frontend: {' '.join(frontend_command)}")
        print("Startup: starting owned frontend")
        frontend = _popen(frontend_command, cwd=web_root, environment=environment)
        if job is not None and not job.assign(frontend):
            print(
                "Warning: could not add the owned frontend to the kill-on-close job; "
                "it may survive an abrupt launcher termination.",
                file=sys.stderr,
            )
        _wait_for_url(frontend, f"{frontend_url}/studio", DEFAULT_STARTUP_TIMEOUTS["frontend"], "Frontend")
        _wait_for_readiness(
            frontend,
            f"{frontend_url}/api/system/readiness",
            DEFAULT_STARTUP_TIMEOUTS["frontend"],
            "Frontend API proxy",
            identity,
        )
        manifest["backend_pid"] = backend.pid
        manifest["frontend_pid"] = frontend.pid
        lock.write_manifest(manifest)
        print("Startup: Studio frontend and backend are ready")
        return backend, frontend
    except (OSError, StudioError) as error:
        cleanup_failures = _shutdown_children(frontend, backend)
        if cleanup_failures:
            print("Startup cleanup failed: " + "; ".join(cleanup_failures), file=sys.stderr)
            raise StudioCleanupError("Startup cleanup could not stop all owned child processes.") from error
        if isinstance(error, StudioError):
            raise
        raise StudioError(f"Unable to start an owned Studio child process: {error}") from error


def _monitor_owned_services(
    config: StudioConfig,
    *,
    backend: subprocess.Popen[bytes],
    frontend: subprocess.Popen[bytes],
    identity: dict[str, object],
    shutdown_requested: Callable[[], int | None],
    periodic_backup: Callable[[], None] | None = None,
) -> tuple[str | None, int | None]:
    backend_url = f"http://{config.backend_host}:{config.backend_port}"
    frontend_url = f"http://{config.frontend_host}:{config.frontend_port}"
    consecutive_failures = 0
    next_health_check = 0.0
    next_backup = time.monotonic() + DATABASE_BACKUP_INTERVAL_SECONDS
    while True:
        shutdown_code = shutdown_requested()
        if shutdown_code is not None:
            return "shutdown requested", shutdown_code
        backend_exit = backend.poll()
        if backend_exit is not None:
            return f"owned backend exited with code {backend_exit}", None
        frontend_exit = frontend.poll()
        if frontend_exit is not None:
            return f"owned frontend exited with code {frontend_exit}", None
        now = time.monotonic()
        if periodic_backup is not None and now >= next_backup:
            try:
                periodic_backup()
            except (OSError, SQLiteSafetyError) as error:
                return f"required database backup failed: {error}", 1
            next_backup = time.monotonic() + DATABASE_BACKUP_INTERVAL_SECONDS
        if now >= next_health_check:
            backend_ready, backend_detail = _readiness_matches(
                f"{backend_url}/api/system/readiness", identity
            )
            frontend_ready, frontend_detail = _readiness_matches(
                f"{frontend_url}/api/system/readiness", identity
            )
            page_ready, page_detail = _studio_page_ready(f"{frontend_url}/studio")
            if backend_ready and frontend_ready and page_ready:
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                print(
                    "Health check failed "
                    f"({consecutive_failures}/{HEALTH_FAILURE_LIMIT}): "
                    f"backend={backend_detail}; frontend proxy={frontend_detail}; "
                    f"Studio page={page_detail}"
                )
                if consecutive_failures >= HEALTH_FAILURE_LIMIT:
                    return "managed service readiness was lost", None
            next_health_check = now + HEALTH_CHECK_INTERVAL_SECONDS
        time.sleep(0.2)


def _open_duplicate_instance(
    config: StudioConfig,
    manifest_path: Path,
    *,
    backend_url: str,
    frontend_url: str,
) -> int:
    manifest = _read_instance_manifest(manifest_path)
    database_path = resolve_database_path(config.db_path).absolute()
    if manifest is None or not _manifest_matches_config(manifest, config, database_path):
        raise StudioError(
            "Another Studio lifecycle manager holds this port pair, but its project or "
            "database identity does not match. It was left untouched."
        )
    ready = _wait_for_matching_instance(
        config,
        manifest,
        backend_url=backend_url,
        frontend_url=frontend_url,
        timeout=DUPLICATE_STARTUP_WAIT_SECONDS,
    )
    if not ready:
        raise StudioError(
            "Another Studio lifecycle manager holds this port pair, but its complete "
            "frontend/backend instance did not become ready. It was left untouched."
        )
    print("Startup: verified and reused the same managed Studio instance")
    _open_studio_url(config, f"{frontend_url}/studio", already_running=True)
    return 0


def run_studio(config: StudioConfig) -> int:
    root = config.repository_root.resolve()
    web_root = root / "web"
    if not ((root / "pyproject.toml").is_file() and (root / "src").is_dir() and (web_root / "package.json").is_file()):
        raise StudioError("Studio frontend is not available in this installation. Run this command from a full game-ai-agent source checkout.")
    database_path = resolve_database_path(config.db_path).absolute()
    try:
        reject_recovery_only_database(database_path)
    except SQLiteSafetyError as error:
        raise StudioError(
            "Selected database is a protected recovery baseline; Studio did not start."
        ) from error
    database_path_is_explicit = (
        config.db_path is not None
        or bool(os.environ.get("GAME_AI_AGENT_DB_PATH"))
    )
    if not database_path.exists():
        if database_path_is_explicit:
            raise StudioError(
                "Explicitly configured Studio database does not exist; "
                "startup did not create or select another database."
            )
        # Preserve first-run initialization for the default app-data database.
        # Explicit paths always fail closed instead of allowing SQLite to create
        # an empty database beside a missing or differently redirected source.
        with PersistenceUnitOfWork(database_path):
            pass
    database_binding = _validate_existing_database(database_path)
    _, backup_directory = _validate_database_safety_configuration(database_path)
    root_fingerprint = fingerprint_path(root)
    database_fingerprint = fingerprint_path(database_binding.opened_path)
    instance_id = uuid4().hex
    identity = _expected_instance_identity(
        config,
        instance_id=instance_id,
        database_binding=database_binding,
    )
    manifest: dict[str, object] = {
        "manifest_version": 2,
        "launcher_pid": os.getpid(),
        "service_instance_id": instance_id,
        "project_fingerprint": root_fingerprint,
        "database_fingerprint": database_fingerprint,
        "database_configured_path": str(database_path),
        "database_opened_path": str(database_binding.opened_path),
        "database_file_identity": database_binding.physical_file_identity,
        "database_source_mode": resolve_database_source_mode(config.db_path),
        "backend_host": config.backend_host,
        "backend_port": config.backend_port,
        "frontend_host": config.frontend_host,
        "frontend_port": config.frontend_port,
        "backend_pid": None,
        "frontend_pid": None,
    }
    backend_url = f"http://{config.backend_host}:{config.backend_port}"
    frontend_url = f"http://{config.frontend_host}:{config.frontend_port}"
    lock = _StudioInstanceLock(_instance_lock_path(config))
    if not lock.acquire():
        return _open_duplicate_instance(
            config,
            lock.path.with_suffix(".json"),
            backend_url=backend_url,
            frontend_url=frontend_url,
        )

    try:
        occupied = [
            f"{host}:{port}"
            for host, port in (
                (config.backend_host, config.backend_port),
                (config.frontend_host, config.frontend_port),
            )
            if not is_port_available(host, port)
        ]
        if occupied:
            raise StudioError(
                "Studio cannot start because an unmanaged process occupies "
                + ", ".join(occupied)
                + ". It was left untouched."
            )
        if not config.development and not (web_root / ".next").is_dir():
            raise StudioError("Frontend production build is missing. Run: cd web; npm ci; npm run build")
        node = find_node_executable()
        if node is None:
            raise StudioError("Node.js is required for Studio. Install Node.js >=20.9.0, then retry.")
        next_cli = web_root / "node_modules" / "next" / "dist" / "bin" / "next"
        if not next_cli.is_file():
            raise StudioError("Studio frontend dependencies are missing. Run npm ci in the web directory.")
        if backup_directory is not None:
            try:
                create_watermarked_online_backup(
                    database_path,
                    str(os.environ["GAME_AI_AGENT_DB_WATERMARK_PATH"]),
                    backup_directory,
                )
            except (OSError, SQLiteSafetyError) as error:
                raise StudioError(
                    "Required startup SQLite Online Backup failed; Studio services were not started."
                ) from error
    except BaseException:
        lock.release()
        raise

    try:
        lock.write_manifest(manifest)
        environment = build_child_environment(
            config,
            instance_id=instance_id,
            database_file_identity=database_binding.physical_file_identity,
        )
    except BaseException:
        lock.release()
        raise
    print(f"Backend URL: {backend_url}")
    print(f"Frontend URL: {frontend_url}")
    print(f"Database source mode: {manifest['database_source_mode']}; fingerprint: {database_fingerprint[:12]}")
    periodic_backup: Callable[[], None] | None = None
    watermark_value = os.environ.get("GAME_AI_AGENT_DB_WATERMARK_PATH")
    if backup_directory is not None and watermark_value:
        def create_periodic_backup() -> None:
            create_watermarked_online_backup(database_path, watermark_value, backup_directory)

        periodic_backup = create_periodic_backup
    job = _OwnedProcessJob()
    if not job.create() and _is_windows():
        print(
            "Warning: the Windows kill-on-close job could not be created; owned services "
            "may survive an abrupt launcher termination.",
            file=sys.stderr,
        )
    backend: subprocess.Popen[bytes] | None = None
    frontend: subprocess.Popen[bytes] | None = None
    restart_count = 0
    shutdown_code: int | None = None
    sigbreak = getattr(signal, "SIGBREAK", None) if _is_windows() else None
    previous_sigbreak = None

    def request_shutdown(signum, _frame) -> None:
        nonlocal shutdown_code
        shutdown_code = 2 if signum == sigbreak else 0

    try:
        if sigbreak is not None:
            previous_sigbreak = signal.signal(sigbreak, request_shutdown)
        while True:
            try:
                backend, frontend = _start_owned_services(
                    config,
                    root=root,
                    web_root=web_root,
                    node=node,
                    environment=environment,
                    identity=identity,
                    manifest=manifest,
                    lock=lock,
                    job=job,
                )
            except StudioCleanupError as error:
                print(f"Studio blocked: {error}", file=sys.stderr)
                return 1
            except StudioError as error:
                if restart_count >= MAX_RESTARTS:
                    print(f"Studio blocked after {restart_count} bounded restarts: {error}", file=sys.stderr)
                    return 1
                restart_count += 1
                backoff = RESTART_BACKOFF_SECONDS * (2 ** (restart_count - 1))
                print(
                    f"Recovery {restart_count}/{MAX_RESTARTS}: startup failed ({error}); "
                    f"retrying in {backoff:.1f}s"
                )
                time.sleep(backoff)
                continue

            if restart_count == 0:
                try:
                    _open_studio_url(config, f"{frontend_url}/studio", already_running=False)
                except StudioError as error:
                    print(f"Studio ready but browser opening failed: {error}", file=sys.stderr)
                    return 1
                print("Studio running. Press Ctrl+C to stop.")

            reason, requested_exit_code = _monitor_owned_services(
                config,
                backend=backend,
                frontend=frontend,
                identity=identity,
                shutdown_requested=lambda: shutdown_code,
                periodic_backup=periodic_backup,
            )
            if requested_exit_code is not None:
                print(f"Shutdown: {reason}; exit code {requested_exit_code}")
                return requested_exit_code

            print(f"Recovery: {reason}")
            cleanup_failures = _shutdown_children(frontend, backend)
            backend = None
            frontend = None
            manifest["backend_pid"] = None
            manifest["frontend_pid"] = None
            lock.write_manifest(manifest)
            if cleanup_failures:
                print("Recovery cleanup failed: " + "; ".join(cleanup_failures), file=sys.stderr)
                return 1
            if restart_count >= MAX_RESTARTS:
                print(f"Studio recovery budget exhausted after {restart_count} restarts.", file=sys.stderr)
                return 1
            restart_count += 1
            backoff = RESTART_BACKOFF_SECONDS * (2 ** (restart_count - 1))
            print(f"Recovery {restart_count}/{MAX_RESTARTS}: restarting both owned services in {backoff:.1f}s")
            time.sleep(backoff)
    except KeyboardInterrupt:
        print("Shutdown: interrupt received")
        return 0
    except StudioError as error:
        print(f"Studio blocked: {error}", file=sys.stderr)
        return 1
    finally:
        if sigbreak is not None and previous_sigbreak is not None:
            signal.signal(sigbreak, previous_sigbreak)
        print("Shutdown: stopping frontend and backend")
        try:
            cleanup_failures = (
                _shutdown_children(frontend, backend)
                if frontend is not None or backend is not None
                else []
            )
            if cleanup_failures:
                print("Shutdown cleanup failed: " + "; ".join(cleanup_failures), file=sys.stderr)
                raise StudioCleanupError("Shutdown cleanup could not stop all owned child processes.")
            print("Shutdown: complete")
        finally:
            # Closing the job also terminates any owned descendant the graceful
            # shutdown path missed; the launcher itself is never in the job.
            job.close()
            lock.release()


def main(
    *,
    backend_host: str,
    backend_port: int,
    frontend_host: str,
    frontend_port: int,
    db_path: str | Path | None,
    no_browser: bool,
    development: bool = False,
    open_api_docs: bool = False,
) -> int:
    from .doctor import find_source_checkout

    repository_root = find_source_checkout()
    if repository_root is None:
        print("Studio frontend is not available in this installation. Run this command from a full game-ai-agent source checkout.", file=sys.stderr)
        return 1
    try:
        return run_studio(StudioConfig(
            repository_root=repository_root,
            backend_host=backend_host,
            backend_port=backend_port,
            frontend_host=frontend_host,
            frontend_port=frontend_port,
            db_path=db_path,
            no_browser=no_browser,
            development=development,
            open_api_docs=open_api_docs,
        ))
    except StudioError as error:
        print(f"Studio blocked: {error}", file=sys.stderr)
        return 1
