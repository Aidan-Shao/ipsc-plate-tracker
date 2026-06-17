from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import app as _app_for_packaging  # noqa: F401
from streamlit import config as st_config
from streamlit.web import bootstrap

APP_NAME = "iPSC Plate Tracker"
APP_SUPPORT_SUBDIR = "iPSC Plate Tracker"


def resource_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def app_script_path() -> Path:
    return resource_root() / "app.py"


def app_support_dir() -> Path:
    data_dir = Path.home() / "Library" / "Application Support" / APP_SUPPORT_SUBDIR
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def choose_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def open_browser_when_ready(port: int) -> None:
    url = f"http://127.0.0.1:{port}"
    for _ in range(120):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                webbrowser.open(url, new=1)
                return
        except OSError:
            time.sleep(0.5)
    webbrowser.open(url, new=1)


def show_error_dialog(message: str) -> None:
    escaped = message.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display dialog "{escaped}" buttons {{"OK"}} default button "OK" with icon stop'
    try:
        subprocess.run(["osascript", "-e", script], check=False)
    except Exception:
        pass


def configure_runtime(port: int) -> None:
    st_config.set_option("server.port", port)
    st_config.set_option("server.address", "127.0.0.1")
    st_config.set_option("server.headless", True)
    st_config.set_option("server.fileWatcherType", "none")
    st_config.set_option("server.runOnSave", False)
    st_config.set_option("browser.gatherUsageStats", False)
    st_config.set_option("client.toolbarMode", "minimal")
    st_config.set_option("global.developmentMode", False)


def main() -> None:
    data_dir = app_support_dir()
    os.environ["IPSC_PROTOCOL_AGENT_DATA_DIR"] = str(data_dir)
    port = choose_free_port()
    configure_runtime(port)

    browser_thread = threading.Thread(target=open_browser_when_ready, args=(port,), daemon=True)
    browser_thread.start()

    script_path = app_script_path()
    if not script_path.exists():
        message = (
            "The app bundle is missing app.py.\n\n"
            "Please re-download the package and unzip it again."
        )
        show_error_dialog(message)
        raise FileNotFoundError(message)

    try:
        bootstrap.run(str(script_path), False, [], {})
    except Exception as exc:  # noqa: BLE001
        show_error_dialog(
            "The app could not start.\n\n"
            f"Reason: {exc}\n\n"
            "Please move the app to a normal folder such as Desktop or Applications and try again."
        )
        raise


if __name__ == "__main__":
    main()
