"""Google account links (docs/superpowers/specs/2026-12-26-google-account-linking-design.md §3): the Google (Firebase) accounts an
account signs in with. Records them at invitation / first Google signup, links and de-links them from the Account security page.

The Google email is stored EnvelopeCrypto-encrypted (aad = link id + b":google-email") and shown to the account owner and to
administrators; it never goes into the audit log or the application log. A link is never made from an email address alone."""
from __future__ import annotations

import time
from typing import Callable, Optional

from .crypto.envelope import EnvelopeCrypto
from .db.repos import Account, GoogleLink, Repos
from .db.sql_common import new_id

MAX_LINKS = 5
VIAS = ("invitation", "signup", "profile")


class GoogleLinks:
    def __init__(self, repos: Repos, crypto: EnvelopeCrypto, now: Callable[[], float] = time.time):
        self._repo, self._crypto, self._now = repos.google_links, crypto, now

    @staticmethod
    def _aad(link_id: str) -> bytes:
        return link_id.encode() + b":google-email"

    def new(self, uid: str, email: Optional[str], via: str, *, account_id: str = "") -> GoogleLink:
        """A link row (not stored). ``email``: the VERIFIED Google email, or None. A link made at a sign-in (invitation,
        signup) counts as used now; one made from the security page has not been used to sign in yet."""
        lid, now = new_id(), int(self._now())
        enc = self._crypto.encrypt(email.encode(), self._aad(lid)) if isinstance(email, str) and email else None
        return GoogleLink(id=lid, account_id=account_id, uid=uid, via=via, linked_ts=now, email_enc=enc,
                          last_used_ts=None if via == "profile" else now)

    def email(self, link: GoogleLink) -> Optional[str]:
        if not link.email_enc:
            return None
        try:
            return self._crypto.decrypt(link.email_enc, self._aad(link.id)).decode()
        except Exception:  # noqa: BLE001
            return None

    def view(self, link: GoogleLink) -> dict:
        return {"id": link.id, "email": self.email(link), "via": link.via, "linked_ts": link.linked_ts,
                "last_used_ts": link.last_used_ts}

    def list(self, account_id: str) -> list[dict]:
        return [self.view(x) for x in self._repo.list_for_account(account_id)]

    def touch(self, uid: str) -> None:
        """A Google sign-in with ``uid``: its link's last_used_ts."""
        link = self._repo.by_uid(uid)
        if link is not None:
            self._repo.touch(link.id, int(self._now()))

    def link(self, acct: Account, uid: str, email: Optional[str]) -> tuple[str, Optional[GoogleLink]]:
        """(ok | taken | limit | not_found, the new link)."""
        new = self.new(uid, email, "profile", account_id=acct.id)
        res = self._repo.add(new, limit=MAX_LINKS)
        return res, (new if res == "ok" else None)

    def unlink(self, acct: Account, link_id: str, *, google_required: bool) -> str:
        """ok | not_found | needs_credentials | last_method (it would leave the account without a way in, see GoogleLinkRepo.remove)."""
        links = self._repo.list_for_account(acct.id)
        if len(links) == 1 and links[0].id == link_id and acct.password_hash and not acct.email:
            return "needs_credentials"      # a user with a password but no email address keeps the last Google account (the email is the way back in)
        return self._repo.remove(acct.id, link_id, keep_last_for_users=google_required)
