"""A2A client for calling external A2A agents from Primr.

Uses httpx (already a dependency) for HTTP communication.
The a2a-sdk is NOT required for client-side operations — this module
implements the A2A JSON-RPC protocol directly over HTTP.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

import httpx

logger = logging.getLogger(__name__)

# A2A JSON-RPC method names
_METHOD_SEND = "message/send"
_METHOD_STREAM = "message/stream"
_METHOD_GET_TASK = "tasks/get"
_METHOD_CANCEL_TASK = "tasks/cancel"

# Protocol 1.0 card, then the 0.3 path used only after a 404.
_AGENT_CARD_PATH = "/.well-known/agent-card.json"
_LEGACY_AGENT_CARD_PATH = "/.well-known/agent.json"


class A2AError(Exception):
    """Error from A2A protocol interaction."""

    def __init__(self, message: str, code: int | None = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data


class A2AClient:
    """Client for communicating with external A2A agents.

    Implements the A2A JSON-RPC protocol over HTTP using httpx.
    Does NOT require a2a-sdk — uses raw JSON-RPC.
    """

    def __init__(
        self,
        agent_url: str,
        auth_token: str | None = None,
        timeout: float = 60.0,
    ):
        self.agent_url = agent_url.rstrip("/")
        self.auth_token = auth_token
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            headers: dict[str, str] = {"Content-Type": "application/json"}
            if self.auth_token:
                headers["Authorization"] = f"Bearer {self.auth_token}"
            # follow_redirects=False is deliberate: the MCP delegate_to_agent
            # tool only validates the originally-supplied agent_url. An
            # attacker-controlled public agent can return a 302/307 to a
            # loopback / RFC1918 / cloud metadata endpoint and httpx would
            # otherwise issue the JSON-RPC POST to that internal target.
            # Manual redirect handling with per-hop SSRF validation lives in
            # _follow_redirects_safely(), which uses an unauthenticated client
            # on cross-origin hops so bearer credentials never leak, and
            # trust_env=False prevents ambient proxy env vars from bypassing
            # SSRF connect pinning.
            self._client = httpx.AsyncClient(
                headers=headers,
                timeout=self.timeout,
                follow_redirects=False,
                trust_env=False,
            )
        return self._client

    @staticmethod
    def _validate_url(url: str) -> None:
        """Raise A2AError if the URL fails the central SSRF check."""
        A2AClient._resolve_url(url)

    @staticmethod
    def _resolve_url(url: str) -> Any:
        """Resolve and pin the connection target through the shared SSRF guard."""
        from primr.utils.security import redact_url_for_log, resolve_safe_url_for_connect

        resolution, reason = resolve_safe_url_for_connect(url)
        if resolution is None:
            raise A2AError(
                f"A2A request blocked by SSRF guard: {reason} ({redact_url_for_log(url)})"
            )
        return resolution

    async def _follow_redirects_safely(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        max_redirects: int = 5,
    ) -> httpx.Response:
        """Issue ``method url`` and follow redirects manually, validating
        each Location target with the SSRF helper before re-requesting.

        Used for non-streaming requests. Streaming (SSE) requests reject any
        redirect outright; a streaming endpoint should not be relocating
        mid-handshake under normal A2A use. Connects to the resolved IP so a
        DNS rebind between check and connect cannot reach loopback/metadata.
        """
        client = await self._get_client()
        current_url = url
        initial_parsed = httpx.URL(url)
        initial_origin = (
            initial_parsed.scheme.lower(),
            (initial_parsed.host or "").lower(),
            initial_parsed.port,
        )
        for _ in range(max_redirects + 1):
            resolution = self._resolve_url(current_url)
            headers = {"Host": resolution.host_header}
            hop_parsed = httpx.URL(current_url)
            hop_origin = (
                hop_parsed.scheme.lower(),
                (hop_parsed.host or "").lower(),
                hop_parsed.port,
            )
            extensions = (
                {"sni_hostname": resolution.sni_hostname} if resolution.sni_hostname else None
            )
            if hop_origin == initial_origin:
                active_client = client
                ephemeral_client: httpx.AsyncClient | None = None
            else:
                ephemeral_client = httpx.AsyncClient(
                    headers={"Content-Type": "application/json"},
                    timeout=self.timeout,
                    follow_redirects=False,
                    trust_env=False,
                )
                active_client = ephemeral_client
            try:
                max_response_bytes = 5 * 1024 * 1024
                if hasattr(active_client, "stream"):
                    stream_kwargs: dict[str, Any] = {
                        "headers": headers,
                        "extensions": extensions,
                    }
                    if method.upper() != "GET":
                        stream_kwargs["json"] = json_body
                    async with active_client.stream(
                        method.upper(),
                        resolution.request_url,
                        **stream_kwargs,
                    ) as stream_resp:
                        if stream_resp.status_code in (301, 302, 303, 307, 308):
                            body_bytes = b""
                        else:
                            import time

                            from primr.data.http_body import read_bounded_chunks

                            encoding = (
                                stream_resp.headers.get("content-encoding", "identity")
                                .strip()
                                .lower()
                            )
                            if getattr(stream_resp, "is_stream_consumed", False):
                                body_bytes = stream_resp.content
                                if len(body_bytes) > max_response_bytes:
                                    raise A2AError(
                                        f"A2A response exceeded {max_response_bytes} byte limit"
                                    )
                            elif hasattr(stream_resp, "aiter_raw") and encoding in {
                                "identity",
                                "gzip",
                                "deflate",
                            }:
                                raw_chunks = bytearray()
                                async for raw_chunk in stream_resp.aiter_raw():
                                    if len(raw_chunks) + len(raw_chunk) > max_response_bytes:
                                        raise A2AError(
                                            f"A2A response exceeded {max_response_bytes} byte limit"
                                        )
                                    raw_chunks.extend(raw_chunk)
                                try:
                                    body_bytes = read_bounded_chunks(
                                        [bytes(raw_chunks)] if raw_chunks else [],
                                        stream_resp.headers,
                                        max_response_bytes,
                                        time.monotonic() + max(1.0, float(self.timeout)),
                                    )
                                except (ValueError, TimeoutError) as exc:
                                    raise A2AError(
                                        f"A2A response exceeded {max_response_bytes} byte limit or failed decode: {exc}"
                                    ) from exc
                            else:
                                chunks = bytearray()
                                async for chunk in stream_resp.aiter_bytes():
                                    if len(chunks) + len(chunk) > max_response_bytes:
                                        raise A2AError(
                                            f"A2A response exceeded {max_response_bytes} byte limit"
                                        )
                                    chunks.extend(chunk)
                                body_bytes = bytes(chunks)
                        clean_headers = [
                            (k, v)
                            for k, v in stream_resp.headers.multi_items()
                            if k.lower() not in {"content-encoding", "content-length"}
                        ]
                        resp = httpx.Response(
                            status_code=stream_resp.status_code,
                            headers=clean_headers,
                            content=body_bytes,
                            request=stream_resp.request,
                        )
                else:
                    if method.upper() == "GET":
                        resp = await active_client.get(
                            resolution.request_url,
                            headers=headers,
                            extensions=extensions,
                        )
                    else:
                        resp = await active_client.post(
                            resolution.request_url,
                            json=json_body,
                            headers=headers,
                            extensions=extensions,
                        )
                    raw_content = getattr(resp, "content", None)
                    if isinstance(raw_content, (bytes, bytearray)) and (
                        len(raw_content) > max_response_bytes
                    ):
                        raise A2AError(f"A2A response exceeded {max_response_bytes} byte limit")
            finally:
                if ephemeral_client is not None:
                    await ephemeral_client.aclose()
            if resp.status_code not in (301, 302, 303, 307, 308):
                return resp
            location = resp.headers.get("location")
            if not location:
                return resp
            # Resolve relative redirects against the current URL.
            current_url = str(httpx.URL(current_url).join(location))
        from primr.utils.security import redact_url_for_log

        raise A2AError(
            f"A2A request exceeded {max_redirects} redirects "
            f"(last: {redact_url_for_log(current_url)})"
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> A2AClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()

    def _build_jsonrpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": method,
            "params": params,
        }

    async def _send_rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a JSON-RPC request and return the result."""
        payload = self._build_jsonrpc(method, params)

        from primr.utils.security import redact_url_for_log

        logged_url = redact_url_for_log(self.agent_url)
        logger.debug("A2A RPC %s to %s", method, logged_url)
        response = await self._follow_redirects_safely("POST", self.agent_url, json_body=payload)
        response.raise_for_status()

        try:
            data = response.json()
        except (ValueError, TypeError) as exc:
            raise A2AError(f"Invalid JSON response from {logged_url}: {exc}") from exc
        if "error" in data:
            err = data["error"]
            raise A2AError(
                message=err.get("message", "Unknown A2A error"),
                code=err.get("code"),
                data=err.get("data"),
            )
        return data.get("result", {})

    async def discover(self) -> dict[str, Any]:
        """Fetch the agent card.

        Tries ``/.well-known/agent-card.json`` first. A 404 falls back to
        ``/.well-known/agent.json``. Any other status is returned as-is.

        Returns:
            Agent card as a dictionary.
        """
        from primr.utils.security import redact_url_for_log

        url = f"{self.agent_url}{_AGENT_CARD_PATH}"
        logged_url = redact_url_for_log(url)
        logger.info("Discovering agent at %s", logged_url)
        response = await self._follow_redirects_safely("GET", url)
        if response.status_code == 404:
            url = f"{self.agent_url}{_LEGACY_AGENT_CARD_PATH}"
            logged_url = redact_url_for_log(url)
            logger.info("Discovering agent at legacy path %s", logged_url)
            response = await self._follow_redirects_safely("GET", url)
        response.raise_for_status()
        try:
            card = response.json()
        except (ValueError, TypeError) as exc:
            raise A2AError(f"Invalid JSON in agent card from {logged_url}: {exc}") from exc
        logger.info("Discovered agent: %s (v%s)", card.get("name"), card.get("version"))
        return card

    async def send_message(
        self,
        message: str,
        skill_id: str | None = None,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a message to the agent and wait for response.

        Args:
            message: Text message to send.
            skill_id: Optional skill to target.
            context_id: Optional context/conversation ID.
            task_id: Optional existing task ID for follow-up.

        Returns:
            JSON-RPC result dict containing task state and response.
        """
        params: dict[str, Any] = {
            "message": {
                "role": "user",
                "parts": [{"kind": "text", "text": message}],
                "messageId": str(uuid.uuid4()),
            },
        }
        if skill_id:
            params["message"]["metadata"] = {"skillId": skill_id}
        if context_id:
            params["configuration"] = {"contextId": context_id}
        if task_id:
            params["configuration"] = params.get("configuration", {})
            params["configuration"]["taskId"] = task_id

        return await self._send_rpc(_METHOD_SEND, params)

    async def send_message_streaming(
        self,
        message: str,
        skill_id: str | None = None,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Send a message and stream SSE events back.

        Yields:
            Parsed JSON event dicts from the SSE stream.
        """
        client = await self._get_client()
        params: dict[str, Any] = {
            "message": {
                "role": "user",
                "parts": [{"kind": "text", "text": message}],
                "messageId": str(uuid.uuid4()),
            },
        }
        if skill_id:
            params["message"]["metadata"] = {"skillId": skill_id}
        if context_id:
            params["configuration"] = {"contextId": context_id}
        if task_id:
            params["configuration"] = params.get("configuration", {})
            params["configuration"]["taskId"] = task_id

        payload = self._build_jsonrpc(_METHOD_STREAM, params)

        # Streaming requests don't get a manual redirect chain — an SSE
        # handshake redirecting to a different host mid-stream is not part
        # of normal A2A flows. Pin the connect IP after the SSRF check so a
        # DNS rebind cannot send the stream to loopback or metadata.
        resolution = self._resolve_url(self.agent_url)
        stream_headers = {"Host": resolution.host_header}
        if self.auth_token:
            stream_headers["Authorization"] = f"Bearer {self.auth_token}"
        stream_extensions = (
            {"sni_hostname": resolution.sni_hostname} if resolution.sni_hostname else None
        )
        max_sse_frame_bytes = 1 * 1024 * 1024
        max_sse_stream_bytes = 10 * 1024 * 1024
        async with client.stream(
            "POST",
            resolution.request_url,
            json=payload,
            headers=stream_headers,
            extensions=stream_extensions,
        ) as response:
            response.raise_for_status()
            buffer = ""
            total_bytes = 0
            async for chunk in response.aiter_text():
                total_bytes += len(chunk.encode("utf-8", errors="ignore"))
                if total_bytes > max_sse_stream_bytes:
                    raise A2AError(f"A2A SSE stream exceeded {max_sse_stream_bytes} byte limit")
                buffer += chunk
                if len(buffer.encode("utf-8", errors="ignore")) > max_sse_frame_bytes:
                    raise A2AError(
                        f"A2A SSE event buffer exceeded {max_sse_frame_bytes} byte limit"
                    )
                while "\n\n" in buffer:
                    event_str, buffer = buffer.split("\n\n", 1)
                    for line in event_str.split("\n"):
                        if line.startswith("data: "):
                            data = line[6:]
                            if data.strip():
                                try:
                                    yield json.loads(data)
                                except json.JSONDecodeError:
                                    logger.warning("Failed to parse SSE data: %s", data[:100])
            # Flush any remaining complete SSE lines in the buffer
            if buffer.strip():
                for line in buffer.split("\n"):
                    if line.startswith("data: "):
                        data = line[6:]
                        if data.strip():
                            try:
                                yield json.loads(data)
                            except json.JSONDecodeError:
                                logger.warning("Failed to parse trailing SSE data: %s", data[:100])

    async def get_task(self, task_id: str) -> dict[str, Any]:
        """Get the current state of a task.

        Args:
            task_id: The A2A task ID.

        Returns:
            Task state dict.
        """
        return await self._send_rpc(_METHOD_GET_TASK, {"id": task_id})

    async def cancel_task(self, task_id: str) -> dict[str, Any]:
        """Cancel a running task.

        Args:
            task_id: The A2A task ID.

        Returns:
            Updated task state dict.
        """
        return await self._send_rpc(_METHOD_CANCEL_TASK, {"id": task_id})
