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
    "invitation_accepted_google": ("Your invitation was accepted with a Google account",
                                   "The invitation for the account {name} was accepted by the Google account "
                                   "{google_email} and the account is now active, signed in with Google. If that "
                                   "was not you or someone you trust, contact the administrator of this server "
                                   "straight away so the account can be reviewed."),
    "phone_signin_suspended": ("Phone sign-in was paused for one hour",
                               "Sign-in requests for your account {name} were refused on your phone three times within "
                               "an hour, so sign-in with your phone is paused for one hour. Signing in with your password "
                               "still works. If you did not start these sign-ins, someone may know your email address "
                               "or mobile number: review your account security."),
    "password_reset": ("The password of your account was reset",
                       "The password of your account {name} was reset with an emailed link, and every browser "
                       "signed in to the account was signed out."),
    "password_changed": ("The password of your account was changed",
                         "The password of your account {name} was changed after you confirmed it with an emailed link, "
                         "and every browser signed in to the account was signed out."),
    "password_removed": ("The local password of your account was removed",
                         "The local password and two-factor authentication of your account {name} were removed after you "
                         "confirmed it with an emailed link. Sign in with Google."),
    "google_linked": ("A Google account was linked to your account",
                      "A Google account was linked to your account {name} from its Account security page. It can now be "
                      "used to sign in."),
    "google_unlinked": ("A Google account was unlinked from your account",
                        "A Google account was unlinked from your account {name}. It can no longer be used to sign in."),
    "email_changed": ("The email address of your account was changed",
                      "The email address of your account {name} was changed to {new_email}."),
    "username_changed": ("The username of your account was changed",
                         "Your account is now called {name}: sign in with this username."),
    # administrator edits of a user account (useredits.py): sent to the address verified BEFORE the change. A new password is
    # never mailed: the administrator tells the person.
    "changed_by_admin": ("An administrator changed your account",
                         "An administrator of this server changed the {fields} of your account {name}."),
    "totp_reset_by_admin": ("Two-factor authentication was turned off by an administrator",
                            "An administrator of this server turned off two-factor authentication for your account {name}, "
                            "and every browser signed in to the account was signed out. Set up an authenticator again."),
    "google_unlinked_by_admin": ("A Google account was unlinked from your account by an administrator",
                                 "An administrator of this server unlinked a Google account from your account {name}. It can "
                                 "no longer be used to sign in."),
    # the person's own change waits for their approval (ownchanges.py): nothing happens until the link is opened and approved
    "own_change_request": ("Confirm a change to your account",
                           "A change to your account {name} was asked for in its settings: {summary}.\n\n"
                           "Nothing changes until you confirm it. To review the change, and approve or decline it, open:\n\n"
                           "{link}\n\nThe link works once and the change is dropped after 8 hours. If you did not ask for it, "
                           "decline it on that page or ignore this email (and consider changing your password)."),
}
_NO_FOOTER = {"own_change_request"}      # its text already says what to do if the request is unexpected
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

    def request(self, kind: str, acct, **info) -> bool:
        """Like ``__call__`` but tells whether a message was queued (the caller undoes what the email was for if not)."""
        try:
            return self._send(kind, acct, info)
        except Exception as e:  # noqa: BLE001
            log.warning("notify: %s notice not queued: %s", kind, type(e).__name__)
            return False

    def _send(self, kind: str, acct, info: dict) -> bool:
        if kind == "invitation_accepted" and info.get("via") == "google_claim" and info.get("google_email"):
            kind = "invitation_accepted_google"
        notice = _NOTICES.get(kind)
        if notice is None or acct is None:
            return False
        old = acct.email if (acct.email and acct.email_verified) else None
        to = [old] if old else []
        new = info.get("new_email")
        if kind == "email_changed" and new and new.strip().lower() != (acct.email or "").strip().lower():
            to.append(new)                                 # the new address is told even if the old was unverified
        subject, body = notice
        text = body.format(name=acct.username, new_email=new or "", fields=info.get("fields") or "details",
                                                    google_email=info.get("google_email") or "", summary=info.get("summary") or "change it",
                                                    link=info.get("link") or "") + \
            ("\n" if kind in _NO_FOOTER else _FOOTER.format(url=self._settings.public_url.rstrip("/")))
        sent = False
        for addr in to:
            sent = bool(self._mail.send(addr, f"[SMS Gateway] {subject}", text)) or sent
        return sent
