"""Synthetic zero-spend tests for PQ transport profile policy and boundary isolation (#452)."""

from __future__ import annotations

import ipaddress
import ssl
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import httpx2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from primr.ai.genai_factory import default_genai_http_options
from primr.ai.openai_transport import create_openai_sdk_client
from primr.ai.providers.anthropic import AnthropicProvider
from primr.ai.providers.bedrock import BedrockProvider
from primr.config.env import is_supervised_worker_env_allowed
from primr.core import cli_doctor
from primr.data.http_client import HTTPClient
from primr.data.pinned_requests import PinnedHTTPAdapter
from primr.data.safe_http import safe_http_get
from primr.mcp_server.doctor_status import get_doctor_status
from primr.utils.pq_transport import (
    CNSA2_HYBRID_GROUPS,
    PROVIDER_TLS_PROFILE_ENV,
    STRICT_PQ_HYBRID_GROUPS,
    TRANSPORT_BOUNDARY_INVENTORY,
    PQEnforcingSyncTransport,
    PQTransportPolicy,
    PQTransportPolicyError,
    TransportBoundary,
    build_provider_ssl_context,
    create_pq_enforcing_transport,
    extract_ssl_object_from_response,
    get_provider_tls_policy,
    inspect_runtime_tls_capabilities,
    is_cnsa2_hybrid_group,
    is_local_http_endpoint,
    is_pq_hybrid_group,
    verify_negotiated_tls_group,
)


class _OkHandler(BaseHTTPRequestHandler):
    """Minimal localhost HTTPS handler for synthetic TLS negotiation tests."""

    def do_GET(self) -> None:
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def _write_localhost_cert(tmp_path: Path) -> tuple[Path, Path]:
    """Generate an ephemeral self-signed localhost ECDSA certificate on disk."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "localhost-cert.pem"
    key_path = tmp_path / "localhost-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def _start_loopback_tls_server(
    cert_path: Path,
    key_path: Path,
    *,
    server_groups: str | None = None,
    minimum_version: ssl.TLSVersion = ssl.TLSVersion.TLSv1_3,
    maximum_version: ssl.TLSVersion | None = None,
) -> tuple[HTTPServer, threading.Thread, int]:
    """Start an ephemeral localhost TLS HTTP server with optional version/group bounds."""
    httpd = HTTPServer(("127.0.0.1", 0), _OkHandler)
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    server_ctx.minimum_version = minimum_version
    if maximum_version is not None:
        server_ctx.maximum_version = maximum_version
    if server_groups is not None:
        set_groups = getattr(server_ctx, "set_groups", None)
        if not callable(set_groups):
            httpd.server_close()
            pytest.skip("OpenSSL runtime lacks SSLContext.set_groups")
        set_groups(server_groups)
    httpd.socket = server_ctx.wrap_socket(httpd.socket, server_side=True)
    port = int(httpd.server_address[1])
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread, port


@pytest.fixture(autouse=True)
def _clean_tls_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PROVIDER_TLS_PROFILE_ENV, raising=False)


class TestPolicyAndInventory:
    """Validate policy parsing, inventory coverage, and cryptographic non-claims."""

    def test_policy_parsing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert get_provider_tls_policy() is PQTransportPolicy.DEFAULT
        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "default")
        assert get_provider_tls_policy() is PQTransportPolicy.DEFAULT
        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, " strict-pq ")
        assert get_provider_tls_policy() is PQTransportPolicy.STRICT_PQ
        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "classical-only")
        with pytest.raises(ValueError, match="default.*strict-pq"):
            get_provider_tls_policy()

    def test_supervised_worker_inherits_provider_tls_profile(self) -> None:
        assert is_supervised_worker_env_allowed(PROVIDER_TLS_PROFILE_ENV) is True

    @pytest.mark.parametrize(
        ("group_name", "expected"),
        [
            ("X25519MLKEM768", True),
            ("SecP256r1MLKEM768", True),
            ("SecP384r1MLKEM1024", True),
            ("x25519_mlkem768", True),
            ("X25519", False),
            ("secp256r1", False),
            ("", False),
            (None, False),
        ],
    )
    def test_is_pq_hybrid_group(self, group_name: str | None, expected: bool) -> None:
        assert is_pq_hybrid_group(group_name) is expected

    @pytest.mark.parametrize(
        ("group_name", "expected"),
        [
            ("SecP384r1MLKEM1024", True),
            ("p384_mlkem1024", True),
            ("X25519MLKEM768", False),
            ("SecP256r1MLKEM768", False),
            ("X25519", False),
            ("", False),
            (None, False),
        ],
    )
    def test_is_cnsa2_hybrid_group(self, group_name: str | None, expected: bool) -> None:
        assert CNSA2_HYBRID_GROUPS == ("SecP384r1MLKEM1024",)
        assert is_cnsa2_hybrid_group(group_name) is expected

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("http://127.0.0.1:11434/v1", True),
            ("http://localhost:8000/v1", True),
            ("http://[::1]:8080/v1", True),
            ("https://127.0.0.1:8443/v1", False),
            ("http://api.example.com/v1", False),
            ("http://10.0.0.5:11434/v1", False),
            ("", False),
            (None, False),
        ],
    )
    def test_is_local_http_endpoint(self, url: str | None, expected: bool) -> None:
        assert is_local_http_endpoint(url) is expected

    def test_inventory_and_explicit_non_claims(self) -> None:
        by_id = {record.surface_id: record for record in TRANSPORT_BOUNDARY_INVENTORY}
        expected_ids = {
            "openai_sdk_transport",
            "anthropic_provider",
            "gemini_provider",
            "bedrock_provider",
            "local_loopback_inference",
            "provider_aux_egress",
            "safe_http",
            "pooled_http_client",
            "scraping_httpx_requests",
            "scraping_curl_cffi",
            "scraping_browsers",
            "keyless_prep_mcp_a2a",
            "version_update_check",
            "mcp_http_control_plane",
            "a2a_control_plane",
            "rest_api_scaffold",
            "release_attestation",
        }
        assert set(by_id) == expected_ids
        assert by_id["keyless_prep_mcp_a2a"].boundary is TransportBoundary.PUBLIC_SCRAPING
        assert all(
            record.public_compat_preserved
            for record in TRANSPORT_BOUNDARY_INVENTORY
            if record.boundary is TransportBoundary.PUBLIC_SCRAPING
        )

        caps = inspect_runtime_tls_capabilities()
        payload = caps.to_dict()
        expected_cnsa2 = "SecP384r1MLKEM1024" in caps.default_pq_hybrid_groups
        assert caps.cnsa2_hybrid_group_available is expected_cnsa2
        assert payload["cnsa2_hybrid_group_available"] is expected_cnsa2
        assert caps.tls_hybrid_establishes_pq_cert_auth is False
        assert caps.hmac_jwt_is_pq_auth is False
        assert caps.release_attestation_is_pq_auth is False
        assert caps.fips_validated is False
        assert payload["tls_hybrid_establishes_pq_cert_auth"] is False
        assert payload["hmac_jwt_is_pq_auth"] is False
        assert payload["release_attestation_is_pq_auth"] is False
        assert payload["fips_validated"] is False


class TestPostHandshakeVerification:
    """Verify fail-closed behavior regardless of OpenSSL build age."""

    def test_verify_negotiated_group_accepts_pq_and_rejects_classical_or_unknown(self) -> None:
        for group in STRICT_PQ_HYBRID_GROUPS:
            ssl_obj = SimpleNamespace(version=lambda: "TLSv1.3", group=lambda g=group: g)
            obs = verify_negotiated_tls_group(ssl_obj, policy=PQTransportPolicy.STRICT_PQ)
            assert obs.is_pq_hybrid is True
            assert obs.negotiated_group == group
            assert obs.is_cnsa2_hybrid is (group == "SecP384r1MLKEM1024")

        for downgraded_version in ("TLSv1.2", None):
            downgraded = SimpleNamespace(
                version=lambda v=downgraded_version: v,
                group=lambda: "X25519MLKEM768",
            )
            with pytest.raises(PQTransportPolicyError, match="requires TLSv1.3"):
                verify_negotiated_tls_group(downgraded, policy=PQTransportPolicy.STRICT_PQ)

        classical = SimpleNamespace(version=lambda: "TLSv1.3", group=lambda: "X25519")
        default_obs = verify_negotiated_tls_group(classical, policy=PQTransportPolicy.DEFAULT)
        assert default_obs.is_pq_hybrid is False

        with pytest.raises(PQTransportPolicyError, match="classical-only"):
            verify_negotiated_tls_group(classical, policy=PQTransportPolicy.STRICT_PQ)

        with pytest.raises(PQTransportPolicyError, match="did not report"):
            verify_negotiated_tls_group(
                SimpleNamespace(version=lambda: "TLSv1.3", group=lambda: None),
                policy=PQTransportPolicy.STRICT_PQ,
            )

        with pytest.raises(PQTransportPolicyError, match="missing ssl_object"):
            verify_negotiated_tls_group(None, policy=PQTransportPolicy.STRICT_PQ)

    def test_transport_wrapper_closes_response_on_classical_downgrade(self) -> None:
        fake_response = MagicMock()
        fake_stream = MagicMock()
        fake_stream.get_extra_info.return_value = SimpleNamespace(
            version=lambda: "TLSv1.3",
            group=lambda: "X25519",
        )
        fake_response.extensions = {"network_stream": fake_stream}

        inner = MagicMock()
        inner.handle_request.return_value = fake_response
        wrapper = PQEnforcingSyncTransport(inner, policy=PQTransportPolicy.STRICT_PQ)
        request = SimpleNamespace(url=SimpleNamespace(scheme="https"))

        with pytest.raises(PQTransportPolicyError, match="classical-only"):
            wrapper.handle_request(request)
        fake_response.close.assert_called_once()

    def test_transport_wrapper_closes_response_on_tls12_downgrade(self) -> None:
        fake_response = MagicMock()
        fake_stream = MagicMock()
        fake_stream.get_extra_info.return_value = SimpleNamespace(
            version=lambda: "TLSv1.2",
            group=lambda: "X25519MLKEM768",
        )
        fake_response.extensions = {"network_stream": fake_stream}

        inner = MagicMock()
        inner.handle_request.return_value = fake_response
        wrapper = PQEnforcingSyncTransport(inner, policy=PQTransportPolicy.STRICT_PQ)
        request = SimpleNamespace(url=SimpleNamespace(scheme="https"))

        with pytest.raises(PQTransportPolicyError, match="requires TLSv1.3"):
            wrapper.handle_request(request)
        fake_response.close.assert_called_once()

    def test_transport_wrapper_allows_loopback_http_even_under_strict_pq(self) -> None:
        fake_response = MagicMock()
        inner = MagicMock()
        inner.handle_request.return_value = fake_response
        wrapper = PQEnforcingSyncTransport(inner, policy=PQTransportPolicy.STRICT_PQ)
        request = SimpleNamespace(url=SimpleNamespace(scheme="http"))

        assert wrapper.handle_request(request) is fake_response


class TestSyntheticLocalhostTLS:
    """Real loopback TLS 1.3 handshake qualification across httpx and httpx2."""

    @pytest.mark.parametrize(
        ("client_mod", "transport_cls"),
        [
            (httpx, httpx.HTTPTransport),
            (httpx2, httpx2.HTTPTransport),
        ],
    )
    def test_loopback_pq_negotiation_and_classical_rejection(
        self,
        tmp_path: Path,
        client_mod: Any,
        transport_cls: type[Any],
    ) -> None:
        cert_path, key_path = _write_localhost_cert(tmp_path)
        caps = inspect_runtime_tls_capabilities()

        if not caps.pq_enforcement_supported:
            with pytest.raises(PQTransportPolicyError):
                build_provider_ssl_context(PQTransportPolicy.STRICT_PQ, cafile=str(cert_path))

            httpd, thread, port = _start_loopback_tls_server(cert_path, key_path)
            try:
                default_ctx = build_provider_ssl_context(
                    PQTransportPolicy.DEFAULT, cafile=str(cert_path)
                )
                transport = create_pq_enforcing_transport(
                    transport_cls,
                    policy=PQTransportPolicy.DEFAULT,
                    ssl_context=default_ctx,
                    trust_env=False,
                )
                with client_mod.Client(transport=transport) as client:
                    resp = client.get(f"https://127.0.0.1:{port}/health")
                    assert resp.status_code == 200
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=5)
            return

        # 1. Server offering ML-KEM hybrid succeeds under strict-pq with X25519MLKEM768.
        httpd_pq, thread_pq, port_pq = _start_loopback_tls_server(
            cert_path, key_path, server_groups="X25519MLKEM768"
        )
        try:
            pq_ctx = build_provider_ssl_context(PQTransportPolicy.STRICT_PQ, cafile=str(cert_path))
            transport = create_pq_enforcing_transport(
                transport_cls,
                policy=PQTransportPolicy.STRICT_PQ,
                ssl_context=pq_ctx,
                trust_env=False,
            )
            with client_mod.Client(transport=transport) as client:
                with client.stream("GET", f"https://127.0.0.1:{port_pq}/health") as resp:
                    assert resp.status_code == 200
                    ssl_obj = extract_ssl_object_from_response(resp)
                    obs = verify_negotiated_tls_group(ssl_obj, policy=PQTransportPolicy.STRICT_PQ)
                    assert obs.tls_version == "TLSv1.3"
                    assert obs.negotiated_group == "X25519MLKEM768"
                    assert obs.is_pq_hybrid is True
                assert transport.last_observation is not None
                assert transport.last_observation.negotiated_group == "X25519MLKEM768"
        finally:
            httpd_pq.shutdown()
            httpd_pq.server_close()
            thread_pq.join(timeout=5)

        # 2. Server restricted to classical X25519 works in default mode, fails closed in strict-pq.
        httpd_cl, thread_cl, port_cl = _start_loopback_tls_server(
            cert_path, key_path, server_groups="X25519"
        )
        try:
            default_ctx = build_provider_ssl_context(
                PQTransportPolicy.DEFAULT, cafile=str(cert_path)
            )
            default_transport = create_pq_enforcing_transport(
                transport_cls,
                policy=PQTransportPolicy.DEFAULT,
                ssl_context=default_ctx,
                trust_env=False,
            )
            with client_mod.Client(transport=default_transport) as client:
                with client.stream("GET", f"https://127.0.0.1:{port_cl}/health") as resp:
                    assert resp.status_code == 200
                    ssl_obj = extract_ssl_object_from_response(resp)
                    obs = verify_negotiated_tls_group(ssl_obj, policy=PQTransportPolicy.DEFAULT)
                    assert obs.negotiated_group is not None
                    assert obs.negotiated_group.lower() == "x25519"
                    assert obs.is_pq_hybrid is False
                assert default_transport.last_observation is not None
                assert default_transport.last_observation.negotiated_group is not None
                assert default_transport.last_observation.negotiated_group.lower() == "x25519"

            strict_ctx = build_provider_ssl_context(
                PQTransportPolicy.STRICT_PQ, cafile=str(cert_path)
            )
            strict_transport = create_pq_enforcing_transport(
                transport_cls,
                policy=PQTransportPolicy.STRICT_PQ,
                ssl_context=strict_ctx,
                trust_env=False,
            )
            with (
                client_mod.Client(transport=strict_transport) as client,
                pytest.raises(
                    (httpx.HTTPError, httpx2.HTTPError, ssl.SSLError, PQTransportPolicyError)
                ),
            ):
                client.get(f"https://127.0.0.1:{port_cl}/health")
        finally:
            httpd_cl.shutdown()
            httpd_cl.server_close()
            thread_cl.join(timeout=5)

        # 3. TLS 1.2-only server connects in default mode and fails closed under strict-pq.
        httpd_t12, thread_t12, port_t12 = _start_loopback_tls_server(
            cert_path,
            key_path,
            minimum_version=ssl.TLSVersion.TLSv1_2,
            maximum_version=ssl.TLSVersion.TLSv1_2,
        )
        try:
            default_t12_ctx = build_provider_ssl_context(
                PQTransportPolicy.DEFAULT, cafile=str(cert_path)
            )
            default_t12_transport = create_pq_enforcing_transport(
                transport_cls,
                policy=PQTransportPolicy.DEFAULT,
                ssl_context=default_t12_ctx,
                trust_env=False,
            )
            with client_mod.Client(transport=default_t12_transport) as client:
                with client.stream("GET", f"https://127.0.0.1:{port_t12}/health") as resp:
                    assert resp.status_code == 200
                    ssl_obj = extract_ssl_object_from_response(resp)
                    obs = verify_negotiated_tls_group(ssl_obj, policy=PQTransportPolicy.DEFAULT)
                    assert obs.tls_version == "TLSv1.2"
                    assert obs.is_pq_hybrid is False

            strict_t12_ctx = build_provider_ssl_context(
                PQTransportPolicy.STRICT_PQ, cafile=str(cert_path)
            )
            strict_t12_transport = create_pq_enforcing_transport(
                transport_cls,
                policy=PQTransportPolicy.STRICT_PQ,
                ssl_context=strict_t12_ctx,
                trust_env=False,
            )
            with (
                client_mod.Client(transport=strict_t12_transport) as client,
                pytest.raises(
                    (httpx.HTTPError, httpx2.HTTPError, ssl.SSLError, PQTransportPolicyError)
                ),
            ):
                client.get(f"https://127.0.0.1:{port_t12}/health")
        finally:
            httpd_t12.shutdown()
            httpd_t12.server_close()
            thread_t12.join(timeout=5)

        # 4. CNSA 2.0 hybrid group SecP384r1MLKEM1024 negotiates cleanly when runtime supports it.
        if caps.cnsa2_hybrid_group_available:
            httpd_cnsa, thread_cnsa, port_cnsa = _start_loopback_tls_server(
                cert_path, key_path, server_groups="SecP384r1MLKEM1024"
            )
            try:
                cnsa_ctx = build_provider_ssl_context(
                    PQTransportPolicy.STRICT_PQ, cafile=str(cert_path)
                )
                cnsa_transport = create_pq_enforcing_transport(
                    transport_cls,
                    policy=PQTransportPolicy.STRICT_PQ,
                    ssl_context=cnsa_ctx,
                    trust_env=False,
                )
                with client_mod.Client(transport=cnsa_transport) as client:
                    with client.stream("GET", f"https://127.0.0.1:{port_cnsa}/health") as resp:
                        assert resp.status_code == 200
                        ssl_obj = extract_ssl_object_from_response(resp)
                        obs = verify_negotiated_tls_group(
                            ssl_obj, policy=PQTransportPolicy.STRICT_PQ
                        )
                        assert obs.tls_version == "TLSv1.3"
                        assert obs.negotiated_group == "SecP384r1MLKEM1024"
                        assert obs.is_pq_hybrid is True
                        assert obs.is_cnsa2_hybrid is True
                    assert cnsa_transport.last_observation is not None
                    assert cnsa_transport.last_observation.is_cnsa2_hybrid is True
            finally:
                httpd_cnsa.shutdown()
                httpd_cnsa.server_close()
                thread_cnsa.join(timeout=5)


class TestProviderAndBoundaryWiring:
    """Verify confidential providers enforce strict-pq while public scraping stays decoupled."""

    def test_openai_transport_strict_pq_and_loopback_http(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_openai = MagicMock()

        create_openai_sdk_client(
            fake_openai,
            api_key="test-key",
            base_url="https://api.example.com/v1",
            trust_env=False,
        )
        default_kwargs = fake_openai.DefaultHttpxClient.call_args.kwargs
        assert default_kwargs == {"follow_redirects": False, "trust_env": False}

        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")
        if not inspect_runtime_tls_capabilities().pq_enforcement_supported:
            with pytest.raises(PQTransportPolicyError):
                create_openai_sdk_client(
                    fake_openai,
                    api_key="test-key",
                    base_url="https://api.example.com/v1",
                )
        else:
            fake_openai.reset_mock()
            create_openai_sdk_client(
                fake_openai,
                api_key="test-key",
                base_url="https://api.example.com/v1",
                trust_env=False,
            )
            strict_kwargs = fake_openai.DefaultHttpxClient.call_args.kwargs
            assert strict_kwargs["follow_redirects"] is False
            assert strict_kwargs["trust_env"] is False
            assert isinstance(strict_kwargs["transport"], PQEnforcingSyncTransport)

        with pytest.raises(PQTransportPolicyError, match="requires HTTPS"):
            create_openai_sdk_client(
                fake_openai,
                api_key="test-key",
                base_url="http://api.example.com/v1",
            )

        fake_openai.reset_mock()
        create_openai_sdk_client(
            fake_openai,
            api_key="ollama",
            base_url="http://127.0.0.1:11434/v1",
            trust_env=False,
        )
        local_kwargs = fake_openai.DefaultHttpxClient.call_args.kwargs
        assert local_kwargs == {"follow_redirects": False, "trust_env": False}

    def test_anthropic_provider_wires_strict_pq_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        provider = AnthropicProvider()
        anthropic_cls = MagicMock()
        fake_anthropic = SimpleNamespace(
            Anthropic=anthropic_cls,
            DefaultHttpxClient=httpx2.Client,
        )

        with patch.dict(sys.modules, {"anthropic": fake_anthropic}):
            provider._get_client()
            assert "http_client" not in anthropic_cls.call_args.kwargs

            provider._client = None
            anthropic_cls.reset_mock()
            monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")
            if not inspect_runtime_tls_capabilities().pq_enforcement_supported:
                with pytest.raises(PQTransportPolicyError):
                    provider._get_client()
                return

            provider._get_client()
            http_client = anthropic_cls.call_args.kwargs["http_client"]
            try:
                assert isinstance(http_client._transport, PQEnforcingSyncTransport)
            finally:
                http_client.close()

    def test_genai_factory_wires_strict_pq_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        default_opts = default_genai_http_options()
        assert getattr(default_opts, "httpx_client", None) is None

        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")
        if not inspect_runtime_tls_capabilities().pq_enforcement_supported:
            with pytest.raises(PQTransportPolicyError):
                default_genai_http_options()
            return

        strict_opts = default_genai_http_options()
        assert strict_opts.httpx_client is not None
        try:
            assert isinstance(strict_opts.httpx_client._transport, PQEnforcingSyncTransport)
        finally:
            strict_opts.httpx_client.close()

    def test_bedrock_fails_closed_under_strict_pq(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")
        provider = BedrockProvider()
        with pytest.raises(PQTransportPolicyError, match="botocore"):
            provider._runtime_client()
        with pytest.raises(PQTransportPolicyError, match="botocore"):
            provider._control_client()

    def test_public_scraping_remains_decoupled_under_strict_pq(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")

        client = HTTPClient()
        assert isinstance(client._session.get_adapter("https://acme.example"), PinnedHTTPAdapter)

        seen_hosts: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(str(request.url))
            return httpx.Response(200, content=b"public-ok")

        mock_transport = httpx.MockTransport(_handler)
        resolution = SimpleNamespace(
            request_url="https://93.184.216.34/about",
            host_header="acme.example",
            sni_hostname="acme.example",
        )
        with patch(
            "primr.data.safe_http.resolve_safe_url_for_connect",
            return_value=(resolution, None),
        ):
            status, body, final_url = safe_http_get(
                "https://acme.example/about",
                transport=mock_transport,
            )
        assert status == 200
        assert body == b"public-ok"
        assert final_url == "https://acme.example/about"
        assert len(seen_hosts) == 1

    def test_doctor_and_agent_status_visibility_and_fail_closed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr("primr.config.config.OUTPUT_DIR", str(tmp_path))

        all_passed_quiet, warnings_quiet = cli_doctor._check_transport_security(
            True, 0, show_default=False
        )
        assert all_passed_quiet is True
        assert warnings_quiet == 0
        assert capsys.readouterr().out == ""

        all_passed, warnings = cli_doctor._check_transport_security(True, 0, show_default=True)
        assert all_passed is True
        assert warnings == 0
        out = capsys.readouterr().out
        assert "Provider TLS profile: default" in out

        status_default = get_doctor_status()
        assert "transport_security" in status_default
        assert status_default["transport_security"]["active_provider_policy"] == "default"
        assert status_default["transport_security"]["tls_hybrid_establishes_pq_cert_auth"] is False

        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "invalid-mode")
        bad_passed, _ = cli_doctor._check_transport_security(True, 0)
        assert bad_passed is False
        bad_status = get_doctor_status()
        assert bad_status["config_valid"] is False
        assert bad_status["status"] == "unhealthy"
        assert bad_status["transport_security"] == {"error": "invalid_provider_tls_profile"}

        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")
        fake_caps = SimpleNamespace(
            python_version="3.11.0",
            openssl_version="OpenSSL 3.0.15",
            supports_set_groups=False,
            supports_get_groups=False,
            supports_negotiated_group_introspection=False,
            default_pq_hybrid_groups=(),
            pq_enforcement_supported=False,
            active_provider_policy=PQTransportPolicy.STRICT_PQ,
            to_dict=lambda: {
                "active_provider_policy": "strict-pq",
                "pq_enforcement_supported": False,
            },
        )
        with patch(
            "primr.utils.pq_transport.inspect_runtime_tls_capabilities",
            return_value=fake_caps,
        ):
            unsupported_passed, _ = cli_doctor._check_transport_security(True, 0)
            unsupported_status = get_doctor_status()
        assert unsupported_passed is False
        assert unsupported_status["config_valid"] is False
        assert unsupported_status["status"] == "unhealthy"

    def test_create_provider_httpx_client_defaults_and_strict_pq(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from primr.utils.pq_transport import create_provider_httpx_client

        fake_httpx = MagicMock()
        fake_httpx.HTTPTransport = httpx.HTTPTransport
        create_provider_httpx_client(fake_httpx, follow_redirects=False, timeout=15.0)
        fake_httpx.Client.assert_called_once_with(follow_redirects=False, timeout=15.0)

        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")
        if not inspect_runtime_tls_capabilities().pq_enforcement_supported:
            with pytest.raises(PQTransportPolicyError):
                create_provider_httpx_client(fake_httpx, follow_redirects=False, timeout=15.0)
            return

        fake_httpx.reset_mock()
        create_provider_httpx_client(fake_httpx, follow_redirects=False, timeout=15.0)
        strict_kwargs = fake_httpx.Client.call_args.kwargs
        assert strict_kwargs["follow_redirects"] is False
        assert strict_kwargs["timeout"] == 15.0
        assert isinstance(strict_kwargs["transport"], PQEnforcingSyncTransport)

    def test_auxiliary_provider_egress_wires_strict_pq_and_no_redirects(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import base64
        import io

        from PIL import Image

        from primr.ai.providers.openrouter import OpenRouterProvider
        from primr.core.cli_init import _validate_key_live
        from primr.skill_pack.image_generation import (
            GrokImageProvider,
            ImageRequest,
            OpenAIImageProvider,
        )

        buf = io.BytesIO()
        Image.new("RGB", (4, 4), "navy").save(buf, format="PNG")
        png_b64 = base64.b64encode(buf.getvalue()).decode()

        # Verify GrokImageProvider disables redirects even under default policy
        monkeypatch.setenv("XAI_API_KEY", "test-xai-key-123456")
        grok_resp = MagicMock()
        grok_resp.json.return_value = {"data": [{"b64_json": png_b64}]}
        grok_client = MagicMock()
        grok_client.__enter__.return_value.post.return_value = grok_resp
        with patch("httpx.Client", return_value=grok_client) as httpx_factory:
            rendered = GrokImageProvider().generate(
                ImageRequest("ExampleCo", "Simple icon", 32, 32)
            )
        assert rendered.startswith(b"\x89PNG")
        assert httpx_factory.call_args.kwargs["follow_redirects"] is False

        # Verify strict-pq wiring across auxiliary egress surfaces
        monkeypatch.setenv(PROVIDER_TLS_PROFILE_ENV, "strict-pq")
        monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key-123456")
        monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key-123456")
        supported = inspect_runtime_tls_capabilities().pq_enforcement_supported

        or_provider = OpenRouterProvider()
        or_resp = MagicMock()
        or_client = MagicMock()
        or_client.__enter__.return_value = or_client
        or_client.get.return_value = or_resp
        with patch("primr.ai.providers.openrouter.httpx.Client", return_value=or_client) as fac:
            cred_result = or_provider.validate_credentials()
        if supported:
            assert cred_result.ok is True
            assert isinstance(fac.call_args.kwargs["transport"], PQEnforcingSyncTransport)
        else:
            assert cred_result.ok is False
            assert "PQTransportPolicyError" in cred_result.detail

        with patch("httpx.Client", return_value=or_client) as init_or_fac:
            ok_or, msg_or = _validate_key_live("openrouter", "real-key-1234567890")
        if supported:
            assert ok_or is True
            assert isinstance(init_or_fac.call_args.kwargs["transport"], PQEnforcingSyncTransport)
        else:
            assert ok_or is False
            assert "could not verify" in msg_or

        fake_openai = MagicMock()
        fake_openai.OpenAI.return_value.models.list.return_value = iter([])
        with patch.dict(sys.modules, {"openai": fake_openai}):
            ok_xai, msg_xai = _validate_key_live("xai", "real-key-1234567890")
        if supported:
            assert ok_xai is True
            assert isinstance(
                fake_openai.DefaultHttpxClient.call_args.kwargs["transport"],
                PQEnforcingSyncTransport,
            )
        else:
            assert ok_xai is False
            assert "could not verify" in msg_xai

        if not supported:
            with pytest.raises(PQTransportPolicyError):
                GrokImageProvider().generate(ImageRequest("ExampleCo", "Simple icon", 32, 32))
            with pytest.raises(PQTransportPolicyError):
                OpenAIImageProvider().generate(ImageRequest("ExampleCo", "Simple icon", 32, 32))
            return

        with patch("httpx.Client", return_value=grok_client) as grok_fac:
            GrokImageProvider().generate(ImageRequest("ExampleCo", "Simple icon", 32, 32))
        assert isinstance(grok_fac.call_args.kwargs["transport"], PQEnforcingSyncTransport)

        img_openai = MagicMock()
        img_openai.OpenAI.return_value.images.generate.return_value = SimpleNamespace(
            data=[SimpleNamespace(b64_json=png_b64)]
        )
        img_openai.DefaultHttpxClient = MagicMock()
        with patch.dict(sys.modules, {"openai": img_openai}):
            rendered_oai = OpenAIImageProvider().generate(
                ImageRequest("ExampleCo", "Simple icon", 32, 32)
            )
        assert rendered_oai.startswith(b"\x89PNG")
        assert isinstance(
            img_openai.DefaultHttpxClient.call_args.kwargs["transport"],
            PQEnforcingSyncTransport,
        )
