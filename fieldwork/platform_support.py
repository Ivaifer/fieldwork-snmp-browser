"""Platform paths and account-bound encryption; no plaintext fallback."""
import os
import base64
import hashlib
from pathlib import Path
import sys
from contextlib import contextmanager

_key_identity = None  # Fingerprint only; the encryption key is never cached.


def workspace_directory(program_root):
    if sys.platform == "win32":
        return Path(program_root) / "FieldworkData"
    value = os.environ.get("XDG_DATA_HOME", "")
    base = Path(value) if value and Path(value).is_absolute() else Path.home() / ".local/share"
    # Configuration, MIB cache and snapshots form one locked, encrypted workspace.
    return base / "fieldwork"


@contextmanager
def account_key_lock():
    # Multiple independent workspaces may be opened concurrently. Serialize the
    # first account-key creation so neither workspace gets an orphaned key.
    if sys.platform != "linux":
        yield
        return
    import fcntl
    directory = workspace_directory(Path.home())
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(directory / "keyring.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def linux_key(create=False):
    with account_key_lock():
        return _linux_key(create)


def _linux_key(create=False):
    """Read the persistent account key directly from Secret Service over D-Bus.

    Do not cache it: locking the collection must prevent subsequent access.
    Never use a session collection or create a replacement key while decrypting.
    """
    from .i18n import t
    global _key_identity
    connection = None
    try:
        import secretstorage
        connection = secretstorage.dbus_init()
        collection = secretstorage.get_default_collection(connection)
        if collection.is_locked():
            collection.unlock(timeout=30)
        collection.ensure_not_locked()
        attributes = {"application": "org.fieldwork.snmp", "purpose": "workspace-key-v1"}
        items = list(collection.search_items(attributes))
        if items:
            key = items[0].get_secret()
        elif create and _key_identity is None:
            key = base64.urlsafe_b64encode(os.urandom(32))
            collection.create_item("Fieldwork SNMP encryption key", attributes, key,
                                   replace=False, content_type="application/octet-stream")
        else:
            raise ValueError("Account key not found")
        if len(base64.b64decode(key, altchars=b"-_", validate=True)) != 32:
            raise ValueError("Invalid account key")
        identity = hashlib.sha256(key).digest()
        if _key_identity is not None and _key_identity != identity:
            raise ValueError("Account key changed during this session")
        _key_identity = identity
        return key
    except Exception as exc:
        # D-Bus failures may contain service details; show a stable, useful error.
        raise OSError(t("error.secret_service")) from exc
    finally:
        if connection is not None:
            connection.close()


LINUX_MAGIC = b"FWL1\0"


def linux_crypt(raw, protect):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    from .i18n import t
    if not protect and not raw.startswith(LINUX_MAGIC):
        raise ValueError(t("error.protection_platform"))
    cipher = AESGCM(base64.urlsafe_b64decode(linux_key(create=protect)))
    if protect:
        nonce = os.urandom(12)
        return LINUX_MAGIC + nonce + cipher.encrypt(nonce, raw, LINUX_MAGIC)
    payload = raw[len(LINUX_MAGIC):]
    if len(payload) < 28:
        raise ValueError(t("error.protected_data"))
    try:
        return cipher.decrypt(payload[:12], payload[12:], LINUX_MAGIC)
    except InvalidTag as exc:
        raise ValueError(t("error.protected_data")) from exc
