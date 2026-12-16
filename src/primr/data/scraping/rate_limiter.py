"""
Per-host rate limiting with token bucket and concurrency control.

Used by both orchestrator and discovery (verify_urls_exist).
"""

import random
import threading
import time
from collections import defaultdict

from .config import RateLimitConfig


class RateLimiter:
    """
    Per-host rate limiting using token bucket + semaphore.

    Features:
    - Per-host concurrency limits (semaphore)
    - Per-host request rate limits (token bucket)
    - Exponential backoff for 429 responses
    - Random jitter to avoid detection patterns
    """

    def __init__(self, config: RateLimitConfig | None = None):
        """
        Initialize rate limiter.

        Args:
            config: Rate limit configuration (uses defaults if None)
        """
        self.config = config or RateLimitConfig()
        self._burst_capacity = float(
            max(1, min(self.config.per_host_burst, self.config.per_host_requests_per_minute))
        )

        # Token bucket state per host (bounded by burst capacity, not full per-minute rate)
        self._tokens: dict[str, float] = defaultdict(lambda: self._burst_capacity)
        self._last_refill: dict[str, float] = defaultdict(time.time)

        # Concurrency semaphores per host
        self._semaphores: dict[str, threading.Semaphore] = {}

        # Backoff state per host
        self._backoff_until: dict[str, float] = defaultdict(float)
        self._backoff_count: dict[str, int] = defaultdict(int)

        # Lock for thread safety
        self._lock = threading.Lock()

    def acquire(self, host: str) -> None:
        """
        Acquire permission to make a request to host.
        Blocks until rate limit allows.

        Args:
            host: Target host (e.g., "example.com")
        """
        # Wait for backoff if active
        self._wait_for_backoff(host)

        # Wait for token bucket rate limit
        self._wait_for_token(host)

        # Acquire concurrency semaphore only after token is available.
        # This avoids holding scarce concurrency slots while sleeping for tokens.
        sem = self._get_semaphore(host)
        sem.acquire()

    def release(self, host: str) -> None:
        """
        Release concurrency slot after request completes.

        IMPORTANT: Always call this in a finally block!

        Args:
            host: Target host
        """
        sem = self._get_semaphore(host)
        sem.release()

    def backoff(self, host: str, retry_after: float | None = None) -> None:
        """
        Apply capped exponential backoff with full jitter after a 429 response.

        Args:
            host: Target host that returned 429
            retry_after: Optional server Retry-After header value in seconds
        """
        with self._lock:
            self._backoff_count[host] += 1
            count = self._backoff_count[host]

            cap = max(self.config.max_delay_seconds, self.config.base_delay_seconds)
            exp_delay = min(
                self.config.base_delay_seconds * (self.config.backoff_multiplier ** (count - 1)),
                cap,
            )
            delay = random.uniform(0, exp_delay)
            if retry_after is not None:
                import math

                try:
                    ra = float(retry_after)
                except (TypeError, ValueError):
                    ra = 0.0
                if math.isfinite(ra) and ra > 0:
                    retry_after_cap = max(cap, 300.0)
                    delay = max(min(ra, retry_after_cap), delay)

            self._backoff_until[host] = time.time() + delay

    def reset_backoff(self, host: str) -> None:
        """
        Reset backoff state after successful request.

        Args:
            host: Target host
        """
        with self._lock:
            self._backoff_count[host] = 0
            self._backoff_until[host] = 0

    def _get_semaphore(self, host: str) -> threading.Semaphore:
        """Get or create semaphore for host."""
        with self._lock:
            if host not in self._semaphores:
                self._semaphores[host] = threading.Semaphore(self.config.per_host_concurrency)
            return self._semaphores[host]

    def _wait_for_backoff(self, host: str) -> None:
        """Wait if host is in backoff period."""
        with self._lock:
            until = self._backoff_until.get(host, 0)

        if until > 0:
            wait_time = until - time.time()
            if wait_time > 0:
                time.sleep(wait_time)

    def _wait_for_token(self, host: str) -> None:
        """Wait until token available, with jitter."""
        while True:
            with self._lock:
                # Refill tokens based on elapsed time (clamped non-negative against clock skew)
                now = time.time()
                elapsed = max(0.0, now - self._last_refill[host])
                refill = elapsed * (self.config.per_host_requests_per_minute / 60.0)

                self._tokens[host] = min(self._tokens[host] + refill, self._burst_capacity)
                self._last_refill[host] = now

                # Check if we have a token
                if self._tokens[host] >= 1.0:
                    self._tokens[host] -= 1.0
                    return

                # Calculate wait time
                tokens_needed = 1.0 - self._tokens[host]
                wait_time = tokens_needed * (60.0 / self.config.per_host_requests_per_minute)

            # Add jitter and wait
            jitter = random.uniform(0, self.config.base_delay_seconds)
            time.sleep(wait_time + jitter)

    def get_stats(self, host: str) -> dict:
        """
        Get rate limiter stats for a host.

        Args:
            host: Target host

        Returns:
            Dict with tokens, backoff_count, etc.
        """
        with self._lock:
            return {
                "host": host,
                "tokens": self._tokens.get(host, self._burst_capacity),
                "backoff_count": self._backoff_count.get(host, 0),
                "backoff_until": self._backoff_until.get(host, 0),
            }


class NoOpRateLimiter:
    """
    No-op rate limiter for testing.

    Implements the same interface but doesn't actually limit.
    """

    def acquire(self, host: str) -> None:
        """No-op acquire."""

    def release(self, host: str) -> None:
        """No-op release."""

    def backoff(self, host: str, retry_after: float | None = None) -> None:
        """No-op backoff."""

    def reset_backoff(self, host: str) -> None:
        """No-op reset."""
