"""Scheduler watchdog: notices when the scrape pipeline freezes and alerts.

The 2026-07-11/12 incidents (Scrapling's solve_cloudflare deadlocking inside
a cycle) hung the scheduler thread for ~20h — and check_relay_health rides
that same thread, so the existing alerting died with it. This watchdog runs
on its OWN daemon thread and only reads the shared scheduler-state dict, so
it keeps working no matter what the cycle is stuck on.

Two failure shapes, one alert path:
- cycle overrun: a cycle has been running longer than WATCHDOG_FACTOR x the
  scrape interval (a healthy cycle finishes well inside one interval);
- scheduler silent: no cycle is running and the last one ended more than
  (WATCHDOG_FACTOR + 1) intervals ago — the loop thread itself died.

Alert state is kept in memory on purpose: a process restart is also what
clears a hang, and the watchdog must never touch SQLite (a wedged cycle
could in principle hold the write lock, and the watchdog must not block
behind the thing it is watching).
"""

import datetime
import os
import time

WATCHDOG_FACTOR = float(os.environ.get("WATCHDOG_FACTOR", "3"))
WATCHDOG_POLL_SEC = float(os.environ.get("WATCHDOG_POLL_SEC", "60"))
# Re-alert cadence while a hang persists. Shorter than the relay's 24h:
# a frozen pipeline is the drop-everything failure mode.
WATCHDOG_COOLDOWN_HOURS = float(os.environ.get("WATCHDOG_COOLDOWN_HOURS", "6"))

# Last check_once verdict, surfaced under scheduler.watchdog in /api/stats so
# the external freshness probe (proposal §6.4) gets a second signal for free.
_status = {"checked": None, "stuck": None, "age_hours": None, "last_alert": None}


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _hours_since(ts: str) -> float:
    t = datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")
    return (_now() - t.replace(tzinfo=datetime.timezone.utc)).total_seconds() / 3600


def status() -> dict:
    return dict(_status)


def _diagnose(state: dict, interval_min: float):
    """Return (kind, age_hours) when the scheduler looks stuck, else None."""
    limit_h = WATCHDOG_FACTOR * interval_min / 60
    if state.get("running") and state.get("cycle_started"):
        age_h = _hours_since(state["cycle_started"])
        if age_h > limit_h:
            return "cycle overrun", age_h
    elif not state.get("running") and state.get("last_cycle"):
        # Between cycles the loop sleeps exactly one interval, so anything
        # past limit + one interval means the loop thread is gone.
        age_h = _hours_since(state["last_cycle"])
        if age_h > limit_h + interval_min / 60:
            return "scheduler silent", age_h
    return None


def check_once(state: dict, interval_min: float) -> dict:
    stuck = _diagnose(state, interval_min)
    _status["checked"] = _now().strftime("%Y-%m-%dT%H:%M:%SZ")
    if not stuck:
        if _status["stuck"]:
            print(f"[watchdog] recovered: scheduler healthy again "
                  f"(was: {_status['stuck']})", flush=True)
        _status["stuck"] = None
        _status["age_hours"] = None
        _status["last_alert"] = None  # next hang is a new episode: alert at once
        return status()

    kind, age_h = stuck
    _status["stuck"] = kind
    _status["age_hours"] = round(age_h, 1)
    print(f"[watchdog] {kind}: {age_h:.1f}h since "
          f"{'cycle start' if kind == 'cycle overrun' else 'last completed cycle'} "
          f"(limit ~{WATCHDOG_FACTOR:.0f}x the {interval_min:.0f}min interval) — "
          f"headline collection is FROZEN; restart the server process", flush=True)

    alert_to = os.environ.get("ALERT_EMAIL", "").strip()
    if not alert_to:
        return status()
    if _status["last_alert"] and _hours_since(_status["last_alert"]) < WATCHDOG_COOLDOWN_HOURS:
        return status()
    from . import auth
    try:
        auth.send_email(
            alert_to,
            f"Press Prism: scrape pipeline stuck for {age_h:.1f}h ({kind})",
            f"The scrape scheduler looks frozen: {kind}.\n\n"
            f"  cycle started : {state.get('cycle_started')}\n"
            f"  last completed: {state.get('last_cycle')}\n"
            f"  stuck for     : {age_h:.1f}h (interval is {interval_min:.0f} min, "
            f"alert threshold ~{WATCHDOG_FACTOR:.0f}x that)\n\n"
            f"The site keeps serving, but every headline/tone/map view is aging "
            f"until the process is restarted.\n\n"
            f"Likely cause: the stealth-browser Cloudflare-solve path deadlocking "
            f"mid-fetch (scraper.py solve_cloudflare — the 2026-07-11/12 triple "
            f"hang). Fix: restart the server process — prod: "
            f"`docker compose restart` on the box; local :8400: "
            f"`./scripts/dev.sh restart-main` (skip its idle check, the scheduler "
            f"is stuck, not busy).\n\n"
            f"Next alert in {WATCHDOG_COOLDOWN_HOURS:.0f}h at the earliest if "
            f"still stuck.")
        _status["last_alert"] = _now().strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"[watchdog] alert emailed to {alert_to} ({kind}, {age_h:.1f}h)",
              flush=True)
    except Exception as e:  # noqa: BLE001 — alerting must never kill the watchdog
        print(f"[watchdog] alert email failed: {e}", flush=True)
    return status()


def watchdog_loop(state: dict, interval_min: float):
    while True:
        time.sleep(WATCHDOG_POLL_SEC)
        try:
            check_once(state, interval_min)
        except Exception as e:  # noqa: BLE001 — keep the watchdog alive
            print(f"[watchdog] check failed: {e}", flush=True)
