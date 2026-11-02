"""Offline tests for managed account isolation and durable order boundaries."""
import multiprocessing
import os
import sqlite3
import time
import uuid
from pathlib import Path

import pytest

from ticket_app.account_coordination import AccountCoordinator
from ticket_app.configuration import AppError
from ticket_app.runtime import CancellationToken, RunCancelled
from ticket_app.runner import TicketRunner


def coordinator(tmp_path):
    return AccountCoordinator(tmp_path, str(uuid.uuid4()))


def passenger(number="SYNTHETIC-001", name="合成人员"):
    return {"passenger_id_type_code": "1", "passenger_id_no": number, "passenger_name": name}


def test_independent_people_and_safe_completion(tmp_path):
    a, b = coordinator(tmp_path), coordinator(tmp_path)
    a.begin()
    b.begin()
    a.claim("synthetic-a", [passenger()])
    b.claim("synthetic-b", [passenger("SYNTHETIC-002")])
    assert a.finish() == b.finish() == "safe"
    assert a.status() == b.status() == "safe"


@pytest.mark.parametrize("same_account", [False, True])
def test_overlap_is_rejected_atomically(tmp_path, same_account):
    a, b = coordinator(tmp_path), coordinator(tmp_path)
    a.begin()
    b.begin()
    a.claim("synthetic-a", [passenger()])
    with pytest.raises(AppError):
        b.claim("synthetic-a" if same_account else "synthetic-b",
                [passenger("SYNTHETIC-002" if same_account else "SYNTHETIC-001")])


def test_same_name_with_distinct_documents_is_allowed(tmp_path):
    a, b = coordinator(tmp_path), coordinator(tmp_path)
    a.begin()
    b.begin()
    a.claim("synthetic-a", [passenger()])
    b.claim("synthetic-b", [passenger("SYNTHETIC-002")])


def test_masked_document_fails_before_claim(tmp_path):
    a = coordinator(tmp_path)
    a.begin()
    with pytest.raises(AppError, match="证件"):
        a.claim("synthetic-a", [passenger("123****45")])


def test_uncertain_and_successful_orders_require_acknowledgment(tmp_path):
    a = coordinator(tmp_path)
    a.begin()
    a.claim("synthetic-a", [passenger()])
    a.disposition("unknown")
    assert a.finish() == "unknown"
    restored = AccountCoordinator(tmp_path, a.account)
    assert restored.status() == "unknown"
    with pytest.raises(AppError):
        restored.begin()
    restored.acknowledge()
    restored.begin()
    restored.disposition("success")
    assert restored.finish() == "success"


def test_dead_process_before_and_after_submission(tmp_path):
    a, b = coordinator(tmp_path), coordinator(tmp_path)
    a.begin()
    b.begin()
    b.disposition("submitting")
    with a.transaction() as db:
        # An invalid PID is deterministic and requires no real external process.
        db.execute("UPDATE runs SET pid=2147483647")
    assert a.status() == "safe"
    assert b.status() == "unknown"


def test_only_keyed_digests_are_persisted(tmp_path):
    a = coordinator(tmp_path)
    a.begin()
    a.claim("synthetic-account-secret", [passenger("SYNTHETIC-DOCUMENT-SECRET")])
    with a.transaction() as db:
        identity, people = db.execute("SELECT identity, people FROM runs").fetchone()
    assert len(identity) == 64
    assert "SYNTHETIC" not in identity + people
    assert os.stat(tmp_path / "identity.key").st_mode & 0o777 == 0o600


def test_missing_key_preserves_existing_order_journal(tmp_path):
    a = coordinator(tmp_path)
    a.begin()
    a.disposition("unknown")
    before = (tmp_path / "coordination.sqlite").read_bytes()
    (tmp_path / "identity.key").unlink()
    with pytest.raises(AppError, match="密钥缺失"):
        coordinator(tmp_path)
    assert (tmp_path / "coordination.sqlite").read_bytes() == before


def test_retry_after_http_date_sets_device_wide_cooldown(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime
    import requests
    from ticket_app.account_coordination import CoordinatedSession
    a = coordinator(tmp_path)
    monkeypatch.setattr(a, "pace", lambda *args, **kwargs: None)
    response = requests.Response()
    response.status_code = 429
    response.headers["Retry-After"] = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=90))
    monkeypatch.setattr(requests.Session, "send", lambda *args, **kwargs: response)
    with CoordinatedSession(a) as session:
        session.send(requests.Request("GET", "https://example.invalid/offline-test").prepare())
    with a.transaction() as db:
        assert db.execute("SELECT next FROM pacing").fetchone()[0] > time.time() + 80


def test_submission_is_persisted_before_transport_and_uncertainty_survives(tmp_path):
    a = coordinator(tmp_path)
    a.begin()
    a.claim("synthetic-a", [passenger()])
    runner = TicketRunner.__new__(TicketRunner)
    runner.coordination = a
    runner.cancel_token = CancellationToken()
    runner._order_state = "safe"
    runner.event_sink = None
    def transport(*args):
        assert a.status() == "submitting"
        raise TimeoutError("synthetic lost response")
    runner._book_ticket_inner = transport
    with pytest.raises(TimeoutError):
        runner._book_ticket({}, {})
    assert a.finish() == "unknown"


def test_explicit_failure_releases_reservation(tmp_path):
    a = coordinator(tmp_path)
    a.begin()
    runner = TicketRunner.__new__(TicketRunner)
    runner.coordination = a
    runner.cancel_token = CancellationToken()
    runner._order_state = "safe"
    runner.event_sink = None
    runner._book_ticket_inner = lambda *args: False
    assert runner._book_ticket({}, {}) is False
    assert a.finish() == "safe"


def test_pacing_shared_and_cancellation_has_no_reserved_slot(tmp_path):
    a, b = coordinator(tmp_path), coordinator(tmp_path)
    a.pace()
    start = time.monotonic()
    b.pace()
    assert time.monotonic() - start >= 0.5
    token = CancellationToken()
    token.cancel()
    with pytest.raises(RunCancelled):
        a.pace(token)


def _competing_claim(root, account, identity, barrier, release, queue):
    c = AccountCoordinator(Path(root), account)
    c.begin()
    barrier.wait(timeout=10)
    try:
        c.claim(identity, [passenger()])
        queue.put("claimed")
    except AppError:
        queue.put("blocked")
    release.wait(timeout=10)


def test_two_real_processes_have_one_winner_for_shared_passenger(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    barrier, release, queue = ctx.Barrier(2), ctx.Event(), ctx.Queue()
    processes = [ctx.Process(target=_competing_claim,
                            args=(str(tmp_path), str(uuid.uuid4()), str(i), barrier, release, queue))
                 for i in range(2)]
    try:
        for process in processes:
            process.start()
        assert sorted([queue.get(timeout=15), queue.get(timeout=15)]) == ["blocked", "claimed"]
    finally:
        release.set()
        for process in processes:
            process.join(timeout=10)
            if process.is_alive():
                process.kill()
                process.join(timeout=5)
        queue.close()
    assert all(process.exitcode == 0 for process in processes)


def test_prepare_login_is_independent_of_cart_and_clears_request_token(tmp_path, monkeypatch):
    from ticket_app import sidecar
    from ticket_app.client import RailwayClient
    monkeypatch.setenv("FAIRTICKET_COORDINATOR_DIR", str(tmp_path / "coordination"))
    monkeypatch.setenv("FAIRTICKET_ACCOUNT_ID", str(uuid.uuid4()))
    monkeypatch.setattr(sidecar, "LOG_FILE", tmp_path / "logs" / "app.log")
    def fake_login(client):
        client.session.account_identity = "synthetic-a"
    monkeypatch.setattr(RailwayClient, "ensure_login", fake_login)
    class Writer:
        frames = []
        def send(self, **frame):
            self.frames.append(frame)
    writer = Writer()
    bridge = sidecar.Sidecar(writer)
    bridge._token = CancellationToken()
    try:
        bridge._engine_thread({}, True)
        terminal = writer.frames[-1]
        assert terminal["kind"] == "exit"
        assert terminal["data"]["operation"] == "login"
        assert terminal["data"]["exit_code"] == 0, terminal
        assert bridge._session.cancel_token is None
        assert bridge._coordination.status() == "safe"
    finally:
        bridge.close()
