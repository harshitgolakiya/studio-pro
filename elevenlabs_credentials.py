"""Store the user's ElevenLabs key in the operating system's credential store."""
from __future__ import annotations

import os
import sys


_SERVICE = "Shadow ElevenLabs"
_ACCOUNT = "api-key"


def _credential_store():
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring
        store = WinVaultKeyring()
        store.persist = "local machine"
        return store
    if sys.platform == "darwin":
        from keyring.backends.macOS import Keyring
        return Keyring()
    raise RuntimeError("The system credential store is unavailable on this platform.")


def saved_elevenlabs_key() -> str:
    try:
        return _credential_store().get_password(_SERVICE, _ACCOUNT) or ""
    except Exception:
        raise RuntimeError("Could not read the system credential store.") from None


def get_elevenlabs_key() -> str:
    try:
        key = saved_elevenlabs_key()
    except RuntimeError:
        key = ""
    return key or os.environ.get("ELEVENLABS_API_KEY", "").strip()


def save_elevenlabs_key(key: str) -> None:
    try:
        _credential_store().set_password(_SERVICE, _ACCOUNT, key)
    except Exception:
        raise RuntimeError("The system credential store could not save the key.") from None


def remove_elevenlabs_key() -> None:
    try:
        store = _credential_store()
        if store.get_password(_SERVICE, _ACCOUNT) is not None:
            store.delete_password(_SERVICE, _ACCOUNT)
    except Exception:
        raise RuntimeError("The system credential store could not remove the key.") from None
