"""Single-phase fixed-intensity profile matching, not Rietveld refinement."""

import copy
import threading
import time
from importlib.metadata import version
from typing import Literal

import numpy as np
from pydantic import Field
from scipy.optimize import least_squares

from . import __version__, store
from .models import StrictModel

_lock = threading.Lock()


class FitInput(StrictModel):
    shape: Literal["gaussian", "lorentzian", "pseudo_voigt"] = "pseudo_voigt"
    background: Literal["constant", "linear"] = "linear"
    max_shift: float = Field(default=0.5, gt=0, le=2)
    initial_shift: float = Field(default=0, ge=-2, le=2)
    initial_fwhm: float = Field(default=0.2, ge=0.02, le=3)
    wavelength_confirmed: bool = False


def profile(x, peaks, shift, width, eta):
    # Unit-area components preserve the relative integrated stick intensities.
    out = np.zeros_like(x, dtype=float)
    for peak in peaks:
        z = (x - peak["two_theta"] - shift) / width
        gaussian = (
            np.sqrt(4 * np.log(2) / np.pi) / width * np.exp(-4 * np.log(2) * z * z)
        )
        lorentzian = 2 / (np.pi * width) / (1 + 4 * z * z)
        out += peak["intensity"] / 100 * ((1 - eta) * gaussian + eta * lorentzian)
    return out


def fit_pattern(result, options):
    started = time.monotonic()
    if not options.wavelength_confirmed:
        raise ValueError("请确认实测谱使用相同波长，横轴为 2θ（度）")
    if abs(options.initial_shift) >= options.max_shift:
        raise ValueError("初始偏移必须严格位于偏移边界内")
    experiment = result.get("experiment")
    if not experiment:
        raise ValueError("请先载入对比谱并计算保存")
    x, raw = np.asarray(experiment["x"]), np.asarray(experiment["raw"])
    if len(x) < 30 or len(x) > 20000 or not result["peaks"]:
        raise ValueError("拟合需要 30–20000 个数据点和至少一个模拟衍射峰")
    if not np.all(np.isfinite(raw)) or np.ptp(raw) <= 0:
        raise ValueError("对比谱强度必须有限且不能为常数")
    if len(result["peaks"]) > 300:
        raise ValueError("当前拟合最多支持 300 个衍射峰，请缩小范围")
    scale = float(np.max(np.abs(raw)))
    y = raw / scale
    t = (x - x.mean()) / np.ptp(x)
    eta_fixed = 1.0 if options.shape == "lorentzian" else 0.0
    variable_eta = options.shape == "pseudo_voigt"
    linear = options.background == "linear"
    eta0 = 0.5 if variable_eta else eta_fixed
    basis = profile(
        x, result["peaks"], options.initial_shift, options.initial_fwhm, eta0
    )
    bg0 = float(np.percentile(y, 10))
    amplitude = max(1e-8, float(np.dot(basis, y - bg0) / np.dot(basis, basis)))
    start = [options.initial_shift, options.initial_fwhm, amplitude, bg0]
    lower = [-options.max_shift, 0.02, 0, -np.inf]
    upper = [options.max_shift, 3, np.inf, np.inf]
    if linear:
        start.append(0)
        lower.append(-np.inf)
        upper.append(np.inf)
    if variable_eta:
        start.append(0.5)
        lower.append(0)
        upper.append(1)

    def components(p):
        if time.monotonic() - started > 30:
            raise ValueError("拟合超过 30 秒，请缩小拟合范围或减少数据点")
        background = p[3] + (p[4] * t if linear else np.zeros_like(t))
        eta = p[-1] if variable_eta else eta_fixed
        calculated = p[2] * profile(x, result["peaks"], p[0], p[1], eta) + background
        return calculated, background, eta

    opt = least_squares(
        lambda p: components(p)[0] - y,
        start,
        bounds=(lower, upper),
        x_scale="jac",
        max_nfev=180,
        ftol=1e-9,
        xtol=1e-9,
        gtol=1e-9,
    )
    calculated, background, eta = components(opt.x)
    fitted = calculated * scale
    residual = raw - fitted
    rp = 100 * np.sum(np.abs(residual)) / np.sum(np.abs(raw))
    rwp = 100 * np.sqrt(np.sum(residual**2) / np.sum(raw**2))
    warnings = [
        "单相固定相对积分强度的轮廓匹配；不精修原子坐标、晶胞、占位、织构或相含量。",
        "恒定 FWHM 不是晶粒尺寸/微应变分离；等权残差不是带计数误差的统计卡方。",
    ]
    if not opt.success:
        warnings.append("优化器未收敛；请勿将该结果作为定量结论。")
    if any(opt.active_mask):
        warnings.append("至少一个参数到达边界；请检查物相、波长、初始偏移和拟合范围。")
    if rwp > 20:
        warnings.append(
            "等权残差较大；请检查杂相、背景、织构、波长和数据范围，优化器收敛不等于物理模型正确。"
        )
    if np.max(np.diff(x)) > opt.x[1] / 3:
        warnings.append("采样间隔相对峰宽偏大，峰宽结果可能不可靠。")
    return {
        "shape": options.shape,
        "background_model": options.background,
        "zero_shift_deg": float(opt.x[0]),
        "fwhm_deg": float(opt.x[1]),
        "lorentz_fraction": float(eta),
        "intensity_scale": float(opt.x[2] * scale),
        "background_center": float(opt.x[3] * scale),
        "background_slope_per_deg": (
            float(opt.x[4] * scale / np.ptp(x)) if linear else 0
        ),
        "x": x.tolist(),
        "observed": raw.tolist(),
        "calculated": fitted.tolist(),
        "background": (background * scale).tolist(),
        "residual": residual.tolist(),
        "rp_percent": float(rp),
        "rwp_equal_weight_percent": float(rwp),
        "rmse": float(np.sqrt(np.mean(residual**2))),
        "weighting": "equal",
        "converged": bool(opt.success),
        "evaluations": opt.nfev,
        "optimizer_message": str(opt.message),
        "warnings": warnings,
        "peak_positions_deg": [
            p["two_theta"] + float(opt.x[0]) for p in result["peaks"]
        ],
    }


def run(analysis_id, options):
    if not _lock.acquire(blocking=False):
        raise ValueError("已有轮廓拟合在运行，请稍后重试")
    try:
        return _run(analysis_id, options)
    finally:
        _lock.release()


def _run(analysis_id, options):
    parent = store.analysis(analysis_id)
    if parent["kind"] != "XRD":
        raise ValueError("只能拟合 XRD 分析记录")
    result = copy.deepcopy(parent["result"])
    result.pop("analysis_id", None)
    result["fit"] = fit_pattern(result, options)
    result["analysis_id"] = store.save_analysis(
        "XRD",
        parent["name"] + " / 轮廓拟合",
        parent["material_id"],
        {
            **parent["parameters"],
            "parent_analysis_id": analysis_id,
            "fit_options": options.model_dump(),
            "software_version": __version__,
            "scipy_version": version("scipy"),
        },
        result,
    )
    return result
