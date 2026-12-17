"""Opt-in, local-only login retention experiment. No credentials in reports."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid

from .account_coordination import CoordinatedSession
from .configuration import AppError
from .runtime import RunCancelled

ACTIVE = {"waiting_login", "observing"}


class ExperimentSession(CoordinatedSession):
    observing = False

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._experiment_send_ready = self._sent

    def _sent(self):
        if self.observing:
            self.wire_started_at = time.time()

    http_status = None
    wire_started_at = None

    def send(self, request, **kwargs):
        if self.observing:
            url = urlsplit(request.url)
            if (request.method != "POST" or url.scheme != "https" or url.netloc != "kyfw.12306.cn"
                    or url.path != "/otn/login/checkUser" or url.query or url.fragment):
                raise AppError("实验观察阶段只接受登录状态核验")
            kwargs["allow_redirects"] = False
        response = super().send(request, **kwargs)
        self.http_status = response.status_code
        return response


class ProbeToken:
    """Bound queue waiting as well as the request's normal network timeout."""
    def __init__(self, token, monotonic):
        self.token = token
        self.monotonic = monotonic
        self.deadline = monotonic() + 20

    def checkpoint(self):
        self.token.checkpoint()
        if self.monotonic() > self.deadline:
            raise AppError("实验采样超时")


def _atomic_json(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    os.chmod(path, 0o600)


class SessionExperiment:
    interval = 60
    duration = 86400

    def __init__(self, root: Path, emit, *, monotonic=time.monotonic, wall=time.time):
        self.monotonic, self.wall, self.emit = monotonic, wall, emit
        self.directory = root / str(uuid.uuid4())
        self.directory.mkdir(parents=True, mode=0o700)
        self.summary = dict(run_id=self.directory.name, state="waiting_login", probe_count=0,
                            schema_version=1, build_id=os.environ.get("FAIRTICKET_EXPERIMENT_BUILD_ID", "development"),
                            elapsed_seconds=0.0, interval_seconds=self.interval,
                            duration_seconds=self.duration, mode="minute_active_check",
                            created_at=wall(), owner_pid=os.getpid(),
                            report_path=str(self.directory / "report.md"))
        self.stop_reason = "manual_stop"
        self.last_probe_start = None
        self.last_probe_wall = None
        self.t0 = None
        self._save()

    @property
    def active(self):
        return self.summary["state"] in ACTIVE

    def _save(self):
        _atomic_json(self.directory / "summary.json", self.summary)
        self.emit(dict(self.summary))

    def authenticated(self):
        self.summary["authenticated_at"] = self.wall()
        self._save()

    def finish(self, state, reason):
        self.summary.update(state=state, reason=reason, finished_at=self.wall())
        if self.t0 is not None:
            self.summary["elapsed_seconds"] = self.monotonic() - self.t0
        self.summary.pop("next_probe_at", None)
        self._report()
        self._save()

    def _report(self):
        def stamp(value):
            return datetime.fromtimestamp(value, timezone.utc).astimezone().isoformat() if value is not None else "—"
        s = self.summary
        lines = ["# 登录态分钟级实验报告", "", f"实验编号：{s['run_id']}",
                 "条件：每 60 秒主动核验一次现有会话，最长 24 小时。", "",
                 f"构建标识：{s['build_id']}",
                 f"状态：{s['state']}；原因：{s.get('reason', '—')}",
                 f"扫码认证完成：{stamp(s.get('authenticated_at'))}",
                 f"T0：{stamp(s.get('t0_at'))}", f"已完成采样：{s['probe_count']}",
                 f"观察时长：{s['elapsed_seconds']:.1f} 秒", ""]
        if s["state"] == "expired":
            lines += [f"最后有效：{stamp(s.get('last_valid_at'))}",
                      f"首次明确失效：{stamp(s.get('first_expired_at'))}",
                      f"失效观察窗口宽度：{s.get('expiry_window_seconds', 0):.1f} 秒。"]
        elif s["state"] == "completed":
            lines += ["本轮主动核验条件下，登录态至少保持 24 小时。"]
        else:
            lines += ["本轮记录为中断，保留已有有效观察和失败采样。"]
        lines += ["", "采样请求可能影响服务端空闲计时；时间窗口依据实际响应时刻计算。",
                  "完整脱敏逐次记录见 samples.jsonl。", ""]
        path = self.directory / "report.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        os.chmod(path, 0o600)

    def observe(self, check, token, metadata=lambda: {}):
        """check(probe_token) -> bool; this loop never authenticates/retries inline."""
        failures = 0
        index = 0
        try:
            while self.active:
                token.checkpoint()
                if self.t0 is not None:
                    due = self.t0 + index * self.interval
                    token.wait(max(0, due - self.monotonic()))
                start, wall_start = self.monotonic(), self.wall()
                if self.last_probe_start is not None:
                    mono_gap, wall_gap = start - self.last_probe_start, wall_start - self.last_probe_wall
                    if mono_gap > 90 or wall_gap > 90 or abs(mono_gap - wall_gap) > 5:
                        self.finish("interrupted", "sampling_gap_or_clock_change")
                        return
                result = "failed"
                try:
                    valid = check(ProbeToken(token, self.monotonic))
                    result = "valid" if valid else "expired"
                except RunCancelled:
                    raise
                except Exception:
                    pass
                end, wall_end = self.monotonic(), self.wall()
                if self.t0 is None and result == "valid":
                    self.t0 = end
                    self.summary.update(state="observing", t0_at=wall_end)
                age = end - self.t0 if self.t0 is not None else 0
                record = dict(index=index, planned_at=(self.summary.get("t0_at", wall_start) + index * self.interval),
                              request_started_at=wall_start, request_finished_at=wall_end,
                              login_age_seconds=age, result=result,
                              since_previous_check_seconds=(start - self.last_probe_start if self.last_probe_start is not None else 0),
                              delay_seconds=(max(0, start - (self.t0 + index * self.interval)) if self.t0 is not None and index else 0),
                              request_duration_seconds=end - start)
                record.update({k: v for k, v in metadata().items() if k in {"http_status", "network_sent_at"}})
                with (self.directory / "samples.jsonl").open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(self.directory / "samples.jsonl", 0o600)
                self.summary.update(probe_count=self.summary["probe_count"] + 1, elapsed_seconds=age,
                                    last_result=result, last_checked_at=wall_end)
                self.last_probe_start, self.last_probe_wall = start, wall_start
                if result == "valid":
                    failures = 0
                    self.summary["last_valid_at"] = wall_end
                elif self.t0 is None:
                    self.finish("interrupted", "baseline_" + result)
                    return
                elif result == "expired":
                    self.summary.update(first_expired_at=wall_end,
                                        expiry_window_seconds=wall_end - self.summary["last_valid_at"])
                    self.finish("expired", "server_reported_expired")
                    return
                else:
                    failures += 1
                    if failures >= 3:
                        self.finish("interrupted", "three_failed_checks")
                        return
                if index >= self.duration // self.interval:
                    if result == "valid":
                        self.finish("completed", "observation_limit")
                    else:
                        self.finish("interrupted", "final_check_failed")
                    return
                # Move to the next future slot rather than sending catch-up probes.
                index = max(index + 1, math.floor((self.monotonic() - self.t0) / self.interval) + 1)
                index = min(index, self.duration // self.interval)
                self.summary["next_probe_at"] = self.summary["t0_at"] + index * self.interval
                self._save()
        except RunCancelled:
            self.finish("interrupted", self.stop_reason)


def recover_latest(root: Path):
    """A fresh engine has no in-memory session with which to resume old runs."""
    summaries = sorted(root.glob("*/summary.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    latest = None
    for path in summaries:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("state") in ACTIVE:
                data.update(state="interrupted", reason="engine_restarted", finished_at=time.time())
                _atomic_json(path, data)
                report = path.parent / "report.md"
                report.write_text("# 登录态实验中断\n\n引擎重启，已保留逐次采样记录。\n", encoding="utf-8")
                os.chmod(report, 0o600)
            if latest is None:
                latest = data
        except (ValueError, OSError):
            continue
    return latest
