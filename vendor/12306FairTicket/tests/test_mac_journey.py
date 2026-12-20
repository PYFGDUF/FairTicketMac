"""Offline Mac workflow checks. All responses and credentials are synthetic."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
import requests

from test_cart_runner import PAIR_A, item, row, runner_for
from test_runner_restart_safety import booking_runner, book
from ticket_app.client import RailwayClient
from ticket_app.configuration import AppError
from ticket_app.continuity import continuity
from ticket_app.gui.validation import validate_gui_mapping


def response(payload, status=200):
    return SimpleNamespace(status_code=status, json=lambda: payload)


def test_anonymous_route_discovery_and_cache(monkeypatch):
    runner, session, _, events = runner_for(monkeypatch, [item()], {}, retries=2)
    runner.client.ensure_login = lambda: pytest.fail("anonymous task requested login")
    calls = []

    def get(url, **kwargs):
        calls.append(url.split("/")[-1])
        if calls[-1] == "init":
            return response({})
        assert kwargs["allow_redirects"] is False
        if calls[-1] == "queryZ":
            return response({"c_url": "leftTicket/queryB"}, 302)
        return response({"status": True, "data": {"result": [row()]}})

    session.get = get
    assert runner.run() == 1
    assert calls == ["init", "queryZ", "queryB", "queryB"]
    assert sum(e.kind == "candidate" for e in events) == 2


def test_foreign_target_and_throttle_stop(monkeypatch):
    runner, session, _, _ = runner_for(monkeypatch, [item()], {}, retries=10)
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return [response({}), response({"c_url": "https://example.org/queryB"}, 302),
                response({}, 429)][len(calls) - 1]

    session.get = get
    with pytest.raises(AppError, match="429"):
        runner.run()
    assert len(calls) == 3
    assert all(url.startswith("https://kyfw.12306.cn/otn/leftTicket/") for url in calls)


@pytest.mark.parametrize("stock", ["1", "候补", "预订", "0", "未知"])
def test_insufficient_or_unrecognized_stock(monkeypatch, stock):
    runner, _, _, _ = runner_for(monkeypatch, [item()], {PAIR_A: [row(stocks={"edz": stock})]})
    runner.cfg.passenger_names = ["甲", "乙"]
    assert not list(runner._round_candidates(None))


@pytest.mark.parametrize("codes,expected", [("OO", "O"), ("1", "1"), ("O1", None), ("", None)])
def test_reused_prefix_requires_real_seat_codes(monkeypatch, codes, expected):
    runner, _, _, _ = runner_for(monkeypatch, [item("K1302", "无座")],
        {PAIR_A: [row("K1302", seat_codes=codes, stocks={"wz": "有"})]})
    assert [c["seat_type"] for c in runner._round_candidates(None)] == ([expected] if expected else [])


def test_warmup_ticket_is_never_submitted(monkeypatch):
    runner, _, clock, _ = runner_for(monkeypatch, [item()], {PAIR_A: [row()]}, auto_submit=True)
    runner._resolve_target_start = lambda: clock.now() + timedelta(seconds=1)
    runner._wait_for_query_start = lambda _: None
    runner._book_ticket = lambda *_: pytest.fail("warmup order")
    assert runner.run() == 1


def test_departure_during_preparation_blocks_confirmation():
    runner = booking_runner()
    def delay(stage):
        if stage == "count":
            runner.clock.current += timedelta(hours=1)
    runner.client.hook = delay
    with pytest.raises(AppError, match="已发车"):
        book(runner)
    assert "confirm" not in runner.client.calls
    assert runner.safe_to_restart


def test_invalid_window_highlights_stop_field():
    result = validate_gui_mapping({"start_at": "12:00:00", "stop_at": "11:59:59"}, [])
    assert "stop_at" in result


def client_with(replies):
    calls = []
    session = requests.Session()
    session.cookies.set("uamtk", "fixture", domain="kyfw.12306.cn", path="/passport")
    def post(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        calls.append(url.split("/")[-1])
        return response(replies.pop(0))
    session.post = post
    client = RailwayClient(SimpleNamespace(persist_session=False, request_timeout_seconds=1), session=session)
    client.cancel_token.wait = lambda _: None
    return client, calls


VALID = {"data": {"flag": True}}
EXPIRED = {"data": {"flag": False}}
OK = {"result_code": 0}
GRANT = {**OK, "newapptk": "synthetic"}


def test_qr_exchange_needs_verified_session():
    client, calls = client_with([GRANT, OK, EXPIRED, EXPIRED, EXPIRED])
    assert not client._complete_login()[0]
    assert calls == ["uamtk", "uamauthclient"] + ["checkUser"] * 3


def test_sso_is_scoped_to_previous_verified_session():
    client, calls = client_with([EXPIRED, VALID, EXPIRED, OK, GRANT, OK, VALID])
    assert not client.check_session()
    assert calls == ["checkUser"]
    assert client.check_session()
    assert client.check_session()
    assert calls[-4:] == ["uamtk-static", "uamtk", "uamauthclient", "checkUser"]
    assert client.verification_details["recovery"] == "recovered"


def test_uncertain_exchange_only_rechecks():
    client, calls = client_with([VALID, EXPIRED, OK, GRANT, {}, EXPIRED])
    assert client.check_session()
    with pytest.raises(AppError):
        client.check_session()
    assert continuity(client.session).pending
    assert not client.check_session()
    assert calls.count("uamtk") == 1
