"""Assembles the SQL repositories (split per aggregate: sql_accounts/jobs/messages/webhooks)."""
from __future__ import annotations

from sqlalchemy import Engine

from .repos import Repos
from .sql_accounts import SqlAccountRepo, SqlAuditRepo, SqlDeviceRepo, SqlSettingsRepo
from .sql_mail import SqlAccountTokenRepo, SqlOutboxRepo
from .sql_attachments import SqlAttachmentRepo, SqlBlobStore
from .sql_contacts import SqlContactRepo
from .sql_contactbook import SqlContactBookRepo
from .sql_google import SqlGoogleLinkRepo
from .sql_jobs import SqlJobRepo
from .sql_messages import SqlMessageRepo
from .sql_numbers import SqlNumberNoticeRepo
from .sql_phoneauth import SqlLoginRequestRepo
from .sql_webhooks import SqlOAuthCodeRepo, SqlPairingRepo, SqlTokenRepo, SqlWebhookRepo


def build_repos(engine: Engine) -> Repos:
    return Repos(
        accounts=SqlAccountRepo(engine), devices=SqlDeviceRepo(engine), jobs=SqlJobRepo(engine),
        messages=SqlMessageRepo(engine), webhooks=SqlWebhookRepo(engine), tokens=SqlTokenRepo(engine),
        pairing=SqlPairingRepo(engine), settings=SqlSettingsRepo(engine),
        account_tokens=SqlAccountTokenRepo(engine), outbox=SqlOutboxRepo(engine), audit=SqlAuditRepo(engine),
        contacts=SqlContactRepo(engine), contact_book=SqlContactBookRepo(engine),
        attachments=SqlAttachmentRepo(engine), blobs=SqlBlobStore(engine), login_requests=SqlLoginRequestRepo(engine),
        number_notices=SqlNumberNoticeRepo(engine), oauth_codes=SqlOAuthCodeRepo(engine),
        google_links=SqlGoogleLinkRepo(engine),
    )
