"""The model behind every station, behind one small interface.

Stations depend on the `LLM` protocol, not on the SDK, so the pipeline can be
tested and demoed offline with `ScriptedLLM`.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Protocol, TypeVar

import anthropic
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """The model could not produce a valid hand-off."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(Protocol):
    usage: Usage

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T: ...


class ClaudeLLM:
    """Structured outputs from Claude: every reply is validated against `schema`."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        effort: str = "high",
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.client = client or anthropic.Anthropic()
        self.usage = Usage()

    def generate(self, *, system: str, prompt: str, schema: type[T]) -> T:
        response = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_format=schema,
            output_config={"effort": self.effort},
            # If a policy classifier declines, the API retries on a default fallback model.
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        self.usage.calls += 1
        self.usage.input_tokens += response.usage.input_tokens
        self.usage.output_tokens += response.usage.output_tokens

        if response.stop_reason == "refusal":
            raise LLMError(f"model declined the {schema.__name__} request")
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            raise LLMError(f"no valid {schema.__name__} (stop_reason={response.stop_reason})")
        return response.parsed_output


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
