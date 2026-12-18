"""Loopback-only HTTP service and static application."""

import csv
import html
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import zipfile
from contextlib import asynccontextmanager, closing
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (
    __version__,
    figures,
    jobs,
    measurements,
    modeling,
    models,
    science,
    services,
    store,
    xrd_fit,
    backups,
    migrations,
    providers,
    assistant,
    repro,
)
from .runtime import mcp_command


@asynccontextmanager
async def lifespan(app):
    store.initialize()
    jobs.start_dispatcher()
    if jobs.owns_dispatcher():
        assistant.recover()
    yield
    jobs.stop_all()


app = FastAPI(title="MatPilot", version=__version__, lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)


@app.middleware("http")
async def local_requests(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if request.headers.get("x-matpilot") != "1":
            return JSONResponse({"detail": "请求缺少本地客户端标识"}, status_code=403)
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "禁止跨站写入请求"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(KeyError)
async def missing(request, exc):
    return JSONResponse({"detail": str(exc).strip("'")}, status_code=404)


@app.exception_handler(ValueError)
@app.exception_handler(sqlite3.Error)
async def invalid(request, exc):
    return JSONResponse({"detail": str(exc)[:1200]}, status_code=400)


@app.exception_handler(ValidationError)
@app.exception_handler(RequestValidationError)
async def invalid_tool(request, exc):
    return JSONResponse(
        {"detail": "参数验证失败，请检查字段类型、范围和必填项"}, status_code=422
    )


@app.get("/api/ai/config")
def ai_config():
    return providers.public()


@app.post("/api/ai/config")
def save_ai_config(payload: providers.ConfigInput):
    return providers.save(payload)


@app.delete("/api/ai/key")
def forget_ai_key():
    return providers.delete_key()


@app.post("/api/ai/models")
def ai_models():
    return providers.models()


@app.post("/api/ai/test")
def test_ai_connection():
    return providers.test_connection()


@app.get("/api/ai/sessions")
def assistant_sessions():
    return assistant.recent()


@app.post("/api/ai/sessions")
def create_assistant_session(payload: assistant.Scope):
    return assistant.create(payload)


@app.get("/api/ai/sessions/{session_id}")
def assistant_session(session_id: str):
    return assistant.get(session_id)


@app.post("/api/ai/sessions/{session_id}/draft")
def assistant_draft(session_id: str, payload: assistant.Draft):
    return assistant.draft(session_id, payload)


@app.post("/api/ai/sessions/{session_id}/send")
def assistant_send(session_id: str, payload: assistant.Confirmation):
    return assistant.send(session_id, payload)


@app.post("/api/ai/sessions/{session_id}/approve")
def assistant_approve(session_id: str, payload: assistant.Approval):
    return assistant.approve(session_id, payload)


@app.get("/api/ai/audit")
def assistant_audit():
    return assistant.audits()


@app.get("/api/health")
def health():
    return {"application": "MatPilot", "version": __version__, "status": "ok"}


@app.post("/api/shutdown")
def shutdown():
    server = getattr(app.state, "server", None)
    if server is None:
        raise ValueError("此运行模式不支持从界面关闭服务")
    threading.Timer(0.5, lambda: setattr(server, "should_exit", True)).start()
    return {"message": "服务正在关闭"}


@app.get("/api/status")
def status():
    packages = ["pymatgen", "pymatgen-core", "ase", "scipy", "fastapi", "fastmcp"]
    with store.connection() as db:
        check = db.execute("PRAGMA quick_check").fetchone()[0]
    return {
        "version": __version__,
        "database": check,
        "data_dir": str(store.data_dir()),
        "packages": {name: version(name) for name in packages},
        "mp_configured": bool(os.environ.get("MP_API_KEY")),
        "schema_version": migrations.SCHEMA_VERSION,
    }


@app.get("/api/materials")
def materials(
    query: str = "",
    element: str = "",
    project_id: str = "",
    limit: int = 100,
    offset: int = 0,
):
    return store.list_materials(query, element, project_id, limit, offset)


@app.get("/api/materials/export.csv")
def export_csv(query: str = "", element: str = "", project_id: str = ""):
    output = io.StringIO()
    writer = csv.writer(output)
    fields = [
        "id",
        "name",
        "formula",
        "spacegroup",
        "density",
        "volume",
        "band_gap",
        "source",
    ]
    writer.writerow(fields)
    offset = 0
    while True:
        batch = store.list_materials(query, element, project_id, 500, offset)
        for material in batch["items"]:
            values = []
            for field in fields:
                value = material[field]
                if isinstance(value, str) and value.lstrip().startswith(
                    ("=", "+", "-", "@")
                ):
                    value = "'" + value
                values.append(value)
            writer.writerow(values)
        offset += len(batch["items"])
        if offset >= batch["total"]:
            break
    return download(output.getvalue().encode("utf-8-sig"), "materials.csv", "text/csv")


@app.get("/api/materials/{material_id}")
def material(material_id: str):
    record = store.get_material(material_id)
    record["summary"] = science.summarize(science.as_structure(record["structure"]))
    return record


@app.patch("/api/materials/{material_id}")
def edit_material(material_id: str, payload: models.MaterialPatch):
    return store.update_material(material_id, payload.model_dump())


@app.delete("/api/materials/{material_id}")
def remove_material(material_id: str):
    store.delete_material(material_id)
    return {"deleted": material_id}


@app.get("/api/trash")
def trash():
    return store.trash()


@app.post("/api/trash/{material_id}/restore")
def restore_material(material_id: str):
    return store.restore_material(material_id)


@app.post("/api/trash/{material_id}/purge")
def purge_material(material_id: str, payload: dict):
    store.purge_material(material_id, payload.get("confirmation"))
    return {"purged": material_id, "originals_retained": True}


@app.post("/api/backup/inspect")
async def inspect_backup(file: UploadFile = File(...)):
    return backups.inspect(await file.read(backups.MAX_ARCHIVE + 1))


@app.post("/api/backup/restore")
async def restore_backup(file: UploadFile = File(...), confirmed: bool = Form(False)):
    if not confirmed:
        raise ValueError("请先校验并确认恢复到新目录")
    return backups.restore(await file.read(backups.MAX_ARCHIVE + 1))


def download(content, filename, media_type="application/octet-stream"):
    return Response(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/materials/{material_id}/export")
def export(material_id: str, fmt: str = "cif"):
    record = store.get_material(material_id)
    text, filename = science.export_structure(record["structure"], fmt)
    return download(text.encode("utf-8"), filename)


@app.post("/api/import-preview")
async def preview(file: UploadFile = File(...), fmt: str = Form("auto")):
    content = await file.read(25 * 1024 * 1024 + 1)
    try:
        return science.parse_structure(content, file.filename or "POSCAR", fmt)
    except Exception as exc:
        raise ValueError("文件解析失败: " + str(exc)[:800]) from None


@app.post("/api/import")
async def import_file(
    file: UploadFile = File(...),
    fmt: str = Form("auto"),
    name: str = Form(""),
    project_id: str = Form(""),
    tags: str = Form(""),
):
    content = await file.read(25 * 1024 * 1024 + 1)
    if len(name) > 120 or len(tags) > 1000:
        raise ValueError("名称或标签过长")
    filename = Path(file.filename or "POSCAR").name
    try:
        parsed = science.parse_structure(content, filename, fmt)
    except Exception as exc:
        raise ValueError("文件解析失败: " + str(exc)[:800]) from None
    source_path = store.data_dir() / "originals" / parsed["source_hash"]
    source_path.write_bytes(content)
    return store.add_material(
        parsed["structure"],
        parsed["summary"],
        name,
        filename,
        project_id,
        [t.strip() for t in tags.split(",") if t.strip()],
        "\n".join(parsed["warnings"]),
        parsed["band_gap"],
        parsed["source_hash"],
    )


@app.get("/api/projects")
def projects():
    return store.projects()


@app.post("/api/projects")
def create_project(payload: models.ProjectInput):
    return store.add_project(payload.name.strip(), payload.description)


@app.post("/api/demo")
def demo():
    return services.seed_demo()


@app.post("/api/xrd")
def calculate_xrd(payload: models.XrdInput):
    return services.run_xrd(**payload.model_dump())


@app.post("/api/demo/workflow")
def demonstration_workflow():
    return services.demo_workflow()


@app.get("/api/examples/tensile")
def tensile_example():
    return {"text": measurements.example_tensile(), "source_kind": "synthetic"}


@app.post("/api/mechanical")
def mechanical(payload: models.MechanicalInput):
    return services.run_mechanical(**payload.model_dump())


@app.get("/api/analyses/{analysis_id}/figure")
def analysis_figure(
    analysis_id: str,
    fmt: str = "png",
    width: int = 180,
    height: int = 110,
    font_size: int = 10,
    dpi: int = 300,
):
    record = store.analysis(analysis_id)
    content = figures.render(record, fmt, width, height, font_size, dpi)
    return download(
        content,
        f"{analysis_id}.{fmt}",
        "image/png" if fmt == "png" else "image/svg+xml",
    )


@app.post("/api/transform")
def transform(payload: models.TransformInput):
    record = store.get_material(payload.material_id)
    result = science.supercell(record["structure"], payload.factors)
    if payload.save:
        saved = store.add_material(
            result["structure"],
            result["summary"],
            record["name"] + " " + "x".join(map(str, payload.factors)),
            "超胞 / " + record["id"],
            record["project_id"],
            record["tags"],
            "派生自 " + record["id"] + "；带隙需另行计算。",
        )
        result["material_id"] = saved["id"]
    return result


@app.post("/api/spectrum")
def analyze_spectrum(payload: models.SpectrumInput):
    return services.run_spectrum(**payload.model_dump())


@app.post("/api/model/build")
def build_crystal(payload: modeling.CrystalInput):
    return modeling.build(payload)


@app.post("/api/model/edit")
def edit_crystal(payload: modeling.EditInput):
    return modeling.edit(payload)


@app.post("/api/model/measure")
def measure_crystal(payload: modeling.MeasureInput):
    return modeling.measure(payload)


@app.post("/api/model/relax")
def relax_crystal(payload: modeling.RelaxInput):
    return modeling.relax(payload)


@app.post("/api/model/inputs")
def generate_inputs(payload: modeling.EngineInput):
    return modeling.input_package(payload)


@app.get("/api/engine")
def engine_status():
    return jobs.engine_status()


@app.post("/api/engine")
def engine_config(payload: jobs.EngineConfig):
    return jobs.configure(payload)


@app.get("/api/jobs")
def list_jobs():
    return jobs.recent()


@app.post("/api/jobs")
def start_job(payload: jobs.JobInput):
    return jobs.start(payload)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return jobs.get(job_id)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    return jobs.cancel(job_id)


@app.post("/api/jobs/{job_id}/save")
def save_job_structure(job_id: str):
    return jobs.save_structure(job_id)


@app.post("/api/analyses/{analysis_id}/xrd-fit")
def fit_xrd(analysis_id: str, payload: xrd_fit.FitInput):
    return xrd_fit.run(analysis_id, payload)


@app.get("/api/jobs/{job_id}/archive.zip")
def job_archive(job_id: str):
    result = jobs.get(job_id)
    if result["status"] not in jobs.TERMINAL:
        raise ValueError("任务结束后才能导出完整档案")
    record = store.analysis(job_id)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in result["files"].items():
            archive.writestr(name, content)
        archive.writestr("console.log", result["log"])
        archive.writestr(
            "record.json", json.dumps(record, ensure_ascii=False, indent=2)
        )
        potential = (
            store.data_dir() / "originals" / record["parameters"]["potential_sha256"]
        )
        if potential.is_file():
            archive.write(potential, "potential.eam.alloy")
    return download(output.getvalue(), job_id + ".zip", "application/zip")


@app.get("/api/analyses/{analysis_id}/inputs.zip")
def input_archive(analysis_id: str):
    record = store.analysis(analysis_id)
    if record["kind"] != "计算输入":
        raise ValueError("此记录不包含计算输入文件")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in record["result"]["files"].items():
            archive.writestr(name, content)
    return download(output.getvalue(), analysis_id + "-inputs.zip", "application/zip")


@app.get("/api/analyses/{analysis_id}/review-pack.zip")
def review_pack(analysis_id: str):
    return download(
        repro.review_pack(analysis_id), analysis_id + "-review-pack.zip", "application/zip"
    )


@app.post("/api/review-packs/import")
async def import_analysis_review_pack(file: UploadFile = File(...)):
    content = await file.read(repro.MAX_ARCHIVE + 1)
    return repro.import_review_pack(content)


@app.post("/api/analyses/{analysis_id}/reproduce")
def reproduce_analysis(analysis_id: str):
    return repro.reproduce(analysis_id)


@app.post("/api/query")
def query(payload: models.QueryInput):
    return store.read_query(payload.sql)


@app.get("/api/analyses")
def analyses():
    return store.analyses()


@app.get("/api/analyses/{analysis_id}")
def analysis(analysis_id: str):
    return store.analysis(analysis_id)


@app.get("/api/events")
def events():
    return store.events()


@app.get("/api/tools")
def tools():
    return services.TOOLS


@app.post("/api/tools/call")
def tool_call(payload: models.ToolInput):
    return services.call_tool(payload.name, payload.arguments)


@app.get("/api/mcp-config")
def mcp_config():
    command, args = mcp_command()
    return {
        "mcpServers": {
            "matpilot": {
                "command": command,
                "args": args,
                "env": {"MATPILOT_DATA": str(store.data_dir())},
            }
        }
    }


@app.post("/api/mp/search")
def mp_search(payload: models.MpInput):
    return services.search_mp(**payload.model_dump())


@app.post("/api/mp/import")
def mp_import(payload: models.MpImportInput):
    return services.import_mp(**payload.model_dump())


@app.get("/api/report/{material_id}", response_class=HTMLResponse)
def report(material_id: str):
    record = material(material_id)
    escape = lambda value: html.escape(str(value if value is not None else "未记录"))
    labels = {
        "id": "材料编号",
        "formula": "化学式",
        "spacegroup": "空间群",
        "nsites": "原子数",
        "volume": "体积 (Å³)",
        "density": "密度 (g/cm³)",
        "band_gap": "带隙 (eV)",
        "source": "数据来源",
        "source_hash": "原始文件 SHA256",
    }
    rows = "".join(
        f"<tr><th>{label}</th><td>{escape(record[key])}</td></tr>"
        for key, label in labels.items()
    )
    sites = "".join(
        f"<tr><td>{i+1}</td><td>{escape(site['element'])}</td><td>"
        + ", ".join(f"{n:.6f}" for n in site["fractional"])
        + "</td></tr>"
        for i, site in enumerate(record["summary"]["sites"])
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <title>MatPilot 材料报告</title><style>body{{font:15px 'Microsoft YaHei',sans-serif;
    max-width:900px;margin:40px auto;color:#202525}}h1{{font-size:26px}}table{{width:100%;
    border-collapse:collapse}}td,th{{padding:9px;border:1px solid #ddd;text-align:left;
    overflow-wrap:anywhere}}pre{{white-space:pre-wrap}}small{{color:#666}}</style>
    <h1>{escape(record['name'])} 材料报告</h1><p>MatPilot V{__version__} | {store.now()}</p>
    <table>{rows}</table><h2>研究备注</h2><pre>{escape(record['notes'])}</pre>
    <h2>晶格参数</h2><p>{escape(json.dumps(record['summary']['lattice']))}</p>
    <h2>分数坐标</h2><table><tr><th>序号</th><th>元素</th><th>x, y, z</th></tr>{sites}</table>
    <p><small>结构参数由给定晶体结构计算；带隙来自导入数据或人工记录。
    本软件未执行第一性原理能带计算。</small></p></html>"""


@app.get("/api/backup")
def backup():
    return download(backups.create(), "matpilot-backup.zip", "application/zip")


STATIC = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
