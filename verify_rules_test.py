import json
import tempfile
from pathlib import Path

from videocut.pipeline import validate_quality_report
from videocut.verify import verify

d = Path(tempfile.mkdtemp())
srt = d / "subtitles.srt"
srt.write_text("1\n00:00:00,500 --> 00:00:02,000\nhello\n", encoding="utf-8")
segs = d / "subtitles.json"
segs.write_text(json.dumps([{"index": 1, "start": 0.5, "end": 2.0, "text": "hello"}]), encoding="utf-8")
video = d / "final.mp4"
video.write_bytes(b"x")

base = dict(
    task_id="t", task_dir=str(d), srt=str(srt), subtitles=str(segs), video=str(video),
    output_media={"duration": 2.0, "width": 720, "height": 1280,
                  "video_codec": "h264", "audio_codec": "aac", "fps": 30},
    input_media={"duration": 2.0, "width": 720, "height": 1280},
    integration={"D": False}, elapsed_seconds=10.0,
    stage_seconds={"a": 1, "b": 2, "c": 3, "d": 4}, warnings=[],
)

cases = {
    "全零": ({"missing_punctuation": 0, "too_many_lines": 0, "line_over_limit": 0,
              "reading_speed_over": 0, "overlap": 0}, True),
    "缺标点27条": ({"missing_punctuation": 27, "too_many_lines": 0, "line_over_limit": 0,
                    "reading_speed_over": 0, "overlap": 0}, False),
    "超两行3条": ({"missing_punctuation": 0, "too_many_lines": 3, "line_over_limit": 0,
                   "reading_speed_over": 0, "overlap": 0}, False),
    "语速超2条": ({"missing_punctuation": 0, "too_many_lines": 0, "line_over_limit": 0,
                   "reading_speed_over": 2, "overlap": 0}, False),
}

for name, (counts, ok) in cases.items():
    path = d / f"sr_{name}.json"
    path.write_text(json.dumps({"validation": {"ok": ok, "counts": counts, "cue_count": 1}},
                               ensure_ascii=False), encoding="utf-8")
    report = verify(dict(base, subtitle_report=str(path)))
    seg = report["checks"][1]
    speed = report["checks"][5]
    print(f"{name}: 断句与标点={seg['status']} | {seg['message']}")
    print(f"    details={seg['details']}")
    print(f"    速度与可靠性={speed['status']} | {speed['message'][:40]}")
    print(f"    overall={validate_quality_report(report)}")
