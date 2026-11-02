"""Exercise two source/frozen managed sidecars using local-only commands."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import uuid


class Channel:
    def __init__(self, command, env, cwd):
        self.process = subprocess.Popen(command, env=env, cwd=cwd, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="utf-8", bufsize=1)
        self.frames = queue.Queue()
        self.errors = []
        threading.Thread(target=self.pump, daemon=True).start()
        threading.Thread(target=self.pump_errors, daemon=True).start()

    def pump(self):
        for line in self.process.stdout:
            try:
                self.frames.put(json.loads(line))
            except ValueError:
                self.frames.put({"invalid_frame": True})

    def pump_errors(self):
        self.errors.extend(self.process.stderr.readlines())

    def request(self, command, **payload):
        self.process.stdin.write(json.dumps({"id": 1, "cmd": command, **payload}) + "\n")
        self.process.stdin.flush()
        frame = self.frames.get(timeout=20)
        assert frame["type"] == "reply" and frame["id"] == 1 and frame["ok"], frame
        return frame.get("result", {})

    def close(self):
        if self.process.poll() is None:
            try:
                self.request("shutdown")
                self.process.wait(timeout=20)
            finally:
                if self.process.poll() is None:
                    self.process.kill()
                    self.process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    command = [str(args.engine.resolve())] if args.engine else [sys.executable, "-m", "ticket_app.sidecar"]
    with tempfile.TemporaryDirectory(prefix="fairticket-managed-engine-") as temporary:
        directory = Path(temporary)
        channels = []
        hello = []
        try:
            for _ in range(2):
                identity = str(uuid.uuid4())
                env = dict(os.environ, FAIRTICKET_ACCOUNT_ID=identity,
                           FAIRTICKET_COORDINATOR_DIR=str(directory / "coordination"),
                           FAIRTICKET_DATA_DIR=str(directory / identity))
                channel = Channel(command, env, root / "vendor/12306FairTicket")
                channels.append(channel)
            for channel in channels:
                frame = channel.frames.get(timeout=30)
                assert frame["type"] == "hello" and frame["multi_account"] is True, frame
                assert frame["coordination_state"] == "safe"
                hello.append(frame)
            assert all(channel.process.poll() is None for channel in channels)
            assert hello[0]["data_dir"] != hello[1]["data_dir"]
            assert hello[0]["log_file"] != hello[1]["log_file"]
            for channel in channels:
                channel.request("reset_session")
                channel.request("acknowledge_orders")
            channels[0].close()
            assert channels[1].request("capabilities")["multi_account"] is True
            key = directory / "coordination/identity.key"
            assert key.stat().st_mode & 0o777 == 0o600
            result = {"passed": True, "mode": "frozen" if args.engine else "source",
                      "two_concurrent_managed_processes": True, "independent_data_and_logs": True,
                      "independent_shutdown": True, "private_shared_identity_key": True,
                      "commands": ["capabilities", "reset_session", "acknowledge_orders", "shutdown"]}
            if args.engine:
                result["engine_sha256"] = hashlib.sha256(args.engine.read_bytes()).hexdigest()
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            for channel in channels:
                channel.close()


if __name__ == "__main__":
    main()
