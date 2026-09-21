"""Packaged GUI entry point; CLI and MCP modes remain available."""

import multiprocessing
import traceback

from launch import main


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        main(default_desktop=True)
    except Exception:
        traceback.print_exc()
        import sys
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None,
                "MatPilot could not start. Check server.log in the data folder.\n"
                "Windows requires Microsoft Edge WebView2 Runtime.\n"
                "You can also run MatPilot.exe --browser.",
                "MatPilot", 16,
            )
        raise SystemExit(1)
