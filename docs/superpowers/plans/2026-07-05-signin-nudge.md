# Default-to-Today + Sign-In Nudge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make "Today" the default time-range view instead of "30 days", reword/highlight the header sign-in prompt, and show a small dismissible nudge inviting signed-out visitors to sign in when they switch to the 7-day or 30-day tabs.

**Architecture:** Three independent, additive edits to a single file, `headlines/static/index.html` (a self-contained HTML+CSS+vanilla-JS front end with no build step or JS test framework — FastAPI serves it via `FileResponse`, reading it fresh from disk on every request, so changes are live immediately with no server restart). No backend/API/database changes in this plan.

**Tech Stack:** Vanilla JS, plain CSS custom properties (`:root` tokens), no framework. Verification is manual via a live browser (Playwright MCP tools) against the already-running local dev server, since this codebase has no JS test runner — this mirrors the "Testing" section already agreed in the spec.

## Global Constraints

- No backend, API, or database changes — everything lives in `headlines/static/index.html`.
- The existing (currently disabled) paywall system (`PAYWALL_ENABLED`, `clamp_window`, `#paywallbar`/`renderBanner`) must not be touched or reused — the new nudge is a fully separate element/function.
- The nudge triggers ONLY for the `7 days`/`30 days` tabs (`data-w="7"`/`data-w="30"`) — never for the custom single-day date-picker (`#daypick`), and never for signed-in users.
- Header CTA button stays labeled **"Sign in"** (not "Sign up") and keeps opening the sign-in view (`openAuth('signin')`) — one entry point for both new and returning visitors.
- Nudge dismissal persists only for the current browser session (`sessionStorage`, not `localStorage`).
- Spec reference: `docs/superpowers/specs/2026-07-05-signin-nudge-design.md`.

---

## Task 1: Default time-range tab is "Today"

**Files:**
- Modify: `headlines/static/index.html:225-229` (tab markup)
- Modify: `headlines/static/index.html:304-305` (WINDOW initializer)

**Interfaces:**
- Consumes: the existing `isoDay(d)` helper (`index.html:307`, a hoisted `function` declaration — safe to call from line 305 despite appearing textually later in the file).
- Produces: no new interfaces. `WINDOW` keeps its existing shape `{since, until}` consumed by `windowQS()` and `load()`.

- [ ] **Step 1: Move the `active` class in the tab markup**

Current (`index.html:225-229`):
```html
  <div class="tabs" id="timetabs">
    <button class="tab" data-w="1" onclick="setWindow('1', this)">Today</button>
    <button class="tab" data-w="7" onclick="setWindow('7', this)"><span>7 days</span><span class="tsub">headlines</span></button>
    <button class="tab active" data-w="30" onclick="setWindow('30', this)"><span>30 days</span><span class="tsub">headlines</span></button>
  </div>
```

Replace with:
```html
  <div class="tabs" id="timetabs">
    <button class="tab active" data-w="1" onclick="setWindow('1', this)">Today</button>
    <button class="tab" data-w="7" onclick="setWindow('7', this)"><span>7 days</span><span class="tsub">headlines</span></button>
    <button class="tab" data-w="30" onclick="setWindow('30', this)"><span>30 days</span><span class="tsub">headlines</span></button>
  </div>
```

- [ ] **Step 2: Change the `WINDOW` initializer to match**

Current (`index.html:304-305`):
```js
// default view matches the active "30 days" tab (last 30 days, inclusive of today)
let WINDOW = {since: new Date(Date.now() - 29 * 86400000).toISOString().slice(0, 10), until: null};
```

Replace with:
```js
// default view matches the active "Today" tab
let WINDOW = {since: isoDay(new Date()), until: null};
```

- [ ] **Step 3: Verify with a live browser**

The local dev server (`python -m headlines serve`) serves `index.html` fresh from disk on every request — no restart needed. Confirm it's reachable:

Run: `curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8400/`
Expected: `200`

Using the Playwright browser tools:
1. Navigate to `http://127.0.0.1:8400/`.
2. Evaluate: `document.querySelector('#timetabs .tab[data-w="1"]').classList.contains('active')`
   Expected: `true`
3. Evaluate: `document.querySelector('#timetabs .tab[data-w="30"]').classList.contains('active')`
   Expected: `false`
4. Evaluate: `document.querySelector('#timetabs .tab[data-w="7"]').classList.contains('active')`
   Expected: `false`
5. Evaluate: `WINDOW`
   Expected: `{since: "<today's ISO date>", until: null}` — the `since` value must equal today's date, not a date ~30 days ago.

- [ ] **Step 4: Commit**

```bash
git add headlines/static/index.html
git commit -m "Default the time-range view to Today instead of 30 days"
```

---

## Task 2: Header sign-in CTA — copy + highlight

**Files:**
- Modify: `headlines/static/index.html:172-175` (CSS: append a new highlight rule after the existing `.authlink`/`.authlink:hover`)
- Modify: `headlines/static/index.html:485-486` (JS: `renderAuthBox()` logged-out branch)

**Interfaces:**
- Consumes: existing `.authlink` base class and `openAuth(mode)` function (unchanged signature, still called with `'signin'`).
- Produces: new CSS class `.authlink-cta` (an `.authlink` modifier), available for reuse if another highlighted CTA is ever needed. Nothing later in this plan depends on it, but name it exactly `authlink-cta` since Task 3's nudge intentionally does NOT use it (the nudge's own "Sign in" link stays plain `.linkbtn`, per the spec).

- [ ] **Step 1: Add the highlighted-button CSS rule**

Current (`index.html:172-175`):
```css
  .authlink { background: var(--panel); border: 1px solid var(--line); color: var(--text);
    border-radius: 8px; padding: 6px 12px; font-size: 13px; cursor: pointer;
    text-decoration: none; display: inline-block; }
  .authlink:hover { border-color: var(--accent); }
```

Replace with (adds two new rules after the existing ones, existing rules unchanged):
```css
  .authlink { background: var(--panel); border: 1px solid var(--line); color: var(--text);
    border-radius: 8px; padding: 6px 12px; font-size: 13px; cursor: pointer;
    text-decoration: none; display: inline-block; }
  .authlink:hover { border-color: var(--accent); }
  .authlink-cta { background: var(--accent); color: #08111d; border-color: var(--accent);
    font-weight: 600; }
  .authlink-cta:hover { background: #6db4ff; border-color: #6db4ff; }
```

(These two new rules must come after the `.authlink`/`.authlink:hover` rules above, since equal CSS specificity means later-in-source wins — putting them after is what makes `.authlink-cta` actually override the plain `.authlink` look instead of the reverse.)

- [ ] **Step 2: Change the button copy in `renderAuthBox()`**

Current (`index.html:485-486`):
```js
    box.innerHTML = `<button class="authlink" onclick="openAuth('signin')">Log in</button>
      <span class="authnote">and get more out of it</span>`;
```

Replace with:
```js
    box.innerHTML = `<button class="authlink authlink-cta" onclick="openAuth('signin')">Sign in</button>
      <span class="authnote">for more</span>`;
```

- [ ] **Step 3: Verify with a live browser**

Using the Playwright browser tools (fresh/no existing session, so the app treats this as signed-out):
1. Navigate to `http://127.0.0.1:8400/`.
2. Evaluate: `(() => { const t = document.getElementById('authbox').textContent; return {hasSignIn: t.includes('Sign in'), hasForMore: t.includes('for more'), hasOldLogIn: t.includes('Log in'), hasOldTail: t.includes('get more out of it')}; })()`
   Expected: `{hasSignIn: true, hasForMore: true, hasOldLogIn: false, hasOldTail: false}` (checked as substrings rather than an exact string match, since the template literal's source whitespace between the button and span ends up in `textContent` too and isn't worth pinning down exactly).
3. Evaluate: `document.querySelector('#authbox .authlink-cta') !== null`
   Expected: `true`
4. Evaluate: `getComputedStyle(document.querySelector('#authbox .authlink-cta')).backgroundColor`
   Expected: `"rgb(77, 163, 255)"` (this is `#4da3ff`, i.e. `var(--accent)` — confirms the filled style actually applied, not just the class name).
5. Click the "Sign in" button (via the Playwright click tool).
6. Evaluate: `document.getElementById('authmodal').classList.contains('open')`
   Expected: `true` — confirms it still opens the auth modal correctly.

- [ ] **Step 4: Commit**

```bash
git add headlines/static/index.html
git commit -m "Reword header CTA to 'Sign in for more' and give it a highlighted style"
```

---

## Task 3: Sign-in nudge on 7-day/30-day

**Files:**
- Modify: `headlines/static/index.html:179` (CSS: insert new `#signinnudge` rules after the existing `#paywallbar.open` rule)
- Modify: `headlines/static/index.html:235` (HTML: insert new `<div id="signinnudge">` after `<div id="paywallbar">`)
- Modify: `headlines/static/index.html:315-331` (JS: `setWindow()` — add a call to the new render function)
- Modify: `headlines/static/index.html:455-458` (JS: `loadAuth()` — add a call to the new render function)
- Modify: `headlines/static/index.html` — add two new functions, `renderSigninNudge()` and `dismissSigninNudge()` (placed directly after `renderAuthBox()`, i.e. right after line 488)

**Interfaces:**
- Consumes: global `AUTH` (set by `loadAuth()`, `{logged_in: bool, ...}` or `null` before the first load), the DOM's `#timetabs .tab.active` element (already maintained by `setWindow()`), and `openAuth(mode)` (existing function, called with `'signin'`).
- Produces: `renderSigninNudge()` — no args, no return value, safe to call any time (`AUTH`-null-guarded like `renderAuthBox()`). `dismissSigninNudge()` — no args, no return value, called only from the nudge's own dismiss button. Nothing later depends on these being called anywhere beyond the two call sites in this task.

- [ ] **Step 1: Add the `#signinnudge` CSS**

Current (`index.html:176-179`):
```css
  #paywallbar { margin: 0 28px 16px; padding: 10px 16px; border-radius: 10px;
    background: #1d2a3f; border: 1px solid #2c4a6e; font-size: 13.5px;
    display: none; gap: 12px; align-items: center; flex-wrap: wrap; }
  #paywallbar.open { display: flex; }
```

Replace with (existing rules unchanged, new rules appended):
```css
  #paywallbar { margin: 0 28px 16px; padding: 10px 16px; border-radius: 10px;
    background: #1d2a3f; border: 1px solid #2c4a6e; font-size: 13.5px;
    display: none; gap: 12px; align-items: center; flex-wrap: wrap; }
  #paywallbar.open { display: flex; }
  #signinnudge { margin: 0 28px 16px; padding: 8px 16px; border-radius: 10px;
    background: var(--panel); border: 1px solid var(--line); font-size: 13px;
    display: none; gap: 10px; align-items: center; justify-content: space-between; }
  #signinnudge.open { display: flex; }
  #signinnudge .nudgeclose { background: none; border: none; color: var(--dim);
    cursor: pointer; font-size: 15px; padding: 0 2px; line-height: 1; }
  #signinnudge .nudgeclose:hover { color: var(--text); }
```

- [ ] **Step 2: Add the `#signinnudge` element to the page**

Current (`index.html:235`):
```html
<div id="paywallbar"></div>
```

Replace with:
```html
<div id="paywallbar"></div>
<div id="signinnudge"></div>
```

- [ ] **Step 3: Add `renderSigninNudge()` and `dismissSigninNudge()`**

Current (`index.html:484-488`):
```js
  } else {
    box.innerHTML = `<button class="authlink authlink-cta" onclick="openAuth('signin')">Sign in</button>
      <span class="authnote">for more</span>`;
  }
}
```

Replace with (existing function body unchanged, two new functions added directly after it):
```js
  } else {
    box.innerHTML = `<button class="authlink authlink-cta" onclick="openAuth('signin')">Sign in</button>
      <span class="authnote">for more</span>`;
  }
}
function renderSigninNudge() {
  const bar = document.getElementById('signinnudge');
  if (!bar || !AUTH) return;
  const activeTab = document.querySelector('#timetabs .tab.active');
  const mode = activeTab ? activeTab.dataset.w : null;
  const dismissed = sessionStorage.getItem('pp_signin_nudge_dismissed') === '1';
  if (!AUTH.logged_in && (mode === '7' || mode === '30') && !dismissed) {
    bar.innerHTML = `<span>Sign in to keep this view and your favorites saved across visits.</span>
      <span style="display:flex; align-items:center; gap:10px; flex-shrink:0;">
        <button class="linkbtn" onclick="openAuth('signin')">Sign in</button>
        <button class="nudgeclose" onclick="dismissSigninNudge()" title="Dismiss" aria-label="Dismiss">×</button>
      </span>`;
    bar.classList.add('open');
  } else {
    bar.classList.remove('open');
  }
}
function dismissSigninNudge() {
  sessionStorage.setItem('pp_signin_nudge_dismissed', '1');
  renderSigninNudge();
}
```

- [ ] **Step 4: Call `renderSigninNudge()` from `setWindow()`**

Current (`index.html:315-331`):
```js
function setWindow(mode, el) {
  document.querySelectorAll('#timetabs .tab').forEach(t => t.classList.remove('active'));
  if (mode === 'day') {
    if (!el.value) return;
    WINDOW = {since: el.value, until: el.value};
  } else {
    document.getElementById('daypick').value = '';
    el.classList.add('active');
    if (mode === 'all') WINDOW = {since: null, until: null};
    else {
      const since = new Date(Date.now() - (Number(mode) - 1) * 86400000);
      WINDOW = {since: isoDay(since), until: null};
    }
  }
  load();
  if (MAP.ready) reloadMapData();
}
```

Replace with (only the last line before the closing brace is new):
```js
function setWindow(mode, el) {
  document.querySelectorAll('#timetabs .tab').forEach(t => t.classList.remove('active'));
  if (mode === 'day') {
    if (!el.value) return;
    WINDOW = {since: el.value, until: el.value};
  } else {
    document.getElementById('daypick').value = '';
    el.classList.add('active');
    if (mode === 'all') WINDOW = {since: null, until: null};
    else {
      const since = new Date(Date.now() - (Number(mode) - 1) * 86400000);
      WINDOW = {since: isoDay(since), until: null};
    }
  }
  load();
  if (MAP.ready) reloadMapData();
  renderSigninNudge();
}
```

- [ ] **Step 5: Call `renderSigninNudge()` from `loadAuth()`**

Current (`index.html:455-458`):
```js
async function loadAuth() {
  try { AUTH = await fetch('/api/auth/me').then(r => r.json()); }
  catch { AUTH = {logged_in: false}; }
  renderAuthBox();
```

Replace with:
```js
async function loadAuth() {
  try { AUTH = await fetch('/api/auth/me').then(r => r.json()); }
  catch { AUTH = {logged_in: false}; }
  renderAuthBox();
  renderSigninNudge();
```

- [ ] **Step 6: Verify with a live browser**

Using the Playwright browser tools, in a fresh/signed-out session:
1. Navigate to `http://127.0.0.1:8400/`.
2. Evaluate: `document.getElementById('signinnudge').classList.contains('open')`
   Expected: `false` (default view is Today; nudge must not show).
3. Click the "7 days" tab.
4. Evaluate: `document.getElementById('signinnudge').classList.contains('open')`
   Expected: `true`
5. Evaluate: `document.getElementById('signinnudge').textContent.includes('Sign in to keep this view')`
   Expected: `true`
6. Click the "30 days" tab.
7. Evaluate: `document.getElementById('signinnudge').classList.contains('open')`
   Expected: `true` (still showing — 30 days also triggers it).
8. Click the nudge's "×" dismiss button.
9. Evaluate: `document.getElementById('signinnudge').classList.contains('open')`
   Expected: `false`
10. Evaluate: `sessionStorage.getItem('pp_signin_nudge_dismissed')`
    Expected: `"1"`
11. Click the "7 days" tab again (still dismissed within the same session).
12. Evaluate: `document.getElementById('signinnudge').classList.contains('open')`
    Expected: `false` (dismissal persists across tab switches in the same session).
13. Click the "Today" tab.
14. Evaluate: `document.getElementById('signinnudge').classList.contains('open')`
    Expected: `false` (Today never triggers it regardless of dismissal state).
15. Evaluate: `document.getElementById('daypick').value = new Date().toISOString().slice(0,10); document.getElementById('daypick').dispatchEvent(new Event('change'));` then evaluate `document.getElementById('signinnudge').classList.contains('open')`
    Expected: `false` (the custom date-picker must never trigger the nudge, confirming the DOM-active-tab check correctly excludes it since no tab carries `.active` in `'day'` mode).

- [ ] **Step 7: Commit**

```bash
git add headlines/static/index.html
git commit -m "Add dismissible sign-in nudge for signed-out visitors on 7-day/30-day views"
```

---

## Self-Review Notes

- **Spec coverage:** Task 1 covers spec section 1 (default tab). Task 2 covers spec section 2 (header CTA copy + highlight, including the "Sign in" wording correction from the design discussion). Task 3 covers spec section 3 (the nudge: trigger condition, placement, styling, copy, dismiss behavior) and the "why a separate element" rationale (new `#signinnudge`/`renderSigninNudge()`, `#paywallbar`/`renderBanner()` untouched). The "Out of scope" section requires no task (nothing to build for an explicit non-change).
- **Placeholder scan:** every step shows complete, copy-pasteable code and exact before/after text; no TBD/TODO markers.
- **Type/name consistency check:** `renderSigninNudge` and `dismissSigninNudge` are spelled identically everywhere they appear (Task 3 Steps 3, 4, 5, and the `onclick` attribute string inside the template literal). `#signinnudge` (all lowercase, no hyphen) is used consistently across the CSS selector, the HTML `id`, and every `document.getElementById('signinnudge')` call. `.authlink-cta` is used consistently between Task 2's CSS and its `renderAuthBox()` change.
