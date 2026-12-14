# -*- coding: utf-8 -*-
"""下载本地 OPUS-MT 中英双向 ONNX 模型。

模型文件不放入 Git 仓库；克隆项目后运行本脚本即可启用离线本地翻译。
默认使用 hf-mirror.com，可通过环境变量 HF_ENDPOINT 覆盖。
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "models" / "onnx"
MIRROR = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
REPOS = {
    "zh_en": "Xenova/opus-mt-zh-en",
    "en_zh": "Xenova/opus-mt-en-zh",
}
SMALL_FILES = [
    "config.json",
    "generation_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "source.spm",
    "target.spm",
    "README.md",
]
MODEL_FILES = [
    ("onnx/encoder_model_quantized.onnx", "encoder_model_quantized.onnx"),
    ("onnx/decoder_model_quantized.onnx", "decoder_model_quantized.onnx"),
]


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size > 0:
        print(f"  跳过已存在：{target.relative_to(ROOT)}")
        return

    part = target.with_name(target.name + ".part")
    last_error = None
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "shengjian-model-downloader/1.0"})
            with urllib.request.urlopen(request, timeout=180) as response:
                total = int(response.headers.get("Content-Length", "0") or 0)
                done = 0
                last_report = 0.0
                with part.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 256)
                        if not chunk:
                            break
                        handle.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if now - last_report > 1.5:
                            if total:
                                print(f"  {target.name}: {human_size(done)} / {human_size(total)}")
                            else:
                                print(f"  {target.name}: {human_size(done)}")
                            last_report = now
            if total and part.stat().st_size != total:
                raise IOError(f"下载不完整（{part.stat().st_size}/{total} 字节）")
            os.replace(part, target)
            print(f"  完成：{target.relative_to(ROOT)}（{human_size(target.stat().st_size)}）")
            return
        except Exception as exc:
            last_error = exc
            try:
                part.unlink()
            except OSError:
                pass
            if attempt < 3:
                print(f"  下载失败，重试 {attempt}/3：{exc}")
                time.sleep(1.5)
    raise RuntimeError(f"下载失败：{url}\n{last_error}")


def patch_tokenizer(path: Path) -> None:
    """tokenizers 库无法解析 HF 导出的 null Precompiled normalizer。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    data["normalizer"] = None
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def ensure_pair(pair: str, repo: str) -> None:
    pair_dir = DEST / pair
    print(f"\n[{pair}] {repo}")
    for name in SMALL_FILES:
        url = f"{MIRROR}/{repo}/resolve/main/{name}"
        target = pair_dir / name
        download(url, target)
    patch_tokenizer(pair_dir / "tokenizer.json")
    for remote_name, local_name in MODEL_FILES:
        url = f"{MIRROR}/{repo}/resolve/main/{remote_name}"
        target = pair_dir / local_name
        download(url, target)
        if target.stat().st_size < 5 * 1024 * 1024:
            raise RuntimeError(f"模型文件异常：{target}")


def main() -> int:
    print("声笺 · 下载本地 OPUS-MT ONNX 模型")
    print(f"镜像：{MIRROR}")
    print(f"目标：{DEST}")
    print("模型合计约 220 MB，仅首次需要下载。\n")
    try:
        for pair, repo in REPOS.items():
            ensure_pair(pair, repo)
    except Exception as exc:
        print(f"\n下载失败：{exc}")
        print("请检查网络，或设置 HF_ENDPOINT 指向可用的 Hugging Face 镜像后重试。")
        return 1
    print("\n全部模型已就绪，可以启动声笺使用本地翻译。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
