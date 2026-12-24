import ipaddress
import socket

import pytest
from flask import Flask

from smsgw.api.admin import make_admin_blueprint
from smsgw.api.v1_client import make_client_blueprint
from smsgw.messages import MessageService
from smsgw.webhooks import WebhookService

from jobs.conftest import *  # noqa: F401,F403  (shared fixtures)
from jobs.conftest import auth  # noqa: F401

PUBLIC_IP = "93.184.216.34"


class FakeResolver:
    """getaddrinfo stand-in: host -> list of ip strings; literals resolve to themselves."""

    def __init__(self):
        self.map = {"hooks.example.com": [PUBLIC_IP]}
        self.calls = []

    def __call__(self, host, port, *a, **kw):
        self.calls.append(host)
        ips = self.map.get(host)
        if ips is None:
            try:
                ipaddress.ip_address(host)
                ips = [host]
            except ValueError:
                raise socket.gaierror(-2, "unknown host") from None
        out = []
        for ip in ips:
            if ":" in ip:
                out.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, port or 0, 0, 0)))
            else:
                out.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0)))
        return out


class FakeTransport:
    def __init__(self):
        self.calls = []          # (url, headers, body)
        self.result = (200, "ok")

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, dict(headers), body, timeout))
        r = self.result
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def resolver():
    return FakeResolver()


@pytest.fixture
def transport():
    return FakeTransport()


@pytest.fixture
def hooks(repos, services, settings, clock, transport, resolver):
    return WebhookService(repos, services.crypto, settings, clock, transport=transport,
                          resolver=resolver)


@pytest.fixture
def msgs(repos, services, settings, events, bell, clock):
    return MessageService(repos, services.crypto, settings, events, bell, clock)


@pytest.fixture
def app(services, jobs, hooks):
    a = Flask(__name__)
    a.register_blueprint(make_admin_blueprint(services))
    a.register_blueprint(make_client_blueprint(services, jobs, None, None, hooks))
    return a
