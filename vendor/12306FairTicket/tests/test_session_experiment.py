"""Virtual-time experiment and protocol tests; no real authentication requests."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from ticket_app.account_coordination import CoordinatedSession
from ticket_app.configuration import AppError
from ticket_app.runtime import RunCancelled
from ticket_app.session_experiment import ExperimentSession, SessionExperiment, recover_latest


class Clock:
    now = 0.0
    def monotonic(self): return self.now
    def wall(self): return 1800000000 + self.now


class Token:
    def __init__(self, clock): self.clock, self.cancelled = clock, False
    def checkpoint(self):
        if self.cancelled: raise RunCancelled('synthetic stop')
    def wait(self, seconds):
        self.checkpoint()
        self.clock.now += seconds


@pytest.fixture
def experiment(tmp_path, monkeypatch):
    monkeypatch.setattr('ticket_app.session_experiment.os.fsync', lambda fd: None)
    clock = Clock()
    result = SessionExperiment(tmp_path, lambda value: None, monotonic=clock.monotonic, wall=clock.wall)
    return result, clock, Token(clock)


def samples(exp):
    return [json.loads(line) for line in (exp.directory/'samples.jsonl').read_text().splitlines()]


def test_minute_schedule_expiry_and_report(experiment):
    exp, clock, token = experiment
    exp.authenticated()
    values = iter([True, True, False])
    exp.observe(lambda _: next(values), token)
    assert exp.summary['state'] == 'expired'
    assert exp.summary['expiry_window_seconds'] == 60
    assert [s['login_age_seconds'] for s in samples(exp)] == [0, 60, 120]
    assert Path(exp.summary['report_path']).is_file()
    assert '首次明确失效' in Path(exp.summary['report_path']).read_text()


def test_24_hour_limit_in_virtual_time(experiment):
    exp, clock, token = experiment
    exp.observe(lambda _: True, token)
    assert exp.summary['state'] == 'completed'
    assert exp.summary['elapsed_seconds'] == 86400
    assert len(samples(exp)) == 1441


def test_failures_are_separate_and_three_failures_interrupt(experiment):
    exp, clock, token = experiment
    calls = 0
    def check(_):
        nonlocal calls
        calls += 1
        if calls == 1: return True
        raise requests.Timeout('SECRET-COOKIE-DO-NOT-RECORD')
    exp.observe(check, token)
    assert exp.summary['reason'] == 'three_failed_checks'
    assert [s['result'] for s in samples(exp)] == ['valid', 'failed', 'failed', 'failed']
    assert all('SECRET' not in p.read_text() for p in exp.directory.iterdir())


@pytest.mark.parametrize('value', [False, 'failure'])
def test_unconfirmed_baseline_is_interrupted(experiment, value):
    exp, clock, token = experiment
    def check(_):
        if value == 'failure': raise AppError('synthetic')
        return value
    exp.observe(check, token)
    assert exp.summary['state'] == 'interrupted'
    assert 't0_at' not in exp.summary


def test_suspension_or_long_gap_ends_before_next_network_call(experiment):
    exp, clock, token = experiment
    original_wait = token.wait
    token.wait = lambda seconds: original_wait(seconds + 120)
    checker = Mock(return_value=True)
    exp.observe(checker, token)
    assert checker.call_count == 1
    assert exp.summary['reason'] == 'sampling_gap_or_clock_change'


def test_skip_missed_slot_without_catchup(experiment):
    exp, clock, token = experiment
    calls = 0
    def check(_):
        nonlocal calls
        calls += 1
        if calls == 2: clock.now += 70
        return True
    exp.observe(check, token)
    assert exp.summary['reason'] == 'sampling_gap_or_clock_change'
    assert len(samples(exp)) == 2


def test_stop_writes_report(experiment):
    exp, clock, token = experiment
    def check(_):
        token.cancelled = True
        return True
    exp.observe(check, token)
    assert exp.summary['reason'] == 'manual_stop'
    assert Path(exp.summary['report_path']).exists()


def test_restart_recovers_interrupted_run(tmp_path):
    exp = SessionExperiment(tmp_path, lambda _: None)
    recovered = recover_latest(tmp_path)
    assert recovered['state'] == 'interrupted'
    assert recovered['reason'] == 'engine_restarted'
    assert recovered['run_id'] == exp.summary['run_id']
    assert Path(recovered['report_path']).exists()


@pytest.mark.parametrize('url,method', [
    ('https://example.invalid/otn/login/checkUser', 'POST'),
    ('https://kyfw.12306.cn/otn/confirmPassenger/confirmSingleForQueue', 'POST'),
    ('https://kyfw.12306.cn/otn/login/checkUser', 'GET'),
    ('https://kyfw.12306.cn/otn/login/checkUser?token=secret', 'POST'),
])
def test_observation_rejects_unapproved_requests_before_transport(url, method, monkeypatch):
    transport = Mock()
    monkeypatch.setattr(CoordinatedSession, 'send', transport)
    with ExperimentSession(Mock()) as session:
        session.observing = True
        with pytest.raises(AppError):
            session.send(requests.Request(method, url).prepare())
    transport.assert_not_called()


def test_redirects_disabled_for_allowed_probe(monkeypatch):
    transport = Mock(return_value=SimpleNamespace(status_code=200))
    monkeypatch.setattr(CoordinatedSession, 'send', transport)
    with ExperimentSession(Mock()) as session:
        session.observing = True
        session.send(requests.Request('POST', 'https://kyfw.12306.cn/otn/login/checkUser').prepare())
    assert transport.call_args.kwargs['allow_redirects'] is False


def test_opt_in_required_and_active_experiment_blocks_business(tmp_path, monkeypatch):
    from ticket_app.sidecar import Sidecar
    monkeypatch.delenv('FAIRTICKET_SESSION_EXPERIMENT', raising=False)
    bridge = Sidecar(Mock())
    try:
        bridge.handle({'id': 1, 'cmd': 'session_experiment_start'})
        assert bridge._writer.send.call_args.kwargs['error_type'] == 'UnsupportedCapability'
        bridge._experiment = SimpleNamespace(active=True, stop_reason='')
        for command in ['start', 'prepare_login', 'order_session', 'reset_session', 'refresh_qr', 'update_stations']:
            bridge.handle({'id': 2, 'cmd': command})
            assert bridge._writer.send.call_args.kwargs['error_type'] == 'BusyError'
    finally:
        bridge._experiment = None
        bridge.close()


def test_sidecar_start_isolation_and_final_report(tmp_path, monkeypatch):
    import threading
    import uuid
    from ticket_app import sidecar
    from ticket_app.client import RailwayClient
    monkeypatch.setenv('FAIRTICKET_SESSION_EXPERIMENT', '1')
    monkeypatch.setenv('FAIRTICKET_COORDINATOR_DIR', str(tmp_path / 'coordination'))
    monkeypatch.setenv('FAIRTICKET_ACCOUNT_ID', str(uuid.uuid4()))
    monkeypatch.setattr(sidecar, 'LOCAL_DATA_DIR', tmp_path / 'account')
    monkeypatch.setattr(SessionExperiment, 'interval', 0.01)
    monkeypatch.setattr(SessionExperiment, 'duration', 1)
    ready, release = threading.Event(), threading.Event()
    def login(client, **kwargs):
        client.session.account_identity = 'synthetic'
        ready.set()
        assert release.wait(3)
    calls = []
    def check(client, **kwargs):
        assert client.session.observing
        assert kwargs == {'allow_redirects': False, 'strict': True}
        calls.append(1)
        return len(calls) == 1
    monkeypatch.setattr(RailwayClient, 'ensure_login', login)
    monkeypatch.setattr(RailwayClient, 'check_session', check)
    bridge = sidecar.Sidecar(Mock())
    try:
        bridge.handle({'id': 1, 'cmd': 'session_experiment_start'})
        assert ready.wait(3)
        bridge.handle({'id': 2, 'cmd': 'start', 'settings': {}})
        assert bridge._writer.send.call_args.kwargs['error_type'] == 'BusyError'
        worker = bridge._thread
        release.set()
        worker.join(5)
        assert not worker.is_alive()
        assert bridge._thread is None
        assert bridge._experiment_snapshot['state'] == 'expired'
        assert bridge._coordination.status() == 'safe'
        assert Path(bridge._experiment_snapshot['report_path']).is_file()
        bridge.handle({'id': 3, 'cmd': 'session_experiment_status'})
        assert bridge._writer.send.call_args.kwargs['result']['probe_count'] == 2
    finally:
        release.set()
        bridge.close()
