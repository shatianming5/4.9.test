#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

usage() {
cat <<'EOF'
Usage:
  scripts/run_with_opencode.sh [ -p <project_dir> ] [--] [runner args...]

This shell wrapper delegates to scripts/run_with_opencode.py.
Pass-through args are sent directly to the Python launcher.
If --bootstrap-only is not specified, it will start:
  1) optional opencode (auto/current version)
  2) python agent
  3) optional TUI
EOF
}

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "python3 is required. You can set PYTHON_BIN to your interpreter." >&2
  exit 1
fi

ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -p|--project)
      PROJECT_DIR="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      ARGS=("$@")
      break
      ;;
    *)
      ARGS+=("$1")
      shift
      ;;
  esac
done

if [[ ! -d "$PROJECT_DIR" ]]; then
  echo "project dir does not exist: $PROJECT_DIR" >&2
  exit 1
fi

exec "$PYTHON_BIN" "$PROJECT_DIR/scripts/run_with_opencode.py" -p "$PROJECT_DIR" "${ARGS[@]}"
