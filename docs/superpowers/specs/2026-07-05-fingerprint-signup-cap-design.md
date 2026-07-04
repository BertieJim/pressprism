# Per-fingerprint signup cap (max 5 verified accounts per device)

**Date:** 2026-07-05  **Status:** approved

## Problem

Signup is fully open: `POST /api/auth/request-link` takes just `{email,
purpose}` and creates a user row immediately (`get_or_create_user`), with no
IP, device, or rate-limit signal captured anywhere. Nothing stops one person
(or script) from creating unlimited accounts.

## Goal

Cap it so a single browser/device can have at most **5 verified accounts**.
Explicitly chosen over IP-based limiting (too many false positives on shared
IPs) — device fingerprint only, accepting that it's spoofable by a motivated
abuser (see Limitations).

## Design

```
NEW SIGNUP:  browser computes fingerprint (FingerprintJS, once per page load)
               → POST /api/auth/request-link {email, purpose, fingerprint}
               → email unknown?
                   count verified users with this fingerprint
                   >= 5  → 429, no email sent
                   < 5   → create user row (fingerprint stored, email_verified=0)
                           send magic-link email as today

VERIFY:      GET /api/auth/verify?token=...
               → first-time verification for this row (email_verified=0)?
                   re-count OTHER verified users sharing this row's fingerprint
                   >= 5  → reject verification, no session cookie
                   < 5   → set email_verified=1, mint session (as today)
               → already verified (repeat login) → unchanged, no cap check
```

Existing emails (returning users, any device) skip the cap entirely — it only
gates creation of *new* accounts, never login.

The verify-time re-check exists because the request-time check alone has a
gap: someone could request links for 6 different new emails before verifying
any of them (all 6 pass, since none are verified yet), then verify all 6.
Verify-time is the authoritative gate; request-time is just an earlier,
friendlier rejection that avoids sending a doomed-to-fail email in the common
case.

## Components

1. **Schema** (`headlines/db.py`) — two new columns on `users`, added via the
   existing runtime-migration pattern (same style as `password_hash`,
   `preferred_lang`):
   - `fingerprint TEXT` — set once, at row creation, never overwritten.
   - `email_verified INTEGER DEFAULT 0`.
   - Index on `fingerprint` for the count query.

2. **`get_or_create_user`** (`headlines/db.py`) — gains a `fingerprint`
   param, stored only on first insert (existing rows are untouched, so
   returning users keep whatever fingerprint they signed up with, if any).

3. **`request_link`** (`headlines/auth.py`) — `LinkReq` gains an optional
   `fingerprint: str | None`. Before calling `get_or_create_user`, check
   whether the email already exists:
   - exists → proceed exactly as today (login), ignore fingerprint.
   - new, `fingerprint` missing/empty → skip the cap check entirely (nothing
     to count against) and create the row as today.
   - new, `fingerprint` present → `count(*) WHERE fingerprint = ? AND
     email_verified = 1`; if `>= 5`, return HTTP 429
     `{"error": "device_signup_limit"}` with a user-facing message ("Too many
     accounts have already been created from this device."); otherwise
     create the row and continue as today.

4. **`verify`** (`headlines/auth.py`) — before flipping `email_verified` for
   a not-yet-verified row, re-run the same count query against *other* rows
   sharing this row's stored fingerprint. If `>= 5`, do not set the cookie;
   render/return an error instead of a successful verification. If the row is
   already verified (repeat click / re-login), behavior is unchanged.

5. **Frontend** (`headlines/static/index.html`) — vendor the open-source
   `@fingerprintjs/fingerprintjs` UMD build as a local static file (no
   existing build tooling/npm in this repo, so no CDN pull — self-host the
   minified script instead). On page load, compute `visitorId` once and pass
   it into `sendLink()`'s existing POST body as `fingerprint`.

## Limitations (accepted, not fixed)

- **Spoofable by design.** Open-source client-side fingerprinting can be
  defeated by anyone motivated enough (custom JS, incognito, spoofed
  values). This was chosen over IP-based or paid Fingerprint Pro explicitly
  to avoid false positives on shared IPs and avoid a recurring cost — it
  raises the bar for casual abuse, it doesn't stop a determined one.
- **Ad blockers / privacy browsers** (Brave, Firefox strict mode, uBlock
  Origin) commonly block fingerprinting scripts. If `fingerprint` arrives
  null, treat the cap as unenforceable for that request and let signup
  through uncapped rather than blocking legitimate users. This is a known
  bypass, accepted as part of choosing pure device-fingerprint over IP or a
  combined approach.

## Testing

- Unit: `get_or_create_user` stores fingerprint only on first insert; cap
  query counts correctly (0 verified, 4 verified/allow, 5 verified/reject).
- `request_link`: new email under cap → 200 + row created; new email at cap →
  429, no row created, no email sent; existing email → always 200 regardless
  of fingerprint/cap.
- `verify`: first verification under cap → cookie set, `email_verified=1`;
  first verification at cap (race case — simulate by verifying 6 pending
  rows sharing one fingerprint) → 6th rejected, no cookie, row stays
  unverified; repeat verification of an already-verified row → unaffected by
  cap regardless of fingerprint count.

## Out of scope

IP-based limiting, Fingerprint Pro / server-verified fingerprinting, any
admin UI to view or reset a fingerprint's account count, retroactively
backfilling `fingerprint`/`email_verified` for existing accounts (they're
simply `NULL`/`0` and excluded from cap counts until they next interact).
