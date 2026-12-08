import os
import subprocess
import sys
import tempfile

import pytest
from click.testing import CliRunner

from aredis_om import connections
from aredis_om.cli.main import om
from aredis_om.model.migrations.schema import BaseSchemaMigration, SchemaMigrator


def test_migrate_stamp(tmp_path, key_prefix, monkeypatch):
    monkeypatch.setattr(
        connections, "URL", os.getenv("REDIS_OM_URL", "redis://localhost:6380")
    )
    monkeypatch.setattr(SchemaMigrator, "APPLIED_MIGRATIONS_KEY", key_prefix)
    runner = CliRunner()

    def invoke(command, *args):
        return runner.invoke(
            om, ["migrate", command, "--migrations-dir", str(tmp_path), *args]
        )

    def stamp(*args):
        result = invoke("stamp", *args)
        assert result.exit_code == 0, result.output
        return result.output

    assert "Stamped 0" in stamp("--all")
    for mid in ("003_last", "001_first", "002_middle"):
        (tmp_path / f"{mid}.py").write_text(
            f"from {BaseSchemaMigration.__module__} import BaseSchemaMigration\n"
            f"class Migration(BaseSchemaMigration):\n"
            f"    migration_id = {mid!r}\n"
            "    def up(self):\n"
            "        raise AssertionError('stamp must not execute migrations')\n"
        )

    for invalid in (["missing"], ["--target", "002_unknown"]):
        error = invoke("stamp", *invalid)
        assert error.exit_code == 1
        assert "not found" in error.output
    assert "Applied: 0" in invoke("status").output

    assert "Stamped 1" in stamp("002_middle")
    status = invoke("status").output
    assert "Pending migrations:\n- 001_first\n- 003_last" in status
    assert "Applied migrations:\n- 002_middle" in status
    assert "Stamped 1" in stamp("--target", "002_middle")
    assert "Stamped 0" in stamp("--target", "002_middle")
    assert "Stamped 1" in stamp("--all")
    assert "Stamped 0" in stamp("--all")
    assert "Pending: 0" in invoke("status").output


@pytest.mark.parametrize(
    "args",
    [[], ["001", "--all"], ["001", "--target", "002"], ["--target", "002", "--all"]],
)
def test_migrate_stamp_requires_one_selector(args):
    result = CliRunner().invoke(om, ["migrate", "stamp", *args])
    assert result.exit_code == 2
    assert "exactly one" in result.output


def test_migrate_status_and_run_and_create_cli():
    with tempfile.TemporaryDirectory() as tmp:
        env = os.environ.copy()
        env["REDIS_OM_MIGRATIONS_DIR"] = tmp
        env["REDIS_OM_URL"] = "redis://localhost:6380?decode_responses=True"

        # status should work with empty directory
        r = subprocess.run(
            [sys.executable, "-m", "aredis_om.cli.main", "migrate", "status"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0
        assert "Schema Migration Status:" in r.stdout

        # run in dry-run mode should succeed even if nothing to run
        r = subprocess.run(
            [
                sys.executable,
                "-m",
                "aredis_om.cli.main",
                "migrate",
                "run",
                "-y",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0

        # create should offer no snapshot if no pending changes
        r = subprocess.run(
            [
                sys.executable,
                "-m",
                "aredis_om.cli.main",
                "migrate",
                "create",
                "test_snap",
                "-y",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0
        assert "No pending schema changes detected" in r.stdout


def test_migrate_rollback_cli_dry_run():
    with tempfile.TemporaryDirectory() as tmp:
        schema_dir = os.path.join(tmp, "schema-migrations")
        os.makedirs(schema_dir, exist_ok=True)
        env = os.environ.copy()
        env["REDIS_OM_MIGRATIONS_DIR"] = tmp
        env["REDIS_OM_URL"] = "redis://localhost:6380?decode_responses=True"

        migration_id = "20240101_000000_test"
        file_path = os.path.join(schema_dir, f"{migration_id}.py")
        with open(file_path, "w") as f:
            f.write("""
from aredis_om.model.migrations.schema import BaseSchemaMigration


class TestSchemaMigration(BaseSchemaMigration):
    migration_id = "20240101_000000_test"
    description = "Test schema migration"

    async def up(self) -> None:
        pass

    async def down(self) -> None:
        pass
""")

        # status should show 1 pending
        r = subprocess.run(
            [sys.executable, "-m", "aredis_om.cli.main", "migrate", "status"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0
        assert "Total migrations: 1" in r.stdout

        # rollback dry-run (not applied yet)
        r = subprocess.run(
            [
                sys.executable,
                "-m",
                "aredis_om.cli.main",
                "migrate",
                "rollback",
                migration_id,
                "--migrations-dir",
                schema_dir,
                "--dry-run",
                "-y",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0
