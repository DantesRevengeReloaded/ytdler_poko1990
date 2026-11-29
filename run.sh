#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

HOST="${POKODLER_HOST:-127.0.0.1}"
PORT="${POKODLER_PORT:-8000}"
APP_URL="http://127.0.0.1:${PORT}"
HEALTH_URL="${APP_URL}/api/v1/healthz"
VENV_PY="./venv/bin/python3"
PY_BIN="$VENV_PY"
APP_PROFILE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/pokodler-app"
LOG_FILE="${SCRIPT_DIR}/logs/run.log"
SERVER_PID=""

cleanup() {
    if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

pause_on_error() {
    local msg="$1"
    echo "$msg" >&2
    if [[ -t 0 ]]; then
        read -r -p "Press Enter to exit..."
    fi
    exit 1
}

ensure_venv() {
    if [[ ! -x "$VENV_PY" ]]; then
        echo "Creating virtual environment at ./venv ..."
        python3 -m venv venv
    fi
}

check_missing_deps() {
    local py_bin="$1"
    "$py_bin" - <<'PY'
import importlib.util
import sys

required = ["fastapi", "uvicorn", "yt_dlp", "dotenv"]
missing = [m for m in required if importlib.util.find_spec(m) is None]
if missing:
    print("MISSING:" + ",".join(missing))
    sys.exit(1)
PY
}

resolve_python() {
    ensure_venv

    local dep_output=""
    if dep_output="$(check_missing_deps "$VENV_PY" 2>&1)"; then
        PY_BIN="$VENV_PY"
        return 0
    fi

    echo "Installing/updating dependencies in ./venv ..."
    "$VENV_PY" -m ensurepip --upgrade >/dev/null 2>&1 || true
    if "$VENV_PY" -m pip install -r requirements.txt; then
        PY_BIN="$VENV_PY"
        return 0
    fi

    echo "$dep_output" >&2
    echo "Dependency install in venv failed. Trying system Python as fallback ..." >&2

    if dep_output="$(check_missing_deps python3 2>&1)"; then
        PY_BIN="python3"
        echo "Using system Python environment."
        return 0
    fi

    echo "$dep_output" >&2
    pause_on_error "Dependencies are missing in both venv and system Python. Run: ./venv/bin/python3 -m pip install -r requirements.txt"
}

is_server_healthy() {
    "$PY_BIN" - "$HEALTH_URL" <<'PY' >/dev/null 2>&1
import sys
import urllib.request

with urllib.request.urlopen(sys.argv[1], timeout=0.5) as resp:
    sys.exit(0 if resp.status < 500 else 1)
PY
}

wait_for_server() {
    local attempts=40
    local i
    for ((i = 0; i < attempts; i++)); do
        if ! kill -0 "$SERVER_PID" 2>/dev/null; then
            return 1
        fi
        if is_server_healthy; then
            return 0
        fi
        sleep 0.25
    done
    return 0
}

launch_app_window() {
    if [[ -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" ]]; then
        echo "No GUI session detected. Open this URL manually: $APP_URL"
        return 1
    fi

    # Prefer native browsers first (Snap Chromium blocks ~/.cache profile dirs).
    # Run in foreground with an isolated profile so closing the window
    # exits this function and triggers cleanup of the uvicorn server.
    local browser browser_path profile_dir
    for browser in google-chrome brave-browser microsoft-edge chromium-browser chromium; do
        if browser_path="$(command -v "$browser" 2>/dev/null)"; then
            profile_dir="$APP_PROFILE_DIR"
            if [[ "$browser_path" == /snap/bin/* ]]; then
                profile_dir="$HOME/snap/chromium/common/pokodler-app"
            fi
            mkdir -p "$profile_dir"
            local browser_args=(
                --app="$APP_URL"
                --class=PokoDler
                --user-data-dir="$profile_dir"
                --no-first-run
                --new-window
            )
            # On Wayland, Chromium ignores --class; XWayland preserves WM_CLASS=PokoDler
            # so GNOME matches StartupWMClass=PokoDler instead of showing a gear icon.
            if [[ -n "${DISPLAY:-}" ]]; then
                browser_args+=(--ozone-platform=x11)
            fi
            "$browser_path" "${browser_args[@]}" >>"$LOG_FILE" 2>&1
            return 0
        fi
    done

    if command -v firefox >/dev/null 2>&1; then
        firefox --new-window "$APP_URL" >/dev/null 2>&1 &
        return 2
    fi

    if command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$APP_URL" >/dev/null 2>&1 &
        return 2
    fi

    return 1
}

main() {
    mkdir -p "${SCRIPT_DIR}/logs"
    resolve_python

    if is_server_healthy; then
        echo "PokoDler is already running on $APP_URL"
        launch_app_window || true
        return 0
    fi

    local uvicorn_args=(-m uvicorn app.main:app --host "$HOST" --port "$PORT")
    if [[ "${POKODLER_RELOAD:-0}" == "1" ]]; then
        uvicorn_args+=(--reload)
    fi

    echo "Starting FastAPI server on $APP_URL"
    if [[ -t 1 ]]; then
        "$PY_BIN" "${uvicorn_args[@]}" &
    else
        "$PY_BIN" "${uvicorn_args[@]}" >"$LOG_FILE" 2>&1 &
    fi
    SERVER_PID=$!

    if ! wait_for_server; then
        pause_on_error "Server exited unexpectedly before becoming ready. Check logs/run.log."
    fi

    local rc=0
    launch_app_window || rc=$?

    if [[ $rc -ne 0 && -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
        if [[ $rc -eq 1 ]]; then
            echo "Browser not opened automatically. Please open $APP_URL in your browser."
        fi
        wait "$SERVER_PID" || pause_on_error "Server stopped with an error."
    fi
}

main "$@"
