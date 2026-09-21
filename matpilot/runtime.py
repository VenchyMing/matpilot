"""Platform paths and lifecycle helpers shared by the launchers."""

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def default_data_dir(platform=None, environ=None, home=None):
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    if platform == "win32":
        return Path(environ.get("LOCALAPPDATA", home / "AppData" / "Local")) / "MatPilot"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "MatPilot"
    xdg = Path(environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    if not xdg.is_absolute():
        xdg = home / ".local" / "share"
    return xdg / "matpilot"


def configure_data(explicit=None):
    path = Path(explicit or os.environ.get("MATPILOT_DATA") or default_data_dir())
    path = path.expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    os.environ["MATPILOT_DATA"] = str(path)
    os.environ.setdefault("MPLCONFIGDIR", str(path / "cache" / "matplotlib"))
    return path


def create_listener(port, attempts=30):
    for candidate in range(port, port + attempts):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(("127.0.0.1", candidate))
            listener.listen(128)
            return listener
        except OSError:
            listener.close()
    raise RuntimeError("No available local port. Use --port to choose another range.")


def wait_ready(address, server, timeout=90, worker=None):
    deadline = time.monotonic() + timeout
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        if worker is not None and not worker.is_alive():
            raise RuntimeError("MatPilot service stopped during startup. Check server.log.")
        if server.started:
            try:
                with client.open(address + "/api/health", timeout=1) as response:
                    body = json.load(response)
                if body.get("application") == "MatPilot" and body.get("status") == "ok":
                    return
            except (OSError, ValueError, urllib.error.URLError):
                pass
        time.sleep(0.1)
    raise RuntimeError("MatPilot service did not become ready within 90 seconds.")


def mcp_command(executable=None, frozen=None):
    executable = Path(sys.executable if executable is None else executable)
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        # GUI Windows bootloaders cannot transport MCP over stdin/stdout.
        cli = executable.with_name("MatPilot.exe" if executable.suffix == ".exe" else "MatPilot")
        return str(cli if cli.is_file() else executable), ["--mcp"]
    if executable.name.lower() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    return str(executable), [str(Path(__file__).parents[1] / "launch.py"), "--mcp"]
