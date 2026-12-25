"""What still has to be set up on this server, from REAL state (never a secret): the data behind the colour-coded
cards on /admin/settings, the settings tabs and the Users page chips."""
from __future__ import annotations

from .fcm import CLIENT_OPTIONS_KEY, client_options_complete

REQUIRED, OPTIONAL, INFO = "required", "optional", "info"


def _item(id_: str, title: str, kind: str, complete: bool, detail: str, href: str) -> dict:
    return {"id": id_, "title": title, "kind": kind, "state": "complete" if complete else "todo",
            "detail": detail, "href": href}


def build(repos, fcm, mail, auth, sdk_available=lambda: True) -> list[dict]:
    # `admin` and `local-signin` are informational: this page is only reachable by an administrator and local sign-in
    # cannot be switched off, so neither is ever a step still to do (kind "info": shown, never counted).
    items = [_item("admin", "Administrator account", INFO, True, "An administrator account exists.", "/admin/users")]

    # push messaging: a usable service-account key AND all four client options
    client = fcm.get()          # a stored (encrypted) key wins; otherwise the FCM_SERVICE_ACCOUNT file
    options = client_options_complete(repos.settings.get(CLIENT_OPTIONS_KEY))
    check = fcm.last_check if client is not None else None
    rejected = bool(check and not check.get("ok"))
    key_ok = client is not None and not rejected
    missing = []
    if not key_ok:
        if rejected:
            missing.append("Google did not accept the stored service-account key: Re-initialise or Reset it")
        elif fcm.has_source() and fcm.last_error:       # a key exists but is broken: say what is really wrong
            missing.append("the service-account key is unusable (" + fcm.last_error + ")")
        else:
            missing.append("the service-account key (Step 2)")
    if not options:
        missing.append("the four client options from google-services.json (Step 1)")
    push_done = key_ok and options
    items.append(_item("push", "Push messaging (FCM)", REQUIRED, push_done,
                       "Service-account key and client options are saved: phones can be woken to send messages."
                       if push_done else "Missing: " + "; ".join(missing) + ". Until then sending returns 503.",
                       # the wizard step that still needs the administrator: options (1), key (2), else verify (3)
                       "/admin/fcm#step-1" if not options else "/admin/fcm#step-2" if not key_ok else "/admin/fcm#step-3"))

    smtp = bool(mail.configured())
    items.append(_item("email", "Email (SMTP)", REQUIRED, smtp,
                       "Outgoing email is configured: invitations, verification links and recovery emails are sent."
                       if smtp else "Required: needed to email invitations, verification links and two-factor recovery. "
                       "Without it an admin must copy invitation links by hand (stopgap) and email recovery is unavailable.",
                       "/admin/email"))

    configured = bool(auth.firebase_ready())
    sdk = bool(sdk_available())
    ready = configured and sdk
    if configured and not sdk:
        detail = "Firebase script bundle is not vendored on this server (run server/tools/vendor_firebase.sh)"
    elif ready:
        detail = "Google sign-in via Firebase is switched on and configured."
    elif auth.firebase_enabled():
        detail = "Google sign-in is switched on but the Firebase web settings are incomplete."
    else:
        detail = "Optional: lets people sign in with Google. Local username and password sign-in works without it."
    items.append(_item("authentication", "Authentication (Google sign-in)", OPTIONAL, ready, detail, "/admin/auth#step-4"))

    phone_on = bool(getattr(auth, "phone_signin_enabled", lambda: False)())
    if phone_on and key_ok:
        pdetail = "Users can sign in by approving a request on their registered phone (number matching)."
    elif phone_on:
        pdetail = "Phone sign-in is switched on but push messaging (FCM) is not ready, so it is not offered yet."
    else:
        pdetail = ("Optional: lets users sign in by approving a request on their phone. Needs push messaging. "
                   "Password and Google sign-in stay available.")
    items.append(_item("phone_signin", "Phone sign-in", OPTIONAL, phone_on and key_ok, pdetail, "/admin/auth#step-6"))

    items.append(_item("local-signin", "Local sign-in", INFO, True,
                       "Username and password sign-in is always on (it cannot be switched off, so the server cannot "
                       "lock itself out).", "/admin/auth#step-1"))
    return items
