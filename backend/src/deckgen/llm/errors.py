"""LLM exception hierarchy.

Four terminal error types — callers always know what to handle:
  LLMGenerationError       — schema/retry exhausted (Instructor gave up)
  LLMTimeoutError          — asyncio.wait_for fired
  LLMBudgetExceededError   — daily spend ceiling hit (budget breaker)
  LLMProviderUnhealthyError — repeated failures tripped the health breaker
"""


class LLMError(Exception):
    """Base class for all LLM integration errors."""


class LLMGenerationError(LLMError):
    """Instructor exhausted retries without producing a valid schema output."""

    def __init__(self, call_type: str, detail: str) -> None:
        self.call_type = call_type
        self.detail = detail
        super().__init__(f"LLM generation failed [{call_type}]: {detail}")


class LLMTimeoutError(LLMError):
    """asyncio.wait_for fired before the call completed."""

    def __init__(self, call_type: str, timeout_s: int) -> None:
        self.call_type = call_type
        self.timeout_s = timeout_s
        super().__init__(f"LLM call timed out [{call_type}] after {timeout_s}s")


class LLMBudgetExceededError(LLMError):
    """Daily LLM spend ceiling reached — budget breaker is open."""

    def __init__(self, spent_usd: float, budget_usd: float, retry_after_s: int) -> None:
        self.spent_usd = spent_usd
        self.budget_usd = budget_usd
        self.retry_after_s = retry_after_s
        super().__init__(
            f"Daily LLM budget exceeded: ${spent_usd:.4f} >= ${budget_usd:.2f}. "
            f"Resets in {retry_after_s}s."
        )


class LLMProviderUnhealthyError(LLMError):
    """Health breaker is open due to repeated provider failures."""

    def __init__(self, retry_after_s: int) -> None:
        self.retry_after_s = retry_after_s
        super().__init__(
            f"LLM provider is temporarily unavailable. Retry in {retry_after_s}s."
        )
