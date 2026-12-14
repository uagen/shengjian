# -*- coding: utf-8 -*-
"""本地开源翻译引擎。

使用 OPUS-MT 中英双向模型（Helsinki-NLP，CC-BY 4.0 的数据/模型，
经 Hugging Face Xenova 仓库转为 ONNX），通过 ONNX Runtime 在本机推理；
分词使用与模型配套的 SentencePiece / Unigram tokenizer。

不需要联网、不需要 API Key，也不会把文本发送到任何外部服务。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


AVAILABLE_DIRECTIONS = {
    "zh_en": ("zh", "en"),
    "en_zh": ("en", "zh"),
}

LANG_NAMES = {"zh": "中文", "en": "English"}

ENGINE_NAME = "OPUS-MT · ONNX Runtime"


class TranslationError(Exception):
    """A translation request could not be completed."""


def _clean_translation(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s+([,.;:!?，。；：！？])", r"\1", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()


def _split_paragraphs(text: str) -> list[str]:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def _split_sentences(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return []
    # Keep the punctuation attached to the sentence. English periods are only
    # split when followed by whitespace so decimals like 3.14 stay intact.
    parts = re.split(r"(?<=[。！？!?])|(?<=\.)\s+|(?<=[；;])\s*", text)
    return [p.strip() for p in parts if p and p.strip()]


class _DirectionEngine:
    def __init__(self, model_dir: Path, target_code: str) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.model_dir = model_dir
        self.target_code = target_code
        self.config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.start_id = int(self.config.get("decoder_start_token_id", 65000))
        self.eos_id = int(self.config.get("eos_token_id", 0))
        self.pad_id = int(self.config.get("pad_token_id", 65000))
        self.max_length = min(int(self.config.get("max_length", 512)), 512)

        options = ort.SessionOptions()
        threads = max(1, min(8, (os.cpu_count() or 4)))
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        self.encoder = ort.InferenceSession(
            str(model_dir / "encoder_model_quantized.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.decoder = ort.InferenceSession(
            str(model_dir / "decoder_model_quantized.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )

    def _polish(self, text: str) -> str:
        text = _clean_translation(text)
        if self.target_code == "zh" and text:
            # The English->Chinese model often emits ASCII commas and omits
            # the final full stop. Tidy that up for Chinese notes.
            text = re.sub(r"(?<!\d),(?!\d)", "，", text)
            text = text.replace("?", "？").replace("!", "！")
            text = text.replace(";", "；").replace(":", "：")
            text = re.sub(r"(?<=[一-鿿])\.(?!\d)", "。", text)
            if text[-1] not in "。！？…」』）】.":
                text += "。"
        return text

    def _translate_chunk(self, text: str) -> str:
        import numpy as np

        text = text.strip()
        if not text:
            return ""

        encoded = self.tokenizer.encode(text)
        input_ids = list(encoded.ids)
        if not input_ids:
            return ""
        # Keep the source inside the model's positional limit.
        input_ids = input_ids[: self.max_length - 1]

        encoder_input = np.asarray([input_ids], dtype=np.int64)
        encoder_mask = np.ones_like(encoder_input, dtype=np.int64)
        hidden = self.encoder.run(
            ["last_hidden_state"],
            {"input_ids": encoder_input, "attention_mask": encoder_mask},
        )[0]

        generated = [self.start_id]
        # English output is usually longer than Chinese input; cap at 256 new
        # tokens so a degenerate loop cannot freeze the UI.
        max_new_tokens = min(256, max(24, len(input_ids) * 3))
        for _ in range(max_new_tokens):
            decoder_input = np.asarray([generated], dtype=np.int64)
            logits = self.decoder.run(
                ["logits"],
                {
                    "encoder_attention_mask": encoder_mask,
                    "input_ids": decoder_input,
                    "encoder_hidden_states": hidden,
                },
            )[0]
            next_id = int(np.argmax(logits[0, -1]))
            if next_id == self.eos_id:
                break
            if next_id == self.pad_id:
                # Avoid emitting <pad>; pick the next best valid token.
                row = logits[0, -1].copy()
                row[self.pad_id] = -1e9
                next_id = int(np.argmax(row))
                if next_id == self.eos_id:
                    break
            generated.append(next_id)

        if len(generated) <= 1:
            return ""
        return self._polish(self.tokenizer.decode(generated[1:]))

    def _translate_paragraph(self, paragraph: str) -> str:
        # Short paragraphs are translated whole: keeping the sentence context
        # produces noticeably better output than translating each phrase alone.
        if len(self.tokenizer.encode(paragraph).ids) <= self.max_length - 12:
            return self._translate_chunk(paragraph)

        # Very long paragraphs are grouped into sentence chunks that fit the
        # model's 512-token positional limit.
        chunks: list[str] = []
        current: list[str] = []
        for sentence in _split_sentences(paragraph):
            candidate = " ".join(current + [sentence])
            if current and len(self.tokenizer.encode(candidate).ids) > self.max_length - 24:
                chunks.append(" ".join(current))
                current = [sentence]
            else:
                current.append(sentence)
        if current:
            chunks.append(" ".join(current))

        translated = [self._translate_chunk(chunk) for chunk in chunks]
        separator = " " if self.target_code == "en" else ""
        return separator.join(x for x in translated if x)

    def translate(self, text: str) -> str:
        paragraphs = _split_paragraphs(text)
        if not paragraphs:
            return ""
        translated_paragraphs = []
        for paragraph in paragraphs:
            translated = self._translate_paragraph(paragraph)
            if translated:
                translated_paragraphs.append(translated)
        return "\n\n".join(translated_paragraphs)


class TranslationEngine:
    """Lazily loads direction models and serializes inference calls."""

    def __init__(self, models_root: Path) -> None:
        self.models_root = Path(models_root)
        self._engines: Dict[str, _DirectionEngine] = {}
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._cache: "OrderedDict[Tuple[str, str], str]" = OrderedDict()
        self._cache_limit = 300
        self._import_error: Optional[str] = None

    def _model_dir(self, pair: str) -> Path:
        return self.models_root / "onnx" / pair

    def _check_files(self, pair: str) -> bool:
        directory = self._model_dir(pair)
        required = [
            "config.json",
            "tokenizer.json",
            "encoder_model_quantized.onnx",
            "decoder_model_quantized.onnx",
        ]
        return all((directory / name).is_file() for name in required)

    def _dependencies_available(self) -> bool:
        try:
            import onnxruntime  # noqa: F401
            import tokenizers  # noqa: F401
            import numpy  # noqa: F401
            return True
        except Exception as exc:
            self._import_error = f"{type(exc).__name__}: {exc}"
            return False

    def status(self) -> Dict[str, Any]:
        available = self._dependencies_available()
        missing = [pair for pair in AVAILABLE_DIRECTIONS if not self._check_files(pair)]
        ok = available and not missing
        detail = ""
        if not available:
            detail = "缺少翻译运行库，请运行「安装翻译引擎.bat」。"
        elif missing:
            detail = "缺少模型文件：" + ", ".join(missing)
        return {
            "available": ok,
            "engine": ENGINE_NAME,
            "directions": list(AVAILABLE_DIRECTIONS.keys()),
            "loaded": list(self._engines.keys()),
            "missing": missing,
            "detail": detail or (self._import_error or ""),
        }

    def _load(self, pair: str) -> _DirectionEngine:
        with self._load_lock:
            engine = self._engines.get(pair)
            if engine is None:
                if pair not in AVAILABLE_DIRECTIONS:
                    raise TranslationError("不支持的翻译方向")
                if not self._check_files(pair):
                    raise TranslationError("翻译模型文件不完整，请检查 models/onnx 目录")
                if not self._dependencies_available():
                    raise TranslationError(
                        "翻译运行库未安装。请在项目目录运行「安装翻译引擎.bat」。"
                    )
                source_code, target_code = AVAILABLE_DIRECTIONS[pair]
                engine = _DirectionEngine(self._model_dir(pair), target_code)
                self._engines[pair] = engine
            return engine

    def warmup(self, source: str, target: str) -> None:
        pair = f"{source}_{target}"
        self._load(pair)

    def translate(self, text: str, source: str, target: str) -> Dict[str, Any]:
        text = (text or "").strip()
        if not text:
            return {"translation": "", "elapsed_ms": 0, "cached": False}
        if len(text) > 4000:
            raise TranslationError("文本过长（最多 4000 个字符）")
        if source not in LANG_NAMES or target not in LANG_NAMES or source == target:
            raise TranslationError("不支持的翻译语言")

        pair = f"{source}_{target}"
        if pair not in AVAILABLE_DIRECTIONS:
            raise TranslationError("当前只支持中文与英文互译")

        cache_key = (pair, text)
        with self._infer_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache.move_to_end(cache_key)
                return {"translation": cached, "elapsed_ms": 0, "cached": True}

            engine = self._load(pair)
            started = time.perf_counter()
            translation = engine.translate(text)
            if not translation:
                raise TranslationError("模型没有返回译文，请稍后重试")
            elapsed = round((time.perf_counter() - started) * 1000)

            self._cache[cache_key] = translation
            if len(self._cache) > self._cache_limit:
                self._cache.popitem(last=False)
            return {"translation": translation, "elapsed_ms": elapsed, "cached": False}
