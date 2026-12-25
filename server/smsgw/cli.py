"""Operator CLI: ``python -m smsgw admin <command>``.

Opens the configured database directly (same environment variables as the server), starts no web server
and works while the server is down. It names the database it opened on stderr, never creates a missing
SQLite file (except ``admin create --init``), and never migrates a schema unless ``--migrate`` (or
``--init``) is given: a behind schema is refused. Needs the master key file to exist and be readable; it
never creates one. Passwords are never printed or accepted as arguments.

Exit codes: 0 done, 1 refused / failed, 2 usage error.
"""
from __future__ import annotations

import argparse
import getpass as _getpass
import os
import sys
import time
from pathlib import Path
from typing import Callable, Mapping, Optional, TextIO

from .crypto.envelope import EnvelopeCrypto
from .identity import AccountService, hash_password
from .twofactor import TwoFactorService

OK, REFUSED, USAGE = 0, 1, 2


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):           # argparse would print and sys.exit(2) itself
        raise _Usage(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="python -m smsgw admin", description="Administrator tools (offline, direct database access).")
    sub = p.add_subparsers(dest="cmd", parser_class=_Parser, required=True)
    migrate = argparse.ArgumentParser(add_help=False)
    migrate.add_argument("--migrate", action="store_true",
                         help="apply pending schema migrations (otherwise a behind schema is refused)")
    rp = sub.add_parser("reset-password", parents=[migrate],
                        help="set a new password for a local account and clear its lockout")
    rp.add_argument("username")
    rp.add_argument("--stdin", action="store_true", help="read the password from one line of stdin (scripting)")
    cr = sub.add_parser("create", parents=[migrate], help="create the first administrator (only if none exists)")
    cr.add_argument("username")
    cr.add_argument("--init", action="store_true",
                    help="allow a database that does not exist yet (SQLite file) / is empty, and create the schema")
    cr.add_argument("--stdin", action="store_true", help="read the password from one line of stdin (scripting)")
    sub.add_parser("list", parents=[migrate], help="list accounts")
    dt = sub.add_parser("disable-totp", parents=[migrate], help="remove two-factor authentication from an account")
    dt.add_argument("username")
    en = sub.add_parser("enable", parents=[migrate],
                        help="re-activate a blocked/disabled/rejected administrator (recovery from a lock-out)")
    en.add_argument("username")
    return p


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
            f" | list | disable-totp <username> | enable <username>}}")
        return USAGE

    try:
        repos, settings, tf = _open(env, migrate=args.migrate or getattr(args, "init", False),
                                    init=getattr(args, "init", False),
                                    note=lambda m: print(m, file=stderr))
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
        now = int(time.time())
        out("USERNAME\tROLE\tSTATUS\tKIND\tTOTP\tLOCKED")
        for a in accounts.list_all():
            locked = a.locked_until is not None and a.locked_until > now
            out("\t".join([a.username, a.role, a.status, "local" if tf.is_local(a) else "firebase",
                           "on" if a.totp_enabled else "off", "yes" if locked else "no"]))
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
        tf.reset(acct.id)                  # same path as the web UI, so Task 21's notification hook sees it
        out(f"two-factor authentication removed for {acct.username}" if was
            else f"{acct.username} had no two-factor authentication enabled")
        return OK

    if args.cmd == "enable":
        if acct.role != "admin":
            err(f"{acct.username} is not an administrator; use the admin console to unblock ordinary users")
            return REFUSED
        if acct.status == "active":
            out(f"{acct.username} is already active")
            return OK
        if acct.status == "invited":
            err(f"{acct.username} has not accepted an invitation yet; it cannot be enabled here")
            return REFUSED
        from .audit import AuditLog
        audit = AuditLog(repos.audit)
        res = accounts.guarded_change(acct.id, action="set_status", new_status="active", expected_status=acct.status,
                                      audit=audit.prepare(None, "user.enable", "user", acct.id, "via=cli"))
        if res != "ok":
            err(f"could not enable {acct.username}: {res}")
            return REFUSED
        out(f"{acct.username} is active again")
        return OK

    # reset-password
    if not tf.is_local(acct):
        err(f"{acct.username} signs in with Google/Firebase; it has no local password to reset")
        return REFUSED
    pw = read_password()
    if pw is None:
        return REFUSED
    accounts.set_password_hash(acct.id, hash_password(pw))
    accounts.set_locked_until(acct.id, None)
    accounts.reset_failed_logins(acct.id)
    accounts.bump_session_epoch(acct.id)        # Task 71 (L3): every browser signed in to this account signs in again
    out(f"password updated for {acct.username}; lockout cleared; every browser session signed out")
    return OK


def _open(env: Mapping[str, str], *, migrate: bool, init: bool, note: Callable[[str], None]):
    """(repos, settings, TwoFactorService). Never creates the master key; names the database on stderr;
    refuses a missing SQLite file (unless init) and a schema that is behind (unless migrate)."""
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy.engine import make_url

    from .app import load_master_key
    from .config import load_settings
    from .db.engine import MIGRATIONS_DIR, make_engine, normalize_url, run_migrations
    from .db.sql_repos import build_repos

    settings = load_settings(env)
    mk = Path(settings.master_key_file)
    if not mk.is_file() or not os.access(mk, os.R_OK):
        raise RuntimeError(f"master key file {mk} is missing or not readable "
                           "(the CLI never creates it; run it as the server's user with the server's environment)")
    master = load_master_key(mk)          # also enforces the 0600 permission check
    url = make_url(normalize_url(settings.database_url))
    note("using database " + url.render_as_string(hide_password=True))
    if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
        if not Path(url.database).exists() and not init:
            raise RuntimeError(f"SQLite database file {url.database} does not exist; refusing to create it "
                               "(check DATABASE_URL; `admin create --init` initialises a new database)")
    engine = make_engine(settings.database_url)
    with engine.connect() as c:
        current = MigrationContext.configure(c).get_current_revision()
    head = ScriptDirectory(str(MIGRATIONS_DIR)).get_current_head()
    if current != head:
        if not migrate:
            raise RuntimeError(f"database schema is at {current or 'nothing'}, this version needs {head}; "
                               "start the server once or pass --migrate (do this deliberately: it changes the "
                               "database)")
        run_migrations(settings.database_url, master_key=master, region=settings.default_region)
    repos = build_repos(engine)
    return repos, settings, TwoFactorService(repos.accounts, EnvelopeCrypto(master), master)


def main(argv: Optional[list[str]] = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))
