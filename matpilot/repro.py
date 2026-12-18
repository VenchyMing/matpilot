"""Review packs and one-click reproduction for persisted analysis records.

复核包：把一条分析记录的输入、参数、结果与校验值打包成可独立核查的 ZIP。
复现校验：用冻结的参数重新计算，并与库中保存的结果逐字段对比。
复现一致只说明同一软件/依赖环境下计算可重复，不构成科学正确性证明。
"""

import copy
import hashlib
import io
import json
import re
import stat
import zipfile
from pathlib import PurePosixPath

import numpy as np

from . import __version__, measurements, science, store, xrd_fit

# 结果中的易变字段不参与对比（记录编号、耗时等）。
VOLATILE_KEYS = {"analysis_id", "elapsed", "duration", "seconds"}
ATOL = 1e-9
RTOL = 1e-8
MAX_DIFFS = 50
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_EXPANDED = 256 * 1024 * 1024
MAX_FILES = 64
SUPPORTED_KINDS = {"XRD", "拉伸", "光谱"}


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _original_text(parameters, supplied=None):
    if supplied is not None:
        return supplied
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


def recompute(record, original_text=None):
    """按类别重算；可由复核包直接提供原文，无需访问原记录所在数据库。"""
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
        text = _original_text(parameters, original_text)
        return measurements.tensile(
            text,
            strain_unit=parameters.get("strain_unit", "fraction"),
            elastic_low=parameters.get("elastic_low", 0.0002),
            elastic_high=parameters.get("elastic_high", 0.0015),
            offset=parameters.get("offset", 0.002),
        )
    if kind == "光谱":
        text = _original_text(parameters, original_text)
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


def _comparison(parent, fresh):
    stored = {k: v for k, v in parent["result"].items() if k not in VOLATILE_KEYS}
    fresh = {k: v for k, v in fresh.items() if k not in VOLATILE_KEYS}
    # 材料外键、化学式等上下文字段随记录保存，重算不参与对比
    for key in ("material_id", "formula"):
        stored.pop(key, None)
        fresh.pop(key, None)
    # 光谱/拉伸记录的来源描述字段不参与数值核对
    for key in ("source_kind", "source_name"):
        fresh.pop(key, None)
        stored.pop(key, None)
    return _diff(stored, fresh)


def _version_check(parameters):
    recorded = parameters.get("software_version")
    if not recorded:
        status = "缺少原版本"
        message = "原记录未保存软件版本，无法核对版本变化。"
    elif recorded == __version__:
        status = "一致"
        message = "原记录与本次复算的软件版本一致。"
    else:
        status = "存在变化"
        message = "检测到软件版本变化；它是差异的待排查因素，但不能据此确定因果关系。"
    return {
        "recorded": recorded,
        "current": __version__,
        "status": status,
        "message": message,
    }


def _save_reproduction(parent, fresh, pack_sha256=None, external_parent_id=None):
    """保存复核结论；版本核对只提供线索，不冒称自动根因归因。"""
    diffs, stats = _comparison(parent, fresh)
    version_check = _version_check(parent["parameters"])
    result = {
        "status": "一致" if not diffs else "存在差异",
        "parent_analysis_id": parent["id"],
        "parent_kind": parent["kind"],
        "diffs": diffs[:MAX_DIFFS],
        "diff_count": len(diffs),
        "numeric_compared": stats["numeric_compared"],
        "max_abs_diff": stats["max_abs"],
        "max_rel_diff": stats["max_rel"],
        "tolerances": {"atol": ATOL, "rtol": RTOL},
        "software_version": __version__,
        "version_check": version_check,
        "note": "复现一致仅证明当前实现下计算可重复，不代表科学结论正确。"
        + version_check["message"],
    }
    parameters = {
        "parent_analysis_id": parent["id"],
        "software_version": __version__,
        "recorded_software_version": parent["parameters"].get("software_version"),
    }
    if pack_sha256:
        parameters["review_pack_sha256"] = pack_sha256
        result["review_pack_sha256"] = pack_sha256
    if external_parent_id:
        parameters["external_parent_analysis_id"] = external_parent_id
        result["external_parent_analysis_id"] = external_parent_id
    record_id = store.save_analysis(
        "复核",
        parent["name"] + " / 复现校验",
        parent.get("material_id"),
        parameters,
        result,
    )
    result["analysis_id"] = record_id
    return result


def reproduce(analysis_id):
    """一键复现：重算并对比，结果另存为「复核」记录，不覆盖原记录。"""
    parent = store.analysis(analysis_id)
    if parent["kind"] == "复核":
        raise ValueError("复核记录本身不需要复现，请复核其指向的原始分析")
    return _save_reproduction(parent, recompute(parent))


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
        "format": 1,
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
        "  1. 在另一台 MatPilot 的「分析记录」页选择本 ZIP，点击「导入并复现」；\n"
        "  2. 或在原记录详情页点击「复现校验」；\n"
        "  3. 也可用 JSON 阅读器核对参数与结果，并用 manifest.json 校验 SHA256。\n\n"
        "边界：本包证明数据与计算过程可复核，不证明科学结论正确。\n"
    ).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _allowed_pack_path(name):
    if name in {
        "manifest.json",
        "parameters.json",
        "result.json",
        "README.txt",
        "material_structure.json",
        "originals/experiment.csv",
    }:
        return True
    path = PurePosixPath(name)
    return (
        len(path.parts) == 2
        and path.parts[0] == "originals"
        and re.fullmatch(r"[a-f0-9]{64}", path.name) is not None
    )


def _json_object(payload, label):
    def reject_constant(value):
        raise ValueError("非有限数值 " + value)

    try:
        value = json.loads(payload, parse_constant=reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(label + "不是有效的 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(label + "必须是 JSON 对象")
    return value


def validate_review_pack(content):
    """只在内存中解包并校验；不向压缩包声明的路径写文件。"""
    if not content:
        raise ValueError("请选择复核包 ZIP")
    if len(content) > MAX_ARCHIVE:
        raise ValueError("复核包超过 64 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            names = [item.filename for item in entries]
            if not entries or len(entries) > MAX_FILES or len(set(names)) != len(names):
                raise ValueError("复核包为空、包含重复条目或文件过多")
            if sum(item.file_size for item in entries) > MAX_EXPANDED:
                raise ValueError("复核包解压大小超过 256 MiB")
            for item in entries:
                if (
                    not _allowed_pack_path(item.filename)
                    or "\\" in item.filename
                    or item.is_dir()
                    or item.flag_bits & 1
                    or stat.S_ISLNK(item.external_attr >> 16)
                ):
                    raise ValueError("复核包包含非法路径、加密条目或符号链接")
            required = {"manifest.json", "parameters.json", "result.json", "README.txt"}
            if not required <= set(names):
                raise ValueError("复核包缺少清单、参数、结果或说明文件")
            payloads = {item.filename: archive.read(item) for item in entries}
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("无法读取复核包 ZIP") from exc

    manifest = _json_object(payloads["manifest.json"], "复核包清单")
    parameters = _json_object(payloads["parameters.json"], "参数文件")
    result = _json_object(payloads["result.json"], "结果文件")
    analysis = manifest.get("analysis")
    if not isinstance(analysis, dict) or any(
        not isinstance(analysis.get(key), str) or not analysis.get(key)
        for key in ("id", "kind", "name")
    ):
        raise ValueError("复核包缺少有效的原记录信息")
    if analysis["kind"] not in SUPPORTED_KINDS:
        raise ValueError(f"类别「{analysis['kind']}」暂不支持导入后自动复算")

    listed = {}
    files = manifest.get("files")
    if not isinstance(files, list):
        raise ValueError("复核包清单格式无效")
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError("复核包清单条目无效")
        name, expected = entry.get("path"), entry.get("sha256")
        if (
            not isinstance(name, str)
            or name in listed
            or not isinstance(expected, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected)
        ):
            raise ValueError("复核包清单包含重复路径或无效校验值")
        listed[name] = expected
    if set(listed) != set(names) - {"manifest.json", "README.txt"}:
        raise ValueError("复核包清单未完整覆盖参数、结果与输入文件")
    for name, expected in listed.items():
        if _sha256(payloads[name]) != expected:
            raise ValueError("复核包完整性校验失败：" + name)

    original_text = None
    source_hash = parameters.get("source_hash")
    if source_hash is not None:
        if not isinstance(source_hash, str) or not re.fullmatch(
            r"[a-f0-9]{64}", source_hash
        ):
            raise ValueError("原始数据校验值格式无效")
        name = "originals/" + source_hash
        if name not in payloads:
            raise ValueError("原始数据缺失或与参数中的 SHA256 不符")
        try:
            original_text = payloads[name].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("原始数据不是有效的 UTF-8 文本") from exc
        if _sha256(payloads[name]) != source_hash:
            # 兼容旧版 Windows 文本写入产生的 CRLF；只允许规范化换行符。
            original_text = original_text.replace("\r\n", "\n").replace("\r", "\n")
            if _sha256(original_text.encode("utf-8")) != source_hash:
                raise ValueError("原始数据缺失或与参数中的 SHA256 不符")
        payloads[name] = original_text.encode("utf-8")
    if analysis["kind"] in {"拉伸", "光谱"} and original_text is None:
        raise ValueError("该复核包缺少复算所需的原始文本")

    experiment_text = parameters.get("experiment_text") or ""
    if not isinstance(experiment_text, str):
        raise ValueError("XRD 实验文本参数无效")
    if experiment_text:
        experiment = payloads.get("originals/experiment.csv")
        if experiment is None or experiment != experiment_text.encode("utf-8"):
            raise ValueError("XRD 实验文本与复核包原始文件不一致")

    return {
        "analysis": analysis,
        "parameters": parameters,
        "result": result,
        "original_text": original_text,
        "payloads": payloads,
        "pack_sha256": _sha256(content),
        "files_verified": len(listed),
    }


def import_review_pack(content):
    """从 ZIP 独立复算，再导入外部记录和复核结论；不读取原机器数据库。"""
    pack = validate_review_pack(content)
    parameters = pack["parameters"]
    fresh = recompute(
        {"kind": pack["analysis"]["kind"], "parameters": parameters},
        original_text=pack["original_text"],
    )

    # 内容已经验证，按哈希重建原始数据；XRD 对比文本也另存哈希副本。
    originals = {}
    source_hash = parameters.get("source_hash")
    if source_hash:
        originals[source_hash] = pack["payloads"]["originals/" + source_hash]
    if parameters.get("experiment_text"):
        payload = pack["payloads"]["originals/experiment.csv"]
        originals[_sha256(payload)] = payload
    for digest, payload in originals.items():
        (store.data_dir() / "originals" / digest).write_bytes(payload)

    imported_parameters = copy.deepcopy(parameters)
    imported_parameters["imported_from"] = {
        "analysis_id": pack["analysis"]["id"],
        "created_at": pack["analysis"].get("created_at"),
        "pack_sha256": pack["pack_sha256"],
        "imported_at": store.now(),
        "integrity": "逐文件 SHA256 通过",
    }
    imported_id = store.save_analysis(
        pack["analysis"]["kind"],
        (pack["analysis"]["name"] + " / 外部复核导入")[:120],
        None,
        imported_parameters,
        pack["result"],
    )
    imported = store.analysis(imported_id)
    check = _save_reproduction(
        imported,
        fresh,
        pack_sha256=pack["pack_sha256"],
        external_parent_id=pack["analysis"]["id"],
    )
    return {
        "imported_analysis_id": imported_id,
        "external_analysis_id": pack["analysis"]["id"],
        "integrity": "通过",
        "files_verified": pack["files_verified"],
        "pack_sha256": pack["pack_sha256"],
        "check": check,
    }
