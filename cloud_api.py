# -*- coding: utf-8 -*-
"""OpenAI 兼容 API 客户端：Whisper 语音识别 + Chat Completions 翻译。"""

from __future__ import annotations

import json
import secrets
import time
import urllib.error
import urllib.request
from typing import Optional


class CloudAPIError(Exception):
    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status


def _endpoint(base_url: str, suffix: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise CloudAPIError("请先在设置中填写 API Base URL", 400)
    if base.endswith(suffix):
        return base
    return base + suffix


def _provider_error_message(raw: bytes) -> tuple[str, Optional[int]]:
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        payload = json.loads(text)
    except Exception:
        return (text[:300] or "API 返回了错误", None)
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        return (str(error.get("message") or error.get("type") or "API 返回了错误")[:300], None)
    if isinstance(error, str):
        return (error[:300], None)
    if isinstance(payload, dict) and payload.get("message"):
        return (str(payload["message"])[:300], None)
    return (text[:300] or "API 返回了错误", None)


def _raise_http_error(exc: urllib.error.HTTPError) -> None:
    try:
        raw = exc.read()
    except Exception:
        raw = b""
    message, _ = _provider_error_message(raw)
    if exc.code in (401, 403):
        friendly = "API Key 无效或没有权限，请在设置中检查 Key"
    elif exc.code == 404:
        friendly = "接口地址或模型不存在，请检查 Base URL 和模型名"
    elif exc.code == 429:
        friendly = "请求过于频繁或额度不足，请稍后重试"
    elif exc.code >= 500:
        friendly = "API 服务暂时不可用，请稍后重试"
    elif exc.code == 400:
        friendly = "API 请求被拒绝"
    else:
        friendly = "API 请求失败"
    if message:
        friendly += f"（{message}）"
    raise CloudAPIError(f"{friendly}", 502)


def _post(url: str, data: bytes, headers: dict, timeout: int) -> bytes:
    headers = dict(headers)
    headers.setdefault("User-Agent", "ShengJian/1.0")
    headers.setdefault("Accept", "application/json")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        _raise_http_error(exc)
        raise CloudAPIError("API 请求失败", 502)
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise CloudAPIError(f"无法连接 API 服务：{reason}。请检查 Base URL、网络或代理设置。", 502)
    except TimeoutError:
        raise CloudAPIError("API 请求超时，请检查网络或稍后重试", 504)


def _json_body(raw: bytes) -> dict:
    try:
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("not a JSON object")
        return payload
    except Exception:
        raise CloudAPIError("API 返回的内容无法解析为 JSON", 502)


def translate_text(text: str, source: str, target: str, config: dict, glossary: str = "") -> str:
    api_key = (config.get("api_key") or "").strip()
    base_url = (config.get("base_url") or "").strip()
    model = (config.get("model") or "").strip()
    if not (api_key and base_url and model):
        raise CloudAPIError("AI 翻译尚未配置完整，请在设置中填写 Base URL、模型和 API Key", 400)

    source_name = "中文" if source == "zh" else "English"
    target_name = "中文" if target == "zh" else "English"
    system_prompt = (
        "You are a precise professional translator. "
        f"Translate the user's text from {source_name} to {target_name}. "
        "Preserve the meaning, tone, punctuation, numbers, and paragraph breaks. "
        "Output only the translated text, with no explanations, labels, quotes, or notes."
    )
    glossary = (glossary or "").strip()
    if glossary:
        system_prompt += (
            "\nFollow this meeting glossary / preferred terminology consistently "
            "(names, acronyms, product terms):\n" + glossary[:2000]
        )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": text},
        ],
        "stream": False,
    }
    url = _endpoint(base_url, "/chat/completions")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json; charset=utf-8",
    }
    raw = _post(url, body, headers, timeout=120)
    data = _json_body(raw)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise CloudAPIError("AI 没有返回翻译结果", 502)
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = message.get("content") or first.get("text") or ""
    if isinstance(content, list):
        content = "".join(
            str(part.get("text", "")) for part in content
            if isinstance(part, dict) and part.get("type") in ("text", "output_text")
        )
    content = (content or "").strip()
    if not content:
        raise CloudAPIError("AI 返回了空译文，请检查模型是否支持文本生成", 502)
    return content


def _multipart_body(fields: dict, file_field: str, filename: str, content_type: str, file_bytes: bytes):
    boundary = "----ShengJian" + secrets.token_hex(16)
    lines = []
    for name, value in fields.items():
        if value is None or value == "":
            continue
        lines.append(f"--{boundary}\r\n".encode())
        lines.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        lines.append(str(value).encode("utf-8"))
        lines.append(b"\r\n")
    lines.append(f"--{boundary}\r\n".encode())
    lines.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode()
    )
    lines.append(f"Content-Type: {content_type}\r\n\r\n".encode())
    lines.append(file_bytes)
    lines.append(b"\r\n")
    lines.append(f"--{boundary}--\r\n".encode())
    return boundary, b"".join(lines)


def transcribe_audio(audio_bytes: bytes, mime_type: str, language: str, config: dict) -> str:
    api_key = (config.get("api_key") or "").strip()
    base_url = (config.get("base_url") or "").strip()
    model = (config.get("model") or "").strip()
    if not (api_key and base_url and model):
        raise CloudAPIError("语音识别 API 尚未配置完整，请在设置中填写 Base URL、模型和 API Key", 400)
    if not audio_bytes:
        raise CloudAPIError("录音为空", 400)

    mime_type = (mime_type or "audio/webm").split(";", 1)[0].strip().lower()
    extensions = {
        "audio/webm": "webm",
        "audio/ogg": "ogg",
        "audio/wav": "wav",
        "audio/x-wav": "wav",
        "audio/mp4": "m4a",
        "audio/mpeg": "mp3",
        "audio/mp3": "mp3",
    }
    extension = extensions.get(mime_type, "webm")
    filename = f"audio.{extension}"

    fields = {"model": model, "response_format": "json"}
    if language in ("zh", "en"):
        fields["language"] = language
    boundary, body = _multipart_body(fields, "file", filename, mime_type, audio_bytes)
    url = _endpoint(base_url, "/audio/transcriptions")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(body)),
    }
    raw = _post(url, body, headers, timeout=180)

    # Some compatible providers return plain text, some return JSON.
    text = ""
    try:
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict):
            text = data.get("text") or data.get("transcription") or ""
            if not text and isinstance(data.get("data"), dict):
                text = data["data"].get("text", "")
            if not text and isinstance(data.get("segments"), list):
                text = "".join(
                    str(seg.get("text", "")) for seg in data["segments"] if isinstance(seg, dict)
                )
    except Exception:
        text = raw.decode("utf-8", errors="replace")
    text = (text or "").strip()
    if not text:
        return ""
    return text
