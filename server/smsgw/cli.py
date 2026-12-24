"""Operator CLI: ``python -m smsgw admin <command>``.

Opens the configured database directly (same environment variables as the server), starts no web server
and works while the server is down. Needs the master key file to exist and be readable; it never creates
one. Passwords are never printed or accepted as arguments.

Exit codes: 0 done, 1 refused / failed, 2 usage error.
"""
from __future__ import annotations

import argparse
import getpass as _getpass
import os
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional, TextIO

from .identity import FIREBASE_PREFIX, AccountService, hash_password

OK, REFUSED, USAGE = 0, 1, 2


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):           # argparse would print and sys.exit(2) itself
        raise _Usage(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="python -m smsgw admin", description="Administrator tools (offline, direct database access).")
    sub = p.add_subparsers(dest="cmd", parser_class=_Parser, required=True)
    rp = sub.add_parser("reset-password", help="set a new password for a local account and clear its lockout")
    rp.add_argument("username")
    rp.add_argument("--stdin", action="store_true", help="read the password from one line of stdin (scripting)")
    cr = sub.add_parser("create", help="create the first administrator (only if none exists)")
    cr.add_argument("username")
    cr.add_argument("--stdin", action="store_true", help="read the password from one line of stdin (scripting)")
    sub.add_parser("list", help="list accounts")
    dt = sub.add_parser("disable-totp", help="remove two-factor authentication from an account")
    dt.add_argument("username")
    return p


def _is_local(acct) -> bool:
    return acct.external_id is None and not acct.username.lower().startswith(FIREBASE_PREFIX)


def run(argv: list[str], env: Optional[Mapping[str, str]] = None, *, stdin: Optional[TextIO] = None,
        stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None,
        getpass: Callable[[str], str] = _getpass.getpass) -> int:
    env = os.environ if env is None else env
    stdin, stdout, stderr = stdin or sys.stdin, stdout or sys.stdout, stderr or sys.stderr

    def out(msg: str) -> None:
        print(msg, file=stdout)

    def err(msg: str) -> None:
        print("error: " + msg, file=stderr)

    try:
        if not argv or argv[0] != "admin":
            raise _Usage("expected the 'admin' command group")
        args = _parser().parse_args(argv[1:])
    except _Usage as e:
        err(f"{e}\nusage: python -m smsgw admin {{reset-password <username> [--stdin] | create <username> [--stdin]"
            f" | list | disable-totp <username>}}")
        return USAGE

    try:
        repos, settings = _open(env)
    except Exception as e:  # noqa: BLE001
        err(str(e))
        return REFUSED

    def read_password() -> Optional[str]:
        if args.stdin:
            line = stdin.readline()
            if not line:
                err("no password on stdin")
                return None
            pw = line.rstrip("\r\n")
        else:
            pw = getpass("New password: ")
            if pw != getpass("Repeat password: "):
                err("passwords do not match")
                return None
        try:
            return AccountService.check_password(pw)
        except ValueError as e:
            err(str(e))
            return None

    accounts = repos.accounts
    if args.cmd == "list":
        out("USERNAME\tROLE\tSTATUS\tKIND\tTOTP\tLOCKED")
        for a in accounts.list_all():
            out("\t".join([a.username, a.role, a.status, "local" if _is_local(a) else "firebase",
                           "on" if a.totp_enabled else "off", "yes" if a.locked_until else "no"]))
        return OK

    if args.cmd == "create":
        svc = AccountService(accounts, repos.settings)
        if svc.has_admin():
            err("an administrator already exists; refusing to create another (use the web UI)")
            return REFUSED
        pw = read_password()
        if pw is None:
            return REFUSED
        try:
            acct = svc.create_first_admin(args.username, pw)
        except ValueError as e:
            err(str(e))
            return REFUSED
        except Exception as e:  # noqa: BLE001  (Conflict: name taken)
            err("could not create the account: " + e.__class__.__name__)
            return REFUSED
        if acct is None:
            err("an administrator already exists; refusing to create another")
            return REFUSED
        out(f"created administrator {acct.username}")
        return OK

    acct = accounts.by_username(args.username.strip())
    if acct is None:
        err(f"no such account: {args.username}")
        return REFUSED

    if args.cmd == "disable-totp":
        was = acct.totp_enabled
        accounts.disable_totp(acct.id)
        out(f"two-factor authentication removed for {acct.username}" if was
            else f"{acct.username} had no two-factor authentication enabled")
        return OK

    # reset-password
    if not _is_local(acct):
        err(f"{acct.username} signs in with Google/Firebase; it has no local password to reset")
        return REFUSED
    pw = read_password()
    if pw is None:
        return REFUSED
    accounts.set_password_hash(acct.id, hash_password(pw))
    accounts.set_locked_until(acct.id, None)
    accounts.reset_failed_logins(acct.id)
    out(f"password updated for {acct.username}; lockout cleared")
    return OK


def _open(env: Mapping[str, str]):
    """(repos, settings). Never creates the master key; migrates the database like the server does."""
    from .app import load_master_key
    from .config import load_settings
    from .db.engine import make_engine, run_migrations
    from .db.sql_repos import build_repos

    settings = load_settings(env)
    mk = Path(settings.master_key_file)
    if not mk.is_file() or not os.access(mk, os.R_OK):
        raise RuntimeError(f"master key file {mk} is missing or not readable "
                           "(the CLI never creates it; run it as the server's user with the server's environment)")
    load_master_key(mk)          # also enforces the 0600 permission check
    run_migrations(settings.database_url)
    return build_repos(make_engine(settings.database_url)), settings


def main(argv: Optional[list[str]] = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))
