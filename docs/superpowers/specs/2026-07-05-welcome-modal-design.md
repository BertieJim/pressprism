# First-visit welcome modal

## Motivation

New visitors land directly on the country-cards view with no explanation of what Press Prism is or how to use it. Add a one-time welcome pop-up on first visit that states the site's mission in a few sentences and gives a short rundown of the main things you can do, plus a persistent way to bring it back later.

This is a pure frontend change to `headlines/static/index.html`. No backend, database, or API changes.

## Content

**Title:** "Welcome to Press Prism"

**Mission paragraph:**
> Countries' mainstream media often tell very different stories about the same world — and it's hard to know what's true. Press Prism continuously collects headlines from mainstream outlets in every country, translates them, and puts them side by side so you can see at a glance what each country's press cares about right now, and how differently they see the same events.

**How to use it (short list):**
- Browse country cards for each nation's current media "pulse" — themes, tone, mood
- Click a country to see its actual headlines, translated and explained
- Switch to 🗺️ World events to see how one story is covered differently across countries
- Check 📈 Trends to see what's rising or fading over time
- Try 💞 Find my soul country — a quiz matching your values to the country whose media reflects them

**Button:** "Got it, let's explore" (primary action, closes the modal). A small × in the corner does the same.

Both the mission paragraph and the feature list are drawn from the project's own README and existing header tagline ("The same news, refracted through every nation's newsroom") — not invented from scratch, so the tone matches what's already established. Exact wording can still be tuned during implementation if it reads awkwardly once laid out, but the content and structure above is final.

## Behavior

- **Trigger:** shows automatically on page load if and only if `localStorage.getItem('pp_seen_welcome')` is not set. Checked once, early in the page's startup sequence — does not wait on `AUTH`, `WINDOW`, or any scraped-data fetch, since none of that content depends on those.
- **Dismiss:** clicking the primary button or the × sets `localStorage.setItem('pp_seen_welcome', '1')` (guarded the same way other `localStorage` writes in this file already are, i.e. wrapped so a storage failure can't break the close action) and hides the modal. Once set, it never auto-shows again on this browser/device.
- **Reopen on demand:** a small "About" text link is added to the header, next to the existing tagline. Clicking it opens the same modal regardless of the `pp_seen_welcome` flag. This path never reads or writes the flag at all — it just displays the same content again; the modal itself doesn't need to know *why* it's being shown.

## Technical design

- New DOM: `#welcomemodal` / `#welcomecard`, following the exact existing pattern already used for `#authmodal` and the `#quiz` modal in this file — `position: fixed; inset: 0` dark scrim, `display: none` by default, a `.open` class toggling `display: flex`, content in a centered rounded card. This keeps the visual language consistent rather than introducing a fourth different-looking overlay.
- New JS: `openWelcome()` (adds `.open`, used both by the auto-trigger and the header link) and `closeWelcome()` (sets the localStorage flag, removes `.open`).
- Header change: one small link/span added next to `.tagline` in the `.brand` block, calling `openWelcome()`.
- No interaction with any existing modal, auth state, or data-loading logic — this is fully additive and self-contained, closer in spirit to the `#quiz` modal (a standalone, self-triggered overlay) than to `#authmodal` (which many other flows open into).

## Out of scope

- No "don't show me this again" vs "remind me later" distinction — it's just once-ever, matching the approved behavior.
- No animation/transition polish beyond whatever the existing modals already do (none, per the current codebase).
- No tracking/analytics on whether people read it, dismiss it quickly, or use the About link.

## Testing

Pure frontend change — no new Python tests, consistent with how the sign-in-nudge feature was verified. Manual verification via a live browser (Playwright) against the running dev server:
- Fresh browser storage (no `pp_seen_welcome` set): modal appears automatically on load with the correct content.
- Closing it (either the button or ×) sets the localStorage flag and hides it.
- Reloading the page afterward: modal does not reappear automatically.
- Clicking the header's "About" link reopens it, even after the flag is set.
- Content is legible and the modal doesn't block/break any other on-page interaction once closed.
