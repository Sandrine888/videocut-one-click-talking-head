"""E 交付：成片质量自检（预览/下载之后的把关环节）。

流程跑完后 B 会用本模块的结果覆盖 checks.json 里的占位状态。
入口签名与返回契约见 ``videocut/pipeline.py`` 的 ``PipelineAdapters.verifier``
与 ``validate_quality_report``：必须返回六类、不重复、状态封闭的报告对象。

本模块只读任务目录里已经落盘的文件，不重新转写、不重新渲染，
因此可以随时对历史任务重跑一遍自检。
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

CHECK_CATEGORIES = ("字幕准确", "断句与标点", "同步与时间轴", "视觉与动效", "输出完整", "速度与可靠性")

SENTENCE_END = "。！？!?…；;：:"
OPENERS = ("呃", "嗯", "啊", "那个", "然后", "就是")
TIME_TOLERANCE = 0.002

_TIMECODE = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")
_ARROW = "-->"


# ---------------------------------------------------------------- 基础读取

def _read_json(path):
    if not path:
        return None
    target = Path(path)
    if not target.is_file():
        return None
    try:
        return json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _seconds(text):
    match = _TIMECODE.search(text)
    if not match:
        return None
    hour, minute, second, fraction = match.groups()
    return (int(hour) * 3600 + int(minute) * 60 + int(second)
            + int(fraction.ljust(3, "0")) / 1000)


def read_srt(path):
    """把 SRT 读成 [{start, end, text}]，不依赖第三方库。"""
    target = Path(path)
    if not target.is_file():
        return []
    blocks, current = [], []
    for line in target.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if line.strip():
            current.append(line)
            continue
        if current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)

    cues = []
    for block in blocks:
        index = next((position for position, line in enumerate(block) if _ARROW in line), None)
        if index is None:
            continue
        head, _, tail = block[index].partition(_ARROW)
        start, end = _seconds(head), _seconds(tail)
        if start is None or end is None:
            continue
        cues.append({"start": start, "end": end,
                     "text": "\n".join(block[index + 1:]).strip()})
    return cues


def _flat(text):
    return "".join(str(text).split())


def _num(value):
    """坏数据不该让整份报告崩掉：转不成有限数字就返回 None。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _style_of(result):
    """A 的排版报告里的 style；没有就退回 PRD 默认值。"""
    report = _read_json(result.get("layout_report"))
    style = (report or {}).get("style") if isinstance(report, dict) else None
    media = result.get("output_media") or result.get("input_media") or {}
    portrait = (media.get("height") or 0) >= (media.get("width") or 0)
    return {
        "max_chars": int((style or {}).get("max_chars") or (16 if portrait else 22)),
        "max_lines": int((style or {}).get("max_lines") or 2),
        "fade_in_ms": (style or {}).get("fade_in_ms"),
    }, report


def _check(category, status, message, details=()):
    return {"category": category, "status": status, "message": message,
            "details": list(details)[:5]}


# ---------------------------------------------------------------- 六条检查

def _check_text(result, srt_cues, segments):
    if not srt_cues:
        return _check("字幕准确", "not_tested", "没有读到 SRT，无法比对成片字幕。")
    if not segments:
        return _check("字幕准确", "not_tested", "没有读到 subtitles.json，无法比对字幕文本。")

    problems = []
    if len(srt_cues) != len(segments):
        problems.append(f"条数不一致：SRT {len(srt_cues)} 条，清单 {len(segments)} 条")
    for position, (cue, segment) in enumerate(zip(srt_cues, segments), start=1):
        if _flat(cue["text"]) != _flat(segment.get("text", "")):
            problems.append(f"第 {position} 条文本不一致：{_flat(cue['text'])[:12]} / "
                            f"{_flat(segment.get('text', ''))[:12]}")
    blank = [position for position, cue in enumerate(srt_cues, start=1) if not cue["text"]]
    if blank:
        problems.append(f"空字幕 {len(blank)} 条：{blank[:5]}")
    if problems:
        return _check("字幕准确", "failed", "SRT 与字幕清单对不上，需先修字幕再发布。", problems)
    return _check("字幕准确", "passed",
                  f"{len(srt_cues)} 条字幕的文本与清单逐条一致。")


def _check_segmentation(result, srt_cues, segments, style):
    cues = segments or [{"text": cue["text"]} for cue in srt_cues]
    if not cues:
        return _check("断句与标点", "not_tested", "没有字幕，无法检查断句与标点。")

    no_end, too_long, opener = [], [], []
    for position, cue in enumerate(cues, start=1):
        text = str(cue.get("text", "")).strip()
        if not text:
            continue
        if text[-1] not in SENTENCE_END:
            no_end.append(position)
        lines = [line for line in text.split("\n") if line.strip()]
        if len(lines) > style["max_lines"] or any(len(line) > style["max_chars"] for line in lines):
            too_long.append(f"第 {position} 条 {len(lines)} 行 / 最长 "
                            f"{max((len(line) for line in lines), default=0)} 字")
        if text.startswith(OPENERS):
            opener.append(position)

    ratio = len(no_end) / max(len(cues), 1)
    if too_long:
        return _check("断句与标点", "failed",
                      f"有 {len(too_long)} 条字幕超出每行 {style['max_chars']} 字或超过 "
                      f"{style['max_lines']} 行。", too_long + [f"缺句末标点 {len(no_end)} 条"])
    if ratio >= 0.8:
        return _check("断句与标点", "failed",
                      f"{len(no_end)}/{len(cues)} 条字幕没有句末标点，读起来像流水账。",
                      [f"第 {position} 条" for position in no_end])
    if no_end or opener:
        return _check("断句与标点", "partial",
                      f"缺句末标点 {len(no_end)} 条，语气词开头 {len(opener)} 条。",
                      [f"第 {position} 条" for position in no_end[:3]])
    return _check("断句与标点", "passed",
                  f"{len(cues)} 条字幕都有句末标点，行数与字数在上限内。")


def _check_timeline(result, srt_cues, segments):
    if not srt_cues or not segments:
        return _check("同步与时间轴", "not_tested", "缺少 SRT 或字幕清单，无法核对时间轴。")

    problems = []
    if len(srt_cues) != len(segments):
        problems.append("条数不一致，时间轴无法逐条对照")
    for position, (cue, segment) in enumerate(zip(srt_cues, segments), start=1):
        start, end = _num(segment.get("start")), _num(segment.get("end"))
        if start is None or end is None:
            problems.append(f"第 {position} 条缺少可用的开始/结束时间")
            continue
        if abs(cue["start"] - start) > TIME_TOLERANCE or abs(cue["end"] - end) > TIME_TOLERANCE:
            problems.append(f"第 {position} 条时间与清单不一致")

    previous_end = None
    for position, segment in enumerate(segments, start=1):
        start, end = _num(segment.get("start")), _num(segment.get("end"))
        if start is None or end is None:
            continue
        if end <= start:
            problems.append(f"第 {position} 条结束时间不晚于开始时间")
        if previous_end is not None and start < previous_end - TIME_TOLERANCE:
            problems.append(f"第 {position} 条与上一条重叠")
        previous_end = max(previous_end if previous_end is not None else 0.0, end)

    duration = _num((result.get("output_media") or {}).get("duration"))
    last = _num(segments[-1].get("end")) if segments else None
    if duration is not None and last is not None and last > duration + 0.05:
        problems.append(f"最后一条结束于 {last:.2f}s，超过成片时长 {duration:.2f}s")

    if problems:
        return _check("同步与时间轴", "failed", "时间轴存在错位或重叠。", problems)
    return _check("同步与时间轴", "passed",
                  f"{len(srt_cues)} 条字幕时间与清单一致，无重叠、无越界。")


def _check_visual(result, style, layout_report):
    integration = result.get("integration") or {}
    effect_report = _read_json(result.get("effect_report"))
    details = []
    status = "passed"

    fade = _num(style.get("fade_in_ms"))
    if fade is None:
        details.append("没有排版报告，淡入时长无法核对")
        status = "partial"
    elif not 80 <= fade <= 150:
        details.append(f"淡入 {fade:g} 毫秒，不在 80~150 区间")
        status = "failed"

    if isinstance(layout_report, dict) and layout_report.get("ok") is False:
        details.append(f"A 的排版检查未通过：{layout_report.get('failed_cues')} 条越界")
        status = "failed"

    if not integration.get("D"):
        details.append("D 的动效模块未接入，成片是静态字幕")
        status = "failed" if status == "failed" else "partial"
    elif effect_report is None:
        details.append("接了 D，但找不到动效契约报告")
        status = "partial"
    elif effect_report.get("ok") is False:
        details.append(f"D 的契约检查未通过：{len(effect_report.get('issues') or [])} 项")
        status = "failed"

    message = {"passed": "淡入时长与动效都在约定范围内。",
               "partial": "能看到静版字幕；动效相关的几项仍待核验。",
               "failed": "视觉或动效存在不符合约定的项。"}[status]
    return _check("视觉与动效", status, message, details)


def _check_output(result):
    video = result.get("video")
    srt = result.get("srt")
    output_media = result.get("output_media") or {}
    input_media = result.get("input_media") or {}
    problems = []

    video_path = Path(video) if video else None
    if not video_path or not video_path.is_file() or video_path.stat().st_size == 0:
        problems.append("成片文件不存在或为空")
    srt_path = Path(srt) if srt else None
    if not srt_path or not srt_path.is_file() or srt_path.stat().st_size == 0:
        problems.append("SRT 文件不存在或为空")
    if output_media.get("video_codec") != "h264":
        problems.append(f"视频编码是 {output_media.get('video_codec')}，不是 H.264")
    if output_media.get("audio_codec") != "aac":
        problems.append(f"音频编码是 {output_media.get('audio_codec')}，不是 AAC")
    if output_media.get("width") != input_media.get("width") \
            or output_media.get("height") != input_media.get("height"):
        problems.append("画幅与原片不一致")
    out_duration, in_duration = _num(output_media.get("duration")), _num(input_media.get("duration"))
    if out_duration is not None and in_duration is not None:
        tolerance = max(1.0 / (_num(output_media.get("fps")) or 30), 0.05) + 0.001
        if abs(out_duration - in_duration) > tolerance:
            problems.append("时长与原片不一致")

    if problems:
        return _check("输出完整", "failed", "成片或 SRT 不满足可直接发布的条件。", problems)
    return _check("输出完整", "passed",
                  "MP4 为 H.264＋AAC，画幅与时长与原片一致，SRT 可单独下载。")


def _check_speed(result):
    elapsed = _num(result.get("elapsed_seconds"))
    duration = _num((result.get("output_media") or {}).get("duration"))
    warnings = result.get("warnings") or []
    details = [str(item) for item in warnings]

    if not elapsed or not duration:
        return _check("速度与可靠性", "not_tested", "缺少耗时或时长记录，无法判断处理速度。")
    ratio = elapsed / duration
    message = f"处理 {duration:.1f} 秒片子用了 {elapsed:.1f} 秒，约 {ratio:.1f} 倍时长"
    if ratio <= 4:
        status = "passed"
    elif ratio <= 8:
        status = "partial"
    else:
        status = "failed"
    if warnings and status == "passed":
        status = "partial"
        message += "；有未接入模块的提醒，属联调状态"
    if status == "passed":
        message += "，字幕后即可发布。"
    elif status == "partial":
        message += "，速度可接受但仍有待复核项。"
    else:
        message += "，超出可接受范围，需查耗时来源。"
    return _check("速度与可靠性", status, message, details)


# ---------------------------------------------------------------- 入口

def verify(result):
    """返回六类自检报告；调用方是 pipeline 的 verifier 钩子。"""
    if not isinstance(result, dict):
        raise ValueError("自检需要任务结果清单。")
    srt_cues = read_srt(result.get("srt") or "")
    segments = _read_json(result.get("subtitles")) or []
    if not isinstance(segments, list):
        segments = []
    style, layout_report = _style_of(result)

    checks = [
        _check_text(result, srt_cues, segments),
        _check_segmentation(result, srt_cues, segments, style),
        _check_timeline(result, srt_cues, segments),
        _check_visual(result, style, layout_report),
        _check_output(result),
        _check_speed(result),
    ]
    return {
        "schema_version": 1,
        "owner": "E 自检（videocut/verify.py）",
        "task_id": result.get("task_id"),
        "task_dir": result.get("task_dir"),
        "checks": checks,
    }


def adapters():
    """`--adapters videocut.verify:adapters` 用的工厂。"""
    from .pipeline import PipelineAdapters

    return PipelineAdapters(verifier=verify)
