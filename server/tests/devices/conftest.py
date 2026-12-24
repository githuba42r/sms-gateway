import pytest
from flask import Flask

from smsgw.api.admin import make_admin_blueprint
from smsgw.api.v1_client import make_client_blueprint
from smsgw.api.v1_device import make_device_blueprint
from smsgw.devices import DeviceService

from jobs.conftest import *  # noqa: F401,F403  (shared fixtures)
from jobs.conftest import auth  # noqa: F401


@pytest.fixture
def devsvc(repos, services, settings, events, bell, clock):
    return DeviceService(repos, services.crypto, settings, events, bell, clock)


@pytest.fixture
def app(services, jobs, devsvc):
    a = Flask(__name__)
    a.register_blueprint(make_admin_blueprint(services))
    a.register_blueprint(make_client_blueprint(services, jobs, None, devsvc))
    a.register_blueprint(make_device_blueprint(services, jobs, None, devsvc))
    return a
