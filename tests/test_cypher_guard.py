import pytest

from api.cypher_guard import CypherRejected, check, execute


@pytest.mark.parametrize("q", [
    "CREATE (n:X) RETURN n",
    "MATCH (n) DETACH DELETE n",
    "MATCH (n:Incident) SET n.title = 'x' RETURN n",
    "MATCH (n) REMOVE n.title",
    "MERGE (n:Node {id:'x'})",
    "DROP INDEX chunk_text",
    "CALL dbms.components()",
    "CALL apoc.create.node(['X'], {})",
    "CALL apoc.periodic.iterate('MATCH (n) RETURN n', 'DELETE n', {})",
    "LOAD CSV FROM 'file:///x.csv' AS r RETURN r",
    "MATCH (n) FOREACH (x IN [1] | SET n.a = x)",
    "match (n) delete n",
    "MATCH (n) RETURN n; MATCH (m) RETURN m",
    "MATCH (n) CALL (n) { DELETE n } IN TRANSACTIONS",
])
def test_rejects_writes(q):
    with pytest.raises(CypherRejected):
        check(q)


def test_keyword_inside_string_or_comment_is_not_a_write():
    assert check("MATCH (i:Incident) WHERE i.title CONTAINS 'reset and SET' RETURN i // CREATE later")


def test_property_names_containing_keywords_are_allowed():
    assert check("MATCH (s:SOP) RETURN s.effective_from, s.reset_count, s.created")


def test_limit_forced_and_capped():
    assert check("MATCH (n) RETURN n").rstrip().endswith("LIMIT 200")
    assert "LIMIT 200" in check("MATCH (n) RETURN n LIMIT 5000")
    assert "LIMIT 5" in check("MATCH (n) RETURN n LIMIT 5")


def test_read_transaction_blocks_writes_even_if_guard_is_bypassed(neo4j):
    from neo4j.exceptions import ClientError

    from kg import db
    with pytest.raises(ClientError):
        with db.session(default_access_mode="READ") as s:
            s.execute_read(lambda tx: tx.run("CREATE (n:GuardTest) RETURN n").consume())


def test_execute_runs_reads(neo4j):
    rows = execute("MATCH (n:FailureMode) RETURN n.id AS id")
    assert len(rows) == 7


def test_api_imports():
    import api.main  # noqa: F401  (catches syntax errors in tools/agent)
