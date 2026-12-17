from logmem.facts import Fact, Source, facts_affected


def fact(i, tables, columns, status="active"):
    return Fact(i, f"claim {i}", tables, columns, Source(1, 1, 2), status)


G1 = fact(1, ["attrs_g1"], ["attr_key", "attr_val"])
G3 = fact(2, ["attrs_g3"], ["attr_key"])
ITEMS1 = fact(3, ["items_g1"], ["prc"])
ITEMS2 = fact(4, ["items_g2"], ["prc"])
ALL = [G1, G3, ITEMS1, ITEMS2]


def ids(sql, result, facts=ALL):
    return [f.id for f in facts_affected(facts, sql, result)]


def test_a_missing_table_implicates_only_facts_naming_that_table():
    # Both attrs tables have attr_key: the bare column name alone implicates nothing.
    assert ids("SELECT attr_key FROM attrs_g3", "ERROR: no such table: attrs_g3") == [2]


def test_a_missing_qualified_column_resolves_the_alias_to_its_table():
    sql = "SELECT i.prc FROM items_g1 i JOIN items_g2 j ON i.ref_id = j.ref_id"
    assert ids(sql, "ERROR: no such column: i.prc") == [3]
    assert ids(sql, "ERROR: no such column: j.prc") == [4]


def test_a_missing_bare_column_implicates_facts_on_tables_the_query_uses():
    sql = "SELECT prc FROM items_g2"
    assert ids(sql, "ERROR: no such column: prc") == [4]


def test_only_missing_object_errors_count():
    sql = "SELECT prc FROM items_g2"
    assert ids(sql, "ERROR: near 'FROM': syntax error") == []
    assert ids(sql, "ERROR: query exceeded 30s timeout") == []
    assert ids(sql, "(no results)") == []
    assert ids(sql, "[(1,)]") == []


def test_stale_facts_are_not_implicated_again():
    gone = fact(5, ["items_g2"], ["prc"], status="stale")
    assert ids("SELECT prc FROM items_g2", "ERROR: no such column: prc", [gone]) == []
