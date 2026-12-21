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
    [SubtitleSegment(1, 0, 3, "越界")],
    [SubtitleSegment(1, float("nan"), 1, "错误")],
    [SubtitleSegment(1, 0, 1, "")],
])
def test_invalid_timeline_is_rejected(segments):
    with pytest.raises(ValueError):
        pipeline.canonical_segments(segments, 2)


def test_overlapping_subtitles_are_allowed():
    segments = [SubtitleSegment(1, 0, 1.5, "一"), SubtitleSegment(2, 1, 2, "二")]
    assert [s.text for s in pipeline.canonical_segments(segments, 2)] == ["一", "二"]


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
