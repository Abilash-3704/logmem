"""BIRD Exploration Mode wired into logmem-run / logmem-batch ($0: scripted model, toy database)."""

import json
from types import SimpleNamespace

import pytest
from harness import make_bird

from logmem_study import run
from logmem_study.analysis import is_question_start
from logmem_study.batch import main as batch_main
from logmem_study.clock import ManualClock
from logmem_study.fake_model import Call, Rule, ScriptedBackend
from logmem_study.ledger import SpendingGuard
from logmem_study.memory import BASE_PROMPT, NoMemory, RawLogMemory, system_prompt
from logmem_study.models import ModelConfig
from logmem_study.provider import Provider

LUNA = ModelConfig("luna", "fake-luna", "medium", 0.1, 0.01, 0.5)


def test_bird_prompt_says_the_answer_is_sql_and_cl_bench_prompt_is_untouched():
    bird = system_prompt(NoMemory(), "bird")
    assert "SQL" in bird.split("answer(")[1].split("\n")[0]
    assert "exact value" not in bird
    assert system_prompt(NoMemory()) == BASE_PROMPT  # CL-bench: unchanged
    assert "exact value" in BASE_PROMPT
    # Every setup gets the same BIRD base prompt apart from its memory section.
    raw = RawLogMemory()
    assert system_prompt(raw, "bird") == bird + f"\n\n{raw.prompt_section()}"


def test_question_start_detection_works_for_any_question_total():
    assert is_question_start("Question 1/2\n\nq", None)
    assert is_question_start("Question 2/2\n\nq", "Question 1/2\n\nq")
    assert not is_question_start("Queries used: 1", "Question 1/2\n\nq")


def test_execute_run_on_bird_writes_a_labelled_artifact(tmp_path):
    root, questions = make_bird(tmp_path / "data")
    clock = ManualClock(auto_tick=0.01)
    rules = [
        Rule(
            lambda s: s.queries_so_far == 0,
            lambda s: Call("run_sql", {"sql": "PRAGMA table_info(clubs)"}),
        ),
        Rule(lambda s: True, lambda s: Call("answer", {"value": "SELECT COUNT(*) FROM clubs"})),
    ]
    backend = ScriptedBackend(clock, rules=rules)
    provider = Provider(backend, LUNA, clock, SpendingGuard(tmp_path / "ledger.json", 100.0))
    from logmem_study import setups

    system_class = setups.load_setups()["no-memory"]
    bench = run.BenchmarkChoice("bird", "toy", root, questions)
    path = run.execute_run("no-memory", system_class, 0, provider, clock, tmp_path / "out", bench)
    art = json.loads(path.read_text())
    assert art["benchmark"] == "bird_exploration/toy" and art["status"] == "complete"
    assert [q["number"] for q in art["questions"]] == [1, 2]  # both Questions were detected
    assert [q["correct"] for q in art["questions"]] == [True, False]
    assert "SQL" in backend.requests[0].system.split("answer(")[1].split("\n")[0]
    assert path.name.startswith("bird_toy_")


def test_benchmark_choice_is_validated():
    ns = SimpleNamespace(benchmark="bird", database=None, bird_root=None, bird_questions=None)
    with pytest.raises(ValueError, match="--database"):
        run.benchmark_choice(ns, "luna")
    ns.database, ns.bird_root = "toy", "/x"
    with pytest.raises(ValueError, match="Luna"):
        run.benchmark_choice(ns, "sol")
    assert run.benchmark_choice(ns, "luna").database == "toy"
    cl = SimpleNamespace(benchmark="database_exploration", database=None)
    assert run.benchmark_choice(cl, "sol").name == "database_exploration"


def test_batch_dry_run_plans_bird_runs_with_their_own_artifact_names(tmp_path, capsys):
    argv = ["--benchmark", "bird", "--database", "toy", "--bird-root", str(tmp_path)]
    argv += ["--setups", "raw-log", "--models", "luna", "--seeds", "0", "--dry-run"]
    argv += ["--out", str(tmp_path)]
    assert batch_main(argv) == 0
    assert "raw-log luna seed 0" in capsys.readouterr().out
    assert run.artifact_path(tmp_path, "raw-log", "luna", 0, "toy") != run.artifact_path(
        tmp_path, "raw-log", "luna", 0
    )


def test_evidence_variant_has_its_own_label_and_artifact_name(tmp_path):
    plain = run.BenchmarkChoice("bird", "toy", tmp_path, tmp_path / "q.jsonl")
    hint = run.BenchmarkChoice("bird", "toy", tmp_path, tmp_path / "q.jsonl", evidence=True)
    assert (plain.label, hint.label) == ("bird_exploration/toy", "bird_exploration/toy-hint")
    assert run.artifact_path(tmp_path, "raw-log", "luna", 0, plain.tag) != run.artifact_path(
        tmp_path, "raw-log", "luna", 0, hint.tag
    )
    ns = SimpleNamespace(benchmark="bird", database="toy", bird_root="/x", bird_questions=None)
    assert run.benchmark_choice(ns, "luna").evidence is False  # default off
    ns.bird_evidence = True
    assert run.benchmark_choice(ns, "luna").evidence is True
