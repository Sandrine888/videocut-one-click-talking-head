"""Actual FFmpeg export checks; ASR is isolated in separate real smoke runs."""
import json
from pathlib import Path
import shutil

import pytest

from videocut import pipeline
from videocut.media import (inspect_media, MediaError, run_process, silence_candidates, tool,
                            verified_silences)
from videocut.transcribe import CharTimestamp, TranscriptResult

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                                reason="FFmpeg and FFprobe required")


@pytest.fixture
def real_video(tmp_path):
    path = tmp_path / "中文 口播's.mov"
    run_process([tool("ffmpeg"), "-hide_banner", "-y",
                 "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=3",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=3",
                 "-c:v", "libx264", "-c:a", "pcm_s16le", path])
    return path


def fake_transcript(path, **kwargs):
    return TranscriptResult(str(path), "你好", 3.0,
                            [CharTimestamp("你", .2, .5), CharTimestamp("好", .5, .9)])


def test_actual_non_aac_export_preserves_size_and_duration(real_video, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "transcribe_with_cache", fake_transcript)
    result = pipeline.generate(pipeline.GenerateOptions(str(real_video), str(tmp_path / "输出's")))
    output = result["output_media"]
    assert output["video_codec"] == "h264" and output["audio_codec"] == "aac"
    assert (output["width"], output["height"]) == (320, 180)
    assert abs(output["duration"] - 3.0) <= .05
    assert all(result["integration"].values())
    assert result["completion_level"] == "integrated"
    report = json.loads(Path(result["checks"]).read_text(encoding="utf-8"))
    assert report["owner"].startswith("E 自检")
    assert result["quality_status"] == "partial"
    assert next(c for c in report["checks"] if c["category"] == "输出完整")["status"] == "passed"
    assert json.loads(Path(result["effect_report"]).read_text(encoding="utf-8"))["ok"]
    # Decode both streams, not only the container header.
    run_process([tool("ffmpeg"), "-v", "error", "-i", result["video"], "-f", "null", "-"])


def test_rotation_metadata_is_respected(real_video, tmp_path, monkeypatch):
    rotated = tmp_path / "竖屏.mov"
    run_process([tool("ffmpeg"), "-y", "-display_rotation:v:0", "90",
                 "-i", real_video, "-c", "copy", rotated])
    assert inspect_media(rotated)["direction"] == "竖屏"
    monkeypatch.setattr(pipeline, "transcribe_with_cache", fake_transcript)
    result = pipeline.generate(pipeline.GenerateOptions(str(rotated), str(tmp_path / "results")))
    assert (result["output_media"]["width"], result["output_media"]["height"]) == (180, 320)


def test_invalid_file_has_clear_media_failure(tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a movie")
    with pytest.raises(MediaError):
        inspect_media(bad)


def test_audio_detector_does_not_infer_silence_from_no_asr_text(real_video):
    assert verified_silences(str(real_video), 3.0) == []


def test_pipeline_fit_landscape_to_portrait_updates_subtitles_and_verify(real_video, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "transcribe_with_cache", fake_transcript)
    result = pipeline.generate(pipeline.GenerateOptions(
        str(real_video), str(tmp_path / "fit-out"),
        target_orientation="portrait", fit_mode="auto",
    ))
    output = result["output_media"]
    assert (output["width"], output["height"]) == (1080, 1920)
    assert output["video_codec"] == "h264" and output["audio_codec"] == "aac"
    assert abs(output["duration"] - 3.0) <= 0.1
    # 16:9 -> 9:16 裁切窗仅 31.6% < 头肩保守区 38%，auto 自动回退 pad 不切头肩
    assert result["fit"] and result["fit"]["mode"] == "pad" and result["fit"]["subject_kept"]
    assert Path(result["fit_report"]).is_file()
    sub_report = json.loads(Path(result["subtitle_report"]).read_text(encoding="utf-8"))
    assert sub_report["policy"]["orientation"] == "portrait"
    assert sub_report["policy"]["max_chars_per_line"] == 16
    layout = json.loads(Path(result["layout_report"]).read_text(encoding="utf-8"))
    assert layout["style"]["orientation"] == "portrait"
    checks = json.loads(Path(result["checks"]).read_text(encoding="utf-8"))
    assert next(c for c in checks["checks"] if c["category"] == "输出完整")["status"] == "passed"
    assert Path(result["text_review"]).is_file()
    run_process([tool("ffmpeg"), "-v", "error", "-i", result["video"], "-f", "null", "-"])

    # blurpad 柔和模糊背景 + 校对字幕快速重烧录（免重新识别）
    blur = pipeline.generate(pipeline.GenerateOptions(
        str(real_video), str(tmp_path / "fit-out"),
        target_orientation="portrait", fit_mode="blurpad",
    ))
    assert blur["fit"]["mode"] == "blurpad" and blur["fit"]["subject_kept"]
    assert (blur["output_media"]["width"], blur["output_media"]["height"]) == (1080, 1920)
    monkeypatch.setattr(pipeline, "transcribe_with_cache",
                        lambda *a, **k: pytest.fail("reburn must not re-run ASR"))
    reburned = pipeline.generate(pipeline.GenerateOptions(
        str(real_video), str(tmp_path / "fit-out"),
        reburn_task=blur["task_id"],
        edited_subtitles=({"index": 1, "start": 0.2, "end": 0.9, "text": "拂过枯木生芽。"},),
    ))
    assert reburned["cache_hit"] is True
    assert (reburned["output_media"]["width"], reburned["output_media"]["height"]) == (1080, 1920)
    assert "拂过枯木生芽。" in Path(reburned["srt"]).read_text(encoding="utf-8")
    run_process([tool("ffmpeg"), "-v", "error", "-i", reburned["video"], "-f", "null", "-"])


def test_pipeline_rejects_fit_without_target_orientation(real_video, tmp_path):
    with pytest.raises(pipeline.GenerationError, match="目标画幅"):
        pipeline.generate(pipeline.GenerateOptions(
            str(real_video), str(tmp_path / "bad-fit"), fit_mode="auto",
        ))


@pytest.fixture
def gapped_video(tmp_path):
    """One second of tone, two seconds of digital silence, one second of tone."""
    path = tmp_path / "gap.mov"
    run_process([tool("ffmpeg"), "-hide_banner", "-y",
                 "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=4",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=1",
                 "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=2",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=1",
                 "-filter_complex", "[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]",
                 "-map", "0:v", "-map", "[a]",
                 "-c:v", "libx264", "-c:a", "pcm_s16le", path])
    return path


def test_silence_candidate_reports_evidence_and_saving(gapped_video):
    items = silence_candidates(str(gapped_video), 4.0)
    assert len(items) == 1
    item = items[0]
    assert item["kind"] == "静音" and item["deletable"] is True
    assert (item["start"], item["end"]) == (1.25, 2.75)
    assert item["saving"] == 1.5 and item["duration"] == 1.5
    assert item["detected_start"] == 1.0 and item["detected_end"] == 3.0
    assert item["evidence"]["probed"] and item["evidence"]["peak_db"] <= -40


def test_silence_candidate_protects_recognized_speech(gapped_video):
    item = silence_candidates(str(gapped_video), 4.0, protected=[(1.5, 2.0)])[0]
    assert item["kind"] == "轻声人声" and item["deletable"] is False
    assert "原话" in item["protect_reason"]


def test_silence_candidate_falls_back_to_conservative_bounds(gapped_video, monkeypatch):
    from videocut import media
    monkeypatch.setattr(media, "_probe_span", lambda *a, **k: None)
    item = silence_candidates(str(gapped_video), 4.0)[0]
    assert item["evidence"] == {"probed": False} and item["needs_review"] is True
    assert (item["start"], item["end"]) == (1.25, 2.75)
    assert "保守边界" in item["protect_reason"]


def test_probe_failure_still_protects_recognized_speech(gapped_video, monkeypatch):
    from videocut import media
    monkeypatch.setattr(media, "_probe_span", lambda *a, **k: None)
    item = silence_candidates(str(gapped_video), 4.0, protected=[(1.5, 2.0)])[0]
    assert item["deletable"] is False
    assert "原话" in item["protect_reason"]


def test_export_without_visible_subtitles_keeps_audio_and_video(real_video, tmp_path, monkeypatch):
    from videocut.output.local import SubtitleSegment
    monkeypatch.setattr(pipeline, "transcribe_with_cache", fake_transcript)
    adapters = pipeline.PipelineAdapters(
        subtitle_builder=lambda t, c: [SubtitleSegment(1, .2, .9, "")])
    result = pipeline.generate(pipeline.GenerateOptions(
        str(real_video), str(tmp_path / "empty"), allow_empty_subtitles=True), adapters=adapters)
    assert result["visible_subtitles"] == 0
    assert Path(result["srt"]).read_text(encoding="utf-8") == ""
    assert result["output_media"]["video_codec"] == "h264"
    assert result["output_media"]["audio_codec"] == "aac"
    run_process([tool("ffmpeg"), "-v", "error", "-i", result["video"], "-f", "null", "-"])


def test_speed_and_crossfade_render_matches_the_planned_duration(real_video, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "transcribe_with_cache", fake_transcript)
    fast = pipeline.generate(pipeline.GenerateOptions(
        str(real_video), str(tmp_path / "fast"), speed=2.0))
    assert abs(fast["expected_duration"] - 1.5) <= 0.01
    assert abs(fast["output_media"]["duration"] - 1.5) <= 0.1

    crossed = pipeline.generate(pipeline.GenerateOptions(
        str(real_video), str(tmp_path / "cross"),
        manual_cuts=({"start": 1.0, "end": 2.0},),
        transitions=({"at": 2.0, "kind": "xfade", "duration_ms": 200},)))
    # 3 秒 − 1 秒删除 − 0.2 秒交叉淡化重叠，重叠只计一次。
    assert abs(crossed["expected_duration"] - 1.8) <= 0.01
    assert abs(crossed["output_media"]["duration"] - 1.8) <= 0.1
    run_process([tool("ffmpeg"), "-v", "error", "-i", crossed["video"], "-f", "null", "-"])
