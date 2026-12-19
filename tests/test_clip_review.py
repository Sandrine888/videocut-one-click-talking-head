import json
from pathlib import Path

import pytest

from videocut.clip_review import current_transcript, remap_edited_cues
from videocut.editor import build_plan
from videocut.transcribe import CharTimestamp, TranscriptResult


def test_cut_inside_cue_removes_only_deleted_characters_and_preserves_edits():
    evidence = TranscriptResult("x", "甲乙丙丁", 4,
                                [CharTimestamp(c, i, i + .8) for i, c in enumerate("甲乙丙丁")])
    plans = build_plan([dict(start=1, end=3)], 4)
    rows, _ = remap_edited_cues([dict(index=1, start=0, end=3.8, text="甲乙丙丁")], plans, evidence)
    assert "".join(r.text for r in rows) == "甲丁"
    assert rows[-1].end <= 2
    rows, _ = remap_edited_cues([dict(index=1, start=0, end=4, text="苹果香蕉")], plans, evidence)
    assert "".join(r.text for r in rows) == "苹蕉"
    assert len(rows) == 2


def test_overlap_cuts_and_empty_cues_are_safe():
    evidence = TranscriptResult("x", "", 4, [])
    plans = build_plan([dict(start=1, end=2), dict(start=1.5, end=3)], 4)
    rows, _ = remap_edited_cues([dict(index=1, start=0, end=.8, text=""),
                                dict(index=2, start=1.2, end=2, text="已删")], plans, evidence)
    assert len(rows) == 1 and rows[0].text == ""


def test_intro_offset_uses_current_video_axis(tmp_path):
    path = tmp_path / "mapped.json"
    path.write_text(json.dumps(TranscriptResult("x", "好", 3, [CharTimestamp("好", .2, .9)]).to_dict()), encoding="utf8")
    t = current_transcript(dict(mapped_transcript=str(path), output_media=dict(duration=4.24)), "intro.mp4")
    assert t.chars[0].start == 1.4
    assert t.duration == 4.2


def test_suggestions_keep_protected_items_and_stable_ids(tmp_path, monkeypatch):
    from videocut import media, slip_detect
    from videocut.clip_review import suggestions
    source = tmp_path / "clean.mp4"
    source.write_bytes(b"video")
    mapped = tmp_path / "mapped.json"
    mapped.write_text(json.dumps(TranscriptResult("x", "好", 3, [CharTimestamp("好", .2, .9)]).to_dict()), encoding="utf8")
    monkeypatch.setattr(media, "inspect_media", lambda p: dict(path=str(p), duration=3))
    monkeypatch.setattr(slip_detect, "detect_local_suggestions", lambda *a: [])
    monkeypatch.setattr(media, "silence_candidates", lambda *a, **kw: [
        dict(start=1., end=2., kind="底噪", deletable=True),
        dict(start=2., end=2.5, kind="疑似轻声", deletable=False, protect_reason="保护轻声")])
    result = dict(task_dir=str(tmp_path), mapped_transcript=str(mapped), clean_source=str(source), output_media=dict(duration=3))
    (tmp_path / "clip_review.json").write_text(json.dumps({"suggestions": [{"id": "legacy"}]}), encoding="utf8")
    first = suggestions(result)
    assert first["detector_revision"] and all(s["id"] != "legacy" for s in first["suggestions"])
    assert first["timeline"] == "current"
    assert first["suggestions"][1]["deletable"] is False
    assert first == suggestions(result)
    assert [s["id"] for s in first["suggestions"]] == [s["id"] for s in suggestions(result, refresh=True)["suggestions"]]
