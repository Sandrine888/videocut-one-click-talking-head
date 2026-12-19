"""Reference-script loading and pronunciation-first alignment regression."""

import codecs
import io
import zipfile
from pathlib import Path

import pytest

from videocut import reference_text as reference_documents
from videocut.reference_text import (
    MAX_REFERENCE_CHARS,
    apply_reference_text,
    clean_reference_text,
    decode_reference_bytes,
    load_reference_bytes,
    read_reference_file,
)
from videocut.transcribe import CharTimestamp

FIXTURES = Path(__file__).parent / "fixtures"


def _chars(text):
    return [
        CharTimestamp(ch, round(.2 + .18 * index, 3), round(.2 + .18 * index + .18, 3))
        for index, ch in enumerate(text)
    ]


def test_reference_bytes_decode_utf8_bom_gb18030_and_utf16():
    assert decode_reference_bytes("参考文稿".encode("utf-8")) == "参考文稿"
    assert decode_reference_bytes(codecs.BOM_UTF8 + "参考文稿".encode("utf-8")) == "参考文稿"
    assert decode_reference_bytes("参考文稿".encode("gb18030")) == "参考文稿"
    assert decode_reference_bytes("参考文稿".encode("utf-16")) == "参考文稿"
    with pytest.raises(ValueError):
        decode_reference_bytes(b"")


def test_clean_reference_text_strips_subtitle_furniture_and_normalizes():
    srt = (
        "\ufeff1\r\n00:00:01,000 --> 00:00:02,000\r\n"
        "<i>你好，拾言。</i>\r\n\r\n"
        "2\r\n00:00:02,000 --> 00:00:03,000\r\n香蕉\r\n"
    )
    cleaned = clean_reference_text(srt)
    assert "你好，拾言。" in cleaned and "香蕉" in cleaned
    assert "00:00" not in cleaned and "-->" not in cleaned
    assert "\r" not in cleaned and "<i>" not in cleaned

    vtt = (
        "WEBVTT\n\n"
        "00:01.000 --> 00:02.000 align:start\n"
        "<v 主持人>欢迎，喜欢。</v>\n\n"
        "NOTE 这一段不是台词\n"
    )
    vtt_clean = clean_reference_text(vtt)
    assert "欢迎，喜欢。" in vtt_clean
    assert "NOTE" not in vtt_clean and "align:start" not in vtt_clean
    with pytest.raises(ValueError):
        clean_reference_text(" \n\t ")
    with pytest.raises(ValueError):
        clean_reference_text("字" * (MAX_REFERENCE_CHARS + 1))


def test_subtitle_reference_keeps_spoken_numbers_and_discards_comment_blocks():
    assert clean_reference_text("1\n00:00:01,000 --> 00:00:02,000\n12\n\n2\n00:00:02,000 --> 00:00:03,000\n34") == "12\n34"
    text = "WEBVTT\n\nNOTE 人工备注\n这不是口播内容\n\n00:01.000 --> 00:02.000\n实际口播\n"
    assert clean_reference_text(text) == "实际口播"


def test_reference_file_loader_keeps_name_and_hash(tmp_path):
    path = tmp_path / "我的文稿.srt"
    path.write_bytes(
        "1\n00:00:01,000 --> 00:00:02,000\n拾言剪辑\n".encode("gb18030")
    )
    loaded = read_reference_file(path)
    assert loaded["name"] == "我的文稿.srt"
    assert loaded["text"] == "拾言剪辑"
    assert len(loaded["digest"]) == 64
    payload = load_reference_bytes("欢迎使用拾言".encode("utf-8"), "..\\参考.txt")
    assert payload["name"] == "参考.txt"
    with pytest.raises(ValueError):
        read_reference_file(tmp_path / "missing.txt")


def test_script_fixes_homophones_but_different_voice_wins():
    raw = "欢迎使用实验剪辑这里是香蕉"
    reference = "欢迎使用拾言剪辑，这里是苹果，今天测试。"
    original = _chars(raw)
    output, report = apply_reference_text(original, reference, name="参考.txt")
    assert "".join(item.char for item in output) == "欢迎使用拾言剪辑这里是香蕉"
    assert "".join(item.char for item in original) == raw
    assert [item.char for item in output] != [item.char for item in original]
    assert [(row["before"], row["after"])
            for row in report["homophone_corrections"]] == [("实验", "拾言")]
    differences = {
        (row["kind"], row["reference"], row["voice"])
        for row in report["voice_differences"]
    }
    assert ("different", "苹果", "香蕉") in differences
    assert ("text_only", "今天测试", "") in differences
    assert report["counts"]["voice_only"] == 0
    assert report["counts"]["text_only"] == 1
    assert report["counts"]["different"] == 1
    assert report["reference_name"] == "参考.txt"
    assert report["aligner"] in {"rapidfuzz", "difflib"}
    assert len(output) == len(original)
    assert all(left.start == right.start and left.end == right.end
               for left, right in zip(output, original))


def test_extra_or_missing_sound_is_never_forced_into_subtitles():
    cases = [
        ("我们去了社务区", "我们去了社区。", "voice_only", "务"),
        ("实践队队完成走访", "实践队完成走访。", "voice_only", "队"),
        ("第个项目", "第一个项目", "text_only", "一"),
        ("这一就", "这一句", "different", "句"),
    ]
    for raw, reference, kind, token in cases:
        output, report = apply_reference_text(_chars(raw), reference)
        assert "".join(item.char for item in output) == raw
        assert report["voice_differences"], (raw, reference)
        assert any(row["kind"] == kind and
                   token in (row["voice"] + row["reference"])
                   for row in report["voice_differences"]), report


def test_particle_de_is_aligned_but_isolated_single_character_stays_voice():
    output, report = apply_reference_text(
        _chars("认认真真的开展工作"), "认认真真地开展工作。")
    assert "".join(item.char for item in output) == "认认真真地开展工作"
    assert [(row["before"], row["after"])
            for row in report["homophone_corrections"]] == [("的", "地")]

    isolated, isolated_report = apply_reference_text(_chars("的"), "地")
    assert "".join(item.char for item in isolated) == "的"
    assert isolated_report["homophone_corrections"] == []
    assert isolated_report["counts"]["skipped_single_character_matches"] == 1
    assert isolated_report["skipped_single_character_matches"][0]["reference"] == "地"


def test_latin_spelling_uses_reference_without_timing_changes():
    original = _chars("FunASR很好")
    output, report = apply_reference_text(original, "funasr很好")
    assert "".join(item.char for item in output) == "funasr很好"
    assert report["counts"]["homophone_chars"] == 4
    assert all(left.start == right.start and left.end == right.end
               for left, right in zip(output, original))


def test_reference_does_not_reverse_meaning_across_tone_contrasts():
    for voice, reference in [("他买了一斤菜", "他卖了一斤菜"), ("今天想见你", "今天像见你")]:
        chars = _chars(voice)
        output, report = apply_reference_text(chars, reference)
        assert "".join(c.char for c in output) == voice
        assert report["counts"]["homophone_corrections"] == 0
        assert any(row.get("requires_review") for row in report["voice_differences"])
        assert [(c.start, c.end) for c in output] == [(c.start, c.end) for c in chars]


def _docx_bytes():
    from docx import Document

    document = Document()
    document.add_heading("口播稿", level=1)
    document.add_paragraph("欢迎使用拾言剪辑，这里是香蕉。")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "原文"
    table.cell(0, 1).text = "苹果"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_word_documents_extract_body_tables_and_textboxes():
    loaded = load_reference_bytes(_docx_bytes(), "口播稿.docx")
    assert loaded["format"] == "docx"
    assert "欢迎使用拾言剪辑，这里是香蕉。" in loaded["text"]
    assert "原文\t苹果" in loaded["text"]

    boxed = load_reference_bytes(
        (FIXTURES / "reference_textbox.docx").read_bytes(), "文本框.docx")
    assert boxed["format"] == "docx"
    assert "正文里的文稿。" in boxed["text"]
    assert boxed["text"].count("文本框里的文稿。") == 1


def test_pdf_text_layer_is_extracted_without_calling_ocr(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("text PDF must not invoke OCR")

    monkeypatch.setattr(reference_documents, "_ocr_image", unexpected)
    loaded = load_reference_bytes(
        (FIXTURES / "reference_zh.pdf").read_bytes(), "参考.pdf")
    assert loaded["format"] == "pdf"
    assert "拾言" in loaded["text"] and "香蕉" in loaded["text"]


def test_scanned_pdf_and_image_use_rapidocr():
    pdf = load_reference_bytes(
        (FIXTURES / "reference_scanned.pdf").read_bytes(), "扫描件.pdf")
    assert pdf["format"] == "pdf-ocr"
    assert "拾言" in pdf["text"] and "香蕉" in pdf["text"]

    image = load_reference_bytes(
        (FIXTURES / "reference_scan.png").read_bytes(), "扫描件.png")
    assert image["format"] == "image-ocr"
    assert "拾言" in image["text"] and "香蕉" in image["text"]


def test_legacy_word_document_uses_word_converter(monkeypatch):
    calls = {}

    def fake_word(data, suffix):
        calls["suffix"] = suffix
        return "旧版 Word 口播稿"

    monkeypatch.setattr(reference_documents, "_word_available", lambda: True)
    monkeypatch.setattr(reference_documents, "_extract_with_word", fake_word)
    loaded = load_reference_bytes(
        reference_documents._OLE_MAGIC + b"placeholder", "旧稿.doc")
    assert loaded["format"] == "word"
    assert loaded["text"] == "旧版 Word 口播稿"
    assert calls["suffix"] == ".doc"


def test_pptx_xlsx_rtf_odt_and_html_extract_text():
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(2))
    box.text_frame.text = "拾言幻灯片，这里是香蕉。"
    slide.notes_slide.notes_text_frame.text = "演讲备注苹果。"
    pptx_buffer = io.BytesIO()
    presentation.save(pptx_buffer)
    pptx = load_reference_bytes(pptx_buffer.getvalue(), "参考.pptx")
    assert pptx["format"] == "pptx"
    assert "拾言幻灯片" in pptx["text"] and "演讲备注苹果。" in pptx["text"]

    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "欢迎使用拾言剪辑"
    worksheet["A2"] = "这里是香蕉"
    xlsx_buffer = io.BytesIO()
    workbook.save(xlsx_buffer)
    xlsx = load_reference_bytes(xlsx_buffer.getvalue(), "参考.xlsx")
    assert xlsx["format"] == "xlsx"
    assert "欢迎使用拾言剪辑" in xlsx["text"] and "这里是香蕉" in xlsx["text"]

    rtf = (r"{\rtf1\ansi\ansicpg936\deff0{\fonttbl{\f0\fnil Arial;}}"
           r"\f0\fs24 Hello \u25342?\u35328?}")
    loaded_rtf = load_reference_bytes(rtf.encode("ascii"), "参考.rtf")
    assert loaded_rtf["format"] == "rtf"
    assert "拾言" in loaded_rtf["text"]

    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'office:version="1.2"><office:body><office:text>'
        "<text:p>欢迎使用拾言剪辑</text:p><text:p>这里是香蕉</text:p>"
        "</office:text></office:body></office:document-content>"
    )
    odt_buffer = io.BytesIO()
    with zipfile.ZipFile(odt_buffer, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        archive.writestr("content.xml", content)
        archive.writestr("META-INF/manifest.xml", "<manifest/>")
    odt = load_reference_bytes(odt_buffer.getvalue(), "参考.odt")
    assert odt["format"] == "odt"
    assert "欢迎使用拾言剪辑" in odt["text"]

    html = load_reference_bytes(
        (
            "<html><head><style>x{}</style></head><body>"
            "<h1>拾言</h1><p>这里是香蕉。</p>"
            "<script>bad()</script></body></html>"
        ).encode("utf-8"), "参考.html")
    assert html["format"] == "html"
    assert "这里是香蕉。" in html["text"]
    assert "bad()" not in html["text"]


def test_binary_rejection_and_content_detection_ignore_extensions():
    with pytest.raises(ValueError):
        load_reference_bytes(b"\x00\x01\x02\xff\xfe" * 100, "bad.bin")
    detected = load_reference_bytes(_docx_bytes(), "uploaded.unknown")
    assert detected["format"] == "docx"
    plain = load_reference_bytes("任意文本文稿".encode("utf-8"), "notes.unknown")
    assert plain["format"] == "text"
    assert plain["text"] == "任意文本文稿"
