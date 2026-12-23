import json

import anthropic
import httpx2
import pytest

from software_factory.errors import InfrastructureError
from software_factory.llm import LLM, Budget, BudgetExceeded, ClaudeLLM, LLMError, Usage
from software_factory.models import Review


def claude(text, stop_reason="end_turn", model="claude-opus-5-5", **usage) -> ClaudeLLM:
    """ClaudeLLM on the real SDK, with a canned HTTP response instead of the API."""
    body = {
        "id": "msg_1", "type": "message", "role": "assistant", "model": model,
        "content": [{"type": "text", "text": text}] if text else [],
        "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 200, **usage},
    }
    transport = httpx2.MockTransport(lambda _request: httpx2.Response(200, json=body))
    client = anthropic.Anthropic(api_key="test", http_client=httpx2.Client(transport=transport))
    return ClaudeLLM(client=client)


def review(llm: LLM) -> Review:
    return llm.generate(system="s", prompt="p", schema=Review)


def test_valid_reply_becomes_a_hand_off():
    llm = claude(json.dumps({"approved": True, "issues": []}))
    assert review(llm) == Review(approved=True, issues=[])
    assert (llm.usage.calls, llm.usage.input_tokens, llm.usage.output_tokens) == (1, 1000, 200)


@pytest.mark.parametrize(("text", "stop_reason", "message"), [
    ('{"approved": tr', "max_tokens", "cut off"),
    ('{"approved": "maybe"}', "end_turn", "no valid Review"),
    ("", "refusal", "declined"),
])
def test_failed_replies_raise_llm_error_and_are_still_counted(text, stop_reason, message):
    llm = claude(text, stop_reason)
    with pytest.raises(LLMError, match=message):
        review(llm)
    assert (llm.usage.calls, llm.usage.input_tokens, llm.usage.output_tokens) == (1, 1000, 200)


def test_a_declined_attempt_before_a_fallback_is_counted():
    """Top-level usage covers only the model that answered; `iterations` has every attempt."""
    cache = {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    llm = claude('{"approved": true, "issues": []}', iterations=[
        {"type": "message", "model": "claude-opus-5-5",
         "input_tokens": 1000, "output_tokens": 50, **cache},
        {"type": "fallback_message", "model": "claude-opus-5",
         "input_tokens": 1000, "output_tokens": 200, **cache},
    ])
    review(llm)
    assert (llm.usage.calls, llm.usage.input_tokens, llm.usage.output_tokens) == (1, 2000, 250)


def test_each_attempt_is_priced_at_the_model_that_ran_it():
    usage = Usage()
    usage.add("claude-opus-5-5", 1_000_000, 100_000)
    usage.add("claude-opus-5", 1_000_000, 100_000)
    assert usage.cost_usd == pytest.approx(6.0 + 7.5)
    usage.add("some-new-model", 1, 1)
    assert usage.cost_usd is None  # unknown, rather than a total that leaves calls out


def test_budget_stops_before_the_next_call():
    reply = '{"approved": true, "issues": []}'
    llm = claude(reply)  # one call: 1,000 tokens in, 200 out = $0.008
    budgeted = Budget(0.01).wrap(llm)
    review(budgeted)
    review(budgeted)  # $0.008 is still under the limit, so this call may pass it
    with pytest.raises(BudgetExceeded, match=r"spent \$0.02 of a \$0.01 budget"):
        review(budgeted)
    assert llm.usage.calls == 2


def test_budget_stops_when_the_price_is_unknown():
    llm = claude('{"approved": true, "issues": []}', model="some-new-model")
    budgeted = Budget(100).wrap(llm)
    review(budgeted)
    with pytest.raises(BudgetExceeded):
        review(budgeted)


def test_an_api_failure_is_an_infrastructure_error():
    transport = httpx2.MockTransport(lambda _request: httpx2.Response(401, json={
        "type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"},
    }))
    client = anthropic.Anthropic(api_key="bad", http_client=httpx2.Client(transport=transport))
    with pytest.raises(InfrastructureError, match="AuthenticationError.*invalid x-api-key"):
        review(ClaudeLLM(client=client))
