"""Security-notification emails, wired as the ``on_event`` callback of the account services.

``__call__(kind, account, **info)`` never raises (a mail problem must not break the action that triggered it),
only mails a *verified* address, and queues through the outbox. Links are built from ``Settings.public_url``.
"""
from __future__ import annotations

import logging
from typing import Optional

log = logging.getLogger(__name__)

_NOTICES = {
    "totp_enabled": ("Two-factor authentication was enabled",
                     "An authenticator app was set up for your account {name}. Sign-in now needs a code from it."),
    "totp_disabled": ("Two-factor authentication was disabled",
                      "Two-factor authentication was turned off for your account {name}."),
    "totp_recovered": ("Two-factor authentication was reset by email recovery",
                       "Someone used the email recovery link to sign in to your account {name} without an "
                       "authenticator code. Two-factor authentication was turned off and all recovery codes were "
                       "invalidated. A new authenticator must be set up."),
    "invitation_accepted": ("Your invitation was accepted",
                            "The invitation for the account {name} was accepted and the account is now active."),
    "email_changed": ("The email address of your account was changed",
                      "The email address of your account {name} was changed to {new_email}."),
}
_FOOTER = ("\n\nIf this was not you, sign in and review your account security, or contact the administrator "
           "of {url} immediately.\n")


class SecurityNotifier:
    def __init__(self, mail, settings):
        self._mail, self._settings = mail, settings

    def __call__(self, kind: str, acct, **info) -> None:
        try:
            self._send(kind, acct, info)
        except Exception as e:  # noqa: BLE001
            log.warning("notify: %s notice not queued: %s", kind, type(e).__name__)

    def _send(self, kind: str, acct, info: dict) -> None:
        notice = _NOTICES.get(kind)
        if kind == "email_changed" and acct is not None and not acct.email and info.get("new_email"):
            return                                        # a first address: nobody to warn
        if notice is None or acct is None or not acct.email or not acct.email_verified:
            return
        subject, body = notice
        text = body.format(name=acct.username, new_email=info.get("new_email", "")) + \
            _FOOTER.format(url=self._settings.public_url.rstrip("/"))
        self._mail.send(acct.email, f"[SMS Gateway] {subject}", text)
        new = info.get("new_email")
        if kind == "email_changed" and new and new.strip().lower() != acct.email.strip().lower():
            self._mail.send(new, f"[SMS Gateway] {subject}", text)     # the old address is told, and so is the new
