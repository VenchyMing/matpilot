"""Browser, native desktop, headless HTTP and MCP entry points."""

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from matpilot.runtime import configure_data, create_listener, wait_ready


def main(default_desktop=False):
    from matpilot import __version__

    parser = argparse.ArgumentParser(description="MatPilot " + __version__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mcp", action="store_true")
    mode.add_argument("--no-browser", action="store_true")
    mode.add_argument("--desktop", action="store_true")
    mode.add_argument("--browser", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", type=Path)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65500:
        parser.error("port must be between 1024 and 65500")
    data = configure_data(args.data)
    if args.mcp:
        from matpilot.mcp_server import run

        run()
        return

    # Windowed Windows executables have no standard streams.
    if sys.stdout is None:
        sys.stdout = (data / "server.log").open("a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = sys.stdout

    import uvicorn
    from matpilot.server import app

    listener = create_listener(args.port)
    port = listener.getsockname()[1]
    address = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=5,
        )
    )
    app.state.server = server
    desktop = args.desktop or (
        default_desktop and not (args.browser or args.no_browser)
    )
    print("MatPilot: " + address)
    try:
        if desktop:
            from matpilot.desktop import run_desktop

            run_desktop(server, listener, address, data)
        else:
            if not args.no_browser:

                def open_when_ready():
                    try:
                        wait_ready(address, server)
                        webbrowser.open(address)
                    except RuntimeError as exc:
                        print(str(exc), file=sys.stderr)

                threading.Thread(target=open_when_ready, daemon=True).start()
            server.run(sockets=[listener])
    finally:
        listener.close()


if __name__ == "__main__":
    main()
