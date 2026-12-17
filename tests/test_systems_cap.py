from logmem_study.systems import MAX_RESULT_CHARS, cap_result


def test_small_result_is_untouched():
    assert cap_result("a | b\n1 | 2") == "a | b\n1 | 2"


def test_many_rows_cut_on_a_line_boundary_with_a_note():
    text = "\n".join(f"row {i:05d}" for i in range(10_000))
    out = cap_result(text, 1000)
    body, note = out.rsplit("\n", 1)
    assert len(body) <= 1000 and body.endswith(body.splitlines()[-1])
    kept = len(body.splitlines())
    assert note == f"[truncated: {10_000 - kept} rows / {len(text) - len(body) - 1} chars omitted]"


def test_one_giant_cell_is_cut_at_the_limit():
    out = cap_result("x" * 31_000_000)
    assert len(out) < MAX_RESULT_CHARS + 100
    assert out.endswith("[truncated: 1 rows / 30950000 chars omitted]")
