"""Fingerprint cap accounting in db.py: fingerprint sticks at signup and never
changes after; count_verified_by_fingerprint only counts verified rows;
mark_email_verified flips the flag."""

import pytest

from headlines import db


@pytest.fixture
def fresh_db(monkeypatch, tmp_path):
    dbfile = tmp_path / "headlines.db"
    monkeypatch.setattr(db, "DB_FILE", dbfile)
    db._local.conn = None
    yield
    db._local.conn = None


def test_fingerprint_set_only_on_first_insert(fresh_db):
    user = db.get_or_create_user("a@example.com", fingerprint="fp1")
    assert user["fingerprint"] == "fp1"
    # Re-requesting for the same email with a different fingerprint (e.g. a
    # later login from a new device) must not overwrite the original.
    again = db.get_or_create_user("a@example.com", fingerprint="fp2")
    assert again["fingerprint"] == "fp1"


def test_count_verified_by_fingerprint_ignores_unverified(fresh_db):
    u1 = db.get_or_create_user("a@example.com", fingerprint="fp1")
    db.get_or_create_user("b@example.com", fingerprint="fp1")
    assert db.count_verified_by_fingerprint("fp1") == 0
    db.mark_email_verified(u1["id"])
    assert db.count_verified_by_fingerprint("fp1") == 1


def test_count_verified_by_fingerprint_excludes_uid(fresh_db):
    u1 = db.get_or_create_user("a@example.com", fingerprint="fp1")
    u2 = db.get_or_create_user("b@example.com", fingerprint="fp1")
    db.mark_email_verified(u1["id"])
    db.mark_email_verified(u2["id"])
    assert db.count_verified_by_fingerprint("fp1") == 2
    assert db.count_verified_by_fingerprint("fp1", exclude_uid=u2["id"]) == 1
