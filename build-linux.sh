#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
if [[ $(uname -s) != Linux || $(uname -m) != x86_64 ]]; then
    echo 'Build on Linux x86_64 (Ubuntu 24.04 / Debian 13).' >&2
    exit 1
fi
python_command=${PYTHON:-python3}
"$python_command" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ required"'
"$python_command" -m venv .venv-linux
python=.venv-linux/bin/python
"$python" -m pip install -r requirements-linux-lock.txt
"$python" tools/prepare_build.py
"$python" -m PyInstaller --clean --noconfirm --log-level WARN --workpath build/linux-work --distpath build/linux-staging Fieldwork.spec
"$python" tools/package_linux.py --bundle build/linux-staging/Fieldwork
