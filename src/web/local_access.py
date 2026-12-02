"""本地 Web 访问控制依赖。

WHY 独立模块
------------
守卫需要同时被多个 router 引用。放在某个 router 模块里会造成不必要的耦合，
且 `routes/combat_designer.py` 体积已达 13 KB，继续堆叠会降低可读性。

策略
----
1. **默认拒绝非回环客户端**：`request.client.host` 必须是回环地址。
2. **校验 Host header**：防止 DNS rebinding —— 攻击者让自己的域名解析到
   127.0.0.1，诱导本机浏览器发起请求。此时 `client.host` 确实是回环，但
   `Host` header 会是攻击者域名。仅检查 client.host 不足以防御（这正是
   第三阶段发现的 `live_acceptance` 与 `combat_designer` 守卫强度差异）。
3. **只信任明确列出的转发 Host 代理**：`X-Forwarded-For` / `X-Real-IP` 由客户端
   任意伪造，绝不能作为来源判断依据。只接受来自本机 Next.js Studio 代理地址
   （`127.0.0.1`、`::1`）且其 Host 仍通过本机白名单的转发值；其他代理来源拒绝。
4. **不依赖 CORS**：CORS 只约束浏览器，非浏览器客户端完全不受其影响，
   不能承担访问控制职责。
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi import Request

from .errors import WebApplicationError

# 允许的本机主机名。INVARIANT: 列表必须保守——任何域名都不应进入。
_LOCAL_HOST_NAMES = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
# The local Studio's Next.js API rewrite runs on loopback and forwards the
# browser Host to FastAPI. No remote or LAN proxy is trusted.
_TRUSTED_LOCAL_STUDIO_PROXY_CLIENTS = frozenset({"127.0.0.1", "::1"})


def _classify_client_host(host: str | None) -> str:
    """把 client.host 归类为 loopback / external / unknown。

    INVARIANT: 只有明确可解析为回环 IP 的取值才算 loopback。
    任何无法解析的取值（None、空串、主机名、畸形 IP）一律归为 unknown，
    并在守卫处被拒绝（fail-closed）。

    WHY 不做「非 IP 字符串可能是测试客户端所以放行」的推断：`client.host`
    虽然通常由服务端从 socket 对端地址填充，但它最终来自 ASGI 服务器的实现。
    一旦某个 ASGI 服务器或中间件把可影响的值（例如反向代理传来的原始
    地址串）填入该字段，按「非 IP 即可信」放行就会变成一条实际的绕过路径。
    安全默认值必须是拒绝，测试环境的兼容由 conftest 显式提供，而不是
    削弱生产策略。
    """
    if not host:
        return "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "unknown"
    return "loopback" if address.is_loopback else "external"


def _split_hostname(host_header: str | None) -> str | None:
    """从 Host header 中安全提取主机名。

    WHY 单独封装：`urlsplit` 对畸形 Host（未闭合的 `[`、多余的 `]`、`:::`）
    会抛 ValueError("Invalid IPv6 URL")。Host 完全由客户端控制，直接调用会让
    一个畸形请求把守卫变成 500 错误。此处吞掉解析失败并返回 None，由调用方
    按「无法判定是否本机」处理，保证守卫本身永不崩溃。
    """
    if not host_header:
        return None
    try:
        return urlsplit(f"//{host_header}").hostname
    except ValueError:
        return None


def _is_local_host_name(host_header: str | None) -> bool:
    """判断 Host header 是否明确指向本机。

    WHY 单独检查 Host：防 DNS rebinding。攻击者域名解析到 127.0.0.1 时，
    client.host 是回环，但 Host header 是攻击者域名。
    """
    hostname = _split_hostname(host_header)
    if not hostname:
        return False
    normalized = hostname.lower()
    if normalized in _LOCAL_HOST_NAMES:
        return True
    # 允许直接使用回环 IP 字面量（含 IPv6 方括号形式）。
    return _classify_client_host(normalized.strip("[]")) == "loopback"


def _is_safe_host_header(host_header: str | None) -> bool:
    """判断 Host header 是否可安全接受（fail-closed）。

    返回 True 仅在能**明确证明** Host 指向本机时。缺失、畸形、无法解析、
    外部 IP、外部域名一律返回 False。

    WHY 采用该死的肯定白名单，而不是「黑名单外部域名」：
    黑名单需要枚举所有攻击形态（域名、IPv6 畸形、大小写、端口拼接、
    IDN、尾点等），漏一个就是绕过。而合法本地访问的主机名集合很小且稳定，
    白名单可以穷举。第四阶段采用黑名单导致畸形 Host 被当作「非外部域名」
    放行，是错误方向。

    WHY 保留单标签主机名：`localhost` 之外的机器名（如 `own-pc`）会被
    用户通过 hosts 或 mDNS 用于访问本机服务；它们不是域名，无法被公网
    解析，不构成 DNS rebinding 载体。
    """
    if (
        not host_header
        or len(host_header) > 260
        or any(character.isspace() or ord(character) < 33 for character in host_header)
        or any(character in host_header for character in "/?#@")
    ):
        return False

    try:
        authority = urlsplit(f"//{host_header}")
        hostname = authority.hostname
        port = authority.port
    except ValueError:
        # 畸形 Host（未闭合 IPv6 括号、无效端口等）：fail-closed。
        return False
    if (
        not hostname
        or authority.path
        or authority.query
        or authority.fragment
        or authority.username
        or authority.password
        or port == 0
        or host_header.endswith(":")
    ):
        return False

    normalized = hostname.lower().rstrip(".")  # 去掉 FQDN 尾点
    if not normalized:
        return False

    # 1. 明确的本地主机名与回环字面量。
    if normalized in _LOCAL_HOST_NAMES:
        return True
    if _classify_client_host(normalized.strip("[]")) == "loopback":
        return True

    # 2. 无点号的单标签主机名：无法被公网 DNS 解析，视为本机机器名。
    if "." not in normalized and ":" not in normalized:
        try:
            ipaddress.ip_address(normalized)
            # 能解析成 IP 却不是回环（上面已判）——外部 IP 字面量，拒绝。
            return False
        except ValueError:
            return True

    # 3. 其余全部拒绝：外部域名、外部 IP、IPv6 外部地址。
    return False


def _looks_like_external_domain(host_header: str) -> bool:
    """兼容保留：判断 Host 是否为不应接受的形式。

    语义已反转为 `not _is_safe_host_header(...)`。保留该名称是为了不破坏
    第四阶段测试中对它的直接引用；实现委托给白名单判定，避免两套逻辑漂移。
    """
    return not _is_safe_host_header(host_header)


def require_loopback_request(request: Request) -> None:
    """FastAPI 依赖：只允许本机回环客户端访问。

    作为 router 级依赖使用时，该检查对 router 下所有端点生效，因此新增端点
    会默认受保护，不需要逐一复制守卫——这解决了原有「逐端点手写守卫导致
    覆盖不全」的问题。

    INVARIANT: fail-closed。只有 `client.host` 可解析为回环 IP、实际 Host
    通过本机白名单，且没有未受信任的转发 Host 时请求才继续；否则返回 403。
    """
    client = request.client
    client_host = client.host if client is not None else None
    client_kind = _classify_client_host(client_host)

    # INVARIANT: 只有 loopback 放行，其余全部拒绝。
    # WHY fail-closed：把「无法识别」当作可信，等于让任何能影响 client.host
    # 取值的上游（自定义 ASGI 服务器、注入该字段的中间件、反向代理透传）
    # 成为一条绕过路径。安全策略的默认值必须是拒绝，放行必须基于**可验证**
    # 的肯定证据——即该地址确实落在回环网段。
    #
    # NOTE 测试兼容不在生产代码里解决：Starlette TestClient 默认使用
    # ("testclient", 50000)，因此 tests/conftest.py 用 autouse fixture 把
    # 默认 client 改写为回环地址。生产模块不包含任何针对 "testclient"
    # 或 "testserver" 的白名单。
    if client_kind != "loopback":
        raise WebApplicationError(
            "COMBAT_SKILLKIT_DIAGNOSTIC_LOCAL_ONLY",
            "诊断副本只能通过本机 Web Studio 管理。",
            status_code=403,
            stage="generation_diagnostics",
            retryable=False,
        )

    # INVARIANT: client.host 回环不足以证明请求来自本机浏览器。
    # WHY DNS rebinding：攻击者把恶意域名解析到 127.0.0.1，诱导本机浏览器
    # 发起请求。此时 client.host 确实是回环，但 Host header 仍是攻击者域名。
    # 因此实际 Host 必须通过本机白名单；自定义 curl Host 和本机 hosts 别名由
    # 白名单策略处理，不采信未经配置的转发头。
    #
    # INVARIANT: 缺失、畸形、外部域名及无法证明为本机的 Host 均 fail-closed。
    # 转发 Host 只来自显式列出的 loopback Studio 代理，并且必须自身也是本机 Host；
    # 它不会替代实际 Host，Origin 仍由调用方独立验证。
    host_header = request.headers.get("host")
    if _contains_untrusted_forwarded_host(request.headers, client_host):
        raise WebApplicationError(
            "COMBAT_SKILLKIT_DIAGNOSTIC_LOCAL_ONLY",
            "诊断副本只能通过本机 Web Studio 管理。",
            status_code=403,
            stage="generation_diagnostics",
            retryable=False,
        )
    if not _is_safe_host_header(host_header):
        raise WebApplicationError(
            "COMBAT_SKILLKIT_DIAGNOSTIC_LOCAL_ONLY",
            "诊断副本只能通过本机 Web Studio 管理。",
            status_code=403,
            stage="generation_diagnostics",
            retryable=False,
        )


def _contains_untrusted_forwarded_host(headers, client_host: str | None) -> bool:
    """Accept local forwarded Hosts only from the explicitly trusted Studio proxy."""

    forwarded_hosts: list[str] = []
    x_forwarded_host = headers.get("x-forwarded-host")
    if x_forwarded_host is not None:
        forwarded_hosts.extend(value.strip() for value in x_forwarded_host.split(","))
    forwarded = headers.get("forwarded")
    if forwarded:
        for element in forwarded.split(","):
            for parameter in element.split(";"):
                name, separator, value = parameter.partition("=")
                if name.strip().lower() == "host" and separator:
                    forwarded_hosts.append(value.strip().strip('"'))
    if not forwarded_hosts:
        return False
    return (
        client_host not in _TRUSTED_LOCAL_STUDIO_PROXY_CLIENTS
        or any(not _is_safe_host_header(host) for host in forwarded_hosts)
    )


def _is_loopback_origin(origin: str) -> bool:
    """Validate a serialized browser Origin independently from the Host header."""

    try:
        parsed = urlsplit(origin)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or hostname is None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
        or "@" in parsed.netloc
        or port == 0
    ):
        return False
    if hostname.lower() == "localhost":
        return True
    return _classify_client_host(hostname) == "loopback"


def require_local_studio_request(request: Request) -> None:
    """Protect local Studio APIs with loopback, Host and optional Origin checks.

    Browser state-changing APIs require JSON bodies, so cross-site form submits
    fail request validation and cross-origin JSON requests require a successful
    CORS preflight. When a browser sends Origin, reject it unless it is a local
    Studio origin. Non-browser local clients may omit Origin.
    """

    require_loopback_request(request)
    origin = request.headers.get("origin")
    if origin is not None and not _is_loopback_origin(origin):
        raise WebApplicationError(
            "COMBAT_SKILLKIT_DIAGNOSTIC_LOCAL_ONLY",
            "本机 Studio API 只接受本机浏览器 Origin。",
            status_code=403,
            stage="generation_diagnostics",
            retryable=False,
        )


__all__ = ["require_local_studio_request", "require_loopback_request"]

