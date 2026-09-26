"""Secrets stay in an OS credential store or in process memory, never SQLite."""

import ctypes
import hashlib
import os
import threading
from ctypes import wintypes

from . import store

_session = {}
_lock = threading.RLock()


def identity(endpoint):
    return (
        "MatPilot/"
        + hashlib.sha256(
            (str(store.data_dir().resolve()) + "|" + endpoint).encode()
        ).hexdigest()
    )


class Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def windows_api():
    api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    api.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(Credential)),
    ]
    api.CredReadW.restype = wintypes.BOOL
    api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    api.CredDeleteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def os_store(name, secret=None, delete=False):
    if os.name == "nt":
        api = windows_api()
        if delete:
            if not api.CredDeleteW(name, 1, 0) and ctypes.get_last_error() != 1168:
                raise OSError("Credential deletion failed")
            return None
        if secret is not None:
            blob = secret.encode("utf-16-le")
            buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
            credential = Credential(
                Type=1,
                TargetName=name,
                CredentialBlobSize=len(blob),
                CredentialBlob=buffer,
                Persist=2,
                UserName="MatPilot",
            )
            if not api.CredWriteW(ctypes.byref(credential), 0):
                raise OSError("Credential storage unavailable")
            return None
        pointer = ctypes.POINTER(Credential)()
        if not api.CredReadW(name, 1, 0, ctypes.byref(pointer)):
            if ctypes.get_last_error() == 1168:
                return ""
            raise OSError("Credential storage unavailable")
        try:
            return ctypes.string_at(
                pointer.contents.CredentialBlob, pointer.contents.CredentialBlobSize
            ).decode("utf-16-le")
        finally:
            api.CredFree(pointer)
    import keyring

    backend = keyring.get_keyring()
    if type(backend).__module__ not in {
        "keyring.backends.macOS",
        "keyring.backends.SecretService",
        "keyring.backends.kwallet",
    }:
        raise OSError("No supported OS credential store")
    if delete:
        if backend.get_password("MatPilot", name):
            backend.delete_password("MatPilot", name)
        return None
    if secret is not None:
        backend.set_password("MatPilot", name, secret)
        return None
    return backend.get_password("MatPilot", name) or ""


def put(endpoint, secret, remember=False, clear_persisted=False):
    name = identity(endpoint)
    with _lock:
        _session[name] = secret
        if remember:
            try:
                os_store(name, secret)
                return "os"
            except Exception:
                return "session"
        # Clear an earlier persisted credential when the user chooses session-only.
        if clear_persisted:
            try:
                os_store(name, delete=True)
            except Exception:
                raise ValueError(
                    "无法移除原有系统凭据，请先在系统凭据管理器中删除 MatPilot 条目"
                ) from None
    return "session"


def get(endpoint, persistence):
    name = identity(endpoint)
    with _lock:
        if name in _session:
            return _session[name]
    if persistence == "os":
        try:
            value = os_store(name) or ""
            if value:
                with _lock:
                    _session[name] = value
            return value
        except Exception:
            return ""
    return ""


def forget(endpoint, persisted=False):
    name = identity(endpoint)
    with _lock:
        if persisted:
            try:
                os_store(name, delete=True)
            except Exception:
                raise ValueError(
                    "无法移除系统凭据，请在系统凭据管理器中删除 MatPilot 条目"
                ) from None
        _session.pop(name, None)


def redact(value):
    with _lock:
        secrets = [secret for secret in _session.values() if secret]
    for secret in secrets:
        value = value.replace(secret, "[REDACTED]")
    return value
