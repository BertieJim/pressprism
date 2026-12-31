"""Scheduler watchdog (proposal §6.3): the thread that notices a frozen
scrape pipeline. It must alert on a hung cycle AND on a dead scheduler
thread, respect its cooldown, re-arm after recovery, and never let email
failures kill it — it is the alarm of last resort before launch traffic."""

import datetime

import pytest

from headlines import auth, watchdog

INTERVAL = 20  # minutes → overrun limit is 1h, silent limit is 1h20m


def ts(hours_ago=0.0):
    return (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture(autouse=True)
def fresh_watchdog(monkeypatch):
    monkeypatch.setattr(watchdog, "_status",
                        {"checked": None, "stuck": None,
                         "age_hours": None, "last_alert": None})


@pytest.fixture
def sent(monkeypatch):
    box = []
    monkeypatch.setattr(auth, "send_email",
                        lambda to, subject, body: box.append((to, subject, body)))
    monkeypatch.setenv("ALERT_EMAIL", "ops@example.com")
    return box


def test_healthy_cycle_no_alert(sent):
    st = watchdog.check_once(
        {"running": True, "cycle_started": ts(0.1), "last_cycle": ts(0.5)}, INTERVAL)
    assert st["stuck"] is None and sent == []


def test_idle_between_cycles_no_alert(sent):
    st = watchdog.check_once(
        {"running": False, "cycle_started": ts(0.6), "last_cycle": ts(0.3)}, INTERVAL)
    assert st["stuck"] is None and sent == []


def test_cycle_overrun_alerts_once_per_cooldown(sent):
    hung = {"running": True, "cycle_started": ts(2), "last_cycle": ts(3)}
    st = watchdog.check_once(hung, INTERVAL)
    assert st["stuck"] == "cycle overrun" and st["age_hours"] == pytest.approx(2, abs=0.1)
    watchdog.check_once(hung, INTERVAL)           # next poll, still hung
    assert len(sent) == 1
    to, subject, body = sent[0]
    assert to == "ops@example.com" and "stuck" in subject
    assert "restart" in body


def test_realerts_after_cooldown(sent):
    hung = {"running": True, "cycle_started": ts(9), "last_cycle": ts(10)}
    watchdog.check_once(hung, INTERVAL)
    watchdog._status["last_alert"] = ts(watchdog.WATCHDOG_COOLDOWN_HOURS + 1)
    watchdog.check_once(hung, INTERVAL)
    assert len(sent) == 2


def test_dead_scheduler_thread_alerts(sent):
    st = watchdog.check_once(
        {"running": False, "cycle_started": ts(2.5), "last_cycle": ts(2)}, INTERVAL)
    assert st["stuck"] == "scheduler silent"
    assert len(sent) == 1 and "scheduler silent" in sent[0][1]


def test_recovery_rearms_the_alert(sent):
    hung = {"running": True, "cycle_started": ts(2), "last_cycle": ts(3)}
    watchdog.check_once(hung, INTERVAL)
    st = watchdog.check_once(                      # cycle finished: healthy again
        {"running": False, "cycle_started": ts(2), "last_cycle": ts(0.1)}, INTERVAL)
    assert st["stuck"] is None and st["last_alert"] is None
    watchdog.check_once(hung, INTERVAL)            # a NEW hang: alert immediately
    assert len(sent) == 2


def test_stuck_surfaced_without_alert_email(monkeypatch):
    monkeypatch.delenv("ALERT_EMAIL", raising=False)
    calls = []
    monkeypatch.setattr(auth, "send_email", lambda *a: calls.append(a))
    st = watchdog.check_once(
        {"running": True, "cycle_started": ts(2), "last_cycle": None}, INTERVAL)
    assert st["stuck"] == "cycle overrun" and calls == []


def test_email_failure_never_raises_and_retries(monkeypatch):
    monkeypatch.setenv("ALERT_EMAIL", "ops@example.com")
    attempts = []

    def boom(*a):
        attempts.append(a)
        raise RuntimeError("resend HTTP 500")

    monkeypatch.setattr(auth, "send_email", boom)
    hung = {"running": True, "cycle_started": ts(2), "last_cycle": None}
    st = watchdog.check_once(hung, INTERVAL)       # must not raise
    assert st["stuck"] == "cycle overrun" and st["last_alert"] is None
    watchdog.check_once(hung, INTERVAL)            # failed send → retried next poll
    assert len(attempts) == 2


def test_no_timestamps_yet_no_alert(sent):
    st = watchdog.check_once(
        {"running": False, "cycle_started": None, "last_cycle": None}, INTERVAL)
    assert st["stuck"] is None and sent == []
