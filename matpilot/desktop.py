"""Native webview host with managed local service and save dialogs."""

import base64
import sys
import threading
from pathlib import Path

from . import __version__
from .runtime import wait_ready


class DesktopFiles:
    def __init__(self):
        self._window = None
        self._save_lock = threading.Lock()

    def save_file(self, filename, content_base64):
        """Write only to the location the user chooses in a native save dialog."""
        if not isinstance(filename, str) or not isinstance(content_base64, str):
            raise ValueError("Invalid file contents")
        if len(content_base64) > 128 * 1024 * 1024:
            raise ValueError("File exceeds the desktop export limit (96 MiB)")
        content = base64.b64decode(content_base64, validate=True)
        name = filename.replace("\\", "/").split("/")[-1]
        if not name or name in {".", ".."} or "\x00" in name:
            raise ValueError("Invalid filename")
        import webview
        with self._save_lock:
            chosen = self._window.create_file_dialog(
                webview.FileDialog.SAVE, save_filename=name,
            )
            if not chosen:
                return {"saved": False}
            target = Path(chosen if isinstance(chosen, str) else chosen[0])
            target.write_bytes(content)
        return {"saved": True, "name": target.name}


def run_desktop(server, listener, address, data):
    import webview

    worker = threading.Thread(
        target=server.run, kwargs={"sockets": [listener]}, daemon=True,
        name="matpilot-http",
    )
    worker.start()
    try:
        wait_ready(address, server, worker=worker)
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["ALLOW_FILE_URLS"] = False
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        files = DesktopFiles()
        window = webview.create_window(
            f"MatPilot {__version__}", address, js_api=files,
            width=1360, height=900, min_size=(900, 600),
            background_color="#f5f7f8", text_select=True, zoomable=True,
        )
        files._window = window
        closed = threading.Event()

        def on_closed():
            closed.set()
            server.should_exit = True

        def watch_service():
            while worker.is_alive() and not closed.wait(0.2):
                pass
            if not closed.is_set():
                window.destroy()

        window.events.closed += on_closed
        engine = "edgechromium" if sys.platform == "win32" else (
            "qt" if sys.platform.startswith("linux") else "cocoa"
        )
        webview.start(
            watch_service, gui=engine, private_mode=False,
            storage_path=str(data / "webview"),
            localization={"global.saveFile": "保存文件", "global.cancel": "取消"},
        )
    finally:
        server.should_exit = True
        worker.join(timeout=12)
