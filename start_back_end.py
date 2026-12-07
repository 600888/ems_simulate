"""EMS Simulate 后端入口 - FastAPI 应用

用法:
    python start_back_end.py
    python start_back_end.py --port 8991
    python start_back_end.py --port 8991 --root-dir ./data

Tauri 通过 --port 和 EMS_ROOT_DIR 指定端口与运行目录。
MSI 升级时通过 EMS_MSI_LEGACY_ROOT 提供旧数据的位置。
"""

from __future__ import annotations

import argparse
from configparser import ConfigParser
from configparser import Error as ConfigError
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


def _parse_args() -> argparse.Namespace:
    """解析命令行参数（Tauri sidecar / direct spawn 传入 --port）"""
    parser = argparse.ArgumentParser(description="EMS Simulate Backend")
    parser.add_argument("--port", type=int, default=None, help="服务端口号（缺省时读取 config.ini）")
    parser.add_argument("--root-dir", type=str, default=None, help="数据根目录（优先级低于 EMS_ROOT_DIR 环境变量）")
    return parser.parse_args()


def _get_root_dir(cli_root: str | None) -> Path:
    """Resolve the runtime data root before importing the FastAPI app."""
    if env_root := os.environ.get("EMS_ROOT_DIR"):
        return Path(env_root)
    if cli_root:
        return Path(cli_root)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _bundled_path(name: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / name
    return Path(__file__).resolve().parent / name


def _copy_legacy_path(source: Path, target: Path) -> None:
    if target.exists():
        return
    if source.is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target, copy_function=shutil.copyfile)
    elif source.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def _migrate_msi_runtime(legacy: Path, root: Path) -> None:
    """Copy the legacy data before exposing the new root to normal initialization."""
    if root.exists():
        return
    root.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".msi-migration-", dir=root.parent) as temp:
        staged = Path(temp) / "runtime"
        staged.mkdir()

        def relocate(path: Path, *, sqlite: bool = False) -> str | None:
            source = (legacy / path).resolve()
            if source == legacy or not source.is_relative_to(legacy):
                # Custom storage outside the installation remains in place.
                return str(source) if not path.is_absolute() else None

            relative = source.relative_to(legacy)
            _copy_legacy_path(source, staged / relative)
            if sqlite:
                for suffix in ("-wal", "-shm", "-journal"):
                    _copy_legacy_path(
                        source.with_name(source.name + suffix),
                        (staged / relative).with_name(source.name + suffix),
                    )
            return str(root / relative) if path.is_absolute() else None

        for item in ("data", "config", "upload", "plan"):
            _copy_legacy_path(legacy / item, staged / item)

        legacy_config = legacy / "config.ini"
        if not legacy_config.is_file():
            legacy_config = legacy / "etc" / "config.ini"
        staged_config = staged / "config.ini"
        _copy_legacy_path(legacy_config, staged_config)
        if staged_config.is_file():
            config = ConfigParser(interpolation=None)
            try:
                config.read(staged_config, encoding="utf-8")
            except (ConfigError, UnicodeError):
                pass  # Preserve malformed files for the existing config loader.
            else:
                sqlite_path = config.get("database", "sqlite_path", fallback="")
                if (
                    sqlite_path
                    and config.get("database", "type", fallback="sqlite").lower() == "sqlite"
                    and (relocated := relocate(Path(sqlite_path), sqlite=True))
                ):
                    config.set("database", "sqlite_path", relocated)
                    with staged_config.open("w", encoding="utf-8") as stream:
                        config.write(stream)

        storage_config = staged / "config" / "storage.json"
        if storage_config.is_file():
            try:
                paths = json.loads(storage_config.read_text(encoding="utf-8"))
            except ValueError:
                paths = None
            if isinstance(paths, dict):
                original = paths.copy()
                for key, value in original.items():
                    if isinstance(value, str) and value.strip():
                        path = Path(os.path.expandvars(value.strip())).expanduser()
                        if relocated := relocate(path):
                            paths[key] = relocated
                if paths != original:
                    storage_config.write_text(json.dumps(paths, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # On Windows rename fails if another process has already published the destination.
        try:
            staged.rename(root)
        except FileExistsError:
            if not root.is_dir():
                raise


def _prepare_runtime_root(root_dir: Path) -> None:
    root_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("data", "log", "config", "upload", "plan"):
        (root_dir / sub).mkdir(parents=True, exist_ok=True)
    (root_dir / "data" / "point_csv").mkdir(parents=True, exist_ok=True)

    config_target = root_dir / "config.ini"
    # Web 包的配置与可执行文件同级；桌面 sidecar 仍可使用内置初始配置。
    config_source = (
        Path(sys.executable).resolve().parent / "config.ini"
        if getattr(sys, "frozen", False)
        else _bundled_path("config.ini")
    )
    if not config_source.is_file():
        config_source = _bundled_path("config.ini")
    if not config_target.exists() and config_source.exists():
        config_target.write_bytes(config_source.read_bytes())

    # 首次运行时复制初始数据库
    db_target = root_dir / "data" / "ems.db"
    if not db_target.exists() or db_target.stat().st_size == 0:
        db_source = _bundled_path("data/ems.db")
        if db_source.is_file() and db_source.stat().st_size > 0:
            # Replace atomically so an interrupted first launch cannot leave a
            # partial SQLite file that then survives every later restart.
            db_temp = db_target.with_suffix(".db.tmp")
            db_temp.write_bytes(db_source.read_bytes())
            db_temp.replace(db_target)

    # 首次运行时复制样本点表文件
    point_csv_target = root_dir / "data" / "point_csv"
    point_csv_source = _bundled_path("data/point_csv")
    if point_csv_source.is_dir() and not any(point_csv_target.iterdir()):
        for f in point_csv_source.iterdir():
            if f.is_file():
                (point_csv_target / f.name).write_bytes(f.read_bytes())


def _activate_runtime_config(root_dir: Path):
    """Pin all late imports to one runtime root and load its editable config."""
    resolved_root = root_dir.expanduser().resolve(strict=False)
    os.environ["EMS_ROOT_DIR"] = str(resolved_root)

    from src.config.config import Config, resolve_config_path

    Config.load_config(str(resolve_config_path(resolved_root)))
    return Config


if __name__ == "__main__":
    args = _parse_args()
    root_dir = _get_root_dir(args.root_dir).expanduser().resolve(strict=False)
    if legacy_root := os.environ.get("EMS_MSI_LEGACY_ROOT"):
        _migrate_msi_runtime(Path(legacy_root).resolve(), root_dir)
    _prepare_runtime_root(root_dir)
    if legacy_root:
        os.chdir(root_dir)
    Config = _activate_runtime_config(root_dir)

    # Late imports keep CLI parsing and runtime root setup deterministic.
    from fastapi.staticfiles import StaticFiles
    import uvicorn

    from src.web.app import app

    # 挂载静态文件（前端打包产物）
    static_dir = (
        Path(sys._MEIPASS) / "www"
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
        else Path(__file__).resolve().parent / "www"
    )
    app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")

    uvicorn.run(
        "src.web.app:app",
        host=Config.web_host,
        port=args.port if args.port is not None else Config.web_port,
        log_level="info",
        reload=False,
        # Uvicorn 0.40 creates its own loop, bypassing event-loop policies.
        # aiomqtt needs add_reader/add_writer, unavailable on Windows Proactor.
        loop="asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto",
    )
