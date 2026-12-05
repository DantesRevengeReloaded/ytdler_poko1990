#!/usr/bin/env python3
"""Cross-platform desktop launcher for PokoDler 1990 (Ubuntu + Windows).

Starts the embedded FastAPI/Uvicorn server on localhost and opens a native
pywebview window (falling back to the default browser if needed).
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from app.main import app as fastapi_app

logger = logging.getLogger("pokodler.launcher")


def find_available_port(preferred: int = 8000, host: str = "127.0.0.1") -> int:
    """Return `preferred` if free on `host`, otherwise pick an available ephemeral port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, preferred))
            return int(sock.getsockname()[1])
        except OSError:
            pass

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def wait_for_server(url: str, timeout: float = 15.0) -> bool:
    """Poll health endpoint until the embedded server responds."""
    deadline = time.monotonic() + timeout
    health_url = f"{url}/api/v1/healthz"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


class EmbeddedServer:
    """Runs Uvicorn in a background thread with clean shutdown support."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self._config = uvicorn.Config(
            fastapi_app,
            host=host,
            port=port,
            log_level=os.environ.get("POKODLER_LOG_LEVEL", "info").lower(),
            log_config=None,
        )
        self._server = uvicorn.Server(self._config)
        self._thread = threading.Thread(target=self._server.run, name="pokodler-uvicorn", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread.is_alive():
            self._thread.join(timeout=5.0)


class DesktopApi:
    """JS bridge exposed to window.pywebview.api inside the native desktop window."""

    def __init__(self) -> None:
        self._window = None

    def set_window(self, window) -> None:
        self._window = window

    def pick_folder(self) -> str | None:
        if self._window is None:
            return None
        try:
            import webview

            dialog_type = getattr(webview, "FileDialog", None)
            mode = dialog_type.FOLDER if dialog_type else webview.FOLDER_DIALOG
            result = self._window.create_file_dialog(mode)
            if result and len(result) > 0:
                return str(result[0])
        except Exception as exc:
            logger.warning("Folder picker failed: %s", exc)
        return None


def run_native_window(url: str) -> bool:
    """Launch a native pywebview window. Returns False if pywebview GUI is unavailable."""
    try:
        import webview
    except Exception as exc:
        logger.warning("pywebview not available (%s); falling back to browser.", exc)
        return False

    try:
        api = DesktopApi()
        window = webview.create_window(
            title="PokoDler 1990",
            url=url,
            width=1280,
            height=860,
            min_size=(920, 640),
            resizable=True,
            js_api=api,
        )
        api.set_window(window)
        webview.start()
        return True
    except Exception as exc:
        logger.warning("Native window failed to start (%s); falling back to browser.", exc)
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch PokoDler 1990 desktop application.")
    parser.add_argument("--host", default=os.environ.get("POKODLER_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("POKODLER_PORT", "8000")))
    parser.add_argument("--browser", action="store_true", help="Open in default web browser instead of native window")
    parser.add_argument("--headless", action="store_true", help="Run server only without opening a window")
    args = parser.parse_args(argv)

    port = find_available_port(args.port, args.host)
    url = f"http://{args.host}:{port}"

    server = EmbeddedServer(args.host, port)
    server.start()

    if not wait_for_server(url):
        logger.error("Embedded server failed to become ready at %s", url)
        server.stop()
        return 1

    try:
        if args.headless:
            logger.info("PokoDler running in headless mode at %s (Press Ctrl+C to stop)", url)
            while True:
                time.sleep(1.0)
        elif args.browser or not run_native_window(url):
            logger.info("Opening PokoDler in browser at %s (Press Ctrl+C to stop)", url)
            webbrowser.open(url)
            while True:
                time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
