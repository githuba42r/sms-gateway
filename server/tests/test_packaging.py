"""Migrations must ship inside the package so an installed wheel (the Docker image) can run them."""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

SERVER_DIR = Path(__file__).resolve().parents[1]


def _build_wheel(out: Path) -> Path:
    attempts = [[sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(out), str(SERVER_DIR)]]
    if shutil.which("uv"):
        attempts.append(["uv", "build", "--wheel", "-q", "-o", str(out), str(SERVER_DIR)])
    if shutil.which("pip"):
        attempts.append(["pip", "wheel", "--no-deps", "-q", "-w", str(out), str(SERVER_DIR)])
    for cmd in attempts:
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=out)
        wheels = list(out.glob("smsgw-*.whl"))
        if r.returncode == 0 and wheels:
            return wheels[0]
    pytest.skip("cannot build a wheel here (no pip/uv or no network for the build backend)")


def test_migrations_dir_is_inside_the_package():
    import smsgw
    from smsgw.db.engine import MIGRATIONS_DIR
    assert Path(MIGRATIONS_DIR).resolve().is_relative_to(Path(smsgw.__file__).resolve().parent)
    assert (Path(MIGRATIONS_DIR) / "env.py").is_file()


def test_wheel_contains_migrations_and_runs_them_from_a_non_repo_cwd(tmp_path):
    wheel = _build_wheel(tmp_path)
    names = zipfile.ZipFile(wheel).namelist()
    for n in ("smsgw/migrations/env.py", "smsgw/migrations/script.py.mako",
              "smsgw/migrations/versions/0001_initial_schema.py"):
        assert n in names, n
    site = tmp_path / "site"
    zipfile.ZipFile(wheel).extractall(site)
    work = tmp_path / "cwd"
    work.mkdir()
    code = (
        "import smsgw.db.engine as e, sys\n"
        "from pathlib import Path\n"
        f"assert Path(e.__file__).resolve().is_relative_to(Path({str(site)!r}).resolve()), e.__file__\n"
        f"e.run_migrations('sqlite:///{work}/t.db')\n"
        "from sqlalchemy import inspect\n"
        f"eng = e.make_engine('sqlite:///{work}/t.db')\n"
        "assert 'accounts' in inspect(eng).get_table_names()\n"
        "print('OK')\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True,
                       env={"PYTHONPATH": str(site), "PATH": "/usr/bin"})
    assert r.returncode == 0 and "OK" in r.stdout, r.stderr[-2000:]


def test_read_version_sources(monkeypatch, tmp_path):
    import smsgw.app as appmod
    props = tmp_path / "version.properties"
    props.write_text("MAJOR=2\nMINOR=3\nPATCH=4\nVERSION_CODE=9\n")
    monkeypatch.setattr(appmod, "_VERSION_FILE", props)
    assert appmod.read_version() == "2.3.4"                       # source tree
    monkeypatch.setattr(appmod, "_VERSION_FILE", tmp_path / "missing")
    from importlib.metadata import version
    assert appmod.read_version() == version("smsgw")              # installed package metadata
    import importlib.metadata as md
    monkeypatch.setattr(md, "version", lambda n: (_ for _ in ()).throw(md.PackageNotFoundError(n)))
    assert appmod.read_version() == "0.0.0"
