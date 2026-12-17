"""The batch grid: seeds, resume and the spending guard, with no model behind it."""

import json

from logmem_study.batch import RunSpec, is_finished, plan_grid, run_batch
from logmem_study.ledger import SpendingGuard, SpendLimitExceeded
from logmem_study.run import artifact_path


def test_default_seeds_are_0_to_4_for_luna_and_0_to_2_for_sol():
    specs = plan_grid(["raw-log"], ["luna", "sol"])
    assert [s.seed for s in specs if s.model == "luna"] == [0, 1, 2, 3, 4]
    assert [s.seed for s in specs if s.model == "sol"] == [0, 1, 2]


def test_every_setup_gets_the_same_seeds_and_restricted_setups_skip_other_models():
    specs = plan_grid(["no-memory", "icl", "raw-log"], ["luna", "sol"], None, {"icl": ("luna",)})
    seeds = {s: sorted(x.seed for x in specs if x.setup == s and x.model == "luna")
             for s in ("no-memory", "icl", "raw-log")}  # fmt: skip
    assert seeds["no-memory"] == seeds["icl"] == seeds["raw-log"] == [0, 1, 2, 3, 4]
    assert not [s for s in specs if s.setup == "icl" and s.model == "sol"]
    assert len([s for s in specs if s.model == "sol"]) == 6


def test_setups_are_taken_by_name_whatever_they_are():
    specs = plan_grid(["fact-sheet", "logmem"], ["luna"], [0])
    assert [s.setup for s in specs] == ["fact-sheet", "logmem"]


def fake_run(out, spend, guard, calls):
    def run_one(spec):
        calls.append(spec)
        status = "complete"
        try:
            guard.add(spend)
        except SpendLimitExceeded:
            status = "aborted_spend_limit"
            raise
        finally:
            artifact_path(out, spec.setup, spec.model, spec.seed).write_text(
                json.dumps({"status": status})
            )

    return run_one


def test_resume_skips_finished_runs_and_reruns_aborted_ones(tmp_path):
    guard = SpendingGuard(tmp_path / "ledger.json", 1.0)
    specs = plan_grid(["raw-log"], ["luna"], [0, 1, 2])
    artifact_path(tmp_path, "raw-log", "luna", 0).write_text('{"status": "complete"}')
    artifact_path(tmp_path, "raw-log", "luna", 1).write_text('{"status": "aborted_spend_limit"}')
    calls = []
    result = run_batch(specs, tmp_path, guard, fake_run(tmp_path, 0.1, guard, calls), log=str)
    assert calls == [RunSpec("raw-log", "luna", 1), RunSpec("raw-log", "luna", 2)]
    assert result.skipped == [RunSpec("raw-log", "luna", 0)]
    assert all(is_finished(tmp_path, s) for s in specs)


def test_spending_guard_stops_the_batch_and_a_second_invocation_finishes_it(tmp_path):
    guard = SpendingGuard(tmp_path / "ledger.json", 0.25)
    specs = plan_grid(["raw-log"], ["luna"], [0, 1, 2, 3])
    calls = []
    first = run_batch(specs, tmp_path, guard, fake_run(tmp_path, 0.1, guard, calls), log=str)
    assert len(calls) == 3 and first.stopped  # the third Run passes $0.25 and is aborted
    assert first.remaining == [RunSpec("raw-log", "luna", 2), RunSpec("raw-log", "luna", 3)]
    # Over the limit already: nothing new is started.
    calls.clear()
    again = run_batch(specs, tmp_path, guard, fake_run(tmp_path, 0.1, guard, calls), log=str)
    assert calls == [] and again.stopped
    # Raise the limit and resume: only the unfinished Runs are run.
    guard.limit_usd = 5.0
    done = run_batch(specs, tmp_path, guard, fake_run(tmp_path, 0.1, guard, calls), log=str)
    assert calls == [RunSpec("raw-log", "luna", 2), RunSpec("raw-log", "luna", 3)]
    assert done.stopped is None


def test_setup_modules_are_all_real_and_a_missing_listed_module_fails_loudly(monkeypatch):
    import importlib

    import pytest

    from logmem_study import setups

    for module in setups.SETUP_MODULES:
        importlib.import_module(module)  # every listed module exists
    monkeypatch.setattr(setups, "SETUP_MODULES", (*setups.SETUP_MODULES, "logmem_study.nope"))
    with pytest.raises(ModuleNotFoundError, match="nope"):
        setups.load_setups()


def test_fact_sheet_size_variants_are_registered_luna_only_with_their_caps():
    from logmem_study import setups

    available = setups.load_setups()
    for name, cap in (("fact-sheet-750", 750), ("fact-sheet-3000", 3000)):
        assert available[name].MAX_TOKENS == cap
        assert setups.allowed_models(available[name]) == ("luna",)
