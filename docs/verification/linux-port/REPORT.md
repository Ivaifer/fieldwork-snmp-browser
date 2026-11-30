# Linux port — implementation and local verification

Date: 2026-11-30. Host: Windows 11 x64, CPython 3.14.6.

## Result

Linux runtime paths, locale selection, Secret Service account protection, native
build scripts, Debian packaging, portable tar packaging and CI are implemented.
Windows DPAPI formats and default workspace behavior are preserved. Source export
includes the Linux scripts, lock file, desktop entry and workflow.

Linux files use AES-256-GCM with a fresh nonce and a 256-bit account key kept in
Secret Service. State writes remain atomic. There is no plaintext fallback. An
existing workspace cannot initialize a replacement for a missing key; a fingerprint
also detects key deletion/replacement within a running process. Key creation is
serialized across workspaces with an account-level advisory lock. Windows files
and Linux files remain explicitly platform-bound.

## Checks actually executed

| Check | Result | Evidence |
| --- | --- | --- |
| Complete Windows unittest run, including independent Java SNMP4J UDP integration and Qt controls | 103 tests, 102 passed, 1 Linux-only skip, 250.182 seconds | [windows-tests.txt](evidence/windows-tests.txt) |
| Final platform and packaging tests after all implementation edits | 10 tests, 9 passed, 1 Linux-only skip | [platform-tests.txt](evidence/platform-tests.txt) |
| Windows build with the common PyInstaller spec | PASS | [windows-build.txt](evidence/windows-build.txt) |
| Final packaged Windows GUI smoke test | PASS: SNMPv3 authPriv BULK WALK, seven OIDs, offline MIB import, MIB Manager, DPAPI, polling GET and Stop | [windows-smoke.txt](evidence/windows-smoke.txt) |
| Download Linux CPython 3.14 / abi3 x86_64 wheels for every Linux lock entry | PASS, 23 wheels including the vendored patched pyasn1 | [linux-wheels.json](evidence/linux-wheels.json) |
| `python -m compileall -q fieldwork tools tests run.py` | PASS | Local command |
| `bash -n build-linux.sh` and `bash -n tools/linux_ci_session.sh` using Git Bash | PASS | Local commands |
| `git diff --check` | PASS | Local command |

The final focused run checks Linux workspace selection and locale precedence,
encrypted state/profiles/snapshots, tampering and a wrong key, unavailable/locked
Secret Service, missing/changed account keys, cross-platform file rejection,
common dependency pins, and exclusion of invalid binaries or user data from
bundles. Secret Service is mocked on Windows for these tests.

Initial sandboxed integration attempts stalled inside Python's Windows
`socketpair` fallback. A 25-second faulthandler probe identified that stack. The
same SNMPv3 algorithm test passed in 1.816 seconds outside the sandbox; the complete
run above was then executed outside the sandbox. The two stalled test trees were
stopped. Test-generated changes to the earlier v0.1.1 evidence were restored.

## Native Linux verification

On 2026-11-30, Fieldwork was built in an Ubuntu 24.04.5 LTS x86_64 container
with glibc 2.39 and [CPython 3.14.10](https://www.python.org/downloads/release/python-31410/).
CPython was built from the checksum-verified source tarball. Fieldwork used
the pinned Linux wheelhouse and the vendored pyasn1 wheel. The working copy was
based on `2873a2e` with the Linux port changes. The onedir bundle contains 218
ELF files and the highest referenced GLIBC symbol version is 2.38.

| Check | Result | Evidence |
| --- | --- | --- |
| Ubuntu native build and packaging | PASS. ELF x86_64 onedir bundle, amd64 .deb and portable tar.gz | [ubuntu-build.txt](evidence/ubuntu-build.txt) |
| Ubuntu source tests | 106 passed in 262.795 seconds, including real Secret Service | [ubuntu-tests.txt](evidence/ubuntu-tests.txt) |
| Ubuntu artifact verification | PASS. SHA-256, Xvfb smoke for onedir, extracted archive and installed .deb, plus unchanged encrypted workspace after package removal | [ubuntu-smoke.txt](evidence/ubuntu-smoke.txt) |
| Debian 13.8 source tests | 106 passed in 344.137 seconds with distribution Python 3.13.5 and glibc 2.41, including real Secret Service | [debian-tests.txt](evidence/debian-tests.txt) |
| Debian 13.8 package verification | PASS. The same Ubuntu-built amd64 .deb installed and ran under Xvfb. Its removal preserved the encrypted workspace checksum | [debian-smoke.txt](evidence/debian-smoke.txt) |

The GUI smoke used Xvfb and GNOME Keyring in a disposable D-Bus session, with
the independent SNMP4J loopback agent. It verified an SNMPv3 authPriv BULK WALK
returning seven OIDs, offline MIB import and encrypted state. Native Wayland
remains pending. The first Ubuntu build identified a missing XCB library in
the build environment. The guide and Ubuntu CI dependency list now include
`libxcb-shape0`, which was already declared by the .deb package.

## Reproduce

See [the Linux guide](../../LINUX.md) for prerequisites and launch instructions.
On Linux x86_64, run `bash build-linux.sh` from the repository root. The expected
artifacts go to `release/`; the native onedir executable goes to
`build/linux-staging/Fieldwork/Fieldwork`.

The locally verified Windows executable is
`build/windows-port-staging/Fieldwork/Fieldwork.exe`. The application version remains
0.1.1; Linux downloads are added separately to the existing release.

## Published source provenance

The Linux binary embeds `commit: source archive` because the native build ran
outside a Git checkout. Its `source_sha256` is
`0d9103d58700320e8f2f476e2461c9ed5be51e04e202812ca2a0d0a80394f5b6`.
Before publication, this fingerprint was reproduced from the current source bytes
using the builder's Linux path ordering. The Linux source ZIP preserves those
bytes; Git stores normalized text line endings. A separate Linux build metadata
asset associates the binaries with the published source commit. The original
Windows release tag and downloads are retained.
