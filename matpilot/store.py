"""SQLite persistence, provenance and bounded read-only queries."""

import json
import os
import sqlite3
import uuid
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .runtime import default_data_dir
from . import migrations


def data_dir():
    root = Path(os.environ.get("MATPILOT_DATA", default_data_dir()))
    root.mkdir(parents=True, exist_ok=True)
    (root / "originals").mkdir(exist_ok=True)
    return root


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connection():
    db = sqlite3.connect(data_dir() / "materials.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def initialize():
    with migrations.migration_lock(data_dir()), connection() as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'"
        ).fetchone()
        if exists:
            migrations.version(db)
        elif db.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table'"
        ).fetchone()[0]:
            raise ValueError("Unrecognized database; refusing to modify it.")
        if not exists:
            _initialize_v1()
        migrations.upgrade(db, data_dir())


def _initialize_v1():
    with connection() as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS materials (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, formula TEXT NOT NULL,
                elements TEXT NOT NULL, nsites INTEGER NOT NULL,
                volume REAL NOT NULL, density REAL NOT NULL,
                spacegroup TEXT NOT NULL, band_gap REAL,
                project_id TEXT REFERENCES projects(id), tags TEXT NOT NULL,
                notes TEXT NOT NULL, source TEXT NOT NULL, source_hash TEXT,
                structure TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS material_formula ON materials(formula);
            CREATE INDEX IF NOT EXISTS material_project ON materials(project_id);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
                subject TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL,
                material_id TEXT, parameters TEXT NOT NULL,
                result TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY, value TEXT NOT NULL
            );
        """)
        db.execute("INSERT OR IGNORE INTO settings VALUES ('schema_version','1')")


def audit(db, action, subject, detail=""):
    db.execute(
        "INSERT INTO events(action,subject,detail,created_at) VALUES(?,?,?,?)",
        (action, str(subject), detail, now()),
    )


def decode(row, full=False):
    result = dict(row)
    for key in ("elements", "tags"):
        result[key] = json.loads(result[key])
    if "structure" in result:
        if full:
            result["structure"] = json.loads(result["structure"])
        else:
            del result["structure"]
    return result


def list_materials(query="", element="", project_id="", limit=100, offset=0):
    conditions, args = ["m.deleted_at IS NULL"], []
    if query:
        conditions.append("(m.name LIKE ? OR m.formula LIKE ? OR m.tags LIKE ?)")
        args.extend([f"%{query}%"] * 3)
    if element:
        conditions.append("EXISTS (SELECT 1 FROM json_each(m.elements) WHERE value=?)")
        args.append(element)
    if project_id:
        conditions.append("m.project_id=?")
        args.append(project_id)
    clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with connection() as db:
        total = db.execute(
            "SELECT count(*) FROM materials m" + clause, args
        ).fetchone()[0]
        rows = db.execute(
            "SELECT m.*,p.name AS project_name FROM materials m "
            "LEFT JOIN projects p ON m.project_id=p.id"
            + clause
            + " ORDER BY m.created_at DESC,m.id LIMIT ? OFFSET ?",
            [*args, min(max(limit, 1), 500), max(offset, 0)],
        ).fetchall()
    return {"items": [decode(row) for row in rows], "total": total}


def get_material(material_id):
    with connection() as db:
        row = db.execute(
            "SELECT m.*,p.name AS project_name FROM materials m "
            "LEFT JOIN projects p ON m.project_id=p.id WHERE m.id=? AND m.deleted_at IS NULL",
            (material_id,),
        ).fetchone()
    if row is None:
        raise KeyError("找不到指定材料")
    return decode(row, full=True)


def add_material(
    structure,
    summary,
    name,
    source,
    project_id=None,
    tags=None,
    notes="",
    band_gap=None,
    source_hash=None,
):
    material_id = "MAT-" + uuid.uuid4().hex[:10].upper()
    stamp = now()
    fields = (
        material_id,
        name or summary["formula"],
        summary["formula"],
        json.dumps(summary["elements"]),
        summary["nsites"],
        summary["volume"],
        summary["density"],
        summary["spacegroup"],
        band_gap,
        project_id or None,
        json.dumps(tags or [], ensure_ascii=False),
        notes,
        source,
        source_hash,
        json.dumps(structure),
        stamp,
        stamp,
    )
    with connection() as db:
        db.execute(
            "INSERT INTO materials (id,name,formula,elements,nsites,volume,density,spacegroup,band_gap,project_id,tags,notes,source,source_hash,structure,created_at,updated_at) VALUES ("
            + ",".join(["?"] * 17)
            + ")",
            fields,
        )
        audit(db, "导入材料", material_id, source)
    return get_material(material_id)


def update_material(material_id, values):
    allowed = {"name", "project_id", "tags", "notes", "band_gap"}
    payload = {k: v for k, v in values.items() if k in allowed}
    if not payload:
        return get_material(material_id)
    if "tags" in payload:
        payload["tags"] = json.dumps(payload["tags"], ensure_ascii=False)
    if "project_id" in payload:
        payload["project_id"] = payload["project_id"] or None
    payload["updated_at"] = now()
    with connection() as db:
        cursor = db.execute(
            "UPDATE materials SET "
            + ",".join(f"{key}=?" for key in payload)
            + " WHERE id=? AND deleted_at IS NULL",
            [*payload.values(), material_id],
        )
        if cursor.rowcount == 0:
            raise KeyError("找不到指定材料")
        audit(db, "更新材料", material_id, ", ".join(payload))
    return get_material(material_id)


def delete_material(material_id):
    with connection() as db:
        if (
            db.execute(
                "UPDATE materials SET deleted_at=?,updated_at=? WHERE id=? AND deleted_at IS NULL",
                (now(), now(), material_id),
            ).rowcount
            == 0
        ):
            raise KeyError("找不到指定材料")
        audit(db, "移入回收站", material_id, "原始文件与分析历史保留，可恢复")


def trash():
    with connection() as db:
        return [
            decode(row)
            for row in db.execute(
                "SELECT * FROM materials WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"
            )
        ]


def restore_material(material_id):
    with connection() as db:
        if not db.execute(
            "UPDATE materials SET deleted_at=NULL,updated_at=? WHERE id=? AND deleted_at IS NOT NULL",
            (now(), material_id),
        ).rowcount:
            raise KeyError("找不到回收站材料")
        audit(db, "恢复材料", material_id)
    return get_material(material_id)


def purge_material(material_id, confirmation):
    if confirmation != material_id:
        raise ValueError("永久删除前必须输入完整材料编号")
    with connection() as db:
        if not db.execute(
            "DELETE FROM materials WHERE id=? AND deleted_at IS NOT NULL",
            (material_id,),
        ).rowcount:
            raise KeyError("找不到回收站材料")
        audit(db, "永久删除材料", material_id, "原始文件和分析快照保留；不级联删除")


def original_references(db):
    references = set()
    for row in db.execute(
        "SELECT source_hash FROM materials WHERE source_hash IS NOT NULL"
    ):
        references.add(row[0])
    # Keep every hash appearing in an analysis snapshot, including derived records.
    for row in db.execute("SELECT parameters,result FROM analyses"):
        for value in row:
            references.update(re.findall(r"[a-f0-9]{64}", value))
    return references


def projects():
    with connection() as db:
        rows = db.execute(
            "SELECT p.*,count(m.id) AS material_count FROM projects p "
            "LEFT JOIN materials m ON m.project_id=p.id AND m.deleted_at IS NULL GROUP BY p.id "
            "ORDER BY p.created_at,p.id"
        ).fetchall()
    return [dict(row) for row in rows]


def add_project(name, description=""):
    project_id = "PRJ-" + uuid.uuid4().hex[:8].upper()
    with connection() as db:
        db.execute(
            "INSERT INTO projects VALUES (?,?,?,?)",
            (project_id, name, description, now()),
        )
        audit(db, "创建项目", name)
    return {"id": project_id, "name": name, "description": description}


def save_analysis(kind, name, material_id, parameters, result):
    analysis_id = "RUN-" + uuid.uuid4().hex[:10].upper()
    with connection() as db:
        db.execute(
            "INSERT INTO analyses VALUES (?,?,?,?,?,?,?)",
            (
                analysis_id,
                kind,
                name,
                material_id,
                json.dumps(parameters),
                json.dumps(result, ensure_ascii=False, allow_nan=False),
                now(),
            ),
        )
        audit(db, "完成分析", name, kind)
    return analysis_id


def analyses():
    with connection() as db:
        rows = db.execute(
            "SELECT id,kind,name,material_id,parameters,created_at "
            "FROM analyses ORDER BY created_at DESC,id LIMIT 200"
        ).fetchall()
    return [dict(row) | {"parameters": json.loads(row["parameters"])} for row in rows]


def analysis(analysis_id):
    with connection() as db:
        row = db.execute("SELECT * FROM analyses WHERE id=?", (analysis_id,)).fetchone()
    if row is None:
        raise KeyError("找不到分析记录")
    return dict(row) | {
        "parameters": json.loads(row["parameters"]),
        "result": json.loads(row["result"]),
    }


def events():
    with connection() as db:
        return [
            dict(row)
            for row in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 200")
        ]


def read_query(sql):
    allowed_tables = {"materials", "projects", "analyses", "events"}
    allowed_actions = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }

    def authorize(action, arg1, arg2, database, trigger):
        if action not in allowed_actions:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ and arg1 not in allowed_tables:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and str(arg2).lower() in {
            "load_extension",
            "writefile",
            "readfile",
        }:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    steps = 0

    def progress():
        nonlocal steps
        steps += 1
        return int(steps > 2000)

    with connection() as db:
        db.execute("PRAGMA query_only=ON")
        db.set_authorizer(authorize)
        db.set_progress_handler(progress, 1000)
        cursor = db.execute(sql)
        columns = [col[0] for col in cursor.description or []]
        rows = [list(row) for row in cursor.fetchmany(501)]
    return {"columns": columns, "rows": rows[:500], "truncated": len(rows) > 500}
