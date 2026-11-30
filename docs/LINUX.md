# Fieldwork on Ubuntu / Debian

## Status and target platforms

The Linux port targets **Ubuntu 24.04 LTS and Debian 13, x86_64**. Build on Ubuntu
24.04 to keep the bundled interpreter's glibc baseline at 2.39. Older releases,
ARM and other distributions are not currently targeted. The source launcher and
build script require Python 3.11 or newer; CI uses Python 3.14 on Ubuntu and the
distribution Python on Debian. Package versions are pinned in
`requirements-linux-lock.txt`; the Windows lock remains unchanged. Linux replaces
the Windows-only `pefile` and `pywin32-ctypes` dependencies with SecretStorage 3.5.0
and Jeepney 0.9.0. The patched vendor pyasn1 wheel is retained.

**Verification status.** Ubuntu 24.04 x86_64 was used to build the packages and
verify the onedir executable, the extracted archive and the installed Debian
package. The same .deb passed installation, GUI smoke and removal on Debian 13.
The [verification report](verification/linux-port/REPORT.md) records the test
environments and results.

## Install a package

Download the [.deb](https://github.com/Ivaifer/fieldwork-snmp-browser/releases/download/v0.1.1/fieldwork_0.1.1_amd64.deb)
and [checksums](https://github.com/Ivaifer/fieldwork-snmp-browser/releases/download/v0.1.1/SHA256SUMS-0.1.1-linux.txt)
from the 0.1.1 release, then run:

```sh
sudo apt install ./fieldwork_0.1.1_amd64.deb
fieldwork
```

The package installs its self-contained Python/Qt application in `/opt/fieldwork`
and adds an application-menu entry and `/usr/bin/fieldwork`. Apt installs the
declared system libraries; users do not run pip. A desktop Secret Service provider
is required: for example GNOME Keyring, KWallet with Secret Service enabled, or
KeePassXC with Secret Service integration enabled. Start and unlock its persistent
default collection before launching Fieldwork.

Remove the application with `sudo apt remove fieldwork`. The package contains no
scripts that remove user workspaces or the account encryption key.

## Portable archive

```sh
sha256sum -c SHA256SUMS-0.1.1-linux.txt
tar -xzf Fieldwork-0.1.1-linux-x64.tar.gz
./Fieldwork/Fieldwork
```

The archive includes Python, Qt, the MIB catalogue and translations, but requires
the same system libraries as the Debian package. See `DEPENDS` in
`tools/package_linux.py`. It also requires a running desktop session and Secret
Service. It is not a statically linked binary. For example, install the following
libraries in addition to your standard desktop before running from source:

```sh
sudo apt install python3-venv libegl1 libgl1 libopengl0 libxkbcommon-x11-0 \
  libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
  libxcb-render-util0 libxcb-shape0 gnome-keyring
```

## Source launch and build

Run commands from the repository root. Python must meet the version requirement.

```sh
python3 -m venv .venv-linux
.venv-linux/bin/python -m pip install -r requirements-linux-lock.txt
.venv-linux/bin/python run.py
```

For a native build, install `binutils`, `patchelf`, `dpkg-dev` and the runtime
libraries. The build itself runs as an ordinary user:

```sh
sudo apt install binutils patchelf dpkg-dev
bash build-linux.sh
# Or select a specific installed interpreter:
PYTHON=python3.14 bash build-linux.sh
```

The script creates `.venv-linux`, prepares the offline catalogue and icons, builds
a native PyInstaller onedir bundle and packages it. It does not require access to
Secret Service during compilation. Outputs are:

- `build/linux-staging/Fieldwork/Fieldwork`
- `release/Fieldwork-<version>-linux-x64.tar.gz`
- `release/fieldwork_<version>_amd64.deb`
- `release/SHA256SUMS-<version>-linux.txt`

For offline builds, prepare a wheelhouse on matching Linux/Python, then set
`PIP_NO_INDEX=1 PIP_FIND_LINKS=/absolute/path/to/wheelhouse` before invoking the
script. Native tools and system libraries still need to be installed. Building
on a newer distribution may introduce a newer glibc requirement; do not label
that artifact compatible with Ubuntu 24.04 without testing it there.

The archive normalizes tar ownership and timestamps (`SOURCE_DATE_EPOCH`, default
0). Pinned inputs make builds repeatable, but binary-identical PyInstaller/deb
output across machines is not claimed. Linux archives preserve onedir shared
libraries, bundled license notices and the existing LGPL notices. When distributing
Qt binaries, provide the corresponding Qt/PySide sources described in
`THIRD-PARTY.md`; the binary packager does not fetch them automatically.

## Workspaces and protection

The default Linux workspace is `$XDG_DATA_HOME/fieldwork`, or
`~/.local/share/fieldwork` when XDG_DATA_HOME is unset or not absolute. Settings,
profiles, history, MIB library and cache stay together in this workspace under one
workspace lock; there are no additional configuration or cache directories.
Explicit `--data-dir /path/to/workspace` overrides this location. Linux workspaces
are restricted to the user (0700); atomically replaced files are created with 0600.
Explicit exports do not change the permissions of their parent directories.

Linux state, protected profile exports and `.fwsnap` snapshots are authenticated
and encrypted with AES-256-GCM (cryptography), using a new random 96-bit nonce for every write. A random account key is stored only in
the persistent default Secret Service collection, under application
`org.fieldwork.snmp`, purpose `workspace-key-v1`. No plaintext key file or fallback
backend is used. The key is shared by the account's Fieldwork workspaces, not
included in releases, and re-read rather than cached. Locking the keyring therefore
prevents further access. Unlocking may show a system prompt (30 second timeout).
Unavailable/locked services produce a user-visible error; a failed save does not
replace the previous state. Startup checks protection before constructing the GUI.

Back up the keyring along with workspaces. Deleting the account key makes existing
files unreadable; opening an existing workspace must not create a replacement key.
Windows DPAPI files and Linux files are deliberately incompatible. Protected
exports and snapshots require the original account key; copying only those files
to another system is insufficient. To move device definitions between systems,
export profiles **without secrets**, import them, and re-enter credentials.

## GUI and network behavior

Russian and English translations are shared with Windows. Linux reads LC_ALL,
LC_MESSAGES and LANG, with LANGUAGE preferences outside the C/POSIX locale. A
saved explicit language still overrides the initial system language.

Qt selects the desktop platform. For troubleshooting, launch with
`QT_QPA_PLATFORM=xcb` on X11/XWayland, or `QT_QPA_PLATFORM=wayland` in a native
Wayland session with the necessary Qt plugin available. CI exercises xcb under
Xvfb, not a real Wayland compositor. Native Wayland is pending manual validation.

Use an unprivileged receiver port, such as UDP 1162, for Trap/Inform. Linux normally
requires privileges for UDP 162; configure a narrow OS/network forwarding rule
if port 162 is required. Fieldwork itself should run as an ordinary user.

## Tests

Install JDK 17+ for the independent loopback SNMP4J peer. Tests use temporary
workspaces and ephemeral UDP ports, but the Linux storage tests require access to
the account keyring. Use a disposable account/HOME for automated tests.

```sh
.venv-linux/bin/python tools/get_test_peer.py
.venv-linux/bin/python -m unittest discover -v
.venv-linux/bin/python tools/check_layout.py
.venv-linux/bin/python tools/soak.py --seconds 120
xvfb-run -a .venv-linux/bin/python tools/smoke_linux.py build/linux-staging/Fieldwork/Fieldwork
```

CI starts GNOME Keyring in a disposable D-Bus session, runs the complete test suite,
builds on Ubuntu, then performs a packaged GUI request using SNMPv3 authPriv and
offline MIB imports. It installs/removes the .deb on Ubuntu and checks preservation
of user files. A Debian 13 job installs the same artifact, runs the source tests
and repeats the installed GUI smoke test as an ordinary user. These are configured
checks; refer to the actual CI results for success or failure. Windows CI also runs
tests and builds its native bundle.

## Platform references

- [Qt Linux requirements](https://doc.qt.io/qtforpython-6/overviews/qtdoc-linux-requirements.html)
- [SecretStorage collection and unlock API](https://secretstorage.readthedocs.io/en/latest/collection.html)
- [GNOME Keyring daemon on Debian](https://manpages.debian.org/trixie/gnome-keyring/gnome-keyring-daemon.1.en.html)
