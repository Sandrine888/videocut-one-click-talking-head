# -*- coding: utf-8 -*-
"""C 可读字幕的独立入口 + 旧 cut 兼容入口回归测试。"""

import json
from pathlib import Path

import pytest

from videocut.output.local import generate_srt
from videocut.readable import render_readable_srt, transcript_from_dict
from videocut.transcribe import CharTimestamp, TranscriptResult


def make_transcript(text: str, cps: float = 5.0) -> TranscriptResult:
    step = 1.0 / cps
    chars = []
    now = 0.0
    for char in text:
        duration = 0.04 if char in "。！？，、；：" else step
        chars.append(CharTimestamp(char, round(now, 3), round(now + duration, 3)))
        now += duration
        if char in "。！？":
            now += 0.24
    return TranscriptResult("source.mp4", text, round(now, 3), chars)


def _srt_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def test_transcript_json_to_readable_srt(tmp_path):
    text = "2025 年字节跳动和 OpenAI 的研发投入 120 亿元，占 GDP 的 3.5%，生成式人工智能也在用。"
    source = make_transcript(text)
    payload = transcript_from_dict({
        "video_file": source.video_file,
        "duration": source.duration,
        "full_text": source.full_text,
        "chars": [{"char": c.char, "start": c.start, "end": c.end} for c in source.chars],
    })
    out = tmp_path / "readable.srt"
    report = tmp_path / "readable.json"
    result = render_readable_srt(payload, out, width=720, height=1280, report_path=report)

    assert result["cue_count"] > 0
    assert result["validation"]["ok"] is True
    assert all(count == 0 for count in result["validation"]["counts"].values())
    assert "生成式人工智能" in _srt_text(out)
    assert "120 亿元" in _srt_text(out)
    assert "OpenAI" in _srt_text(out)
    assert json.loads(report.read_text(encoding="utf-8"))["orientation"] == "portrait"
    for block in _srt_text(out).strip().split("\n\n"):
        lines = block.splitlines()
        assert len(lines[2:]) <= 2
        assert all(len(line.replace(" ", "")) <= 16 for line in lines[2:])
        assert sum(len(line.replace(" ", "")) for line in lines[2:]) <= 30


def test_legacy_generate_srt_uses_semantic_reader_by_default(tmp_path):
    text = "现在最火的 AI 大模型也就是生成式人工智能它背后就涉及数据安全。"
    source = make_transcript(text)
    out = tmp_path / "legacy.srt"
    generate_srt(source, str(out), width=720, height=1280)

    content = _srt_text(out)
    assert "生成式人工智能" in content
    assert "，" in content or "。" in content
    assert "生成\n式" not in content


def test_legacy_opt_out_keeps_old_hard_cut_behavior(tmp_path):
    text = "现在最火的 AI 大模型也就是生成式人工智能它背后就涉及数据安全。"
    source = make_transcript(text)
    out = tmp_path / "legacy-old.srt"
    generate_srt(source, str(out), width=720, height=1280, readable=False)

    first = _srt_text(out).strip().split("\n\n")[0].splitlines()
    assert len(first[2]) <= 15


def test_landscape_uses_landscape_line_budget(tmp_path):
    text = "这是一段横屏视频的字幕测试内容，用来验证每行可以容纳更多汉字而不会超过两行。"
    source = make_transcript(text)
    out = tmp_path / "landscape.srt"
    result = render_readable_srt(source, out, width=1280, height=720)

    assert result["orientation"] == "landscape"
    assert result["validation"]["ok"] is True
    for block in _srt_text(out).strip().split("\n\n"):
        lines = block.splitlines()[2:]
        assert len(lines) <= 2
        assert all(len(line.replace(" ", "")) <= 24 for line in lines)
        assert sum(len(line.replace(" ", "")) for line in lines) <= 45


def test_english_lines_use_35_to_45_character_budget(tmp_path):
    text = (
        "This is a long English subtitle test that should wrap into lines with "
        "about thirty five to forty five characters and no more than two lines per cue."
    )
    source = make_transcript(text, cps=8.0)
    out = tmp_path / "english.srt"
    result = render_readable_srt(source, out, width=1280, height=720)

    assert result["validation"]["ok"] is True
    lengths = []
    for block in _srt_text(out).strip().split("\n\n"):
        lines = block.splitlines()[2:]
        assert len(lines) <= 2
        assert all(len(line.replace(" ", "")) <= 45 for line in lines)
        visible = [len(line.replace(" ", "")) for line in lines]
        assert sum(visible) <= 90
        lengths.extend(visible)
    assert max(lengths) >= 35


def test_length_preference_changes_cue_granularity():
    from videocut import subtitle_segmentation as c

    text = "今天天气很好我们一起去公园散步看看花草树木然后回家吃饭休息一下明天继续工作学习新的知识" * 5
    stock = make_transcript(text, cps=9.0)
    cues = {}
    for preference in ("short", "long"):
        policy = c.SubtitlePolicy.from_template(
            "landscape", overrides={"length_preference": preference})
        cues[preference] = c.create_subtitle_segments(
            stock.chars, policy, c.Glossary.default())
    short_avg = sum(cue.chars for cue in cues["short"]) / len(cues["short"])
    long_avg = sum(cue.chars for cue in cues["long"]) / len(cues["long"])
    assert len(cues["short"]) > len(cues["long"])
    assert short_avg < long_avg


def test_ai_policy_reads_the_new_chinese_and_english_limits():
    from videocut.subtitle_segmentation import SubtitlePolicy

    portrait = SubtitlePolicy.from_template("portrait")
    landscape = SubtitlePolicy.from_template("landscape")
    assert (portrait.max_chars, portrait.min_chars, portrait.max_cue_chars) == (16, 12, 30)
    assert (landscape.max_chars, landscape.min_chars, landscape.max_cue_chars) == (24, 18, 45)
    assert (portrait.english_max_chars, portrait.english_min_chars,
            portrait.max_english_cue_chars) == (45, 35, 90)
    assert (landscape.english_max_chars, landscape.english_min_chars,
            landscape.max_english_cue_chars) == (45, 35, 90)


def test_invalid_transcript_is_rejected():
    with pytest.raises(ValueError):
        transcript_from_dict({"chars": [{"char": "好", "start": 1, "end": 1}]})
    with pytest.raises(ValueError):
        transcript_from_dict({"chars": []})
    with pytest.raises(ValueError):
        transcript_from_dict({"chars": [{"char": "你", "start": 0, "end": 1}], "duration": 0})
