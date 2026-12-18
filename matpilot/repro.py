"""Review packs and one-click reproduction for persisted analysis records.

复核包：把一条分析记录的输入、参数、结果与校验值打包成可独立核查的 ZIP。
复现校验：用冻结的参数重新计算，并与库中保存的结果逐字段对比。
复现一致只说明同一软件/依赖环境下计算可重复，不构成科学正确性证明。
"""

import copy
import hashlib
import io
import json
import zipfile

import numpy as np

from . import __version__, measurements, science, store, xrd_fit

# 结果中的易变字段不参与对比（记录编号、耗时等）。
VOLATILE_KEYS = {"analysis_id", "elapsed", "duration", "seconds"}
ATOL = 1e-9
RTOL = 1e-8
MAX_DIFFS = 50


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _original_text(parameters):
    source_hash = parameters.get("source_hash")
    if not source_hash:
        raise ValueError("该记录缺少原始数据校验值，无法复现")
    path = store.data_dir() / "originals" / source_hash
    if not path.exists():
        raise ValueError("原始数据文件缺失，无法复现")
    return path.read_text(encoding="utf-8")


def _recompute_xrd(parameters):
    """重算 XRD 主记录（含可选实验叠图），等价于 run_xrd 的纯计算部分。"""
    structure = parameters["structure"]
    result = science.xrd(
        structure,
        parameters.get("wavelength", "CuKa"),
        parameters.get("low", 10.0),
        parameters.get("high", 90.0),
        parameters.get("fwhm", 0.15),
    )
    result["material_id"] = None  # 与库中记录对齐时忽略材料外键
    experiment_text = parameters.get("experiment_text") or ""
    if experiment_text:
        spectrum = science.spectrum(experiment_text, smooth=1, baseline=False)
        x = np.asarray(spectrum["x"])
        y = np.asarray(spectrum["raw"])
        mask = (x >= parameters.get("low", 10.0)) & (x <= parameters.get("high", 90.0))
        result["experiment"] = {
            "x": x[mask].tolist(),
            "raw": y[mask].tolist(),
            "normalized": (y[mask] / np.max(y[mask]) * 100).tolist(),
            "name": parameters.get("experiment_name", ""),
            "source": parameters.get("experiment_source", "measured"),
            "source_hash": _sha256(experiment_text.encode("utf-8")),
        }
    return result


def recompute(record):
    """按类别重算一条分析记录的结果；不支持的类别明确拒绝。"""
    kind = record["kind"]
    parameters = record["parameters"]
    if kind == "XRD":
        result = _recompute_xrd(parameters)
        if parameters.get("fit_options"):
            base = copy.deepcopy(result)
            base.pop("analysis_id", None)
            options = xrd_fit.FitInput(**parameters["fit_options"])
            result["fit"] = xrd_fit.fit_pattern(base, options)
        return result
    if kind == "拉伸":
        text = _original_text(parameters)
        return measurements.tensile(
            text,
            strain_unit=parameters.get("strain_unit", "fraction"),
            elastic_low=parameters.get("elastic_low", 0.0002),
            elastic_high=parameters.get("elastic_high", 0.0015),
            offset=parameters.get("offset", 0.002),
        )
    if kind == "光谱":
        text = _original_text(parameters)
        return science.spectrum(
            text,
            parameters.get("prominence", 0.1),
            parameters.get("smooth", 7),
            parameters.get("baseline", True),
        )
    if kind == "LAMMPS":
        raise ValueError("真实引擎计算不自动重跑，请在 LAMMPS 任务页重新提交并比对档案")
    raise ValueError(f"类别「{kind}」暂不支持自动复算，可导出复核包人工核对")


def _diff(stored, fresh, path="", diffs=None, stats=None):
    """递归对比两个 JSON 结构，返回差异列表与最大相对偏差。"""
    if diffs is None:
        diffs = []
    if stats is None:
        stats = {"max_abs": 0.0, "max_rel": 0.0, "numeric_compared": 0}
    if isinstance(stored, dict) and isinstance(fresh, dict):
        for key in sorted(set(stored) | set(fresh)):
            if key in VOLATILE_KEYS:
                continue
            if key not in stored:
                diffs.append({"path": f"{path}.{key}", "issue": "原记录缺失该字段"})
            elif key not in fresh:
                diffs.append({"path": f"{path}.{key}", "issue": "复算结果缺失该字段"})
            else:
                _diff(stored[key], fresh[key], f"{path}.{key}", diffs, stats)
    elif isinstance(stored, list) and isinstance(fresh, list):
        if len(stored) != len(fresh):
            diffs.append(
                {"path": path, "issue": f"数组长度不一致：{len(stored)} vs {len(fresh)}"}
            )
        else:
            for i, (a, b) in enumerate(zip(stored, fresh)):
                _diff(a, b, f"{path}[{i}]", diffs, stats)
    elif isinstance(stored, (int, float)) and isinstance(fresh, (int, float)):
        a, b = float(stored), float(fresh)
        if not (np.isfinite(a) and np.isfinite(b)):
            if not (np.isnan(a) and np.isnan(b)):
                diffs.append({"path": path, "issue": "非有限数值不一致"})
        else:
            abs_diff = abs(a - b)
            rel = abs_diff / max(abs(a), 1e-300)
            stats["numeric_compared"] += 1
            stats["max_abs"] = max(stats["max_abs"], abs_diff)
            stats["max_rel"] = max(stats["max_rel"], rel)
            if abs_diff > ATOL and rel > RTOL:
                diffs.append(
                    {"path": path, "issue": f"数值偏差：{a} vs {b}", "abs": abs_diff, "rel": rel}
                )
    elif stored != fresh:
        diffs.append({"path": path, "issue": f"内容不一致：{stored!r} vs {fresh!r}"})
    return diffs, stats


def reproduce(analysis_id):
    """一键复现：重算并对比，结果另存为「复核」记录，不覆盖原记录。"""
    parent = store.analysis(analysis_id)
    if parent["kind"] == "复核":
        raise ValueError("复核记录本身不需要复现，请复核其指向的原始分析")
    stored = {k: v for k, v in parent["result"].items() if k not in VOLATILE_KEYS}
    fresh = recompute(parent)
    fresh = {k: v for k, v in fresh.items() if k not in VOLATILE_KEYS}
    # 材料外键、化学式等上下文字段随记录保存，重算不参与对比
    for key in ("material_id", "formula"):
        stored.pop(key, None)
        fresh.pop(key, None)
    # 光谱/拉伸记录的来源描述字段不参与数值核对
    for key in ("source_kind", "source_name"):
        fresh.pop(key, None)
        stored.pop(key, None)
    diffs, stats = _diff(stored, fresh)
    status = "一致" if not diffs else "存在差异"
    result = {
        "status": status,
        "parent_analysis_id": analysis_id,
        "parent_kind": parent["kind"],
        "diffs": diffs[:MAX_DIFFS],
        "diff_count": len(diffs),
        "numeric_compared": stats["numeric_compared"],
        "max_abs_diff": stats["max_abs"],
        "max_rel_diff": stats["max_rel"],
        "tolerances": {"atol": ATOL, "rtol": RTOL},
        "software_version": __version__,
        "note": "复现一致仅证明同一环境下的计算可重复，不代表科学结论正确；"
        "若升级了软件或依赖后出现差异，请先核对版本记录。",
    }
    record_id = store.save_analysis(
        "复核",
        parent["name"] + " / 复现校验",
        parent["material_id"],
        {
            "parent_analysis_id": analysis_id,
            "software_version": __version__,
            "recorded_software_version": parent["parameters"].get("software_version"),
        },
        result,
    )
    result["analysis_id"] = record_id
    return result


def review_pack(analysis_id):
    """导出复核包 ZIP：参数、结果、原始数据、结构快照与逐文件校验值。"""
    record = store.analysis(analysis_id)
    files = {}
    parameters = record["parameters"]

    files["result.json"] = json.dumps(
        record["result"], ensure_ascii=False, indent=2
    ).encode("utf-8")
    files["parameters.json"] = json.dumps(
        parameters, ensure_ascii=False, indent=2
    ).encode("utf-8")
    if parameters.get("experiment_text"):
        files["originals/experiment.csv"] = parameters["experiment_text"].encode("utf-8")
    if parameters.get("source_hash"):
        path = store.data_dir() / "originals" / parameters["source_hash"]
        if path.exists():
            files["originals/" + parameters["source_hash"]] = path.read_bytes()
    try:
        material = store.get_material(record["material_id"])
        files["material_structure.json"] = json.dumps(
            material["structure"], ensure_ascii=False
        ).encode("utf-8")
    except (KeyError, TypeError):
        pass  # 材料已删除时以 parameters 中的结构快照为准

    manifest = {
        "analysis": {
            "id": record["id"],
            "kind": record["kind"],
            "name": record["name"],
            "created_at": record["created_at"],
        },
        "software_version_recorded": parameters.get("software_version"),
        "software_version_packaging": __version__,
        "files": [
            {"path": name, "sha256": _sha256(data)} for name, data in sorted(files.items())
        ],
        "note": "校验值用于核对文件完整性，不构成对科学结论的保证。",
    }
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode(
        "utf-8"
    )
    files["README.txt"] = (
        "MatPilot 复核包\n"
        "================\n"
        f"分析记录：{record['name']}（{record['id']}，类别 {record['kind']}）\n\n"
        "内容：\n"
        "  manifest.json        记录元信息与逐文件 SHA256 校验值\n"
        "  parameters.json      冻结的运行参数（复算依据）\n"
        "  result.json          库中保存的原始结果\n"
        "  originals/           原始输入数据（如有）\n"
        "  material_structure.json 材料结构快照（如材料仍在库中）\n\n"
        "复核方法：\n"
        "  1. 在 MatPilot 中打开该分析记录，点击「复现校验」自动重算并对比；\n"
        "  2. 或用任意 JSON 阅读器直接核对参数与结果；\n"
        "  3. 文件完整性用 manifest.json 中的 SHA256 逐一核对。\n\n"
        "边界：本包证明数据与计算过程可复核，不证明科学结论正确。\n"
    ).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()
