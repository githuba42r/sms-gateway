"""Webhooks (+deliveries), API tokens, OAuth authorization codes and pairing tokens."""
from __future__ import annotations

from dataclasses import replace

from sqlalchemy import delete, insert, select, update

from . import schema as s
from .repos import ApiToken, OAuthCode, PairingToken, Webhook, WebhookDelivery
from .sql_common import Base, to_entity, to_values


def _fix_hook(w: Webhook) -> Webhook:
    return replace(w, events=list(w.events or []))


def _fix_token(t):
    return None if t is None else replace(t, scopes=list(t.scopes or []))


class SqlWebhookRepo(Base):
    def _hook(self, stmt):
        return [_fix_hook(w) for w in self._all(Webhook, stmt)]

    def create(self, webhook):
        self._insert(insert(s.webhooks).values(**to_values(webhook, s.webhooks)))
        return webhook

    def get(self, webhook_id):
        r = self._hook(select(s.webhooks).where(s.webhooks.c.id == webhook_id))
        return r[0] if r else None

    def update(self, webhook):
        vals = to_values(webhook, s.webhooks)
        vals.pop("id")
        vals.pop("account_id")
        self._exec(update(s.webhooks).where(s.webhooks.c.id == webhook.id).values(**vals))

    def delete(self, webhook_id):
        self._exec(delete(s.webhooks).where(s.webhooks.c.id == webhook_id))

    def list_for_account(self, account_id):
        return self._hook(select(s.webhooks).where(s.webhooks.c.account_id == account_id)
                          .order_by(s.webhooks.c.id))

    def list_matching(self, account_id, device_id, event, sim_number_blind=None):
        w = s.webhooks
        out = []
        for h in self._hook(select(w).where(w.c.account_id == account_id, w.c.enabled.is_(True))
                            .order_by(w.c.id)):
            if event not in h.events:
                continue
            if h.device_id is not None and h.device_id != device_id:
                continue
            if h.sim_number_blind is not None and h.sim_number_blind != sim_number_blind:
                continue
            out.append(h)
        return out

    # deliveries
    def add_delivery(self, delivery):
        self._insert(insert(s.webhook_deliveries).values(**to_values(delivery, s.webhook_deliveries)))
        return delivery

    def get_delivery(self, delivery_id):
        return self._one(WebhookDelivery, select(s.webhook_deliveries)
                         .where(s.webhook_deliveries.c.id == delivery_id))

    def update_delivery(self, delivery_id, *, status, attempt, next_attempt_ts,
                        response_status=None, response_prefix=None):
        d = s.webhook_deliveries
        self._exec(update(d).where(d.c.id == delivery_id).values(
            status=status, attempt=attempt, next_attempt_ts=next_attempt_ts,
            response_status=response_status, response_prefix=response_prefix))

    def list_due_deliveries(self, now, limit=100):
        d = s.webhook_deliveries
        return self._all(WebhookDelivery, select(d).where(
            d.c.status == "pending", d.c.next_attempt_ts.is_not(None), d.c.next_attempt_ts <= now)
            .order_by(d.c.next_attempt_ts, d.c.id).limit(limit))

    def list_deliveries(self, webhook_id, limit=50):
        d = s.webhook_deliveries
        return self._all(WebhookDelivery, select(d).where(d.c.webhook_id == webhook_id)
                         .order_by(d.c.created_ts.desc(), d.c.id.desc()).limit(limit))

    def prune_deliveries(self, before_ts, keep_per_webhook):
        """Delete finished (non-pending) deliveries older than ``before_ts`` and, per webhook,
        finished ones beyond the newest ``keep_per_webhook``. Returns rows deleted."""
        d = s.webhook_deliveries
        n = self._exec(delete(d).where(d.c.status != "pending", d.c.created_ts < before_ts))
        with self.engine.connect() as c:
            hook_ids = [r[0] for r in c.execute(select(d.c.webhook_id).distinct())]
        for wid in hook_ids:
            with self.engine.connect() as c:
                extra = [r[0] for r in c.execute(
                    select(d.c.id).where(d.c.webhook_id == wid, d.c.status != "pending")
                    .order_by(d.c.created_ts.desc(), d.c.id.desc()).offset(keep_per_webhook))]
            for i in range(0, len(extra), 200):
                n += self._exec(delete(d).where(d.c.id.in_(extra[i:i + 200])))
        return n


class SqlTokenRepo(Base):
    def create(self, token):
        self._insert(insert(s.api_tokens).values(**to_values(token, s.api_tokens)))
        return token

    def by_hash(self, token_hash):
        return _fix_token(self._one(ApiToken, select(s.api_tokens)
                                   .where(s.api_tokens.c.token_hash == token_hash)))

    def get(self, token_id):
        return _fix_token(self._one(ApiToken, select(s.api_tokens).where(s.api_tokens.c.id == token_id)))

    def list_for_account(self, account_id):
        return [_fix_token(t) for t in self._all(ApiToken, select(s.api_tokens)
                .where(s.api_tokens.c.account_id == account_id)
                .order_by(s.api_tokens.c.created_ts, s.api_tokens.c.id))]

    def revoke(self, token_id):
        self._exec(update(s.api_tokens).where(s.api_tokens.c.id == token_id).values(revoked=True))


class SqlOAuthCodeRepo(Base):
    """Extension OAuth codes. ``redeem`` is one transaction: the conditional UPDATE claims the code (and its row lock on
    PostgreSQL / MariaDB, the write lock on SQLite), so two concurrent redemptions are serialised: exactly one issues, the other
    sees the committed ``token_id`` and revokes that token (RFC 6749 §10.5)."""

    def create(self, code):
        self._insert(insert(s.oauth_codes).values(**to_values(code, s.oauth_codes)))
        return code

    def get_by_hash(self, code_hash):
        return self._one(OAuthCode, select(s.oauth_codes).where(s.oauth_codes.c.code_hash == code_hash))

    def redeem(self, code_hash, now, accept):
        o, t = s.oauth_codes, s.api_tokens
        with self.engine.begin() as c:
            claimed = c.execute(update(o).where(o.c.code_hash == code_hash, o.c.used_ts.is_(None), o.c.expires_ts > now)
                                .values(used_ts=now)).rowcount == 1
            row = c.execute(select(o).where(o.c.code_hash == code_hash)).first()
            code = to_entity(OAuthCode, row) if row is not None else None
            if not claimed:
                if code is None or code.used_ts is None:
                    return "invalid", code, None                 # unknown or expired (never used)
                if code.token_id:
                    c.execute(update(t).where(t.c.id == code.token_id).values(revoked=True))
                return "reused", code, code.token_id
            token = accept(code)
            if token is None:
                return "invalid", code, None                     # the code stays used: it is burnt
            c.execute(insert(t).values(**to_values(token, t)))
            c.execute(update(o).where(o.c.id == code.id).values(token_id=token.id))
            return "issued", code, token

    def purge_before(self, ts):
        o = s.oauth_codes
        return self._exec(delete(o).where(o.c.created_ts < ts))


class SqlPairingRepo(Base):
    def create(self, token):
        self._insert(insert(s.pairing_tokens).values(**to_values(token, s.pairing_tokens)))
        return token

    def by_hash(self, token_hash):
        return self._one(PairingToken, select(s.pairing_tokens)
                         .where(s.pairing_tokens.c.token_hash == token_hash))

    def by_code(self, code):
        return self._one(PairingToken, select(s.pairing_tokens).where(s.pairing_tokens.c.code == code))

    def get(self, token_id):
        return self._one(PairingToken, select(s.pairing_tokens).where(s.pairing_tokens.c.id == token_id))

    def consume(self, token_id, now):
        p = s.pairing_tokens
        return self._exec(update(p).where(p.c.id == token_id, p.c.used.is_(False), p.c.expires_ts > now)
                          .values(used=True)) == 1

    def purge_expired(self, now):
        return self._exec(delete(s.pairing_tokens).where(s.pairing_tokens.c.expires_ts <= now))
