# Post-Quantum Transport Profile Qualification

Tracks issue `#452`: forward qualification and selective enforcement of
post-quantum (PQ) hybrid TLS 1.3 key exchange across Primr's documented
transport boundaries. This is a forward readiness profile rather than a claim of
cryptographic compromise on current classical deployments.

## Purpose and Scope

Confidential prompts, strategy drafts, and research inputs sent to remote LLM
providers have a multi-year confidentiality horizon ("harvest now, decrypt
later"). Public website scraping has a different threat and compatibility
profile: ordinary public hosts often lag behind OpenSSL 3.5+ ML-KEM deployment
and should not break research scraping when legacy endpoints negotiate
classical curves.

Primr therefore separates confidential provider egress from public web scraping,
keyless `prep_company`, control-plane authentication, and release provenance.

## Policy Modes (`PRIMR_PROVIDER_TLS_PROFILE`)

Set `PRIMR_PROVIDER_TLS_PROFILE` (inherited automatically by supervised MCP and
A2A workers) to select the confidential provider transport policy:

| Mode | Behavior |
|------|----------|
| `default` (unset or `"default"`) | Preserves standard TLS 1.2+ certificate-verified behavior (`CERT_REQUIRED`, hostname checks enabled, redirects disabled). OpenSSL 3.5+ still negotiates hybrid groups such as `X25519MLKEM768` opportunistically when offered by the peer. |
| `strict-pq` (`"strict-pq"`) | Enforces TLS 1.3 minimum on remote HTTPS provider connections (both in `SSLContext.minimum_version` and post-handshake in `verify_negotiated_tls_group`), restricts supported groups to ML-KEM hybrid groups (`X25519MLKEM768`, `SecP256r1MLKEM768`, `SecP384r1MLKEM1024`), and verifies `ssl_object.version() == "TLSv1.3"` and `ssl_object.group()` post-handshake before returning a response. Fails closed on TLS 1.2 or unknown protocol versions, classical-only groups, missing group telemetry, non-loopback `http://` URLs, or unsupported OpenSSL runtimes. Permits loopback `http://localhost` / `http://127.0.0.1` / `http://[::1]` for local inference with `trust_env=False`. |

Reference standards and migration context:

- NIST FIPS 203 (ML-KEM)
- NIST IR 8547 (Transition to Post-Quantum Cryptography Standards, final Oct 2026: classical public-key cryptography deprecated after 2030 and disallowed after 2035)
- IETF RFC 10024 (Hybrid Key Exchange in TLS 1.3; commercial internet hybrid group `X25519MLKEM768`, code point `0x11EC`)
- NSA CNSA 2.0 (CNSS Policy 15: Jan 1, 2027 acquisition gate, Dec 31, 2030 legacy retirement, Dec 31, 2031 operational mandate; CNSA 2.0 hybrid TLS 1.3 group `SecP384r1MLKEM1024`, surfaced separately via `cnsa2_hybrid_group_available` and `is_cnsa2_hybrid`)

## Transport Boundary Inventory

Owned in `src/primr/utils/pq_transport.py` (`TRANSPORT_BOUNDARY_INVENTORY`):

| Boundary | Surfaces & Owner Modules | Transport Stack | `strict-pq` Behavior |
|----------|--------------------------|-----------------|----------------------|
| Confidential provider egress | `openai_sdk_transport` (`src/primr/ai/openai_transport.py` for OpenAI, xAI/Grok, OpenRouter, Azure Foundry, OpenAI-compatible) | `httpx2` / `DefaultHttpxClient` | Supported; enforces ML-KEM hybrid groups on HTTPS and loopback-only HTTP for local models |
| Confidential provider egress | `anthropic_provider` (`src/primr/ai/providers/anthropic.py`) | `httpx2` / `DefaultHttpxClient` | Supported; injects `PQEnforcingSyncTransport` when `strict-pq` is set |
| Confidential provider egress | `gemini_provider` (`src/primr/ai/genai_factory.py`) | `httpx` / `google.genai.types.HttpOptions` | Supported; passes strict-pq `httpx_client` into `HttpOptions` |
| Confidential provider egress | `bedrock_provider` (`src/primr/ai/providers/bedrock.py`) | `botocore` / `urllib3` | Unsupported; fails closed with `PQTransportPolicyError` under `strict-pq` |
| Confidential provider egress | `local_loopback_inference` (`src/primr/ai/local_inference.py`) | Loopback HTTP | Loopback-only; no remote wire egress |
| Confidential provider egress | `provider_aux_egress` (`src/primr/utils/pq_transport.py` wrapper for `cli_init`, OpenRouter `/key`, `skill_pack/image_generation`) | `httpx` / `openai_transport` | Supported; enforces `follow_redirects=False` and `strict-pq` hybrid KEX across key probes and optional image calls |
| Public web scraping & prep | `safe_http`, `pooled_http_client`, `scraping_httpx_requests`, `scraping_curl_cffi`, `scraping_browsers`, `keyless_prep_mcp_a2a`, `version_update_check` | `httpx`, `requests`, `curl_cffi`, Chromium proxy, PyPI check | Intentionally decoupled; retains SSRF pinning, redirect validation, cert checks, and classical web compatibility |
| Control planes | `mcp_http_control_plane`, `a2a_control_plane`, `rest_api_scaffold` | Starlette / FastAPI / Uvicorn / `httpx` | Terminates behind operator TLS/proxy infrastructure; HMAC-SHA256 JWTs and bearer scopes |
| Release & supply chain | `release_attestation` (`.github/workflows/release.yml`) | OIDC + Sigstore / SLSA | Build provenance and package signing only |

## Explicit Cryptographic Non-Claims

1. **TLS hybrid key exchange is not PQ certificate authentication.** Server
   identities and trust chains still rely on classical X.509 signatures (for
   example ECDSA or RSA) until PQ certificate hierarchies are standardized and
   deployed across hosts and CAs.
2. **HMAC-SHA256 JWTs and bearer tokens are not PQ authentication.** They protect
   configured MCP/A2A HTTP scopes today using symmetric HMAC verification.
3. **Sigstore and SLSA provenance are not claimed as PQ signatures.** Release
   attestation remains classical OIDC/Sigstore signing.
4. **No NIST FIPS validation is claimed.** `RuntimeTLSCapabilities.fips_validated`
   is always `False`; OpenSSL ML-KEM group availability does not constitute a
   FIPS 140-3 validated module claim.

## Diagnostics & Synthetic Qualification

- **Offline diagnostics:** `primr doctor` reports the active profile, OpenSSL
  version, supported ML-KEM hybrid groups (`X25519MLKEM768`, `SecP256r1MLKEM768`,
  `SecP384r1MLKEM1024`), and explicit non-claims without making network calls.
  `get_doctor_status()` exposes the same body-free `transport_security` object
  (including `cnsa2_hybrid_group_available` for `SecP384r1MLKEM1024` and
  `fips_validated: false`) over MCP and A2A health checks, marking configuration
  unhealthy if `PRIMR_PROVIDER_TLS_PROFILE` is invalid or `strict-pq` is
  unsupported on the current runtime.
- **$0.00 synthetic TLS tests:** `tests/security/test_pq_transport.py` runs an
  ephemeral loopback TLS server with real self-signed localhost certificates
  over both `httpx` and `httpx2` to verify:
  - OpenSSL 3.5+ negotiates `X25519MLKEM768` and CNSA 2.0 `SecP384r1MLKEM1024`
    under `strict-pq` (`TLSv1.3`).
  - Classical-only `x25519` and TLS 1.2-only servers work in `default` mode and
    fail closed under `strict-pq`.
  - Older OpenSSL builds without ML-KEM hybrid groups fail closed when
    `strict-pq` is configured.
  - Public scraping helpers continue working normally even when
    `PRIMR_PROVIDER_TLS_PROFILE=strict-pq` is active.
- **Live provider endpoint verification (out of $0.00 CI scope):** Actual TLS
  group negotiation against external provider APIs depends on each upstream
  edge and can be tested optionally by an operator when authorized.
