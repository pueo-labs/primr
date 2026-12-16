"""Redirect helpers for hiring-signal provider probes."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import urljoin

_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def describe_redirect_drop(base_url: str, response: Any) -> tuple[str, str] | None:
    """Return a loggable redirect target/reason when a probe should fail closed."""

    status_code = getattr(response, "status_code", None)
    is_redirect = (
        getattr(response, "is_redirect", False) is True or status_code in _REDIRECT_STATUSES
    )
    if not is_redirect:
        return None

    headers = getattr(response, "headers", {}) or {}
    location = None
    if isinstance(headers, Mapping):
        location = headers.get("location") or headers.get("Location")
    redirect_url = urljoin(base_url, location) if isinstance(location, str) else ""
    if not redirect_url:
        return "<missing location>", "missing"

    from primr.utils.security import is_safe_url

    safe_redirect, reason = is_safe_url(redirect_url)
    return redirect_url, "safe but unsupported" if safe_redirect else reason or "blocked"


def post_json_no_redirect(
    url: str,
    *,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
    label: str,
) -> Any | None:
    """POST JSON to a provider endpoint without following redirects."""

    import httpx

    from primr.utils.security import redact_url_for_log, resolve_safe_url_for_connect

    logger = logging.getLogger(__name__)
    resolution, reason = resolve_safe_url_for_connect(url)
    if resolution is None:
        logger.info(
            "hiring-signals: blocked %s request to %s (%s)",
            label,
            redact_url_for_log(url),
            reason,
        )
        return None
    req_headers = {**headers, "Host": resolution.host_header}
    extensions = {"sni_hostname": resolution.sni_hostname} if resolution.sni_hostname else None
    max_response_bytes = 5 * 1024 * 1024
    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            if type(client).__module__.startswith("httpx") and hasattr(client, "stream"):
                with client.stream(
                    "POST",
                    resolution.request_url,
                    json=payload,
                    headers=req_headers,
                    extensions=extensions,
                ) as stream_resp:
                    if stream_resp.status_code in (301, 302, 303, 307, 308):
                        body_bytes = b""
                    else:
                        import time

                        from primr.data.http_body import read_bounded_chunks

                        encoding = (
                            stream_resp.headers.get("content-encoding", "identity").strip().lower()
                        )
                        if getattr(stream_resp, "is_stream_consumed", False):
                            body_bytes = stream_resp.content
                            if len(body_bytes) > max_response_bytes:
                                logger.info(
                                    "hiring-signals: dropped oversized %s response from %s",
                                    label,
                                    redact_url_for_log(url),
                                )
                                return None
                        elif hasattr(stream_resp, "iter_raw") and encoding in {
                            "identity",
                            "gzip",
                            "deflate",
                        }:
                            try:
                                body_bytes = read_bounded_chunks(
                                    stream_resp.iter_raw(),
                                    stream_resp.headers,
                                    max_response_bytes,
                                    time.monotonic() + max(1.0, float(timeout)),
                                )
                            except ValueError:
                                logger.info(
                                    "hiring-signals: dropped oversized or invalid %s response from %s",
                                    label,
                                    redact_url_for_log(url),
                                )
                                return None
                        else:
                            chunks = bytearray()
                            for chunk in stream_resp.iter_bytes():
                                if len(chunks) + len(chunk) > max_response_bytes:
                                    logger.info(
                                        "hiring-signals: dropped oversized %s response from %s",
                                        label,
                                        redact_url_for_log(url),
                                    )
                                    return None
                                chunks.extend(chunk)
                            body_bytes = bytes(chunks)
                    clean_headers = [
                        (k, v)
                        for k, v in stream_resp.headers.multi_items()
                        if k.lower() not in {"content-encoding", "content-length"}
                    ]
                    response = httpx.Response(
                        status_code=stream_resp.status_code,
                        headers=clean_headers,
                        content=body_bytes,
                        request=stream_resp.request,
                    )
            else:
                response = client.post(
                    resolution.request_url,
                    json=payload,
                    headers=req_headers,
                    extensions=extensions,
                )
                raw_content = getattr(response, "content", None)
                if isinstance(raw_content, (bytes, bytearray)) and (
                    len(raw_content) > max_response_bytes
                ):
                    logger.info(
                        "hiring-signals: dropped oversized %s response from %s",
                        label,
                        redact_url_for_log(url),
                    )
                    return None
    except Exception as exc:
        logger.debug("%s POST failed for %s: %s", label, redact_url_for_log(url), exc)
        return None

    redirect_drop = describe_redirect_drop(url, response)
    if redirect_drop is not None:
        redirect_url, redirect_reason = redirect_drop
        logger.info(
            "hiring-signals: dropped %s redirect to %s (%s)",
            label,
            redact_url_for_log(redirect_url),
            redirect_reason,
        )
        return None
    return response
