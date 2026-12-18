"""Real FFmpeg fixtures plus deterministic detector and geometry checks."""
import shutil

import pytest

from videocut import framing, quality
from videocut.media import inspect_media, render_video, run_process, tool

ffmpeg = pytest.mark.skipif(not all(map(shutil.which, ("ffmpeg", "ffprobe"))),
                            reason="requires FFmpeg")


def test_10bit_sdr_and_fractional_cfr_are_not_converted():
    plan = quality.video_plan(dict(transfer="bt709", pixel_format="yuv420p10le",
                                    nominal_rate="30000/1001", fps=30000/1001))
    assert plan["filters"] == []


def test_lcm_is_not_an_export_rate():
    assert quality.video_plan(dict(nominal_rate="90000/1", fps=29.98))["cfr"] == "30000/1001"


def source(tmp_path, *, hdr=None, silent=False, vfr=False):
    src = tmp_path / "原片.mov"
    audio = "anullsrc=r=48000:cl=mono:d=4" if silent else "sine=f=421:r=48000:d=4"
    options = []
    if hdr:
        options.extend(["-pix_fmt", "yuv420p10le", "-color_primaries", "bt2020",
                        "-colorspace", "bt2020nc", "-color_trc", hdr,
                        "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:"
                        f"colorspace=bt2020nc:color_trc={hdr}"])
    if vfr:
        options.extend(["-vf", "select='lt(t,2)+mod(n,2)'", "-fps_mode", "vfr"])
    run_process([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                 "testsrc2=s=320x180:r=30:d=4", "-f", "lavfi", "-i", audio,
                 "-c:v", "libx264", *options, "-c:a", "aac", src])
    sub = tmp_path / "test.srt"
    sub.write_text("1\n00:00:00,120 --> 00:00:01,200\nTest\n", encoding="utf-8")
    return src, sub, tmp_path / "final.mp4"


@ffmpeg
@pytest.mark.parametrize("hdr", ["smpte2084", "arib-std-b67"])
def test_hdr_mapping_before_edit_and_at_export(tmp_path, hdr):
    src, sub, out = source(tmp_path, hdr=hdr)
    plan = quality.video_plan(inspect_media(src))
    assert plan["hdr_to_sdr"]
    prepared = quality.prepare_for_edit(src, tmp_path / "prepared.mkv", plan)
    assert inspect_media(prepared)["transfer"] == "bt709"
    render_video(src, sub, out)
    info = inspect_media(out)
    assert (info["transfer"], info["primaries"], info["matrix"]) == ("bt709",)*3
    assert info["pixel_format"] == "yuv420p"
    assert abs(info["duration"] - 4) < .05


@ffmpeg
def test_vfr_audio_and_denoising(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDEOCUT_AUDIO", "denoise")
    src, sub, out = source(tmp_path, vfr=True)
    result = render_video(src, sub, out)
    assert result["audio"]["filters"][0].startswith("afftdn")
    assert result["video"]["cfr"]
    info = inspect_media(out)
    assert abs(info["duration"] - 4) < .05
    assert abs(quality.rate(info["nominal_rate"]) - info["fps"]) < .001
    pts = run_process([tool("ffprobe"), "-v", "error", "-select_streams", "V:0",
                       "-show_entries", "packet=pts", "-of", "csv=p=0", out]).stdout
    times = sorted(int(t) for t in pts.splitlines())
    assert len({b-a for a, b in zip(times, times[1:])}) == 1
    monkeypatch.setenv("VIDEOCUT_AUDIO", "normalize")
    assert abs(quality.audio_plan(out)["input_lufs"] + 16) < .6


@ffmpeg
def test_silent_track_and_audio_opt_out(tmp_path, monkeypatch):
    src, sub, out = source(tmp_path, silent=True)
    monkeypatch.setenv("VIDEOCUT_AUDIO", "normalize")
    assert render_video(src, sub, out)["audio"]["status"] == "silent_or_too_quiet"
    monkeypatch.setenv("VIDEOCUT_AUDIO", "original")
    assert quality.audio_plan("never opened")["filters"] == []


@ffmpeg
def test_loudnorm_does_not_extend_fractional_aac_tail(tmp_path):
    src, sub, out = source(tmp_path)
    short = tmp_path / "partial.mp4"
    run_process([tool("ffmpeg"), "-v", "error", "-i", src, "-t", "3.014",
                 "-af", "volume=5", "-ar", "16000", "-c:a", "aac", "-c:v", "libx264", short])
    result = render_video(short, sub, out, audio_mode="normalize")
    assert result["audio"]["status"] == "normalize"
    assert abs(inspect_media(short)["duration"] - inspect_media(out)["duration"]) < .025


def test_tracking_clamps_and_falls_back():
    face = (.17, .2, .31, .6)
    frames = [[face], [face], [], [(.22, .2, .36, .6)]]
    path, status = framing.tracking(frames, 640, 202)
    assert status == "tracked"
    assert all(0 <= x <= 438 and x % 2 == 0 for _, x in path)
    assert framing.tracking([[face, face]] * 5, 640, 202)[1] == "multiple_faces"
    assert framing.tracking([[], [], [face]], 640, 202)[1] == "low_coverage"
    assert framing.tracking([[face]] * 4, 640, 60)[1] == "too_close"


@ffmpeg
def test_dynamic_ffmpeg_pan(tmp_path, monkeypatch):
    from videocut.render.effects import fit_video
    src, _, out = source(tmp_path)
    frames = [[(.12 + i*.04, .3, .23 + i*.04, .6)] for i in range(12)]
    monkeypatch.setattr(framing, "detect", lambda *args: (frames, "detected"))
    plan = fit_video(str(src), str(out), (180, 320), "auto")
    assert plan["tracking"]["status"] == "tracked"
    assert plan["mode"] == "crop" and inspect_media(out)["height"] == 320
    assert abs(inspect_media(out)["duration"] - 4) < .05


def test_shadow_moves_with_face_safe_subtitle(tmp_path, monkeypatch):
    import pysubs2
    from videocut.subtitle_style import build_ass, SubtitleCue, load_style
    ass, _ = build_ass([SubtitleCue("1", 100, 900, "你好")], load_style(720, 1280))
    src = tmp_path / "source.ass"
    src.write_text(ass, encoding="utf-8")
    frames = [[(.25, .6, .75, .94)]] * 4
    monkeypatch.setattr(framing, "detect", lambda *args: (frames, "detected"))
    moved, report = framing.avoid_faces("test", src, dict(width=720, height=1280,
                                                         pixel_format="yuv420p"), tmp_path)
    assert report["moved"] == 1
    before, after = pysubs2.load(str(src)), pysubs2.load(str(moved))
    assert len(after) == len(before) == 2
    for a, b in zip(before, after):
        assert (a.start, a.end, a.text) == (b.start, b.end, b.text)
        assert b.marginv > 1280*.4


@ffmpeg
def test_packaged_model_loads_under_unicode_path(tmp_path, monkeypatch):
    pytest.importorskip("cv2")
    monkeypatch.delenv("VIDEOCUT_FACES", raising=False)
    model = tmp_path / "模型.onnx"
    shutil.copyfile(framing.MODEL, model)
    monkeypatch.setattr(framing, "MODEL", model)
    src, _, _ = source(tmp_path)
    frames, status = framing.detect(src, 320, 180)
    assert status == "no_face" and len(frames) == 12


@ffmpeg
def test_loudness_measures_synthesized_tracks(tmp_path):
    from videocut.studio import TRACK_IDS, score
    for track in TRACK_IDS:
        path = tmp_path / f"{track}.wav"
        score(path, track, seconds=8)
        value = quality.loudness(path)
        assert value is not None and -40 < value < -15  # 06a：不再是 -39 LUFS 以下的静音级


@ffmpeg
def test_loudness_tolerates_missing_or_silent(tmp_path):
    assert quality.loudness(tmp_path / "nope.wav") is None
    silent = tmp_path / "silence.wav"
    import wave
    with wave.open(str(silent), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(bytes(32000 * 2))
    assert quality.loudness(silent) is None
