"""Bounded serial LAMMPS jobs. Only generated EAM/alloy scripts are executable."""

import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Literal

import numpy as np
from ase.data import atomic_numbers
from ase.io import read, write
from pydantic import Field
from pymatgen.io.ase import AseAtomsAdaptor

from . import __version__, modeling, science, store, migrations
from .models import StrictModel

_lock = threading.RLock()
_active = {}
_dispatcher = None
_shutdown = threading.Event()
_owns_dispatcher = False
TERMINAL = {"completed", "unconverged", "failed", "cancelled", "timeout", "interrupted"}


class EngineConfig(StrictModel):
    executable: str = Field(max_length=1000)


class JobInput(StrictModel):
    idempotency_key: str = Field(
        default="", max_length=100, pattern=r"^[A-Za-z0-9_-]*$"
    )
    material_id: str
    task: Literal["static", "relax"] = "relax"
    potential_text: str = Field(min_length=20, max_length=8000000)
    potential_name: str = Field(default="potential.eam.alloy", max_length=120)
    potential_reference: str = Field(min_length=1, max_length=1000)
    ftol: float = Field(default=0.001, ge=1e-8, le=1)
    steps: int = Field(default=500, ge=1, le=3000)
    timeout: int = Field(default=60, ge=5, le=300)


def executable():
    with store.connection() as db:
        row = db.execute(
            "SELECT value FROM settings WHERE key='lammps_executable'"
        ).fetchone()
    local_config = Path(sys.executable).parent / "matpilot-engine.json"
    try:
        local_engine = json.loads(local_config.read_text(encoding="utf-8"))["lammps"]
    except (OSError, ValueError, KeyError):
        local_engine = None
    candidates = [
        row[0] if row else None,
        os.environ.get("MATPILOT_LAMMPS"),
        local_engine,
        str(Path(sys.executable).parent / "engines" / "lammps" / "lmp.exe"),
        shutil.which("lmp"),
        shutil.which("lmp_serial"),
    ]
    for name in candidates:
        if name and Path(name).is_file():
            return str(Path(name).resolve())
    raise ValueError("未配置 LAMMPS。请指定本机串行 lmp/lmp.exe 的完整路径。")


def engine_status():
    try:
        return {"available": True, "executable": executable()}
    except ValueError:
        return {"available": False, "executable": ""}


def configure(payload):
    path = Path(payload.executable).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise ValueError("引擎路径必须是现有可执行文件的绝对路径")
    if os.name == "nt" and path.suffix.lower() != ".exe":
        raise ValueError("Windows 引擎必须为 .exe 文件")
    with _lock, store.connection() as db:
        if db.execute(
            "SELECT 1 FROM analyses WHERE kind='LAMMPS' AND json_extract(result,'$.status') IN ('running','queued') LIMIT 1"
        ).fetchone():
            raise ValueError("任务运行期间不能更换引擎")
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES('lammps_executable',?)",
            (str(path.resolve()),),
        )
    return engine_status()


def validate_potential(text, elements):
    lines = text.splitlines()
    try:
        header = lines[3].split()
        count = int(header[0])
        supported = header[1:]
        if count != len(supported) or not 1 <= count <= 30:
            raise ValueError()
        if any(e not in atomic_numbers for e in supported):
            raise ValueError()
        grid = lines[4].split()
        if (
            len(grid) != 5
            or not 2 <= int(grid[0]) <= 1000000
            or not 2 <= int(grid[2]) <= 1000000
        ):
            raise ValueError()
        if not all(
            np.isfinite(float(grid[i])) and float(grid[i]) > 0 for i in (1, 3, 4)
        ):
            raise ValueError()
    except (ValueError, IndexError):
        raise ValueError(
            "需要标准 setfl / EAM-alloy 势文件；funcfl、FS、MEAM 不受支持"
        ) from None
    units = re.search(r"UNITS:\s*(\S+)", "\n".join(lines[:3]))
    if units and units[1] != "metal":
        raise ValueError("势文件单位必须为 metal")
    if not set(elements) <= set(supported):
        raise ValueError("势文件不支持全部结构元素：" + ", ".join(elements))
    return supported


def update(job_id, result):
    with store.connection() as db:
        db.execute(
            "UPDATE analyses SET result=? WHERE id=? AND kind='LAMMPS'",
            (json.dumps(result, ensure_ascii=False, allow_nan=False), job_id),
        )


def get(job_id):
    record = store.analysis(job_id)
    if record["kind"] != "LAMMPS":
        raise ValueError("不是 LAMMPS 任务")
    return {**record["result"], "analysis_id": job_id}


def recent():
    with store.connection() as db:
        rows = db.execute(
            "SELECT id,name,result,created_at FROM analyses WHERE kind='LAMMPS' ORDER BY created_at DESC,rowid DESC LIMIT 30"
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "created_at": r["created_at"],
            "status": json.loads(r["result"])["status"],
        }
        for r in rows
    ]


def recover():
    if not _owns_dispatcher:
        return
    with _lock, store.connection() as db:
        for row in db.execute(
            "SELECT id,result FROM analyses WHERE kind='LAMMPS'"
        ).fetchall():
            result = json.loads(row["result"])
            if result["status"] not in TERMINAL and row["id"] not in _active:
                result.update(
                    status="interrupted",
                    diagnostic="服务重启，任务已中断；未自动重算。",
                    finished_at=store.now(),
                )
                db.execute(
                    "UPDATE analyses SET result=? WHERE id=?",
                    (json.dumps(result, ensure_ascii=False), row["id"]),
                )


def cancel(job_id):
    with _lock:
        result = get(job_id)
        with store.connection() as db:
            db.execute(
                "UPDATE job_submissions SET cancel_requested=1 WHERE analysis_id=?",
                (job_id,),
            )
            if result["status"] == "queued":
                result.update(
                    status="cancelled",
                    diagnostic="排队任务已取消，未执行引擎",
                    finished_at=store.now(),
                )
                db.execute(
                    "UPDATE analyses SET result=? WHERE id=? AND json_extract(result,'$.status')='queued'",
                    (json.dumps(result, ensure_ascii=False), job_id),
                )
        if job_id in _active:
            _active[job_id][0].set()
    return get(job_id)


def stop_all():
    _shutdown.set()
    with _lock:
        active = list(_active.values())
        for event, _ in active:
            event.set()
    for _, thread in active:
        thread.join(timeout=10)
    if _dispatcher:
        _dispatcher.join(timeout=12)


def start_dispatcher():
    global _dispatcher
    with _lock:
        if _dispatcher and _dispatcher.is_alive():
            return
        _shutdown.clear()
        ready = threading.Event()
        _dispatcher = threading.Thread(target=_dispatch, args=(ready,), daemon=True)
        _dispatcher.start()
    if not ready.wait(10):
        raise ValueError("任务队列初始化超时")


def owns_dispatcher():
    return _owns_dispatcher


def _dispatch(ready):
    global _owns_dispatcher
    try:
        with migrations.migration_lock(store.data_dir(), ".execution.lock", timeout=0):
            _owns_dispatcher = True
            recover()
            ready.set()
            while not _shutdown.is_set():
                with _lock:
                    if not _active:
                        _launch_next()
                _shutdown.wait(0.1)
            while _active:
                with _lock:
                    for event, _ in _active.values():
                        event.set()
                time.sleep(0.1)
            recover()
    except (ValueError, OSError):
        # Another process owns this data directory; its worker consumes our queue.
        ready.set()
    finally:
        _owns_dispatcher = False
        ready.set()


def _launch_next():
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM analyses WHERE kind='LAMMPS' AND json_extract(result,'$.status')='queued' ORDER BY rowid LIMIT 1"
        ).fetchone()
        if not row:
            return
        result = json.loads(row["result"])
        result.update(
            status="running", started_at=store.now(), diagnostic="正在启动引擎"
        )
        db.execute(
            "UPDATE analyses SET result=? WHERE id=?",
            (json.dumps(result, ensure_ascii=False), row["id"]),
        )
    job_id = row["id"]
    params = json.loads(row["parameters"])
    try:
        engine = params["executable"]
        if (
            hashlib.sha256(Path(engine).read_bytes()).hexdigest()
            != params["executable_sha256"]
        ):
            raise ValueError("排队后引擎文件已改变，请重新提交")
        raw = (store.data_dir() / "originals" / params["potential_sha256"]).read_bytes()
        text = raw.decode("utf-8").replace("\r\n", "\n")
        if (
            hashlib.sha256(raw).hexdigest() != params["potential_sha256"]
            and hashlib.sha256(text.encode()).hexdigest() != params["potential_sha256"]
        ):
            raise ValueError("势文件校验失败")
        payload = JobInput(
            **{
                key: value
                for key, value in params.items()
                if key in JobInput.model_fields
            },
            potential_text=text,
        )
        event = threading.Event()
        thread = threading.Thread(
            target=_worker,
            args=(job_id, payload, engine, params["elements"], result, event),
            daemon=True,
        )
        _active[job_id] = (event, thread)
        thread.start()
    except Exception as exc:
        result.update(
            status="failed", diagnostic=str(exc)[:1000], finished_at=store.now()
        )
        update(job_id, result)


def cancellation_requested(job_id):
    with store.connection() as db:
        row = db.execute(
            "SELECT cancel_requested FROM job_submissions WHERE analysis_id=?",
            (job_id,),
        ).fetchone()
    return bool(row and row[0])


def prepare(payload, parent):
    structure = science.as_structure(parent["structure"])
    science.validate_structure(structure)
    if len(structure) > 1000:
        raise ValueError("本地串行任务最多 1000 原子")
    elements = sorted({str(s.specie) for s in structure})
    validate_potential(payload.potential_text, elements)
    atoms = AseAtomsAdaptor.get_atoms(structure)
    output = io.StringIO()
    write(
        output,
        atoms,
        format="lammps-data",
        atom_style="atomic",
        masses=True,
        specorder=elements,
    )
    commands = [
        "units metal",
        "atom_style atomic",
        "boundary p p p",
        "read_data structure.data",
        "pair_style eam/alloy",
        "pair_coeff * * potential.eam.alloy " + " ".join(elements),
        "neighbor 2.0 bin",
        "thermo 1",
        "thermo_style custom step pe fmax fnorm press",
        "thermo_modify format float %.15g flush yes",
    ]
    if payload.task == "relax":
        commands += [
            "min_style cg",
            f"minimize 0.0 {payload.ftol} {payload.steps} {payload.steps*20}",
        ]
    else:
        commands += ["run 0"]
    commands += ["write_data final.data"]
    return elements, {
        "structure.data": output.getvalue(),
        "in.matpilot": "\n".join(commands) + "\n",
    }


def start(payload):
    start_dispatcher()
    request_hash = hashlib.sha256(
        json.dumps(
            payload.model_dump(exclude={"idempotency_key"}), sort_keys=True
        ).encode()
    ).hexdigest()
    key = payload.idempotency_key or uuid.uuid4().hex
    with _lock:
        with store.connection() as db:
            existing = db.execute(
                "SELECT * FROM job_submissions WHERE idempotency_key=?", (key,)
            ).fetchone()
        if existing:
            if existing["request_hash"] != request_hash:
                raise ValueError("同一提交编号不能使用不同参数")
            return get(existing["analysis_id"])
        engine = executable()
        parent = store.get_material(payload.material_id)
        elements, files = prepare(payload, parent)
        potential_hash = hashlib.sha256(payload.potential_text.encode()).hexdigest()
        (store.data_dir() / "originals" / potential_hash).write_bytes(
            payload.potential_text.encode("utf-8")
        )
        params = payload.model_dump(exclude={"potential_text"})
        params.update(
            structure=parent["structure"],
            structure_sha256=modeling.source_snapshot(parent["structure"]),
            potential_sha256=potential_hash,
            executable=engine,
            executable_sha256=hashlib.sha256(Path(engine).read_bytes()).hexdigest(),
            software_version=__version__,
            elements=elements,
        )
        result = {
            "status": "queued",
            "task": payload.task,
            "material_id": parent["id"],
            "formula": parent["formula"],
            "queued_at": store.now(),
            "log": "",
            "files": files,
            "trajectory": [],
            "executed": False,
            "diagnostic": "等待串行任务队列",
            "potential_sha256": potential_hash,
        }
        job_id = "RUN-" + uuid.uuid4().hex[:10].upper()
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM job_submissions WHERE idempotency_key=?", (key,)
            ).fetchone()
            if existing:
                if existing["request_hash"] != request_hash:
                    raise ValueError("同一提交编号不能使用不同参数")
                return get(existing["analysis_id"])
            if (
                db.execute(
                    "SELECT count(*) FROM analyses WHERE kind='LAMMPS' AND json_extract(result,'$.status')='queued'"
                ).fetchone()[0]
                >= 20
            ):
                raise ValueError("最多允许 20 个排队任务")
            db.execute(
                "INSERT INTO analyses VALUES(?,?,?,?,?,?,?)",
                (
                    job_id,
                    "LAMMPS",
                    parent["formula"] + " / " + payload.task,
                    parent["id"],
                    json.dumps(params),
                    json.dumps(result, ensure_ascii=False),
                    store.now(),
                ),
            )
            db.execute(
                "INSERT INTO job_submissions(idempotency_key,request_hash,analysis_id) VALUES(?,?,?)",
                (key, request_hash, job_id),
            )
            store.audit(db, "提交计算任务", job_id, "LAMMPS / queued")
        return {**result, "analysis_id": job_id}


def parse_log(log):
    rows, reading = [], False
    for line in log.splitlines():
        cells = line.split()
        if cells == ["Step", "PotEng", "Fmax", "Fnorm", "Press"]:
            reading = True
            continue
        if reading:
            try:
                values = [float(v) for v in cells]
                if len(values) != 5 or not np.all(np.isfinite(values)):
                    raise ValueError()
                rows.append(
                    dict(
                        zip(
                            [
                                "step",
                                "energy_ev",
                                "fmax_component",
                                "force_norm",
                                "pressure_bar",
                            ],
                            values,
                        )
                    )
                )
            except ValueError:
                reading = False
    reason = re.search(r"Stopping criterion = (.+)", log)
    return rows, reason[1].strip() if reason else ""


def _worker(job_id, payload, engine, elements, result, event):
    process = None
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="matpilot-job-") as folder:
            root = Path(folder)
            for name, content in result["files"].items():
                (root / name).write_text(content, encoding="utf-8")
            (root / "potential.eam.alloy").write_text(
                payload.potential_text, encoding="utf-8"
            )
            log_path = root / "console.log"
            env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            with log_path.open("wb") as stream:
                process = subprocess.Popen(
                    [engine, "-in", "in.matpilot", "-log", "none"],
                    cwd=root,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    env=env,
                    creationflags=flags,
                )
                result["executed"] = True
                while process.poll() is None:
                    if cancellation_requested(job_id):
                        event.set()
                    size = log_path.stat().st_size
                    if (
                        event.is_set()
                        or time.monotonic() - started > payload.timeout
                        or size > 10_000_000
                    ):
                        result["status"] = (
                            "cancelled"
                            if event.is_set()
                            else "timeout" if size <= 10_000_000 else "failed"
                        )
                        result["diagnostic"] = {
                            "cancelled": "用户或服务关闭请求取消",
                            "timeout": "超过任务时间上限",
                            "failed": "日志超过 10 MB 上限",
                        }[result["status"]]
                        process.kill()
                        process.wait(timeout=5)
                        break
                    result["log"] = log_path.read_text(
                        encoding="utf-8", errors="replace"
                    )[-200000:]
                    result["trajectory"], _ = parse_log(result["log"])
                    update(job_id, result)
                    event.wait(0.3)
            result["returncode"] = process.wait(timeout=5)
            result["log"] = log_path.read_text(encoding="utf-8", errors="replace")[
                -1000000:
            ]
            result["engine_version"] = next(
                (
                    line
                    for line in result["log"].splitlines()
                    if line.startswith("LAMMPS (")
                ),
                "未识别",
            )
            result["trajectory"], reason = parse_log(result["log"])
            result["stopping_reason"] = reason
            if result["status"] == "running":
                if (
                    process.returncode != 0
                    or not (root / "final.data").is_file()
                    or not result["trajectory"]
                ):
                    raise ValueError(
                        "引擎未产生完整结果。请检查日志中的 ERROR、势格式及 MANYBODY 支持。"
                    )
                final_text = (root / "final.data").read_text(encoding="utf-8")
                atoms = read(
                    io.StringIO(final_text),
                    format="lammps-data",
                    atom_style="atomic",
                    Z_of_type={
                        i + 1: atomic_numbers[e] for i, e in enumerate(elements)
                    },
                )
                structure = AseAtomsAdaptor.get_structure(atoms)
                science.validate_structure(structure)
                result.update(
                    structure=structure.as_dict(), summary=science.summarize(structure)
                )
                result["files"]["final.data"] = final_text
                converged = (
                    payload.task == "relax"
                    and result["trajectory"][-1]["force_norm"] <= payload.ftol
                )
                result["converged"] = converged if payload.task == "relax" else None
                result["status"] = (
                    "completed"
                    if payload.task == "static" or converged
                    else "unconverged"
                )
                result["diagnostic"] = (
                    "静态能量计算完成（非弛豫）"
                    if payload.task == "static"
                    else (
                        "全局力二范数达到阈值"
                        if converged
                        else "未达到力阈值：" + reason
                    )
                )
    except Exception as exc:
        result.update(status="failed", diagnostic=str(exc)[:1500])
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        result.update(
            finished_at=store.now(),
            elapsed_seconds=round(time.monotonic() - started, 3),
        )
        try:
            update(job_id, result)
        finally:
            with _lock:
                _active.pop(job_id, None)


def save_structure(job_id):
    with _lock:
        result = get(job_id)
        if result.get("saved_material_id"):
            return {"material_id": result["saved_material_id"]}
        if (
            result["status"] not in {"completed", "unconverged"}
            or "structure" not in result
        ):
            raise ValueError("任务尚无可保存的完整结构")
        record = store.add_material(
            result["structure"],
            result["summary"],
            result["formula"] + " / LAMMPS " + result["status"],
            "LAMMPS:" + job_id,
            notes=result["diagnostic"]
            + "；固定晶胞 EAM/alloy。母结构及势哈希保存在任务记录。",
        )
        result["saved_material_id"] = record["id"]
        update(job_id, result)
        return {"material_id": record["id"]}
