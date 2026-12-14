# -*- coding: utf-8 -*-
"""本地 API 配置存储。

API Key 使用 Windows DPAPI 加密后写入本机项目目录下的 .shengjian-config.json，
不进入浏览器 localStorage，也不会被 HTTP 静态服务暴露。
"""

from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlparse

from secret_store import SecretError, protect_key, unprotect_key

PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("SHENGJIAN_CONFIG", PROJECT_ROOT / ".shengjian-config.json"))

DEFAULT_CONFIG = {
    "asr": {
        "mode": "browser",  # browser | api | iflytek
        "base_url": "",
        "model": "",
        "api_key": "",
    },
    "translation": {
        "mode": "local",  # local | ai
        "base_url": "",
        "model": "",
        "api_key": "",
    },
    "iflytek": {
        "app_id": "",
        "api_key": "",
        "api_secret": "",
    },
    "glossary": "",
}


class ConfigError(ValueError):
    pass


def mask_key(key: str) -> str:
    key = key or ""
    if not key:
        return ""
    if len(key) <= 8:
        return "已保存"
    return key[:3] + "…" + key[-4:]


def _normalize_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ConfigError("Base URL 必须是有效的 http(s) 地址")
    return value.rstrip("/")


def _normalize_section(name: str, raw, current, valid_modes, require_when_enabled) -> dict:
    section = deepcopy(current)
    if not isinstance(raw, dict):
        return section

    if "mode" in raw:
        mode = str(raw.get("mode", "")).strip()
        if mode not in valid_modes:
            raise ConfigError(f"{name} 的工作模式无效")
        section["mode"] = mode

    if "base_url" in raw:
        section["base_url"] = _normalize_url(str(raw.get("base_url", "")))
    if "model" in raw:
        section["model"] = str(raw.get("model", "")).strip()[:160]

    new_key = raw.get("api_key")
    if isinstance(new_key, str) and new_key.strip():
        section["api_key"] = new_key.strip()
    if raw.get("clear_api_key"):
        section["api_key"] = ""

    if section["mode"] in require_when_enabled:
        missing = []
        if not section.get("base_url"):
            missing.append("Base URL")
        if not section.get("model"):
            missing.append("模型")
        if not section.get("api_key"):
            missing.append("API Key")
        if missing:
            raise ConfigError(f"{name} 启用前请填写：" + "、".join(missing))

    return section


class ConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._needs_migration = False
        self._encryption_ok = True
        self._data = self._read()
        if self._needs_migration:
            try:
                self._write()
                self._needs_migration = False
            except Exception:
                # 迁移失败时不让服务无法启动；下次保存会再次尝试。
                self._encryption_ok = False

    def _read(self) -> dict:
        data = deepcopy(DEFAULT_CONFIG)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return data
        except Exception:
            return data
        if not isinstance(raw, dict):
            return data
        for name in ("asr", "translation"):
            section = raw.get(name)
            if not isinstance(section, dict):
                continue
            target = data[name]
            mode = section.get("mode")
            valid = ("browser", "api", "iflytek") if name == "asr" else ("local", "ai")
            if mode in valid:
                target["mode"] = mode
            for field in ("base_url", "model"):
                value = section.get(field)
                if isinstance(value, str):
                    target[field] = value
            encrypted = section.get("api_key_enc")
            plaintext = section.get("api_key")
            if isinstance(encrypted, str) and encrypted:
                try:
                    target["api_key"] = unprotect_key(encrypted)
                except SecretError:
                    target["api_key"] = ""
            elif isinstance(plaintext, str) and plaintext:
                target["api_key"] = plaintext
                self._needs_migration = True

        iflytek = raw.get("iflytek")
        if isinstance(iflytek, dict):
            target = data["iflytek"]
            app_id = iflytek.get("app_id")
            if isinstance(app_id, str):
                target["app_id"] = app_id.strip()[:80]
            for field in ("api_key", "api_secret"):
                encrypted = iflytek.get(field + "_enc")
                plaintext = iflytek.get(field)
                if isinstance(encrypted, str) and encrypted:
                    try:
                        target[field] = unprotect_key(encrypted)
                    except SecretError:
                        target[field] = ""
                elif isinstance(plaintext, str) and plaintext:
                    target[field] = plaintext
                    self._needs_migration = True

        glossary = raw.get("glossary")
        if isinstance(glossary, str):
            data["glossary"] = glossary[:2000]
        return data

    def _write(self) -> None:
        serialized = {}
        for name in ("asr", "translation"):
            section = dict(self._data[name])
            key = section.pop("api_key", "")
            if key:
                try:
                    section["api_key_enc"] = protect_key(key)
                except SecretError:
                    raise ConfigError("API Key 加密失败，未保存到磁盘")
            serialized[name] = section

        iflytek = dict(self._data["iflytek"])
        app_id = str(iflytek.pop("app_id", "") or "").strip()
        iflytek["app_id"] = app_id
        for field in ("api_key", "api_secret"):
            value = iflytek.pop(field, "")
            if value:
                try:
                    iflytek[field + "_enc"] = protect_key(value)
                except SecretError:
                    raise ConfigError("讯飞凭据加密失败，未保存到磁盘")
        serialized["iflytek"] = iflytek
        serialized["glossary"] = self._data.get("glossary", "")
        payload = json.dumps(serialized, ensure_ascii=False, indent=2)
        temp_path = self.path.with_name(self.path.name + ".tmp")
        temp_path.write_text(payload, encoding="utf-8")
        os.replace(temp_path, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _public_section(self, name: str) -> dict:
        section = self._data[name]
        key = section.get("api_key", "")
        return {
            "mode": section.get("mode", ""),
            "base_url": section.get("base_url", ""),
            "model": section.get("model", ""),
            "configured": bool(section.get("base_url") and section.get("model") and key),
            "api_key_hint": mask_key(key),
        }

    def _public_iflytek(self) -> dict:
        section = self._data["iflytek"]
        key = section.get("api_key", "")
        secret = section.get("api_secret", "")
        return {
            "app_id": section.get("app_id", ""),
            "configured": bool(section.get("app_id") and key and secret),
            "api_key_hint": mask_key(key),
            "api_secret_hint": mask_key(secret),
        }

    def public(self) -> dict:
        with self._lock:
            asr = self._public_section("asr")
            iflytek = self._public_iflytek()
            if asr.get("mode") == "iflytek":
                asr["configured"] = iflytek["configured"]
            return {
                "asr": asr,
                "iflytek": iflytek,
                "translation": self._public_section("translation"),
                "glossary": self._data.get("glossary", ""),
                "key_storage": "local_file",
                "key_encryption": "windows_dpapi" if self._encryption_ok else "unavailable",
            }

    def asr(self) -> dict:
        with self._lock:
            return deepcopy(self._data["asr"])

    def iflytek(self) -> dict:
        with self._lock:
            return deepcopy(self._data["iflytek"])

    def translation(self) -> dict:
        with self._lock:
            return deepcopy(self._data["translation"])

    def glossary(self) -> str:
        with self._lock:
            return self._data.get("glossary", "")

    def update(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ConfigError("配置格式错误")
        with self._lock:
            asr_raw = payload.get("asr") if isinstance(payload.get("asr"), dict) else payload
            tr_raw = payload.get("translation") if isinstance(payload.get("translation"), dict) else payload
            new_asr = _normalize_section(
                "语音识别", asr_raw, self._data["asr"],
                valid_modes=("browser", "api", "iflytek"), require_when_enabled=("api",),
            )
            new_tr = _normalize_section(
                "AI 翻译", tr_raw, self._data["translation"],
                valid_modes=("local", "ai"), require_when_enabled=("ai",),
            )
            iflytek_raw = payload.get("iflytek") if isinstance(payload.get("iflytek"), dict) else {}
            new_iflytek = deepcopy(self._data["iflytek"])
            app_id = iflytek_raw.get("app_id")
            if isinstance(app_id, str):
                new_iflytek["app_id"] = app_id.strip()[:80]
            for field in ("api_key", "api_secret"):
                new_value = iflytek_raw.get(field)
                if isinstance(new_value, str) and new_value.strip():
                    new_iflytek[field] = new_value.strip()
                if iflytek_raw.get("clear_" + field):
                    new_iflytek[field] = ""
            if new_asr.get("mode") == "iflytek":
                missing = []
                if not new_iflytek.get("app_id"):
                    missing.append("APPID")
                if not new_iflytek.get("api_key"):
                    missing.append("APIKey")
                if not new_iflytek.get("api_secret"):
                    missing.append("APISecret")
                if missing:
                    raise ConfigError("讯飞流式识别启用前请填写：" + "、".join(missing))
            glossary = payload.get("glossary")
            if not isinstance(glossary, str):
                glossary = self._data.get("glossary", "")
            glossary = glossary.strip()[:2000]
            old = deepcopy(self._data)
            self._data = {
                "asr": new_asr,
                "translation": new_tr,
                "iflytek": new_iflytek,
                "glossary": glossary,
            }
            try:
                self._write()
            except Exception as exc:
                self._data = old
                raise ConfigError(f"配置保存失败：{exc}")
            asr = self._public_section("asr")
            iflytek = self._public_iflytek()
            if asr.get("mode") == "iflytek":
                asr["configured"] = iflytek["configured"]
            return {
                "asr": asr,
                "iflytek": iflytek,
                "translation": self._public_section("translation"),
                "glossary": self._data.get("glossary", ""),
                "key_storage": "local_file",
                "key_encryption": "windows_dpapi" if self._encryption_ok else "unavailable",
            }
