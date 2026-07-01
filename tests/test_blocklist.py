"""Pure-logic tests for the blocked-outlet list (no network, no LLM).

Keyed by (outlet, code) because outlet names collide across countries — the
"El País" ES/UY split is the canonical trap these tests guard.
"""

from headlines.blocklist import load_blocked, is_blocked, split_blocked


def test_blocklist_loads_known_sources():
    blocked = load_blocked()
    assert ("armenpress", "AM") in blocked
    assert ("the irrawaddy", "MM") in blocked
    assert ("el país", "ES") in blocked        # Spain is blocked
    assert ("el país", "UY") not in blocked     # Uruguay must NOT be


def test_is_blocked_matches_outlet_and_code():
    assert is_blocked("Armenpress", "AM")
    assert is_blocked("  el país ", "es")       # case/space-insensitive
    assert not is_blocked("El País", "UY")      # Uruguay stays reachable
    assert not is_blocked("The Hindu", "IN")
    assert not is_blocked("Armenpress", "")


def test_split_partitions_by_outlet_and_code():
    sources = [
        {"outlet": "Armenpress", "code": "AM"},
        {"outlet": "El País", "code": "UY"},    # Uruguay: reachable
        {"outlet": "El País", "code": "ES"},    # Spain: blocked
        {"outlet": "The Hindu", "code": "IN"},
    ]
    reachable, blocked = split_blocked(sources)
    assert {(s["outlet"], s["code"]) for s in blocked} == {
        ("Armenpress", "AM"), ("El País", "ES")}
    assert {(s["outlet"], s["code"]) for s in reachable} == {
        ("El País", "UY"), ("The Hindu", "IN")}


def test_split_handles_missing_keys():
    reachable, blocked = split_blocked([{"code": "XX"}, {"outlet": "X"}])
    assert len(reachable) == 2 and not blocked
