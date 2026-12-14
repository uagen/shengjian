# -*- coding: utf-8 -*-
"""使用 Windows DPAPI 保护本机 API Key。

DPAPI 将密钥绑定到当前 Windows 用户；把配置文件复制到其他账户/电脑后
无法解密，需要重新填写 API Key。非 Windows 平台不支持此保护。
"""

from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes

_ENTROPY = b"shengjian-api-key-v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class SecretError(Exception):
    pass


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _make_blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _crypt(protect: bool, data: bytes) -> bytes:
    if sys.platform != "win32":
        raise SecretError("API Key 加密仅支持 Windows DPAPI")

    input_blob, input_buffer = _make_blob(data)
    entropy_blob, entropy_buffer = _make_blob(_ENTROPY)
    output_blob = _DataBlob()

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(input_blob),
            "shengjian-api-key",
            ctypes.byref(entropy_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output_blob),
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(input_blob),
            None,
            ctypes.byref(entropy_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output_blob),
        )
    if not ok:
        raise SecretError(f"DPAPI 操作失败（错误码 {ctypes.GetLastError()}）")
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(output_blob.pbData)


def protect_key(plaintext: str) -> str:
    if not plaintext:
        return ""
    try:
        encrypted = _crypt(True, plaintext.encode("utf-8"))
        return base64.urlsafe_b64encode(encrypted).decode("ascii")
    except SecretError:
        raise
    except Exception as exc:
        raise SecretError(f"无法加密 API Key：{exc}")


def unprotect_key(encoded: str) -> str:
    if not encoded:
        return ""
    try:
        raw = base64.urlsafe_b64decode(encoded.encode("ascii"))
        return _crypt(False, raw).decode("utf-8")
    except SecretError:
        raise
    except Exception as exc:
        raise SecretError(f"无法解密 API Key：{exc}")
