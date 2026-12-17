"""Low-frequency maintenance uses the existing account session exclusively."""
from types import SimpleNamespace
from unittest.mock import Mock
import threading
import pytest
from ticket_app import sidecar


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.delenv('FAIRTICKET_COORDINATOR_DIR', raising=False)
    monkeypatch.delenv('FAIRTICKET_ACCOUNT_ID', raising=False)
    b = sidecar.Sidecar(Mock())
    b._last_cfg = object()
    b._session_authenticated = True
    b._next_session_check = 0
    yield b
    b.close()


@pytest.mark.parametrize('state', ['valid', 'expired', 'failed'])
def test_check_result_and_next_due_time(bridge, monkeypatch, state):
    client = Mock()
    def check():
        bridge._relay(SimpleNamespace(kind='session_checked', data={'state': state}, message='', timestamp=0))
        if state == 'failed':
            raise RuntimeError('synthetic network failure')
        return state == 'valid'
    client.check_session.side_effect = check
    factory = Mock(return_value=client)
    monkeypatch.setattr(sidecar, 'RailwayClient', factory)
    monkeypatch.setattr(sidecar.time, 'monotonic', lambda: 100)
    bridge._check_idle_session()
    assert bridge._next_session_check == 1300
    assert bridge._session_authenticated == (state != 'expired')
    assert factory.call_args.kwargs['session'] is bridge._session
    assert bridge._session.cancel_token is None
    bridge._check_idle_session()
    client.check_session.assert_called_once()


def test_active_runner_defers_background_check(bridge, monkeypatch):
    factory = Mock()
    monkeypatch.setattr(sidecar, 'RailwayClient', factory)
    bridge._thread = object()
    bridge._check_idle_session()
    factory.assert_not_called()
    bridge._thread = None


def test_other_session_operation_defers_background_check(bridge, monkeypatch):
    factory = Mock()
    monkeypatch.setattr(sidecar, 'RailwayClient', factory)
    entered, release = threading.Event(), threading.Event()
    def owner():
        with bridge._session_lock:
            entered.set()
            release.wait(5)
    thread = threading.Thread(target=owner)
    thread.start()
    try:
        assert entered.wait(2)
        bridge._check_idle_session()
        factory.assert_not_called()
    finally:
        release.set()
        thread.join()
