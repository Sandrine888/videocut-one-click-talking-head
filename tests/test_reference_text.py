"""Reference-script loading and pronunciation-first alignment regression."""

import codecs

import pytest

from videocut.reference_text import (
    MAX_REFERENCE_CHARS,
    apply_reference_text,
    clean_reference_text,
    decode_reference_bytes,
    load_reference_bytes,
    read_reference_file,
)
from videocut.transcribe import CharTimestamp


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
