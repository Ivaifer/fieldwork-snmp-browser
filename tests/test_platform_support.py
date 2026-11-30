"""Account protection, platform boundaries and workspace location contracts."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
from fieldwork import platform_support as platform
from fieldwork.storage import StateStore, dpapi, export_profiles, import_profiles
from dataclasses import asdict
from fieldwork.domain import Device
from fieldwork.i18n import system_language
from fieldwork.observations import Snapshot, save_snapshot, load_snapshot
from fieldwork.domain import Binding


class PlatformTests(unittest.TestCase):
    def test_linux_language_precedence(self):
        with patch.object(sys, "platform", "linux"), patch.dict(os.environ, {"LANG": "ru_RU.UTF-8"}, clear=True):
            self.assertEqual(system_language(), "ru")
            os.environ["LC_ALL"] = "C.UTF-8"
            os.environ["LANGUAGE"] = "ru:en"
            self.assertEqual(system_language(), "en")
            os.environ["LC_ALL"] = "en_US.UTF-8"
            self.assertEqual(system_language(), "ru")
            os.environ["LANGUAGE"] = "fr:en"
            self.assertEqual(system_language(), "en")
    def test_xdg_and_windows_workspace(self):
        absolute = str(Path(tempfile.gettempdir()).resolve() / "fieldwork-test")
        with patch.object(sys, "platform", "linux"), patch.dict(os.environ, {"XDG_DATA_HOME": absolute}):
            self.assertEqual(platform.workspace_directory("/opt/fieldwork"), Path(absolute) / "fieldwork")
        with patch.object(sys, "platform", "linux"), patch.dict(os.environ, {"XDG_DATA_HOME": "relative"}):
            self.assertEqual(platform.workspace_directory("/opt/fieldwork"), Path.home() / ".local/share/fieldwork")
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(platform.workspace_directory("program"), Path("program/FieldworkData"))

    def test_linux_state_and_export_are_authenticated(self):
        key = Fernet.generate_key()
        with tempfile.TemporaryDirectory() as directory, patch.object(sys, "platform", "linux"), patch.object(platform, "linux_key", return_value=key), patch("fieldwork.storage.linux_key", return_value=key):
            store = StateStore(directory)
            profiles = [{"name": "lab", "device": asdict(Device(community="test-secret")), "favorite": False}]
            store.save({"profiles": profiles})
            raw = store.path.read_bytes()
            self.assertNotIn(b"test-secret", raw)
            self.assertEqual(store.load()["profiles"], profiles)
            exported = Path(directory) / "profiles.json"
            export_profiles(exported, profiles, True)
            self.assertNotIn(b"test-secret", exported.read_bytes())
            self.assertEqual(import_profiles(exported), profiles)
            snapshot = Snapshot.capture(Device(), "GET", [(1, 3)],
                                        [Binding((1, 3, 1), "OCTET STRING", "snapshot secret", b"snapshot secret", None)])
            snapshot_file = Path(directory) / "result.fwsnap"
            save_snapshot(snapshot_file, snapshot)
            self.assertNotIn(b"snapshot secret", snapshot_file.read_bytes())
            self.assertEqual(load_snapshot(snapshot_file).values, snapshot.values)
            store.path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            with self.assertRaises(ValueError):
                store.load()
            store.path.write_bytes(raw)
            with patch.object(platform, "linux_key", return_value=Fernet.generate_key()):
                with self.assertRaises(ValueError):
                    store.load()
            if os.name != "nt":
                self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(store.root.stat().st_mode & 0o777, 0o700)

    def test_unavailable_backend_does_not_replace_good_state(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(directory)
            store.path.write_bytes(b"previous encrypted state")
            with patch.object(sys, "platform", "linux"), patch("fieldwork.storage.linux_key", side_effect=OSError("locked")) as backend:
                with self.assertRaises(OSError):
                    store.save({"secret": "do not persist"})
                backend.assert_called_once_with(create=False)
            self.assertEqual(store.path.read_bytes(), b"previous encrypted state")
            self.assertEqual(list(store.root.iterdir()), [store.path])

    def test_platform_files_rejected(self):
        with patch.object(sys, "platform", "linux"):
            with self.assertRaises(ValueError):
                dpapi(b"Windows ciphertext", False)
        with patch.object(sys, "platform", "win32"):
            with self.assertRaises(ValueError):
                dpapi(platform.LINUX_MAGIC + b"token", False)

    def test_secret_service_lifecycle(self):
        collection = Mock()
        connection = Mock()
        collection.is_locked.return_value = True
        collection.search_items.return_value = []
        service = SimpleNamespace(dbus_init=Mock(return_value=connection),
                                  get_default_collection=Mock(return_value=collection))
        with patch.dict(sys.modules, {"secretstorage": service}), patch.object(platform, "_key_identity", None):
            with self.assertRaises(OSError):
                platform.linux_key(create=False)
            collection.create_item.assert_not_called()
            key = platform.linux_key(create=True)
            Fernet(key)
            collection.unlock.assert_called_with(timeout=30)
            collection.create_item.assert_called_once()
            collection.search_items.return_value = [SimpleNamespace(get_secret=lambda: key)]
            self.assertEqual(platform.linux_key(), key)
            collection.search_items.return_value = []
            with self.assertRaises(OSError):
                platform.linux_key(create=True)
            collection.create_item.assert_called_once()
            collection.search_items.return_value = [SimpleNamespace(get_secret=Fernet.generate_key)]
            with self.assertRaises(OSError):
                platform.linux_key()
            collection.ensure_not_locked.side_effect = RuntimeError("locked")
            with self.assertRaises(OSError):
                platform.linux_key()
            self.assertEqual(connection.close.call_count, 6)


@unittest.skipUnless(sys.platform == "linux", "Real Secret Service integration requires Linux")
class LinuxIntegrationTests(unittest.TestCase):
    def test_real_secret_service_roundtrip(self):
        # This test intentionally fails if Linux CI has no working keyring.
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(directory)
            store.save({"community": "integration-secret"})
            self.assertEqual(store.load()["community"], "integration-secret")
            self.assertNotIn(b"integration-secret", store.path.read_bytes())
