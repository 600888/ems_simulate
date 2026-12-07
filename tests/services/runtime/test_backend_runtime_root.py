from configparser import ConfigParser
import json
from pathlib import Path
import sys

import pytest

from src.config.config import Config, resolve_config_path
import start_back_end


def test_backend_entry_loop_supports_socket_readers(tmp_path, monkeypatch):
    """Exercise the entry's actual Uvicorn loop factory, required by aiomqtt on Windows."""
    import asyncio
    import runpy
    import socket
    from types import SimpleNamespace

    import uvicorn

    reached = []

    async def probe():
        loop = asyncio.get_running_loop()
        left, right = socket.socketpair()
        ready = loop.create_future()

        def readable():
            loop.remove_reader(left.fileno())
            ready.set_result(left.recv(1))

        try:
            loop.add_reader(left.fileno(), readable)
            right.send(b"1")
            reached.append(await asyncio.wait_for(ready, 1))
        finally:
            loop.remove_reader(left.fileno())
            left.close()
            right.close()

    def run(app, **kwargs):
        factory = uvicorn.Config(app, **kwargs).get_loop_factory()
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(probe())

    monkeypatch.setenv("EMS_ROOT_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["start_back_end.py"])
    monkeypatch.setattr(Config, "load_config", lambda _: None)
    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setitem(sys.modules, "src.web.app", SimpleNamespace(app=SimpleNamespace(mount=lambda *_, **__: None)))
    runpy.run_path(str(Path(start_back_end.__file__)), run_name="__main__")
    assert reached == [b"1"]


def _create_bundle(bundle_dir: Path, database: bytes = b"seed database") -> None:
    (bundle_dir / "data" / "point_csv").mkdir(parents=True)
    (bundle_dir / "config.ini").write_text("[database]\ntype = sqlite\n", encoding="utf-8")
    (bundle_dir / "data" / "ems.db").write_bytes(database)
    (bundle_dir / "data" / "point_csv" / "example.csv").write_text(
        "name,value\nexample,1\n",
        encoding="utf-8",
    )


def test_prepare_runtime_root_copies_bundled_seed_on_first_run(tmp_path, monkeypatch):
    bundle_dir = tmp_path / "bundle"
    runtime_dir = tmp_path / "runtime"
    _create_bundle(bundle_dir)
    monkeypatch.setattr(start_back_end, "_bundled_path", lambda name: bundle_dir / name)

    start_back_end._prepare_runtime_root(runtime_dir)

    assert (runtime_dir / "config.ini").is_file()
    assert (runtime_dir / "data" / "ems.db").read_bytes() == b"seed database"
    assert (runtime_dir / "data" / "point_csv" / "example.csv").is_file()
    for directory in ("log", "config", "upload", "plan"):
        assert (runtime_dir / directory).is_dir()


def test_prepare_runtime_root_preserves_existing_user_database(tmp_path, monkeypatch):
    bundle_dir = tmp_path / "bundle"
    runtime_dir = tmp_path / "runtime"
    _create_bundle(bundle_dir, database=b"new bundled database")
    (runtime_dir / "data").mkdir(parents=True)
    user_database = runtime_dir / "data" / "ems.db"
    user_database.write_bytes(b"existing user database")
    monkeypatch.setattr(start_back_end, "_bundled_path", lambda name: bundle_dir / name)

    start_back_end._prepare_runtime_root(runtime_dir)

    assert user_database.read_bytes() == b"existing user database"


def test_prepare_runtime_root_recovers_empty_database(tmp_path, monkeypatch):
    bundle_dir = tmp_path / "bundle"
    runtime_dir = tmp_path / "runtime"
    _create_bundle(bundle_dir)
    (runtime_dir / "data").mkdir(parents=True)
    empty_database = runtime_dir / "data" / "ems.db"
    empty_database.touch()
    monkeypatch.setattr(start_back_end, "_bundled_path", lambda name: bundle_dir / name)

    start_back_end._prepare_runtime_root(runtime_dir)

    assert empty_database.read_bytes() == b"seed database"
    assert not empty_database.with_suffix(".db.tmp").exists()


def test_prepare_runtime_root_allows_missing_optional_seed_database(tmp_path, monkeypatch):
    bundle_dir = tmp_path / "bundle"
    runtime_dir = tmp_path / "runtime"
    _create_bundle(bundle_dir)
    (bundle_dir / "data" / "ems.db").unlink()
    monkeypatch.setattr(start_back_end, "_bundled_path", lambda name: bundle_dir / name)

    start_back_end._prepare_runtime_root(runtime_dir)

    # DbController creates the SQLite file and schema when the application is
    # imported; runtime-root preparation must not require a prebuilt database.
    assert not (runtime_dir / "data" / "ems.db").exists()


def test_msi_migration_copies_legacy_data_and_keeps_external_storage(tmp_path):
    legacy = tmp_path / "installed"
    runtime = tmp_path / "profile" / "msi"
    original_db = legacy / "custom database" / "ems.db"
    original_db.parent.mkdir(parents=True)
    original_db.write_bytes(b"user database")
    original_db.with_name("ems.db-wal").write_bytes(b"pending changes")
    (legacy / "etc").mkdir()
    (legacy / "etc" / "config.ini").write_text(f"[database]\nsqlite_path = {original_db}\n", encoding="utf-8")
    original_storage = legacy / "config" / "storage.json"
    original_storage.parent.mkdir()
    external_cache = tmp_path / "shared"
    local_cache = legacy / "data" / "point_csv"
    local_cache.mkdir(parents=True)
    (local_cache / "custom.csv").write_text("point,value\n", encoding="utf-8")
    original_paths = {
        "point_table_cache_directory": str(local_cache),
        "iec61850_file_cache_directory": str(external_cache),
    }
    original_storage.write_text(json.dumps(original_paths), encoding="utf-8")
    for directory in ("plan", "upload"):
        (legacy / directory).mkdir()
        (legacy / directory / "user.txt").write_text(directory, encoding="utf-8")

    start_back_end._migrate_msi_runtime(legacy, runtime)

    copied_db = runtime / "custom database" / "ems.db"
    assert copied_db.read_bytes() == original_db.read_bytes()
    assert copied_db.with_name("ems.db-wal").read_bytes() == b"pending changes"
    config = ConfigParser()
    config.read(runtime / "config.ini", encoding="utf-8")
    assert config["database"]["sqlite_path"] == str(copied_db)
    assert json.loads((runtime / "config" / "storage.json").read_text(encoding="utf-8")) == {
        **original_paths,
        "point_table_cache_directory": str(runtime / "data" / "point_csv"),
    }
    assert json.loads(original_storage.read_text(encoding="utf-8")) == original_paths
    assert (runtime / "data" / "point_csv" / "custom.csv").is_file()
    assert (runtime / "plan" / "user.txt").is_file()
    assert (runtime / "upload" / "user.txt").is_file()

    copied_db.write_bytes(b"new user data")
    start_back_end._migrate_msi_runtime(legacy, runtime)
    assert copied_db.read_bytes() == b"new user data"


def test_msi_migration_retries_after_failed_copy(tmp_path, monkeypatch):
    legacy = tmp_path / "installed"
    runtime = tmp_path / "profile" / "msi"
    _create_bundle(legacy, database=b"original database")
    copyfile = start_back_end.shutil.copyfile

    def fail_first_copy(source, target):
        if Path(source).name == "config.ini":
            raise PermissionError("config is temporarily inaccessible")
        return copyfile(source, target)

    with monkeypatch.context() as context:
        context.setattr(start_back_end.shutil, "copyfile", fail_first_copy)
        with pytest.raises(PermissionError, match="temporarily inaccessible"):
            start_back_end._migrate_msi_runtime(legacy, runtime)

    assert not runtime.exists()
    start_back_end._migrate_msi_runtime(legacy, runtime)
    assert (runtime / "data" / "ems.db").read_bytes() == b"original database"


def test_runtime_config_uses_root_config_before_legacy_etc_config(tmp_path):
    root_config = tmp_path / "config.ini"
    legacy_config = tmp_path / "etc" / "config.ini"
    legacy_config.parent.mkdir()
    root_config.write_text("[server]\nport = 9101\n", encoding="utf-8")
    legacy_config.write_text("[server]\nport = 9102\n", encoding="utf-8")

    assert resolve_config_path(tmp_path) == root_config


def test_runtime_config_falls_back_to_legacy_etc_config(tmp_path):
    legacy_config = tmp_path / "etc" / "config.ini"
    legacy_config.parent.mkdir()
    legacy_config.write_text("[server]\nport = 9102\n", encoding="utf-8")

    assert resolve_config_path(tmp_path) == legacy_config


def test_activate_runtime_config_loads_web_host_and_port(tmp_path, monkeypatch):
    (tmp_path / "config.ini").write_text(
        "[server]\nhost = 0.0.0.0\nport = 9103\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(Config, "web_host", "127.0.0.1")
    monkeypatch.setattr(Config, "web_port", 8991)
    monkeypatch.delenv("EMS_ROOT_DIR", raising=False)

    loaded_config = start_back_end._activate_runtime_config(tmp_path)

    assert loaded_config.web_host == "0.0.0.0"
    assert loaded_config.web_port == 9103
    assert Path(start_back_end.os.environ["EMS_ROOT_DIR"]) == tmp_path.resolve()


def test_cli_port_is_optional_so_config_port_can_take_effect(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["start_back_end.py"])

    args = start_back_end._parse_args()

    assert args.port is None


@pytest.mark.parametrize("bundle_name", ["_internal", "_MEI12345"])
def test_frozen_backend_loads_config_beside_executable(tmp_path, monkeypatch, bundle_name):
    package = tmp_path / "package"
    bundle = package / bundle_name
    _create_bundle(bundle)
    (bundle / "config.ini").write_text("[server]\nport = 9101\n", encoding="utf-8")
    root_config = "[server]\nhost = 0.0.0.0\nport = 9104\n[database]\ntype = mysql\n"
    (package / "config.ini").write_text(root_config, encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(package / "ems_simulate"))
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(start_back_end, "__file__", str(bundle / "start_back_end.py"))
    monkeypatch.delenv("EMS_ROOT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Config, "web_host", "127.0.0.1")
    monkeypatch.setattr(Config, "web_port", 8991)
    monkeypatch.setattr(Config, "db_type", "sqlite")

    root = start_back_end._get_root_dir(None)
    start_back_end._prepare_runtime_root(root)
    loaded = start_back_end._activate_runtime_config(root)

    assert root == package
    assert loaded.web_host == "0.0.0.0"
    assert loaded.web_port == 9104
    assert loaded.db_type == "mysql"
    assert (package / "config.ini").read_text(encoding="utf-8") == root_config
    assert (package / "data" / "point_csv" / "example.csv").is_file()


def test_frozen_backend_seeds_custom_root_from_external_config(tmp_path, monkeypatch):
    package = tmp_path / "package"
    package.mkdir()
    config_text = "[server]\nport = 9105\n"
    (package / "config.ini").write_text(config_text, encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(package / "ems_simulate"))
    monkeypatch.setattr(sys, "_MEIPASS", str(package / "_internal"), raising=False)

    runtime = tmp_path / "runtime"
    start_back_end._prepare_runtime_root(runtime)

    assert (runtime / "config.ini").read_text(encoding="utf-8") == config_text
    (runtime / "config.ini").write_text("user configuration", encoding="utf-8")
    start_back_end._prepare_runtime_root(runtime)
    assert (runtime / "config.ini").read_text(encoding="utf-8") == "user configuration"


def test_runtime_root_preserves_environment_and_cli_precedence(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "package" / "ems_simulate"))
    monkeypatch.setenv("EMS_ROOT_DIR", str(tmp_path / "environment"))

    assert start_back_end._get_root_dir(str(tmp_path / "cli")) == tmp_path / "environment"
    monkeypatch.delenv("EMS_ROOT_DIR")
    assert start_back_end._get_root_dir(str(tmp_path / "cli")) == tmp_path / "cli"


def test_source_runtime_root_uses_script_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("EMS_ROOT_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(start_back_end, "__file__", str(tmp_path / "start_back_end.py"))

    assert start_back_end._get_root_dir(None) == tmp_path
