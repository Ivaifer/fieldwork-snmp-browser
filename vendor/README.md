# pyasn1 0.6.5+fieldwork.1

Upstream: https://github.com/pyasn1/pyasn1, PyPI release 0.6.5; original wheel and
PyPI provenance/SHA-256 are preserved in `upstream/`. Original BSD license is
included unchanged in both wheels. Fieldwork's patch is described below; this is
a locally maintained build, not an official upstream release.

The only functional change is in `pyasn1/compat/integer.py:to_bytes`:

```diff
-    length = max(value.bit_length(), length)
+    length = max((~value if signed and value < 0 else value).bit_length(), length)
```

For negative signed integers the width excludes redundant sign bits: -128 needs
one content octet, not two. Python's existing `int.to_bytes(..., signed=True)`
continues to perform the conversion; the existing upstream BER encoder is used
without modification. No packet rewriting or application-specific encoder is used.
Package metadata and version are updated to distinguish the patched build.

Rebuild offline from the preserved original wheel:
`./.venv/Scripts/python.exe tools/build_pyasn1.py`.
The first acquisition, only if the original wheel is absent, downloads PyPI's
official artifact and verifies its digest against PyPI metadata.

Maintenance: when changing pyasn1, re-evaluate this correction against upstream,
run the negative boundary and independent interoperability tests, and remove this
local build only when the replacement passes them. Record changed licenses and
versions in THIRD-PARTY and the verification report.
