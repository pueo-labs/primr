"""Post-quantum (PQ) TLS transport profile policy and boundary qualification.

Tracks issue #452:
- Separates confidential AI-provider egress (where ``PRIMR_PROVIDER_TLS_PROFILE``
  can require ``strict-pq`` ML-KEM hybrid TLS 1.3 key exchange) from ordinary
  public web scraping, keyless prep, control-plane auth, and release
  provenance.
- Performs zero external network calls or model API calls.
- Keeps existing HTTP boundary guarantees intact (certificate verification,
  hostname checking, redirect isolation, and proxy settings).
"""

from __future__ import annotations

import os
import ssl
import sys
from dataclasses import dataclass
from enum import Enum
from typing import Any
from urllib.parse import urlparse

from primr.utils.logging_config import get_logger

logger = get_logger("utils.pq_transport")

PROVIDER_TLS_PROFILE_ENV = "PRIMR_PROVIDER_TLS_PROFILE"

# Canonical hybrid PQ key exchange groups (NIST FIPS 203 / NIST IR 8547 / IETF RFC 10024)
# advertised by OpenSSL 3.5+. Order reflects current preference.
STRICT_PQ_HYBRID_GROUPS: tuple[str, ...] = (
    "X25519MLKEM768",
    "SecP256r1MLKEM768",
    "SecP384r1MLKEM1024",
)

# NSA CNSA 2.0 hybrid TLS 1.3 group (ML-KEM-1024 + P-384). Kept distinct from
# commercial internet RFC 10024 X25519MLKEM768 so diagnostics never conflate tiers.
CNSA2_HYBRID_GROUPS: tuple[str, ...] = ("SecP384r1MLKEM1024",)

_PQ_HYBRID_GROUP_CANONICAL: frozenset[str] = frozenset(
    {
        "x25519mlkem768",
        "secp256r1mlkem768",
        "secp384r1mlkem1024",
        "x25519_mlkem768",
        "p256_mlkem768",
        "p384_mlkem1024",
    }
)

_CNSA2_HYBRID_GROUP_CANONICAL: frozenset[str] = frozenset(
    {
        "secp384r1mlkem1024",
        "p384_mlkem1024",
    }
)

_LOCAL_LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


class PQTransportPolicyError(RuntimeError):
    """Raised when ``strict-pq`` transport policy cannot be satisfied."""


class TransportBoundary(Enum):
    """Security boundary classification for each Primr network surface."""

    CONFIDENTIAL_PROVIDER = "confidential_provider"
    PUBLIC_SCRAPING = "public_scraping"
    CONTROL_PLANE = "control_plane"
    RELEASE_SUPPLY_CHAIN = "release_supply_chain"


class PQTransportPolicy(Enum):
    """Selectable TLS profile policy for confidential provider connections."""

    DEFAULT = "default"
    STRICT_PQ = "strict-pq"


@dataclass(frozen=True)
class RuntimeTLSCapabilities:
    """Offline capability snapshot for local Python/OpenSSL TLS hybrid KEX."""

    python_version: str
    openssl_version: str
    supports_set_groups: bool
    supports_get_groups: bool
    supports_negotiated_group_introspection: bool
    default_pq_hybrid_groups: tuple[str, ...]
    pq_enforcement_supported: bool
    active_provider_policy: PQTransportPolicy
    cnsa2_hybrid_group_available: bool = False
    tls_hybrid_establishes_pq_cert_auth: bool = False
    hmac_jwt_is_pq_auth: bool = False
    release_attestation_is_pq_auth: bool = False
    fips_validated: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable, secret-free transport posture summary."""
        return {
            "python_version": self.python_version,
            "openssl_version": self.openssl_version,
            "supports_set_groups": self.supports_set_groups,
            "supports_get_groups": self.supports_get_groups,
            "supports_negotiated_group_introspection": (
                self.supports_negotiated_group_introspection
            ),
            "default_pq_hybrid_groups": list(self.default_pq_hybrid_groups),
            "pq_enforcement_supported": self.pq_enforcement_supported,
            "active_provider_policy": self.active_provider_policy.value,
            "cnsa2_hybrid_group_available": self.cnsa2_hybrid_group_available,
            "tls_hybrid_establishes_pq_cert_auth": self.tls_hybrid_establishes_pq_cert_auth,
            "hmac_jwt_is_pq_auth": self.hmac_jwt_is_pq_auth,
            "release_attestation_is_pq_auth": self.release_attestation_is_pq_auth,
            "fips_validated": self.fips_validated,
        }


@dataclass(frozen=True)
class TLSHandshakeObservation:
    """Observed TLS negotiation metadata extracted from a completed HTTPS socket."""

    tls_version: str | None
    negotiated_group: str | None
    is_pq_hybrid: bool
    policy: PQTransportPolicy
    is_cnsa2_hybrid: bool = False


@dataclass(frozen=True)
class TransportSurfaceRecord:
    """Inventory entry documenting transport ownership and PQ boundary policy."""

    surface_id: str
    boundary: TransportBoundary
    owner_module: str
    transport_stack: str
    strict_pq_supported: bool
    public_compat_preserved: bool
    notes: str


TRANSPORT_BOUNDARY_INVENTORY: tuple[TransportSurfaceRecord, ...] = (
    TransportSurfaceRecord(
        surface_id="openai_sdk_transport",
        boundary=TransportBoundary.CONFIDENTIAL_PROVIDER,
        owner_module="src/primr/ai/openai_transport.py",
        transport_stack="httpx2 / openai.DefaultHttpxClient",
        strict_pq_supported=True,
        public_compat_preserved=True,
        notes=(
            "Covers OpenAI, xAI/Grok, OpenRouter, Azure Foundry, and remote "
            "OpenAI-compatible providers; enforces strict-pq on HTTPS and "
            "retains loopback-only HTTP for local inference."
        ),
    ),
    TransportSurfaceRecord(
        surface_id="anthropic_provider",
        boundary=TransportBoundary.CONFIDENTIAL_PROVIDER,
        owner_module="src/primr/ai/providers/anthropic.py",
        transport_stack="httpx2 / anthropic.DefaultHttpxClient",
        strict_pq_supported=True,
        public_compat_preserved=True,
        notes="Enforces strict-pq hybrid key exchange when configured.",
    ),
    TransportSurfaceRecord(
        surface_id="gemini_provider",
        boundary=TransportBoundary.CONFIDENTIAL_PROVIDER,
        owner_module="src/primr/ai/genai_factory.py",
        transport_stack="httpx / google.genai.types.HttpOptions",
        strict_pq_supported=True,
        public_compat_preserved=True,
        notes="Enforces strict-pq hybrid key exchange on google-genai httpx clients.",
    ),
    TransportSurfaceRecord(
        surface_id="bedrock_provider",
        boundary=TransportBoundary.CONFIDENTIAL_PROVIDER,
        owner_module="src/primr/ai/providers/bedrock.py",
        transport_stack="botocore / urllib3",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes=(
            "botocore does not expose post-handshake TLS group verification; "
            "fails closed when PRIMR_PROVIDER_TLS_PROFILE=strict-pq."
        ),
    ),
    TransportSurfaceRecord(
        surface_id="local_loopback_inference",
        boundary=TransportBoundary.CONFIDENTIAL_PROVIDER,
        owner_module="src/primr/ai/local_inference.py",
        transport_stack="loopback HTTP (no remote egress)",
        strict_pq_supported=True,
        public_compat_preserved=True,
        notes="Permits http://localhost / 127.0.0.1 / ::1 only; blocks non-loopback HTTP.",
    ),
    TransportSurfaceRecord(
        surface_id="provider_aux_egress",
        boundary=TransportBoundary.CONFIDENTIAL_PROVIDER,
        owner_module="src/primr/utils/pq_transport.py",
        transport_stack="httpx / openai_transport (cli_init, openrouter /key, skill_pack image gen)",
        strict_pq_supported=True,
        public_compat_preserved=True,
        notes=(
            "Covers live key probes (xAI, OpenRouter) and optional remote icon "
            "generation (xAI, OpenAI) with follow_redirects=False and strict-pq enforcement."
        ),
    ),
    TransportSurfaceRecord(
        surface_id="safe_http",
        boundary=TransportBoundary.PUBLIC_SCRAPING,
        owner_module="src/primr/data/safe_http.py",
        transport_stack="httpx (SSRF-pinned)",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Public SSRF/redirect-guarded fetch; decoupled from provider strict-pq policy.",
    ),
    TransportSurfaceRecord(
        surface_id="pooled_http_client",
        boundary=TransportBoundary.PUBLIC_SCRAPING,
        owner_module="src/primr/data/http_client.py",
        transport_stack="requests / urllib3 PinnedHTTPAdapter",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Public web/API GET+HEAD pool; decoupled from provider strict-pq policy.",
    ),
    TransportSurfaceRecord(
        surface_id="scraping_httpx_requests",
        boundary=TransportBoundary.PUBLIC_SCRAPING,
        owner_module="src/primr/data/scraping/http_clients.py",
        transport_stack="httpx + requests",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Public scraping HTTP tiers remain compatible with classical-only websites.",
    ),
    TransportSurfaceRecord(
        surface_id="scraping_curl_cffi",
        boundary=TransportBoundary.PUBLIC_SCRAPING,
        owner_module="src/primr/data/scraping/http_clients.py",
        transport_stack="curl_cffi",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Impersonation TLS profile managed by libcurl/BoringSSL; decoupled.",
    ),
    TransportSurfaceRecord(
        surface_id="scraping_browsers",
        boundary=TransportBoundary.PUBLIC_SCRAPING,
        owner_module="src/primr/data/scraping/browsers.py",
        transport_stack="playwright / patchright + local egress proxy",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Chromium-backed public rendering; decoupled from provider strict-pq policy.",
    ),
    TransportSurfaceRecord(
        surface_id="keyless_prep_mcp_a2a",
        boundary=TransportBoundary.PUBLIC_SCRAPING,
        owner_module="src/primr/mcp_server/prep_tool_handler.py",
        transport_stack="public scraping worker (no paid provider egress)",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Keyless prep runs public scraping/prep only, never remote provider inference.",
    ),
    TransportSurfaceRecord(
        surface_id="version_update_check",
        boundary=TransportBoundary.PUBLIC_SCRAPING,
        owner_module="src/primr/utils/version_check.py",
        transport_stack="PyPI JSON check",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Best-effort PyPI version metadata check; decoupled from provider strict-pq.",
    ),
    TransportSurfaceRecord(
        surface_id="mcp_http_control_plane",
        boundary=TransportBoundary.CONTROL_PLANE,
        owner_module="src/primr/mcp_server/server.py",
        transport_stack="Starlette / Uvicorn + HMAC-SHA256 JWT + bearer scopes",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="HMAC-SHA256 JWT and bearer tokens are classical auth, not PQ auth.",
    ),
    TransportSurfaceRecord(
        surface_id="a2a_control_plane",
        boundary=TransportBoundary.CONTROL_PLANE,
        owner_module="src/primr/a2a/server.py",
        transport_stack="Starlette / httpx + shared MCP bearer auth",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Inbound/outbound A2A delegates TLS termination to operator infrastructure.",
    ),
    TransportSurfaceRecord(
        surface_id="rest_api_scaffold",
        boundary=TransportBoundary.CONTROL_PLANE,
        owner_module="src/primr/api/auth.py",
        transport_stack="FastAPI / Uvicorn (process-local scaffold)",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="In-memory development API scaffold; not a PQ identity boundary.",
    ),
    TransportSurfaceRecord(
        surface_id="release_attestation",
        boundary=TransportBoundary.RELEASE_SUPPLY_CHAIN,
        owner_module=".github/workflows/release.yml",
        transport_stack="OIDC + Sigstore / SLSA build provenance",
        strict_pq_supported=False,
        public_compat_preserved=True,
        notes="Build provenance uses classical OIDC/Sigstore roots; not claimed as PQ auth.",
    ),
)


def _normalize_group_token(group_name: str) -> str:
    return group_name.strip().lower().replace("-", "")


def is_pq_hybrid_group(group_name: str | None) -> bool:
    """Return True when ``group_name`` identifies an ML-KEM hybrid TLS group."""
    if not group_name or not isinstance(group_name, str):
        return False
    return _normalize_group_token(group_name) in _PQ_HYBRID_GROUP_CANONICAL


def is_cnsa2_hybrid_group(group_name: str | None) -> bool:
    """Return True when ``group_name`` identifies CNSA 2.0 SecP384r1MLKEM1024."""
    if not group_name or not isinstance(group_name, str):
        return False
    return _normalize_group_token(group_name) in _CNSA2_HYBRID_GROUP_CANONICAL


def get_provider_tls_policy() -> PQTransportPolicy:
    """Parse ``PRIMR_PROVIDER_TLS_PROFILE`` (defaults to ``default``)."""
    raw = os.environ.get(PROVIDER_TLS_PROFILE_ENV, "").strip().lower()
    if not raw or raw == PQTransportPolicy.DEFAULT.value:
        return PQTransportPolicy.DEFAULT
    if raw == PQTransportPolicy.STRICT_PQ.value:
        return PQTransportPolicy.STRICT_PQ
    raise ValueError(f"{PROVIDER_TLS_PROFILE_ENV} must be 'default' or 'strict-pq', got: {raw!r}")


def is_local_http_endpoint(base_url: str | None) -> bool:
    """Return True only for plain ``http://`` URLs targeting local loopback."""
    if not base_url or not isinstance(base_url, str):
        return False
    try:
        parsed = urlparse(base_url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "http":
        return False
    hostname = (parsed.hostname or "").lower().rstrip(".")
    return hostname in _LOCAL_LOOPBACK_HOSTS


def inspect_runtime_tls_capabilities(
    *,
    policy: PQTransportPolicy | None = None,
) -> RuntimeTLSCapabilities:
    """Inspect local Python/OpenSSL hybrid PQ capabilities with zero network I/O."""
    active_policy = policy if policy is not None else get_provider_tls_policy()
    py_ver = ".".join(str(part) for part in sys.version_info[:3])
    supports_group_introspection = hasattr(ssl.SSLSocket, "group")
    try:
        ctx = ssl.create_default_context()
    except ssl.SSLError:
        return RuntimeTLSCapabilities(
            python_version=py_ver,
            openssl_version=ssl.OPENSSL_VERSION,
            supports_set_groups=False,
            supports_get_groups=False,
            supports_negotiated_group_introspection=supports_group_introspection,
            default_pq_hybrid_groups=(),
            pq_enforcement_supported=False,
            active_provider_policy=active_policy,
        )
    set_groups_fn = getattr(ctx, "set_groups", None)
    get_groups_fn = getattr(ctx, "get_groups", None)
    supports_set_groups = callable(set_groups_fn)
    supports_get_groups = callable(get_groups_fn)

    default_groups: list[str] = []
    if supports_get_groups and callable(get_groups_fn):
        raw_groups = get_groups_fn()
        if isinstance(raw_groups, (list, tuple)):
            default_groups = [str(g) for g in raw_groups if isinstance(g, str)]

    pq_groups = tuple(g for g in STRICT_PQ_HYBRID_GROUPS if g in default_groups)
    if not pq_groups:
        pq_groups = tuple(g for g in default_groups if is_pq_hybrid_group(g))

    enforcement_supported = (
        supports_set_groups
        and supports_get_groups
        and supports_group_introspection
        and len(pq_groups) > 0
    )

    return RuntimeTLSCapabilities(
        python_version=py_ver,
        openssl_version=ssl.OPENSSL_VERSION,
        supports_set_groups=supports_set_groups,
        supports_get_groups=supports_get_groups,
        supports_negotiated_group_introspection=supports_group_introspection,
        default_pq_hybrid_groups=pq_groups,
        pq_enforcement_supported=enforcement_supported,
        active_provider_policy=active_policy,
        cnsa2_hybrid_group_available=any(is_cnsa2_hybrid_group(g) for g in pq_groups),
    )


def build_provider_ssl_context(
    policy: PQTransportPolicy | None = None,
    *,
    cafile: str | None = None,
) -> ssl.SSLContext:
    """Create a validated SSLContext configured for ``policy``."""
    active_policy = policy if policy is not None else get_provider_tls_policy()
    ctx = ssl.create_default_context(cafile=cafile)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    if active_policy is PQTransportPolicy.DEFAULT:
        return ctx

    set_groups_fn = getattr(ctx, "set_groups", None)
    get_groups_fn = getattr(ctx, "get_groups", None)
    if (
        not callable(set_groups_fn)
        or not callable(get_groups_fn)
        or not hasattr(ssl.SSLSocket, "group")
    ):
        raise PQTransportPolicyError(
            "strict-pq provider TLS requires Python/OpenSSL support for "
            "SSLContext.set_groups, SSLContext.get_groups, and SSLSocket.group() "
            f"(running Python {'.'.join(map(str, sys.version_info[:3]))}, {ssl.OPENSSL_VERSION})"
        )

    raw_groups = get_groups_fn()
    available = [
        group
        for group in STRICT_PQ_HYBRID_GROUPS
        if isinstance(raw_groups, (list, tuple)) and group in raw_groups
    ]
    if not available and isinstance(raw_groups, (list, tuple)):
        available = [str(g) for g in raw_groups if isinstance(g, str) and is_pq_hybrid_group(g)]
    if not available:
        raise PQTransportPolicyError(
            "strict-pq provider TLS requires ML-KEM hybrid groups in OpenSSL, "
            f"none available on {ssl.OPENSSL_VERSION}"
        )

    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    set_groups_fn(":".join(available))
    return ctx


def extract_ssl_object_from_response(response: Any) -> Any | None:
    """Extract the underlying SSLSocket/SSLObject from an httpx/httpx2 Response."""
    extensions = getattr(response, "extensions", None)
    if not isinstance(extensions, dict):
        return None
    stream = extensions.get("network_stream")
    if stream is None:
        return None
    get_extra_info = getattr(stream, "get_extra_info", None)
    if callable(get_extra_info):
        return get_extra_info("ssl_object")
    return None


def verify_negotiated_tls_group(
    ssl_object: Any | None,
    *,
    policy: PQTransportPolicy,
) -> TLSHandshakeObservation:
    """Inspect a completed TLS socket and fail closed under ``strict-pq``."""
    if ssl_object is None:
        if policy is PQTransportPolicy.STRICT_PQ:
            raise PQTransportPolicyError(
                "strict-pq provider TLS could not verify the negotiated TLS key exchange group "
                "(missing ssl_object)"
            )
        return TLSHandshakeObservation(
            tls_version=None,
            negotiated_group=None,
            is_pq_hybrid=False,
            policy=policy,
        )

    version_fn = getattr(ssl_object, "version", None)
    tls_version = version_fn() if callable(version_fn) else None

    group_fn = getattr(ssl_object, "group", None)
    negotiated_group = group_fn() if callable(group_fn) else None
    pq_hybrid = is_pq_hybrid_group(negotiated_group)
    cnsa2_hybrid = is_cnsa2_hybrid_group(negotiated_group)

    if policy is PQTransportPolicy.STRICT_PQ:
        if tls_version != "TLSv1.3":
            raise PQTransportPolicyError(
                f"strict-pq provider TLS requires TLSv1.3, got {tls_version or 'unknown'}"
            )
        if not negotiated_group:
            raise PQTransportPolicyError(
                "strict-pq provider TLS failed closed: runtime did not report "
                "a negotiated TLS key exchange group"
            )
        if not pq_hybrid:
            raise PQTransportPolicyError(
                f"strict-pq provider TLS rejected classical-only key exchange group "
                f"{negotiated_group!r} (TLS {tls_version or 'unknown'})"
            )

    return TLSHandshakeObservation(
        tls_version=str(tls_version) if tls_version else None,
        negotiated_group=str(negotiated_group) if negotiated_group else None,
        is_pq_hybrid=pq_hybrid,
        policy=policy,
        is_cnsa2_hybrid=cnsa2_hybrid,
    )


class PQEnforcingSyncTransport:
    """Sync HTTP transport wrapper verifying post-handshake PQ key exchange."""

    def __init__(self, inner: Any, *, policy: PQTransportPolicy) -> None:
        self._inner = inner
        self._policy = policy
        self.last_observation: TLSHandshakeObservation | None = None

    def handle_request(self, request: Any) -> Any:
        """Execute a synchronous HTTP request and enforce PQ key exchange on HTTPS."""
        response = self._inner.handle_request(request)
        scheme = str(getattr(getattr(request, "url", None), "scheme", "")).lower()
        if scheme == "https":
            try:
                ssl_object = extract_ssl_object_from_response(response)
                observation = verify_negotiated_tls_group(ssl_object, policy=self._policy)
                self.last_observation = observation
                if self._policy is PQTransportPolicy.STRICT_PQ:
                    logger.debug(
                        "Verified strict-pq provider TLS handshake: %s group=%s",
                        observation.tls_version,
                        observation.negotiated_group,
                    )
            except Exception:
                close_fn = getattr(response, "close", None)
                if callable(close_fn):
                    close_fn()
                raise
        return response

    def close(self) -> None:
        """Close the wrapped transport."""
        self._inner.close()

    def __enter__(self) -> PQEnforcingSyncTransport:
        enter_fn = getattr(self._inner, "__enter__", None)
        if callable(enter_fn):
            enter_fn()
        return self

    def __exit__(self, *args: Any) -> Any:
        exit_fn = getattr(self._inner, "__exit__", None)
        if callable(exit_fn):
            return exit_fn(*args)
        self.close()
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def create_pq_enforcing_transport(
    transport_cls: type[Any],
    *,
    policy: PQTransportPolicy,
    ssl_context: ssl.SSLContext | None = None,
    trust_env: bool = True,
    **kwargs: Any,
) -> Any:
    """Build an httpx/httpx2 sync transport enforcing ``policy``."""
    context = ssl_context or build_provider_ssl_context(policy)
    inner = transport_cls(verify=context, trust_env=trust_env, **kwargs)
    return PQEnforcingSyncTransport(inner, policy=policy)


def create_provider_httpx_client(
    httpx_module: Any,
    *,
    timeout: float = 15.0,
    follow_redirects: bool = False,
    trust_env: bool = True,
) -> Any:
    """Build an httpx Client for confidential provider egress enforcing active TLS policy."""
    client_kwargs: dict[str, Any] = {
        "follow_redirects": follow_redirects,
        "timeout": timeout,
    }
    if not trust_env:
        client_kwargs["trust_env"] = False
    policy = get_provider_tls_policy()
    if policy is PQTransportPolicy.STRICT_PQ:
        client_kwargs["transport"] = create_pq_enforcing_transport(
            httpx_module.HTTPTransport,
            policy=policy,
            trust_env=trust_env,
        )
    return httpx_module.Client(**client_kwargs)
