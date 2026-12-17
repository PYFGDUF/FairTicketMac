"""Device-local coordination for managed macOS account processes.

SQLite transactions protect identity reservations and a shared request clock.
Only keyed identity digests are stored. Uncertain/successful submissions survive
process death until the user reviews the official orders and acknowledges them.
"""
from __future__ import annotations

from contextlib import contextmanager
from email.utils import parsedate_to_datetime
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import sqlite3
import time
import uuid
import unicodedata

import requests

from .configuration import AppError


HELD = {"submitting", "confirm_sent", "queued", "unknown", "success"}


class AccountCoordinator:
    def __init__(self, directory: Path, account: str) -> None:
        self.directory = directory
        self.account = str(uuid.UUID(account))
        self.run = ""
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        key_path = directory / "identity.key"
        if not key_path.exists():
            if (directory / "coordination.sqlite").exists():
                raise AppError("账号协调密钥缺失，请保留数据并恢复原 identity.key 文件")
            temporary = directory / (".key-" + uuid.uuid4().hex)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, os.urandom(32))
                os.fsync(fd)
            finally:
                os.close(fd)
            try:
                os.link(temporary, key_path)
            except FileExistsError:
                pass
            finally:
                temporary.unlink()
        self.key = key_path.read_bytes()
        if len(self.key) != 32:
            raise AppError("账号协调密钥需要恢复，请保留原数据目录并检查文件")
        with self.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS runs (account TEXT PRIMARY KEY, run TEXT, pid INTEGER, identity TEXT, people TEXT, state TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS pacing (id INTEGER PRIMARY KEY, next REAL)")
            db.execute("INSERT OR IGNORE INTO pacing VALUES (1, 0)")
            db.execute("CREATE TABLE IF NOT EXISTS waiters (id INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT, pid INTEGER, priority INTEGER)")

    @contextmanager
    def transaction(self):
        # Separate connections support the station-refresh worker as well.
        db = sqlite3.connect(self.directory / "coordination.sqlite", timeout=10)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def digest(self, namespace: str, value: str) -> str:
        return hmac.new(self.key, (namespace + "\0" + value).encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _recover(db) -> None:
        for account, pid, state in db.execute("SELECT account, pid, state FROM runs").fetchall():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                if state in HELD:
                    if state != "success":
                        db.execute("UPDATE runs SET state='unknown' WHERE account=?", (account,))
                else:
                    db.execute("DELETE FROM runs WHERE account=?", (account,))
            except PermissionError:
                pass

    def status(self) -> str:
        with self.transaction() as db:
            self._recover(db)
            row = db.execute("SELECT state FROM runs WHERE account=?", (self.account,)).fetchone()
        return row[0] if row else "safe"

    def begin(self) -> None:
        with self.transaction() as db:
            self._recover(db)
            if db.execute("SELECT 1 FROM runs WHERE account=?", (self.account,)).fetchone():
                raise AppError("此账号存在活动任务或待核对订单，请先完成订单核对")
            if db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] >= 2:
                raise AppError("已有两个账号占用运行名额，请先结束任务或核对订单")
            self.run = uuid.uuid4().hex
            db.execute("INSERT INTO runs VALUES (?, ?, ?, '', '[]', 'running')", (self.account, self.run, os.getpid()))

    def claim(self, identity: str, passengers: list[dict]) -> None:
        if not identity or identity == "Success":
            raise AppError("请重新扫码确认账号身份后开始任务")
        people = set()
        for passenger in passengers:
            number = "".join(unicodedata.normalize("NFKC", str(passenger.get("passenger_id_no") or "")).upper().split())
            kind = str(passenger.get("passenger_id_type_code") or "").strip()
            if not number or not kind or any(c in number for c in "*•●"):
                raise AppError("乘车人证件信息需要完整核对，请在 12306 核对后重试")
            people.add(self.digest("passenger", kind + ":" + number))
        identity_hash = self.digest("account", identity)
        with self.transaction() as db:
            for account, other_identity, other_people in db.execute("SELECT account, identity, people FROM runs"):
                if account == self.account:
                    continue
                if other_identity == identity_hash:
                    raise AppError("该登录身份已由另一个账号档案使用，请切换到对应档案")
                if people.intersection(json.loads(other_people)):
                    raise AppError("乘车人与另一个账号的活动任务或待核对订单重叠，请调整乘车人")
            changed = db.execute("UPDATE runs SET identity=?, people=? WHERE account=? AND run=?",
                                 (identity_hash, json.dumps(sorted(people)), self.account, self.run)).rowcount
            if changed != 1:
                raise AppError("任务协调记录已变化，请重新连接账号")

    def disposition(self, state: str) -> None:
        with self.transaction() as db:
            changed = db.execute("UPDATE runs SET state=? WHERE account=? AND run=?", (state, self.account, self.run)).rowcount
            if changed != 1:
                raise AppError("任务协调记录已变化，请先核对订单")

    def finish(self) -> str:
        state = self.status()
        if state not in HELD:
            with self.transaction() as db:
                db.execute("DELETE FROM runs WHERE account=? AND run=?", (self.account, self.run))
            return "safe"
        return state

    def acknowledge(self) -> None:
        with self.transaction() as db:
            row = db.execute("SELECT pid, state FROM runs WHERE account=?", (self.account,)).fetchone()
            if row and row[0] != os.getpid():
                try:
                    os.kill(row[0], 0)
                except ProcessLookupError:
                    pass
                else:
                    raise AppError("请先结束该账号的另一个引擎进程，再核对订单")
            db.execute("DELETE FROM runs WHERE account=?", (self.account,))

    def pace(self, token=None, *, priority: int = 1) -> None:
        nonce = uuid.uuid4().hex
        if token is not None:
            token.checkpoint()
        with self.transaction() as db:
            for pid, in db.execute("SELECT DISTINCT pid FROM waiters").fetchall():
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    db.execute("DELETE FROM waiters WHERE pid=?", (pid,))
                except PermissionError:
                    pass
            db.execute("INSERT INTO waiters (nonce, pid, priority) VALUES (?, ?, ?)",
                       (nonce, os.getpid(), priority))
        try:
            while True:
                if token is not None:
                    token.checkpoint()
                with self.transaction() as db:
                    now = time.time()
                    next_at = db.execute("SELECT next FROM pacing WHERE id=1").fetchone()[0]
                    first = db.execute("SELECT nonce FROM waiters ORDER BY priority, id LIMIT 1").fetchone()
                    if first and first[0] == nonce and next_at <= now:
                        db.execute("UPDATE pacing SET next=? WHERE id=1", (now + 0.6,))
                        db.execute("DELETE FROM waiters WHERE nonce=?", (nonce,))
                        return
                time.sleep(0.05)
        finally:
            with self.transaction() as db:
                db.execute("DELETE FROM waiters WHERE nonce=?", (nonce,))

    def cooldown(self, seconds: float) -> None:
        with self.transaction() as db:
            db.execute("UPDATE pacing SET next=MAX(next, ?) WHERE id=1", (time.time() + seconds,))


class CoordinatedSession(requests.Session):
    def __init__(self, coordinator: AccountCoordinator) -> None:
        super().__init__()
        self.coordinator = coordinator
        self.cancel_token = None
        self.account_identity = ""

    def send(self, request, **kwargs):
        # Preserve capacity for a submitted order's result before fresh queries.
        priority = 0 if "/queryOrderWaitTime" in request.url else 1
        self.coordinator.pace(self.cancel_token, priority=priority)
        hook = getattr(self, "_experiment_send_ready", None)
        if hook is not None:
            hook()
        response = super().send(request, **kwargs)
        if response.status_code in {429, 503}:
            try:
                delay = max(30.0, float(response.headers.get("Retry-After", "30")))
            except ValueError:
                try:
                    delay = max(30.0, parsedate_to_datetime(response.headers["Retry-After"]).timestamp() - time.time())
                except (ValueError, KeyError, TypeError, OverflowError):
                    delay = 30.0
            self.coordinator.cooldown(delay if math.isfinite(delay) else 30.0)
        return response
