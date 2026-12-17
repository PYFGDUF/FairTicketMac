"""Offline coverage for the 2026 train-number transition (dual-rule era)."""

from datetime import datetime
from types import SimpleNamespace

import pytest
import requests

from ticket_app.cart import CartItem
from ticket_app.client import RailwayClient
from ticket_app.configuration import AppConfig
from ticket_app.helpers import _resolve_submit_seat_code
from ticket_app.runner import TicketRunner
from ticket_app.runtime import CancellationToken


STATIONS = {"北京南": "VNP", "上海虹桥": "AOH"}
PAIR = ("VNP", "AOH")


@pytest.fixture(autouse=True)
def reject_network(monkeypatch):
    monkeypatch.setattr(requests.Session, "request", lambda *_a, **_k: pytest.fail("Unexpected network request"))


def item(train, seat="硬卧"):
    return CartItem("北京南", "上海虹桥", "specific" if train else "all", train, seat)


def row(train, *, seat_codes="1431", stocks=None):
    fields = [""] * 36
    fields[0:4] = ["test-secret", "预订", "test-no-" + train, train]
    fields[6:14] = [*PAIR, "05:19", "14:12", "08:53", "Y", "left", "20261126"]
    fields[30], fields[31], fields[35] = "有", "有", seat_codes
    for key, stock in (stocks or {}).items():
        fields[{"edz": 30, "yw": 28, "yz": 29, "wz": 26}[key]] = stock
    return "|".join(fields)


def real_59_column_row():
    """A sanitised full-width row: only layout and seat codes matter here."""

    fields = [""] * 59
    fields[0:4] = ["test-secret", "预订", "test-no", "V599"]
    fields[4], fields[5], fields[6], fields[7] = "VNP", "AOH", "VNP", "AOH"
    fields[8:14] = ["05:19", "14:12", "08:53", "Y", "left", "20261126"]
    fields[26], fields[28], fields[29], fields[35] = "无", "有", "有", "1431"
    return "|".join(fields)


class Clock:
    def now(self):
        return datetime(2030, 1, 2, 7)

    def sync(self, *_args):
        return True


class Token(CancellationToken):
    def wait(self, seconds):
        self.checkpoint()


class Session:
    def __init__(self, responses):
        self.headers = {}
        self.responses = responses
        self.calls = []

    def get(self, url, *, params, timeout):
        endpoint = url.rsplit("/", 1)[-1]
        self.calls.append(endpoint)
        outcome = self.responses(len(self.calls)) if callable(self.responses) else self.responses
        if isinstance(outcome, Exception):
            raise outcome
        payload = outcome if isinstance(outcome, dict) else {
            "status": True,
            "data": {"result": outcome, "map": {code: name for name, code in STATIONS.items()}},
        }
        return SimpleNamespace(json=lambda: payload, status_code=200)


def make_runner(monkeypatch, cart, responses, train_date="2026-11-26"):
    clock = Clock()
    cfg = AppConfig.from_mapping({
        "cart_items": cart, "train_date": train_date,
        "passenger_names": ["测试旅客"], "persist_session": False,
        "auto_submit": False, "query_interval_seconds": 2.0, "max_retries": 1, "perf_log": False,
    })
    session = Session(responses)
    events = []
    runner = TicketRunner(cfg, session=session, cancel_token=Token(), event_sink=events.append, clock=clock)
    runner.stations = SimpleNamespace(code=STATIONS.__getitem__, load=lambda *_args: None)
    runner.client.ensure_login = lambda: None
    runner._resolve_target_start = lambda: None
    runner._select_passengers = lambda: []
    runner._prepare_passengers_by_seat_code = lambda _passengers: {}
    runner._resolve_query_routes()
    return runner, session, events


def empty_messages(events):
    return [event.message for event in events if event.kind == "query_empty"]


def test_old_k_code_on_new_date_gets_rename_hint(monkeypatch):
    runner, _session, events = make_runner(monkeypatch, [item("K599")], [row("V599", stocks={"yw": "有"})])
    assert list(runner._round_candidates(None)) == []
    messages = empty_messages(events)
    assert len(messages) == 1 and "Z/N/V" in messages[0]


def test_new_code_matches_on_new_date(monkeypatch):
    runner, _session, events = make_runner(monkeypatch, [item("V599")], [row("V599", stocks={"yw": "有"})])
    candidates = list(runner._round_candidates(None))
    assert [candidate["train_code"] for candidate in candidates] == ["V599"]
    assert all("Z/N/V" not in message for message in empty_messages(events))


def test_existing_code_without_stock_does_not_get_rename_hint(monkeypatch):
    runner, _session, events = make_runner(monkeypatch, [item("V599")], [row("V599")])
    assert list(runner._round_candidates(None)) == []
    messages = empty_messages(events)
    assert len(messages) == 1 and "Z/N/V" not in messages[0]


def test_any_train_scope_never_hints(monkeypatch):
    runner, _session, events = make_runner(monkeypatch, [item("")], [row("V599", stocks={"yw": "有"})])
    assert [candidate["train_code"] for candidate in runner._round_candidates(None)] == ["V599"]
    assert empty_messages(events) == []


def test_old_date_still_matches_old_code(monkeypatch):
    runner, _session, _events = make_runner(
        monkeypatch, [item("K599")], [row("K599", stocks={"yw": "有"})], train_date="2026-11-24")
    assert [candidate["train_code"] for candidate in runner._round_candidates(None)] == ["K599"]


def test_new_code_on_old_date_gets_activation_hint(monkeypatch):
    runner, _session, events = make_runner(
        monkeypatch, [item("V599")], [row("K599", stocks={"yw": "有"})], train_date="2026-11-24")
    assert list(runner._round_candidates(None)) == []
    messages = empty_messages(events)
    assert len(messages) == 1 and "2026-11-25" in messages[0]


def test_hint_log_is_deduplicated_but_message_stays(monkeypatch, caplog):
    runner, _session, events = make_runner(monkeypatch, [item("K599")], [row("V599", stocks={"yw": "有"})])
    with caplog.at_level("INFO"):
        list(runner._round_candidates(None))
        list(runner._round_candidates(None))
    messages = empty_messages(events)
    assert len(messages) == 2 and all("Z/N/V" in message for message in messages)
    assert sum("未出现在查询结果" in record.message for record in caplog.records) == 1


def test_real_59_column_row_parses_with_new_code():
    parsed = RailwayClient._parse_tickets([real_59_column_row()], {code: name for name, code in STATIONS.items()})[0]
    assert parsed["station_train_code"] == "V599"
    assert parsed["seat_types"] == "1431"
    assert parsed["from_station"] == "北京南" and parsed["to_station"] == "上海虹桥"
    assert _resolve_submit_seat_code("无座", parsed) == "1"


def test_query_follows_same_host_redirect_once(monkeypatch):
    def responses(call):
        return {"status": False, "c_url": "leftTicket/queryG"} if call == 1 else [row("V599", stocks={"yw": "有"})]

    runner, session, _events = make_runner(monkeypatch, [item("V599")], responses)
    result = runner.client.query_tickets_result(*PAIR)
    assert result.success and result.tickets
    assert session.calls == ["query", "queryG"]


def test_query_ignores_unsafe_redirect(monkeypatch):
    runner, session, _events = make_runner(
        monkeypatch, [item("V599")], {"status": False, "c_url": "https://evil.example/leftTicket/queryG"})
    assert not runner.client.query_tickets_result(*PAIR).success
    assert session.calls == ["query", "queryA", "queryZ"]


def test_query_attempt_limit_caps_redirects(monkeypatch):
    chain = {1: "A1", 2: "B2", 3: "C3"}

    def responses(call):
        return {"status": False, "c_url": f"leftTicket/{chain[call]}"} if call in chain else {"status": False}

    runner, session, _events = make_runner(monkeypatch, [item("V599")], responses)
    assert not runner.client.query_tickets_result(*PAIR).success
    assert session.calls == ["query", "A1", "B2", "C3"]


@pytest.mark.parametrize(("payload", "expected"), [
    ({"c_url": "leftTicket/queryG"}, "queryG"),
    ({"c_url": " leftTicket/queryG "}, "queryG"),
    ({"c_url": "leftTicket/../../x"}, None),
    ({"c_url": "https://kyfw.12306.cn/otn/leftTicket/queryG"}, None),
    ({"c_url": "leftTicket/query-g"}, None),
    ({"c_url": 123}, None),
    ({}, None),
    ([], None),
])
def test_redirect_endpoint_only_accepts_bare_relative_path(payload, expected):
    assert RailwayClient._redirect_query_endpoint(payload) == expected
