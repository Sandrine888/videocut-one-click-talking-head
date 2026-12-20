"""B regressions from E's 2026-12-09 retest; final text, not ASR text."""
import json
from pathlib import Path

import pytest

from videocut import pipeline
from videocut.output.local import SubtitleSegment
from videocut.text_review import (apply_grammar_decisions, attach_text_review,
                                  review_subtitle_text)
from videocut.transcribe import CharTimestamp, TranscriptResult
from tests.test_generate import workflow


@pytest.mark.parametrize("text,unit", [
    ("呃就是就是国家安全", "就是"), ("企业不不重视", "不"),
    ("就会就，会就会面临", "就会"), ("所以我们要要提。", "要"),
    ("坚持坚持", "坚持"), ("今天就聊到到这谢谢大家", "到"),
    ("哦媒素素不能随随便便便被，带，带偏节奏", "素"),
])
def test_reported_repetitions_are_flagged_without_rewriting(text, unit):
    segment = SubtitleSegment(1, 0, 2, text)
    report = review_subtitle_text([segment])
    assert any(issue["unit"] == unit for issue in report["issues"]["adjacent_repetition"])
    assert segment.text == text

@pytest.mark.parametrize("rows,word", [
    (["新概，", "念就是"], "概念"), (["通过互联网操，", "控舆论"], "操控"),
    (["通过互联网操，", "纵操控舆论"], "操纵"),
    (["国家安全不光是物，", "理层面的"], "物理"),
    (["严重的法律风，险然后呢？"], "风险"),
    (["要提高媒\n体素养"], "媒体"), (["需要利，", "用技术"], "利用"),
])
def test_added_display_punctuation_and_boundaries_are_reviewed(rows, word):
    segments = [SubtitleSegment(i + 1, i, i + .8, text) for i, text in enumerate(rows)]
    review = review_subtitle_text(segments)
    assert any(issue["word"] == word for issue in review["issues"]["common_word_split"])

def test_unlisted_word_punctuation_is_a_review_reminder():
    review = review_subtitle_text([SubtitleSegment(1, 0, 2, "量，纲")])
    assert review["counts"]["suspicious_punctuation"] > 0

@pytest.mark.parametrize("text", ["概念、操控、物理、风险、利用和媒体", "风险。风险。", "企 AI 业"])
def test_intact_words_and_separate_sentences_do_not_trigger(text):
    review = review_subtitle_text([SubtitleSegment(1, 0, 2, text)])
    assert review["counts"]["common_word_split"] == 0
    assert review["counts"]["adjacent_repetition"] == 0

def test_cross_cue_repetition_has_both_cue_numbers():
    review = review_subtitle_text([SubtitleSegment(1, 0, 1, "就是"),
                                   SubtitleSegment(2, 1, 2, "就是国家安全")])
    issue = review["issues"]["adjacent_repetition"][0]
    assert (issue["cue_from"], issue["cue_to"]) == (1, 2)

@pytest.mark.parametrize("text", ["就是就是风，险", "字幕完整。"])
def test_verifier_cannot_pass_unreviewed_readability(workflow, text):
    segments = [SubtitleSegment(1, .2, 1.1, text)]
    def verifier(result):
        assert Path(result["text_review"]).is_file()
        return dict(checks=[dict(category=name, status="passed") for name in pipeline.CHECK_CATEGORIES])
    result = pipeline.generate(workflow, adapters=pipeline.PipelineAdapters(
        subtitle_builder=lambda *_: segments, verifier=verifier))
    report = json.loads(Path(result["checks"]).read_text(encoding="utf-8"))
    assert result["quality_status"] == "partial"
    assert next(check for check in report["checks"] if check["category"] == "断句与标点")["status"] == "partial"
    assert json.loads(Path(result["subtitles"]).read_text(encoding="utf-8"))[0]["text"] == text

def test_b_adds_display_issues_to_c_report(workflow, monkeypatch):
    from videocut import subtitle_segmentation as c
    monkeypatch.setattr(c, "create_subtitle_segments", lambda *_: [
        c.SubtitleCue(1, .2, 1.1, "就是就是法律风险", ["就是就是法律风，险"], char_to=2)])
    result = pipeline.generate(workflow)
    report = json.loads(Path(result["subtitle_report"]).read_text(encoding="utf-8"))
    assert report["validation"]["counts"]["common_word_split"] > 0
    assert report["validation"]["counts"]["adjacent_repetition"] > 0
    assert not report["validation"]["ok"]
    assert report["c_validation"]["counts"]["common_word_split"] == 0

def test_b_does_not_erase_e_failure_or_modify_the_original_report():
    original = dict(checks=[dict(category=name, status="failed" if name == "断句与标点" else "passed")
                            for name in pipeline.CHECK_CATEGORIES])
    reviewed = attach_text_review(original, review_subtitle_text([]), "text_review.json")
    assert pipeline.validate_quality_report(reviewed) == "failed"
    assert "b_text_review" not in original


def test_text_review_tolerates_missing_or_invalid_e_items():
    report = dict(checks=[
        dict(category=name, status="passed",
             items=None if name == "断句与标点" else [])
        for name in pipeline.CHECK_CATEGORIES])
    reviewed = attach_text_review(report, review_subtitle_text([]), "text_review.json")
    segmentation = next(check for check in reviewed["checks"] if check["category"] == "断句与标点")
    assert segmentation["status"] == "partial"
    assert [item["name"] for item in segmentation["items"]] == ["B 文本可读性复核"]


def test_real_e_report_integration_never_passes_unreviewed_text(workflow):
    verify = pytest.importorskip("videocut.verify")
    result = pipeline.generate(workflow, adapters=pipeline.PipelineAdapters(verifier=verify.verify))
    checks = json.loads(Path(result["checks"]).read_text(encoding="utf-8"))
    segmentation = next(check for check in checks["checks"] if check["category"] == "断句与标点")
    assert segmentation["status"] == "partial"
    assert any(item["name"] == "B 文本可读性复核" for item in segmentation["items"])
    assert checks["b_text_review"]["manual_review"] == "not_tested"


def test_c_pause_punctuation_does_not_split_common_words_or_orphan_single_char():
    from videocut import subtitle_segmentation as c
    # Pause >= 0.32s right inside common words ("操纵", "概念", "物理", "风险", "就会", "就是")
    # and right after a lone leading char ("带") must not inject broken commas.
    text = "带偏舆论操纵概念物理风险就会出现"
    pause_after = {0, 4, 6, 8, 10, 12}  # after 带, 操, 概, 物, 风, 就
    chars = []
    t = 0.0
    for idx, ch in enumerate(text):
        chars.append(c.CharTimestamp(ch, round(t, 3), round(t + 0.15, 3), idx))
        t += 0.15 + (0.36 if idx in pause_after else 0.02)
    policy = c.SubtitlePolicy(width=1280, height=720, orientation="landscape",
                              max_lines=2, max_chars=22, min_chars=16)
    cues = c.create_subtitle_segments(chars, policy, c.Glossary.default())
    segments = [SubtitleSegment(cue.index, cue.start, cue.end, cue.display_text) for cue in cues]
    review = review_subtitle_text(segments)
    assert review["counts"]["common_word_split"] == 0, review
    assert review["counts"]["suspicious_punctuation"] == 0, review


def test_portrait_16_char_line_with_ai_passes_full_pipeline_with_both_adapters(workflow, monkeypatch):
    from videocut import subtitle_segmentation as c
    verify = pytest.importorskip("videocut.verify")
    monkeypatch.setattr(pipeline, "inspect_media", lambda path: {
        "path": str(path), "duration": 2.0, "width": 720, "height": 1280,
        "rotation": 0, "direction": "竖屏", "fps": 25.0,
        "video_codec": "h264", "audio_codec": "aac",
    })
    cue_text = "比如说嗯，现在最火的 AI 大模型，"
    monkeypatch.setattr(c, "create_subtitle_segments", lambda *_: [
        c.SubtitleCue(1, 0.2, 1.5, cue_text, [cue_text], chars=16, char_to=2)])
    for spec in (None, "videocut.verify:adapters"):
        result = pipeline.generate(workflow, adapters=pipeline.load_adapters(spec))
        layout = json.loads(Path(result["layout_report"]).read_text(encoding="utf-8"))
        assert layout["ok"] is True
        assert layout["cues"][0]["lines"] == [cue_text]
        assert layout["style"]["margin_x"] == 44


def test_normal_chinese_reduplications_are_not_flagged_as_stutter():
    segments = [
        SubtitleSegment(1, 0.0, 2.0, "它年年赴约，息息相关，方方面面，人人有责，谢谢大家。"),
    ]
    review = review_subtitle_text(segments)
    assert review["counts"]["adjacent_repetition"] == 0, review
    # Real stuttering is still caught
    stutter = review_subtitle_text([SubtitleSegment(1, 0.0, 2.0, "就是就是，谢谢谢，年，年")])
    assert stutter["counts"]["adjacent_repetition"] == 3, stutter


def _timeline_text(text, step=0.2):
    return TranscriptResult("x", text, len(text) * step,
                            [CharTimestamp(ch, i * step, (i + 1) * step)
                             for i, ch in enumerate(text)])


def test_local_grammar_suggestions_and_accept_reject_undo_preserve_time():
    timeline = _timeline_text("认真得态度")
    original = [SubtitleSegment(1, 0.2, 1.8, "认真得态度")]
    review = review_subtitle_text(original, timeline=timeline)
    assert len(review["grammar"]) == 1
    item = review["grammar"][0]
    assert (item["before"], item["after"]) == ("得", "的")
    assert item["sentence"] == "认真得态度" and item["position"] == 3
    assert item["char_start"] == 0.4 and item["char_end"] == 0.6
    accepted, audit = apply_grammar_decisions(
        original, review["grammar"], {item["id"]: "accept"})
    assert accepted[0].text == "认真的态度"
    assert accepted[0].start == original[0].start and accepted[0].end == original[0].end
    assert timeline.chars[2].char == "得"
    assert audit["applied"][0]["id"] == item["id"]
    for decision in ("reject", "undo"):
        result, _ = apply_grammar_decisions(
            original, review["grammar"], {item["id"]: decision})
        assert result[0].text == original[0].text
        assert (result[0].start, result[0].end) == (0.2, 1.8)


def test_correct_grammar_examples_are_not_suggested():
    review = review_subtitle_text([SubtitleSegment(
        1, 0.2, 2.4, "认真的态度，认真地讲解，讲得清楚。")])
    assert review["grammar"] == []
    assert review["counts"]["adjacent_repetition"] == 0


def test_adverbial_de_corrections_cover_reported_phrases():
    for text in ("认认真真的开展工作", "真真切切的感受到变化", "认真的解释"):
        review = review_subtitle_text([SubtitleSegment(1, 0.2, 2.0, text)])
        assert [(g["before"], g["after"]) for g in review["grammar"]] == [("的", "地")], text
    # Nominal modifiers and already-correct adverbial forms stay untouched.
    for text in ("认真的态度", "认真地讲解", "讲得清楚"):
        review = review_subtitle_text([SubtitleSegment(1, 0.2, 2.0, text)])
        assert review["grammar"] == [], text


def test_timeline_evidence_distinguishes_stretch_legal_and_true_repetition():
    # A real reply with two separate “好” and punctuation has timing evidence.
    tr = _timeline_text("好好我知道了", step=0.2)
    tr.chars[1].start = 0.55
    tr.chars[1].end = 0.75
    review = review_subtitle_text(
        [SubtitleSegment(1, 0.2, 1.75, "好，好，我知道了")], timeline=tr)
    assert review["counts"]["adjacent_repetition"] == 0, review
    assert any(rule["kind"] == "separated_repeat" for rule in review["protected_repetitions"])
    for text in ("真真切切", "宣传部部长"):
        tr = _timeline_text(text)
        review = review_subtitle_text([SubtitleSegment(1, 0.2, 1.2, text)], timeline=tr)
        assert review["counts"]["adjacent_repetition"] == 0, (text, review)
        assert review["protected_repetitions"], text
