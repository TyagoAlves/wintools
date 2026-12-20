#!/usr/bin/env bash
# Lancador do WinTools. Pode ser copiado para qualquer distro Linux.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 wintools.py "$@"
