"""Virtual-time checks for preparing a scheduled task well before sale time.

These exercise local scheduling and relogin behavior. Server-side session
lifetime is measured separately with a real, user-confirmed QR login.
"""
from datetime import datetime
import pytest

from test_login_maintenance import TARGET, make_runner, wait
from ticket_app.configuration import _resolve_schedule_time


@pytest.mark.parametrize("lead_seconds", [15 * 60, 30 * 60, 2 * 3600, 12 * 3600, 24 * 3600])
def test_early_preparation_rechecks_three_minutes_before_sale(monkeypatch, lead_seconds):
    runner = make_runner(monkeypatch, start=TARGET - lead_seconds, checks=(True,) * 100)
    wait(runner)
    assert runner.check_calls[-1] == pytest.approx(TARGET - 180, abs=0.004)
    assert runner.clock.syncs[0][0] == pytest.approx(TARGET - 60, abs=0.004)


@pytest.mark.parametrize("lead_seconds", [30 * 60, 2 * 3600, 12 * 3600])
def test_expired_early_login_is_replaced_and_contacts_rebuilt(monkeypatch, lead_seconds):
    periodic_count = len(range(1200, lead_seconds - 180, 1200))
    runner = make_runner(monkeypatch, start=TARGET - lead_seconds, checks=(True,) * periodic_count + (False,))
    wait(runner)
    assert runner.login_calls == pytest.approx([TARGET - 180], abs=0.004)
    assert len(runner.reloads) == 1
    assert runner.clock.current == pytest.approx(TARGET - 2, abs=0.004)


def test_time_only_targets_today_and_explicit_datetime_targets_next_day():
    now = datetime(2026, 11, 2, 20, 0)
    assert _resolve_schedule_time("10:00:00", now) == datetime(2026, 11, 2, 10, 0)
    assert _resolve_schedule_time("2026-11-03 10:00:00", now) == datetime(2026, 11, 3, 10, 0)
