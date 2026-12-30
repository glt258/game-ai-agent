import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(autouse=True)
def isolate_default_studio_database(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep default-app tests out of the developer's real app-data directory."""
    monkeypatch.setenv("GAME_AI_AGENT_DB_PATH", str(tmp_path / "studio.db"))


@pytest.fixture(autouse=True)
def isolate_web_diagnostics(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep TestClient diagnostics out of the developer's AppData directory."""

    from web import app as web_app

    monkeypatch.setattr(
        web_app,
        "_diagnostic_log_path",
        lambda: tmp_path / "diagnostics" / "web-errors.jsonl",
    )


@pytest.fixture
def combat_browser_url() -> Callable[[str], str]:
    """Build URLs for the isolated browser frontend used by Combat acceptance."""

    base_url = "http://127.0.0.1:3100/"
    return lambda path: urljoin(base_url, path.lstrip("/"))


@pytest.fixture(autouse=True)
def loopback_testclient_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """让未显式指定 client 的 TestClient 使用回环地址。

    WHY 在测试基础设施层解决，而不是在生产守卫里放行 "testclient"
    ------------------------------------------------------------
    生产访问控制要求 fail-closed：无法解析为回环 IP 的 client.host 一律拒绝。
    Starlette TestClient 默认使用 ("testclient", 50000)，该字符串无法解析为
    IP，因此按生产策略会被拒绝。

    正确做法是让测试环境产生**真实的回环地址**，而不是让生产代码承认
    一个测试专用的主机名。后者会成为生产环境的后门。

    实现方式：仅在测试进程内改写 TestClient.__init__ 的默认 client 参数。
    测试显式传入 client=... 时该默认值不生效，因此需要非回环场景的用例
    （访问控制负向测试）不受影响。

    INVARIANT: 本夹具只在 pytest 进程中生效，不进入任何生产模块。
    """
    from starlette.testclient import TestClient

    original_init = TestClient.__init__
    loopback_client = ("127.0.0.1", 50000)

    def patched_init(self, *args, **kwargs):
        if "client" not in kwargs:
            kwargs["client"] = loopback_client
        return original_init(self, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", patched_init, raising=True)
    yield
    monkeypatch.setattr(TestClient, "__init__", original_init, raising=True)


@pytest.fixture(autouse=True)
def isolate_combat_world(request, monkeypatch, tmp_path):
    """Fail closed on real Canon, user settings, databases and network in Combat tests.

    The production data-root validator is intentionally unchanged. Tests inject
    a standalone root into existing loader seams, including already imported
    aliases, so a missing fixture cannot fall back to packaged private data.
    """
    if not request.path.name.startswith("test_combat_"):
        return
    import os

    if request.node.get_closest_marker("private_canon"):
        if os.environ.get("COMBAT_PRIVATE_CANON") != "1":
            pytest.fail("Local-only Canon replay requires explicit COMBAT_PRIVATE_CANON=1; use -m 'not private_canon' for offline scope.", pytrace=False)
        return
    import builtins
    import io
    import socket
    import sqlite3

    from synthetic_combat_world import build_synthetic_combat_world

    import along_street_resources
    from web.services import combat_world, llm_provider_settings, reference_characters

    world = build_synthetic_combat_world(tmp_path / "synthetic-world")
    original_root = along_street_resources.data_root
    for module in tuple(sys.modules.values()):
        if module is not None and getattr(module, "data_root", None) is original_root:
            monkeypatch.setattr(module, "data_root", lambda: world)
    monkeypatch.setattr(reference_characters, "DEFAULT_REFERENCE_ROOT", world / "reference_corpus/characters")
    from reference_corpus.repository import CharacterReferenceRepository
    reference_init = reference_characters.ReferenceCharacterReadApplication.__init__

    def isolated_references(service, repository=None):
        reference_init(service, repository=repository or CharacterReferenceRepository(
            world / "reference_corpus/characters", manifest_policy="unmanaged",
        ))

    monkeypatch.setattr(reference_characters.ReferenceCharacterReadApplication, "__init__", isolated_references)
    monkeypatch.setattr(combat_world, "default_character_profile_guide_path", lambda: None)
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", str(world))
    monkeypatch.setenv("NPC_RUN_LIVE_SMOKE", "0")
    for key in ("NPC_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    store_init = llm_provider_settings.LocalLLMProviderSettingsStore.__init__

    def isolated_store(store, path=None, **kwargs):
        store_init(store, path=path or tmp_path / "provider-settings.json", **kwargs)

    monkeypatch.setattr(llm_provider_settings.LocalLLMProviderSettingsStore, "__init__", isolated_store)
    repository = Path(__file__).resolve().parents[1]
    # The Reference Corpus has its own combat vocabulary and provenance tests.
    # These may read packaged reference YAML, never project Canon or user data.
    corpus_test = request.path.parent == repository / "tests/reference_corpus"
    corpus_root = repository / "src/along_street_resources/data/reference_corpus"
    from runtime_paths import resolve_app_data_directory
    forbidden = (
        repository / "src/along_street_resources/data",
        repository / "private",
        resolve_app_data_directory().resolve(),
    )
    real_open, real_io_open = builtins.open, io.open

    def check_file(file, mode):
        if isinstance(file, (str, bytes, Path)):
            path = Path(file).resolve()
            if (
                corpus_test
                and mode in {"r", "rt", "rb"}
                and path.suffix == ".yaml"
                and path.is_relative_to(corpus_root)
            ):
                return
            if any(path.is_relative_to(root) for root in forbidden):
                raise AssertionError(f"Combat test attempted private Canon access: {path}")

    def guarded_open(file, *args, **kwargs):
        check_file(file, args[0] if args else kwargs.get("mode", "r"))
        return real_open(file, *args, **kwargs)

    def guarded_io_open(file, *args, **kwargs):
        check_file(file, args[0] if args else kwargs.get("mode", "r"))
        return real_io_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_io_open)
    connect = sqlite3.connect

    def isolated_connect(database, *args, **kwargs):
        name = str(database)
        if name != ":memory:":
            if name.startswith("file:"):
                parsed = urlsplit(name)
                if parsed.netloc not in {"", "localhost"}:
                    raise AssertionError("Combat tests cannot open remote SQLite file URIs")
                raw_path = unquote(parsed.path)
                if os.name == "nt" and raw_path.startswith("/") and len(raw_path) > 2 and raw_path[2] == ":":
                    raw_path = raw_path[1:]
                path = Path(raw_path).resolve()
            else:
                path = Path(name).resolve()
            if not path.is_relative_to(tmp_path.resolve()):
                raise AssertionError(f"Combat test database must be under tmp_path: {path}")
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", isolated_connect)
    socket_connect = socket.socket.connect

    def loopback_only(sock, address):
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "localhost", "::1"}:
            raise AssertionError("Combat offline tests cannot contact an external Provider")
        return socket_connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", loopback_only)


def pytest_collection_finish(session):
    """CI selects its supported scope explicitly; local-only replay is never a silent pass."""
    import os
    if os.environ.get("COMBAT_CI") == "1":
        private = [item.nodeid for item in session.items if item.get_closest_marker("private_canon")]
        if private:
            raise pytest.UsageError("Private Canon replay was selected in Combat CI: " + ", ".join(private))


def pytest_sessionfinish(session, exitstatus):
    """An opted-in Combat CI run must execute every selected acceptance case."""
    import os
    if os.environ.get("COMBAT_CI") == "1":
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None and reporter.stats.get("skipped"):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
