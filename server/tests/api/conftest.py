import dataclasses
from pathlib import Path

import pytest
from flask import Flask

from smsgw.api.admin import Services, make_admin_blueprint
from smsgw.config import Settings


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def settings():
    return Settings(public_url="https://sms.example.com", master_key_file=Path("m"),
                    server_key_file=Path("s"), signup_enabled=True)


@pytest.fixture
def make_services(repos, clock):  # noqa: F811
    def _make(settings, **kw):
        return Services.build(repos, settings, master_key=b"k" * 32, now=clock,
                                pbkdf2_iterations=1000, **kw)
    return _make


@pytest.fixture
def services(make_services, settings):
    return make_services(settings)


def build_app(services):
    app = Flask(__name__)
    app.register_blueprint(make_admin_blueprint(services))
    return app


@pytest.fixture
def app(services):
    return build_app(services)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def no_signup_settings(settings):
    return dataclasses.replace(settings, signup_enabled=False)
