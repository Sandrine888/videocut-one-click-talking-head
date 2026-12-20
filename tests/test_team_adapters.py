"""B integration contracts: one C timeline, A styles, optional D, truthful E reports."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from videocut import pipeline, subtitle_segmentation as c, team_adapters
from videocut.output.local import SubtitleSegment
from videocut.output.styled import read_srt
from videocut.subtitle_style import load_style, load_template
from videocut.transcribe import CharTimestamp, TranscriptResult
from tests.test_generate import workflow


def test_b_validator_detects_common_word_chinese_number_splits():
    cues = [
        c.SubtitleCue(1, 0.0, 0.5, "超", char_from=0, char_to=1),
        c.SubtitleCue(2, 0.5, 1.0, "越", char_from=1, char_to=2),
    ]
    assert c._common_word_splits("超越", cues)[0]["word"] == "超越"
    punctuated = [c.SubtitleCue(1, 0.0, 1.0, "企，业", char_from=0, char_to=3)]
    assert c._common_word_splits("企，业", punctuated)[0]["word"] == "企业"
    match = c._RE_NUMBER.search("八十亿美元")
    assert match and match.group() == "八十亿美元"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def test_default_c_is_used_by_python_and_default_cli_factory(workflow):
    result = pipeline.generate(workflow, adapters=pipeline.load_adapters())
    assert result["integration"] == {"A": True, "C": True, "D": True, "E": True}
    assert result["quality_status"] == "failed"  # fixture deliberately writes fake media
    assert result["completion_level"] == "integrated"
    final = read_json(result["subtitles"])
    report = read_json(result["subtitle_report"])
    layout = read_json(result["layout_report"])
    srt = read_srt(result["srt"])
    assert final[0]["text"] == "你好。"
    for value, cue, source, check in zip(final, srt, report["cues"], layout["cues"]):
        assert value["text"] == cue.text == "\n".join(source["lines"]) == "\n".join(check["lines"])
        assert round(value["start"] * 1000) == cue.start_ms == check["start_ms"]
        assert round(value["end"] * 1000) == cue.end_ms == check["end_ms"]
    assert read_json(result["effect_report"])["ok"]
    assert read_json(result["checks"])["owner"].startswith("E 自检")
    assert not any("尚未正式接入" in row for row in result["warnings"])


@pytest.mark.parametrize("width,height,orientation,max_chars", [
    (720, 1280, "portrait", 14), (1280, 720, "landscape", 20), (720, 720, "landscape", 20),
])
def test_c_uses_actual_orientation_and_the_same_a_override(width, height, orientation, max_chars):
    template = load_template({"portrait": {"max_chars": 14}, "landscape": {"max_chars": 20},
                              "protected_terms": ["测试平台"], "fade_in_ms": 100})
    text = "首先检查测试平台的运行情况，然后确认字幕同步。"
    transcript = TranscriptResult("source", text, 10,
        [CharTimestamp(ch, index * .3, (index + 1) * .3) for index, ch in enumerate(text)])
    segments, report = team_adapters.build_subtitles(transcript, template, dict(width=width, height=height))
    assert segments and report["policy"]["orientation"] == orientation
    assert report["policy"]["width"] == width and report["policy"]["height"] == height
    assert report["policy"]["max_chars_per_line"] == max_chars
    assert report["policy"]["fade_in_ms"] == 100
    assert report["validation"]["counts"]["protected_term_split"] == 0
    assert all(len(s.text.splitlines()) <= 2 for s in segments)


def test_c_policy_applies_template_total_caps():
    text = "测" * 100
    transcript = TranscriptResult(
        "source", text, len(text) * .07,
        [CharTimestamp(ch, index * .07, (index + 1) * .07) for index, ch in enumerate(text)])
    for width, height, limit in ((720, 1280, 30), (1280, 720, 45)):
        segments, report = team_adapters.build_subtitles(
            transcript, load_template(), dict(width=width, height=height))
        assert report["policy"]["max_cue_chars"] == limit
        assert report["policy"]["english_max_cue_chars"] == 90
        for segment in segments:
            # The cap applies to recognised characters; the final punctuation
            # added after segmentation may add one more visible character.
            assert len(segment.text.replace("\n", "")) <= limit + 1
            lines = segment.text.splitlines()
            assert len(lines) <= 2
            assert all(len(line) <= (24 if width > height else 16) for line in lines)


def test_two_c_lines_are_kept_in_every_output(workflow, monkeypatch):
    text = "先检查字幕\n再检查声音。"
    monkeypatch.setattr(c, "create_subtitle_segments", lambda *args:
        [c.SubtitleCue(1, .2, 1.1, text.replace("\n", ""), text.splitlines(), chars=11, char_to=2)])
    result = pipeline.generate(workflow)
    assert read_json(result["subtitles"])[0]["text"] == read_srt(result["srt"])[0].text == text
    assert read_json(result["layout_report"])["cues"][0]["lines"] == text.splitlines()
    assert r"先检查字幕\N再检查声音。" in Path(result["subtitle_asset"]).read_text(encoding="utf-8")


def test_c_coverage_error_prevents_export_and_keeps_report(workflow, monkeypatch):
    validate = c.validate_plan
    def invalid(plan):
        report = validate(plan)
        report["counts"]["uncovered_chars"] = 1
        report["ok"] = False
        return report
    monkeypatch.setattr(c, "validate_plan", invalid)
    with pytest.raises(pipeline.GenerationError, match="丢字") as error:
        pipeline.generate(workflow)
    directory = Path(error.value.task_dir)
    assert error.value.stage == "字幕" and (directory / "subtitle_report.json").is_file()
    assert not (directory / "final.mp4").exists()


def test_c_reading_speed_warnings_are_not_quality_passes(workflow, monkeypatch):
    validate = c.validate_plan
    def warning(plan):
        report = validate(plan)
        report["counts"]["reading_speed_over"] = 1
        report["ok"] = False
        return report
    monkeypatch.setattr(c, "validate_plan", warning)
    result = pipeline.generate(workflow)
    assert result["quality_status"] != "passed"
    report = read_json(result["checks"])
    assert next(c for c in report["checks"] if c["category"] == "断句与标点")["status"] == "partial"
    assert any("C 字幕规则检查" in value for value in result["warnings"])


def test_d_template_mapping_uses_a_colors_font_and_dimensions():
    template = load_template({"text_color": "#ABCDEF", "accent_color": "#123456",
                              "portrait": {"font_short_edge_ratio": .06}})
    media = dict(width=800, height=1280)
    mapped = team_adapters.map_d_template(template, media)
    style = load_style(**media, template=template)
    assert mapped["font"]["size_portrait"] == style.font_px == 48
    assert mapped["font"]["name"] == style.font
    assert mapped["colors"]["primary"] == "&H00EFCDAB"
    assert mapped["colors"]["highlight"] == "&H00563412"
    assert mapped["safe_area"]["left_pct"] == mapped["safe_area"]["right_pct"] == 6
    assert mapped["safe_area"]["bottom_pct"] == 15


@pytest.fixture
def d_stub(monkeypatch):
    pysubs2 = pytest.importorskip("pysubs2")
    state = {"calls": [], "mutate": lambda subs: None}
    def render_ass(segments, template, chapters, out_path, effects_on):
        state["calls"].append(dict(segments=segments, template=template, chapters=chapters))
        subs = pysubs2.SSAFile()
        subs.info.update(PlayResX="1920", PlayResY="1080")
        for segment in segments:
            subs.append(pysubs2.SSAEvent(start=round(segment["start"] * 1000),
                end=round(segment["end"] * 1000),
                text=r"{\fad(120,0)}" + segment["text"].replace("\n", r"\N")))
        state["mutate"](subs)
        subs.save(out_path, encoding="utf-8")
        return out_path
    monkeypatch.setitem(sys.modules, "videocut.render.effects", SimpleNamespace(render_ass=render_ass))
    return state


def test_d_preview_uses_ass_only_and_keeps_a_style_and_c_lines(workflow, monkeypatch, d_stub):
    pysubs2 = pytest.importorskip("pysubs2")
    text = "先检查字幕\n再检查声音。"
    monkeypatch.setattr(c, "create_subtitle_segments", lambda *args:
        [c.SubtitleCue(1, .2, 1.1, text.replace("\n", ""), text.splitlines(), chars=11, char_to=2)])
    result = pipeline.generate(workflow, adapters=pipeline.load_adapters(
        "videocut.team_adapters:d_preview_adapters"))
    assert len(d_stub["calls"]) == 1 and d_stub["calls"][0]["chapters"] is None
    subs = pysubs2.load(result["subtitle_asset"], encoding="utf-8")
    style = load_style(640, 360)
    assert (int(subs.info["PlayResX"]), int(subs.info["PlayResY"])) == (640, 360)
    assert subs.styles["RoleA"].fontname == style.font
    assert subs.styles["RoleA"].fontsize == style.font_px
    assert len(subs) == 2  # A shadow plus visible text, same timeline.
    assert all(team_adapters._plain_ass(event.text) == text for event in subs)
    assert r"\fad(120,0)" in subs[0].text
    assert read_json(result["effect_report"])["accepted"] is False
    assert result["quality_status"] == "not_tested" and result["integration"]["E"] is False


@pytest.mark.parametrize("mutate,code", [
    (lambda subs: setattr(subs[0], "text", "被改动"), "text_or_lines_changed"),
    (lambda subs: setattr(subs[0], "start", subs[0].start + 30), "timing_changed"),
    (lambda subs: setattr(subs[0], "text", subs[0].text.replace("120", "80")), "fade_changed"),
    (lambda subs: subs.append(subs[0].copy()), "cue_count_changed"),
    (lambda subs: setattr(subs[0], "text", r"{\c&H123456&}你{\c&HFFFFFF&}{\c&H123456&}好{\c&HFFFFFF&}。"), "multiple_highlight_spans"),
])
def test_invalid_d_output_blocks_encoding(workflow, d_stub, mutate, code):
    d_stub["mutate"] = mutate
    with pytest.raises(pipeline.GenerationError, match="D 输出改变") as error:
        pipeline.generate(workflow, adapters=team_adapters.d_preview_adapters())
    directory = Path(error.value.task_dir)
    report = read_json(directory / "d_contract.json")
    assert any(issue["code"] == code for issue in report["issues"])
    assert (directory / "d_raw.ass").is_file()
    assert not (directory / "final.mp4").exists() and not (directory / "result.json").exists()


def test_d_chapter_badge_is_mapped_to_a_canvas(workflow, d_stub):
    pysubs2 = pytest.importorskip("pysubs2")
    def badge(subs):
        subs.styles["Badge"] = pysubs2.SSAStyle(fontsize=12, marginl=154, marginr=154, marginv=65)
        subs.append(pysubs2.SSAEvent(start=200, end=1200,
            text=r"{\pos(1766,65)}{\fs7}章节", style="Badge"))
    d_stub["mutate"] = badge
    adapters = team_adapters.d_preview_adapters()
    adapters.template_loader = lambda: {"chapters": [{"start": .2, "label": "章节"}]}
    result = pipeline.generate(workflow, adapters=adapters)
    subs = pysubs2.load(result["subtitle_asset"], encoding="utf-8")
    event = next(event for event in subs if event.style == "Badge")
    assert r"\pos(589,22)" in event.text
    assert subs.styles["Badge"].fontsize == 12 and r"\fs7" in event.text
    assert event.layer == 2
    assert d_stub["calls"][0]["chapters"] == [{"start": .2, "label": "章节"}]


@pytest.mark.parametrize("end,code", [(1800, "chapter_duration_exceeded"), (1200, "unexpected_chapter")])
def test_invalid_d_chapter_blocks_encoding(workflow, d_stub, end, code):
    pysubs2 = pytest.importorskip("pysubs2")
    def badge(subs):
        subs.append(pysubs2.SSAEvent(start=200, end=end, text="章节", style="Badge"))
    d_stub["mutate"] = badge
    adapters = team_adapters.d_preview_adapters()
    if end == 1800:
        adapters.template_loader = lambda: {"chapters": [{"start": .2, "label": "章节"}]}
    with pytest.raises(pipeline.GenerationError) as error:
        pipeline.generate(workflow, adapters=adapters)
    report = read_json(Path(error.value.task_dir) / "d_contract.json")
    assert any(issue["code"] == code for issue in report["issues"])


@pytest.mark.parametrize("report", [{"checks": []}, {"checks": [
    {"category": "字幕准确", "status": "passed"} for _ in range(6)]}, {"checks": [
    {"category": category, "status": "unknown"} for category in pipeline.CHECK_CATEGORIES]}])
def test_bad_e_schema_never_reports_quality_pass(workflow, report):
    result = pipeline.generate(workflow, adapters=pipeline.PipelineAdapters(verifier=lambda _: report))
    assert result["quality_status"] == "not_tested" and "error" in read_json(result["checks"])
    assert Path(result["video"]).is_file()


@pytest.mark.parametrize("status", ["passed", "failed", "partial", "not_tested"])
def test_valid_e_quality_is_separate_from_generation(workflow, status):
    report = {"checks": [{"category": category, "status": status} for category in pipeline.CHECK_CATEGORIES]}
    result = pipeline.generate(workflow, adapters=pipeline.PipelineAdapters(verifier=lambda _: report))
    expected = "partial" if status == "passed" else status
    assert result["status"] == "completed" and result["quality_status"] == expected


def test_standalone_c_import_remains_compatible():
    import subtitle_segmentation as standalone
    assert standalone.create_subtitle_segments is c.create_subtitle_segments


def test_music_track_and_volume_reach_d_and_e(workflow, monkeypatch):
    from dataclasses import replace
    seen = {}

    def render(video, asset, out, **kwargs):
        seen.update(kwargs)
        Path(out).write_bytes(b"final")

    monkeypatch.setattr(pipeline, "render_video", render)
    result = pipeline.generate(replace(workflow, music=True, music_track="bright", music_volume=0.4))
    assert seen == {"music": True, "music_track": "bright", "music_volume": 0.4}
    assert result["music"] == {"track": "bright", "volume": 0.4, "preview": "/api/music/bright"}
    d_config = read_json(Path(result["task_dir"], "d_effective_config.json"))
    assert d_config["music"] == {"track": "bright", "volume": 0.4}
    assert d_config["preset"] == "default"

    # 旧任务沿用默认值：不传曲目就不应该凭空出现配乐字段。
    plain = pipeline.generate(workflow)
    assert plain["music"] is None
    assert "music" not in read_json(Path(plain["task_dir"], "d_effective_config.json"))


def test_accepted_chapter_candidate_reaches_d_as_a_badge(workflow):
    from dataclasses import replace
    items = (dict(type="chapter", start=0.2, end=1.1, quote="你好", text="开场"),)
    decisions = (dict(id="chapter-0.200-1.100", decision="accepted"),)
    result = pipeline.generate(replace(workflow, candidates=items, decisions=decisions))
    assert result["chapters"] == [{"label": "开场", "start": 0.2}]
    assert read_json(result["effect_report"])["ok"] is True


def test_chapter_candidate_is_dropped_when_its_quote_is_cut(workflow, monkeypatch):
    from dataclasses import replace
    from tests.test_generate import fake_cut
    fake_cut(monkeypatch)
    items = (dict(type="cut", start=0.2, end=0.9, quote="你好"),
             dict(type="chapter", start=0.3, end=0.6, quote="你", text="开场"))
    decisions = (dict(id="cut-0.200-0.900", decision="accepted"),
                 dict(id="chapter-0.300-0.600", decision="accepted"))
    result = pipeline.generate(replace(workflow, candidates=items, decisions=decisions))
    assert result["chapters"] is None
    assert any("章节" in warning for warning in result["warnings"])
    assert read_json(result["card_review"])[0]["needs_review"] is True

def test_manual_reburn_accepts_arbitrary_text_length(tmp_path):
    template = load_template({"manual_text": True})
    segments = [SubtitleSegment(
        1, 0.2, 4.0, "测" * 80 + "\n" + "A" * 120 + "\n第三行\n第四行")]
    asset = team_adapters.build_d_effects(
        segments, template, tmp_path, {"width": 1920, "height": 1080})
    assert Path(asset).is_file()
    layout = read_json(tmp_path / "layout.json")
    assert layout["ok"] and layout["failed_cues"] == 0
    assert len(layout["cues"][0]["lines"]) == 4
    assert read_json(tmp_path / "d_contract.json")["ok"]
