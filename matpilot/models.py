"""Validated public request models."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class MaterialPatch(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    project_id: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=10000)
    band_gap: float | None = Field(default=None, ge=0, le=100)


class ProjectInput(StrictModel):
    name: str = Field(min_length=1, max_length=80, pattern=r".*\S.*")
    description: str = Field(default="", max_length=1000)


class XrdInput(StrictModel):
    material_id: str
    wavelength: Literal["CuKa", "CuKa1", "CuKa2", "MoKa", "CoKa"] | float = "CuKa"
    low: float = Field(default=10, ge=1, le=149)
    high: float = Field(default=90, ge=2, le=150)
    fwhm: float = Field(default=0.15, ge=0.02, le=3)
    experiment_text: str = Field(default="", max_length=2000000)
    experiment_name: str = Field(default="", max_length=120)
    experiment_source: Literal["measured", "synthetic"] = "measured"


class MechanicalInput(StrictModel):
    name: str = Field(default="拉伸试验", min_length=1, max_length=120)
    text: str = Field(max_length=2000000)
    strain_unit: Literal["fraction", "percent"] = "fraction"
    elastic_low: float = Field(default=0.0002, ge=0, lt=1)
    elastic_high: float = Field(default=0.0015, gt=0, le=1)
    offset: float = Field(default=0.002, gt=0, le=0.05)
    material_id: str | None = None
    source_name: str = Field(default="", max_length=120)
    source_kind: Literal["measured", "synthetic"] = "measured"


class TransformInput(StrictModel):
    material_id: str
    factors: list[int] = Field(min_length=3, max_length=3)
    save: bool = False


class SpectrumInput(StrictModel):
    name: str = Field(default="光谱分析", max_length=120)
    text: str = Field(max_length=2000000)
    prominence: float = Field(default=0.1, gt=0, le=1)
    smooth: int = Field(default=7, ge=1, le=101)
    baseline: bool = True
    parent_analysis_id: str | None = None


class QueryInput(StrictModel):
    sql: str = Field(min_length=1, max_length=10000)


class ToolInput(StrictModel):
    name: str
    arguments: dict = Field(default_factory=dict)


class MpInput(StrictModel):
    formula: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9().]+$")
    api_key: str = Field(default="", max_length=200)


class MpImportInput(StrictModel):
    material_id: str = Field(pattern=r"^mp-\d+$")
    api_key: str = Field(default="", max_length=200)
