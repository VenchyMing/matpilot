"""Scientific operations backed by pymatgen, ASE and SciPy."""

import csv
import hashlib
import io
import math
import tempfile
import warnings
from pathlib import Path

import numpy as np
from ase.io import write as ase_write
from pymatgen.analysis.diffraction.xrd import XRDCalculator
from pymatgen.core import Lattice, Structure
from pymatgen.io.ase import AseAtomsAdaptor
from pymatgen.io.cif import CifParser, CifWriter
from pymatgen.io.vasp.inputs import Poscar
from pymatgen.io.vasp.outputs import Vasprun
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from scipy.signal import find_peaks, peak_widths, savgol_filter

MAX_ATOMS = 1000


def validate_structure(structure):
    if not 1 <= len(structure) <= MAX_ATOMS:
        raise ValueError(f"原子数必须在 1 至 {MAX_ATOMS} 之间")
    if not structure.is_ordered:
        raise ValueError("当前版本仅支持全占位的有序晶体结构")
    if not np.isfinite(structure.lattice.matrix).all() or structure.volume < 0.01:
        raise ValueError("晶胞矩阵无效或体积过小")
    if not np.isfinite(structure.frac_coords).all():
        raise ValueError("原子坐标必须为有限数值")
    if max(structure.lattice.abc) > 1000:
        raise ValueError("晶胞边长不得超过 1000 Å")
    if len(structure) > 1 and not structure.is_valid(tol=0.1):
        raise ValueError("结构包含重叠原子，请检查坐标")
    return structure


def summarize(structure):
    validate_structure(structure)
    analyzer = SpacegroupAnalyzer(structure, symprec=0.01)
    return {
        "formula": structure.composition.reduced_formula,
        "elements": sorted(str(element) for element in structure.composition.elements),
        "nsites": len(structure),
        "volume": round(structure.volume, 6),
        "density": round(float(structure.density), 6),
        "spacegroup": analyzer.get_space_group_symbol(),
        "spacegroup_number": analyzer.get_space_group_number(),
        "crystal_system": analyzer.get_crystal_system(),
        "lattice": {
            "a": structure.lattice.a,
            "b": structure.lattice.b,
            "c": structure.lattice.c,
            "alpha": structure.lattice.alpha,
            "beta": structure.lattice.beta,
            "gamma": structure.lattice.gamma,
        },
        "matrix": structure.lattice.matrix.tolist(),
        "sites": [
            {
                "element": str(site.specie),
                "fractional": site.frac_coords.tolist(),
                "cartesian": site.coords.tolist(),
            }
            for site in structure
        ],
    }


def parse_structure(content, filename, fmt="auto"):
    if len(content) > 25 * 1024 * 1024:
        raise ValueError("单个文件不能超过 25 MB")
    lower = filename.lower()
    if fmt == "auto":
        fmt = (
            "cif"
            if lower.endswith(".cif")
            else "vasprun" if lower.endswith(".xml") else "poscar"
        )
    gap, messages = None, []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        if fmt == "vasprun":
            if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
                raise ValueError("不支持带有外部实体声明的 XML")
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "vasprun.xml"
                path.write_bytes(content)
                run = Vasprun(path, parse_dos=False, parse_potcar_file=False)
                structure = run.final_structure
                if run.eigenvalues:
                    gap = float(run.eigenvalue_band_properties[0])
                messages.append(
                    f"电子收敛: {run.converged_electronic}; 离子收敛: {run.converged_ionic}"
                )
        else:
            text = content.decode("utf-8-sig")
            if fmt == "cif":
                parser = CifParser.from_str(text)
                blocks = list(parser.as_dict().values())
                structure = parser.parse_structures(primitive=False)[0]
                block = blocks[0]
                if len(blocks) > 1:
                    messages.append("CIF 含多个数据块，本次仅导入第一个可解析结构。")
                if "_atom_site_occupancy" not in block:
                    messages.append(
                        "CIF 未声明原子占位率，解析器按全占位处理，请核对原始数据。"
                    )
                declared = block.get(
                    "_space_group_IT_number", block.get("_symmetry_Int_Tables_number")
                )
                if declared is not None:
                    try:
                        actual = SpacegroupAnalyzer(
                            structure, symprec=0.01
                        ).get_space_group_number()
                        if int(declared) != actual:
                            messages.append(
                                f"声明空间群 {declared} 与坐标推断 {actual} 不一致；请核对对称性及容差。"
                            )
                    except (ValueError, TypeError):
                        messages.append("声明的空间群编号无法识别，请核对 CIF 元数据。")
            elif fmt == "poscar":
                structure = Poscar.from_str(text).structure
            else:
                raise ValueError("仅支持 CIF、POSCAR/CONTCAR 和 vasprun.xml")
        messages.extend(str(w.message)[:500] for w in caught[:10])
    if len(structure) > 1 and len(structure) <= MAX_ATOMS:
        distances = structure.distance_matrix
        np.fill_diagonal(distances, np.inf)
        if distances.min() < 0.6:
            messages.append("最短原子间距小于 0.6 Å，请核对占位、坐标及化学合理性。")
    return {
        "structure": structure.as_dict(),
        "summary": summarize(structure),
        "band_gap": gap,
        "warnings": messages,
        "source_hash": hashlib.sha256(content).hexdigest(),
    }


def as_structure(data):
    return validate_structure(Structure.from_dict(data))


def export_structure(data, fmt):
    structure = as_structure(data)
    if fmt == "cif":
        return str(CifWriter(structure)), "structure.cif"
    if fmt == "poscar":
        return str(Poscar(structure)), "POSCAR"
    if fmt in {"xyz", "lammps-data"}:
        target = io.StringIO()
        atoms = AseAtomsAdaptor.get_atoms(structure)
        options = (
            {"atom_style": "atomic", "masses": True} if fmt == "lammps-data" else {}
        )
        ase_write(target, atoms, format="extxyz" if fmt == "xyz" else fmt, **options)
        return target.getvalue(), "structure.xyz" if fmt == "xyz" else "structure.data"
    raise ValueError("导出格式无效")


def supercell(data, factors):
    if len(factors) != 3 or any(type(n) is not int or n < 1 or n > 8 for n in factors):
        raise ValueError("扩胞倍数必须为三个 1 至 8 的整数")
    structure = as_structure(data)
    if len(structure) * math.prod(factors) > MAX_ATOMS:
        raise ValueError(f"扩胞后原子数不能超过 {MAX_ATOMS}")
    structure.make_supercell(factors)
    return {"structure": structure.as_dict(), "summary": summarize(structure)}


def xrd(data, wavelength="CuKa", low=10.0, high=90.0, fwhm=0.15):
    if isinstance(wavelength, str):
        if wavelength not in {"CuKa", "CuKa1", "CuKa2", "MoKa", "CoKa"}:
            raise ValueError("不支持该辐射源")
    elif (
        isinstance(wavelength, bool)
        or not math.isfinite(wavelength)
        or not 0.3 <= wavelength <= 3
    ):
        raise ValueError("自定义波长须为 0.3 至 3 Å")
    if not math.isfinite(fwhm) or not 0.02 <= fwhm <= 3:
        raise ValueError("仪器高斯展宽 FWHM 须为 0.02 至 3 度")
    if not 1 <= low < high <= 150:
        raise ValueError("2θ 范围须满足 1 ≤ 起点 < 终点 ≤ 150")
    structure = as_structure(data)
    if len(structure) > 200 or structure.volume > 3000:
        raise ValueError("本地 XRD 模拟限制为 200 原子和 3000 Å³，请使用较小晶胞")
    calculator = XRDCalculator(wavelength=wavelength)
    pattern = calculator.get_pattern(structure, two_theta_range=(low, high))
    peaks = [
        {
            "two_theta": round(float(x), 5),
            "intensity": round(float(y), 5),
            "d_spacing": round(float(d), 6),
            "hkl": "; ".join(str(tuple(h["hkl"])) for h in hkls),
        }
        for x, y, d, hkls in zip(pattern.x, pattern.y, pattern.d_hkls, pattern.hkls)
    ]
    # Preserve integrated stick intensities when broadening with a normalized Gaussian.
    x = np.linspace(low, high, int(math.ceil((high - low) / min(0.02, fwhm / 6))) + 1)
    y = np.zeros_like(x)
    sigma = fwhm / math.sqrt(8 * math.log(2))
    for peak in peaks:
        y += (
            peak["intensity"]
            * np.exp(-0.5 * ((x - peak["two_theta"]) / sigma) ** 2)
            / sigma
        )
    if y.max() > 0:
        y *= 100 / y.max()
    return {
        "peaks": peaks,
        "wavelength": wavelength,
        "wavelength_angstrom": calculator.wavelength,
        "fwhm": fwhm,
        "profile": {"x": x.tolist(), "y": y.tolist()},
        "range": [low, high],
        "method": "pymatgen XRDCalculator; constant Gaussian instrumental FWHM; no size, strain or texture model; maximum intensity = 100",
    }


def spectrum(text, prominence=0.1, smooth=7, baseline=True):
    rows = []
    reader = csv.reader(io.StringIO(text))
    for index, row in enumerate(reader):
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) != 2:
            raise ValueError(f"第 {index + 1} 行必须包含两列 x,y")
        try:
            rows.append([float(row[0]), float(row[1])])
        except ValueError:
            if index == 0 and not rows:
                continue
            raise ValueError(f"第 {index + 1} 行含有非数值数据") from None
    if not 5 <= len(rows) <= 20000:
        raise ValueError("光谱必须包含 5 至 20000 个数据点")
    values = np.asarray(rows)
    if not np.isfinite(values).all():
        raise ValueError("光谱中存在 NaN 或无穷大")
    values = values[np.argsort(values[:, 0])]
    x, y = values.T
    if np.any(np.diff(x) <= 0):
        raise ValueError("横坐标不能重复")
    if not 0 < prominence <= 1:
        raise ValueError("相对显著度必须大于 0 且不超过 1")
    if smooth < 1 or smooth > 101 or smooth % 2 == 0 or smooth > len(y):
        raise ValueError("平滑窗口须为不大于点数的 1 至 101 奇数")
    if smooth > 1:
        spacing = np.diff(x)
        if not np.allclose(spacing, np.mean(spacing), rtol=0.01):
            raise ValueError("平滑需要等间距数据；非等间距数据请将窗口设为 1")
        filtered = savgol_filter(y, smooth, min(2, smooth - 1))
    else:
        filtered = y.copy()
    background = (
        np.interp(x, [x[0], x[-1]], [filtered[0], filtered[-1]])
        if baseline
        else np.zeros_like(y)
    )
    corrected = filtered - background
    threshold = max(float(np.ptp(corrected)) * prominence, 1e-12)
    indices, properties = find_peaks(corrected, prominence=threshold)
    widths = peak_widths(corrected, indices, rel_height=0.5) if len(indices) else None
    peaks = []
    for i, index in enumerate(indices):
        left = float(np.interp(widths[2][i], np.arange(len(x)), x))
        right = float(np.interp(widths[3][i], np.arange(len(x)), x))
        peaks.append(
            {
                "position": float(x[index]),
                "height": float(corrected[index]),
                "prominence": float(properties["prominences"][i]),
                "width_half_prominence": right - left,
            }
        )
    return {
        "x": x.tolist(),
        "raw": y.tolist(),
        "baseline": background.tolist(),
        "corrected": corrected.tolist(),
        "peaks": peaks,
        "points": len(x),
        "method": "Savitzky-Golay / endpoint baseline / scipy.find_peaks",
    }


def sample_structures():
    definitions = [
        ("硅", "Si", 5.431, 227, ["Si"], [[0, 0, 0]], "半导体"),
        ("金刚石", "C", 3.567, 227, ["C"], [[0, 0, 0]], "半导体"),
        ("锗", "Ge", 5.658, 227, ["Ge"], [[0, 0, 0]], "半导体"),
        ("铜", "Cu", 3.615, 225, ["Cu"], [[0, 0, 0]], "金属"),
        ("铝", "Al", 4.050, 225, ["Al"], [[0, 0, 0]], "金属"),
        ("铁", "Fe", 2.866, 229, ["Fe"], [[0, 0, 0]], "金属"),
        (
            "氯化钠",
            "NaCl",
            5.640,
            225,
            ["Na", "Cl"],
            [[0, 0, 0], [0.5, 0.5, 0.5]],
            "离子晶体",
        ),
        (
            "氧化镁",
            "MgO",
            4.212,
            225,
            ["Mg", "O"],
            [[0, 0, 0], [0.5, 0.5, 0.5]],
            "氧化物",
        ),
        (
            "钛酸锶",
            "SrTiO3",
            3.905,
            221,
            ["Sr", "Ti", "O"],
            [[0, 0, 0], [0.5, 0.5, 0.5], [0.5, 0.5, 0]],
            "氧化物",
        ),
    ]
    for name, formula, length, group, species, coords, tag in definitions:
        structure = Structure.from_spacegroup(
            group, Lattice.cubic(length), species, coords
        )
        yield name, structure, tag
