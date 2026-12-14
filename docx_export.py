# -*- coding: utf-8 -*-
"""生成基础但有效的 .docx 文件（仅使用 Python 标准库）。

文档包含标题、元信息、原文/译文小节，支持多笔记之间的分页。
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape

INVALID_XML = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")

DOCUMENT_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


def _clean(value) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return INVALID_XML.sub("", text)


def _text_run(text: str, *, bold: bool = False, italic: bool = False,
              size: int = 22, color: str = "3A342C") -> str:
    props = [
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/>',
    ]
    if bold:
        props.append("<w:b/>")
    if italic:
        props.append("<w:i/>")
    props.append(f'<w:color w:val="{color}"/>')
    props.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    return (
        "<w:r><w:rPr>" + "".join(props) + "</w:rPr>"
        f'<w:t xml:space="preserve">{escape(_clean(text))}</w:t></w:r>'
    )


def _paragraph(runs: str = "", *, before: int = 0, after: int = 100,
               line: int = 330, align: str | None = None) -> str:
    jc = f'<w:jc w:val="{align}"/>' if align else ""
    return (
        "<w:p><w:pPr>"
        f'<w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="auto"/>'
        f"{jc}</w:pPr>{runs}</w:p>"
    )


def _rule() -> str:
    return (
        "<w:p><w:pPr><w:pBdr>"
        '<w:bottom w:val="single" w:sz="6" w:space="6" w:color="D8CDBB"/>'
        '</w:pBdr><w:spacing w:after="180"/></w:pPr></w:p>'
    )


def _body_paragraphs(text: str) -> list[str]:
    text = _clean(text).strip("\n")
    if not text.strip():
        return []
    paragraphs = []
    for line in text.split("\n"):
        if line.strip():
            paragraphs.append(_paragraph(_text_run(line), after=120, line=360))
        else:
            paragraphs.append(_paragraph(after=60, line=240))
    return paragraphs


def _section_heading(label: str) -> str:
    return _paragraph(
        _text_run(label, bold=True, size=26, color="BF4D2F"),
        before=160, after=100, line=300,
    )


def _note_block(note: dict, include_title: bool) -> list[str]:
    parts: list[str] = []
    title = _clean(note.get("title", "")).strip() or "未命名笔记"
    meta = _clean(note.get("meta", "")).strip()
    source_label = _clean(note.get("source_label", "原文")).strip() or "原文"
    target_label = _clean(note.get("target_label", "译文")).strip() or "译文"
    source_text = _clean(note.get("text", ""))
    target_text = _clean(note.get("translation", ""))

    if include_title:
        parts.append(_paragraph(_text_run(title, bold=True, size=30, color="26221C"),
                                before=100, after=60, line=320))
    if meta:
        parts.append(_paragraph(_text_run(meta, size=19, color="8A8174"),
                                after=140, line=280))
    if include_title:
        parts.append(_rule())

    raw_segments = note.get("segments")
    segments = [
        item for item in raw_segments
        if isinstance(item, dict) and _clean(item.get("text", "")).strip()
    ] if isinstance(raw_segments, list) else []
    if segments:
        parts.append(_section_heading("逐句字幕"))
        for segment in segments:
            time_text = _clean(segment.get("time", "")).strip()
            source = _clean(segment.get("text", "")).strip()
            translation = _clean(segment.get("translation", "")).strip()
            runs = ""
            if time_text:
                runs += _text_run(time_text + "  ", size=18, color="8A8174")
            runs += _text_run(source, size=22, color="3A342C")
            parts.append(_paragraph(runs, before=40, after=40, line=330))
            if translation:
                parts.append(_paragraph(
                    _text_run("→ " + translation, size=21, color="BF4D2F"),
                    after=120, line=330
                ))
        return parts

    if source_text.strip():
        parts.append(_section_heading("原文 · " + source_label))
        parts.extend(_body_paragraphs(source_text))
    if target_text.strip():
        parts.append(_section_heading("译文 · " + target_label))
        parts.extend(_body_paragraphs(target_text))
    if not source_text.strip() and not target_text.strip():
        parts.append(_paragraph(_text_run("（空白笔记）", size=21, color="9B9488"),
                                after=100, line=300))
    return parts


def build_docx(payload: dict) -> bytes:
    notes = payload.get("notes")
    if not isinstance(notes, list):
        notes = []
    mode = payload.get("mode", "all")
    doc_title = _clean(payload.get("doc_title", "")).strip() or "声笺 · 翻译笔记"
    subtitle = _clean(payload.get("subtitle", "")).strip()

    body: list[str] = []
    body.append(_paragraph(_text_run("声笺 · 实时翻译笔记", size=18, color="BF4D2F"),
                           after=40, line=260))
    body.append(_paragraph(_text_run(doc_title, bold=True, size=42, color="26221C"),
                           after=60, line=360))
    if subtitle:
        body.append(_paragraph(_text_run(subtitle, size=19, color="8A8174"),
                               after=140, line=280))
    body.append(_rule())

    if not notes:
        body.append(_paragraph(_text_run("没有可导出的笔记。", size=22, color="8A8174"),
                               after=100, line=320))
    else:
        include_titles = mode != "current" or len(notes) > 1
        for index, note in enumerate(notes):
            if not isinstance(note, dict):
                continue
            if index > 0:
                body.append("<w:p><w:r><w:br w:type=\"page\"/></w:r></w:p>")
            body.extend(_note_block(note, include_titles))

    body.append(
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
    )

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(body) + "</w:body></w:document>"
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/word/document.xml" ContentType="{DOCUMENT_CT}"/>'
        "</Types>"
    )
    relationships = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", relationships)
        archive.writestr("word/document.xml", document_xml)
    return output.getvalue()
