"""Reject unusable bundles and keep common dependency pins aligned."""
from pathlib import Path
import tempfile
import unittest

from tools.package_linux import validate_bundle

ROOT = Path(__file__).resolve().parents[1]


class LinuxPackagingTests(unittest.TestCase):
    def test_common_dependency_pins_match_windows(self):
        windows = set((ROOT / "requirements-lock.txt").read_text().splitlines())
        linux = set((ROOT / "requirements-linux-lock.txt").read_text().splitlines())
        self.assertEqual(windows - linux, {"pefile==2024.8.26", "pywin32-ctypes==0.2.3"})
        self.assertEqual(linux - windows, {"SecretStorage==3.5.0", "jeepney==0.9.0"})

    def test_reject_non_linux_executable_and_missing_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory)
            exe = bundle / "Fieldwork"
            exe.write_bytes(b"MZ" + bytes(30))
            with self.assertRaisesRegex(ValueError, "ELF"):
                validate_bundle(bundle)
            header = bytearray(20)
            header[:6] = b"\x7fELF\x02\x01"
            header[18:20] = b"\x3e\x00"
            exe.write_bytes(header)
            exe.chmod(0o755)
            with self.assertRaisesRegex(ValueError, "Missing bundled resource"):
                validate_bundle(bundle)

    def test_reject_workspace_in_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory)
            header = bytearray(20)
            header[:6] = b"\x7fELF\x02\x01"
            header[18:20] = b"\x3e\x00"
            exe = bundle / "Fieldwork"
            exe.write_bytes(header)
            exe.chmod(0o755)
            for resource in ("assets/catalog.json", "assets/i18n/en.json", "assets/i18n/ru.json", "assets/fieldwork.png"):
                target = bundle / "_internal" / resource
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"fixture")
            validate_bundle(bundle)
            (bundle / "workspace.dat").write_bytes(b"private")
            with self.assertRaisesRegex(ValueError, "user data"):
                validate_bundle(bundle)
