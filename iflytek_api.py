# -*- coding: utf-8 -*-
"""讯飞语音听写（流式版）鉴权 URL 生成。"""

from __future__ import annotations

import base64
import hashlib
import hmac
from email.utils import formatdate
from urllib.parse import quote

IAT_HOST = "iat-api.xfyun.cn"
IAT_PATH = "/v2/iat"


class IflytekAuthError(Exception):
    pass


def build_iat_auth_url(app_id: str, api_key: str, api_secret: str) -> str:
    app_id = (app_id or "").strip()
    api_key = (api_key or "").strip()
    api_secret = (api_secret or "").strip()
    if not (app_id and api_key and api_secret):
        raise IflytekAuthError("讯飞 APPID、APIKey、APISecret 未配置完整")

    date = formatdate(usegmt=True)
    signature_origin = (
        f"host: {IAT_HOST}\n"
        f"date: {date}\n"
        f"GET {IAT_PATH} HTTP/1.1"
    )
    signature = base64.b64encode(
        hmac.new(api_secret.encode("utf-8"), signature_origin.encode("utf-8"),
                 digestmod=hashlib.sha256).digest()
    ).decode("ascii")
    authorization_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("ascii")

    return (
        f"wss://{IAT_HOST}{IAT_PATH}"
        f"?authorization={quote(authorization)}"
        f"&date={quote(date)}"
        f"&host={IAT_HOST}"
    )
