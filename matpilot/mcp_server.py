"""MCP stdio transport; stdout is reserved for the protocol."""

from fastmcp import FastMCP

from . import services, store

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
    """Calculate ideal powder XRD and persist the analysis; not experimental fitting."""
    return services.call_tool(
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
    mcp.run(transport="stdio", show_banner=False)


@mcp.tool
def build_crystal(parameters: dict) -> dict:
    """Build an ordered crystal from cell/spacegroup/sites. Preview unless save=true."""
    return services.call_tool("build_crystal", parameters)


@mcp.tool
def edit_crystal(parameters: dict) -> dict:
    """Edit sites, vacancies, cell or slab. 1-based indices. Save creates a new material."""
    return services.call_tool("edit_crystal", parameters)


@mcp.tool
def measure_geometry(material_id: str, indices: list[int]) -> dict:
    """MIC distance (two indices) or angle (three; middle vertex). Indices start at 1."""
    return services.call_tool(
        "measure_geometry", {"material_id": material_id, "indices": indices}
    )


@mcp.tool
def generate_calculation_inputs(parameters: dict) -> dict:
    """Create VASP/QE/LAMMPS input drafts and provenance. Does not execute an engine."""
    return services.call_tool("generate_calculation_inputs", parameters)
