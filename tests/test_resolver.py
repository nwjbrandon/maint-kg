import pytest

from kg.resolve import GENERIC, Resolver, norm


@pytest.fixture(scope="module")
def R():
    return Resolver()


@pytest.mark.parametrize("mention,expected", [
    ("AHU-03", "AHU-03"), ("AHU 3", "AHU-03"), ("ahu3", "AHU-03"), ("AHU 03", "AHU-03"),
    ("Air Handling Unit 5", "AHU-05"), ("VAV 03-2", "VAV-03-2"),
])
def test_exact_alias(R, mention, expected):
    r = R.resolve(mention)
    assert (r.equipment_id, r.method, r.confidence) == (expected, "alias", 1.0)


def test_fuzzy_requires_same_unit_number(R):
    r = R.resolve("AH-3")
    assert r.method == "fuzzy" and r.equipment_id == "AHU-03" and r.confidence >= 0.75


def test_normalisation():
    assert norm("A.H.U. 03") == norm("AHU-3") == "ahu3"


def test_generic_coreferences_are_skipped():
    for m in ("the unit", "The air handler", "AHU", "the system"):
        assert GENERIC.match(m)
    assert not GENERIC.match("the L2 east AHU")


def test_zone_from_location_text(R):
    assert R.zone_from_text("Level 2 - East side") == ("ZONE-L2-E", "LVL-L2")
    assert R.zone_from_text("L3 West") == ("ZONE-L3-W", "LVL-L3")
    assert R.zone_from_text("Gate 2N-1, L2 North")[0] == "ZONE-L2-N"


def test_offline_location_adjudication(R, monkeypatch):
    from kg import config
    monkeypatch.setattr(config, "_provider", "offline")
    cands = [{"id": a} for a in ("AHU-03", "AHU-04", "AHU-01")]
    r = R.adjudicate("the air handler serving L2 east", "", "", cands)
    assert r.equipment_id == "AHU-03" and r.confidence >= 0.75
    amb = R.adjudicate("one of the level 2 air handlers", "", "", cands)
    assert amb.equipment_id is None  # ambiguous -> review queue
