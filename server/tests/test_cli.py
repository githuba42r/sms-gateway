import io

import pytest

from e2e_helpers import google_link, make_app, make_settings
from jobs.conftest import Clock
from smsgw import cli
from smsgw.identity import verify_password

PW = "correct horse battery"
NEW = "brand new passphrase"


@pytest.fixture
def world(tmp_path):
    """A migrated database with an admin 'boss' and a user 'sam', plus the CLI env for it."""
    app, *_ = make_app(tmp_path, Clock(), settings={"signup_requires_approval": False})
    c = app.test_client()
    c.post("/setup", json={"username": "boss", "password": PW})
    c.post("/api/v1/auth/signup", json={"username": "sam", "email": "sam@example.com", "password": PW})
    s = make_settings(tmp_path)
    env = {"PUBLIC_URL": s.public_url, "MASTER_KEY_FILE": str(s.master_key_file),
           "SERVER_KEY_FILE": str(s.server_key_file), "DATABASE_URL": s.database_url}
    return app.extensions["smsgw"].repos, env


def run(env, *argv, stdin="", prompts=()):
    out, err = io.StringIO(), io.StringIO()
    it = iter(prompts)
    code = cli.run(list(argv), env, stdin=io.StringIO(stdin), stdout=out, stderr=err,
                   getpass=lambda prompt="": next(it))
    return code, out.getvalue(), err.getvalue()


def test_cli_reset_password_changes_hash_and_clears_lockout(world):
    repos, env = world
    sam = repos.accounts.by_username("sam")
    for _ in range(5):
        repos.accounts.record_failed_login(sam.id)
    repos.accounts.set_locked_until(sam.id, 9_999_999_999)
    code, out, err = run(env, "admin", "reset-password", "sam", "--stdin", stdin=NEW + "\n")
    assert code == 0, err
    after = repos.accounts.by_username("sam")
    assert verify_password(NEW, after.password_hash) and not verify_password(PW, after.password_hash)
    assert after.failed_logins == 0 and after.locked_until is None
    assert NEW not in out + err and after.password_hash not in out + err


def test_cli_reset_password_prompts_twice_and_checks_match_and_policy(world):
    repos, env = world
    before = repos.accounts.by_username("sam").password_hash
    assert run(env, "admin", "reset-password", "sam", prompts=[NEW, "different one"])[0] == 1
    assert run(env, "admin", "reset-password", "sam", prompts=["short", "short"])[0] == 1   # policy
    assert repos.accounts.by_username("sam").password_hash == before
    code, out, err = run(env, "admin", "reset-password", "sam", prompts=[NEW, NEW])
    assert code == 0 and NEW not in out + err
    assert verify_password(NEW, repos.accounts.by_username("sam").password_hash)


def test_cli_reset_unknown_or_firebase_account_exit_nonzero(world):
    repos, env = world
    repos.accounts.create("firebase:u1", status="active", google_link=google_link("u1"))
    for who in ("nobody", "firebase:u1"):
        code, out, err = run(env, "admin", "reset-password", who, "--stdin", stdin=NEW + "\n")
        assert code == 1 and err and NEW not in out + err, who
    assert repos.accounts.by_username("firebase:u1").password_hash is None


def test_cli_usage_errors_exit_2(world):
    _, env = world
    assert run(env)[0] == 2
    assert run(env, "admin")[0] == 2
    assert run(env, "admin", "reset-password")[0] == 2
    assert run(env, "admin", "frobnicate")[0] == 2
    assert run(env, "admin", "list", "extra")[0] == 2


def test_cli_create_admin_only_when_none_exists(tmp_path):
    from smsgw.app import load_master_key
    s = make_settings(tmp_path)
    load_master_key(s.master_key_file)
    env = {"PUBLIC_URL": s.public_url, "MASTER_KEY_FILE": str(s.master_key_file),
           "SERVER_KEY_FILE": str(s.server_key_file), "DATABASE_URL": s.database_url}
    assert run(env, "admin", "create", "root", "--stdin", stdin=PW + "\n")[0] == 1      # no --init: refused
    assert not (tmp_path / "app.db").exists()
    code, out, err = run(env, "admin", "create", "root", "--init", "--stdin", stdin=PW + "\n")
    assert code == 0, err
    assert PW not in out + err
    code, out, err = run(env, "admin", "create", "root2", "--stdin", stdin=PW + "\n")
    assert code == 1 and "already" in err
    code, out, _ = run(env, "admin", "list")
    assert code == 0 and "root" in out and "root2" not in out


def test_cli_create_refused_when_admin_exists(world):
    _, env = world
    assert run(env, "admin", "create", "x", "--stdin", stdin=PW + "\n")[0] == 1


def test_cli_create_rejects_weak_password(tmp_path):
    from smsgw.app import load_master_key
    s = make_settings(tmp_path)
    load_master_key(s.master_key_file)
    env = {"PUBLIC_URL": s.public_url, "MASTER_KEY_FILE": str(s.master_key_file),
           "SERVER_KEY_FILE": str(s.server_key_file), "DATABASE_URL": s.database_url}
    assert run(env, "admin", "create", "root", "--init", "--stdin", stdin="short\n")[0] == 1
    assert "root" not in run(env, "admin", "list", "--migrate")[1]


def test_cli_list_shows_accounts_without_secrets(world):
    repos, env = world
    code, out, _ = run(env, "admin", "list")
    assert code == 0 and "boss" in out and "sam" in out and "admin" in out and "pbkdf2" not in out


def test_cli_disable_totp(world):
    repos, env = world
    sam = repos.accounts.by_username("sam")
    repos.accounts.begin_totp(sam.id, b"enc")
    repos.accounts.enable_totp(sam.id, expected_secret_enc=b"enc", last_step=5, recovery_hashes='["h"]')
    assert repos.accounts.get(sam.id).totp_enabled
    code, out, err = run(env, "admin", "disable-totp", "sam")
    assert code == 0, err
    a = repos.accounts.get(sam.id)
    assert a.totp_enabled is False and a.totp_secret_enc is None and not a.recovery_hashes
    assert run(env, "admin", "disable-totp", "nobody")[0] == 1


def test_cli_requires_master_key_and_never_creates_it(tmp_path):
    s = make_settings(tmp_path)
    env = {"PUBLIC_URL": s.public_url, "MASTER_KEY_FILE": str(s.master_key_file),
           "SERVER_KEY_FILE": str(s.server_key_file), "DATABASE_URL": s.database_url}
    code, out, err = run(env, "admin", "list")
    assert code == 1 and "master key" in err.lower()
    assert not s.master_key_file.exists()


def test_cli_missing_configuration_exits_1(world):
    code, out, err = run({}, "admin", "list")
    assert code == 1 and "PUBLIC_URL" in err


def test_main_dispatch_unknown_command_is_usage_error(capsys):
    from smsgw import __main__ as m
    assert m.main(["bogus"]) == 2


def test_cli_names_database_hides_password_and_refuses_missing_sqlite_file(world, tmp_path):
    repos, env = world
    code, out, err = run(env, "admin", "list")
    assert code == 0 and "using database sqlite:///" in err and "app.db" in err
    missing = dict(env, DATABASE_URL=f"sqlite:///{tmp_path / 'nope.db'}")
    code, out, err = run(missing, "admin", "list")
    assert code == 1 and "does not exist" in err and not (tmp_path / "nope.db").exists()
    code, _, err = run(dict(env, DATABASE_URL="postgresql://u:s3cretpw@127.0.0.1:1/x"), "admin", "list")
    assert "s3cretpw" not in err and "u:***@" in err


def test_cli_refuses_behind_schema_unless_migrate(tmp_path):
    from alembic import command
    from smsgw.app import load_master_key
    from smsgw.db.engine import alembic_config
    s = make_settings(tmp_path)
    load_master_key(s.master_key_file)
    env = {"PUBLIC_URL": s.public_url, "MASTER_KEY_FILE": str(s.master_key_file),
           "SERVER_KEY_FILE": str(s.server_key_file), "DATABASE_URL": s.database_url}
    command.upgrade(alembic_config(s.database_url), "0002")
    code, _, err = run(env, "admin", "list")
    assert code == 1 and "0002" in err and "--migrate" in err
    from sqlalchemy import inspect
    from smsgw.db.engine import make_engine
    assert "totp_enabled" not in {c["name"] for c in inspect(make_engine(s.database_url)).get_columns("accounts")}
    code, out, err = run(env, "admin", "list", "--migrate")
    assert code == 0, err
    assert run(env, "admin", "list")[0] == 0


def test_cli_list_locked_column_compares_against_now(world):
    repos, env = world
    sam = repos.accounts.by_username("sam")
    repos.accounts.set_locked_until(sam.id, 5)                      # long expired
    assert "sam\tuser\tactive\tlocal\toff\tno" in run(env, "admin", "list")[1]
    repos.accounts.set_locked_until(sam.id, 9_999_999_999)
    assert "sam\tuser\tactive\tlocal\toff\tyes" in run(env, "admin", "list")[1]


def test_cli_disable_totp_goes_through_service_reset_hook(world, monkeypatch):
    from smsgw.twofactor import TwoFactorService
    repos, env = world
    sam = repos.accounts.by_username("sam")
    repos.accounts.begin_totp(sam.id, b"enc")
    repos.accounts.enable_totp(sam.id, expected_secret_enc=b"enc", last_step=1, recovery_hashes="[]")
    seen = []
    orig = TwoFactorService.reset
    monkeypatch.setattr(TwoFactorService, "reset", lambda self, aid: (seen.append(aid), orig(self, aid))[1])
    assert run(env, "admin", "disable-totp", "sam")[0] == 0 and seen == [sam.id]


def test_cli_list_smoke(world):
    repos, env = world
    assert run(env, "admin", "list")[0] == 0
