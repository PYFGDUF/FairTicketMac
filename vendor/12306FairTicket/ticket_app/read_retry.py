"""Bounded retries for explicitly selected read operations only."""
from email.utils import parsedate_to_datetime
import random
import time

import requests

from .runtime import emit_event


def backoff(index):
    return (1, 2, 4, 8, 15)[min(index, 4)] + random.uniform(0, .25)


def wait_hint(response):
    value = getattr(response, "headers", {}).get("Retry-After")
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, AttributeError):
            return 15


def read(client, send, *, attempts=3, phase="login"):
    token = client.cancel_token
    for i in range(attempts):
        token.checkpoint()
        delay = backoff(i)
        try:
            response = send()
        except requests.exceptions.SSLError:
            raise
        except (requests.Timeout, requests.ConnectionError):
            if i == attempts - 1:
                raise
        else:
            status = getattr(response, "status_code", 200)
            if status not in (502, 503, 504, 429) or i == attempts - 1:
                return response
            if status == 429:
                delay = max(delay, wait_hint(response))
                if delay > 15 or attempts <= 3:
                    return response
        emit_event(client.event_sink, "phase", "网络暂时不可用", phase="waiting_network")
        token.wait(delay)
        emit_event(client.event_sink, "phase", "重试只读请求", phase=phase)
