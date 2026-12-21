"""E 角色的自动自检：把一次生成结果拆成可核对的证据，按六类标准给出状态。

对应《E分支复验报告》的整改原则：

1. 只把真正核对过的证据算 ``passed``；无法核对的项显式标 ``not_tested``，
   类别不会因为"文件存在"就把字幕准确、音画同步、画面观感冒充为通过。
2. 媒体信息一律重新探测成片文件本身，不信任 ``result.json`` 里生成时写入的旧元数据；
   并对成片做一次完整解码，坏文件必须暴露出来。
3. 判定分级与主流程一致：``pipeline.py`` 里的硬错误计 ``failed``，
   其余计数只是待复核提醒，计 ``partial``。
4. 失败优先：任何子项 ``failed``，类别就是 ``failed``，后面的 ``partial`` 不能覆盖。
5. 剪辑过的成片按删段计划算预期时长，不当成"必须与原片等长"。
6. 编辑重烧的任务额外核对"编辑内容 → 字幕清单 → SRT/ASS"一致；
   多预设排版按 A 的 PRESET_NAMES 逐个重排复核，不只看当前成片那一套样式。
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .media import MediaError, inspect_media, run_process, tool
from .pipeline import CHECK_CATEGORIES

# 与 pipeline.py 的硬错误清单保持一致（保护词/数字/缩写被拆开、丢字、空条、重叠）。
HARD_COUNT_CODES = (
    "protected_term_split",
    "number_unit_split",
    "abbreviation_split",
    "uncovered_chars",
    "empty_cue",
    "overlap",
)
# 其余规则是"待人复核"的提醒，不是硬失败；阅读速度尤其只是目标值。
SOFT_COUNT_CODES = (
    "missing_punctuation",
    "too_many_lines",
    "line_over_limit",
    "reading_speed_over",
    "duration_over",
)
COUNT_LABELS = {
    "protected_term_split": "保护词被拆开",
    "number_unit_split": "数字与单位被拆开",
    "abbreviation_split": "缩写被拆开",
    "missing_punctuation": "缺少句末标点",
    "too_many_lines": "超过两行",
    "line_over_limit": "单行超出字数",
    "reading_speed_over": "阅读速度超过 9 字/秒",
    "overlap": "时间轴重叠",
    "duration_over": "单条停留过长",
    "uncovered_chars": "有字没进字幕",
    "empty_cue": "空字幕条",
}
STAGE_KEYS = ("校验", "识别", "字幕", "动效", "导出")
FADE_MIN_MS = 80
FADE_MAX_MS = 150
TIME_TOLERANCE = 0.002
VALID_STATUSES = ("passed", "failed", "partial", "not_tested")


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _num(value):
    """把任意值变成有限浮点数；None/NaN/inf/字符串垃圾都返回 None。"""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _read_json(path):
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _item(name, status, detail):
    return {"name": name, "status": status, "detail": str(detail)}


def _combine(items):
    """失败优先；混合证据不下结论为 passed；全无证据才是 not_tested。"""
    statuses = [item["status"] for item in items]
    if not statuses:
        return "not_tested"
    if "failed" in statuses:
        return "failed"
    if all(status == "not_tested" for status in statuses):
        return "not_tested"
    if any(status in ("partial", "not_tested") for status in statuses):
        return "partial"
    return "passed"


def _summarize(items):
    """通过的类别写清做到了什么；没通过的写清卡在哪，避免"都通过了"的假象。"""
    bad = [item for item in items if item["status"] != "passed"]
    if not bad:
        return "；".join(item["detail"] for item in items)
    head = "；".join(f"{item['name']}：{item['detail']}" for item in bad[:3])
    if len(bad) > 3:
        head += f"；另有 {len(bad) - 3} 项未通过或未核验"
    return head


def _category(name, items):
    return {"category": name, "status": _combine(items), "message": _summarize(items),
            "items": items}


# --------------------------------------------------------------------------- #
# SRT 与媒体
# --------------------------------------------------------------------------- #
# 机器上没有 FFmpeg 时，"核对不了"不能谎报成"文件坏了"。
MISSING_FFPROBE = "本机找不到 ffprobe（FFmpeg 未安装或不在 PATH），未能核对成片"
MISSING_FFMPEG = "本机找不到 ffmpeg（FFmpeg 未安装或不在 PATH），未能整片解码"

_TIME_RE = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")


def _stamp(parts):
    """秒数化 SRT 时间；毫秒必须按字符串补齐，否则 005 会被读成 0.5 秒。"""
    hours, minutes, seconds = (int(part) for part in parts[:3])
    millis = str(parts[3]) if len(parts) > 3 else "0"
    millis = (millis + "00")[:3]
    return hours * 3600 + minutes * 60 + seconds + int(millis) / 1000.0


def read_srt(path):
    """解析 SRT；坏行跳过，保证 verifier 不会因为一条脏数据整个崩掉。"""
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    blocks, current = [], []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.strip():
            current.append(line.rstrip())
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    entries = []
    for block in blocks:
        position = next((index for index, line in enumerate(block) if "-->" in line), None)
        if position is None:
            continue
        stamps = _TIME_RE.findall(block[position])
        if len(stamps) < 2:
            continue
        entries.append({"index": len(entries) + 1, "start": _stamp(stamps[0]),
                        "end": _stamp(stamps[1]),
                        "text": "\n".join(block[position + 1:]).strip()})
    return entries


def _probe_media(path):
    """重新探测真实文件；返回 (info, error)，供应方可用测试替身。"""
    if shutil.which("ffprobe") is None:
        return None, MISSING_FFPROBE
    try:
        return inspect_media(str(path), require_audio=True), None
    except MediaError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - 自检不能因为探测异常整个失败
        return None, f"{type(exc).__name__}: {exc}"


def _decode_media(path, duration):
    """完整解码成片，坏文件在这里暴露；返回 (status, detail)。"""
    if shutil.which("ffmpeg") is None:
        return "not_tested", MISSING_FFMPEG
    timeout = 120 if (duration or 0) < 60 else min(600, int((duration or 0) * 3))
    try:
        result = run_process([tool("ffmpeg"), "-v", "error", "-xerror", "-i", str(path),
                              "-f", "null", "-"], timeout=timeout)
    except subprocess.TimeoutExpired:
        return "partial", f"解码验证超过 {timeout} 秒未跑完，未能确认整片可解码"
    except MediaError as exc:
        first = str(exc).strip().splitlines()[:2]
        return "failed", "解码失败：" + (" / ".join(first) if first else "未知错误")
    noise = (result.stderr or "").strip()
    if noise:
        return "partial", "解码完成但有告警：" + noise.splitlines()[0][:120]
    return "passed", "整片解码无错误"


def _union_removed(deletions):
    """删段合并不重叠部分，返回 (被删时长, 有效段数)。"""
    spans = []
    for row in deletions or []:
        if not isinstance(row, dict):
            continue
        start, end = _num(row.get("start")), _num(row.get("end"))
        if start is None or end is None or end <= start:
            continue
        spans.append((start, end))
    spans.sort()
    removed, cursor = 0.0, None
    for start, end in spans:
        piece_start = start if cursor is None else max(start, cursor)
        if end > piece_start:
            removed += end - piece_start
        cursor = end if cursor is None else max(cursor, end)
    return removed, len(spans)


def _ass_time(value):
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})\.(\d{1,3})", str(value or "").strip())
    if not match:
        return None
    hours, minutes, seconds = int(match.group(1)), int(match.group(2)), int(match.group(3))
    frac = match.group(4)
    return hours * 3600 + minutes * 60 + seconds + int(frac) / (10 ** len(frac))


def _ass_plain(text):
    text = re.sub(r"\{[^}]*\}", "", str(text or ""))
    return text.replace(r"\N", "\n").replace(r"\n", "\n").replace(r"\h", " ")


def read_ass(path):
    """读 ASS 事件；只保留字幕正文层（跳过阴影层、章节徽标和注释）。"""
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    columns = None
    events = []
    in_events = False
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_events = stripped.lower() == "[events]"
            columns = None
            continue
        if not in_events:
            continue
        if stripped.lower().startswith("format:"):
            columns = [part.strip().lower() for part in stripped.split(":", 1)[1].split(",")]
            continue
        if not stripped.lower().startswith("dialogue:") or not columns:
            continue
        parts = stripped.split(":", 1)[1].lstrip().split(",", len(columns) - 1)
        if len(parts) < len(columns):
            continue
        row = dict(zip(columns, parts))
        style = (row.get("style") or "").strip()
        low = style.lower()
        if low in ("badge", "chapter") or "shadow" in low:
            continue
        start, end = _ass_time(row.get("start")), _ass_time(row.get("end"))
        if start is None or end is None:
            continue
        events.append({"start": start, "end": end, "text": _ass_plain(row.get("text", ""))})
    return events


def _ass_delivery_problems(events, manifest):
    problems = []
    if len(events) != len(manifest):
        problems.append(f"条数不一致：ASS {len(events)} 条、清单 {len(manifest)} 条")
    for event, row in zip(events, manifest):
        label = row.get("index", "?")
        if "".join(str(event["text"]).split()) != "".join(str(row.get("text") or "").split()):
            problems.append(f"第 {label} 条字幕正文与清单不同")
        start, end = _num(row.get("start")), _num(row.get("end"))
        if start is None or end is None:
            problems.append(f"第 {label} 条清单缺时间")
        elif abs(event["start"] - start) > 0.011 or abs(event["end"] - end) > 0.011:
            problems.append(f"第 {label} 条字幕起止时间与清单相差超过 0.01s")
        if len(problems) >= 8:
            break
    return problems


def _reburn_delivery_problems(edited, manifest):
    problems = []
    if len(edited) != len(manifest):
        problems.append(f"条数不一致：编辑清单 {len(edited)} 条、字幕清单 {len(manifest)} 条")
    for left, right in zip(edited, manifest):
        label = right.get("index", "?")
        if not isinstance(left, dict):
            problems.append(f"第 {label} 条编辑内容不是可解析的条目")
            continue
        if "".join(str(left.get("text") or "").split()) != "".join(str(right.get("text") or "").split()):
            problems.append(f"第 {label} 条文本与编辑内容不一致")
        start, end = _num(left.get("start")), _num(left.get("end"))
        then_start, then_end = _num(right.get("start")), _num(right.get("end"))
        if None in (start, end, then_start, then_end):
            problems.append(f"第 {label} 条时间无法比对")
        elif abs(start - then_start) > TIME_TOLERANCE or abs(end - then_end) > TIME_TOLERANCE:
            problems.append(f"第 {label} 条起止时间与编辑内容不一致")
        if len(problems) >= 8:
            break
    return problems


def _multi_preset_layout(ctx):
    """按 A 的 PRESET_NAMES 把同一批字幕逐预设重排并复核，返回 (rows, error)。"""
    media = ctx["output_info"] or ctx["input_info"]
    if not media:
        return None, "没有可探测的成片或原片尺寸，无法做多预设排版复核"
    width, height = _num(media.get("width")), _num(media.get("height"))
    if not (width and height):
        return None, "缺少成片或原片分辨率，无法做多预设排版复核"
    rows = ctx["manifest"] or ctx["srt_entries"]
    if not rows:
        return None, "没有字幕条目，无法做多预设排版复核"
    try:
        from .subtitle_style import PRESET_NAMES, SubtitleCue, check_layout, layout_cue, load_style
    except Exception as exc:  # noqa: BLE001 - A 的模块不可用时只能记"未测"
        return None, f"无法载入 A 的预设排版接口：{exc}"
    font = None
    style_dict = ctx.get("style") if isinstance(ctx.get("style"), dict) else {}
    if isinstance(style_dict.get("font"), str) and style_dict.get("font"):
        font = style_dict["font"]
    results = []
    for name in PRESET_NAMES:
        try:
            style = load_style(int(width), int(height), font=font, preset=name)
        except Exception as exc:  # noqa: BLE001
            results.append((name, [f"无法加载该预设样式（{exc}）"]))
            continue
        bad = []
        for index, row in enumerate(rows, 1):
            text = str(row.get("text") or "")
            start, end = _num(row.get("start")), _num(row.get("end"))
            if start is None or end is None:
                continue
            cue = SubtitleCue(
                cue_id=str(row.get("index") or index),
                start_ms=round(start * 1000),
                end_ms=round(end * 1000),
                text=text.replace("\n", ""),
            )
            try:
                lines = layout_cue(cue, style, preserve_lines=False)
                report = check_layout(cue, lines, style)
            except Exception as exc:  # noqa: BLE001
                bad.append(f"第 {cue.cue_id} 条调用失败（{exc}）")
                break
            if not report.get("ok"):
                codes = [issue.get("code") for issue in report.get("issues", [])]
                bad.append(f"第 {report.get('cue_id', cue.cue_id)} 条 {codes}")
                if len(bad) >= 3:
                    break
        results.append((name, bad))
    return results, None


# --------------------------------------------------------------------------- #
# 结果上下文
# --------------------------------------------------------------------------- #
def _collect(result):
    task_dir = Path(result.get("task_dir") or ".")
    video = Path(result["video"]) if result.get("video") else None
    srt = Path(result["srt"]) if result.get("srt") else None

    entries, srt_error = [], None
    if srt and srt.is_file():
        try:
            entries = read_srt(srt)
        except OSError as exc:
            srt_error = f"无法读取 SRT：{exc}"
    else:
        srt_error = "SRT 文件缺失"

    manifest = _read_json(result.get("subtitles"))
    if not isinstance(manifest, list):
        manifest = []
    layout = _read_json(result.get("layout_report"))
    c_report = _read_json(result.get("subtitle_report"))
    d_report = _read_json(result.get("effect_report"))

    output_info, output_error = (None, "成片文件缺失")
    if video and video.is_file():
        output_info, output_error = _probe_media(video)

    declared_input = result.get("input_media") if isinstance(result.get("input_media"), dict) else {}
    input_info, input_error = (None, "原片路径缺失")
    if declared_input.get("path") and Path(declared_input["path"]).is_file():
        input_info, input_error = _probe_media(declared_input["path"])
        if input_info is None:
            input_info = declared_input or None
    else:
        input_info = declared_input or None
        input_error = "原片文件不在磁盘上，只能用生成时记录的信息"

    fit_info = result.get("fit") if isinstance(result.get("fit"), dict) else None
    style_media = (output_info or input_info) if (fit_info and not fit_info.get("skipped")) else (input_info or output_info)
    config = _read_json(task_dir / "effective_config.json")
    if not isinstance(config, dict):
        config = None
    options = config.get("options") if config and isinstance(config.get("options"), dict) else {}
    edited = options.get("edited_subtitles")
    edited = edited if isinstance(edited, list) and edited else None
    reburn = bool(options.get("reburn_task"))
    style = None
    if isinstance(layout, dict) and isinstance(layout.get("style"), dict):
        style = dict(layout["style"])
    if style is None:
        style = _default_style(style_media)
    preset = None
    for candidate in (style.get("preset") if isinstance(style, dict) else None,
                      options.get("preset")):
        if isinstance(candidate, str) and candidate:
            preset = candidate
            break
    # A 的 check_layout 要的是 SubtitleStyle 实例，不能拿 JSON 字典糊弄。
    a_style = _a_style_for(style_media, preset)
    ass = None
    asset = result.get("subtitle_asset")
    if asset and str(asset).lower().endswith(".ass"):
        candidate = Path(asset)
        if candidate.is_file():
            ass = candidate
    if ass is None:
        for name in ("render.ass", "effects.ass", "subtitles.ass"):
            candidate = task_dir / name
            if candidate.is_file():
                ass = candidate
                break

    return {
        "task_dir": task_dir,
        "video": video,
        "srt": srt,
        "srt_entries": entries,
        "srt_error": srt_error,
        "manifest": manifest,
        "layout": layout if isinstance(layout, dict) else None,
        "c_report": c_report if isinstance(c_report, dict) else None,
        "d_report": d_report if isinstance(d_report, dict) else None,
        "input_info": input_info,
        "input_error": input_error,
        "output_info": output_info,
        "output_error": output_error,
        "style": style,
        "a_style": a_style,
        "preset": preset,
        "config": config,
        "reburn": reburn,
        "edited": edited,
        "ass": ass,
    }


def _a_style_for(media, preset=None):
    """按 A 的 load_style 造一个真正的 SubtitleStyle 实例（不是 dict）。"""
    if not media:
        return None
    width, height = _num(media.get("width")), _num(media.get("height"))
    if not (width and height):
        return None
    try:
        from .subtitle_style import load_style
    except Exception:  # noqa: BLE001 - A 的模块不可用时退回"未测"
        return None
    try:
        if preset:
            return load_style(int(width), int(height), preset=preset)
        return load_style(int(width), int(height))
    except Exception:  # noqa: BLE001
        return None


def _default_style(media):
    """没有 layout.json 时按 A 的规则重算字号/行数限制。"""
    if not media:
        return None
    width, height = media.get("width"), media.get("height")
    if not (_num(width) and _num(height)):
        return None
    try:
        from .subtitle_style import load_style
    except Exception:  # noqa: BLE001 - A 的模块不可用时退回保守默认
        return None
    try:
        return asdict(load_style(int(width), int(height)))
    except Exception:  # noqa: BLE001
        return None


def _a_layout_recheck(entries_or_manifest, style):
    """用 A 的 check_layout 复核行数与字数；返回 (bad_cues, error)。"""
    if not style:
        return None, "没有可用的排版样式，A 的复核未执行"
    if not hasattr(style, "max_lines") or not hasattr(style, "max_chars"):
        return None, f"排版样式不是 A 的 SubtitleStyle 实例（{type(style).__name__}），复核未执行"
    try:
        from .subtitle_style import SubtitleCue, check_layout
    except Exception as exc:  # noqa: BLE001 - 相对导入失败也要记明原因
        return None, f"无法载入 A 的排版检查：{exc}"
    bad = []
    for row in entries_or_manifest:
        text = str(row.get("text") or "")
        start, end = _num(row.get("start")), _num(row.get("end"))
        if start is None or end is None:
            continue
        cue = SubtitleCue(cue_id=str(row.get("index") or len(bad) + 1),
                          start_ms=round(start * 1000), end_ms=round(end * 1000), text=text)
        lines = tuple(text.split("\n")) if text else ("",)
        try:
            report = check_layout(cue, lines, style)
        except Exception as exc:  # noqa: BLE001
            return None, f"A 的 check_layout 调用失败：{exc}"
        if not report.get("ok"):
            codes = [issue.get("code") for issue in report.get("issues", [])]
            bad.append(f"第 {report.get('cue_id')} 条 {codes}")
    return bad, None


# --------------------------------------------------------------------------- #
# 六类检查
# --------------------------------------------------------------------------- #
def _check_subtitles(result, ctx):
    items = []
    srt_items = ctx["srt_entries"]
    manifest = ctx["manifest"]
    if ctx["srt_error"]:
        items.append(_item("SRT 可解析", "failed", ctx["srt_error"]))
    elif not srt_items:
        items.append(_item("SRT 可解析", "failed", "SRT 里没有解析出任何一条字幕"))
    else:
        items.append(_item("SRT 可解析", "passed", f"SRT 可解析，共 {len(srt_items)} 条"))

    if srt_items and manifest:
        problems = []
        if len(srt_items) != len(manifest):
            problems.append(f"条数不一致：SRT {len(srt_items)} 条、清单 {len(manifest)} 条")
        for left, right in zip(srt_items, manifest):
            text_left = "".join(str(left["text"]).split())
            text_right = "".join(str(right.get("text") or "").split())
            if text_left != text_right:
                problems.append(f"第 {left['index']} 条文本与清单不同")
                if len(problems) >= 4:
                    break
        if problems:
            items.append(_item("SRT 与清单一致", "failed", "；".join(problems)))
        else:
            items.append(_item("SRT 与清单一致", "passed",
                               f"{len(srt_items)} 条文本逐条一致"))
    elif srt_items:
        items.append(_item("SRT 与清单一致", "not_tested", "没有 subtitles.json 可对照"))
    else:
        items.append(_item("SRT 与清单一致", "not_tested", "SRT 没解析出内容"))

    # 文件一致只说明"交付的是一套东西"，不等于听对了：专名、数字、否定词要人耳核。
    items.append(_item("与原音逐句核对", "not_tested",
                       "专名、数字、否定词的听对需人工或统计核验，本工具未替你做"))
    return _category("字幕准确", items)


def _check_segmentation(result, ctx):
    items = []
    report = ctx["c_report"]
    expected = HARD_COUNT_CODES + SOFT_COUNT_CODES
    counts, missing, invalid = {}, [], []
    if report:
        validation = report.get("validation") if isinstance(report.get("validation"), dict) else {}
        raw = validation.get("counts") if isinstance(validation.get("counts"), dict) else {}
        for code in expected:
            if code not in raw:
                missing.append(code)
                continue
            value = _num(raw.get(code))
            if value is None or value < 0 or int(value) != value:
                invalid.append(code)
                continue
            counts[code] = int(value)
        if missing or invalid:
            reasons = []
            if missing:
                names = "、".join(COUNT_LABELS.get(code, code) for code in missing[:4])
                reasons.append(f"缺 {names} 等 {len(missing)} 项计数")
            if invalid:
                names = "、".join(COUNT_LABELS.get(code, code) for code in invalid[:4])
                reasons.append(f"这些计数不是非负整数：{names}")
            items.append(_item("C 的规则报告", "partial",
                               "；".join(reasons) + "（缺失字段不当 0 处理）"))
        else:
            items.append(_item("C 的规则报告", "passed",
                               f"读到 subtitle_report.json 的 {len(counts)} 项计数，键齐全"))
    else:
        items.append(_item("C 的规则报告", "not_tested", "没有 subtitle_report.json，C 的规则未复核"))

    if counts and not missing and not invalid:
        hard = {code: counts[code] for code in HARD_COUNT_CODES if counts.get(code)}
        soft = {code: counts[code] for code in SOFT_COUNT_CODES if counts.get(code)}
        if hard:
            detail = "、".join(f"{COUNT_LABELS.get(code, code)} {value} 处"
                              for code, value in hard.items())
            items.append(_item("硬错误计数", "failed", detail + "（主流程视为硬错误）"))
        else:
            items.append(_item("硬错误计数", "passed", "保护词、数字单位、缩写、丢字、空条、重叠均为 0"))
        if soft:
            detail = "、".join(f"{COUNT_LABELS.get(code, code)} {value} 处"
                              for code, value in soft.items())
            items.append(_item("待复核计数", "partial", detail + "（提醒项，需人复核而非硬失败）"))
        else:
            items.append(_item("待复核计数", "passed", "缺标点、超行、超字数、语速、停留时长均为 0"))
    else:
        items.append(_item("硬错误计数", "not_tested", "C 的报告不完整，未核对"))
        items.append(_item("待复核计数", "not_tested", "C 的报告不完整，未核对"))

    layout = ctx["layout"]
    bad = None
    if layout is not None:
        failed = layout.get("failed_cues")
        failed = int(failed) if _num(failed) is not None else len(layout.get("cues") or [])
        if failed:
            cues = [cue for cue in layout.get("cues") or [] if isinstance(cue, dict) and not cue.get("ok")]
            sample = "；".join(f"第 {cue.get('cue_id')} 条 {[i.get('code') for i in cue.get('issues', [])]}"
                              for cue in cues[:3])
            items.append(_item("A 的排版复核", "failed",
                               f"layout.json 有 {failed} 条超出限制" + (f"：{sample}" if sample else "")))
        else:
            items.append(_item("A 的排版复核", "passed",
                               f"layout.json 的 {layout.get('cue_count') or 0} 条均在行数/字数限制内"))
    else:
        bad, error = _a_layout_recheck(ctx["manifest"] or ctx["srt_entries"], ctx["a_style"])
        if bad is None:
            items.append(_item("A 的排版复核", "not_tested", error or "没有 A 的排版结果"))
        elif bad:
            items.append(_item("A 的排版复核", "failed",
                               f"按 A 的规则复核有 {len(bad)} 条超出限制：" + "；".join(bad[:3])))
        else:
            items.append(_item("A 的排版复核", "passed",
                               "layout.json 缺失，已按 A 的规则重算：行数、字数均合规"))

    multi, multi_error = _multi_preset_layout(ctx)
    if multi is None:
        items.append(_item("多预设排版复核", "not_tested", multi_error or "无法复核"))
    else:
        bad_presets = [(name, problems) for name, problems in multi if problems]
        if bad_presets:
            detail = "；".join(f"{name}：{'、'.join(problems[:2])}"
                              for name, problems in bad_presets[:3])
            items.append(_item("多预设排版复核", "partial",
                               f"{len(multi) - len(bad_presets)}/{len(multi)} 个预设通过，"
                               f"重排后超限（软提醒，与 C 的超行计数同级）：{detail}"))
        else:
            items.append(_item("多预设排版复核", "passed",
                               f"{len(multi)} 个预设（A 的 PRESET_NAMES）逐条重排后均在行数/字数限制内"))
    return _category("断句与标点", items)


def _check_timeline(result, ctx):
    items = []
    entries = ctx["srt_entries"]
    manifest = ctx["manifest"]
    if entries and manifest:
        problems = []
        for left, right in zip(entries, manifest):
            start, end = _num(right.get("start")), _num(right.get("end"))
            if start is None or end is None:
                problems.append(f"第 {left['index']} 条清单缺时间")
                continue
            if (abs(left["start"] - start) > TIME_TOLERANCE
                    or abs(left["end"] - end) > TIME_TOLERANCE):
                problems.append(f"第 {left['index']} 条时间与清单差超过 {TIME_TOLERANCE}s")
            if len(problems) >= 4:
                break
        if problems:
            items.append(_item("SRT 与清单时间一致", "failed", "；".join(problems)))
        else:
            items.append(_item("SRT 与清单时间一致", "passed",
                               f"{len(entries)} 条起止时间与清单一致（±{TIME_TOLERANCE}s）"))
    else:
        items.append(_item("SRT 与清单时间一致", "not_tested", "缺 SRT 或清单，无法对照"))

    rows = manifest or entries
    if rows:
        order_problems = []
        previous_start = None
        for position, row in enumerate(rows, start=1):
            start, end = _num(row.get("start")), _num(row.get("end"))
            if start is None or end is None:
                order_problems.append(f"第 {position} 条缺少可用时间")
                continue
            if end <= start:
                order_problems.append(f"第 {position} 条结束不晚于开始")
            if start < 0:
                order_problems.append(f"第 {position} 条开始时间为负（{start:.3f}s）")
            if previous_start is not None and start < previous_start - TIME_TOLERANCE:
                order_problems.append(
                    f"第 {position} 条开始时间早于上一条（{start:.3f}s < {previous_start:.3f}s）")
            previous_start = start
        items.append(_item("时间轴顺序", "failed" if order_problems else "passed",
                           "；".join(order_problems[:3]) if order_problems
                           else f"{len(rows)} 条开始时间有序（允许时间重叠）"))
        last_end = _num(rows[-1].get("end"))
        duration = _num((ctx["output_info"] or {}).get("duration"))
        if last_end is None or duration is None:
            items.append(_item("末条不越界", "not_tested", "缺末条时间或成片时长"))
        elif last_end > duration + 0.05:
            items.append(_item("末条不越界", "failed",
                               f"末条结束 {last_end:.3f}s 超出成片 {duration:.3f}s"))
        else:
            items.append(_item("末条不越界", "passed",
                               f"末条结束 {last_end:.3f}s，在成片 {duration:.3f}s 之内"))
    else:
        items.append(_item("时间轴顺序", "not_tested", "没有可核对的时间轴"))
        items.append(_item("末条不越界", "not_tested", "没有可核对的时间轴"))

    items.append(_item("音画同步抽检", "not_tested",
                       "头/中/尾的画面与人声对齐需人工抽看，本工具未替你看"))
    return _category("同步与时间轴", items)


def _check_visual(result, ctx):
    items = []
    style = ctx["style"] or {}
    fade = _num(style.get("fade_in_ms"))
    if fade is None:
        items.append(_item("淡入时长", "not_tested", "没有 A 的样式，淡入未核验"))
    elif FADE_MIN_MS <= fade <= FADE_MAX_MS:
        items.append(_item("淡入时长", "passed",
                           f"{fade:.0f}ms 在 {FADE_MIN_MS}~{FADE_MAX_MS}ms 之间"))
    else:
        items.append(_item("淡入时长", "failed",
                           f"{fade:.0f}ms 超出 {FADE_MIN_MS}~{FADE_MAX_MS}ms"))

    layout = ctx["layout"]
    if layout is None:
        items.append(_item("A 排版结果可用", "not_tested", "没有 layout.json"))
    elif layout.get("ok") is False:
        items.append(_item("A 排版结果可用", "failed", "layout.json 标记为未通过"))
    else:
        items.append(_item("A 排版结果可用", "passed",
                           f"layout.json 共 {layout.get('cue_count') or 0} 条、0 条超限"))

    integration = result.get("integration") if isinstance(result.get("integration"), dict) else {}
    items.append(_item("D 动效接入", "passed" if integration.get("D") else "not_tested",
                       "D 已接入" if integration.get("D")
                       else "D 未接入，本片是静版字幕，动效未核验"))

    report = ctx["d_report"]
    if not report:
        items.append(_item("D 的契约报告", "not_tested",
                           "没有 effect_report（d_contract.json），D 的产出未核验"))
    elif report.get("ok") is False:
        issues = report.get("issues") or []
        items.append(_item("D 的契约报告", "failed",
                           f"契约检查未通过，{len(issues)} 个问题"))
    elif report.get("accepted") is not True or report.get("quality_status") != "passed":
        items.append(_item("D 的契约报告", "partial",
                           "契约 ok，但 accepted=%s、quality_status=%s，D 尚未验收通过"
                           % (report.get("accepted"), report.get("quality_status"))))
    else:
        items.append(_item("D 的契约报告", "passed", "D 已接受且质量状态为 passed"))

    items.append(_item("画面观感（挡脸、贴边、花屏）", "not_tested",
                       "需要人看一遍成片，本工具未替你看"))
    return _category("视觉与动效", items)


def _check_output(result, ctx):
    items = []
    video, srt = ctx["video"], ctx["srt"]
    missing = []
    if not (video and video.is_file() and video.stat().st_size):
        missing.append("成片 MP4 缺失或为空")
    if not (srt and srt.is_file() and srt.stat().st_size):
        missing.append("SRT 缺失或为空")
    if missing:
        items.append(_item("成片与字幕文件", "failed", "；".join(missing)))
    else:
        items.append(_item("成片与字幕文件", "passed",
                           f"成片 {video.stat().st_size / 1048576:.1f}MB、SRT 均存在非空"))

    info, error = ctx["output_info"], ctx["output_error"]
    if info is None:
        # 缺工具 ≠ 文件坏：缺工具时只能记"未测"，真探测失败才算"未通过"。
        unavailable = error == MISSING_FFPROBE
        items.append(_item("重新探测成片", "not_tested" if unavailable else "failed",
                           error or "无法读取成片"))
        reason = "缺 ffprobe，未核对" if unavailable else "成片无法探测"
        items.append(_item("编码与音频", "not_tested", reason))
        items.append(_item("画幅一致", "not_tested", reason))
        items.append(_item("时长与删段一致", "not_tested", reason))
        if video and video.is_file():
            status, detail = _decode_media(video, None)
        else:
            status, detail = "not_tested", "成片缺失，未解码"
        items.append(_item("整片可解码", status, detail))
        return _category("输出完整", items)

    items.append(_item("重新探测成片", "passed",
                       f"ffprobe 读到 {info.get('duration'):.3f}s、"
                       f"{info.get('width')}x{info.get('height')}、{info.get('fps'):.3f}fps"))

    codec_ok = info.get("video_codec") == "h264" and info.get("audio_codec") == "aac"
    items.append(_item("编码与音频", "passed" if codec_ok else "failed",
                       f"视频 {info.get('video_codec')}、音频 {info.get('audio_codec')}"
                       + ("" if codec_ok else "（要求 H.264 + AAC）")))

    source = ctx["input_info"]
    fit_info = result.get("fit") if isinstance(result.get("fit"), dict) else None
    dst_res = fit_info.get("dst_res") if fit_info and not fit_info.get("skipped") else None
    if (isinstance(dst_res, (list, tuple)) and len(dst_res) == 2
            and _num(dst_res[0]) and _num(dst_res[1])):
        target_size = (int(dst_res[0]), int(dst_res[1]))
        same = (info.get("width"), info.get("height")) == target_size
        items.append(_item("画幅一致", "passed" if same else "failed",
                           f"成片 {info.get('width')}x{info.get('height')}，"
                           f"D 缩放/裁切（{fit_info.get('mode')}）目标 {target_size[0]}x{target_size[1]}"))
    elif source and _num(source.get("width")) and _num(source.get("height")):
        same = (info.get("width"), info.get("height")) == (source.get("width"), source.get("height"))
        items.append(_item("画幅一致", "passed" if same else "failed",
                           f"成片 {info.get('width')}x{info.get('height')}，"
                           f"原片 {source.get('width')}x{source.get('height')}"))
    else:
        items.append(_item("画幅一致", "not_tested",
                           f"原片不可探测，无法比对（{ctx['input_error']}）"))

    removed, spans = _union_removed(result.get("deletions"))
    expected = None
    if source:
        base = _num(source.get("duration"))
        if base is not None:
            expected = max(0.0, base - removed)
    actual = _num(info.get("duration"))
    if expected is None or actual is None:
        items.append(_item("时长与删段一致", "not_tested", "缺原片或成片时长"))
    else:
        fps = _num(info.get("fps")) or _num(source.get("fps")) or 0
        tolerance = max(2.0 / fps, 0.1) if fps else 0.2
        detail = (f"原片 {expected + removed:.3f}s 减去 {removed:.3f}s（{spans} 段）"
                  f"= {expected:.3f}s，成片 {actual:.3f}s")
        ok = abs(actual - expected) <= tolerance
        items.append(_item("时长与删段一致", "passed" if ok else "failed",
                           detail + (f"，相差 {abs(actual - expected):.3f}s 在 {tolerance:.3f}s 容差内"
                                     if ok else f"，相差 {abs(actual - expected):.3f}s 超出 {tolerance:.3f}s 容差")))

    status, detail = _decode_media(video, actual)
    items.append(_item("整片可解码", status, detail))

    if ctx["srt_entries"] and ctx["manifest"]:
        problems = _srt_delivery_problems(ctx["srt_entries"], ctx["manifest"])
        if problems:
            items.append(_item("SRT 可交付", "failed", "；".join(problems[:4])))
        else:
            items.append(_item("SRT 可交付", "passed",
                               f"{len(ctx['srt_entries'])} 条可解析，条数、文本与起止时间都与清单一致"))
    else:
        items.append(_item("SRT 可交付", "failed", ctx["srt_error"] or "SRT 与清单无法对齐"))

    if ctx["ass"] is not None:
        try:
            events = read_ass(ctx["ass"])
        except OSError as exc:
            items.append(_item("ASS 字幕可交付", "failed", f"无法读取 ASS：{exc}"))
        else:
            if ctx["manifest"]:
                problems = _ass_delivery_problems(events, ctx["manifest"])
                if problems:
                    items.append(_item("ASS 字幕可交付", "failed", "；".join(problems[:4])))
                else:
                    items.append(_item("ASS 字幕可交付", "passed",
                                       f"ASS 正文层 {len(events)} 条，正文与起止时间与清单一致"))
            else:
                items.append(_item("ASS 字幕可交付", "not_tested", "缺少字幕清单，无法对照"))
    else:
        items.append(_item("ASS 字幕可交付", "not_tested", "没有可读取的 ASS 字幕文件"))

    if ctx["edited"] is not None or ctx["reburn"]:
        if ctx["edited"] and ctx["manifest"]:
            problems = _reburn_delivery_problems(ctx["edited"], ctx["manifest"])
            if problems:
                items.append(_item("编辑重烧字幕一致", "failed", "；".join(problems[:4])))
            else:
                items.append(_item("编辑重烧字幕一致", "passed",
                                   f"编辑的 {len(ctx['edited'])} 条文本与起止时间都进了成片字幕清单"))
        else:
            items.append(_item("编辑重烧字幕一致", "not_tested",
                               "重烧任务未见编辑内容（edited_subtitles），无法比对"))
    return _category("输出完整", items)


def _srt_delivery_problems(entries, manifest):
    """交付用的一致性比对：条数、文本、起止时间任一不一致都要报出来。"""
    problems = []
    if len(entries) != len(manifest):
        problems.append(f"条数不一致：SRT {len(entries)} 条、清单 {len(manifest)} 条")
    for left, right in zip(entries, manifest):
        label = left["index"]
        if "".join(str(left["text"]).split()) != "".join(str(right.get("text") or "").split()):
            problems.append(f"第 {label} 条文本与清单不同")
        start, end = _num(right.get("start")), _num(right.get("end"))
        if start is None or end is None:
            problems.append(f"第 {label} 条清单缺时间")
        elif (abs(left["start"] - start) > TIME_TOLERANCE
              or abs(left["end"] - end) > TIME_TOLERANCE):
            problems.append(f"第 {label} 条起止时间与清单差超过 {TIME_TOLERANCE}s")
        if len(problems) >= 8:
            break
    return problems


def _check_speed(result, ctx):
    items = []
    elapsed = _num(result.get("elapsed_seconds"))
    stages = result.get("stage_seconds") if isinstance(result.get("stage_seconds"), dict) else {}
    recorded = {key: value for key, value in stages.items() if _num(value) is not None}
    if elapsed is None:
        items.append(_item("耗时记录", "not_tested", "没有 elapsed_seconds"))
    else:
        items.append(_item("耗时记录", "passed", f"本次总耗时 {elapsed:.1f}s"))

    covered = [key for key in STAGE_KEYS if key in recorded]
    if len(covered) >= len(STAGE_KEYS):
        items.append(_item("阶段齐全", "passed", "校验/识别/字幕/动效/导出 五个阶段都有耗时"))
    elif covered:
        items.append(_item("阶段齐全", "partial",
                           f"只记录到 {len(covered)}/{len(STAGE_KEYS)} 个阶段：{'、'.join(covered)}"))
    else:
        items.append(_item("阶段齐全", "not_tested", "没有任何阶段耗时"))

    warnings = [str(row) for row in (result.get("warnings") or [])]
    items.append(_item("运行告警", "passed" if not warnings else "partial",
                       "本次运行无告警" if not warnings else f"{len(warnings)} 条告警需复核"))

    duration = _num((ctx["output_info"] or {}).get("duration"))
    if elapsed is not None and duration:
        ratio = elapsed / duration
        items.append(_item("单次耗时倍数", "passed",
                           f"{elapsed:.1f}s ÷ {duration:.1f}s ≈ {ratio:.2f} 倍"
                           "（只记录，主流程目前没有约定耗时阈值）"))
    else:
        items.append(_item("单次耗时倍数", "not_tested", "缺成片时长，无法算倍数"))

    cache_hit = result.get("cache_hit")
    items.append(_item("缓存状态", "passed" if isinstance(cache_hit, bool) else "not_tested",
                       f"cache_hit={cache_hit}" if isinstance(cache_hit, bool)
                       else "没有记录是否命中缓存"))

    items.append(_item("机器与样本统计", "not_tested",
                       "换机器、冷热启动、多片样本的稳定性需人工积累，本次只有一次运行"))
    return _category("速度与可靠性", items)


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def verify(result):
    """校验一次生成结果，返回六类报告（B 的 pipeline 直接消费这个 dict）。"""
    if not isinstance(result, dict):
        raise TypeError("自检需要 result 清单（dict），不能是其它类型。")
    ctx = _collect(result)
    checks = [
        _check_subtitles(result, ctx),
        _check_segmentation(result, ctx),
        _check_timeline(result, ctx),
        _check_visual(result, ctx),
        _check_output(result, ctx),
        _check_speed(result, ctx),
    ]
    failed = [check["category"] for check in checks if check["status"] == "failed"]
    partial = [check["category"] for check in checks if check["status"] == "partial"]
    untested = [check["category"] for check in checks if check["status"] == "not_tested"]
    passed = [check["category"] for check in checks if check["status"] == "passed"]
    report = {
        "schema_version": 2,
        "owner": "E 自检（videocut/verify.py）",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "task_id": result.get("task_id"),
        "task_dir": str(ctx["task_dir"]),
        "checks": checks,
    }
    report["summary"] = (
        f"{len(checks)} 类中 {len(passed)} 类通过"
        + (f"，{len(partial)} 类部分完成" if partial else "")
        + (f"，{len(failed)} 类未通过" if failed else "")
        + (f"，{len(untested)} 类未测" if untested else "")
        + "；只有真正核对过的证据才计通过，未做人工核验的项目仍标未测。"
    )
    report["evidence"] = {
        "video": str(ctx["video"]) if ctx["video"] else None,
        "srt": str(ctx["srt"]) if ctx["srt"] else None,
        "manifest_cues": len(ctx["manifest"]),
        "srt_cues": len(ctx["srt_entries"]),
        "probed_output": ctx["output_info"],
        "probed_input": ctx["input_info"],
        "layout_report": str(ctx["task_dir"] / "layout.json") if ctx["layout"] else None,
        "subtitle_report": str(ctx["task_dir"] / "subtitle_report.json") if ctx["c_report"] else None,
        "effect_report": str(ctx["task_dir"] / "d_contract.json") if ctx["d_report"] else None,
    }
    return report


def adapters():
    """供 `--adapters videocut.verify:adapters` 使用。"""
    from .pipeline import PipelineAdapters

    return PipelineAdapters(verifier=verify)


def main(argv=None):
    """命令行自检：`python -m videocut.verify <result.json>`。"""
    import argparse

    parser = argparse.ArgumentParser(description="对一次生成结果做 E 的六类自检")
    parser.add_argument("result", type=Path, help="任务目录里的 result.json")
    parser.add_argument("--out", type=Path, default=None, help="把报告写到指定文件")
    options = parser.parse_args(argv)
    payload = json.loads(options.result.read_text(encoding="utf-8"))
    report = verify(payload)
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if options.out:
        options.out.write_text(text + "\n", encoding="utf-8")
        print(f"报告已写入 {options.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
