# -*- coding: utf-8 -*-
"""声笺的本地启动服务。

只监听 127.0.0.1:8765，为语音笔记页面提供 localhost 来源，
让浏览器的麦克风权限与本地存储工作得更稳定。
"""

import base64
import ctypes
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote, urlsplit

from cloud_api import CloudAPIError, transcribe_audio, translate_text
from cloud_config import CONFIG_PATH, ConfigError, ConfigStore
from docx_export import build_docx
from iflytek_api import IflytekAuthError, build_iat_auth_url
from translator import TranslationEngine, TranslationError

HOST = "127.0.0.1"
PORT = 8765
ROOT = Path(__file__).resolve().parent
PING_PATH = "/__shengjian_ping"
STATUS_PATH = "/api/translate/status"
TRANSLATE_PATH = "/api/translate"
WARM_PATH = "/api/translate/warm"
CONFIG_PATH_API = "/api/config"
ASR_PATH = "/api/asr"
IFLYTEK_AUTH_PATH = "/api/iflytek/auth"
DOCX_EXPORT_PATH = "/api/export/docx"
URL = f"http://{HOST}:{PORT}/"

MAX_JSON_BYTES = 100_000
MAX_ASR_JSON_BYTES = 16_000_000
MAX_ASR_AUDIO_BYTES = 10_000_000
MAX_EXPORT_JSON_BYTES = 8_000_000

translation_engine = TranslationEngine(ROOT / "models")
config_store = ConfigStore(CONFIG_PATH)

_ai_cache: "OrderedDict[tuple, str]" = OrderedDict()
_ai_cache_lock = threading.Lock()
_AI_CACHE_LIMIT = 200


def _ai_cache_get(key):
    with _ai_cache_lock:
        value = _ai_cache.get(key)
        if value is not None:
            _ai_cache.move_to_end(key)
        return value


def _ai_cache_set(key, value):
    with _ai_cache_lock:
        _ai_cache[key] = value
        if len(_ai_cache) > _AI_CACHE_LIMIT:
            _ai_cache.popitem(last=False)


def _public_config():
    data = config_store.public()
    data["local_translation_available"] = translation_engine.status()["available"]
    return data


def _translation_status():
    cfg = config_store.translation()
    local = translation_engine.status()
    if cfg.get("mode") == "ai":
        configured = bool(cfg.get("base_url") and cfg.get("model") and cfg.get("api_key"))
        return {
            "available": configured,
            "mode": "ai",
            "engine": ("AI · " + cfg.get("model", "")) if configured else "AI 翻译",
            "model": cfg.get("model", ""),
            "local_available": local["available"],
            "detail": "" if configured else "请先在设置中配置 AI 翻译的 Base URL、模型和 API Key",
        }
    result = dict(local)
    result["mode"] = "local"
    result["local_available"] = local.get("available", False)
    return result

# 页面每 20 秒发一次心跳；连续 10 分钟没有页面访问就自动退出。
IDLE_TIMEOUT = 600
_last_ping = time.monotonic()
_ping_lock = threading.Lock()


def touch():
    global _last_ping
    with _ping_lock:
        _last_ping = time.monotonic()


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self, max_bytes=MAX_JSON_BYTES):
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            raise ValueError("请求为空")
        if length > max_bytes:
            raise ValueError("请求过大")
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("请求必须是 JSON 对象")
        return payload

    def do_GET(self):
        touch()
        path = urlsplit(self.path).path
        if path == PING_PATH:
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if path == STATUS_PATH:
            self._send_json(200, _translation_status())
            return
        if path == CONFIG_PATH_API:
            try:
                self._send_json(200, _public_config())
            except Exception as exc:
                self._send_json(500, {"error": f"读取配置失败：{exc}"})
            return
        # Only the app shell is public. Runtime, models, config, and source
        # files stay on disk and are never exposed through the HTTP server.
        if path in ("/", "/index.html"):
            super().do_GET()
            return
        self.send_error(404, "Not found")

    def do_POST(self):
        touch()
        path = urlsplit(self.path).path

        if path == CONFIG_PATH_API:
            try:
                payload = self._read_json()
                config_store.update(payload)
                self._send_json(200, _public_config())
            except (ConfigError, ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"保存设置失败：{exc}"})
            return

        if path == ASR_PATH:
            try:
                payload = self._read_json(MAX_ASR_JSON_BYTES)
                cfg = config_store.asr()
                if cfg.get("mode") != "api":
                    self._send_json(400, {"error": "云端语音识别未启用，请先在设置中启用并配置"})
                    return
                encoded = payload.get("audio_base64", "")
                if not isinstance(encoded, str) or not encoded:
                    raise ValueError("缺少录音数据")
                if len(encoded) > MAX_ASR_JSON_BYTES:
                    raise ValueError("录音数据过大")
                try:
                    audio = base64.b64decode(encoded, validate=True)
                except Exception:
                    raise ValueError("录音数据格式错误")
                if not audio:
                    raise ValueError("录音为空")
                if len(audio) > MAX_ASR_AUDIO_BYTES:
                    raise ValueError("录音片段过大（最多 10 MB）")
                mime = str(payload.get("mime_type", "audio/webm"))
                language = str(payload.get("language", ""))
                if language not in ("zh", "en"):
                    language = ""
                started = time.perf_counter()
                text = transcribe_audio(audio, mime, language, cfg)
                self._send_json(200, {
                    "text": text,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    "engine": "Whisper API",
                })
            except CloudAPIError as exc:
                self._send_json(exc.status if exc.status in (400, 401, 403, 422, 429, 504) else 502,
                                {"error": str(exc)})
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(502, {"error": f"语音识别失败：{exc}"})
            return

        if path == IFLYTEK_AUTH_PATH:
            try:
                asr = config_store.asr()
                if asr.get("mode") != "iflytek":
                    self._send_json(400, {"error": "讯飞流式识别未启用，请先在设置中切换"})
                    return
                creds = config_store.iflytek()
                url = build_iat_auth_url(
                    creds.get("app_id", ""),
                    creds.get("api_key", ""),
                    creds.get("api_secret", ""),
                )
                self._send_json(200, {
                    "url": url,
                    "app_id": creds.get("app_id", ""),
                    "host": "iat-api.xfyun.cn",
                })
            except IflytekAuthError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"生成讯飞鉴权地址失败：{exc}"})
            return

        if path == DOCX_EXPORT_PATH:
            try:
                payload = self._read_json(MAX_EXPORT_JSON_BYTES)
                notes = payload.get("notes")
                if not isinstance(notes, list) or not notes:
                    raise ValueError("没有可导出的笔记")
                if len(notes) > 500:
                    raise ValueError("一次最多导出 500 条笔记")
                for note in notes:
                    if not isinstance(note, dict):
                        raise ValueError("笔记数据格式错误")
                data = build_docx(payload)
                filename = str(payload.get("filename") or "声笺导出.docx")
                filename = filename.replace("\\", "/").split("/")[-1].replace("\r", "").replace("\n", "")
                filename = filename.replace('"', "").strip() or "声笺导出.docx"
                if not filename.lower().endswith(".docx"):
                    filename += ".docx"
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
                self.send_header(
                    "Content-Disposition",
                    "attachment; filename=\"shengjian-export.docx\"; "
                    f"filename*=UTF-8''{quote(filename)}",
                )
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"生成 Word 文档失败：{exc}"})
            return

        if path == WARM_PATH:
            try:
                payload = self._read_json()
                source = str(payload.get("source", ""))
                target = str(payload.get("target", ""))
                cfg = config_store.translation()
                if cfg.get("mode") == "ai":
                    self._send_json(200, {"ok": True, "mode": "ai", "loaded": "cloud"})
                    return
                translation_engine.warmup(source, target)
                self._send_json(200, {"ok": True, "mode": "local", "loaded": f"{source}_{target}"})
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if path == TRANSLATE_PATH:
            try:
                payload = self._read_json()
                text = str(payload.get("text", "")).strip()
                source = str(payload.get("source", ""))
                target = str(payload.get("target", ""))
                if not text:
                    raise ValueError("文本为空")
                if len(text) > 4000:
                    raise ValueError("文本过长（最多 4000 个字符）")
                if source not in ("zh", "en") or target not in ("zh", "en") or source == target:
                    raise ValueError("不支持的翻译语言")

                cfg = config_store.translation()
                glossary = config_store.glossary()
                if cfg.get("mode") == "ai":
                    if not (cfg.get("base_url") and cfg.get("model") and cfg.get("api_key")):
                        self._send_json(422, {"error": "AI 翻译尚未配置，请在设置中填写 Base URL、模型和 API Key"})
                        return
                    cache_key = (cfg.get("base_url"), cfg.get("model"), source, target, glossary, text)
                    cached = _ai_cache_get(cache_key)
                    if cached is not None:
                        self._send_json(200, {
                            "translation": cached, "elapsed_ms": 0, "cached": True,
                            "engine": "AI", "model": cfg.get("model", ""),
                        })
                        return
                    started = time.perf_counter()
                    translated = translate_text(text, source, target, cfg, glossary)
                    _ai_cache_set(cache_key, translated)
                    self._send_json(200, {
                        "translation": translated,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                        "cached": False,
                        "engine": "AI",
                        "model": cfg.get("model", ""),
                    })
                    return

                result = translation_engine.translate(text, source, target)
                result["engine"] = "OPUS-MT"
                self._send_json(200, result)
            except CloudAPIError as exc:
                self._send_json(exc.status if exc.status in (400, 401, 403, 422, 429, 504) else 502,
                                {"error": str(exc)})
            except TranslationError as exc:
                self._send_json(422, {"error": str(exc)})
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"翻译失败：{exc}"})
            return

        self.send_error(404, "Not found")

    def list_directory(self, path):
        self.send_error(404, "Not found")
        return None


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def find_edge():
    candidates = [
        shutil.which("msedge"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def open_app():
    edge = find_edge()
    try:
        if edge:
            subprocess.Popen([edge, URL], close_fds=True)
        else:
            os.startfile(URL)
    except Exception:
        try:
            os.startfile(URL)
        except Exception:
            pass


def app_already_running():
    try:
        with urllib.request.urlopen(URL.rstrip("/") + PING_PATH, timeout=1.2) as resp:
            return resp.status in (200, 204)
    except Exception:
        return False


def show_error(message):
    try:
        ctypes.windll.user32.MessageBoxW(0, message, "声笺 · 启动失败", 0x10)
    except Exception:
        try:
            print(message)
        except Exception:
            pass


def watchdog(server):
    while True:
        time.sleep(30)
        with _ping_lock:
            idle_for = time.monotonic() - _last_ping
        if idle_for > IDLE_TIMEOUT:
            server.shutdown()
            return


def main():
    no_browser = "--no-browser" in sys.argv

    if not no_browser and app_already_running():
        open_app()
        return

    try:
        server = Server((HOST, PORT), Handler)
    except OSError as exc:
        if app_already_running():
            if not no_browser:
                open_app()
            return
        show_error(
            "端口 8765 已被其他程序占用，声笺无法启动。\n\n"
            "请关闭占用该端口的程序后，再双击「启动声笺.bat」。\n\n"
            f"详细信息：{exc}"
        )
        return

    touch()
    if not no_browser:
        open_app()

    threading.Thread(target=watchdog, args=(server,), daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
