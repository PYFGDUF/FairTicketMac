"""Offline research probe for the existing sidecar; uses synthetic identities.

Run with an interpreter containing the engine's dependencies. The two child
processes execute the shipping sidecar entry point. Socket connections are
blocked in all probe children. This probe exercises control-plane isolation;
login, ticket queries and booking are outside its exercised paths.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading


ENGINE = Path(__file__).resolve().parents[2] / "vendor" / "12306FairTicket"


class Channel:
    def __init__(self, env: dict[str, str]) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ticket_app.sidecar"], cwd=ENGINE, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )
        self.frames: queue.Queue = queue.Queue()
        self.errors: list[str] = []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_errors, daemon=True).start()

    def _read(self) -> None:
        try:
            for line in self.proc.stdout:
                self.frames.put(json.loads(line))
        except Exception as exc:
            self.frames.put({"probe_error": str(exc)})

    def _read_errors(self) -> None:
        for line in self.proc.stderr:
            self.errors.append(line.rstrip())

    def next(self) -> dict:
        frame = self.frames.get(timeout=15)
        assert "probe_error" not in frame, frame
        return frame

    def request(self, cmd: str, **payload) -> dict:
        # Identical IDs on the two separate pipes deliberately exercise routing.
        body = {"id": 1, "cmd": cmd, **payload}
        self.proc.stdin.write(json.dumps(body, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        frame = self.next()
        assert frame["type"] == "reply" and frame["id"] == 1, frame
        assert frame["ok"], frame
        return frame.get("result", {})

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                self.request("shutdown")
                self.proc.wait(timeout=10)
            finally:
                if self.proc.poll() is None:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            stream.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="fairticket-multi-account-") as raw:
        root = Path(raw)
        # sitecustomize is loaded by Python before the actual sidecar module.
        (root / "sitecustomize.py").write_text(
            "import os, socket\n"
            "with open(os.environ['PROBE_GUARD_LOADED'], 'a') as f:\n"
            "    f.write(str(os.getpid()) + '\\n')\n"
            "def deny(*args, **kwargs):\n"
            "    with open(os.environ['PROBE_NETWORK_ATTEMPTS'], 'a') as f:\n"
            "        f.write('connection attempted\\n')\n"
            "    raise RuntimeError('offline probe: socket connection blocked')\n"
            "socket.socket.connect = deny\n"
            "socket.socket.connect_ex = deny\n",
            encoding="utf-8",
        )
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(root), str(ENGINE)]),
                   PYTHONUNBUFFERED="1", PROBE_NETWORK_ATTEMPTS=str(root / "network.txt"),
                   PROBE_GUARD_LOADED=str(root / "guard-loaded.txt"))
        channels: list[Channel] = []
        checks: dict[str, bool] = {}
        try:
            for account in ("synthetic-a", "synthetic-b"):
                channels.append(Channel(dict(env, FAIRTICKET_DATA_DIR=str(root / account))))
            a, b = channels
            hello_a, hello_b = a.next(), b.next()
            assert hello_a["type"] == hello_b["type"] == "hello"
            assert a.proc.poll() is None and b.proc.poll() is None
            checks["two_live_sidecar_processes"] = True
            assert hello_a["data_dir"] != hello_b["data_dir"]
            assert hello_a["log_file"] != hello_b["log_file"]
            checks["independent_runtime_and_log_paths"] = True

            for channel, hello, date in ((a, hello_a, "2099-01-01"), (b, hello_b, "2099-01-02")):
                settings = dict(hello["defaults"], train_date=date,
                                passenger_names=["离线合成乘车人"])
                channel.request("save_settings", path=str(Path(hello["data_dir"]) / "settings.json"),
                                settings=settings)
            for channel, hello, date in ((a, hello_a, "2099-01-01"), (b, hello_b, "2099-01-02")):
                result = channel.request("load_settings", path=str(Path(hello["data_dir"]) / "settings.json"))
                assert result["settings"]["train_date"] == date
            checks["same_basename_settings_isolated"] = True
            a.request("reset_session")
            assert b.request("capabilities")["data_dir"] == hello_b["data_dir"]
            a.close()
            assert b.proc.poll() is None
            assert b.request("capabilities")["protocol"] == hello_b["protocol"]
            checks["a_reset_and_shutdown_preserve_b_control_channel"] = True

            # Inspect real Session objects with fake cookies in a separate child.
            source = """
from ticket_app.sidecar import Sidecar
class Writer:
    def send(self, **frame):
        assert frame.get('ok', True), frame
a, b = Sidecar(Writer()), Sidecar(Writer())
try:
    a._session.cookies.set('probe_cookie', 'synthetic-a')
    b._session.cookies.set('probe_cookie', 'synthetic-b')
    assert a._session is not b._session
    a._cmd_reset_session(1)
    assert len(a._session.cookies) == 0
    assert b._session.cookies.get('probe_cookie') == 'synthetic-b'
finally:
    a.close()
    b.close()
"""
            subprocess.run([sys.executable, "-c", source], cwd=ENGINE,
                           env=dict(env, FAIRTICKET_DATA_DIR=str(root / "cookie-check")),
                           check=True, capture_output=True, text=True, timeout=20)
            checks["real_session_objects_and_synthetic_cookie_reset_isolated"] = True
        finally:
            for channel in channels:
                channel.close()
        assert len(set((root / "guard-loaded.txt").read_text().splitlines())) == 3
        checks["network_guard_loaded_in_all_three_children"] = True
        assert not (root / "network.txt").exists(), "unexpected socket connection attempt"
        checks["zero_socket_connection_attempts"] = True
        print(json.dumps({"probe": "existing-sidecar-isolation", "checks": checks,
                          "protocol": hello_b["protocol"], "python": sys.version.split()[0],
                          "scope": "offline control plane and synthetic in-memory cookies"},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
