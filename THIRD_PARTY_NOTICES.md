# 第三方组件与许可

声笺的语音识别由浏览器提供；语音转文字之外的双语翻译全部在本机通过以下开源组件完成。

## 翻译模型：OPUS-MT 中英模型

- 基础模型：[Helsinki-NLP/opus-mt-zh-en](https://huggingface.co/Helsinki-NLP/opus-mt-zh-en) 与 [Helsinki-NLP/opus-mt-en-zh](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh)
- ONNX 权重来源：[Xenova/opus-mt-zh-en](https://huggingface.co/Xenova/opus-mt-zh-en) / [Xenova/opus-mt-en-zh](https://huggingface.co/Xenova/opus-mt-en-zh)
- 作者：Jörg Tiedemann、Santhosh Thottingal
- 论文：*OPUS-MT — Building open translation services for the World*（EAMT 2020）
- 许可：**CC-BY 4.0**
- 本项目的改动：使用量化 ONNX 权重；将 `tokenizer.json` 中无法被 Python tokenizers 解析的 `Precompiled` normalizer 置空（原字段本身为 `null`，因此不改变实际分词规则）；使用自实现的贪心解码循环调用 ONNX Runtime。
- 模型文件位置：`models/onnx/zh_en` 与 `models/onnx/en_zh`

## ONNX Runtime

- 项目：https://github.com/microsoft/onnxruntime
- 许可：MIT License
- 用途：在本机 CPU 上运行量化翻译模型

## Hugging Face tokenizers

- 项目：https://github.com/huggingface/tokenizers
- 许可：Apache License 2.0
- 用途：加载与模型配套的 SentencePiece / Unigram 分词器

## 云端 API

本项目可以接入用户自行配置的 OpenAI 兼容 API（语音识别 `/audio/transcriptions`、
翻译 `/chat/completions`），以及讯飞开放平台的语音听写（流式版）WebSocket 服务。
这类 API 及其模型由用户选择的服务商提供，不随本项目分发；使用前请阅读对应服务商的
条款、隐私政策、计费规则和数据处理方式。

## 说明

OPUS-MT 是机器翻译模型，输出不保证准确，尤其是口语、专有名词和长句。AI 翻译输出同样
由第三方模型生成。译文可以在界面中直接修改；重要内容请人工校对。
