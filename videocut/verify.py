"""E 交付：成片质量自检（预览/下载之后的把关环节）。

流程跑完后 B 会用本模块的结果覆盖 checks.json 里的占位状态。
入口签名与返回契约见 ``videocut/pipeline.py`` 的 ``PipelineAdapters.verifier``
与 ``validate_quality_report``：必须返回六类、不重复、状态封闭的报告对象。

本模块只读任务目录里已经落盘的文件，不重新转写、不重新渲染，
因此可以随时对历史任务重跑一遍自检。

判定口径（不自造阈值）：
- 行数/字数：直接调用 A 的 ``subtitle_style.check_layout``，并读 A 的 ``layout.json``；
- 断句/标点/行数/语速：以 C 的 ``subtitle_report.json`` 的 ``validation.counts`` 为准；
- 淡入 80~150 毫秒、H.264＋AAC、画幅与时长不变：出自分工说明与 PRD 原文；
- 速度与可靠性：验收标准只要求"换片可重复跑"，不设速度阈值，本模块只记录实测值。
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

CHECK_CATEGORIES = ("字幕准确", "断句与标点", "同步与时间轴", "视觉与动效", "输出完整", "速度与可靠性")

TIME_TOLERANCE = 0.002
# C 的 validation.counts 里属于"共同参数"硬指标的键（每行字数、两行上限、9 字/秒）。
PUNCT_HARD_COUNTS = ("missing_punctuation", "too_many_lines", "line_over_limit", "reading_speed_over")
# C 的 counts 键的中文说明，写进报告详情方便人看。
COUNT_LABELS = {
    "protected_term_split": "术语被拆开",
    "number_unit_split": "数字与单位被拆开",
    "abbreviation_split": "英文缩写被拆开",
    "missing_punctuation": "缺句末标点",
    "too_many_lines": "超过两行",
    "line_over_limit": "单行超字数",
    "reading_speed_over": "语速超过 9 字/秒",
    "overlap": "字幕时间重叠",
    "duration_over": "单条时长过长",
    "uncovered_chars": "有字未被字幕覆盖",
    "empty_cue": "空字幕",
}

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
    """A 的排版报告里的 style；没有就返回 None（交给 A 的 load_style 复核）。"""
    report = _read_json(result.get("layout_report"))
    style = (report or {}).get("style") if isinstance(report, dict) else None
    return style if isinstance(style, dict) else None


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


def _a_layout_issues(segments, media):
    """调用 A 的 check_layout 复核行数与字数（分工说明要求直接用 A 的规则）。"""
    width = int((media or {}).get("width") or 0)
    height = int((media or {}).get("height") or 0)
    if not width or not height:
        return None
    try:
        from .subtitle_style import SubtitleCue, check_layout, load_style
    except Exception:  # A 的模块缺失时只能报告"无法核对"
        return None
    style = load_style(width, height)
    issues = []
    for position, segment in enumerate(segments or [], start=1):
        lines = tuple(line.strip() for line in str(segment.get("text", "")).splitlines() if line.strip())
        if not lines:
            continue
        cue = SubtitleCue(cue_id=str(segment.get("index", position)), start_ms=0, end_ms=0,
                          text="\n".join(lines))
        for issue in check_layout(cue, lines, style).get("issues", []):
            if issue.get("code") == "too_many_lines":
                issues.append(f"第 {position} 条 {issue.get('actual')} 行，超过 A 的 "
                              f"{issue.get('limit')} 行上限")
            else:
                issues.append(f"第 {position} 条第 {issue.get('line')} 行 A 判定 "
                              f"{issue.get('code')}（{issue.get('actual')} > {issue.get('limit')}）")
    return issues


def _check_segmentation(result, segments):
    """断句与标点：C 的报告是标点/行数/语速的依据，A 的报告是渲染时排版的依据。"""
    details = []
    c_report = _read_json(result.get("subtitle_report"))
    validation = c_report.get("validation") if isinstance(c_report, dict) else None
    counts = (validation or {}).get("counts") or {}
    layout = _read_json(result.get("layout_report"))

    c_status = None
    if counts:
        hard = [f"{COUNT_LABELS.get(name, name)} {counts[name]} 处"
                for name in PUNCT_HARD_COUNTS if counts.get(name)]
        soft = [f"{COUNT_LABELS.get(name, name)} {value} 处"
                for name, value in counts.items() if value and name not in PUNCT_HARD_COUNTS]
        c_status = "failed" if hard else ("partial" if soft else "passed")
        details.extend(hard + soft)
        if c_status == "passed":
            details.insert(0, "C 的字幕规则检查全部为 0（行数、字数、标点、语速、术语完整性）。")
    else:
        details.append("没有 C 的 subtitle_report.json，这一项只按 A 的排版规则核对。")

    a_status = None
    if isinstance(layout, dict) and layout.get("ok") is not None:
        failed_cues = layout.get("failed_cues") or 0
        if failed_cues:
            a_status = "failed"
            details.append(f"A 排版复核：{layout.get('cue_count')} 条中 {failed_cues} 条超出排版限制。")
        elif layout.get("ok"):
            a_status = "passed"
        else:
            a_status = "partial"
            details.append("A 的 layout.json 标记未通过，但没有给出越界条数。")
    else:
        a_issues = _a_layout_issues(segments, result.get("output_media") or result.get("input_media"))
        if a_issues is not None:
            a_status = "failed" if a_issues else "passed"
            if a_issues:
                details.extend(a_issues[:3])
                details.append(f"按 A 的 check_layout 复核出 {len(a_issues)} 处越界。")

    statuses = [item for item in (c_status, a_status) if item]
    if not statuses:
        return _check("断句与标点", "not_tested",
                      "读不到 C 的字幕报告，也读不到 A 的排版报告，无法按规则核对。")
    status = "failed" if "failed" in statuses else ("partial" if "partial" in statuses else "passed")
    if c_status is None and status == "passed":
        status = "partial"
        details.append("标点没有 C 的报告可核，本项不计为通过。")
    message = {"passed": "C 的断句标点检查与 A 的排版复核都通过。",
               "partial": "硬指标通过，但 C 的报告缺失或仍有待复核项。",
               "failed": "断句、标点或排版有不符合共同参数的项。"}[status]
    return _check("断句与标点", status, message, details)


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


def _a_fade_default(result):
    """没有 A 的排版报告时，用 A 的 load_style 取默认淡入时长。"""
    media = result.get("output_media") or result.get("input_media") or {}
    width, height = int(media.get("width") or 0), int(media.get("height") or 0)
    if not width or not height:
        return None
    try:
        from .subtitle_style import load_style

        return float(load_style(width, height).fade_in_ms)
    except Exception:
        return None


def _check_visual(result, style):
    """视觉与动效：淡入 80~150 毫秒（分工说明共同参数）＋ D 的动效报告。"""
    integration = result.get("integration") or {}
    effect_report = _read_json(result.get("effect_report"))
    details = []
    status = "passed"

    fade = _num((style or {}).get("fade_in_ms"))
    if fade is None:
        fade = _a_fade_default(result)
    if fade is None:
        details.append("读不到 A 的 style，淡入时长无法核对")
        status = "partial"
    elif not 80 <= fade <= 150:
        details.append(f"淡入 {fade:g} 毫秒，不在 80~150 区间")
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
    """速度与可靠性：只记录实测，不自设倍率阈值（分工说明没有给速度标准）。"""
    elapsed = _num(result.get("elapsed_seconds"))
    duration = _num((result.get("output_media") or {}).get("duration"))
    stages = result.get("stage_seconds") or {}
    warnings = [str(item) for item in (result.get("warnings") or [])]
    details = [f"{name} {_num(value):.2f} 秒" for name, value in stages.items() if _num(value) is not None]
    details.extend(warnings)

    if not elapsed or not duration:
        return _check("速度与可靠性", "not_tested", "缺少耗时或时长记录，拿不到实测数据。")

    ratio = elapsed / duration
    message = (f"实测：{duration:.1f} 秒成片用时 {elapsed:.1f} 秒（约 {ratio:.1f} 倍时长），"
               f"记录到 {len(stages)} 个阶段耗时。验收只要求换片可重复跑，不设速度阈值。")
    if warnings:
        return _check("速度与可靠性", "partial", message + " 运行中有提醒，见详情。", details)
    if len(stages) < 4:
        return _check("速度与可靠性", "partial", message + " 阶段耗时不全，可靠性证据不完整。", details)
    return _check("速度与可靠性", "passed", message + " 本次运行跑完全流程。", details)


# ---------------------------------------------------------------- 入口

def verify(result):
    """返回六类自检报告；调用方是 pipeline 的 verifier 钩子。"""
    if not isinstance(result, dict):
        raise ValueError("自检需要任务结果清单。")
    srt_cues = read_srt(result.get("srt") or "")
    segments = _read_json(result.get("subtitles")) or []
    if not isinstance(segments, list):
        segments = []
    style = _style_of(result)

    checks = [
        _check_text(result, srt_cues, segments),
        _check_segmentation(result, segments),
        _check_timeline(result, srt_cues, segments),
        _check_visual(result, style),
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
