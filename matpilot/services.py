"""Shared operations for the web API and MCP tools."""

import os
import re
import hashlib

import numpy as np

import httpx

from . import __version__, measurements, science, store


def seed_demo():
    with store.connection() as db:
        if db.execute("SELECT value FROM settings WHERE key='demo_loaded'").fetchone():
            return {"created": 0, "message": "示例数据已经载入"}
    project = store.add_project(
        "示例晶体研究", "理想晶体模型；晶格参数为演示输入，不代表测量结果。"
    )
    count = 0
    for name, structure, tag in science.sample_structures():
        store.add_material(
            structure.as_dict(),
            science.summarize(structure),
            name,
            "内置理想晶体示例",
            project["id"],
            [tag, "演示"],
            "使用给定晶格参数构建的理想结构。带隙未知，未执行 DFT。",
        )
        count += 1
    with store.connection() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('demo_loaded','1')")
    return {"created": count}


def run_xrd(
    material_id,
    wavelength="CuKa",
    low=10.0,
    high=90.0,
    fwhm=0.15,
    experiment_text="",
    experiment_name="",
    experiment_source="measured",
):
    material = store.get_material(material_id)
    result = science.xrd(material["structure"], wavelength, low, high, fwhm)
    result["material_id"] = material_id
    result["formula"] = material["formula"]
    if experiment_text:
        spectrum = science.spectrum(experiment_text, smooth=1, baseline=False)
        x, y = np.asarray(spectrum["x"]), np.asarray(spectrum["raw"])
        mask = (x >= low) & (x <= high)
        if mask.sum() < 5 or np.max(y[mask]) <= 0:
            raise ValueError("对比谱与模拟范围内至少需 5 个点，且最大强度必须为正")
        result["experiment"] = {
            "x": x[mask].tolist(),
            "raw": y[mask].tolist(),
            "normalized": (y[mask] / np.max(y[mask]) * 100).tolist(),
            "name": experiment_name,
            "source": experiment_source,
            "source_hash": hashlib.sha256(experiment_text.encode("utf-8")).hexdigest(),
        }
    result["analysis_id"] = store.save_analysis(
        "XRD",
        material["formula"] + " 粉末衍射",
        material_id,
        {
            "wavelength": wavelength,
            "low": low,
            "high": high,
            "fwhm": fwhm,
            "experiment_text": experiment_text,
            "experiment_name": experiment_name,
            "experiment_source": experiment_source,
            "software_version": __version__,
            "structure": material["structure"],
        },
        result,
    )
    return result


def demo_workflow():
    seed_demo()
    candidates = store.list_materials(element="Si", limit=500)["items"]
    material = next(
        (
            m
            for m in candidates
            if m["source"] == "内置理想晶体示例" and m["formula"] == "Si"
        ),
        None,
    )
    if material is None:
        name, structure, tag = next(science.sample_structures())
        material = store.add_material(
            structure.as_dict(),
            science.summarize(structure),
            name,
            "内置理想晶体示例",
            tags=[tag, "演示"],
        )
    data = store.get_material(material["id"])
    pattern = science.xrd(data["structure"], fwhm=0.25)
    x = np.asarray(pattern["profile"]["x"])
    y = np.asarray(pattern["profile"]["y"]) + 1.5 + 0.3 * np.sin(x * 4)
    text = "two_theta,intensity\n" + "\n".join(f"{a:.6f},{b:.6f}" for a, b in zip(x, y))
    return run_xrd(
        material["id"],
        experiment_text=text,
        experiment_name="硅合成对比谱（非实测）",
        experiment_source="synthetic",
    )


def run_mechanical(
    name, text, material_id=None, source_name="", source_kind="measured", **parameters
):
    if material_id:
        store.get_material(material_id)
    result = measurements.tensile(text, **parameters)
    result.update(source_kind=source_kind, source_name=source_name)
    source_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    (store.data_dir() / "originals" / source_hash).write_text(text, encoding="utf-8")
    result["analysis_id"] = store.save_analysis(
        "拉伸",
        name,
        material_id,
        {
            **parameters,
            "source_name": source_name,
            "source_kind": source_kind,
            "source_hash": source_hash,
            "software_version": __version__,
        },
        result,
    )
    return result


def run_spectrum(
    name, text, prominence=0.1, smooth=7, baseline=True, parent_analysis_id=None
):
    parent = store.analysis(parent_analysis_id) if parent_analysis_id else None
    result = science.spectrum(text, prominence, smooth, baseline)
    source_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    (store.data_dir() / "originals" / source_hash).write_text(text, encoding="utf-8")
    result["analysis_id"] = store.save_analysis(
        "光谱",
        name,
        parent["material_id"] if parent else None,
        {
            "prominence": prominence,
            "smooth": smooth,
            "baseline": baseline,
            "parent_analysis_id": parent_analysis_id,
            "source_hash": source_hash,
            "software_version": __version__,
        },
        result,
    )
    return result


def mp_request(parameters, api_key=""):
    from .providers import assert_network_allowed

    assert_network_allowed()
    key = api_key.strip() or os.environ.get("MP_API_KEY", "")
    if not key:
        raise ValueError(
            "请填写 Materials Project API 密钥，或设置 MP_API_KEY 环境变量"
        )
    try:
        response = httpx.get(
            "https://api.materialsproject.org/materials/summary/",
            params=parameters,
            headers={"X-API-KEY": key},
            timeout=30,
        )
        response.raise_for_status()
        return response.json().get("data", [])
    except httpx.HTTPStatusError as exc:
        raise ValueError(
            f"Materials Project 返回 HTTP {exc.response.status_code}，请检查密钥与访问权限"
        ) from None
    except (httpx.RequestError, ValueError):
        raise ValueError("无法读取 Materials Project，请检查网络连接") from None


def search_mp(formula, api_key=""):
    if not re.fullmatch(r"[A-Za-z0-9().]{1,80}", formula):
        raise ValueError("化学式格式无效")
    fields = "material_id,formula_pretty,band_gap,energy_above_hull,symmetry"
    return mp_request({"formula": formula, "_fields": fields, "_limit": 30}, api_key)


def import_mp(material_id, api_key=""):
    if not re.fullmatch(r"mp-\d+", material_id):
        raise ValueError("Materials Project 编号无效")
    records = mp_request(
        {
            "material_ids": material_id,
            "_fields": "material_id,structure,formula_pretty,band_gap",
            "_limit": 1,
        },
        api_key,
    )
    if not records:
        raise ValueError("Materials Project 未返回结构")
    record = records[0]
    structure = science.as_structure(record["structure"])
    return store.add_material(
        structure.as_dict(),
        science.summarize(structure),
        record.get("formula_pretty", material_id),
        "Materials Project / " + material_id,
        tags=["MP"],
        band_gap=record.get("band_gap"),
    )


TOOLS = [
    {
        "name": "search_local_materials",
        "label": "检索本地材料",
        "access": "只读",
        "example": {"query": "Si"},
    },
    {
        "name": "get_material",
        "label": "读取材料与结构",
        "access": "只读",
        "example": {"material_id": ""},
    },
    {
        "name": "analyze_structure",
        "label": "分析晶体结构",
        "access": "只读",
        "example": {"material_id": ""},
    },
    {
        "name": "convert_structure",
        "label": "导出结构文本",
        "access": "只读",
        "example": {"material_id": "", "fmt": "cif"},
    },
    {
        "name": "calculate_xrd",
        "label": "模拟粉末 XRD",
        "access": "写入分析记录",
        "example": {"material_id": "", "wavelength": "CuKa", "low": 10, "high": 90},
    },
    {
        "name": "query_local_database",
        "label": "只读 SQL 检索",
        "access": "只读",
        "example": {
            "sql": "SELECT formula, density FROM materials ORDER BY density DESC"
        },
    },
    {
        "name": "search_materials_project",
        "label": "检索 Materials Project",
        "access": "联网",
        "example": {"formula": "Si"},
    },
]


def call_tool(name, arguments):
    from pydantic import validate_call

    from . import modeling

    if name in {
        "fit_xrd",
        "submit_lammps_job",
        "get_task_status",
        "get_analysis_result",
        "get_approval_status",
    }:
        from . import mcp_server

        return validate_call(getattr(mcp_server, name))(**arguments)

    modeling_tools = {
        "build_crystal": (modeling.CrystalInput, modeling.build),
        "edit_crystal": (modeling.EditInput, modeling.edit),
        "measure_geometry": (modeling.MeasureInput, modeling.measure),
        "generate_calculation_inputs": (modeling.EngineInput, modeling.input_package),
    }
    if name in modeling_tools:
        model, action = modeling_tools[name]
        return action(model.model_validate(arguments))

    def search_local_materials(query: str = "", element: str = ""):
        return store.list_materials(query=query, element=element)

    def get_material(material_id: str):
        return store.get_material(material_id)

    def analyze_structure(material_id: str):
        return science.summarize(
            science.as_structure(store.get_material(material_id)["structure"])
        )

    def convert_structure(material_id: str, fmt: str = "cif"):
        text, filename = science.export_structure(
            store.get_material(material_id)["structure"], fmt
        )
        return {"text": text, "filename": filename}

    def calculate_xrd(
        material_id: str, wavelength: str = "CuKa", low: float = 10, high: float = 90
    ):
        return run_xrd(material_id, wavelength, low, high)

    def query_local_database(sql: str):
        return store.read_query(sql)

    def search_materials_project(formula: str):
        return search_mp(formula)

    registry = {
        fn.__name__: fn
        for fn in [
            search_local_materials,
            get_material,
            analyze_structure,
            convert_structure,
            calculate_xrd,
            query_local_database,
            search_materials_project,
        ]
    }
    if name not in registry:
        raise ValueError("工具不存在")
    return validate_call(registry[name])(**arguments)


TOOLS.extend(
    [
        {
            "name": "build_crystal",
            "label": "创建晶体模型",
            "access": "预览；save=true 写入",
            "example": {
                "spacegroup": 225,
                "sites": [{"element": "Cu", "fractional": [0, 0, 0]}],
            },
        },
        {
            "name": "edit_crystal",
            "label": "编辑晶体与缺陷",
            "access": "预览；save=true 写入",
            "example": {"material_id": "", "operation": "vacancy", "site_index": 1},
        },
        {
            "name": "measure_geometry",
            "label": "周期结构几何测量",
            "access": "只读",
            "example": {"material_id": "", "indices": [1, 2]},
        },
        {
            "name": "generate_calculation_inputs",
            "label": "生成计算输入包",
            "access": "写入分析记录；不执行引擎",
            "example": {"material_id": "", "engine": "vasp", "task": "relax"},
        },
        {
            "name": "fit_xrd",
            "label": "申请 XRD 轮廓拟合",
            "access": "人工审批后计算",
            "example": {"analysis_id": "", "parameters": {"shape": "pseudo_voigt"}},
        },
        {
            "name": "submit_lammps_job",
            "label": "申请 LAMMPS 排队计算",
            "access": "人工审批后计算；复用已有势",
            "example": {
                "material_id": "",
                "reference_analysis_id": "",
                "task": "relax",
            },
        },
        {
            "name": "get_task_status",
            "label": "读取计算任务状态",
            "access": "只读",
            "example": {"analysis_id": ""},
        },
        {
            "name": "get_analysis_result",
            "label": "读取分析结果摘要",
            "access": "只读",
            "example": {"analysis_id": ""},
        },
        {
            "name": "get_approval_status",
            "label": "读取审批状态",
            "access": "只读",
            "example": {"request_id": ""},
        },
    ]
)
