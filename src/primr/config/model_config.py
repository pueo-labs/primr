"""Shared model pricing and provider lifecycle contracts."""

from dataclasses import dataclass
from datetime import UTC, date, datetime

from primr.utils.logging_config import get_logger

logger = get_logger("config.model_config")


@dataclass
class ModelConfig:
    """Configuration for a specific AI model."""

    name: str
    display_name: str
    provider: str
    cost_per_1m_input_tokens: float
    cost_per_1m_output_tokens: float
    max_input_tokens: int
    max_output_tokens: int
    supports_thinking: bool = True
    supports_tools: bool = True
    supports_multimodal: bool = True
    cost_per_1m_input_tokens_high: float | None = None
    cost_per_1m_output_tokens_high: float | None = None
    tier_threshold_tokens: int | None = None
    cost_per_1m_input_tokens_cached: float | None = None
    cost_per_1m_input_tokens_cached_high: float | None = None
    tier_threshold_inclusive: bool = False
    price_change_date: date | None = None
    cost_per_1m_input_tokens_after: float | None = None
    cost_per_1m_output_tokens_after: float | None = None
    cost_per_1m_input_tokens_cached_after: float | None = None
    deprecated: bool = False
    expiration_date: date | None = None
    replacement_model: str | None = None
    # Highest published token-write price across supported cache lifetimes.
    # Conservative quotes use this when write counts/policy cannot be proven.
    cost_per_1m_input_tokens_write_ceiling: float | None = None
    cost_per_1m_input_tokens_write_ceiling_high: float | None = None
    cost_per_1m_input_tokens_high_after: float | None = None
    cost_per_1m_output_tokens_high_after: float | None = None
    cost_per_1m_input_tokens_cached_high_after: float | None = None
    cost_per_1m_input_tokens_write_ceiling_after: float | None = None
    cost_per_1m_input_tokens_write_ceiling_high_after: float | None = None
    # Separate schedule for providers (such as Gemini 4 on 2027-01-12) that
    # start charging cache writes on a different date than base-rate changes.
    write_ceiling_change_date: date | None = None
    cost_per_1m_input_tokens_write_ceiling_scheduled: float | None = None
    cost_per_1m_input_tokens_write_ceiling_high_scheduled: float | None = None
    available: bool = True

    def require_not_expired(self, on_date: date | None = None) -> None:
        """Reject new requests on or after a provider's published retirement date."""
        effective_date = on_date if on_date is not None else datetime.now(UTC).date()
        if self.deprecated and (
            self.expiration_date is None or effective_date < self.expiration_date
        ):
            shutdown = (
                f" and shuts down on {self.expiration_date}"
                if self.expiration_date is not None
                else ""
            )
            replacement = (
                f" Select {self.replacement_model} explicitly." if self.replacement_model else ""
            )
            logger.warning("Model %s is deprecated%s.%s", self.name, shutdown, replacement)
        if self.expiration_date is not None and effective_date >= self.expiration_date:
            replacement = (
                f" Select {self.replacement_model} explicitly." if self.replacement_model else ""
            )
            raise ValueError(
                f"Model {self.name} expired on {self.expiration_date}.{replacement} Re-estimate before running."
            )

    def require_available(self, on_date: date | None = None) -> None:
        """Reject unavailable or retired models on selection/routing paths."""
        if not self.available:
            replacement = (
                f" Select {self.replacement_model} explicitly." if self.replacement_model else ""
            )
            raise ValueError(
                f"Model {self.name} is unavailable.{replacement} Re-estimate before running."
            )
        self.require_not_expired(on_date)

    @property
    def has_tiered_pricing(self) -> bool:
        """Whether this model uses tiered pricing based on prompt size."""
        return (
            self.cost_per_1m_input_tokens_high is not None
            and self.cost_per_1m_output_tokens_high is not None
            and self.tier_threshold_tokens is not None
        )

    def standard_rates(self, pricing_date: date | None = None) -> tuple[float, float, float | None]:
        """Return flat input, output, and cache rates effective on a date."""
        effective_date = pricing_date or datetime.now(UTC).date()
        if self.price_change_date is not None and effective_date >= self.price_change_date:
            if (
                self.cost_per_1m_input_tokens_after is None
                or self.cost_per_1m_output_tokens_after is None
            ):
                raise ValueError(f"Model {self.name} has an incomplete scheduled price change")
            return (
                self.cost_per_1m_input_tokens_after,
                self.cost_per_1m_output_tokens_after,
                self.cost_per_1m_input_tokens_cached_after,
            )
        return (
            self.cost_per_1m_input_tokens,
            self.cost_per_1m_output_tokens,
            self.cost_per_1m_input_tokens_cached,
        )

    def price_change_in_effect(self, pricing_date: date | None = None) -> bool:
        """Whether a published rate change applies on this date."""
        effective_date = pricing_date or datetime.now(UTC).date()
        return self.price_change_date is not None and effective_date >= self.price_change_date

    def long_context_rates(
        self, pricing_date: date | None = None
    ) -> tuple[float | None, float | None, float | None]:
        """Return long-context input, output, and cache rates for a date."""
        if (
            self.price_change_in_effect(pricing_date)
            and self.cost_per_1m_input_tokens_high_after is not None
            and self.cost_per_1m_output_tokens_high_after is not None
        ):
            return (
                self.cost_per_1m_input_tokens_high_after,
                self.cost_per_1m_output_tokens_high_after,
                self.cost_per_1m_input_tokens_cached_high_after,
            )
        return (
            self.cost_per_1m_input_tokens_high,
            self.cost_per_1m_output_tokens_high,
            self.cost_per_1m_input_tokens_cached_high,
        )

    def write_ceiling(
        self, *, tier_applied: bool, pricing_date: date | None = None
    ) -> float | None:
        """Return the conservative cache-write ceiling for a date and tier."""
        effective_date = pricing_date or datetime.now(UTC).date()
        if (
            self.write_ceiling_change_date is not None
            and effective_date >= self.write_ceiling_change_date
            and self.cost_per_1m_input_tokens_write_ceiling_scheduled is not None
        ):
            short_ceiling = self.cost_per_1m_input_tokens_write_ceiling_scheduled
            long_ceiling = self.cost_per_1m_input_tokens_write_ceiling_high_scheduled
        elif (
            self.price_change_in_effect(effective_date)
            and self.cost_per_1m_input_tokens_write_ceiling_after is not None
        ):
            short_ceiling = self.cost_per_1m_input_tokens_write_ceiling_after
            long_ceiling = self.cost_per_1m_input_tokens_write_ceiling_high_after
        else:
            short_ceiling = self.cost_per_1m_input_tokens_write_ceiling
            long_ceiling = self.cost_per_1m_input_tokens_write_ceiling_high
        if tier_applied and long_ceiling is not None:
            return long_ceiling
        return short_ceiling
