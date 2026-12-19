"""The ICL Memory Setup: upstream ICL system, Luna prices, the spending guard, our artifact."""

import pytest
from harness import make_db, run_question
from src.usage import UsageEvent

from logmem_study import icl
from logmem_study.analysis import load_run_artifact
from logmem_study.clock import ManualClock
from logmem_study.ledger import SpendingGuard, SpendLimitExceeded
from logmem_study.models import ModelConfig
from logmem_study.provider import Provider
from logmem_study.run import write_artifact

LUNA = ModelConfig("luna", "gpt-6-luna", "medium", 1.0, 0.1, 4.0)


def build(tmp_path, monkeypatch, limit=100.0, alias="luna"):
    """The only fake is the model: the upstream structured-output call."""
    clock = ManualClock(auto_tick=0.5)
    model = ModelConfig(alias, "gpt-6-luna", "medium", 1.0, 0.1, 4.0)
    provider = Provider(None, model, clock, SpendingGuard(tmp_path / "ledger.json", limit))
    script = iter(["SELECT name FROM products", "ANSWER:ukulele"])

    def fake_completion(*, model, messages, response_schema):
        text = next(script)
        action = (
            response_schema(action="ANSWER", content="ukulele")
            if text.startswith("ANSWER")
            else response_schema(action="QUERY", content=text)
        )
        usage = UsageEvent("session", model, input_tokens=1000, output_tokens=100,
                           cached_input_tokens=200)  # fmt: skip
        return action, usage

    monkeypatch.setattr("src.systems.icl.system.completion_with_structured_output", fake_completion)
    return icl.ICLMemorySystem(provider, clock, provider_mode="litellm_chat"), provider


def test_icl_allows_luna_terra_sol_and_rejects_others(tmp_path, monkeypatch):
    assert icl.ICLMemorySystem.ALLOWED_MODELS == ("luna", "terra", "sol")
    for alias in ("luna", "terra", "sol"):
        build(tmp_path, monkeypatch, alias=alias)
    with pytest.raises(ValueError, match="does not allow model"):
        build(tmp_path, monkeypatch, alias="nova")


def test_icl_run_artifact_has_times_cost_and_loads_in_the_analysis(tmp_path, monkeypatch):
    system, provider = build(tmp_path, monkeypatch)
    db = make_db(tmp_path / "db.sqlite", "name")
    assert run_question(system, db, 1) == ["QUERY", "ANSWER"]
    art = system.get_run_artifacts()
    # per call: (800*1.0 + 200*0.1 + 100*4.0) / 1e6
    each = (800 * 1.0 + 200 * 0.1 + 100 * 4.0) / 1e6
    assert art["memory_setup"] == "icl" and len(art["model_calls"]) == 2
    assert abs(art["cost_usd"]["session"] - 2 * each) < 1e-12
    assert abs(provider.guard.total_usd - 2 * each) < 1e-12
    (q,) = art["questions"]
    assert q["exploratory_queries"] == 1 and q["first_step_seconds"] > 0
    path = tmp_path / "icl_luna_seed0.json"
    write_artifact(path, {**art, "benchmark": "database_exploration", "model_alias": "luna",
                          "seed": 0, "status": "complete"})  # fmt: skip
    run = load_run_artifact(path)
    assert run.memory_setup == "icl" and run.questions[0].memory_calls == 0


def test_icl_stops_at_the_spending_limit(tmp_path, monkeypatch):
    system, _ = build(tmp_path, monkeypatch, limit=0.0001)
    db = make_db(tmp_path / "db.sqlite", "name")
    with pytest.raises(SpendLimitExceeded):
        run_question(system, db, 1)
    assert system.get_run_artifacts()["questions"]  # the partial artifact is still available


def test_icl_records_each_steps_sql(tmp_path, monkeypatch):
    """A QUERY step keeps its SQL (staleness measurement needs it); an ANSWER has none."""
    system, _ = build(tmp_path, monkeypatch)
    db = make_db(tmp_path / "db.sqlite", "name")
    run_question(system, db, 1)
    (q,) = system.get_run_artifacts()["questions"]
    assert [(s["action"], s["sql"]) for s in q["steps"]] == [
        ("QUERY", "SELECT name FROM products"),
        ("ANSWER", None),
    ]


def test_icl_caps_an_oversized_result_before_it_enters_the_context(tmp_path, monkeypatch):
    from src.interface import Observation

    system, _ = build(tmp_path, monkeypatch)
    system.observe(Observation(content="x" * 31_000_000, metadata={"instance_complete": False}))
    (message,) = system.messages
    assert len(message["content"]) < 60_000
    assert message["content"].endswith("chars omitted]")
    assert system.get_run_artifacts()["result_cap_chars"] == 50_000
