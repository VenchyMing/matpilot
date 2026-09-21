"""Desktop regression tests: paths, ports, persistence and stdio launcher."""

import base64
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from matpilot.desktop import DesktopFiles
from matpilot.runtime import configure_data, create_listener, default_data_dir, mcp_command


@pytest.mark.parametrize("platform,env,expected", [
    ("win32", {"LOCALAPPDATA": "C:/Users/test/AppData/Local"}, "C:/Users/test/AppData/Local/MatPilot"),
    ("darwin", {}, "Library/Application Support/MatPilot"),
    ("linux", {}, ".local/share/matpilot"),
    ("linux", {"XDG_DATA_HOME": "relative"}, ".local/share/matpilot"),
])
def test_platform_data_paths(platform, env, expected, tmp_path):
    result = default_data_dir(platform, env, tmp_path)
    target = Path(expected) if platform == "win32" else tmp_path / expected
    assert result == target


def test_xdg_absolute(tmp_path):
    assert default_data_dir("linux", {"XDG_DATA_HOME": str(tmp_path)}, tmp_path) == tmp_path / "matpilot"


def test_data_override_precedence(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path / "environment"))
    assert configure_data() == (tmp_path / "environment").resolve()
    assert configure_data(tmp_path / "explicit") == (tmp_path / "explicit").resolve()
    assert (tmp_path / "explicit").is_dir()


def test_port_conflict_and_loopback():
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        port = occupied.getsockname()[1]
        with create_listener(port, attempts=4) as actual:
            assert actual.getsockname()[0] == "127.0.0.1"
            assert actual.getsockname()[1] != port
        with pytest.raises(RuntimeError):
            create_listener(port, attempts=1)


def test_mcp_uses_console_executable(tmp_path):
    cli = tmp_path / "MatPilot.exe"
    cli.touch()
    command, args = mcp_command(tmp_path / "MatPilotDesktop.exe", True)
    assert Path(command) == cli
    assert args == ["--mcp"]
    command, _ = mcp_command(tmp_path / "pythonw.exe", False)
    assert Path(command).name == "python.exe"


def test_native_save_cancel_and_binary(tmp_path):
    pytest.importorskip("webview")
    bridge = DesktopFiles()
    bridge._window = SimpleNamespace(create_file_dialog=lambda *a, **kw: None)
    data = base64.b64encode(b"\x89PNG\x00\x01").decode()
    assert bridge.save_file("picture.png", data) == {"saved": False}
    target = tmp_path / "picture.png"
    bridge._window = SimpleNamespace(create_file_dialog=lambda *a, **kw: (str(target),))
    assert bridge.save_file("picture.png", data)["saved"]
    assert target.read_bytes() == b"\x89PNG\x00\x01"
    with pytest.raises(ValueError):
        bridge.save_file("..", data)
    with pytest.raises(ValueError):
        bridge.save_file("bad.txt", "not base64!")
