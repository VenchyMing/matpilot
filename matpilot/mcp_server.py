"""MCP stdio transport; stdout is reserved for the protocol."""

from fastmcp import FastMCP

from . import services, store, assistant, jobs

mcp = FastMCP("MatPilot")


@mcp.tool
def search_local_materials(query: str = "", element: str = "") -> dict:
    """Search local materials by formula/name/tag and exact element symbol."""
    return services.call_tool(
        "search_local_materials", {"query": query, "element": element}
    )


@mcp.tool
def get_material(material_id: str) -> dict:
    """Read a material, its source and pymatgen structure dictionary."""
    return services.call_tool("get_material", {"material_id": material_id})


@mcp.tool
def analyze_structure(material_id: str) -> dict:
    """Calculate symmetry, lattice, density and atomic coordinates."""
    return services.call_tool("analyze_structure", {"material_id": material_id})


@mcp.tool
def convert_structure(material_id: str, fmt: str = "cif") -> dict:
    """Return CIF, POSCAR, extended XYZ or LAMMPS atomic data text. No force field."""
    return services.call_tool(
        "convert_structure", {"material_id": material_id, "fmt": fmt}
    )


@mcp.tool
def calculate_xrd(
    material_id: str, wavelength: str = "CuKa", low: float = 10, high: float = 90
) -> dict:
    """Request ideal XRD; requires approval in MatPilot research assistant before calculation."""
    return assistant.request_tool(
        "calculate_xrd",
        {
            "material_id": material_id,
            "wavelength": wavelength,
            "low": low,
            "high": high,
        },
    )


@mcp.tool
def query_local_database(sql: str) -> dict:
    """Execute a bounded read-only SELECT over materials/projects/analyses/events."""
    return services.call_tool("query_local_database", {"sql": sql})


@mcp.tool
def search_materials_project(formula: str) -> list:
    """Search MP summary by formula. Requires MP_API_KEY in the server environment."""
    return services.call_tool("search_materials_project", {"formula": formula})


def run():
    store.initialize()
    try:
        mcp.run(transport="stdio", show_banner=False)
    finally:
        jobs.stop_all()


@mcp.tool
def build_crystal(parameters: dict) -> dict:
    """Build an ordered crystal from cell/spacegroup/sites. Preview unless save=true."""
    return (
        assistant.request_tool("build_crystal", parameters)
        if parameters.get("save")
        else services.call_tool("build_crystal", parameters)
    )


@mcp.tool
def edit_crystal(parameters: dict) -> dict:
    """Edit sites, vacancies, cell or slab. 1-based indices. Save creates a new material."""
    return (
        assistant.request_tool("edit_crystal", parameters)
        if parameters.get("save")
        else services.call_tool("edit_crystal", parameters)
    )


@mcp.tool
def measure_geometry(material_id: str, indices: list[int]) -> dict:
    """MIC distance (two indices) or angle (three; middle vertex). Indices start at 1."""
    return services.call_tool(
        "measure_geometry", {"material_id": material_id, "indices": indices}
    )


@mcp.tool
def generate_calculation_inputs(parameters: dict) -> dict:
    """Create VASP/QE/LAMMPS input drafts and provenance. Does not execute an engine."""
    return assistant.request_tool("generate_calculation_inputs", parameters)


@mcp.tool
def fit_xrd(analysis_id: str, parameters: dict) -> dict:
    """Request fixed-relative-intensity XRD profile fitting. Requires desktop approval and wavelength confirmation."""
    return assistant.request_tool("fit_xrd", {**parameters, "analysis_id": analysis_id})


@mcp.tool
def submit_lammps_job(
    material_id: str,
    reference_analysis_id: str,
    task: str = "relax",
    steps: int = 500,
    timeout: int = 60,
) -> dict:
    """Request a queued LAMMPS job using a previous run's potential. No arbitrary commands; requires desktop approval."""
    return assistant.request_tool(
        "start_lammps",
        {
            "material_id": material_id,
            "reference_analysis_id": reference_analysis_id,
            "task": task,
            "steps": steps,
            "timeout": timeout,
        },
    )


@mcp.tool
def get_task_status(analysis_id: str) -> dict:
    """Read status and bounded results from a LAMMPS job; queued jobs survive as interrupted records after restart."""
    return assistant.compact(jobs.get(analysis_id))


@mcp.tool
def get_analysis_result(analysis_id: str) -> dict:
    """Read an existing analysis with large arrays summarized; not a new calculation."""
    return assistant.compact(store.analysis(analysis_id))


@mcp.tool
def get_approval_status(request_id: str) -> dict:
    """Read a request's approval status and resulting record IDs. Does not grant approval."""
    record = assistant.get(request_id)
    return {
        "request_id": request_id,
        "status": record["status"],
        "results": record["results"],
        "error": record.get("error"),
    }
