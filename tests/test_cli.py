import shutil
from pathlib import Path

import pytest

from logmem_study.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "terra_raw_log_database_exploration.json.gz"


@pytest.fixture
def cache_dir(tmp_path):
    # A cached log means the command never touches the network.
    shutil.copy(FIXTURE, tmp_path / "raw-log_terra.json.gz")
    return tmp_path


def test_prints_per_question_metrics_for_a_cached_log(cache_dir, capsys):
    main(["--model", "terra", "--setup", "raw-log", "--cache-dir", str(cache_dir)])
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert "Exploratory Queries per Question: 2.325" in out
    assert "Questions 1-10:  15.5" in out
    assert "fitted change over 20 questions (slope x 19)" in out
    assert "Growth in First-Step Time" in out
    rows = [ln for ln in lines if ln.split() and ln.split()[0].isdigit()]
    assert [int(r.split()[0]) for r in rows] == list(range(1, 41))


def test_unknown_model_is_rejected(cache_dir):
    with pytest.raises(SystemExit):
        main(["--model", "gpt-9", "--setup", "raw-log", "--cache-dir", str(cache_dir)])
