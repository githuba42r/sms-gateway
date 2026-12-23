"""Webhooks (+deliveries), API tokens and pairing tokens."""
from __future__ import annotations

from sqlalchemy import delete, insert, select, update

from . import schema as s
from .repos import ApiToken, PairingToken, Webhook, WebhookDelivery
from .sql_common import Base, to_values


class SqlWebhookRepo(Base):
    def _hook(self, stmt):
        return [self._fix(w) for w in self._all(Webhook, stmt)]

    @staticmethod
    def _fix(w: Webhook) -> Webhook:
        from dataclasses import replace
        return replace(w, events=list(w.events or []))

    def create(self, webhook, now=None):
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

    def list_matching(self, account_id, device_id, event, sim_number=None):
        w = s.webhooks
        out = []
        for h in self._hook(select(w).where(w.c.account_id == account_id, w.c.enabled.is_(True))
                            .order_by(w.c.id)):
            if event not in h.events:
                continue
            if h.device_id is not None and h.device_id != device_id:
                continue
            if h.sim_number is not None and h.sim_number != sim_number:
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


class SqlTokenRepo(Base):
    @staticmethod
    def _fix(t):
        from dataclasses import replace
        return None if t is None else replace(t, scopes=list(t.scopes or []))

    def create(self, token):
        self._insert(insert(s.api_tokens).values(**to_values(token, s.api_tokens)))
        return token

    def by_hash(self, token_hash):
        return self._fix(self._one(ApiToken, select(s.api_tokens)
                                   .where(s.api_tokens.c.token_hash == token_hash)))

    def get(self, token_id):
        return self._fix(self._one(ApiToken, select(s.api_tokens).where(s.api_tokens.c.id == token_id)))

    def list_for_account(self, account_id):
        return [self._fix(t) for t in self._all(ApiToken, select(s.api_tokens)
                .where(s.api_tokens.c.account_id == account_id)
                .order_by(s.api_tokens.c.created_ts, s.api_tokens.c.id))]

    def revoke(self, token_id):
        self._exec(update(s.api_tokens).where(s.api_tokens.c.id == token_id).values(revoked=True))


class SqlPairingRepo(Base):
    def create(self, token):
        self._insert(insert(s.pairing_tokens).values(**to_values(token, s.pairing_tokens)))
        return token

    def by_hash(self, token_hash):
        return self._one(PairingToken, select(s.pairing_tokens)
                         .where(s.pairing_tokens.c.token_hash == token_hash))

    def by_code(self, code):
        return self._one(PairingToken, select(s.pairing_tokens).where(s.pairing_tokens.c.code == code))

    def consume(self, token_id, now):
        p = s.pairing_tokens
        return self._exec(update(p).where(p.c.id == token_id, p.c.used.is_(False), p.c.expires_ts > now)
                          .values(used=True)) == 1

    def purge_expired(self, now):
        return self._exec(delete(s.pairing_tokens).where(s.pairing_tokens.c.expires_ts <= now))
