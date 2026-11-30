#!/usr/bin/env bash
# Run inside dbus-run-session as an ordinary user with an isolated HOME.
set -euo pipefail
printf '\n' | gnome-keyring-daemon --unlock --components=secrets
export QT_QPA_PLATFORM=offscreen
python tools/get_test_peer.py
python -m unittest discover -v
if [[ ${1:-} == build ]]; then
    PYTHON=python bash build-linux.sh
    xvfb-run -a python tools/smoke_linux.py build/linux-staging/Fieldwork/Fieldwork
    sudo apt-get install -y ./release/fieldwork_*_amd64.deb
    xvfb-run -a python tools/smoke_linux.py /usr/bin/fieldwork
    test_data="${XDG_DATA_HOME:-$HOME/.local/share}/fieldwork"
    mkdir -p "$test_data"
    printf 'retain on uninstall\n' > "$test_data/uninstall-check"
    sudo apt-get remove -y fieldwork
    test -f "$test_data/uninstall-check"
fi
