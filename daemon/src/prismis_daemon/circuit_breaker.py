"""Circuit breaker for LLM quota exhaustion - prevents cascading failures."""

import logging
import time
from datetime import datetime
from enum import Enum

import httpx
import openai

from .llm_client import Refused, ReplyCut
from .observability import log as obs_log

logger = logging.getLogger(__name__)

# HTTP statuses a provider answers when it refuses a call for quota: 402 is
# OpenRouter's "out of credit", 429 is a rate limit.
QUOTA_STATUS_CODES = frozenset({402, 429})


class QuotaError(Exception):
    """A provider refused a call for quota, with the HTTP status it answered.

    Raised by a provider path whose client has no typed quota error of its own -- the
    decisions call in kind_classifier.py -- from that client's original error, so the
    provider's status and URL stay on the __cause__ chain. is_quota_error recognises it
    by type.
    """

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class CircuitState(str, Enum):
    """Circuit breaker states."""

    CLOSED = "closed"  # Normal operation
    OPEN = "open"  # Failing, reject requests
    HALF_OPEN = "half_open"  # Testing recovery


class CircuitBreaker:
    """Circuit breaker for LLM quota exhaustion.

    Opens after repeated quota errors to prevent wasted API calls.
    Closes after recovery timeout to allow retry.
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout_seconds: int = 3600,  # 1 hour per task spec
    ):
        """Initialize circuit breaker.

        Args:
            failure_threshold: Quota errors to trigger open state
            recovery_timeout_seconds: Time before half-open retry
        """
        self.state = CircuitState.CLOSED
        self.failure_threshold = failure_threshold
        self.recovery_timeout_seconds = recovery_timeout_seconds

        self.failure_count = 0
        self.opened_at: float | None = None
        self.last_failure_time: float | None = None

    def is_quota_error(self, error: Exception) -> bool:
        """Detect if error indicates quota/rate limit exhaustion.

        Args:
            error: Exception to check

        Returns:
            True if error indicates quota exhaustion
        """
        # A reply cut at its cap is a reply the provider gave, never a quota refusal,
        # and a refused reply is the model declining to answer, not the provider
        # declining the call. Both messages carry a model id and token counts or the
        # refusal's own text, which the substring fallback below could misread, so
        # both are decided by type before anything else.
        if isinstance(error, ReplyCut | Refused):
            return False
        # The openai SDK's typed exceptions are strictly better input than a substring
        # match on str(error): RateLimitError is always HTTP 429, and APIStatusError
        # carries the real status_code the provider sent, including 402 (payment
        # required) -- OpenRouter's shape for "out of credit". QuotaError carries the
        # same statuses from a provider path the SDK does not cover (the decisions
        # call). An httpx.HTTPStatusError is decided by its status alone: its text
        # holds the request URL, whose port can contain "429". Checked first; the
        # substring patterns below stay as a fallback for anything that reaches this
        # method as an untyped Exception.
        if isinstance(error, openai.RateLimitError | QuotaError):
            return True
        if (
            isinstance(error, openai.APIStatusError)
            and error.status_code in QUOTA_STATUS_CODES
        ):
            return True
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code in QUOTA_STATUS_CODES

        error_str = str(error).lower()

        quota_patterns = [
            "quota",
            "insufficient_quota",
            "billing",
            "payment_required",
            "rate limit",
            "rate_limit",
            "ratelimit",
            "429",
            "too many requests",
        ]

        return any(pattern in error_str for pattern in quota_patterns)

    def check_can_proceed(self) -> bool:
        """Check if LLM call should proceed.

        Returns:
            True if circuit allows calls, False if open
        """
        if self.state == CircuitState.CLOSED:
            return True

        if self.state == CircuitState.OPEN:
            if self.opened_at is None:
                return True  # Safety reset

            elapsed = time.time() - self.opened_at
            if elapsed >= self.recovery_timeout_seconds:
                self.state = CircuitState.HALF_OPEN
                obs_log(
                    "circuit_breaker.state",
                    state="half_open",
                    elapsed_seconds=int(elapsed),
                )
                logger.info("Circuit breaker HALF_OPEN: attempting recovery")
                return True

            return False

        # HALF_OPEN: allow one attempt
        return True

    def record_failure(self, error: Exception) -> None:
        """Record a quota failure and potentially open circuit.

        Args:
            error: The quota error that occurred
        """
        if not self.is_quota_error(error):
            return  # Not a quota error, don't count

        self.failure_count += 1
        self.last_failure_time = time.time()

        if self.state == CircuitState.HALF_OPEN:
            # Failed during recovery attempt, reopen
            self.state = CircuitState.OPEN
            self.opened_at = time.time()
            obs_log(
                "circuit_breaker.state",
                state="open",
                reason="half_open_failure",
                failure_count=self.failure_count,
            )
            logger.warning("Circuit breaker OPEN: recovery failed")
            return

        if self.failure_count >= self.failure_threshold:
            self.state = CircuitState.OPEN
            self.opened_at = time.time()
            obs_log(
                "circuit_breaker.state",
                state="open",
                reason="threshold_exceeded",
                failure_count=self.failure_count,
                threshold=self.failure_threshold,
            )
            logger.warning(
                f"Circuit breaker OPEN: {self.failure_count} quota errors "
                f"(threshold: {self.failure_threshold})"
            )

    def record_success(self) -> None:
        """Record successful LLM call.

        Closes circuit if in half-open state.
        """
        if self.state == CircuitState.HALF_OPEN:
            self.state = CircuitState.CLOSED
            self.failure_count = 0
            self.opened_at = None
            obs_log("circuit_breaker.state", state="closed", reason="recovery_success")
            logger.info("Circuit breaker CLOSED: service recovered")

    def get_status(self) -> dict:
        """Get current circuit breaker status.

        Returns:
            Dict with state, failure_count, time info
        """
        status = {
            "state": self.state.value,
            "failure_count": self.failure_count,
            "failure_threshold": self.failure_threshold,
        }

        if self.opened_at is not None:
            elapsed = time.time() - self.opened_at
            remaining = max(0, self.recovery_timeout_seconds - elapsed)
            status["opened_at"] = datetime.fromtimestamp(self.opened_at).isoformat()
            status["recovery_in_seconds"] = int(remaining)

        return status


# Service-keyed circuit breaker registry
_breakers: dict[str, CircuitBreaker] = {}


def get_circuit_breaker(service_name: str) -> CircuitBreaker:
    """Get or create circuit breaker for the given service."""
    if service_name not in _breakers:
        _breakers[service_name] = CircuitBreaker()
    return _breakers[service_name]


def reset_circuit_breaker(service_name: str | None = None) -> None:
    """Reset circuit breaker (for testing). Resets specific service or all if None."""
    global _breakers
    if service_name is None:
        _breakers = {}
    else:
        _breakers.pop(service_name, None)
