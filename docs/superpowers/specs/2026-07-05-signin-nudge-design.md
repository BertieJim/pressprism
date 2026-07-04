# Default-to-Today + gentle sign-in nudge

## Motivation

Two small, independent UX changes to the front page (`headlines/static/index.html`):

1. New visitors currently land on a 30-day view of headlines. We want the default to be the smallest, freshest view (Today), with 7-day/30-day as something people opt into.
2. When a signed-out visitor does opt into 7-day/30-day, gently invite them to sign in — without blocking or restricting anything they see. Separately, make the always-visible header sign-in prompt read better and stand out visually.

This is a pure frontend change. No backend, database, or API changes. The existing (currently disabled) paywall/subscription system is untouched and unrelated — this is a low-key engagement nudge, not an access restriction.

## Current state (for reference)

- Time-range tabs live at `index.html:225-231`: `Today` (`data-w="1"`), `7 days`, `30 days`, plus a separate single-day date-picker (`#daypick`, mode `'day'`).
- `WINDOW` (the global `{since, until}` used by every data fetch) is initialized to a 30-day range, and the 30-day tab carries the `active` class in the static markup. Both need to change together, or the UI and actual query will disagree.
- The header's logged-out prompt lives in `renderAuthBox()` (`index.html:477-488`): a `<button class="authlink">Log in</button>` plus `<span class="authnote">and get more out of it</span>`, shown whenever `AUTH.logged_in` is false. It opens the auth modal via `openAuth('signin')`.
- `.authlink` is currently a plain outlined pill (`background: var(--panel); border: 1px solid var(--line)`). Filled/highlighted buttons elsewhere use `.qnav button.primary` (`background: var(--accent); color: #08111d; font-weight: 600; border: none`) — this is the visual treatment to reuse for the highlighted header button, rather than inventing a new style.
- The existing `#paywallbar` (`index.html:176-179`, rendered by `renderBanner(access)` at `index.html:679-691`) is a separate, currently-dormant feature: it only activates when the server reports `access.clamped`, which requires `PAYWALL_ENABLED=1` (off in prod today). It is NOT reused here — see "Why a separate element" below.

## Changes

### 1. Default tab → Today

- Move `class="tab active"` from the 30-day button to the Today button (`index.html:225-231`).
- Change the `WINDOW` initializer (`index.html:305`) from the current 30-day range to exactly what clicking "Today" already produces: `since` = today (ISO date), `until` = `null`. Use the existing `isoDay()` helper so this can never drift from what `setWindow('1', el)` computes.

### 2. Header CTA copy + highlight

- Keep the button labeled **"Sign in"** (not "Sign up") and keep its behavior opening the sign-in view of the auth modal (`openAuth('signin')`) — the sign-in view already has a "Create an account" link inside it, so this one button is the entry point for both new and returning visitors.
- Change the trailing copy from "and get more out of it" to **"for more"** → reads as "Sign in for more".
- Restyle the button from the plain outlined `.authlink` look to the filled accent-blue treatment already used for primary actions elsewhere (`.qnav button.primary`), so it visually reads as a highlighted call-to-action rather than a relabeled plain button. Exact class name/hover state to be finalized in the implementation plan by mirroring whatever hover treatment `.qnav button.primary` already has.
- No change to when this shows (still gated purely on `!AUTH.logged_in`, exactly as today).

### 3. Sign-in nudge on 7-day/30-day

**Trigger:** a new `renderSigninNudge()` function shows a small dismissible element when ALL of:
- `AUTH` has loaded and `AUTH.logged_in` is false, AND
- the currently-active time tab's `data-w` is `'7'` or `'30'` (read live from `document.querySelector('#timetabs .tab.active')`, not a separate tracked variable — the DOM's active class is already the single source of truth for which tab is selected), AND
- it hasn't been dismissed already this session.

**Explicitly out of scope:** the custom single-day date-picker (`#daypick`, mode `'day'`) does not trigger this nudge, regardless of which day is picked — only the two named 7-day/30-day tabs. Signed-in users never see it, at any window.

**Wiring:** `renderSigninNudge()` is called from two places — inside `setWindow()` right after a tab click updates `WINDOW` (so it appears instantly, no waiting on any network round-trip), and from `loadAuth()` once `/api/auth/me` resolves (covers the edge case where a visitor clicks 7-day/30-day before that first auth check has come back).

**Why a separate element, not `#paywallbar`:** `renderBanner()`/`#paywallbar` only runs after the async data-fetch in `load()` resolves, and its trigger (`access.clamped`) is a server-computed flag tied to the real subscription paywall. Our condition is pure client-side state we already have (`AUTH`, the active tab) and has nothing to do with subscriptions, so piggybacking on that path would add a visible delay and conflate two unrelated concerns. A new, small, independent element avoids both problems, while still being styled to match `#paywallbar`'s low-key look (not the header button's bright highlight) so it doesn't introduce a new visual language.

**Placement & style:** new `<div id="signinnudge">` directly below `#timetabs`. Same quiet visual register as `#paywallbar` (panel-toned background, small text) — a plain "Sign in" text link (`.linkbtn`/plain `.authlink` styling, not the highlighted treatment from change #2), not a second bright CTA.

**Copy (draft, adjustable during implementation):** "Sign in to keep this view and your favorites saved across visits." Clicking "Sign in" opens `openAuth('signin')`, consistent with the header button.

**Dismiss behavior:** a small × control. On click, set a `sessionStorage` flag (e.g. `pp_signin_nudge_dismissed`); once set, the nudge stays hidden for the rest of that browser session regardless of which tab is active, and reappears fresh on the next visit (new session).

## Out of scope

- The real paywall system (`PAYWALL_ENABLED`, `clamp_window`, `#paywallbar`/`renderBanner`) — untouched. If it's ever turned on, this nudge and the paywall banner may end up wanting to show near each other at the same time; reconciling that is a future problem, not addressed here.
- No change to what data anonymous users can see — 7-day/30-day continue to load in full for everyone, exactly as today.
- No backend/API/database changes.

## Testing

Pure frontend change — no new Python tests. Verification is manual, using the `run` skill to launch the app and a browser (Playwright) to walk through:
- Fresh load defaults to Today.
- Clicking 7-day or 30-day while signed out shows the nudge instantly; clicking back to Today hides it.
- Dismissing the nudge keeps it hidden when re-clicking 7-day/30-day in the same session.
- Signed-in state: no nudge at any window; header shows the account button, not the sign-in CTA.
- Header renders "Sign in for more" with the filled/highlighted style when signed out.
