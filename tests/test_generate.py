"""B regression tests: no-deletion export, failure truth, cache and job boundary."""
import json
from pathlib import Path
import threading
import time

import pytest

from videocut import pipeline
from videocut.jobs import BusyError, JobManager
from videocut.output.local import SubtitleSegment
from videocut.transcribe import CharTimestamp, TranscriptResult, transcribe_with_cache


def transcript(path="source.mp4"):
    return TranscriptResult(str(path), "你好", 2.0,
                            [CharTimestamp("你", 0.2, 0.7), CharTimestamp("好", 0.7, 1.1)])


@pytest.fixture
def workflow(monkeypatch, tmp_path):
    source = tmp_path / "中文 原片.mp4"
    source.write_bytes(b"source video")
    def inspect(path):
        return dict(path=str(Path(path).resolve()), duration=2.0, width=640, height=360,
                    rotation=0, direction="横屏", fps=25, video_codec="h264", audio_codec="aac")
    monkeypatch.setattr(pipeline, "check_tools", lambda: None)
    monkeypatch.setattr(pipeline, "inspect_media", inspect)
    monkeypatch.setattr(pipeline, "transcribe_with_cache", lambda *args, **kwargs: transcript(source))
    monkeypatch.setattr(pipeline, "render_video", lambda _v, _s, out: Path(out).write_bytes(b"final"))
    def forbidden(*args, **kwargs):
        pytest.fail("Default generation must never detect or delete speech")
    monkeypatch.setattr(pipeline, "verified_silences", forbidden)
    options = pipeline.GenerateOptions(str(source), str(tmp_path / "results"))
    return options


def test_default_preserves_content_and_exports_without_any_deletions(workflow):
    events = []
    result = pipeline.generate(workflow, on_event=events.append)
    assert result["deletions"] == [] and not result["trim_silence"]
    assert Path(result["video"]).read_bytes() == b"final"
    assert "你好" in Path(result["srt"]).read_text(encoding="utf-8")
    assert {e["stage"] for e in events} == {"校验", *pipeline.STAGES}
    assert result["completion_level"] == "integrated"
    report = json.loads(Path(result["checks"]).read_text(encoding="utf-8"))
    assert len(report["checks"]) == 6
    # Mocked rendering writes b'final', so E must detect that this is not media.
    assert report["owner"].startswith("E 自检")
    assert result["quality_status"] == "failed"
    assert next(c for c in report["checks"] if c["category"] == "输出完整")["status"] == "failed"


def test_export_failure_never_reports_success(workflow, monkeypatch):
    def fail(*args):
        raise RuntimeError("编码器失败")
    monkeypatch.setattr(pipeline, "render_video", fail)
    events = []
    with pytest.raises(pipeline.GenerationError, match="编码器失败") as error:
        pipeline.generate(workflow, on_event=events.append)
    assert error.value.stage == "导出"
    directory = Path(error.value.task_dir)
    assert not (directory / "result.json").exists()
    assert (directory / "error.log").is_file()
    assert events[-1]["status"] == "failed"


def test_no_speech_is_explicit_failure(workflow, monkeypatch):
    monkeypatch.setattr(pipeline, "transcribe_with_cache", lambda *a, **k: TranscriptResult("x", "", 2, []))
    with pytest.raises(pipeline.GenerationError, match="未识别到语音"):
        pipeline.generate(workflow)


@pytest.mark.parametrize("segments", [
    [SubtitleSegment(1, -0.1, 1, "错误")],
    [SubtitleSegment(1, 1, 0.5, "错误")],
    [SubtitleSegment(1, 0, 1, "一"), SubtitleSegment(2, .9, 1.5, "二")],
    [SubtitleSegment(1, 0, 3, "越界")],
    [SubtitleSegment(1, float("nan"), 1, "错误")],
    [SubtitleSegment(1, 0, 1, "")],
])
def test_invalid_timeline_is_rejected(segments):
    with pytest.raises(ValueError):
        pipeline.canonical_segments(segments, 2)


def test_font_override_reaches_template_and_effective_config(workflow):
    seen = {}
    segments = [SubtitleSegment(1, 0.2, 1.1, "你好。")]
    def builder(transcript, template):
        seen.update(template)
        return segments
    adapters = pipeline.PipelineAdapters(template_loader=lambda: {"name": "test"},
                                         subtitle_builder=builder)
    workflow.font = "KaiTi"
    result = pipeline.generate(workflow, adapters=adapters)
    assert seen["font_windows"] == seen["font_other"] == "KaiTi"
    config = json.loads(Path(result["task_dir"], "effective_config.json").read_text(encoding="utf-8"))
    assert config["template"]["font_windows"] == "KaiTi"
    assert config["template"]["font_other"] == "KaiTi"
    assert config["options"]["font"] == "KaiTi"


def test_invalid_font_is_rejected_before_export(workflow):
    workflow.font = "KaiTi,Red"
    with pytest.raises(pipeline.GenerationError, match="字幕字体"):
        pipeline.generate(workflow)


def test_shared_subtitle_data_is_given_to_d(workflow):
    seen = []
    segments = [SubtitleSegment(1, 0.2, 1.1, "你好。")]
    def effects(values, template, directory, media):
        seen.extend(values)
        return directory / "subtitles.srt"
    adapters = pipeline.PipelineAdapters(template_loader=lambda: {"name": "test"},
                                         subtitle_builder=lambda t, c: segments, effect_builder=effects)
    result = pipeline.generate(workflow, adapters=adapters)
    data = json.loads(Path(result["subtitles"]).read_text(encoding="utf-8"))
    assert seen[0].text == data[0]["text"] == "你好。"
    assert seen[0].start == data[0]["start"]


def test_invalid_verifier_output_does_not_lose_generated_files(workflow):
    result = pipeline.generate(workflow, adapters=pipeline.PipelineAdapters(verifier=lambda r: None))
    assert Path(result["video"]).is_file()
    assert any("自检模块运行失败" in w for w in result["warnings"])
    report = json.loads(Path(result["checks"]).read_text(encoding="utf-8"))
    assert "error" in report


def test_non_json_verifier_result_is_reported_without_losing_video(workflow):
    adapters = pipeline.PipelineAdapters(verifier=lambda r: {"unsupported": {1, 2}})
    result = pipeline.generate(workflow, adapters=adapters)
    assert Path(result["video"]).is_file()
    report = json.loads(Path(result["checks"]).read_text(encoding="utf-8"))
    assert "error" in report


def test_cache_uses_content_and_recognition_config(tmp_path):
    source = tmp_path / "a.mp4"
    source.write_bytes(b"version1")
    calls = []
    def recognize(path, **kwargs):
        calls.append(kwargs)
        return transcript(path)
    cache = tmp_path / "cache"
    events = []
    for _ in range(2):
        transcribe_with_cache(source, cache_dir=cache, recognizer=recognize,
                              on_event=lambda kind, message: events.append(kind))
    assert len(calls) == 1 and "cache_hit" in events
    source.write_bytes(b"version2")
    transcribe_with_cache(source, cache_dir=cache, recognizer=recognize)
    transcribe_with_cache(source, cache_dir=cache, config={"segment_length": 15}, recognizer=recognize)
    assert len(calls) == 3
    assert len(list(cache.glob("*.transcript.json"))) == 3


def test_legacy_and_broken_cache_are_not_silently_trusted(tmp_path):
    source = tmp_path / "video.mp4"
    source.write_bytes(b"video")
    source.with_suffix(".transcript.json").write_text("{}")
    cache = tmp_path / "cache"
    calls = []
    def recognize(path, **kwargs):
        calls.append(path)
        return transcript(path)
    transcribe_with_cache(source, cache_dir=cache, recognizer=recognize)
    next(cache.glob("*.json")).write_text("invalid cache")
    transcribe_with_cache(source, cache_dir=cache, recognizer=recognize)
    assert len(calls) == 2


def test_same_file_content_in_new_location_reuses_cache(tmp_path):
    first, second = tmp_path / "a.mp4", tmp_path / "b.mp4"
    first.write_bytes(b"same"); second.write_bytes(b"same")
    def recognize(path, **kwargs):
        return transcript(path)
    transcribe_with_cache(first, cache_dir=tmp_path / "cache", recognizer=recognize)
    result = transcribe_with_cache(second, cache_dir=tmp_path / "cache",
                                   recognizer=lambda *a, **k: pytest.fail("cache should be reused"))
    assert result.video_file == str(second.resolve())


def test_cache_filename_stays_short_in_deep_windows_paths(tmp_path):
    source = tmp_path / "video.mp4"
    source.write_bytes(b"deep-path-video")
    deep_cache = tmp_path / ("nested_" * 8) / "results" / "cache"
    result = transcribe_with_cache(source, cache_dir=deep_cache, recognizer=lambda p, **k: transcript(p))
    cached = list(deep_cache.glob("*.transcript.json"))
    assert len(cached) == 1 and len(cached[0].name) <= 80
    reused = transcribe_with_cache(source, cache_dir=deep_cache,
                                   recognizer=lambda *a, **k: pytest.fail("should hit short cache"))
    assert reused.full_text == result.full_text


def test_hotword_passes_to_recognizer_and_keys_cache(tmp_path):
    source = tmp_path / "poem.mp4"
    source.write_bytes(b"poem-audio")
    cache = tmp_path / "cache"
    seen = []
    def recognize(path, **kwargs):
        seen.append(kwargs.get("hotword", ""))
        return transcript(path)
    transcribe_with_cache(source, cache_dir=cache, recognizer=recognize)
    transcribe_with_cache(source, cache_dir=cache, config={"hotword": "生芽 寒溪 惜花怜草"},
                          recognizer=recognize)
    transcribe_with_cache(source, cache_dir=cache, config={"hotword": "生芽   寒溪 惜花怜草"},
                          recognizer=lambda *a, **k: pytest.fail("normalized hotword should hit cache"))
    assert seen == ["", "生芽 寒溪 惜花怜草"]


def test_preset_discovery_and_quick_local_review_apply(workflow, tmp_path, monkeypatch):
    presets = pipeline.list_presets()
    assert [item["name"] for item in presets] == ["default", "bold_short", "clean_box", "minimal"]
    with pytest.raises(pipeline.GenerationError, match="字幕预设无效"):
        pipeline.generate(pipeline.GenerateOptions(workflow.video, str(tmp_path / "bad-preset"), preset="nope"))

    # Quick mode local_review -> review_task + selected_ids apply flow (no API needed)
    from dataclasses import replace
    fake_suggestions = [{"id": 1, "start": 0.1, "end": 0.25, "text": "呃", "kind": "语气词", "reason": "本地检测"}]
    adapters = pipeline.PipelineAdapters(local_analyzer=lambda tr, media: fake_suggestions)
    reviewed = pipeline.generate(replace(workflow, local_review=True), adapters=adapters)
    assert reviewed["mode"] == "quick" and reviewed["action"] == "review"
    assert reviewed["suggestions"] == fake_suggestions and reviewed["deletions"] == []

    monkeypatch.setattr("videocut.editor.cut_video", lambda src, dst, tasks, dur: Path(dst).write_bytes(b"cut") > 0)
    monkeypatch.setattr("videocut.commands.cut_cmd.remap_transcript_for_cut",
                        lambda tr, tasks: TranscriptResult(tr.video_file, "好", 1.85, [CharTimestamp("好", 0.2, 0.9)]))
    monkeypatch.setattr(pipeline, "inspect_media", lambda path: {
        "path": str(path), "duration": 1.85 if Path(path).name in {"final.mp4", "trimmed.mp4"} else 2.0,
        "width": 1280, "height": 720, "rotation": 0, "direction": "横屏",
        "fps": 25.0, "video_codec": "h264", "audio_codec": "aac",
    })
    applied = pipeline.generate(replace(workflow, review_task=reviewed["task_id"], selected_ids=(1,)), adapters=adapters)
    assert applied["mode"] == "quick" and applied["action"] == "apply"
    assert applied["applied_ids"] == [1] and len(applied["deletions"]) == 1


def test_jobs_prevent_parallel_duplicates_and_keep_status_after_refresh(tmp_path):
    entered, release = threading.Event(), threading.Event()
    def runner(options, **kwargs):
        entered.set(); release.wait(5)
        return {"task_id": kwargs["task_id"]}
    manager = JobManager(tmp_path, runner=runner)
    try:
        first = manager.start(pipeline.GenerateOptions("source.mp4"), request_key="same")
        assert entered.wait(2)
        duplicate = manager.start(pipeline.GenerateOptions("source.mp4"), request_key="same")
        assert duplicate["task_id"] == first["task_id"]
        with pytest.raises(BusyError):
            manager.start(pipeline.GenerateOptions("other.mp4"), request_key="other")
        assert manager.snapshot(first["task_id"])["status"] == "queued"
    finally:
        release.set(); manager.close()
    reloaded = JobManager(tmp_path)
    try:
        assert reloaded.snapshot(first["task_id"])["status"] == "completed"
    finally:
        reloaded.close()


def test_service_restart_marks_interrupted_job_as_failed(tmp_path):
    task_id = "a" * 32
    pipeline.write_json(tmp_path / "jobs" / (task_id + ".json"),
                        {"task_id": task_id, "status": "running"})
    manager = JobManager(tmp_path)
    try:
        assert manager.snapshot(task_id)["status"] == "failed"
    finally:
        manager.close()


# ---------------------------------------------------------------------------
# 基础版 03/04/05/12 与进阶版候选
# ---------------------------------------------------------------------------

from dataclasses import replace  # noqa: E402


def char_segments(transcript, template):
    """One cue per recognized character, so every test shares the mapped timeline."""
    return [SubtitleSegment(number, char.start, char.end, char.char)
            for number, char in enumerate(transcript.chars, 1)]


def fake_cut(monkeypatch):
    """Run the real plan and remap code while skipping FFmpeg."""
    state = {}

    def cut(source, target, tasks, duration, **kwargs):
        from videocut.editor import build_plan, plan_duration
        state["kwargs"] = kwargs
        state["duration"] = plan_duration(build_plan(tasks, duration, **kwargs))
        return Path(target).write_bytes(b"cut") > 0

    def inspect(path):
        name = Path(path).name
        duration = state.get("duration", 2.0) if name in {"trimmed.mp4", "final.mp4"} else 2.0
        return dict(path=str(path), duration=duration, width=640, height=360, rotation=0,
                    direction="横屏", fps=25, video_codec="h264", audio_codec="aac")

    monkeypatch.setattr("videocut.editor.cut_video", cut)
    monkeypatch.setattr(pipeline, "inspect_media", inspect)
    monkeypatch.setattr(pipeline, "render_video",
                        lambda video, asset, out, **kw: Path(out).write_bytes(b"final"))
    return state


def test_empty_subtitles_export_audio_and_video_only(workflow, monkeypatch):
    seen = {}

    def render(video, asset, out, **kwargs):
        seen["asset"] = asset
        Path(out).write_bytes(b"final")

    monkeypatch.setattr(pipeline, "render_video", render)
    segments = [SubtitleSegment(1, 0.2, 1.1, "")]
    adapters = pipeline.PipelineAdapters(subtitle_builder=lambda t, c: segments)
    result = pipeline.generate(replace(workflow, allow_empty_subtitles=True), adapters=adapters)
    assert seen["asset"] is None
    assert result["visible_subtitles"] == 0
    assert Path(result["srt"]).read_text(encoding="utf-8") == ""
    # 空字幕仍然可恢复，不会从数据里消失。
    assert json.loads(Path(result["subtitles"]).read_text(encoding="utf-8"))[0]["text"] == ""
    assert any("只保留音画" in warning for warning in result["warnings"])


def test_cleared_cue_is_skipped_and_numbering_stays_continuous(workflow):
    segments = [SubtitleSegment(1, 0.2, 0.7, "你好"), SubtitleSegment(2, 0.7, 1.1, "")]
    adapters = pipeline.PipelineAdapters(subtitle_builder=lambda t, c: segments)
    result = pipeline.generate(replace(workflow, allow_empty_subtitles=True), adapters=adapters)
    text = Path(result["srt"]).read_text(encoding="utf-8")
    assert text.startswith("1\n") and "2\n" not in text and "你好" in text
    assert result["visible_subtitles"] == 1


def test_reburn_with_intro_keeps_shifted_subtitles_and_allows_cleared(workflow, monkeypatch):
    from dataclasses import replace
    from videocut import studio
    from videocut.render import effects as fx

    prepends = []

    def fake_intro(video, output, seconds=1.2):
        prepends.append((str(video), str(output)))
        Path(output).write_bytes(b"intro")
        return output

    def inspect(path):
        name = Path(path).name
        return dict(path=str(Path(path).resolve()),
                    duration=3.2 if name in {"intro_padded.mp4", "final.mp4"} else 2.0,
                    width=640, height=360, rotation=0, direction="横屏", fps=25,
                    video_codec="h264", audio_codec="aac")

    monkeypatch.setattr(studio, "prepend_silent_intro", fake_intro)
    monkeypatch.setattr(pipeline, "inspect_media", inspect)

    def fake_fit(video, dest, orientation, mode):
        Path(dest).write_bytes(b"fit")
        return dict(mode="scale", video=str(Path(dest).resolve()), skipped=False,
                    subject_kept=True, subject_box_px=[1, 1, 2, 2],
                    src_res=[640, 360], dst_res=[1920, 1080])

    monkeypatch.setattr(fx, "fit_video", fake_fit)
    base = pipeline.generate(replace(workflow, chapters="00:00 开场",
                                     target_orientation="landscape", fit_mode="auto"))
    assert len(prepends) == 1
    assert not base["fit"].get("skipped") and Path(base["clean_source"]).name == "intro_padded.mp4"
    manifest = json.loads(Path(base["subtitles"]).read_text(encoding="utf-8"))
    assert manifest and max(float(s["end"]) for s in manifest) > 2.05

    reburned = pipeline.generate(replace(
        workflow, reburn_task=base["task_id"], chapters="00:00 开场",
        target_orientation="landscape", fit_mode="auto",
        edited_subtitles=tuple(dict(s) for s in manifest)))
    after = json.loads(Path(reburned["subtitles"]).read_text(encoding="utf-8"))
    assert [s["start"] for s in after] == [s["start"] for s in manifest]
    assert [s["end"] for s in after] == [s["end"] for s in manifest]
    assert len(prepends) == 1

    cleared = pipeline.generate(replace(
        workflow, reburn_task=base["task_id"], chapters="00:00 开场",
        target_orientation="landscape", fit_mode="auto",
        edited_subtitles=tuple(dict(s, text="") for s in manifest),
        allow_empty_subtitles=True))
    assert cleared["visible_subtitles"] == 0
    assert Path(cleared["srt"]).read_text(encoding="utf-8") == ""
    assert len(prepends) == 1


def test_manual_cuts_merge_and_never_duplicate_a_character(workflow, monkeypatch):
    state = fake_cut(monkeypatch)
    options = replace(workflow, manual_cuts=({"start": 0.3, "end": 0.6},
                                             {"start": 0.5, "end": 0.8}))
    adapters = pipeline.PipelineAdapters(subtitle_builder=char_segments)
    result = pipeline.generate(options, adapters=adapters)
    assert state["duration"] == 1.5 and result["expected_duration"] == 1.5
    assert len(result["deletions"]) == 2
    mapped = json.loads(Path(result["task_dir"], "mapped_transcript.json").read_text(encoding="utf-8"))
    assert [char["char"] for char in mapped["chars"]] == ["你", "好"]
    assert mapped["duration"] == 1.5


def test_manual_cut_out_of_range_is_rejected_before_touching_video(workflow, monkeypatch):
    monkeypatch.setattr("videocut.editor.cut_video",
                        lambda *a, **k: pytest.fail("must not cut"))
    options = replace(workflow, manual_cuts=({"start": 1.5, "end": 9.0},))
    with pytest.raises(pipeline.GenerationError, match="超出原片范围"):
        pipeline.generate(options)


def test_silence_switch_only_reports_candidates_until_confirmed(workflow, monkeypatch):
    items = [
        dict(id="silence-0.500-1.000", kind="静音", start=0.5, end=1.0, duration=0.5,
             saving=0.5, evidence={"peak_db": -70.0}, protect_reason="", deletable=True,
             needs_review=False, status="pending"),
        dict(id="silence-1.200-1.600", kind="轻声人声", start=1.2, end=1.6, duration=0.4,
             saving=0.4, evidence={"peak_db": -20.0},
             protect_reason="停顿内有明显的人声能量，可能是轻声口播或气口。",
             deletable=False, needs_review=True, status="pending"),
    ]
    monkeypatch.setattr(pipeline, "silence_candidates", lambda *a, **k: items)
    adapters = pipeline.PipelineAdapters(subtitle_builder=char_segments)
    reviewed = pipeline.generate(replace(workflow, trim_silence=True), adapters=adapters)
    assert reviewed["deletions"] == []
    assert [item["id"] for item in reviewed["silence_candidates"]] == [
        "silence-0.500-1.000", "silence-1.200-1.600"]
    assert reviewed["silence_candidates"][1]["protect_reason"]

    with pytest.raises(pipeline.GenerationError, match="已被保护"):
        pipeline.generate(replace(workflow, trim_silence=True,
                                 silence_ids=("silence-1.200-1.600",)), adapters=adapters)

    fake_cut(monkeypatch)
    applied = pipeline.generate(replace(workflow, trim_silence=True,
                                        silence_ids=("silence-0.500-1.000",)), adapters=adapters)
    assert applied["applied_silences"] == ["silence-0.500-1.000"]
    assert len(applied["deletions"]) == 1 and applied["expected_duration"] == 1.5


def test_silence_ids_need_the_switch(workflow):
    with pytest.raises(pipeline.GenerationError, match="无人声审阅"):
        pipeline.generate(replace(workflow, silence_ids=("silence-0.500-1.000",)))


def test_speed_and_transitions_share_one_timeline(workflow, monkeypatch):
    state = fake_cut(monkeypatch)
    options = replace(workflow, speed=2.0,
                      transitions=({"at": 1.0, "kind": "hard"},))
    adapters = pipeline.PipelineAdapters(subtitle_builder=char_segments)
    result = pipeline.generate(options, adapters=adapters)
    assert state["kwargs"]["speed"] == 2.0
    assert result["expected_duration"] == 1.0
    assert result["plan"]["speed"] == 2.0 and len(result["plan"]["segments"]) == 1


def test_only_accepted_candidates_are_applied(workflow, monkeypatch):
    fake_cut(monkeypatch)
    items = (
        dict(type="cut", start=0.2, end=0.4, quote="你", reason="重复"),
        dict(type="cut", start=1.2, end=1.5, quote="尾巴", reason="多余"),
        dict(type="cut", start=1.6, end=1.8, quote="再看", reason="多余"),
        dict(type="correction", start=0.7, end=1.1, quote="好", text="号"),
    )
    decisions = (dict(id="cut-0.200-0.400", decision="accepted"),
                 dict(id="cut-1.200-1.500", decision="rejected"),
                 dict(id="correction-0.700-1.100", decision="accepted"))
    adapters = pipeline.PipelineAdapters(subtitle_builder=char_segments)
    result = pipeline.generate(replace(workflow, candidates=items, decisions=decisions),
                               adapters=adapters)
    assert [row["candidate_id"] for row in result["deletions"]] == ["cut-0.200-0.400"]
    assert [row["decision"] for row in result["candidates"]] == [
        "accepted", "accepted", "rejected", "pending"]
    assert result["applied_corrections"] == [
        dict(id="correction-0.700-1.100", cue=2, before="好", after="号")]
    # 仅纠字：时间轴一个毫秒都不动。
    rows = json.loads(Path(result["subtitles"]).read_text(encoding="utf-8"))
    assert [row["start"] for row in rows] == [0.2, 0.5]
    assert [row["end"] for row in rows] == [0.5, 0.9]


def test_rejected_candidate_cannot_enter_through_another_entry(workflow, monkeypatch):
    fake_cut(monkeypatch)
    items = (dict(type="cut", start=0.3, end=0.8, quote="你", reason="多余"),)
    decisions = (dict(id="cut-0.300-0.800", decision="rejected"),)
    options = replace(workflow, candidates=items, decisions=decisions,
                      manual_cuts=({"start": 0.4, "end": 0.6},))
    adapters = pipeline.PipelineAdapters(subtitle_builder=char_segments)
    result = pipeline.generate(options, adapters=adapters)
    assert result["deletions"] == []
    assert result["blocked"] and result["expected_duration"] == 2.0
    assert any("已拒绝的候选区间" in warning for warning in result["warnings"])


def test_broken_candidate_contracts_never_touch_the_video(workflow, monkeypatch):
    monkeypatch.setattr("videocut.editor.cut_video", lambda *a, **k: pytest.fail("must not cut"))
    monkeypatch.setattr(pipeline, "transcribe_with_cache",
                        lambda *a, **k: pytest.fail("must not transcribe"))
    adapters = pipeline.PipelineAdapters(subtitle_builder=char_segments)
    duplicate = (dict(id="same", type="cut", start=0.2, end=0.4),
                 dict(id="same", type="chapter", start=0.5, end=0.9, text="标题"))
    with pytest.raises(pipeline.GenerationError, match="ID 重复"):
        pipeline.generate(replace(workflow, candidates=duplicate), adapters=adapters)
    with pytest.raises(pipeline.GenerationError, match="超出原片范围"):
        pipeline.generate(replace(workflow, candidates=(
            dict(type="cut", start=1.5, end=9.0),)), adapters=adapters)
    with pytest.raises(pipeline.GenerationError, match="未知的候选 ID"):
        pipeline.generate(replace(workflow, candidates=(), decisions=(
            dict(id="cut-0.200-0.400", decision="accepted"),)), adapters=adapters)
    with pytest.raises(pipeline.GenerationError, match="已有决定"):
        pipeline.generate(replace(workflow, candidates=(
            dict(type="cut", start=0.2, end=0.4),), decisions=(
            dict(id="cut-0.200-0.400", decision="accepted"),
            dict(id="cut-0.200-0.400", decision="accepted"))), adapters=adapters)


def test_card_is_flagged_for_review_when_its_quote_is_cut(workflow, monkeypatch):
    fake_cut(monkeypatch)
    items = (dict(type="cut", start=0.2, end=0.4, quote="你"),
             dict(type="chapter", start=0.25, end=0.45, quote="你", text="开场"))
    decisions = (dict(id="cut-0.200-0.400", decision="accepted"),
                 dict(id="chapter-0.250-0.450", decision="accepted"))
    adapters = pipeline.PipelineAdapters(subtitle_builder=char_segments)
    result = pipeline.generate(replace(workflow, candidates=items, decisions=decisions),
                               adapters=adapters)
    cards = json.loads(Path(result["card_review"]).read_text(encoding="utf-8"))
    assert cards[0]["needs_review"] is True and "复核" in cards[0]["review_reason"]
    assert any("章节" in warning for warning in result["warnings"])
