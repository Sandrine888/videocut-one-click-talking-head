"""C Phase 2 tests: conservative local slip/filler analyzer + cue merge/split."""

import json
from pathlib import Path

import pytest

from videocut import pipeline, subtitle_segmentation as c
from videocut.slip_detect import detect_local_suggestions
from videocut.transcribe import CharTimestamp, TranscriptResult


def _make_transcript(text: str, *, step: float = 0.12, gap_after: dict[int, float] | None = None) -> TranscriptResult:
    gap_after = gap_after or {}
    chars = []
    t = 0.2
    for idx, ch in enumerate(text):
        chars.append(CharTimestamp(ch, round(t, 3), round(t + step, 3)))
        t += step + gap_after.get(idx, 0.01)
    return TranscriptResult("sample.mp4", text, round(t + 0.3, 3), chars)


def test_local_suggestions_catches_stutters_and_skips_normal_reduplications():
    # Contains both real stutters ("就是就是", "不不", "就会就会就会", "坚持坚持")
    # and valid reduplications ("年年", "息息", "方方面面", "人人", "谢谢").
    text = "它年年赴约息息相关就是就是不不重视就会就会就会面临方方面面坚持坚持人人有责谢谢"
    tr = _make_transcript(text)
    suggestions = detect_local_suggestions(tr)
    texts = [s["text"] for s in suggestions]
    assert "就是" in texts
    assert "不" in texts
    assert "就会就会" in texts
    assert "坚持" in texts
    for normal in ("年", "年年", "息", "方", "面", "人", "谢"):
        assert normal not in texts
    assert [s["id"] for s in suggestions] == list(range(1, len(suggestions) + 1))
    assert all(0 <= s["start"] < s["end"] <= tr.duration for s in suggestions)


def test_local_suggestions_isolated_fillers_only():
    # "呃" at index 2 has >= 0.15s gaps before and after -> caught
    # "那个时候" has "那个" followed by "时" -> NOT caught even with gaps
    # "嗯" without gaps -> NOT caught
    text = "你好呃那个时候嗯对"
    tr = _make_transcript(text, gap_after={1: 0.25, 2: 0.25, 4: 0.25})
    suggestions = detect_local_suggestions(tr)
    assert [s["text"] for s in suggestions] == ["呃"]
    assert suggestions[0]["kind"] == "语气词"


def test_merge_cues_combines_adjacent_and_preserves_bounds():
    segs = [
        {"index": 1, "start": 0.2, "end": 1.5, "text": "大家好，"},
        {"index": 2, "start": 1.6, "end": 3.0, "text": "欢迎来到我的频道。"},
        {"index": 3, "start": 3.1, "end": 4.2, "text": "今天聊聊字幕。"},
    ]
    merged = c.merge_cues(segs, 1)
    assert len(merged) == 2
    assert merged[0]["index"] == 1 and merged[1]["index"] == 2
    assert merged[0]["start"] == 0.2 and merged[0]["end"] == 3.0
    assert merged[0]["text"] == "大家好，欢迎来到我的频道。"

    long_segs = [
        {"index": 1, "start": 0.0, "end": 2.0, "text": "这是第一条比较长的字幕，"},
        {"index": 2, "start": 2.0, "end": 4.0, "text": "这是第二条同样较长的字幕。"},
    ]
    merged2 = c.merge_cues(long_segs, 1)
    assert len(merged2[0]["text"].splitlines()) == 2

    with pytest.raises(ValueError):
        c.merge_cues(segs, 1, 3)


def test_split_cue_auto_newline_explicit_and_zero_loss():
    # 1. Existing newline split
    segs = [{"index": 1, "start": 1.0, "end": 4.0, "text": "第一行内容，\n第二行内容。"}]
    out = c.split_cue(segs, 1)
    assert len(out) == 2
    assert out[0]["text"] == "第一行内容，" and out[1]["text"] == "第二行内容。"
    assert out[0]["start"] == 1.0 and out[0]["end"] == out[1]["start"] and out[1]["end"] == 4.0

    # 2. Auto punctuation split
    segs2 = [{"index": 1, "start": 0.0, "end": 4.0, "text": "大家好，欢迎来到我的频道。"}]
    out2 = c.split_cue(segs2, 1)
    assert out2[0]["text"] == "大家好，" and out2[1]["text"] == "欢迎来到我的频道。"
    assert out2[0]["end"] == out2[1]["start"]
    assert "".join(s["text"] for s in out2) == segs2[0]["text"]

    # 3. Explicit split_pos
    out3 = c.split_cue(segs2, 1, split_pos=6)
    assert out3[0]["text"] == "大家好，欢迎" and out3[1]["text"] == "来到我的频道。"
    assert [s["index"] for s in out3] == [1, 2]

    with pytest.raises(ValueError):
        c.split_cue([{"index": 1, "start": 0.0, "end": 1.0, "text": "好"}], 1)


def test_release_adapters_wires_local_analyzer_and_d_highlights(tmp_path, monkeypatch):
    from tests.test_generate import workflow as _unused  # noqa: F401
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fake")
    text = "就是就是测试"
    tr = _make_transcript(text)
    monkeypatch.setattr(pipeline, "check_tools", lambda: None)
    monkeypatch.setattr(pipeline, "inspect_media", lambda p: {
        "path": str(p), "duration": tr.duration, "width": 1280, "height": 720,
        "rotation": 0, "direction": "横屏", "fps": 25.0,
        "video_codec": "h264", "audio_codec": "aac",
    })
    monkeypatch.setattr(pipeline, "transcribe_with_cache", lambda *a, **k: tr)
    monkeypatch.setattr(pipeline, "render_video", lambda src, asset, dst: Path(dst).write_bytes(b"mp4"))

    opts = pipeline.GenerateOptions(str(video), str(tmp_path / "out"), local_review=True, preset="bold_short")
    res = pipeline.generate(opts)
    assert res["action"] == "review" and res["preset"] == "bold_short"
    assert [s["text"] for s in res["suggestions"]] == ["就是"]
    assert res["highlights"] and Path(res["highlights"]).is_file()
    hl = json.loads(Path(res["highlights"]).read_text(encoding="utf-8"))
    assert hl["owner"] == "D" and len(hl["highlights"]) >= 1
