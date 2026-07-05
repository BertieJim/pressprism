"""Smoke test that the fingerprint wiring in index.html hasn't been silently
removed by a later edit. This does not replace manually checking the signup
flow in a browser (see the manual verification step in the plan)."""

from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "headlines" / "static"


def test_fingerprintjs_is_vendored():
    lib = STATIC / "fingerprintjs.min.js"
    assert lib.exists()
    assert lib.stat().st_size > 1000


def test_index_html_wires_fingerprint_into_signup():
    html = (STATIC / "index.html").read_text()
    assert '<script src="/static/fingerprintjs.min.js"></script>' in html
    assert "DEVICE_FINGERPRINT" in html
    assert "fingerprint: DEVICE_FINGERPRINT" in html
