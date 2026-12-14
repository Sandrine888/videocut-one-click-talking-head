# -*- coding: utf-8 -*-
"""把语音识别结果直接转成易读 SRT，不依赖视频重新转码。

这个入口面向三类调用：

1. 已经有 ``transcript.json``，只想补一份可读字幕；
2. 旧 ``cut`` 流程仍在使用 ``output.local.generate_srt``；
3. 网页/主流程之外的脚本化批处理。

断句、标点、术语保护、每行字数、阅读速度都由
``videocut.subtitle_segmentation``（C）负责；本模块只做
「转录 JSON -> TranscriptResult -> SRT + 报告」的装配。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .output.local import SubtitleSegment, format_srt_time
from .subtitle_style import load_template
from .team_adapters import build_subtitles
from .transcribe import CharTimestamp, TranscriptResult


def transcript_from_dict(data: Mapping[str, Any]) -> TranscriptResult:
    """读取项目 ``transcript.json`` / ``mapped_transcript.json`` 的通用字段。"""
    raw_chars = data.get("chars")
    if not isinstance(raw_chars, list) or not raw_chars:
        raise ValueError("transcript JSON 缺少非空 chars 数组。")
    chars: list[CharTimestamp] = []
    for position, item in enumerate(raw_chars):
        if not isinstance(item, Mapping):
            raise ValueError(f"chars[{position}] 不是对象。")
        char = item.get("char", item.get("text"))
        if not isinstance(char, str) or len(char) != 1:
            raise ValueError(f"chars[{position}] 的 char 必须是单个字符。")
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"chars[{position}] 的 start/end 无效。") from exc
        if start < 0 or end <= start:
            raise ValueError(f"chars[{position}] 的时间范围无效。")
        chars.append(CharTimestamp(char, round(start, 3), round(end, 3)))
    full_text = data.get("full_text") or data.get("text") or "".join(c.char for c in chars)
    duration = data.get("duration")
    if duration is None:
        duration = chars[-1].end
    try:
        duration = float(duration)
    except (TypeError, ValueError) as exc:
        raise ValueError("transcript JSON 的 duration 无效。") from exc
    if duration <= 0:
        raise ValueError("transcript JSON 的 duration 必须大于 0。")
    return TranscriptResult(
        video_file=str(data.get("video_file", "")),
        full_text=str(full_text),
        duration=round(duration, 3),
        chars=chars,
    )


def transcript_from_json(path: str | Path) -> TranscriptResult:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, Mapping):
        raise ValueError("transcript JSON 顶层必须是对象。")
    return transcript_from_dict(data)


def write_srt(segments: Iterable[SubtitleSegment], path: str | Path) -> str:
    blocks = []
    for segment in segments:
        blocks.append(
            f"{segment.index}\n"
            f"{format_srt_time(segment.start)} --> {format_srt_time(segment.end)}\n"
            f"{segment.text}\n"
        )
    Path(path).write_text("\n".join(blocks), encoding="utf-8")
    return str(path)


def render_readable_srt(
    transcript: TranscriptResult,
    output_path: str | Path,
    *,
    width: int = 720,
    height: int = 1280,
    template: Mapping[str, Any] | None = None,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    """把转录结果渲染为可读 SRT，并返回 C 的校验/统计报告。

    不读取视频、不转码、不改时间轴；调用方传入的 transcript 应已经是最终
    时间轴（剪辑后的 ``mapped_transcript.json`` 也可以直接传入）。
    """
    if width <= 0 or height <= 0:
        raise ValueError("width/height 必须为正数。")
    template = dict(template or load_template())
    segments, report = build_subtitles(transcript, template, {"width": int(width), "height": int(height)})
    srt = write_srt(segments, output_path)
    payload = {
        "schema_version": 1,
        "srt": srt,
        "cue_count": len(segments),
        "orientation": "portrait" if height >= width else "landscape",
        "width": int(width),
        "height": int(height),
        "validation": report["validation"],
        "stats": report["stats"],
        "cues": report["cues"],
    }
    if report_path is not None:
        Path(report_path).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return payload


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="videocut.readable", description="转录 JSON -> 易读 SRT")
    parser.add_argument("transcript_json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", default=None)
    parser.add_argument("--width", type=int, default=720)
    parser.add_argument("--height", type=int, default=1280)
    args = parser.parse_args(argv)
    payload = render_readable_srt(
        transcript_from_json(args.transcript_json),
        args.out,
        width=args.width,
        height=args.height,
        report_path=args.report,
    )
    print(json.dumps({key: payload[key] for key in ("srt", "cue_count", "orientation")},
                     ensure_ascii=False))
    return 0 if payload["validation"]["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
