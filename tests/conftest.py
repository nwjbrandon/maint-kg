import pytest


@pytest.fixture(scope="session")
def neo4j():
    from kg import db
    try:
        db.run("RETURN 1")
    except Exception:  # noqa: BLE001
        pytest.skip("Neo4j not reachable (docker compose up -d neo4j)")
