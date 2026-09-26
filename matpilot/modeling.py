"""Validated crystal modeling and bounded, explicitly identified engine adapters."""

import hashlib
import io
import json
import math
import threading
import time
from importlib.metadata import version
from typing import Annotated, Literal

import numpy as np
from ase.calculators.emt import EMT
from ase.io import write as ase_write
from ase.io.espresso import write_espresso_in
from ase.optimize import FIRE
from pymatgen.core import Element, Lattice, Structure
from pymatgen.core.surface import SlabGenerator
from pymatgen.io.ase import AseAtomsAdaptor
from pymatgen.io.vasp.inputs import Incar, Kpoints, Poscar
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pydantic import Field

from . import __version__, science, store
from .models import StrictModel

Coordinate = Annotated[float, Field(ge=-100, le=100)]
SmallInt = Annotated[int, Field(strict=True, ge=1, le=8)]
_relax_lock = threading.Lock()


class Cell(StrictModel):
    a: float = Field(default=3.615, ge=0.5, le=100)
    b: float = Field(default=3.615, ge=0.5, le=100)
    c: float = Field(default=3.615, ge=0.5, le=100)
    alpha: float = Field(default=90, ge=10, le=170)
    beta: float = Field(default=90, ge=10, le=170)
    gamma: float = Field(default=90, ge=10, le=170)


class Site(StrictModel):
    element: str = Field(min_length=1, max_length=2)
    fractional: list[Coordinate] = Field(min_length=3, max_length=3)


class CrystalInput(StrictModel):
    name: str = Field(default="新建晶体", min_length=1, max_length=120)
    cell: Cell = Field(default_factory=Cell)
    spacegroup: int = Field(default=1, ge=1, le=230, strict=True)
    sites: list[Site] = Field(min_length=1, max_length=64)
    project_id: str | None = None
    save: bool = False


class EditInput(StrictModel):
    material_id: str
    operation: Literal[
        "site",
        "vacancy",
        "insert",
        "cell",
        "supercell",
        "primitive",
        "conventional",
        "slab",
    ]
    site_index: int = Field(default=1, ge=1, le=1000, strict=True)
    site: Site | None = None
    cell: Cell | None = None
    factors: list[SmallInt] = Field(
        default_factory=lambda: [2, 2, 2], min_length=3, max_length=3
    )
    miller: list[Annotated[int, Field(strict=True, ge=-3, le=3)]] = Field(
        default_factory=lambda: [1, 1, 1], min_length=3, max_length=3
    )
    slab_size: float = Field(default=10, ge=2, le=40)
    vacuum: float = Field(default=15, ge=5, le=50)
    shift: float = Field(default=0, ge=0, lt=1)
    save: bool = False


class MeasureInput(StrictModel):
    material_id: str
    indices: list[Annotated[int, Field(strict=True, ge=1, le=1000)]] = Field(
        min_length=2, max_length=3
    )


class RelaxInput(StrictModel):
    material_id: str
    fmax: float = Field(default=0.03, ge=0.005, le=0.5)
    steps: int = Field(default=80, ge=1, le=150, strict=True)


class EngineInput(StrictModel):
    material_id: str
    engine: Literal["vasp", "qe", "lammps"] = "vasp"
    task: Literal["static", "relax"] = "relax"
    kmesh: list[Annotated[int, Field(strict=True, ge=1, le=24)]] = Field(
        default_factory=lambda: [4, 4, 4], min_length=3, max_length=3
    )
    cutoff_ev: float = Field(default=520, ge=100, le=2000)
    potential: str = Field(default="", max_length=80, pattern=r"^[A-Za-z0-9_.-]*$")


def cell_lattice(cell):
    values = cell.model_dump()
    angles = np.radians([values[k] for k in ("alpha", "beta", "gamma")])
    ca, cb, cg = np.cos(angles)
    if 1 + 2 * ca * cb * cg - ca**2 - cb**2 - cg**2 < 1e-5:
        raise ValueError("晶胞夹角不能构成有效的三维晶格")
    return Lattice.from_parameters(**values)


def element(symbol):
    if not Element.is_valid_symbol(symbol):
        raise ValueError("无效元素符号: " + symbol)
    return symbol


def geometry(structure):
    atoms = AseAtomsAdaptor.get_atoms(structure)
    # MIC includes periodic images, including self-images for one-atom cells.
    from ase.neighborlist import neighbor_list

    lengths = neighbor_list("d", atoms, 0.8)
    warnings = []
    if len(lengths):
        warnings.append(
            f"存在小于 0.8 Å 的周期原子间距（最小 {min(lengths):.4f} Å），请检查模型。"
        )
    return warnings


def source_snapshot(structure):
    return hashlib.sha256(json.dumps(structure, sort_keys=True).encode()).hexdigest()


def finish(structure, name, parameters, parent=None, save=False, extra=None):
    science.validate_structure(structure)
    result = {
        "structure": structure.as_dict(),
        "summary": science.summarize(structure),
        "warnings": geometry(structure),
        **(extra or {}),
    }
    if save:
        snapshot = parent["structure"] if parent else None
        parameters = {
            **parameters,
            "software_version": __version__,
            "pymatgen_version": version("pymatgen"),
            "parent_material_id": parent["id"] if parent else None,
            "parent_structure": snapshot,
            "parent_sha256": source_snapshot(snapshot) if snapshot else None,
        }
        saved = store.add_material(
            result["structure"],
            result["summary"],
            name[:120],
            "建模 / " + (parent["id"] if parent else "参数创建"),
            parent["project_id"] if parent else parameters.get("project_id"),
            ["派生结构"] if parent else ["自建模型"],
            "建模参数和母结构快照见分析记录。结构创建不代表能量已收敛；带隙未知。",
        )
        result["material_id"] = saved["id"]
        result["analysis_id"] = store.save_analysis(
            "建模", name[:120], saved["id"], parameters, result
        )
    return result


def build(payload: CrystalInput):
    lattice = cell_lattice(payload.cell)
    species = [element(s.element) for s in payload.sites]
    structure = Structure.from_spacegroup(
        payload.spacegroup, lattice, species, [s.fractional for s in payload.sites]
    )
    return finish(
        structure, payload.name, payload.model_dump(exclude={"save"}), save=payload.save
    )


def edit(payload: EditInput):
    parent = store.get_material(payload.material_id)
    structure = science.as_structure(parent["structure"])
    operation = payload.operation
    if operation in {"site", "vacancy"} and payload.site_index > len(structure):
        raise ValueError("原子编号超出母结构范围")
    if operation in {"site", "insert"}:
        if payload.site is None:
            raise ValueError("请提供元素和分数坐标")
        symbol = element(payload.site.element)
        if operation == "site":
            structure.replace(payload.site_index - 1, symbol, payload.site.fractional)
        else:
            structure.append(symbol, payload.site.fractional, validate_proximity=True)
    elif operation == "vacancy":
        if len(structure) == 1:
            raise ValueError("不能删除结构中的最后一个原子")
        structure.remove_sites([payload.site_index - 1])
    elif operation == "cell":
        if payload.cell is None:
            raise ValueError("请提供晶胞参数")
        structure.lattice = cell_lattice(payload.cell)
    elif operation == "supercell":
        structure = science.as_structure(
            science.supercell(structure.as_dict(), payload.factors)["structure"]
        )
    elif operation in {"primitive", "conventional"}:
        analyzer = SpacegroupAnalyzer(structure, symprec=0.01)
        structure = (
            analyzer.get_primitive_standard_structure()
            if operation == "primitive"
            else analyzer.get_conventional_standard_structure()
        )
    elif operation == "slab":
        if not any(payload.miller):
            raise ValueError("Miller 指数不能全部为 0")
        if len(structure) > 100:
            raise ValueError("切面母结构最多 100 个原子，请先转换为较小晶胞")
        generator = SlabGenerator(
            structure,
            tuple(payload.miller),
            payload.slab_size,
            payload.vacuum,
            center_slab=True,
            primitive=False,
        )
        a, b, c = generator.oriented_unit_cell.lattice.matrix
        normal = np.cross(a, b)
        height = abs(np.dot(c, normal / np.linalg.norm(normal)))
        estimated = len(generator.oriented_unit_cell) * math.ceil(
            payload.slab_size / height
        )
        if estimated > science.MAX_ATOMS:
            raise ValueError("切面结果超过 1000 个原子，请降低层厚或 Miller 指数")
        slab = generator.get_slab(shift=payload.shift)
        # Store an ordinary periodic Structure; slab parameters live in provenance.
        structure = Structure(
            slab.lattice, slab.species, slab.frac_coords, to_unit_cell=True
        )
    labels = {
        "site": "原子编辑",
        "insert": "间隙原子",
        "vacancy": "空位",
        "cell": "晶胞编辑",
        "supercell": "超胞",
        "primitive": "原胞",
        "conventional": "常规胞",
        "slab": "表面",
    }
    return finish(
        structure,
        parent["name"] + " / " + labels[operation],
        payload.model_dump(exclude={"save"}),
        parent,
        payload.save,
    )


def measure(payload: MeasureInput):
    structure = science.as_structure(
        store.get_material(payload.material_id)["structure"]
    )
    indices = [i - 1 for i in payload.indices]
    if len(set(indices)) != len(indices) or max(indices) >= len(structure):
        raise ValueError("请选择两个或三个不同且有效的原子编号")
    atoms = AseAtomsAdaptor.get_atoms(structure)
    value = (
        atoms.get_distance(*indices, mic=True)
        if len(indices) == 2
        else atoms.get_angle(*indices, mic=True)
    )
    if not np.isfinite(value):
        raise ValueError("原子重合，无法测量")
    return {
        "indices": payload.indices,
        "value": float(value),
        "unit": "Å" if len(indices) == 2 else "°",
        "method": "ASE minimum-image convention; angle vertex = second atom",
    }


def relax(payload: RelaxInput):
    parent = store.get_material(payload.material_id)
    structure = science.as_structure(parent["structure"])
    symbols = {s.specie.symbol for s in structure}
    if len(symbols) != 1 or not symbols <= {"Al", "Cu", "Ag", "Au", "Ni", "Pd", "Pt"}:
        raise ValueError(
            "本地 EMT 演示仅接受 Al、Cu、Ag、Au、Ni、Pd、Pt 的单元素金属；其他体系请导出至外部引擎"
        )
    if len(structure) > 128 or min(structure.lattice.abc) < 2:
        raise ValueError("本地弛豫限 128 原子，晶胞边长至少 2 Å")
    if geometry(structure):
        raise ValueError("存在过近原子，请先检查模型")
    if not _relax_lock.acquire(blocking=False):
        raise ValueError("已有本地弛豫正在运行，请稍后再试")
    try:
        atoms = AseAtomsAdaptor.get_atoms(structure)
        atoms.calc = EMT()
        trajectory = []
        started = time.monotonic()
        optimizer = FIRE(atoms, logfile=None)

        def record():
            forces = atoms.get_forces()
            energy = float(atoms.get_potential_energy())
            force = float(np.linalg.norm(forces, axis=1).max())
            if not np.isfinite([energy, force]).all():
                raise ValueError("计算出现非有限数值，结果未保存")
            trajectory.append(
                {
                    "step": optimizer.nsteps,
                    "energy_ev": energy,
                    "fmax_ev_angstrom": force,
                }
            )

        optimizer.attach(record)
        converged = False
        for converged in optimizer.irun(fmax=payload.fmax, steps=payload.steps):
            if time.monotonic() - started > 30:
                break
        converged = bool(trajectory[-1]["fmax_ev_angstrom"] < payload.fmax)
        result = finish(
            AseAtomsAdaptor.get_structure(atoms),
            parent["name"] + " / EMT 弛豫",
            {
                **payload.model_dump(),
                "engine": "ASE EMT",
                "ase_version": version("ase"),
                "cell_fixed": True,
            },
            parent,
            True,
            {
                "optimization": {
                    "converged": converged,
                    "trajectory": trajectory,
                    "engine": "ASE EMT / FIRE",
                    "cell_fixed": True,
                    "status": "converged" if converged else "not_converged",
                    "note": "经验势演示；固定晶胞，仅优化原子位置，不能替代 DFT 或验证材料稳定性。",
                }
            },
        )
        return result
    finally:
        _relax_lock.release()


def input_package(payload: EngineInput):
    parent = store.get_material(payload.material_id)
    structure = science.as_structure(parent["structure"])
    atoms = AseAtomsAdaptor.get_atoms(structure)
    elements = sorted(set(atoms.get_chemical_symbols()))
    files = {}
    if payload.engine == "vasp":
        poscar = Poscar(structure.get_sorted_structure())
        files["POSCAR"] = str(poscar)
        files["INCAR"] = str(
            Incar(
                {
                    "ENCUT": payload.cutoff_ev,
                    "EDIFF": 1e-6,
                    "ISMEAR": 0,
                    "SIGMA": 0.05,
                    "IBRION": 2 if payload.task == "relax" else -1,
                    "NSW": 100 if payload.task == "relax" else 0,
                    "ISIF": 2,
                    "EDIFFG": -0.03,
                    "PREC": "Accurate",
                }
            )
        )
        files["KPOINTS"] = str(Kpoints.gamma_automatic(tuple(payload.kmesh)))
        required = [
            "POTCAR（顺序: " + ", ".join(poscar.site_symbols) + "）",
            "可运行的 VASP 引擎",
        ]
        notes = "POTCAR 未包含。请提供同一泛函的授权赝势，核对截断能、磁性、电荷和收敛性。固定晶胞离子弛豫。"
    elif payload.engine == "qe":
        output = io.StringIO()
        write_espresso_in(
            output,
            atoms,
            input_data={
                "control": {
                    "calculation": "relax" if payload.task == "relax" else "scf",
                    "pseudo_dir": "./pseudo",
                    "outdir": "./tmp",
                },
                "system": {
                    "ecutwfc": payload.cutoff_ev / 13.605693122994,
                    "ecutrho": payload.cutoff_ev / 13.605693122994 * 8,
                    "occupations": "smearing",
                    "smearing": "gaussian",
                    "degauss": 0.01,
                },
                "electrons": {"conv_thr": 1e-8},
            },
            pseudopotentials={e: e + ".UPF" for e in elements},
            kpts=tuple(payload.kmesh),
            crystal_coordinates=True,
        )
        files["pw.in"] = output.getvalue()
        required = ["pseudo/" + e + ".UPF" for e in elements] + [
            "Quantum ESPRESSO pw.x"
        ]
        notes = "UPF 文件名为待提供文件；未下载赝势。默认非自旋极化、固定晶胞；能量截断与电荷密度截断需按赝势做收敛测试。"
    else:
        if not payload.potential or payload.potential.startswith("."):
            raise ValueError(
                "请指定 EAM/alloy 势文件名，如 Cu_u3.eam.alloy；不接受路径"
            )
        output = io.StringIO()
        ase_write(
            output,
            atoms,
            format="lammps-data",
            atom_style="atomic",
            masses=True,
            specorder=elements,
        )
        files["structure.data"] = output.getvalue()
        commands = [
            "units metal",
            "atom_style atomic",
            "boundary p p p",
            "read_data structure.data",
            "pair_style eam/alloy",
            f"pair_coeff * * {payload.potential} " + " ".join(elements),
            "neighbor 2.0 bin",
            "thermo 10",
            "thermo_style custom step pe fmax press",
        ]
        commands += (
            ["min_style cg", "minimize 1.0e-8 1.0e-6 1000 10000"]
            if payload.task == "relax"
            else ["run 0"]
        )
        commands += ["write_data final.data"]
        files["in.matpilot"] = "\n".join(commands) + "\n"
        required = [payload.potential, "LAMMPS（含 MANYBODY / EAM 支持）"]
        notes = "仅生成 EAM/alloy 原子模型静态/最小化输入；请自行验证势文件适用元素和单位。不是通用有机物力场，未执行 MD。"
    parameters = {
        **payload.model_dump(),
        "software_version": __version__,
        "structure": parent["structure"],
        "structure_sha256": source_snapshot(parent["structure"]),
        "ase_version": version("ase"),
    }
    manifest = {
        "engine": payload.engine,
        "task": payload.task,
        "status": "input_generated",
        "executed": False,
        "required_files_or_engines": required,
        "notes": notes,
        "material_id": parent["id"],
        "structure_sha256": parameters["structure_sha256"],
        "software_version": __version__,
        "created_at": store.now(),
        "files_sha256": {
            k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()
        },
    }
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2)
    files["README.txt"] = (
        notes
        + "\n\n待准备:\n"
        + "\n".join(required)
        + "\n\n已生成输入，尚未执行计算。\n"
    )
    result = {"files": files, "manifest": manifest}
    result["analysis_id"] = store.save_analysis(
        "计算输入",
        parent["formula"] + " / " + payload.engine,
        parent["id"],
        parameters,
        result,
    )
    return result
