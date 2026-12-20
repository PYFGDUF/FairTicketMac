"""Session-owner state shared across short-lived RailwayClient instances."""
from dataclasses import dataclass
from typing import Callable

import requests

from .configuration import BASE_URL


@dataclass
class Continuity:
    verified: bool = False
    pending: bool = False
    invalidate: Callable = lambda: None

    def reset(self):
        self.verified = self.pending = False

    def begin_exchange(self):
        # A crash or uncertain response must not replay the old credentials.
        self.invalidate()
        self.pending = True


def continuity(session):
    if not hasattr(session, "_ft_continuity"):
        session._ft_continuity = Continuity()
    return session._ft_continuity


def applicable(jar, name, path):
    """Apply requests' domain, path, secure and expiry rules to the actual target."""
    if not isinstance(jar, requests.cookies.RequestsCookieJar):
        return ()
    request = requests.Request("POST", BASE_URL + path).prepare()
    header = requests.cookies.get_cookie_header(jar, request) or ""
    return tuple(part.strip()[len(name)+1:] for part in header.split(";")
                 if part.strip().startswith(name + "=") and part.strip()[len(name)+1:])


def credentials(jar):
    return (applicable(jar, "tk", "/otn/login/checkUser"),
            applicable(jar, "uamtk", "/passport/web/auth/uamtk-static"))
