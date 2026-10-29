"""Order login handoff uses mocked HTTP and never submits tickets."""
from unittest.mock import Mock
import pytest
from ticket_app.sidecar import Sidecar

class Capture:
    def __init__(self):
        self.frames = []
    def send(self, **frame):
        self.frames.append(frame)

def bridge(payload=None, error=None):
    sidecar = Sidecar.__new__(Sidecar)
    sidecar._thread = None
    sidecar._writer = Capture()
    sidecar._session = Mock()
    if error:
        sidecar._session.post.side_effect = error
    else:
        sidecar._session.post.return_value.json.return_value = payload
    return sidecar

def test_order_session_success_is_only_a_reply(caplog):
    sidecar = bridge({"result_code": 0, "newapptk": "PRIVATE-TEST-TICKET"})
    assert sidecar.handle({"id": 7, "cmd": "order_session"})
    assert sidecar._writer.frames == [{"type": "reply", "id": 7, "ok": True,
                                       "result": {"ticket": "PRIVATE-TEST-TICKET"}}]
    assert "PRIVATE-TEST-TICKET" not in caplog.text
    sidecar._session.post.assert_called_once_with(
        "https://kyfw.12306.cn/passport/web/auth/uamtk", data={"appid": "otn"}, timeout=10)

def test_order_session_rejects_running_before_http():
    sidecar = bridge()
    sidecar._thread = object()
    sidecar.handle({"id": 8, "cmd": "order_session"})
    sidecar._session.post.assert_not_called()
    assert sidecar._writer.frames[0]["error_type"] == "TaskRunning"

@pytest.mark.parametrize("payload", [
    {"result_code": 1, "result_message": "PRIVATE-REMOTE-PAYLOAD"},
    {"result_code": 0}, {"result_code": 0, "newapptk": 123},
])
def test_order_session_expiry_is_redacted(payload, caplog):
    sidecar = bridge(payload)
    sidecar.handle({"id": 9, "cmd": "order_session"})
    assert sidecar._writer.frames[0]["error_type"] == "LoginRequired"
    assert "PRIVATE" not in str(sidecar._writer.frames) + caplog.text

def test_order_session_exception_is_redacted(caplog):
    sidecar = bridge(error=RuntimeError("tk=PRIVATE-TEST-TICKET"))
    sidecar.handle({"id": 10, "cmd": "order_session"})
    assert sidecar._writer.frames[0]["error_type"] == "OrderSessionError"
    assert "PRIVATE" not in str(sidecar._writer.frames) + caplog.text
