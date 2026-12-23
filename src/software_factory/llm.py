"""The model behind every station, behind one small interface.

Stations depend on the `LLM` protocol, not on the SDK, so the pipeline can be
tested and demoed offline with `ScriptedLLM`.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Literal, Protocol, TypeVar

import anthropic
from anthropic import transform_schema
from pydantic import BaseModel, ValidationError

from .errors import InfrastructureError

T = TypeVar("T", bound=BaseModel)

# USD per million (input, output) tokens: list prices, for cost estimates. The older models are
# ones a declined request can fall back to.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
}

DEFAULT_MODEL = "claude-opus-5-5"
Effort = Literal["low", "medium", "high", "xhigh"]
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """The model could not produce a valid hand-off."""


class BudgetExceeded(RuntimeError):
    """The next model call was not made because the budget is spent."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0  # None once a model without a listed price has answered

    def add(self, model: str, input_tokens: int, output_tokens: int) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        if self.cost_usd is None or model not in PRICES:
            self.cost_usd = None
            return
        price_in, price_out = PRICES[model]
        self.cost_usd += (input_tokens * price_in + output_tokens * price_out) / 1e6


def check_credentials() -> None:
    """Fail with the fix if the SDK has no credentials to send. Makes no request, so it can't tell
    whether they still work."""
    fix = "run `ant auth login` or set ANTHROPIC_API_KEY, or use --demo, which needs neither"
    try:
        client = anthropic.Anthropic()
    except anthropic.AnthropicError as e:
        raise InfrastructureError(f"can't load Anthropic credentials ({e}): {fix}") from e
    headers = {name.lower() for name in client.default_headers}  # ANTHROPIC_CUSTOM_HEADERS
    if not (client.api_key or client.auth_token or client.credentials
            or headers & {"authorization", "x-api-key"}):
        raise InfrastructureError(f"no Anthropic credentials: {fix}")


class LLM(Protocol):
    usage: Usage

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T: ...


class ClaudeLLM:
    """Structured outputs from Claude: every reply is validated against `schema`."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        effort: Effort = "high",
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.client = client or anthropic.Anthropic()
        self.usage = Usage()

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        try:
            # Not `parse`: on a cut-off reply it raises before the tokens can be counted.
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": transform_schema(schema)},
                },
                # If a policy classifier declines, the API retries on a default fallback model.
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.AnthropicError as e:  # after the SDK's own retries
            raise InfrastructureError(f"{type(e).__name__}: {e}") from e
        self.usage.calls += 1
        # Top-level usage covers only the attempt that answered; `iterations` also has the
        # attempt that was declined before a fallback.
        if response.usage.iterations:
            for used in response.usage.iterations:
                model = getattr(used, "model", None) or response.model
                self.usage.add(model, used.input_tokens, used.output_tokens)
        else:
            used_in, used_out = response.usage.input_tokens, response.usage.output_tokens
            self.usage.add(response.model, used_in, used_out)

        if response.stop_reason == "refusal":
            raise LLMError(f"model declined the {schema.__name__} request")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"the {schema.__name__} reply was cut off at the output token limit")
        text = "".join(block.text for block in response.content if block.type == "text")
        try:
            return schema.model_validate_json(text)
        except ValidationError as e:
            raise LLMError(f"no valid {schema.__name__} in the reply: {e}") from e


class Budget:
    """A spending limit shared by every LLM it wraps, so one limit can cover many runs."""

    def __init__(self, limit_usd: float) -> None:
        self.limit = limit_usd
        self.spent = 0.0

    def wrap(self, llm: LLM) -> LLM:
        return _BudgetedLLM(llm, self)


class _BudgetedLLM:
    """Checks the budget before each call, so spending can pass it by at most one call."""

    def __init__(self, llm: LLM, budget: Budget) -> None:
        self.llm = llm
        self.budget = budget
        self.usage = llm.usage

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        if self.budget.spent >= self.budget.limit:
            raise BudgetExceeded(
                f"spent ${self.budget.spent:.2f} of a ${self.budget.limit:.2f} budget "
                f"before the next {schema.__name__} call"
            )
        before = self.usage.cost_usd
        try:
            return self.llm.generate(system=system, prompt=prompt, schema=schema)
        finally:
            if before is None or self.usage.cost_usd is None:
                self.budget.spent = float("inf")  # an unknown price can't be kept to a limit
            else:
                self.budget.spent += self.usage.cost_usd - before


class ScriptedLLM:
    """Replays canned hand-offs in order, per schema. For tests and the offline demo."""

    def __init__(self, *responses: BaseModel) -> None:
        self.usage = Usage()
        self.prompts: list[str] = []
        self._queues: dict[type, deque[BaseModel]] = defaultdict(deque)
        for r in responses:
            self._queues[type(r)].append(r)

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        self.usage.calls += 1
        self.prompts.append(prompt)
        queue = self._queues[schema]
        if not queue:
            raise LLMError(f"script has no more {schema.__name__} responses")
        return queue.popleft()  # type: ignore[return-value]
