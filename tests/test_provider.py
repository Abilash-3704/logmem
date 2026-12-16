import json
from types import SimpleNamespace as NS

import pytest

from logmem_study.clock import ManualClock
from logmem_study.fake_model import ScriptedBackend
from logmem_study.ledger import SpendingGuard, SpendLimitExceeded
from logmem_study.models import ModelConfig, PricingNotConfigured, load_model
from logmem_study.provider import (
    Message,
    Phase,
    Provider,
    Request,
    ToolCall,
    from_responses,
    to_responses_input,
)

MODEL = ModelConfig("fake", "fake-model", "medium", 2.0, 0.5, 8.0)


def request(phase=Phase.SESSION):
    return Request("sys", [Message("user", "hello world")], [], phase)


def provider(tmp_path, limit=100.0):
    clock = ManualClock()
    return Provider(ScriptedBackend(clock), MODEL, clock, SpendingGuard(tmp_path / "l.json", limit))


def test_each_call_records_tokens_cost_timing_and_phase(tmp_path):
    p = provider(tmp_path)
    p.generate(request(Phase.SESSION), question=3)
    p.backend.background_rules = None
    p.generate(request(Phase.BACKGROUND))
    first, second = p.calls
    assert (first.phase, first.question, second.phase) == ("session", 3, "background")
    assert first.seconds == 1.0 and first.input_tokens > 0 and first.output_tokens > 0
    assert first.cost_usd == pytest.approx(MODEL.cost(first.input_tokens, 0, first.output_tokens))


def test_cost_discounts_cached_input_tokens():
    assert MODEL.cost(1_000_000, 1_000_000, 0) == pytest.approx(0.5)
    assert MODEL.cost(1_000_000, 0, 1_000_000) == pytest.approx(10.0)


def test_guard_fires_when_limit_passed_and_refuses_further_calls(tmp_path):
    p = provider(tmp_path, limit=0.00001)
    with pytest.raises(SpendLimitExceeded):
        p.generate(request())
    with pytest.raises(SpendLimitExceeded):  # the ledger remembers: no more calls
        p.generate(request())
    assert len(p.calls) == 1


def test_models_without_prices_are_refused(tmp_path):
    path = tmp_path / "models.json"
    path.write_text(json.dumps({"models": {"m": {"model_id": "x", "input_per_mtok": 1}}}))
    with pytest.raises(PricingNotConfigured):
        load_model("m", path)


def test_shipped_config_lists_luna_terra_sol_with_prices():
    entries = json.load(open("config/models.json"))["models"]
    assert entries["terra"]["model_id"] == "gpt-6.1-terra"
    for alias in ("luna", "terra", "sol"):
        assert load_model(alias).model_id == entries[alias]["model_id"]


def test_responses_api_round_trip_shapes():
    items = to_responses_input(
        [
            Message("user", "q"),
            Message("assistant", "", [ToolCall("c1", "run_sql", {"sql": "SELECT 1"})]),
            Message("tool", "[(1,)]", tool_call_id="c1"),
        ]
    )
    assert items[0] == {"role": "user", "content": "q"}
    assert items[1]["type"] == "function_call" and json.loads(items[1]["arguments"]) == {
        "sql": "SELECT 1"
    }
    assert items[2] == {"type": "function_call_output", "call_id": "c1", "output": "[(1,)]"}


def test_parsing_a_responses_api_response():
    response = NS(
        output=[
            NS(type="reasoning"),
            NS(type="function_call", call_id="c9", name="answer", arguments='{"value": "5"}'),
        ],
        usage=NS(input_tokens=100, output_tokens=7, input_tokens_details=NS(cached_tokens=40)),
    )
    reply = from_responses(response)
    assert reply.tool_calls == [ToolCall("c9", "answer", {"value": "5"})]
    assert (reply.usage.input_tokens, reply.usage.cached_input_tokens) == (100, 40)
