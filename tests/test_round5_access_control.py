"""第五阶段 P-02：fail-closed 访问控制测试。

策略变更（相对第四阶段）
------------------------
第四阶段把 `client.host` 归为三态，其中 `unknown`（非 IP 字符串）被**放行**，
理由是「真实 uvicorn 下 client.host 必为 IP」。这个理由不足：`client.host`
最终由 ASGI 服务器与中间件填充，一旦上游把可控字符串写入该字段，
「非 IP 即可信」就变成实际绕过路径。

第五阶段改为 fail-closed：
  - loopback（IPv4 127.0.0.0/8、IPv6 ::1）→ 放行
  - external（明确的非回环 IP）        → 403
  - unknown（缺失/非 IP/畸形）         → 403

测试环境兼容由 `tests/conftest.py` 的 `loopback_testclient_default` 夹具
提供：它把 `TestClient` 的默认 client 改写为 `127.0.0.1`。生产模块中
**不存在**任何针对 `"testclient"` 或 `"testserver"` 的白名单。

每个用例都注明期望状态与理由。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.local_access import (
    _classify_client_host,
    _is_safe_host_header,
    require_loopback_request,
)

# RFC 5737 文档保留段，保证不会指向真实主机。
NON_LOOPBACK_V4 = ("192.0.2.10", 8000)
NON_LOOPBACK_V6 = ("2001:db8::1", 8000)
LOOPBACK_V4 = ("127.0.0.1", 8000)
LOOPBACK_V6 = ("::1", 8000)
DENY_CODE = "COMBAT_SKILLKIT_DIAGNOSTIC_LOCAL_ONLY"


@pytest.fixture()
def app(tmp_path: Path):
    from web.app import create_app

    return create_app(database_path=tmp_path / "round5_acl.db")


def _collect_combat_endpoints(app) -> list[tuple[list[str], str]]:
    """递归展开路由，取得 combat-designer 下的 (methods, path)。

    WHY 递归：FastAPI 0.141 的 include_router 生成 _IncludedRouter 包装对象，
    不再把路由摊平到 app.routes。
    """
    from fastapi.routing import APIRoute, _IncludedRouter

    out: list[tuple[list[str], str]] = []

    def walk(routes, prefix=""):
        for route in routes:
            if isinstance(route, APIRoute):
                path = prefix + route.path
                if "/combat-designer" in path:
                    out.append((sorted(route.methods), path))
            elif isinstance(route, _IncludedRouter):
                ctx = route.include_context
                walk(ctx.included_router.routes, prefix + (ctx.prefix or ""))
            elif hasattr(route, "routes"):
                walk(route.routes, prefix)

    walk(app.routes)
    return out


def _probe(client: TestClient, methods: list[str], path: str, *, payload=None):
    """用不存在的记录和不完整的负载探测守卫，不发起有效生成。"""
    [method] = methods
    concrete = re.sub(r"\{[^{}]+\}", "x", path)
    response = client.request(method, concrete, json=payload or {})
    if response.status_code >= 400:
        return response.status_code, response.json().get("error", {}).get("code", "")
    return response.status_code, ""


# --------------------------------------------------------------------------
# 1. 客户端地址分类单元测试
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host, expected",
    [
        ("127.0.0.1", "loopback"),
        ("127.0.0.5", "loopback"),        # 127.0.0.0/8 整段
        ("127.255.255.254", "loopback"),
        ("::1", "loopback"),
        ("0:0:0:0:0:0:0:1", "loopback"),  # 展开形式
        ("192.0.2.10", "external"),
        ("10.0.0.1", "external"),          # 私网也是非回环
        ("2001:db8::1", "external"),
        ("", "unknown"),
        (None, "unknown"),
        ("testclient", "unknown"),         # 生产策略不得放行
        ("testserver", "unknown"),
        ("999.999.999.999", "unknown"),
        ("localhost", "unknown"),          # 主机名不是 IP
        ("[::1]", "unknown"),              # 带括号未剥离
    ],
)
def test_client_host_classification(host, expected):
    """分类器必须严格：只有可解析的回环 IP 才算 loopback。"""
    assert _classify_client_host(host) == expected


# --------------------------------------------------------------------------
# 2. Host header 白名单单元测试
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host_header, expected_safe",
    [
        ("localhost:8000", True),
        ("localhost", True),
        ("127.0.0.1:8000", True),
        ("127.0.0.1", True),
        ("[::1]:8000", True),
        ("[::1]", True),
        ("myhost:8000", True),             # 单标签主机名不可公网解析
        ("testserver", True),              # 单标签
        ("localhost.", True),              # FQDN 尾点
        ("evil.example.com", False),
        ("a.b.attacker.net", False),
        ("192.0.2.10", False),             # 外部 IP 字面量
        ("[2001:db8::1]:8000", False),
        ("", False),
        (None, False),
        ("[", False),                       # 畸形
        (":::", False),
        (":8000", False),
    ],
)
def test_host_header_whitelist(host_header, expected_safe):
    """Host 判定必须是肯定白名单：证明不了本机就拒绝。"""
    assert _is_safe_host_header(host_header) is expected_safe


# --------------------------------------------------------------------------
# 3. fail-closed 核心：未知客户端必须拒绝
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "client_addr, reason",
    [
        (("testclient", 50000), "Starlette 默认值，生产不得放行"),
        (("some-hostname", 1234), "未知非 IP 字符串"),
        (("", 0), "空字符串"),
        (None, "client 缺失"),
        (("999.999.999.999", 0), "畸形 IP"),
        ((":::", 0), "畸形 IPv6"),
    ],
)
def test_unknown_client_is_rejected(app, client_addr, reason):
    """fail-closed：无法识别客户端必须 403。

    WHY：把「无法识别」当作可信，等于让任何能影响 client.host 的上游
    （自定义 ASGI 服务器、中间件、代理透传）成为绕过路径。
    """
    with TestClient(app, client=client_addr) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 403, f"{reason}: 期望 403，实际 {response.status_code}"
    assert response.json()["error"]["code"] == DENY_CODE


def test_non_loopback_ipv4_rejected(app):
    """非回环 IPv4 必须 403。"""
    with TestClient(app, client=NON_LOOPBACK_V4) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == DENY_CODE


def test_non_loopback_ipv6_rejected(app):
    """非回环 IPv6 必须 403。"""
    with TestClient(app, client=NON_LOOPBACK_V6) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 403


def test_private_network_rejected(app):
    """私网地址（如公司内网）同样不是回环，必须 403。"""
    with TestClient(app, client=("10.1.2.3", 5000)) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 403


# --------------------------------------------------------------------------
# 4. 合法回环访问必须放行
# --------------------------------------------------------------------------


def test_ipv4_loopback_allowed(app):
    """IPv4 回环放行，返回 200。"""
    with TestClient(app, client=LOOPBACK_V4) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 200, response.text


def test_ipv4_loopback_alternate_allowed(app):
    """127.0.0.0/8 内其它地址同样放行。"""
    with TestClient(app, client=("127.0.0.5", 8000)) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 200


def test_ipv6_loopback_allowed(app):
    """IPv6 回环 + 对应 Host 放行。"""
    with TestClient(app, client=LOOPBACK_V6) as client:
        response = client.get(
            "/api/combat-designer/characters", headers={"Host": "[::1]:8000"}
        )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "host_header", ["localhost:8000", "127.0.0.1:8000", "[::1]:8000", "testserver", "myhost:8000"]
)
def test_local_host_headers_allowed(app, host_header):
    """合法本地 Host 形态不得被误杀（防过度收紧）。"""
    with TestClient(app, client=LOOPBACK_V4) as client:
        response = client.get(
            "/api/combat-designer/characters", headers={"Host": host_header}
        )
    assert response.status_code == 200, f"合法本地 Host {host_header} 被误杀"


# --------------------------------------------------------------------------
# 5. DNS rebinding
# --------------------------------------------------------------------------


@pytest.mark.parametrize("host_header", ["evil.example.com", "a.b.attacker.net", "192.0.2.10"])
def test_dns_rebinding_rejected(app, host_header):
    """回环客户端 + 非本机 Host 必须 403。

    WHY：攻击者域名解析到 127.0.0.1 时 client.host 确为回环，
    仅检查 client.host 无法防御。
    """
    with TestClient(app, client=LOOPBACK_V4) as client:
        response = client.get(
            "/api/combat-designer/characters", headers={"Host": host_header}
        )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == DENY_CODE


# --------------------------------------------------------------------------
# 6. 伪造转发头
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Forwarded-For": "127.0.0.1"},
        {"X-Real-IP": "127.0.0.1"},
        {"Forwarded": "for=127.0.0.1"},
        {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1"},
    ],
)
def test_forwarded_headers_not_trusted(app, headers):
    """客户端可伪造的转发头不得作为来源依据。"""
    with TestClient(app, client=NON_LOOPBACK_V4) as client:
        response = client.get("/api/combat-designer/characters", headers=headers)
    assert response.status_code == 403, "不得信任客户端可伪造的转发头"


# --------------------------------------------------------------------------
# 7. 畸形 Host 不得导致 500
# --------------------------------------------------------------------------


@pytest.mark.parametrize("bad_host", ["", ":", "[", "]", ":::", "a" * 300, "evil.com:abc", "[]", "[::"])
def test_malformed_host_does_not_crash(app, bad_host):
    """畸形 Host 必须返回 4xx，绝不能 500 或抛未处理异常。"""
    with TestClient(app, client=LOOPBACK_V4) as client:
        response = client.get(
            "/api/combat-designer/characters", headers={"Host": bad_host}
        )
    assert response.status_code < 500, f"畸形 Host {bad_host!r} 导致 {response.status_code}"


def test_guard_never_raises_on_weird_input():
    """守卫本体对任意畸形输入都不得抛非 WebApplicationError 异常。"""

    class FakeRequest:
        def __init__(self, host, headers):
            self.client = type("C", (), {"host": host})() if host is not None else None
            self.headers = headers

    from web.errors import WebApplicationError

    for host in [None, "", "[", ":::", "a" * 500, "999.999.999.999"]:
        for hdr in [None, "", "[", ":::", "evil.com", "localhost"]:
            headers = {} if hdr is None else {"host": hdr}
            try:
                require_loopback_request(FakeRequest(host, headers))
            except WebApplicationError:
                pass  # 预期：拒绝


# --------------------------------------------------------------------------
# 8. 战斗端点全覆盖
# --------------------------------------------------------------------------


def test_all_combat_endpoints_reject_non_loopback(app):
    """每个战斗端点都要在业务校验前拒绝非回环客户端。"""
    endpoints = _collect_combat_endpoints(app)
    assert len(endpoints) == 71
    assert len({(tuple(methods), path) for methods, path in endpoints}) == 71

    failures: list[str] = []
    with TestClient(app, client=NON_LOOPBACK_V4) as client:
        for methods, path in endpoints:
            status, code = _probe(client, methods, path)
            if status != 403 or code != DENY_CODE:
                failures.append(f"{methods} {path} -> {status} {code}")

    assert not failures, f"{len(failures)} 个端点未正确拒绝:\n" + "\n".join(failures[:10])


def test_all_combat_endpoints_reject_unknown_client(app):
    """对未知客户端同样一律拒绝。"""
    endpoints = _collect_combat_endpoints(app)
    failures: list[str] = []
    with TestClient(app, client=("testclient", 50000)) as client:
        for methods, path in endpoints:
            status, code = _probe(client, methods, path)
            if status != 403 or code != DENY_CODE:
                failures.append(f"{methods} {path} -> {status} {code}")
    assert not failures, f"{len(failures)} 个端点未拒绝未知客户端:\n" + "\n".join(failures[:10])


def test_all_combat_endpoints_allow_loopback(app):
    """本机请求能通过来源检查。涉及费用的操作仍须独立校验授权。"""
    run = "/api/combat-designer/ai/generation-runs/{run_id}"
    consent = {
        f"{run}/transport-budget/extend": (
            "authorized_budget_extension", "COMBAT_BUDGET_EXTENSION_REQUIRES_CONSENT"
        ),
        f"{run}/authoring-draft/propose-mechanic-recovery": (
            "authorized_provider_call", "COMBAT_MECHANIC_RECOVERY_REQUIRES_CONSENT"
        ),
        f"{run}/authoring-draft/review-repair": (
            "authorized_provider_call", "COMBAT_REVIEW_REPAIR_REQUIRES_CONSENT"
        ),
    }
    endpoints = _collect_combat_endpoints(app)
    checked = set()
    with TestClient(app, client=LOOPBACK_V4) as client:
        for methods, path in endpoints:
            status, code = _probe(client, methods, path)
            if methods == ["POST"] and path in consent:
                flag, expected = consent[path]
                assert (status, code) == (403, expected), path
                # Omit the required revision so the second probe stops before any paid work.
                status, code = _probe(client, methods, path, payload={flag: True})
                assert (status, code) == (422, "COMBAT_DESIGN_REQUEST_INVALID"), path
                checked.add(path)
            assert status != 403 and status < 500, (methods, path, status, code)
    assert checked == set(consent)


# --------------------------------------------------------------------------
# 9. 合法业务访问（读/写/LLM 端点）
# --------------------------------------------------------------------------


def test_legal_local_read_endpoint(app):
    """返回列表的读端点对回环客户端返回 200。"""
    with TestClient(app, client=LOOPBACK_V4) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 200
    assert isinstance(response.json(), dict)


def test_legal_local_write_endpoint_reaches_business(app):
    """写端点对回环客户端必须越过守卫进入业务校验（非 403）。"""
    with TestClient(app, client=LOOPBACK_V4) as client:
        response = client.post("/api/combat-designer/drafts", json={})
    assert response.status_code != 403, "回环写请求被守卫误杀"
    assert response.status_code < 500


def test_legal_local_llm_endpoint_reaches_business(app):
    """LLM 端点对回环客户端必须越过守卫（非 403）。

    NOTE offline 模式下应得到配置类错误，但**不是**访问控制错误。
    """
    with TestClient(app, client=LOOPBACK_V4) as client:
        response = client.post("/api/combat-designer/ai/generation-runs", json={})
    assert response.status_code != 403, "回环 LLM 请求被守卫误杀"
    code = ""
    try:
        code = response.json().get("error", {}).get("code", "")
    except Exception:  # noqa: BLE001
        pass
    assert code != DENY_CODE, "LLM 端点返回了访问控制错误，说明被误杀"


# --------------------------------------------------------------------------
# 10. 不存在 testclient 后门
# --------------------------------------------------------------------------


def test_no_testclient_backdoor_in_production_module():
    """生产模块中不得出现针对测试客户端的白名单。

    WHY 这是安全要求的直接断言：一旦有人为了「让测试过」而加入
    `if host in {"testclient", "testserver"}: return`，本测试立即失败。
    """
    import web.local_access as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    for banned in ("testclient", "testserver"):
        # 允许出现在注释里解释「为什么不做」，不允许出现在判定逻辑中。
        for line_no, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith('"') or stripped.startswith("'"):
                continue
            if banned in line.lower():
                raise AssertionError(
                    f"生产模块第 {line_no} 行出现 {banned!r}，疑似测试后门: {stripped}"
                )


# --------------------------------------------------------------------------
# 11. conftest 夹具反例：显式 client 不得被改写
# --------------------------------------------------------------------------


def test_fixture_default_is_loopback(app):
    """正向：不传 client 时，夹具给的是真实回环地址。

    WHY 需要这条：如果夹具失效，未指定 client 的测试会退回 starlette 默认的
    "testclient"，被 fail-closed 守卫拒绝，大量既有测试会 403。这条测试
    直接证明夹具在生效，而不是靠「其他测试碰巧通过」推断。
    """
    with TestClient(app) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 200, "夹具未生效：默认 client 未被改写为回环"


@pytest.mark.parametrize(
    "explicit_client",
    [
        ("192.0.2.10", 8000),
        ("2001:db8::1", 8000),
        ("10.1.2.3", 5000),
        ("testclient", 50000),
        ("some-hostname", 1234),
    ],
)
def test_fixture_does_not_override_explicit_client(app, explicit_client):
    """反例：显式指定的 client 必须原样传给应用，不得被夹具替换。

    WHY 这是安全测试的根基
    ----------------------
    conftest 的 autouse 夹具会改写 **未指定** 的 client 默认值。如果它错误地
    也覆盖了显式传入的值，那么所有访问控制负向测试都会失效——攻击者模拟
    （非回环地址、未知主机名）会被悄悄替换成 127.0.0.1 并返回 200，
    于是测试「通过」但完全没有验证任何防护。

    本测试对每个显式 client 断言得到 403 且错误码为访问控制错误。若夹具误改，
    状态码会变成 200，测试立即失败。
    """
    with TestClient(app, client=explicit_client) as client:
        response = client.get("/api/combat-designer/characters")
    assert response.status_code == 403, (
        f"显式 client={explicit_client!r} 被夹具改写：期望 403，实际 {response.status_code}"
    )
    assert response.json()["error"]["code"] == DENY_CODE


def test_fixture_does_not_leak_into_production_module():
    """夹具必须只存在于 tests/conftest.py，生产包内不得出现 TestClient 补丁。

    WHY 夹具改写 TestClient.__init__ 是测试基础设施手段。一旦这种手段出现在
    生产模块中，等于在生产进程里给测试客户端开后门。
    """
    import web

    web_root = Path(web.__file__).parent
    offenders: list[str] = []
    for path in web_root.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "TestClient" in line or "loopback_testclient_default" in line:
                offenders.append(f"{path.relative_to(web_root)}:{line_no}")
    assert not offenders, f"生产包中出现测试客户端相关代码: {offenders}"
