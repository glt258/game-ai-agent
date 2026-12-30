"""第五阶段 P-01：完整应用装配链的 offline 端到端验证。

与第四阶段测试的区别
--------------------
第四阶段的复现测试直接调用 `service._provider_configuration()`，只能证明
「服务层方法本身会拒绝」。本模块从**真实 FastAPI 路由**进入，经路径参数
校验、请求体校验、角色查询，最终抵达 Service 层的 Provider 解析分支，
验证整条装配链的行为。

防无效 PASS
-----------
每个 offline 用例都必须证明请求确实抵达目标分支，而不是在校验阶段提前
返回。实现手段：
  - 探针模型：`model_factory` 替换为记录构造次数的工厂；
  - 探针方法：在 Service 实例上统计 `_provider_configuration` 调用次数。

若请求在 schema 校验或角色查询处被拒，`_prepare_staged_generation` 会在
provider 解析之前抛出，`provider_calls` 为 0，本模块据此区分「未抵达」
与「抵达后被拒」这两种 0 次模型调用。

安全约束
--------
- 全部使用合成战斗世界（tests/synthetic_combat_world.py），不触碰私有 Canon。
- Provider 完全由内存探针替代，无真实网络调用。
- API Key 为固定假值，不含任何真实凭据。
- 本文件自带隔离夹具（文件名不匹配 conftest 的 test_combat_ 前缀），
  确保不会读取开发者本机的真实 Provider 配置。
"""

from __future__ import annotations

import base64
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
)
from web.app import create_app
from web.services.combat_designer import CombatSkillKitDesignerApplication
from web.services.combat_world import LocalCombatWorldAdapter
from web.services.stage_response_artifacts import StageResponseArtifactStore

FAKE_API_KEY = "test-only-fake-key-not-real-0000000000"
LOOPBACK_CLIENT = ("127.0.0.1", 8000)


class TestArtifactProtector:
    """内存保护器，替代 Windows DPAPI，避免测试触碰真实凭据存储。"""

    def protect(self, value: str) -> str:
        return "fake-dpapi:" + base64.b64encode(value.encode("utf-8")).decode("ascii")

    def unprotect(self, value: str) -> str:
        prefix = "fake-dpapi:"
        if not value.startswith(prefix):
            raise ValueError("unexpected test artifact envelope")
        return base64.b64decode(value.removeprefix(prefix)).decode("utf-8")


@pytest.fixture(autouse=True)
def isolated_provider_environment(monkeypatch, tmp_path):
    """阻断本机真实 Provider 配置。

    WHY 需要：`resolve_for_live()` 会读取环境变量与本机 DPAPI 存储。若测试
    在已配置的机器上运行，可能解析出真实凭据。本夹具清空所有相关环境变量
    并把数据库指向临时目录，保证解析只能看到测试注入的假配置。
    """
    for name in (
        "NPC_LLM_PROVIDER",
        "NPC_LLM_MODEL",
        "NPC_LLM_BASE_URL",
        "NPC_LLM_TRANSPORT",
        "NPC_LLM_API_KEY",
        "NPC_LLM_STRUCTURED_OUTPUT",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "NPC_AGENT_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GAME_AI_AGENT_DB_PATH", str(tmp_path / "studio.db"))
    yield


# --------------------------------------------------------------------------
# 探针设施
# --------------------------------------------------------------------------


class ProbeModel:
    """记录调用次数的假模型。不实现真实推理。"""

    def __init__(self, *, raise_error: Exception | None = None):
        self.call_count = 0
        self.call_args: list[object] = []
        self._lock = threading.Lock()
        self._raise_error = raise_error

    def generate(self, *args, **kwargs):
        with self._lock:
            self.call_count += 1
            self.call_args.append((args, kwargs))
        if self._raise_error is not None:
            raise self._raise_error
        raise AssertionError("ProbeModel 未配置内部实现：offline 测试不应抵达模型调用")


class ProbeFactory:
    """记录模型构造次数。

    INVARIANT: 构造次数是「是否可能发起外部请求」的强证据——只要从未构造
    真实适配器，就不存在任何网络代码路径。
    """

    def __init__(self, model: ProbeModel | None = None, raise_error=None):
        self.build_count = 0
        self.constructed: list[object] = []
        self._model = model
        self._raise_error = raise_error

    def __call__(self, _settings):
        self.build_count += 1
        if self._raise_error is not None:
            raise self._raise_error
        if self._model is None:
            raise AssertionError("ProbeFactory 未配置模型：不应构造")
        self.constructed.append(self._model)
        return self._model


def _fake_settings():
    """假 Provider 配置。API Key 为固定占位值，不是真实凭据。"""
    return SimpleNamespace(
        route=SimpleNamespace(
            provider_id="deepseek",
            model_id="deepseek-flash",
            base_url=None,
        ),
        api_key=FAKE_API_KEY,
    )


def _build_world(tmp_path: Path) -> LocalCombatWorldAdapter:
    from synthetic_combat_world import build_synthetic_combat_world

    world = build_synthetic_combat_world(tmp_path / "combat-world")
    adapter = LocalCombatWorldAdapter(root=world)
    adapter.standard_skill_growth_curve = lambda _character_id=None: {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [{"level": level, "factor": 1.0 + level * 0.1} for level in range(1, 21)],
    }
    return adapter


def _valid_payload(character_id: str, workflow_mode: str = "legacy_full") -> dict:
    """构造能通过所有早期校验的合法载荷。

    WHY 必须完全合法：第四阶段曾因 `scope` 缺失得到 422，测试「通过」但实际
    在 schema 阶段就返回，形成假阴性。此处字段按 Service 实际校验要求填写，
    确保请求抵达 Provider 解析分支。
    """
    return {
        "character_id": character_id,
        "brief": "round5 offline end-to-end probe",
        "scope": ["all"],
        "workflow_mode": workflow_mode,
    }


def _pick_character(client: TestClient) -> str:
    response = client.get("/api/combat-designer/characters")
    assert response.status_code == 200, response.text
    payload = response.json()
    items = payload if isinstance(payload, list) else payload.get("characters", [])
    assert items, "合成世界中没有可用角色，夹具失效"
    first = items[0]
    cid = first.get("character_id") if isinstance(first, dict) else getattr(first, "character_id", first)
    assert isinstance(cid, str) and cid
    return cid


class Harness:
    """封装一次应用装配，并暴露 Provider 解析计数。"""

    def __init__(self, app, service, factory):
        self.app = app
        self.service = service
        self.factory = factory
        self.provider_calls = 0
        self.resolver_calls = 0
        self._patch_provider_probe()

    def _patch_provider_probe(self):
        harness = self

        def counting():
            harness.provider_calls += 1
            return original()

        original = self.service._provider_configuration
        self.service._provider_configuration = counting


def _make_app(
    tmp_path: Path,
    *,
    generation_mode,
    model: ProbeModel | None = None,
    factory_error: Exception | None = None,
    resolver=None,
):
    """按指定模式装配完整应用。"""
    adapter = _build_world(tmp_path)
    factory = ProbeFactory(model=model, raise_error=factory_error)
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=resolver,
        model_factory=factory,
        response_artifact_store=StageResponseArtifactStore(
            tmp_path / "stage-response-artifacts",
            TestArtifactProtector(),
        ),
        generation_mode=generation_mode,
    )
    app = create_app(
        database_path=tmp_path / "studio.db",
        combat_designer_service=service,
        combat_world_adapter=adapter,
        generation_mode=generation_mode if generation_mode is not None else "offline",
    )
    return app, service, factory


# --------------------------------------------------------------------------
# A. offline + 已配置模拟 Provider
# --------------------------------------------------------------------------


def test_a_offline_reaches_business_branch_then_blocks_provider(tmp_path):
    """A：offline 模式下请求抵达 Provider 解析分支，并被拒绝。

    METRIC 证明链条：
      1. GET 角色列表 200 —— 路由与角色查询正常
      2. POST 生成请求抵达 `_provider_configuration`（provider_calls == 1）
      3. 返回 LLM_PROVIDER_UNCONFIGURED
      4. factory.build_count == 0 —— 从未构造真实模型
      5. resolver 从未被调用
    """
    resolver_state = {"called": False}

    def resolver():
        resolver_state["called"] = True
        return _fake_settings()

    app, service, factory = _make_app(tmp_path, generation_mode="offline", resolver=resolver)
    harness = Harness(app, service, factory)

    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        character_id = _pick_character(client)
        response = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=_valid_payload(character_id),
        )

    assert harness.provider_calls == 1, (
        f"请求未抵达 Provider 解析分支（调用 {harness.provider_calls} 次）；"
        f"响应 {response.status_code}: {response.text[:400]}"
    )
    assert response.status_code in (403, 503), response.text
    error = response.json().get("error", {})
    assert error.get("code") == "LLM_PROVIDER_UNCONFIGURED", error
    assert factory.build_count == 0, "offline 模式不得构造模型"
    assert resolver_state["called"] is False, "offline 模式不得调用 live resolver"

    body = response.text.lower()
    for leaked in ("api_key", "apikey", "sk-", FAKE_API_KEY.lower(), "deepseek-flash"):
        assert leaked not in body, f"错误响应泄露配置细节: {leaked}"


def test_a2_offline_does_not_expose_provider_route(tmp_path):
    """A2：offline 拒绝信息不得包含 provider/model 名称。"""
    app, service, factory = _make_app(
        tmp_path, generation_mode="offline", resolver=lambda: _fake_settings()
    )
    harness = Harness(app, service, factory)

    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        character_id = _pick_character(client)
        response = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=_valid_payload(character_id),
        )

    assert harness.provider_calls == 1
    text = response.text.lower()
    assert "deepseek" not in text
    assert "openai" not in text
    assert factory.build_count == 0


# --------------------------------------------------------------------------
# B. offline + 未配置 Provider
# --------------------------------------------------------------------------


def test_b_offline_without_resolver_still_rejected(tmp_path):
    """B：offline 且未提供 resolver，同样被拒绝，且不泄露细节。"""
    app, service, factory = _make_app(tmp_path, generation_mode="offline", resolver=None)
    harness = Harness(app, service, factory)

    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        character_id = _pick_character(client)
        response = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=_valid_payload(character_id),
        )

    assert harness.provider_calls == 1
    assert response.status_code in (403, 503)
    assert response.json()["error"]["code"] == "LLM_PROVIDER_UNCONFIGURED"
    assert factory.build_count == 0


# --------------------------------------------------------------------------
# C. live + Mock Provider
# --------------------------------------------------------------------------


@pytest.fixture()
def live_env(monkeypatch):
    """为 live 装配注入假环境配置。

    WHY 必需：`create_app(generation_mode="live")` 在装配阶段就会调用
    `resolve_for_live()`。未配置时抛错是**正确的生产行为**，但会阻止测试
    观察到后续行为。这里提供假配置让装配通过。
    INVARIANT: 全部为假值，不触碰真实凭据。
    """
    monkeypatch.setenv("NPC_LLM_PROVIDER", "openai")
    monkeypatch.setenv("NPC_LLM_MODEL", "probe-model")
    monkeypatch.setenv("NPC_LLM_API_KEY", FAKE_API_KEY)


def test_c_live_passes_offline_guard(tmp_path, live_env):
    """C：live 模式下不得被 offline 守卫拦截。

    METRIC：断言错误码**不是** LLM_PROVIDER_UNCONFIGURED，证明 live 分支
    未被 offline 守卫误伤。后续因假数据失败属预期，不在本测试断言范围。
    """
    model = ProbeModel()
    app, service, factory = _make_app(
        tmp_path, generation_mode="live", model=model, resolver=lambda: _fake_settings()
    )
    harness = Harness(app, service, factory)

    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        character_id = _pick_character(client)
        response = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=_valid_payload(character_id),
        )

    assert harness.provider_calls == 1, "live 模式必须抵达 Provider 解析分支"
    error_code = ""
    try:
        error_code = response.json().get("error", {}).get("code", "")
    except Exception:  # noqa: BLE001
        pass
    assert error_code != "LLM_PROVIDER_UNCONFIGURED", (
        f"live 模式被 offline 守卫误伤: {response.text[:300]}"
    )
    assert response.status_code != 403, f"live 模式不应 403: {response.text[:300]}"


def test_c2_live_resolver_exception_maps_to_controlled_error(tmp_path, live_env):
    """C2：live 下 resolver 抛配置错误时，映射为受控 503 而非 500。"""
    from web.services.llm_provider_settings import LLMProviderSettingsError

    def resolver():
        raise LLMProviderSettingsError(
            "LLM_PROVIDER_CONFIGURATION_MISSING",
            "请先配置服务商。",
            status_code=503,
        )

    app, service, factory = _make_app(tmp_path, generation_mode="live", resolver=resolver)
    harness = Harness(app, service, factory)

    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        character_id = _pick_character(client)
        response = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=_valid_payload(character_id),
        )

    assert harness.provider_calls == 1
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "LLM_PROVIDER_CONFIGURATION_MISSING"
    assert factory.build_count == 0


# --------------------------------------------------------------------------
# D. live + Provider 构造异常
# --------------------------------------------------------------------------


def test_d_live_provider_construction_error_is_bounded(tmp_path, live_env):
    """D：模型构造失败时受控返回，重试有上界，不无限循环。

    METRIC：记录构造次数与耗时，证明不存在无界重试。
    """
    error = RuntimeError("probe construction failure")
    app, service, factory = _make_app(
        tmp_path,
        generation_mode="live",
        factory_error=error,
        resolver=lambda: _fake_settings(),
    )
    harness = Harness(app, service, factory)

    started = time.monotonic()
    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        character_id = _pick_character(client)
        response = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=_valid_payload(character_id),
        )
    elapsed = time.monotonic() - started

    assert harness.provider_calls == 1
    assert factory.build_count <= 3, f"模型构造重试次数异常: {factory.build_count}"
    assert elapsed < 30, f"构造失败处理耗时异常: {elapsed:.1f}s"
    # 不得返回未处理的服务器异常堆栈
    assert "Traceback" not in response.text


# --------------------------------------------------------------------------
# E. offline + 并发
# --------------------------------------------------------------------------


def test_e_offline_concurrent_requests_cannot_bypass(tmp_path):
    """E：并发 offline 请求全部被拒，模型构造次数保持 0。"""
    app, service, factory = _make_app(
        tmp_path, generation_mode="offline", resolver=lambda: _fake_settings()
    )
    harness = Harness(app, service, factory)

    results: list[tuple[int, str]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(6)

    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        character_id = _pick_character(client)

        def worker():
            barrier.wait(timeout=10)
            response = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_valid_payload(character_id),
            )
            code = ""
            try:
                code = response.json().get("error", {}).get("code", "")
            except Exception:  # noqa: BLE001
                pass
            with lock:
                results.append((response.status_code, code))

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

    assert len(results) == 6, f"并发请求未全部返回: {len(results)}"
    for status, code in results:
        assert status in (403, 503, 409, 429), f"并发中出现非拒绝响应: {status} {code}"
        assert code != "", "并发拒绝缺少错误码"
    assert factory.build_count == 0, f"并发下构造了模型: {factory.build_count}"
    assert harness.provider_calls >= 1, "并发请求未抵达 Provider 解析分支"


# --------------------------------------------------------------------------
# F. 直接构造 Service（generation_mode=None 兼容语义）
# --------------------------------------------------------------------------


def test_f_generation_mode_none_preserves_legacy_behavior(tmp_path):
    """F：显式传 None 时保持改造前语义——有 resolver 即可解析。

    这是兼容性契约：既有直接构造 Service 的调用方依赖「resolver 非空即
    可用」。生产装配层始终显式传模式，因此该分支不出现在生产路径上。
    """
    adapter = _build_world(tmp_path)
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: _fake_settings(),
        model_factory=ProbeFactory(model=ProbeModel()),
        response_artifact_store=StageResponseArtifactStore(
            tmp_path / "artifacts", TestArtifactProtector()
        ),
        generation_mode=None,
    )
    configuration = service._provider_configuration()
    assert configuration is not None
    assert configuration.api_key == FAKE_API_KEY


def test_f2_generation_mode_none_without_resolver_rejects(tmp_path):
    """F2：None 且无 resolver 时仍拒绝，兼容语义不放宽到「无配置也放行」。"""
    from web.errors import WebApplicationError

    adapter = _build_world(tmp_path)
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=None,
        model_factory=ProbeFactory(model=ProbeModel()),
        response_artifact_store=StageResponseArtifactStore(
            tmp_path / "artifacts", TestArtifactProtector()
        ),
        generation_mode=None,
    )
    with pytest.raises(WebApplicationError) as excinfo:
        service._provider_configuration()
    assert excinfo.value.code == "LLM_PROVIDER_UNCONFIGURED"


@pytest.mark.parametrize("mode", ["offline", "live"])
def test_f3_explicit_mode_is_recorded(tmp_path, mode):
    """F3：显式模式必须被 Service 记录，不能退化为 None。"""
    adapter = _build_world(tmp_path)
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: _fake_settings(),
        model_factory=ProbeFactory(model=ProbeModel()),
        response_artifact_store=StageResponseArtifactStore(
            tmp_path / "artifacts", TestArtifactProtector()
        ),
        generation_mode=mode,
    )
    assert service.generation_mode == mode


# --------------------------------------------------------------------------
# 装配层：Web 工厂必须为 offline 传入 None resolver
# --------------------------------------------------------------------------


def test_assembly_offline_injects_none_resolver(tmp_path):
    """装配层：offline 时 app 创建的 Service 必须拿到 None resolver。

    WHY 这是 P-01 的第二层防线，必须在装配后验证而不是只读源码。
    """
    import web.app as app_module

    captured = {}
    original_cls = app_module.CombatSkillKitDesignerApplication

    class Capturing(original_cls):
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            super().__init__(*args, **kwargs)

    app_module.CombatSkillKitDesignerApplication = Capturing
    try:
        app_module.create_app(database_path=tmp_path / "asm_offline.db", generation_mode="offline")
    finally:
        app_module.CombatSkillKitDesignerApplication = original_cls

    assert "live_provider_resolver" in captured, "装配层未显式传 live_provider_resolver"
    assert captured["live_provider_resolver"] is None, (
        f"offline 装配注入了非空 resolver: {captured['live_provider_resolver']!r}"
    )
    assert captured.get("generation_mode") == "offline"


def test_assembly_live_injects_callable_resolver(tmp_path, monkeypatch):
    """装配层：live 时必须注入可调用 resolver（对照上一条，防过度收紧）。

    WHY 需要环境配置：`create_app(generation_mode="live")` 会在装配阶段调用
    `resolve_for_live()`。本机未配置时会抛 LLMProviderSettingsError——这是
    正确的生产行为。此处注入**假**环境配置让装配成功，从而能观察到注入了
    什么。假 Key 不是真实凭据。
    """
    import web.app as app_module

    monkeypatch.setenv("NPC_LLM_PROVIDER", "openai")
    monkeypatch.setenv("NPC_LLM_MODEL", "probe-model")
    monkeypatch.setenv("NPC_LLM_API_KEY", FAKE_API_KEY)

    captured = {}
    original_cls = app_module.CombatSkillKitDesignerApplication

    class Capturing(original_cls):
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            super().__init__(*args, **kwargs)

    app_module.CombatSkillKitDesignerApplication = Capturing
    try:
        app_module.create_app(database_path=tmp_path / "asm_live.db", generation_mode="live")
    finally:
        app_module.CombatSkillKitDesignerApplication = original_cls

    assert callable(captured.get("live_provider_resolver")), (
        "live 装配未注入可调用 resolver"
    )
    assert captured.get("generation_mode") == "live"
