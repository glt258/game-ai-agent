"""Exercise the owned Studio startup, duplicate-start and recovery paths."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))


def _console_command() -> list[str]:
    if os.name == "nt":
        return [sys.executable, "-m", "game_ai_agent"]
    scripts_dir = Path(sysconfig.get_path("scripts"))
    for candidate in (
        scripts_dir / "game-ai-agent",
        scripts_dir / "game-ai-agent.exe",
        scripts_dir / "game-ai-agent.cmd",
    ):
        if candidate.is_file():
            if candidate.suffix.lower() == ".cmd":
                return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(candidate)]
            return [str(candidate)]
    executable = shutil.which("game-ai-agent")
    if executable:
        return [executable]
    raise RuntimeError(f"game-ai-agent console script not found in {scripts_dir}")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _get_json(url: str) -> tuple[int, dict[str, object] | None]:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read()
    payload = json.loads(body.decode("utf-8"))
    return status, payload if isinstance(payload, dict) else None


def _wait_for_readiness(url: str, expected: dict[str, object], timeout: float) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        try:
            status, payload = _get_json(url)
            if status == 200 and payload is not None:
                if payload.get("ready") is True and all(
                    payload.get(key) == expected.get(key)
                    for key in ("service_instance_id", "project_fingerprint", "database_fingerprint")
                ):
                    return payload
                last_error = f"HTTP {status}, readiness identity mismatch"
            else:
                last_error = f"HTTP {status}, not ready"
        except (OSError, urllib.error.URLError, UnicodeDecodeError, json.JSONDecodeError) as error:
            last_error = str(error)
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {url}: {last_error}")


def _wait_for_page(url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if 200 <= response.status < 300:
                    return
                last_error = f"HTTP {response.status}"
        except urllib.error.HTTPError as error:
            last_error = f"HTTP {error.code}"
        except (OSError, urllib.error.URLError) as error:
            last_error = str(error)
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {url}: {last_error}")


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        process.send_signal(int(getattr(signal, "CTRL_BREAK_EVENT")))
    else:
        process.send_signal(signal.SIGINT)
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            taskkill = shutil.which("taskkill.exe") or shutil.which("taskkill")
            if taskkill is None:
                raise RuntimeError(f"Owned Studio launcher PID {process.pid} did not stop; taskkill.exe is unavailable.")
            result = subprocess.run(
                [taskkill, "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            if result.returncode != 0 and process.poll() is None:
                raise RuntimeError(f"Could not stop owned Studio launcher PID {process.pid}: {result.stderr.strip()}")
        else:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)


def _kill_owned_backend_tree(pid: int) -> None:
    if os.name == "nt":
        taskkill = shutil.which("taskkill.exe") or shutil.which("taskkill")
        if taskkill is None:
            raise RuntimeError("Cannot inject the isolated backend failure: taskkill.exe is unavailable.")
        result = subprocess.run(
            [taskkill, "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Could not stop isolated backend PID {pid}: {result.stderr.strip()}")
    else:
        os.killpg(pid, signal.SIGKILL)


def _assert_port_free(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError(f"Studio left isolated test port {port} occupied")


def _pid_alive(pid: int) -> bool:
    result = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, errors="replace", check=False,
    )
    return f'"{pid}"' in (result.stdout or "")


def _remove_owned_tsconfig_includes(dist_directory_name: str, newline: str) -> None:
    config_path = ROOT / "web" / "tsconfig.json"
    if not config_path.is_file():
        return
    content = config_path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in content else "\n"
    lines = content.splitlines()
    retained = [line for line in lines if dist_directory_name not in line]
    if len(retained) == len(lines):
        return
    trailing_newline = newline if content.endswith(("\n", "\r")) else ""
    cleaned = newline.join(retained) + trailing_newline
    config_path.write_text(cleaned, encoding="utf-8", newline="")


def main() -> int:
    from game_ai_agent.studio import StudioConfig, _instance_lock_path

    backend_port = _free_port()
    frontend_port = _free_port()
    while frontend_port == backend_port:
        frontend_port = _free_port()
    environment = os.environ.copy()
    for key in ("NPC_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        environment.pop(key, None)
    environment["NPC_RUN_LIVE_SMOKE"] = "0"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    dist_directory_name = f".next/.studio-lifecycle-{uuid4().hex}"
    tsconfig_path = ROOT / "web" / "tsconfig.json"
    tsconfig_newline = "\r\n" if b"\r\n" in tsconfig_path.read_bytes() else "\n"
    environment["GAME_AI_AGENT_STUDIO_NEXT_DIST_DIR"] = dist_directory_name
    output_parent = Path(
        os.environ.get("STUDIO_STARTUP_SMOKE_LOG_DIR", tempfile.gettempdir())
    )
    output_parent.mkdir(parents=True, exist_ok=True)
    log_path = output_parent / f"studio-startup-smoke-{time.strftime('%Y%m%d-%H%M%S')}.log"
    process: subprocess.Popen[str] | None = None
    dist_path = (ROOT / "web" / dist_directory_name).resolve()
    next_root = (ROOT / "web" / ".next").resolve()
    try:
        with tempfile.TemporaryDirectory(prefix="game-ai-agent-studio-smoke-") as temp_name:
            database_path = Path(temp_name) / "isolated-studio.db"
            # The launcher now refuses a missing explicitly configured database;
            # create a current-schema fixture instead of letting startup migrate.
            from persistence import PersistenceUnitOfWork

            with PersistenceUnitOfWork(database_path):
                pass
            command = [
                *_console_command(),
                "studio",
                "--dev",
                "--no-browser",
                "--backend-port",
                str(backend_port),
                "--frontend-port",
                str(frontend_port),
                "--db-path",
                str(database_path),
            ]
            config = StudioConfig(
                repository_root=ROOT,
                backend_port=backend_port,
                frontend_port=frontend_port,
                db_path=database_path,
                development=True,
                no_browser=True,
            )
            manifest_path = _instance_lock_path(config).with_suffix(".json")
            with log_path.open("w", encoding="utf-8", newline="\n") as log:
                process = subprocess.Popen(
                    command,
                    cwd=ROOT,
                    env=environment,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    shell=False,
                    creationflags=(
                        int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP"))
                        if os.name == "nt"
                        else 0
                    ),
                    start_new_session=os.name != "nt",
                )
                manifest = None
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                        break
                    except (OSError, json.JSONDecodeError):
                        time.sleep(0.1)
                if process.poll() is not None:
                    raise RuntimeError(f"Studio launcher exited before writing its manifest: {process.returncode}")
                if not isinstance(manifest, dict) or manifest.get("launcher_pid") != process.pid:
                    raise RuntimeError("Studio lock manifest does not identify this smoke-test launcher.")
                identity = {
                    "service_instance_id": manifest["service_instance_id"],
                    "project_fingerprint": manifest["project_fingerprint"],
                    "database_fingerprint": manifest["database_fingerprint"],
                }
                backend_url = f"http://127.0.0.1:{backend_port}"
                frontend_url = f"http://127.0.0.1:{frontend_port}"
                _wait_for_readiness(f"{backend_url}/api/system/readiness", identity, 60)
                _wait_for_page(f"{frontend_url}/studio", 120)
                _wait_for_readiness(f"{frontend_url}/api/system/readiness", identity, 30)

                duplicate = subprocess.run(
                    command,
                    cwd=ROOT,
                    env=environment,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    check=False,
                )
                if duplicate.returncode != 0:
                    raise RuntimeError(
                        f"Duplicate launcher did not verify the same instance ({duplicate.returncode}): "
                        f"{duplicate.stderr.strip()}"
                    )
                if process.poll() is not None:
                    raise RuntimeError("Primary launcher exited during duplicate-start validation.")

                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict) or manifest.get("launcher_pid") != process.pid:
                    raise RuntimeError("Studio lock manifest changed to a different instance during validation.")
                backend_pid = manifest.get("backend_pid")
                if not isinstance(backend_pid, int) or backend_pid <= 0:
                    raise RuntimeError("Studio manifest did not identify its owned backend process.")
                _kill_owned_backend_tree(backend_pid)
                deadline = time.monotonic() + 45
                recovered_manifest = None
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        _wait_for_readiness(f"{backend_url}/api/system/readiness", identity, 3)
                        _wait_for_readiness(f"{frontend_url}/api/system/readiness", identity, 3)
                        _wait_for_page(f"{frontend_url}/studio", 3)
                        recovered_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                        recovered_backend_pid = (
                            recovered_manifest.get("backend_pid")
                            if isinstance(recovered_manifest, dict)
                            else None
                        )
                        recovered_frontend_pid = (
                            recovered_manifest.get("frontend_pid")
                            if isinstance(recovered_manifest, dict)
                            else None
                        )
                        if (
                            isinstance(recovered_backend_pid, int)
                            and recovered_backend_pid > 0
                            and recovered_backend_pid != backend_pid
                            and isinstance(recovered_frontend_pid, int)
                            and recovered_frontend_pid > 0
                        ):
                            break
                    except (RuntimeError, OSError, json.JSONDecodeError):
                        time.sleep(0.25)
                if (
                    not isinstance(recovered_manifest, dict)
                    or recovered_manifest.get("backend_pid") == backend_pid
                    or not isinstance(recovered_manifest.get("backend_pid"), int)
                    or not isinstance(recovered_manifest.get("frontend_pid"), int)
                ):
                    raise RuntimeError("Owned backend did not recover with a new process ID.")
                if process.poll() is not None:
                    raise RuntimeError(f"Studio launcher exited during recovery: {process.returncode}")
                print(
                    f"studio startup smoke passed: launcher={process.pid} "
                    f"backend={backend_pid}->{recovered_manifest['backend_pid']} "
                    f"frontend={recovered_manifest['frontend_pid']} "
                    f"ports={backend_port}/{frontend_port} log={log_path}"
                )

                # Abruptly kill only the launcher (no /T): the job object must
                # take the owned tree down, and an unrelated process must live.
                owned_pids = [
                    recovered_manifest["backend_pid"],
                    recovered_manifest["frontend_pid"],
                ]
                observer = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(120)"],
                    cwd=ROOT,
                    env=environment,
                )
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/F"],
                        capture_output=True, text=True, errors="replace", check=False,
                    )
                    process.wait(timeout=15)
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        if all(not _pid_alive(pid) for pid in owned_pids):
                            break
                        time.sleep(0.25)
                    survivors = [pid for pid in owned_pids if _pid_alive(pid)]
                    if survivors:
                        raise RuntimeError(
                            f"Kill-on-close job left owned processes alive: {survivors}"
                        )
                    if observer.poll() is not None:
                        raise RuntimeError("An unrelated external process was killed with the launcher.")
                    _assert_port_free(backend_port)
                    _assert_port_free(frontend_port)
                    print(
                        "studio abrupt-kill smoke passed: owned tree exited, "
                        f"ports {backend_port}/{frontend_port} free, external process alive"
                    )
                finally:
                    if observer.poll() is None:
                        observer.kill()
                        observer.wait(timeout=10)
                    process = None

                # A fresh launcher must be able to start the full service again.
                previous_instance_id = recovered_manifest["service_instance_id"]
                process = subprocess.Popen(
                    command,
                    cwd=ROOT,
                    env=environment,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    shell=False,
                    creationflags=(
                        int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP"))
                        if os.name == "nt"
                        else 0
                    ),
                    start_new_session=os.name != "nt",
                )
                restarted_manifest = None
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        candidate = json.loads(manifest_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        time.sleep(0.25)
                        continue
                    if (
                        isinstance(candidate, dict)
                        and candidate.get("service_instance_id") != previous_instance_id
                        and candidate.get("backend_pid")
                        and candidate.get("frontend_pid")
                    ):
                        restarted_manifest = candidate
                        break
                    time.sleep(0.25)
                if restarted_manifest is None:
                    raise RuntimeError("Restarted launcher did not publish a new instance manifest.")
                restarted_identity = {
                    "service_instance_id": restarted_manifest["service_instance_id"],
                    "project_fingerprint": restarted_manifest["project_fingerprint"],
                    "database_fingerprint": restarted_manifest["database_fingerprint"],
                }
                _wait_for_readiness(f"{backend_url}/api/system/readiness", restarted_identity, 60)
                _wait_for_page(f"{frontend_url}/studio", 120)
                _wait_for_readiness(f"{frontend_url}/api/system/readiness", restarted_identity, 30)
                print("studio restart-after-kill passed: full Studio is ready again")
    finally:
        if process is not None:
            _stop(process)
        _remove_owned_tsconfig_includes(dist_directory_name, tsconfig_newline)
        if dist_path.is_relative_to(next_root) and dist_path.name.startswith(".studio-lifecycle-") and dist_path.exists():
            shutil.rmtree(dist_path)
        _assert_port_free(backend_port)
        _assert_port_free(frontend_port)
    if process is not None and process.returncode not in {0, 2}:
        raise RuntimeError(f"Studio launcher did not shut down controllably ({process.returncode}): {log_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
