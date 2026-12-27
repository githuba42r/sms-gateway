"""Application factory: wires repositories, services and blueprints."""
from __future__ import annotations

import dataclasses
import logging
import os
import time
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, jsonify
from sqlalchemy import text
from werkzeug.middleware.proxy_fix import ProxyFix

from .api.admin import Services, make_admin_blueprint
from .adminops import AdminOps
from .api.v1_account import make_account_blueprint
from .api.v1_admin import make_admin_console_blueprint
from .api.v1_client import make_client_blueprint
from .api.v1_contacts import make_contacts_blueprint, make_contacts_device_blueprint
from .api.v1_device import make_device_blueprint
from .api.v1_events import make_events_blueprint
from .api.v1_google import make_google_links_blueprint
from .api.v1_lifecycle import make_lifecycle_blueprint
from .api.v1_mms import make_mms_blueprint
from .api.oauth import make_oauth_blueprint
from .api.v1_phoneauth import make_phoneauth_blueprint
from .api.v1_security import make_security_blueprint
from .api.web import make_web_blueprint
from .config import Settings
from .contactbook import ContactBook
from .contacts import ContactService
from .crypto.signing import ServerKey
from .db.engine import make_engine, run_migrations
from .db.sql_repos import build_repos
from .devices import DeviceService
from .numberconflict import NumberConflictService
from .doorbell import DoorbellService
from .events import CompositeEventSink
from .fcm import FcmProvider, default_transport, google_token_source
from .identity import PBKDF2_ITERATIONS
from .jobs import JobService
from .live import LiveHub, LiveJobRepo, LiveSink
from .messages import MessageService
from .mms import MmsService
from .notify import SecurityNotifier
from .oauth import OAuthService
from .phoneauth import PhoneAuthService
from .contactrefresh import ContactRefresh
from .scheduler import Scheduler
from .webhooks import WebhookService

log = logging.getLogger(__name__)
_VERSION_FILE = Path(__file__).resolve().parents[2] / "version.properties"


def load_master_key(path: Path) -> bytes:
    """32 random bytes in ``path``, created atomically with mode 0600 if missing.

    The key is written to a temp file, fsynced, then hard-linked into place, so a concurrent
    starter either creates it or reads the complete file. An existing file readable by group or
    others is refused.
    """
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(os.urandom(32))
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass            # lost the race: read the winner's complete file
        finally:
            os.unlink(tmp)
    if path.stat().st_mode & 0o077:
        raise ValueError(f"master key file {path} must not be accessible by group/others (chmod 600)")
    key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("master key file must contain exactly 32 bytes")
    return key


def read_version() -> str:
    """Version shown by /healthz: the checkout's ``version.properties`` when running from a source tree,
    else the installed package metadata (the Docker build stamps it from ``--build-arg SMSGW_VERSION``),
    else "0.0.0"."""
    try:
        props = dict(line.strip().split("=", 1) for line in _VERSION_FILE.read_text().splitlines()
                     if "=" in line)
        return f"{props['MAJOR']}.{props['MINOR']}.{props['PATCH']}"
    except Exception:  # noqa: BLE001
        pass
    try:
        from importlib.metadata import version
        return version("smsgw")
    except Exception:  # noqa: BLE001
        return "0.0.0"


def create_app(settings: Settings, *, fcm_transport=None, clock=time.time,
               start_scheduler: bool = False, fcm_token_source_factory=google_token_source,
               webhook_transport=None, webhook_resolver=None,
               pbkdf2_iterations: int = PBKDF2_ITERATIONS, mailer=None,
               firebase_verifier=None) -> Flask:
    master_key = load_master_key(settings.master_key_file)
    server_key = ServerKey.load_or_create(settings.server_key_file)
    run_migrations(settings.database_url, master_key=master_key, region=settings.default_region)
    engine = make_engine(settings.database_url)
    try:       # phone sign-in: SIM rows written by an older version (or migrated without the key) get their lookup index
        from .crypto.envelope import EnvelopeCrypto as _EC
        from .loginindex import backfill_sims
        with engine.begin() as _c:
            backfill_sims(_c, _EC(master_key), settings.default_region)
    except Exception as e:  # noqa: BLE001
        log.error("startup: SIM login index backfill failed: %s", e.__class__.__name__)
    repos = build_repos(engine)
    # live updates (Task 48): job state changes are published by a thin repository wrapper (every transition, whoever
    # makes it); the services publish the rest after their own writes
    live = LiveHub(max_streams=settings.sse_max_streams, per_account=settings.sse_max_streams_per_account,
                   per_ip=settings.sse_max_streams_per_ip, reserved=settings.sse_reserved_streams,
                   keepalive_s=settings.sse_keepalive_s, max_age_s=settings.sse_max_stream_s)
    repos = dataclasses.replace(repos, jobs=LiveJobRepo(repos.jobs, live))

    services = Services.build(repos, settings, master_key=master_key, now=clock,
                              server_key=server_key, firebase_project_id=settings.firebase_project_id,
                              pbkdf2_iterations=pbkdf2_iterations, mailer=mailer,
                              firebase_verifier=firebase_verifier)
    fcm = FcmProvider(repos.settings, services.crypto, settings,
                      fcm_transport or default_transport, fcm_token_source_factory)
    hook_kw = {}
    if webhook_transport is not None:
        hook_kw["transport"] = webhook_transport
    if webhook_resolver is not None:
        hook_kw["resolver"] = webhook_resolver
    webhooks = WebhookService(repos, services.crypto, settings, clock, **hook_kw)
    live_sink = LiveSink(live)
    events = CompositeEventSink(webhooks, live_sink)
    bell = DoorbellService(repos, services.crypto, fcm, settings, events, clock)
    mms = MmsService(repos, services.crypto, settings, clock, live=live)
    webhooks.mms = mms
    jobs = JobService(repos, services.crypto, settings, bell, events, server_key, clock, mms=mms)
    jobs.note_public_url()          # Task 71: the send doorbell's retries never seal a changed server_url (M1 follow-up)
    messages = MessageService(repos, services.crypto, settings, events, bell, clock, live=live, mms=mms)
    devsvc = DeviceService(repos, services.crypto, settings, events, bell, clock, services.audit, live=live)
    live_sink.devices = devsvc
    conflicts = NumberConflictService(repos, bell, services.audit, clock, devsvc=devsvc)     # Task 74b
    services.conflicts = devsvc.conflicts = conflicts
    if services.pairing is not None:
        services.pairing.conflicts = conflicts
    contacts = ContactService(repos, services.crypto, settings, bell, services.audit, clock, live=live)
    book = ContactBook(repos, services.crypto, settings, bell, services.audit, clock, contacts, limiter=services.limiter)
    contacts.on_final = book.on_snapshot
    if services.pairing is not None:
        services.pairing.live = live
    phoneauth = PhoneAuthService(repos, services.crypto, settings, services.auth, bell, services.twofactor,
                                 services.mail, services.tokens, services.audit, clock,
                                 notifier=SecurityNotifier(services.mail, settings))

    app = Flask("smsgw", static_folder=None)   # static files are served by the web blueprint
    app.register_blueprint(make_admin_blueprint(services))
    from .api.web import firebase_sdk_available
    app.register_blueprint(make_phoneauth_blueprint(
        services, phoneauth, google_ready=lambda: services.auth.firebase_ready() and firebase_sdk_available()))
    app.register_blueprint(make_client_blueprint(services, jobs, messages, devsvc, webhooks=webhooks, mms=mms))
    app.register_blueprint(make_mms_blueprint(services, mms))      # before the web blueprint (see v1_mms docstring)
    app.register_blueprint(make_device_blueprint(services, jobs, messages, devsvc))
    app.register_blueprint(make_contacts_blueprint(services, contacts, book))
    app.register_blueprint(make_contacts_device_blueprint(services, contacts, book))
    app.register_blueprint(make_account_blueprint(services, fcm, fcm_token_source_factory))
    app.register_blueprint(make_security_blueprint(services))
    app.register_blueprint(make_google_links_blueprint(services))
    app.register_blueprint(make_lifecycle_blueprint(services))
    ops = AdminOps(repos, devsvc, services.mail, fcm, services.auth, clock, services.audit, links=services.links)
    app.register_blueprint(make_admin_console_blueprint(services, ops, phoneauth))
    app.register_blueprint(make_events_blueprint(services, live))
    oauth = OAuthService(repos, services.tokens, services.audit, services.key_proof, clock)
    app.register_blueprint(make_oauth_blueprint(services, oauth, phoneauth))
    app.register_blueprint(make_web_blueprint(services, fcm, phoneauth))
    version = read_version()
    app.jinja_env.globals["app_version"] = version      # shown next to the brand on every page

    @app.get("/healthz")
    def healthz():
        try:
            with engine.connect() as c:
                c.execute(text("SELECT 1"))
        except Exception as e:  # noqa: BLE001
            log.error("healthz: db check failed: %s", e.__class__.__name__)
            return jsonify(ok=False, version=version), 503
        return jsonify(ok=True, version=version)

    contacts_refresh = ContactRefresh(repos, contacts, settings.contacts_refresh_s)
    scheduler = Scheduler(jobs, devsvc, webhooks, repos.settings, clock, mail=services.mail,
                          housekeeping=services.lifecycle, mms=mms, phoneauth=phoneauth, contacts_refresh=contacts_refresh)
    app.extensions["scheduler"] = scheduler
    app.extensions["smsgw"] = SimpleNamespace(
        services=services, repos=repos, jobs=jobs, messages=messages, devices=devsvc,
        webhooks=webhooks, doorbell=bell, contacts=contacts, book=book, engine=engine, fcm=fcm, adminops=ops, live=live, mms=mms,
        phoneauth=phoneauth, conflicts=conflicts, oauth=oauth,
        contacts_refresh=contacts_refresh)
    if start_scheduler:
        scheduler.start()
    if settings.trust_proxy:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0)  # type: ignore[method-assign]
    return app
