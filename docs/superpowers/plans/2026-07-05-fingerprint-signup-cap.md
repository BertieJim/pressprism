# Per-Fingerprint Signup Cap Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cap signups so a single browser/device fingerprint can have at most 5 *verified* Press Prism accounts.

**Architecture:** A browser/device fingerprint (open-source FingerprintJS, vendored as a static file) travels with `POST /api/auth/request-link` and is stored on the `users` row at creation. The cap is checked early (at request-link, for a friendly rejection) and authoritatively re-checked at `/api/auth/verify` (closing a race where many unverified signups could be requested before any of them verify).

**Tech Stack:** FastAPI + SQLite (existing), vanilla JS + vendored FingerprintJS UMD build (no build tooling in this repo — nothing to add).

## Global Constraints

- Cap value: **5** verified accounts per fingerprint, configurable via `MAX_ACCOUNTS_PER_FINGERPRINT` env/key-file setting (default `5`), same pattern as `PAYWALL_ENABLED`/`FREE_WINDOW_DAYS`.
- Cap applies **only to new email creation** — existing users (returning login, any device) are never capped.
- Verify-time check is the **authoritative** gate; request-time is a friendlier early rejection only.
- Missing/empty fingerprint (blocked by an ad-blocker etc.) → cap is **not enforced** for that request (uncapped, not rejected).
- No new npm/build tooling — FingerprintJS is vendored as a single static JS file, matching the existing `d3.v7.min.js` / `topojson-client.min.js` pattern in `headlines/static/`.
- Spec: `docs/superpowers/specs/2026-07-05-fingerprint-signup-cap-design.md`

---

### Task 1: DB schema + fingerprint/verified accounting

**Files:**
- Modify: `headlines/db.py:144-162` (migration block), `headlines/db.py:253-260` (`get_or_create_user`)
- Test: Create `tests/test_db_fingerprint.py`

**Interfaces:**
- Produces: `db.get_or_create_user(email: str, fingerprint: str | None = None) -> dict` (fingerprint param added; only applied on first insert of a row)
- Produces: `db.count_verified_by_fingerprint(fingerprint: str, exclude_uid: int | None = None) -> int`
- Produces: `db.mark_email_verified(uid: int) -> None`
- Produces: new `users` columns `fingerprint TEXT`, `email_verified INTEGER DEFAULT 0` (readable via existing `db.get_user`/`db.get_user_by_email`, which already `SELECT *`)

- [ ] **Step 1: Write the failing tests**

Create `tests/test_db_fingerprint.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_db_fingerprint.py -v`
Expected: FAIL — `get_or_create_user() got an unexpected keyword argument 'fingerprint'` (and `count_verified_by_fingerprint`/`mark_email_verified` not defined).

- [ ] **Step 3: Add the schema migration**

In `headlines/db.py`, inside the `with _lock:` block of `connect()` (right after the existing `if "favorite_countries" not in ucols:` block, i.e. after line 162):

```python
            if "fingerprint" not in ucols:
                # browser/device fingerprint captured at signup; used to cap
                # verified-account creation per device (see email_verified)
                conn.execute("ALTER TABLE users ADD COLUMN fingerprint TEXT")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_users_fingerprint ON users(fingerprint)")
                conn.commit()
            if "email_verified" not in ucols:
                # flipped to 1 the first time a magic link for this row is
                # clicked; only verified rows count against the fingerprint cap
                conn.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER DEFAULT 0")
                conn.commit()
```

- [ ] **Step 4: Update `get_or_create_user` and add the two new helpers**

Replace `headlines/db.py:253-260`:

```python
def get_or_create_user(email: str, fingerprint: str | None = None) -> dict:
    email = email.strip().lower()
    conn = connect()
    with _lock:
        conn.execute(
            "INSERT OR IGNORE INTO users (email, created, fingerprint) VALUES (?, ?, ?)",
            (email, now(), fingerprint),
        )
        conn.commit()
    return get_user_by_email(email)
```

Then add these two functions after `set_favorite_countries` (after line 327, before `recent_headlines`):

```python
def count_verified_by_fingerprint(fingerprint: str, exclude_uid: int | None = None) -> int:
    """How many *verified* accounts already share this fingerprint. Used to
    enforce the per-device signup cap. `exclude_uid` omits the row being
    verified itself (relevant when re-checking at verify time)."""
    conn = connect()
    if exclude_uid is not None:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE fingerprint = ? AND email_verified = 1 AND id != ?",
            (fingerprint, exclude_uid),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE fingerprint = ? AND email_verified = 1",
            (fingerprint,),
        ).fetchone()
    return row[0]


def mark_email_verified(uid: int):
    conn = connect()
    with _lock:
        conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (uid,))
        conn.commit()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_db_fingerprint.py -v`
Expected: PASS (3 tests)

- [ ] **Step 6: Commit**

```bash
git add headlines/db.py tests/test_db_fingerprint.py
git commit -m "Add fingerprint + email_verified tracking to users table"
```

---

### Task 2: Enforce the cap in request-link and verify

**Files:**
- Modify: `headlines/auth.py:59` (add setting), `headlines/auth.py:304-306` (`LinkReq`), `headlines/auth.py:355-384` (`request_link`), `headlines/auth.py:387-395` (`verify`)
- Test: Create `tests/test_auth_fingerprint_cap.py`

**Interfaces:**
- Consumes: `db.get_or_create_user(email, fingerprint)`, `db.count_verified_by_fingerprint(fingerprint, exclude_uid=None)`, `db.mark_email_verified(uid)` (Task 1)
- Produces: `LinkReq.fingerprint: str | None` field consumed by Task 3's frontend change
- Produces: `auth.MAX_ACCOUNTS_PER_FINGERPRINT: int` module constant
- Produces: `429` response from `/api/auth/request-link` and `/?auth=limit` redirect from `/api/auth/verify` when the cap is hit — both consumed by Task 3's frontend change

- [ ] **Step 1: Write the failing tests**

Create `tests/test_auth_fingerprint_cap.py`:

```python
"""Per-fingerprint signup cap: request-link rejects new emails once the
fingerprint already has MAX_ACCOUNTS_PER_FINGERPRINT verified accounts;
verify is the authoritative gate that closes the race where several emails
are requested before any of them are verified."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import auth, db


@pytest.fixture
def client(monkeypatch, tmp_path):
    dbfile = tmp_path / "headlines.db"
    monkeypatch.setattr(db, "DB_FILE", dbfile)
    db._local.conn = None
    monkeypatch.setattr(auth, "MAX_ACCOUNTS_PER_FINGERPRINT", 2)
    monkeypatch.setattr(auth, "MAIL_ENABLED", False)
    monkeypatch.setattr(auth, "DEV_RETURN_LINK", True)
    app = FastAPI()
    app.include_router(auth.router)
    yield TestClient(app)
    db._local.conn = None


def _request_link(client, email, fingerprint):
    return client.post("/api/auth/request-link",
                        json={"email": email, "purpose": "signup",
                              "fingerprint": fingerprint})


def _verify_email(client, email, fingerprint):
    r = _request_link(client, email, fingerprint)
    assert r.status_code == 200
    token = r.json()["dev_magic_link"].split("token=")[1]
    return client.get("/api/auth/verify", params={"token": token},
                       follow_redirects=False)


def test_request_link_allows_new_email_under_cap(client):
    r = _request_link(client, "a@example.com", "fp1")
    assert r.status_code == 200
    assert "dev_magic_link" in r.json()


def test_request_link_rejects_new_email_at_cap(client):
    _verify_email(client, "a@example.com", "fp1")
    _verify_email(client, "b@example.com", "fp1")
    r = _request_link(client, "c@example.com", "fp1")
    assert r.status_code == 429


def test_request_link_ignores_cap_for_existing_email(client):
    _verify_email(client, "a@example.com", "fp1")
    _verify_email(client, "b@example.com", "fp1")
    # existing user re-requesting a link (login) must not be capped
    r = _request_link(client, "a@example.com", "fp1")
    assert r.status_code == 200


def test_verify_blocks_race_where_all_requested_before_any_verified(client):
    # Fixture caps at 2 verified per fingerprint. Request all three BEFORE any
    # of them verify (all succeed — 0 verified so far each time), then verify
    # them in order: the first two fit under the cap, the third is the one
    # the race would otherwise let through if verify didn't re-check.
    r1 = _request_link(client, "a@example.com", "fp1")
    r2 = _request_link(client, "b@example.com", "fp1")
    r3 = _request_link(client, "c@example.com", "fp1")
    token1 = r1.json()["dev_magic_link"].split("token=")[1]
    token2 = r2.json()["dev_magic_link"].split("token=")[1]
    token3 = r3.json()["dev_magic_link"].split("token=")[1]
    resp1 = client.get("/api/auth/verify", params={"token": token1}, follow_redirects=False)
    resp2 = client.get("/api/auth/verify", params={"token": token2}, follow_redirects=False)
    resp3 = client.get("/api/auth/verify", params={"token": token3}, follow_redirects=False)
    assert resp1.headers["location"] == "/?auth=ok"
    assert resp2.headers["location"] == "/?auth=ok"
    assert resp3.headers["location"] == "/?auth=limit"


def test_missing_fingerprint_is_uncapped(client):
    for i in range(5):
        r = _verify_email(client, f"u{i}@example.com", None)
        assert r.headers["location"] == "/?auth=ok"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_auth_fingerprint_cap.py -v`
Expected: FAIL — `request-link` returns 200 for `c@example.com` instead of 429 (no cap logic yet), and `LinkReq` accepts `fingerprint` today only because pydantic ignores unknown fields by default — the assertions on 429 / `/?auth=limit` fail.

- [ ] **Step 3: Add the setting and the `LinkReq` field**

In `headlines/auth.py`, add after `MAGIC_TTL` (line 59):

```python
MAX_ACCOUNTS_PER_FINGERPRINT = int(_setting("MAX_ACCOUNTS_PER_FINGERPRINT", "5"))
```

Replace `LinkReq` (lines 304-306):

```python
class LinkReq(BaseModel):
    email: str
    purpose: str = "auto"   # auto | signup | reset — drives the email copy only
    fingerprint: str | None = None   # browser/device fingerprint (FingerprintJS)
```

- [ ] **Step 4: Enforce the cap in `request_link`**

Replace `headlines/auth.py:355-362` (the top of `request_link`, through the `is_new` line):

```python
@router.post("/request-link")
def request_link(req: LinkReq):
    email = (req.email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "invalid email")
    existing = db.get_user_by_email(email)
    fingerprint = (req.fingerprint or "").strip() or None
    if existing is None and fingerprint:
        if db.count_verified_by_fingerprint(fingerprint) >= MAX_ACCOUNTS_PER_FINGERPRINT:
            raise HTTPException(
                429, "Too many accounts have already been created from this device.")
    user = existing or db.get_or_create_user(email, fingerprint)
    is_new = existing is None
```

(The rest of `request_link` — token creation, email send, response — is unchanged.)

- [ ] **Step 5: Re-check the cap in `verify`**

Replace `headlines/auth.py:387-395`:

```python
@router.get("/verify")
def verify(token: str = ""):
    data = verify_token(token, "magic")
    if not data:
        return RedirectResponse(url="/?auth=invalid", status_code=303)
    user = db.get_user(data["uid"])
    if not user:
        return RedirectResponse(url="/?auth=invalid", status_code=303)
    if not user["email_verified"]:
        fp = user["fingerprint"]
        if fp and db.count_verified_by_fingerprint(fp, exclude_uid=user["id"]) >= MAX_ACCOUNTS_PER_FINGERPRINT:
            return RedirectResponse(url="/?auth=limit", status_code=303)
        db.mark_email_verified(user["id"])
    session = make_token(data["uid"], "session", SESSION_TTL)
    resp = RedirectResponse(url="/?auth=ok", status_code=303)
    _set_cookie(resp, session)
    return resp
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `pytest tests/test_auth_fingerprint_cap.py -v`
Expected: PASS (5 tests)

- [ ] **Step 7: Run the full test suite to check for regressions**

Run: `pytest -v`
Expected: all tests pass (existing auth-adjacent behavior — password login, existing-user request-link — is untouched by these edits)

- [ ] **Step 8: Commit**

```bash
git add headlines/auth.py tests/test_auth_fingerprint_cap.py
git commit -m "Enforce per-fingerprint signup cap in request-link and verify"
```

---

### Task 3: Vendor FingerprintJS and wire it into the signup form

**Files:**
- Create: `headlines/static/fingerprintjs.min.js` (vendored library)
- Modify: `headlines/static/index.html:295` (script tag), `headlines/static/index.html:457` (fingerprint capture), `headlines/static/index.html:459-465` (`handleAuthRedirect`), `headlines/static/index.html:675-696` (`sendLink`)
- Test: Create `tests/test_static_fingerprint_wiring.py`

**Interfaces:**
- Consumes: `POST /api/auth/request-link` now accepts `fingerprint` (Task 2); `429` response body `{"detail": "..."}`; `/?auth=limit` redirect (Task 2)
- Produces: global `DEVICE_FINGERPRINT` JS variable, consumed nowhere else (terminal task)

- [ ] **Step 1: Vendor the FingerprintJS open-source build**

```bash
curl -sL https://openfpcdn.io/fingerprintjs/v4/iife.min.js -o headlines/static/fingerprintjs.min.js
```

Verify it downloaded and defines the expected global:

```bash
wc -c headlines/static/fingerprintjs.min.js && grep -o "FingerprintJS" headlines/static/fingerprintjs.min.js | head -1
```

Expected: a non-trivial file size (tens of KB) and `FingerprintJS` printed once.

- [ ] **Step 2: Write the failing tests**

Create `tests/test_static_fingerprint_wiring.py`:

```python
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
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `pytest tests/test_static_fingerprint_wiring.py -v`
Expected: FAIL — `test_index_html_wires_fingerprint_into_signup` fails (no script tag / `DEVICE_FINGERPRINT` yet). `test_fingerprintjs_is_vendored` already passes from Step 1.

- [ ] **Step 4: Add the vendored script tag**

In `headlines/static/index.html`, after line 295 (`<script src="/static/topojson-client.min.js"></script>`), add:

```html
<script src="/static/fingerprintjs.min.js"></script>
```

- [ ] **Step 5: Capture the fingerprint once on page load**

In `headlines/static/index.html`, replace line 457 (`let AUTH = null;`) with:

```js
let AUTH = null;
let DEVICE_FINGERPRINT = null;
if (window.FingerprintJS) {
  FingerprintJS.load()
    .then(fp => fp.get())
    .then(r => { DEVICE_FINGERPRINT = r.visitorId; })
    .catch(() => {});   // blocked by an ad-blocker etc. — signup stays uncapped
}
```

- [ ] **Step 6: Show a message on the new `/?auth=limit` redirect**

Replace `headlines/static/index.html:459-465` (`handleAuthRedirect`):

```js
(function handleAuthRedirect() {
  const p = new URLSearchParams(location.search);
  if (!p.get('auth')) return;
  history.replaceState({}, '', location.pathname);
  if (p.get('auth') === 'invalid')
    alert('That sign-in link was invalid or expired. Please request a new one.');
  if (p.get('auth') === 'limit')
    alert('Too many accounts have already been created from this device.');
})();
```

- [ ] **Step 7: Send the fingerprint with signup and surface the 429 message**

Replace `headlines/static/index.html:675-695` (the top of `sendLink`, through the `catch` block):

```js
async function sendLink(purpose) {
  purpose = purpose || 'auto';
  const email = (document.getElementById('authemail').value || '').trim();
  if (!email) {
    const m = document.getElementById('authmsg');
    if (m) { m.className = 'authmsg err'; m.textContent = 'Enter your email.'; }
    return;
  }
  const card = document.getElementById('authcard');
  card.innerHTML = '<h2>Sending…</h2>';
  let d, limitMsg = null;
  try {
    const r = await fetch('/api/auth/request-link', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({email, purpose, fingerprint: DEVICE_FINGERPRINT}),
    });
    if (!r.ok) {
      if (r.status === 429) limitMsg = (await r.json().catch(() => ({}))).detail || null;
      throw new Error('request-link failed');
    }
    d = await r.json();
  } catch {
    card.innerHTML = limitMsg
      ? `<h2>Limit reached</h2><p class="sub">${esc(limitMsg)}</p>
         <div class="qnav"><button class="primary" onclick="openAuth()">Back</button></div>`
      : `<h2>Hmm</h2><p class="sub">Check the email address and try again.</p>
         <div class="qnav"><button class="primary" onclick="openAuth()">Back</button></div>`;
    return;
  }
```

(The rest of `sendLink`, starting at `if (d.dev_magic_link) {`, is unchanged.)

- [ ] **Step 8: Run tests to verify they pass**

Run: `pytest tests/test_static_fingerprint_wiring.py -v`
Expected: PASS (2 tests)

- [ ] **Step 9: Manual browser verification**

Run: `python -m headlines serve` (or however the dev server is normally started) and in a browser:
1. Open the sign-up modal, open devtools → Network tab.
2. Submit a new email. Confirm the `request-link` POST body includes a non-null `fingerprint`.
3. In dev mode (no email configured) the response includes `dev_magic_link` — click it, confirm redirect to `/?auth=ok` and the account box shows the signed-in email.
4. Manually create 5 already-verified accounts sharing one fingerprint (e.g. via 5 signups in the same browser with no privacy blocking), then attempt a 6th — confirm the sign-up form shows the "Limit reached" message and no email is sent.

- [ ] **Step 10: Run the full test suite**

Run: `pytest -v`
Expected: all tests pass.

- [ ] **Step 11: Commit**

```bash
git add headlines/static/fingerprintjs.min.js headlines/static/index.html tests/test_static_fingerprint_wiring.py
git commit -m "Wire FingerprintJS into signup to enforce the per-device account cap"
```

## Self-Review Notes

- **Spec coverage:** schema (Task 1), request-link + verify enforcement and the race-condition fix (Task 2), frontend vendoring + wiring + null-fingerprint fallback + limitations (Task 3) — all spec sections have a task.
- **Type/signature consistency:** `db.get_or_create_user(email, fingerprint=None)`, `db.count_verified_by_fingerprint(fingerprint, exclude_uid=None)`, `db.mark_email_verified(uid)` are defined once in Task 1 and used with identical names/signatures in Task 2; `LinkReq.fingerprint` (Task 2) matches the `fingerprint` key sent by `sendLink()` (Task 3).
- **No placeholders:** every step has complete, runnable code — no "add error handling" or "similar to Task N" shortcuts.
