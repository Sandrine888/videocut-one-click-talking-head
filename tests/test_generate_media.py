"""Actual FFmpeg export checks; ASR is isolated in separate real smoke runs."""
import json
from pathlib import Path
import shutil

import pytest

from videocut import pipeline
from videocut.media import inspect_media, MediaError, run_process, tool, verified_silences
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
        edited_subtitles=(
            {"index": 1, "start": 0.2, "end": 0.9, "text": "拂过枯木生芽。"},
            {"index": 2, "start": 0.4, "end": 1.2, "text": "重叠测试。"},
        ),
    ))
    assert reburned["cache_hit"] is True
    assert (reburned["output_media"]["width"], reburned["output_media"]["height"]) == (1080, 1920)
    srt = Path(reburned["srt"]).read_text(encoding="utf-8")
    assert "拂过枯木生芽。" in srt and "重叠测试。" in srt
    run_process([tool("ffmpeg"), "-v", "error", "-i", reburned["video"], "-f", "null", "-"])


def test_pipeline_rejects_fit_without_target_orientation(real_video, tmp_path):
    with pytest.raises(pipeline.GenerationError, match="目标画幅"):
        pipeline.generate(pipeline.GenerateOptions(
            str(real_video), str(tmp_path / "bad-fit"), fit_mode="auto",
        ))
