from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _environment(*, cwd: Path | None = None) -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(ROOT / "src")
    environment.pop("OPENAI_API_KEY", None)
    environment.pop("NPC_LLM_API_KEY", None)
    environment.pop("DEEPSEEK_API_KEY", None)
    return environment


def _run_cli(*args: str, cwd: Path | None = None, env: dict[str, str] | None = None):
    return subprocess.run(
        [sys.executable, "-m", "game_ai_agent", *args],
        cwd=cwd or ROOT,
        env=env or _environment(cwd=cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        check=False,
    )


def test_help_and_unknown_command_exit_codes() -> None:
    help_result = _run_cli("--help")
    assert help_result.returncode == 0
    assert "doctor" in help_result.stdout
    assert "studio" in help_result.stdout

    studio_help = _run_cli("studio", "--help")
    assert studio_help.returncode == 0
    assert "--dev" in studio_help.stdout
    assert "--open-api-docs" in studio_help.stdout

    unknown_result = _run_cli("unknown")
    assert unknown_result.returncode == 2


def test_doctor_json_distinguishes_core_and_studio_readiness() -> None:
    result = _run_cli("doctor", "--json")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["core_ready"] is True
    checks = {check["name"]: check["status"] for check in payload["checks"]}
    build_exists = (ROOT / "web" / ".next").is_dir()
    assert checks["frontend_build"] == ("pass" if build_exists else "warn")
    assert checks["frontend"] == "pass"
    assert checks["ports"] in {"pass", "warn"}
    prerequisites = ("node", "npm", "ports")
    assert payload["studio_ready"] is (build_exists and all(checks[k] == "pass" for k in prerequisites))
    assert payload["status"] in {"ready", "ready_with_warnings"}
    assert {check["name"] for check in payload["checks"]} >= {
        "python",
        "runtime_resources",
        "sqlite",
        "database_path",
        "fastapi",
        "frontend",
        "frontend_build",
        "provider",
    }


def test_doctor_redacts_provider_secret() -> None:
    environment = _environment()
    environment["OPENAI_API_KEY"] = "super-secret-provider-value"
    result = _run_cli("doctor", "--json", env=environment)

    assert result.returncode == 0
    assert "super-secret-provider-value" not in result.stdout
    payload = json.loads(result.stdout)
    provider = next(check for check in payload["checks"] if check["name"] == "provider")
    assert provider["status"] == "info"
    assert provider["message"] == "Provider configuration is configured."


def test_installed_style_doctor_does_not_require_repository(tmp_path: Path) -> None:
    result = _run_cli("doctor", "--json", cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["core_ready"] is True
    assert payload["studio_ready"] is False
    assert any(check["name"] == "frontend" and check["status"] == "warn" for check in payload["checks"])


def test_studio_outside_checkout_fails_without_traceback(tmp_path: Path) -> None:
    result = _run_cli("studio", "--no-browser", cwd=tmp_path)

    assert result.returncode == 1
    assert "source checkout" in result.stderr.lower()
    assert "traceback" not in result.stderr.lower()


def test_port_conflict_is_detected_before_startup() -> None:
    from game_ai_agent.studio import is_port_available

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        host, port = listener.getsockname()
        assert is_port_available(host, port) is False


def test_port_probe_does_not_reuse_a_live_listener_socket() -> None:
    from game_ai_agent.studio import is_port_available

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        host, port = listener.getsockname()
        assert is_port_available(host, port) is False


def test_launcher_uses_portable_commands_and_child_environment(tmp_path: Path) -> None:
    from game_ai_agent.studio import (
        StudioConfig,
        build_backend_command,
        build_child_environment,
        build_frontend_command,
    )

    config = StudioConfig(
        repository_root=tmp_path,
        backend_host="127.0.0.1",
        backend_port=8123,
        frontend_host="127.0.0.1",
        frontend_port=3123,
        db_path=tmp_path / "studio.db",
        no_browser=True,
    )
    backend = build_backend_command(config)
    frontend = build_frontend_command(config, "node.exe")

    assert backend[:4] == [sys.executable, "-m", "uvicorn", "web.app:create_production_app"]
    assert "--reload" not in backend
    assert frontend[:2] == ["node.exe", str(tmp_path / "web" / "node_modules" / "next" / "dist" / "bin" / "next")]
    assert frontend[2] == "start"
    assert frontend[-4:] == ["--hostname", "127.0.0.1", "--port", "3123"]
    environment = build_child_environment(config)
    assert environment["BACKEND_API_URL"] == "http://127.0.0.1:8123"
    assert environment["GAME_AI_AGENT_DB_PATH"] == str(tmp_path / "studio.db")
    assert environment["PYTHONPATH"].split(os.pathsep)[:2] == [
        str(tmp_path / "src"),
        str(tmp_path),
    ]


def test_launcher_pins_default_database_path_for_child_processes(tmp_path: Path, monkeypatch) -> None:
    from game_ai_agent.studio import StudioConfig, build_child_environment

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-app-data"))
    monkeypatch.delenv("GAME_AI_AGENT_DB_PATH", raising=False)

    environment = build_child_environment(StudioConfig(repository_root=tmp_path))

    expected_path = tmp_path / "local-app-data" / "game-ai-agent" / "studio.db"
    assert environment["GAME_AI_AGENT_DB_PATH"] == str(expected_path.absolute())


def test_launcher_selects_live_reload_commands_in_development_mode(tmp_path: Path) -> None:
    from game_ai_agent.studio import StudioConfig, build_backend_command, build_frontend_command

    config = StudioConfig(repository_root=tmp_path, development=True)

    backend = build_backend_command(config)
    frontend = build_frontend_command(config, "node.exe")

    assert "--reload" in backend
    assert backend[-2:] == ["--reload-dir", str(tmp_path / "src")]
    assert frontend[:2] == ["node.exe", str(tmp_path / "web" / "node_modules" / "next" / "dist" / "bin" / "next")]
    assert frontend[2] == "dev"
    assert frontend[-4:] == ["--hostname", "127.0.0.1", "--port", "3000"]


class _FakeProcess:
    def __init__(self, pid: int = 1) -> None:
        self.pid = pid

    def poll(self) -> int | None:
        return None


def _checkout_fixture(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text("{}", encoding="utf-8")
    next_cli = tmp_path / "web" / "node_modules" / "next" / "dist" / "bin" / "next"
    next_cli.parent.mkdir(parents=True)
    next_cli.write_text("// test executable marker\n", encoding="utf-8")
    (tmp_path / "web" / ".next").mkdir()


def _initialize_database(database_path: Path) -> Path:
    from persistence import PersistenceUnitOfWork

    with PersistenceUnitOfWork(database_path):
        pass
    return database_path


def _fake_ready(monkeypatch, studio) -> None:
    monkeypatch.setattr(studio, "_wait_for_readiness", lambda *args: None)
    monkeypatch.setattr(studio, "_wait_for_url", lambda *args: None)
    monkeypatch.setattr(studio, "_readiness_matches", lambda *args: (True, "HTTP 200"))
    monkeypatch.setattr(studio, "_studio_page_ready", lambda *args: (True, "HTTP 200"))


@pytest.mark.parametrize("open_api_docs", [False, True])
def test_launcher_reuses_only_the_same_locked_and_ready_instance(
    tmp_path: Path, monkeypatch, open_api_docs: bool,
) -> None:
    from game_ai_agent import studio
    from runtime_paths import fingerprint_path
    from runtime_paths import physical_file_identity

    _checkout_fixture(tmp_path)
    database_path = tmp_path / "studio.db"
    _initialize_database(database_path)
    config = studio.StudioConfig(tmp_path, db_path=database_path, open_api_docs=open_api_docs)
    lock_path = studio._instance_lock_path(config)
    owner = studio._StudioInstanceLock(lock_path)
    assert owner.acquire()
    owner.write_manifest(
        {
            "manifest_version": 1,
            "launcher_pid": 123,
            "service_instance_id": "owned-instance",
            "project_fingerprint": fingerprint_path(tmp_path),
            "database_fingerprint": fingerprint_path(database_path),
            "database_file_identity": physical_file_identity(database_path),
            "backend_host": config.backend_host,
            "backend_port": config.backend_port,
            "frontend_host": config.frontend_host,
            "frontend_port": config.frontend_port,
            "backend_pid": 124,
            "frontend_pid": 125,
        }
    )
    monkeypatch.setattr(studio._StudioInstanceLock, "acquire", lambda _self: False)
    monkeypatch.setattr(studio, "_wait_for_matching_instance", lambda *args, **kwargs: True)
    monkeypatch.setattr(studio, "find_node_executable", lambda: pytest.fail("duplicate start must not spawn Node"))
    monkeypatch.setattr(studio, "_popen", lambda *args, **kwargs: pytest.fail("duplicate start must not spawn children"))
    opened = []
    monkeypatch.setattr(studio.webbrowser, "open", lambda url: opened.append(url) or True)

    try:
        manifest = studio._read_instance_manifest(lock_path.with_suffix(".json"))
        assert manifest is not None
        assert studio._manifest_matches_config(manifest, config, database_path)
        assert studio.run_studio(config) == 0
    finally:
        owner.release()

    expected = []
    if open_api_docs:
        expected.append("http://127.0.0.1:8000/docs")
    expected.append("http://127.0.0.1:3000/studio")
    assert opened == expected


def test_launcher_refuses_unmanaged_port_occupants_without_stopping_them(tmp_path: Path, monkeypatch) -> None:
    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    _initialize_database(tmp_path / "isolated.db")
    monkeypatch.setattr(studio, "is_port_available", lambda _host, port: port != 8000)
    monkeypatch.setattr(studio, "find_node_executable", lambda: "node.exe")
    monkeypatch.setattr(studio, "_popen", lambda *args, **kwargs: pytest.fail("must not take over an unmanaged listener"))

    with pytest.raises(studio.StudioError, match="unmanaged process occupies 127.0.0.1:8000"):
        studio.run_studio(studio.StudioConfig(tmp_path, db_path=tmp_path / "isolated.db", no_browser=True))


def test_launcher_starts_backend_before_frontend_and_cleans_owned_children(tmp_path: Path, monkeypatch) -> None:
    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    _initialize_database(tmp_path / "isolated.db")
    processes = [_FakeProcess(100), _FakeProcess(101)]
    commands = []
    waits = []
    terminated = []
    monkeypatch.setattr(studio, "find_node_executable", lambda: "node.exe")
    monkeypatch.setattr(studio, "is_port_available", lambda _host, _port: True)
    monkeypatch.setattr(studio, "_popen", lambda command, **kwargs: commands.append(command) or processes[len(commands) - 1])
    monkeypatch.setattr(studio, "_readiness_matches", lambda url, _identity: waits.append(url) or (True, "HTTP 200"))
    monkeypatch.setattr(studio, "_wait_for_readiness", lambda process, url, *args: waits.append(url))
    monkeypatch.setattr(studio, "_wait_for_url", lambda process, url, *args: waits.append(url))
    monkeypatch.setattr(studio, "_studio_page_ready", lambda *_args: (True, "HTTP 200"))
    monkeypatch.setattr(studio.time, "sleep", lambda _seconds: (_ for _ in ()).throw(KeyboardInterrupt))
    monkeypatch.setattr(studio, "_terminate", lambda process: terminated.append(process) or None)

    result = studio.run_studio(studio.StudioConfig(tmp_path, db_path=tmp_path / "isolated.db", no_browser=True, development=True))

    assert result == 0
    assert len(commands) == 2
    assert commands[0][2] == "uvicorn"
    assert commands[1][:2] == ["node.exe", str(tmp_path / "web" / "node_modules" / "next" / "dist" / "bin" / "next")]
    assert waits[:3] == [
        "http://127.0.0.1:8000/api/system/readiness",
        "http://127.0.0.1:3000/studio",
        "http://127.0.0.1:3000/api/system/readiness",
    ]
    assert terminated == [processes[1], processes[0]]


def test_launcher_refuses_to_start_against_an_old_database_schema(tmp_path: Path, monkeypatch) -> None:
    import sqlite3

    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    database_path = tmp_path / "old.db"
    connection = sqlite3.connect(database_path)
    connection.execute("CREATE TABLE persistence_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("INSERT INTO persistence_meta VALUES ('schema_version', '10')")
    connection.commit()
    connection.close()
    monkeypatch.setattr(studio, "find_node_executable", lambda: "node.exe")
    monkeypatch.setattr(studio, "_popen", lambda *args, **kwargs: pytest.fail("schema failure must block before startup"))

    with pytest.raises(studio.StudioError, match="no automatic migration was attempted"):
        studio.run_studio(studio.StudioConfig(tmp_path, db_path=database_path, no_browser=True))


def test_launcher_reports_backend_start_failure_after_bounded_restarts(tmp_path: Path, monkeypatch) -> None:
    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    _initialize_database(tmp_path / "isolated.db")
    starts = []
    monkeypatch.setattr(studio, "find_node_executable", lambda: "node.exe")
    monkeypatch.setattr(studio, "is_port_available", lambda _host, _port: True)
    monkeypatch.setattr(studio, "MAX_RESTARTS", 2)
    monkeypatch.setattr(studio.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(studio, "_popen", lambda *args, **kwargs: starts.append(args) or (_ for _ in ()).throw(OSError("missing uvicorn")))

    result = studio.run_studio(studio.StudioConfig(tmp_path, db_path=tmp_path / "isolated.db", no_browser=True))

    assert result == 1
    assert len(starts) == 3


def test_launcher_refuses_a_missing_explicit_database_without_creating_it(
    tmp_path: Path, monkeypatch
) -> None:
    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    missing_database = tmp_path / "missing.db"
    monkeypatch.setattr(
        studio,
        "_popen",
        lambda *args, **kwargs: pytest.fail("missing explicit database must block before startup"),
    )

    with pytest.raises(studio.StudioError, match="Explicitly configured Studio database does not exist"):
        studio.run_studio(
            studio.StudioConfig(tmp_path, db_path=missing_database, no_browser=True)
        )

    assert not missing_database.exists()


def test_cli_passes_api_docs_option_to_studio(monkeypatch) -> None:
    from game_ai_agent import __main__ as cli

    options = {}

    def launch(**kwargs):
        options.update(kwargs)
        return 0

    monkeypatch.setattr(cli, "studio_main", launch)

    assert cli.main(["studio", "--dev", "--open-api-docs"]) == 0
    assert options["development"] is True
    assert options["open_api_docs"] is True


@pytest.mark.parametrize("browser_error", [False, True])
def test_launcher_reports_api_docs_browser_failure(monkeypatch, browser_error: bool) -> None:
    from game_ai_agent import studio

    opened = []

    def open_page(url: str) -> bool:
        opened.append(url)
        if url.endswith("/docs"):
            if browser_error:
                raise studio.webbrowser.Error("browser unavailable")
            return False
        return True

    monkeypatch.setattr(studio.webbrowser, "open", open_page)
    config = studio.StudioConfig(ROOT, backend_port=8100, open_api_docs=True)

    with pytest.raises(studio.StudioError, match="http://127.0.0.1:8100/docs"):
        studio._open_studio_url(config, "http://127.0.0.1:3000/studio", already_running=True)
    assert opened == ["http://127.0.0.1:8100/docs"]


def test_launcher_converts_windows_ctrl_break_into_controlled_shutdown(tmp_path: Path, monkeypatch) -> None:
    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    _initialize_database(tmp_path / "isolated.db")
    backend, frontend = _FakeProcess(1), _FakeProcess(2)
    processes = [backend, frontend]
    terminated = []
    signal_calls = []
    previous_handler = object()
    monkeypatch.setattr(studio, "find_node_executable", lambda: "node.exe")
    monkeypatch.setattr(studio, "is_port_available", lambda host, port: True)
    monkeypatch.setattr(studio, "_popen", lambda *args, **kwargs: processes.pop(0))
    _fake_ready(monkeypatch, studio)
    monkeypatch.setattr(studio, "_shutdown_children", lambda frontend, backend: terminated.extend((frontend, backend)) or [])
    monkeypatch.setattr(studio, "_is_windows", lambda: True)
    monkeypatch.setattr(studio.signal, "SIGBREAK", 21, raising=False)

    def fake_signal(signum, handler):
        signal_calls.append((signum, handler))
        return previous_handler

    monkeypatch.setattr(studio.signal, "signal", fake_signal)

    def trigger_ctrl_break(_seconds):
        assert signal_calls, "the launcher must install a Windows shutdown handler"
        signal_calls[0][1](studio.signal.SIGBREAK, None)

    monkeypatch.setattr(studio.time, "sleep", trigger_ctrl_break)

    assert studio.run_studio(studio.StudioConfig(tmp_path, db_path=tmp_path / "isolated.db", no_browser=True)) == 2
    assert terminated == [frontend, backend]
    assert len(signal_calls) == 2
    assert signal_calls[1] == (studio.signal.SIGBREAK, previous_handler)


def test_launcher_cleanup_is_idempotent_with_partial_children(monkeypatch) -> None:
    from game_ai_agent import studio

    class StoppableProcess:
        def __init__(self) -> None:
            self.alive = True
            self.signals = []

        def poll(self) -> int | None:
            return None if self.alive else 0

        def send_signal(self, signum: int) -> None:
            self.signals.append(signum)
            self.alive = False

        def wait(self, timeout: float) -> int:
            del timeout
            return 0

    monkeypatch.setattr(studio, "_is_windows", lambda: True)
    monkeypatch.setattr(studio.signal, "CTRL_BREAK_EVENT", 21, raising=False)
    backend = StoppableProcess()

    studio._shutdown_children(None, backend)
    studio._shutdown_children(None, backend)

    assert backend.signals == [21]


def test_launcher_rejects_missing_node_before_startup(tmp_path: Path, monkeypatch) -> None:
    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    _initialize_database(tmp_path / "isolated.db")
    monkeypatch.setattr(studio, "find_node_executable", lambda: None)
    monkeypatch.setattr(studio, "is_port_available", lambda host, port: True)
    with pytest.raises(studio.StudioError, match="Node.js is required"):
        studio.run_studio(studio.StudioConfig(tmp_path, db_path=tmp_path / "isolated.db", no_browser=True))


def test_launcher_restarts_both_owned_services_with_a_bounded_budget(tmp_path: Path, monkeypatch) -> None:
    from game_ai_agent import studio

    _checkout_fixture(tmp_path)
    _initialize_database(tmp_path / "isolated.db")
    monkeypatch.setattr(studio, "find_node_executable", lambda: "node.exe")
    monkeypatch.setattr(studio, "is_port_available", lambda _host, _port: True)
    monkeypatch.setattr(studio, "MAX_RESTARTS", 2)
    monkeypatch.setattr(studio.time, "sleep", lambda _seconds: None)
    starts = []
    stops = []

    def fake_start(*_args, **_kwargs):
        attempt = len(starts) + 1
        pair = (_FakeProcess(attempt * 2), _FakeProcess(attempt * 2 + 1))
        starts.append(pair)
        return pair

    monitor_results = iter([("backend exited", None)] * 3)
    monkeypatch.setattr(studio, "_start_owned_services", fake_start)
    monkeypatch.setattr(studio, "_monitor_owned_services", lambda *args, **kwargs: next(monitor_results))
    monkeypatch.setattr(studio, "_shutdown_children", lambda frontend, backend: stops.append((backend, frontend)) or [])

    result = studio.run_studio(studio.StudioConfig(tmp_path, db_path=tmp_path / "isolated.db", no_browser=True))

    assert result == 1
    assert len(starts) == 3
    assert stops == [(pair[0], pair[1]) for pair in starts]


@pytest.mark.parametrize("occupied_port", [None, 3000, 8000])
def test_doctor_requires_both_studio_ports_even_with_a_build(monkeypatch, tmp_path, occupied_port):
    from game_ai_agent import doctor, studio

    (tmp_path / "web" / ".next").mkdir(parents=True)
    monkeypatch.setattr(doctor, "find_source_checkout", lambda: tmp_path)
    monkeypatch.setattr(doctor, "_node_version", lambda: (22, 0))
    monkeypatch.setattr(doctor.shutil, "which", lambda name: name)
    monkeypatch.setattr(studio, "is_port_available", lambda host, port: port != occupied_port)
    report = doctor.run_doctor()
    assert report.core_ready is True
    assert report.studio_ready is (occupied_port is None)
    ports = next(check for check in report.checks if check.name == "ports")
    assert ports.status == ("pass" if occupied_port is None else "warn")
    if occupied_port is not None:
        assert f"127.0.0.1:{occupied_port}" in ports.message


def test_doctor_distinguishes_old_node_and_missing_npm(monkeypatch) -> None:
    from game_ai_agent import doctor

    monkeypatch.setattr(doctor.shutil, "which", lambda name: "node" if name == "node" else None)
    monkeypatch.setattr(doctor, "_node_version", lambda: (20, 8))
    assert doctor._check_node().status == "warn"
    assert doctor._check_npm().status == "warn"
