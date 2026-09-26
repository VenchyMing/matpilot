"""Checksummed archives; restore never replaces the active database."""

import hashlib
import io
import json
import sqlite3
import stat
import tempfile
import uuid
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath

from . import __version__, migrations, store

MAX_ARCHIVE = 256 * 1024 * 1024
MAX_EXPANDED = 1024 * 1024 * 1024


def digest(content):
    return hashlib.sha256(content).hexdigest()


def create():
    with tempfile.TemporaryDirectory() as temporary:
        target = Path(temporary) / "materials.sqlite3"
        with store.connection() as source, closing(
            sqlite3.connect(target)
        ) as destination:
            source.backup(destination)
        hashes = {}
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, path in [("materials.sqlite3", target)] + [
                ("originals/" + item.name, item)
                for item in (store.data_dir() / "originals").iterdir()
                if item.is_file() and not item.is_symlink()
            ]:
                content = path.read_bytes()
                hashes[name] = digest(content)
                archive.writestr(name, content)
            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "version": __version__,
                        "schema": migrations.SCHEMA_VERSION,
                        "created_at": store.now(),
                        "format": 2,
                        "sha256": hashes,
                    }
                ),
            )
        return output.getvalue()


def validate(content, destination):
    if len(content) > MAX_ARCHIVE:
        raise ValueError("备份文件超过 256 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            names = [item.filename for item in entries]
            if len(entries) > 50000 or len(set(names)) != len(names):
                raise ValueError("备份包含重复条目或过多文件")
            if sum(item.file_size for item in entries) > MAX_EXPANDED:
                raise ValueError("备份解压大小超过 1 GiB")
            for item in entries:
                path = PurePosixPath(item.filename)
                allowed = item.filename in {"manifest.json", "materials.sqlite3"} or (
                    len(path.parts) == 2
                    and path.parts[0] == "originals"
                    and len(path.name) == 64
                    and all(c in "0123456789abcdef" for c in path.name)
                )
                if (
                    not allowed
                    or "\\" in item.filename
                    or stat.S_ISLNK(item.external_attr >> 16)
                ):
                    raise ValueError("备份含非法路径或符号链接")
            if not {"manifest.json", "materials.sqlite3"} <= set(names):
                raise ValueError("备份缺少数据库或清单")
            if archive.getinfo("manifest.json").file_size > 8 * 1024 * 1024:
                raise ValueError("备份清单过大")
            manifest = json.loads(archive.read("manifest.json"))
            if not isinstance(manifest, dict):
                raise ValueError("备份清单格式无效")
            if manifest.get("format") != 2:
                raise ValueError(
                    "此备份没有校验清单；请在旧版中保留原件并重新生成 V1.5 备份"
                )
            hashes = manifest.get("sha256", {})
            if not isinstance(hashes, dict) or set(hashes) != set(names) - {
                "manifest.json"
            }:
                raise ValueError("备份清单不完整")
            for name, expected in hashes.items():
                payload = archive.read(name)
                if digest(payload) != expected:
                    raise ValueError("备份校验失败: " + name)
                path = destination / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
            database = destination / "materials.sqlite3"
            with closing(
                sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
            ) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("备份数据库损坏")
                schema = migrations.version(db)
                if schema != manifest.get("schema"):
                    raise ValueError("备份数据库版本与清单不符")
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("备份包含无效引用")
                counts = {
                    table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("materials", "projects", "analyses")
                }
            return {
                "schema": schema,
                "created_at": manifest.get("created_at"),
                "counts": counts,
                "files": len(hashes),
            }
    except (
        zipfile.BadZipFile,
        KeyError,
        TypeError,
        json.JSONDecodeError,
        sqlite3.Error,
    ) as exc:
        raise ValueError("无法验证备份文件") from exc


def inspect(content):
    with tempfile.TemporaryDirectory() as temporary:
        return validate(content, Path(temporary))


def restore(content):
    root = store.data_dir() / "restored"
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".checking-") as temporary:
        directory = Path(temporary)
        report = validate(content, directory)
        target = root / ("recovered-" + uuid.uuid4().hex[:12])
        target.mkdir()
        for item in directory.iterdir():
            item.rename(target / item.name)
    with store.connection() as db:
        store.audit(db, "恢复备份到新目录", target.name)
    return report | {"directory": str(target), "active_database_changed": False}
