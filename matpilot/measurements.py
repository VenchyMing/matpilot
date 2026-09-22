"""Engineering stress-strain analysis with explicit units and fit intervals."""

import csv
import io

import numpy as np
from scipy.stats import linregress


def tensile(
    text, strain_unit="fraction", elastic_low=0.0002, elastic_high=0.0015, offset=0.002
):
    rows = []
    for index, row in enumerate(csv.reader(io.StringIO(text.lstrip("\ufeff")))):
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) != 2:
            raise ValueError(f"第 {index + 1} 行须为两列：工程应变、工程应力 MPa")
        try:
            rows.append([float(value) for value in row])
        except ValueError:
            if index == 0:
                continue
            raise ValueError(f"第 {index + 1} 行含非数值数据") from None
    if not 8 <= len(rows) <= 20000:
        raise ValueError("需要 8 至 20000 个应力应变数据点")
    values = np.asarray(rows)
    if not np.isfinite(values).all():
        raise ValueError("数据含 NaN 或无穷大")
    strain, stress = values.T
    if strain_unit == "percent":
        strain = strain / 100
    if np.any(np.diff(strain) <= 0) or strain.min() < 0 or np.any(stress < 0):
        raise ValueError("请提供非负且应变严格递增的单调拉伸段；卸载或循环数据须先分段")
    if not 0 <= elastic_low < elastic_high <= 1 or not 0 < offset <= 0.05:
        raise ValueError("弹性拟合区间或偏移应变无效")
    mask = (strain >= elastic_low) & (strain <= elastic_high)
    if mask.sum() < 3:
        raise ValueError("弹性区间至少需要 3 个点，请调整起止应变")
    fit = linregress(strain[mask], stress[mask])
    if not np.isfinite([fit.slope, fit.intercept, fit.rvalue]).all() or fit.slope <= 0:
        raise ValueError("拟合斜率必须为正，请检查应力单位和弹性区间")
    offset_line = fit.slope * (strain - offset) + fit.intercept
    difference = stress - offset_line
    # Interpolate the first descending intersection after the selected elastic interval.
    crossings = np.where(
        (difference[:-1] >= 0) & (difference[1:] < 0) & (strain[:-1] >= elastic_high)
    )[0]
    yield_point = None
    if len(crossings):
        i = crossings[0]
        fraction = difference[i] / (difference[i] - difference[i + 1])
        yield_point = {
            "strain": float(strain[i] + fraction * (strain[i + 1] - strain[i])),
            "stress_mpa": float(stress[i] + fraction * (stress[i + 1] - stress[i])),
        }
    warnings = []
    if fit.rvalue**2 < 0.995:
        warnings.append(
            "弹性段线性拟合 R² 小于 0.995，请核对拟合区间、预载和引伸计数据。"
        )
    if yield_point is None:
        warnings.append("数据范围内未找到偏移线交点，未报告屈服强度。")
    warnings.append(
        "末端应变是最后一个采样点的工程应变，不等同于断后伸长率；未按试验标准作合格判定。"
    )
    return {
        "x": strain.tolist(),
        "raw": stress.tolist(),
        "elastic_line": (fit.slope * strain + fit.intercept).tolist(),
        "offset_line": offset_line.tolist(),
        "elastic_interval": [elastic_low, elastic_high],
        "modulus_gpa": float(fit.slope / 1000),
        "elastic_r_squared": float(fit.rvalue**2),
        "intercept_mpa": float(fit.intercept),
        "yield_point": yield_point,
        "offset": offset,
        "uts_mpa": float(stress.max()),
        "strain_at_uts": float(strain[np.argmax(stress)]),
        "last_strain_percent": float(strain[-1] * 100),
        "warnings": warnings,
        "method": "Engineering stress (MPa) vs strain; scipy.stats.linregress on user-selected interval; interpolated offset-line intersection",
    }


def example_tensile():
    strain = np.linspace(0, 0.18, 1801)
    stress = np.where(
        strain <= 0.0015,
        strain * 200000,
        300 + 150 * (1 - np.exp(-(strain - 0.0015) * 18)),
    )
    return "strain,stress_mpa\n" + "\n".join(
        f"{x:.6f},{y:.6f}" for x, y in zip(strain, stress)
    )
