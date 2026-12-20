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
        number = None
        for line in block[:position]:
            if line.strip().isdigit():
                number = int(line.strip())
                break
        entries.append({"index": len(entries) + 1, "number": number,
                        "start": _stamp(stamps[0]), "end": _stamp(stamps[1]),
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
    manifest = _visible_rows(manifest)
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
    """重烧字幕：主动隐藏的空条不进入 SRT/ASS，但必须与编辑清单逐条对应。"""
    problems = []
    if len(edited) != len(manifest):
        problems.append(f"条数不一致：编辑清单 {len(edited)} 条、字幕清单 {len(manifest)} 条")
    for left, right in zip(edited, manifest):
        label = right.get("index", "?")
        if not isinstance(left, dict):
            problems.append(f"第 {label} 条编辑内容不是可解析的条目")
            continue
        left_visible = bool(str(left.get("text") or "").strip())
        right_visible = bool(str(right.get("text") or "").strip())
        if left_visible != right_visible:
            problems.append(f"第 {label} 条主动隐藏状态与编辑内容不一致")
            continue
        if not left_visible:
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


def _visible_rows(rows):
    """只保留真正要烧录/交付的字幕；空文本是用户主动隐藏。"""
    return [row for row in (rows or [])
            if isinstance(row, dict) and str(row.get("text") or "").strip()]


def _srt_number_problems(entries):
    numbers = [entry.get("number") for entry in entries]
    expected = list(range(1, len(entries) + 1))
    if numbers == expected:
        return []
    return [f"SRT 编号不连续：期望 1..{len(entries)}，实际 {numbers[:8]}"]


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
    card_review = _read_json(result.get("card_review"))
    if not isinstance(card_review, list):
        card_review = None
    cards_meta = _read_json(task_dir / "cards_meta.json")
    cards_meta = cards_meta.get("cards") if isinstance(cards_meta, dict) else None
    if not isinstance(cards_meta, list):
        cards_meta = None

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
    allow_empty = bool(options.get("allow_empty_subtitles") or edited)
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
        "card_review": card_review,
        "cards_meta": cards_meta,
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
        "options": options,
        "allow_empty": allow_empty,
        "visible_manifest": _visible_rows(manifest),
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
    visible = ctx["visible_manifest"]
    if ctx["srt_error"]:
        items.append(_item("SRT 可解析", "failed", ctx["srt_error"]))
    elif not srt_items and ctx["allow_empty"] and not visible:
        hidden = len(manifest)
        items.append(_item("SRT 可解析", "passed",
                           f"SRT 为空，主动隐藏了 {hidden} 条字幕（允许空字幕）"))
    elif not srt_items:
        items.append(_item("SRT 可解析", "failed", "SRT 里没有解析出任何一条字幕"))
    else:
        items.append(_item("SRT 可解析", "passed", f"SRT 可解析，共 {len(srt_items)} 条"))

    if visible and ctx["srt"] and ctx["srt"].is_file():
        problems = []
        if len(srt_items) != len(visible):
            problems.append(f"条数不一致：SRT {len(srt_items)} 条、可见清单 {len(visible)} 条")
        for left, right in zip(srt_items, visible):
            text_left = "".join(str(left["text"]).split())
            text_right = "".join(str(right.get("text") or "").split())
            if text_left != text_right:
                problems.append(f"第 {left['index']} 条文本与清单不同")
                if len(problems) >= 4:
                    break
        problems.extend(_srt_number_problems(srt_items)[:2])
        if problems:
            items.append(_item("SRT 与清单一致", "failed", "；".join(problems)))
        else:
            items.append(_item("SRT 与清单一致", "passed",
                               f"{len(srt_items)} 条可见字幕文本逐条一致"
                               + (f"（另有 {len(manifest) - len(visible)} 条主动隐藏）"
                                  if len(manifest) != len(visible) else "")))
    elif ctx["srt"] and ctx["srt"].is_file() and ctx["allow_empty"] and not visible:
        if srt_items:
            items.append(_item("SRT 与清单一致", "failed",
                               f"全部字幕已隐藏，但 SRT 仍有 {len(srt_items)} 条"))
        else:
            items.append(_item("SRT 与清单一致", "passed",
                               f"{len(manifest)} 条字幕全部主动隐藏，SRT 为空"))
    elif srt_items:
        items.append(_item("SRT 与清单一致", "not_tested", "没有 subtitles.json 可对照"))
    else:
        items.append(_item("SRT 与清单一致", "not_tested", "SRT 没解析出内容"))

    # 文件一致只说明"交付的是一套东西"，不等于听对了：专名、数字、否定词要人耳核。
    candidates = result.get("candidates")
    if isinstance(candidates, list):
        corrections = [row for row in candidates if isinstance(row, dict)
                       and row.get("type") == "correction"]
        cuts = [row for row in candidates if isinstance(row, dict) and row.get("type") == "cut"]
        applied = result.get("applied_corrections")
        deleted = result.get("deletions")
        if corrections:
            if not isinstance(applied, list):
                items.append(_item("纠字应用范围", "not_tested",
                                   "候选记录缺少 applied_corrections，应用范围未核"))
            else:
                applied_ids = {str(row.get("id")) for row in applied if isinstance(row, dict)}
                rejected = [row for row in corrections if row.get("decision") == "rejected"]
                accepted = [row for row in corrections if row.get("decision") == "accepted"]
                problems = []
                for row in rejected:
                    if str(row.get("id")) in applied_ids:
                        problems.append(f"已拒绝纠字 {row.get('id')} 仍被应用")
                missing = [row for row in accepted if str(row.get("id")) not in applied_ids]
                if problems:
                    items.append(_item("纠字应用范围", "failed", "；".join(problems[:4])))
                elif missing:
                    items.append(_item("纠字应用范围", "partial",
                                       f"接受 {len(accepted)} 项，实际应用 {len(applied)} 项；"
                                       f"未应用的 {len(missing)} 项需核对原话是否被剪"))
                else:
                    items.append(_item("纠字应用范围", "passed",
                                       f"接受 {len(accepted)} 项、拒绝 {len(rejected)} 项；"
                                       f"实际应用 {len(applied)} 项，拒绝项未被应用"))
        if cuts:
            accepted = [row for row in cuts if row.get("decision") == "accepted"]
            rejected = [row for row in cuts if row.get("decision") == "rejected"]
            rows = deleted if isinstance(deleted, list) else []
            deleted_ids = {str(row.get("candidate_id")) for row in rows
                           if isinstance(row, dict) and row.get("candidate_id")}
            problems = []
            for row in rejected:
                start, end = _num(row.get("start")), _num(row.get("end"))
                if start is None or end is None:
                    continue
                for span in rows:
                    if not isinstance(span, dict):
                        continue
                    left, right = _num(span.get("start")), _num(span.get("end"))
                    if left is None or right is None:
                        continue
                    if start < right - TIME_TOLERANCE and end > left + TIME_TOLERANCE:
                        problems.append(f"已拒绝剪段 {row.get('id')} 所在区间仍被剪掉")
                        break
            missing = [row for row in accepted if str(row.get("id")) not in deleted_ids]
            if problems:
                items.append(_item("剪段应用范围", "failed", "；".join(problems[:4])))
            elif missing:
                items.append(_item("剪段应用范围", "partial",
                                   f"接受 {len(accepted)} 段，实际按候选剪掉 {len(deleted_ids)} 段；"
                                   f"未生效的 {len(missing)} 段需核对是否受保护或被其他入口处理"))
            else:
                items.append(_item("剪段应用范围", "passed",
                                   f"接受 {len(accepted)} 段、拒绝 {len(rejected)} 段；"
                                   f"接受项已按候选剪掉，拒绝区间未被剪"))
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
    visible = ctx["visible_manifest"]
    if entries and visible:
        problems = []
        if len(entries) != len(visible):
            problems.append(f"条数不一致：SRT {len(entries)} 条、可见清单 {len(visible)} 条")
        for left, right in zip(entries, visible):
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
                               f"{len(entries)} 条可见字幕起止时间与清单一致（±{TIME_TOLERANCE}s）"))
    elif ctx["allow_empty"] and ctx["srt"] and ctx["srt"].is_file() and not entries and not visible:
        items.append(_item("SRT 与清单时间一致", "passed",
                           f"{len(manifest)} 条字幕全部主动隐藏，SRT 为空"))
    elif ctx["allow_empty"] and not visible:
        items.append(_item("SRT 与清单时间一致", "failed", "字幕全部主动隐藏，但 SRT 缺失"))
    else:
        items.append(_item("SRT 与清单时间一致", "not_tested", "缺 SRT 或清单，无法对照"))

    if ctx["srt"] and ctx["srt"].is_file():
        number_problems = _srt_number_problems(entries)
        if number_problems:
            items.append(_item("SRT 编号连续", "failed", "；".join(number_problems)))
        elif entries or (ctx["allow_empty"] and not visible):
            items.append(_item("SRT 编号连续", "passed",
                               f"共 {len(entries)} 条，编号从 1 连续递增"))
        else:
            items.append(_item("SRT 编号连续", "not_tested", "SRT 为空"))
    else:
        items.append(_item("SRT 编号连续", "not_tested", "SRT 缺失，编号未核"))

    rows = manifest or entries
    if rows:
        order_problems = []
        previous_end = None
        for position, row in enumerate(rows, start=1):
            start, end = _num(row.get("start")), _num(row.get("end"))
            if start is None or end is None:
                order_problems.append(f"第 {position} 条缺少可用时间")
                continue
            if end <= start:
                order_problems.append(f"第 {position} 条结束不晚于开始")
            if start < 0:
                order_problems.append(f"第 {position} 条开始时间为负（{start:.3f}s）")
            if previous_end is not None and start < previous_end - TIME_TOLERANCE:
                order_problems.append(f"第 {position} 条与上一条重叠")
            previous_end = end
        items.append(_item("时间轴顺序", "failed" if order_problems else "passed",
                           "；".join(order_problems[:3]) if order_problems
                           else f"{len(rows)} 条顺序递增、互不重叠"))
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
    plan = result.get("plan") if isinstance(result.get("plan"), dict) else None
    segments = plan.get("segments") if plan else None
    expected = _num(result.get("expected_duration"))
    if isinstance(segments, list) and segments and expected is not None:
        total, problems = 0.0, []
        previous = None
        for number, row in enumerate(segments, 1):
            if not isinstance(row, dict):
                problems.append(f"第 {number} 段不是对象")
                continue
            start, end = _num(row.get("start")), _num(row.get("end"))
            out_start, out_end = _num(row.get("out_start")), _num(row.get("out_end"))
            if None in (start, end, out_start, out_end):
                problems.append(f"第 {number} 段缺少剪后起止时间")
                continue
            total = max(total, out_end)
            allowed_overlap = 0.0
            if row.get("cut_before") is True and row.get("transition") == "xfade":
                transition_ms = _num(row.get("transition_ms"))
                if transition_ms is None or transition_ms <= 0:
                    problems.append(f"第 {number} 段 xfade 缺少有效转场时长")
                else:
                    allowed_overlap = transition_ms / 1000.0
            if previous is not None and out_start < previous - allowed_overlap - TIME_TOLERANCE:
                problems.append(f"第 {number} 段剪后时间与上一段重叠")
            previous = out_end
        if problems:
            items.append(_item("剪后时间轴一致", "failed", "；".join(problems[:4])))
        elif abs(total - expected) > 0.05:
            items.append(_item("剪后时间轴一致", "failed",
                               f"剪后时间轴末段 {total:.3f}s 与任务记录 {expected:.3f}s 不一致"))
        else:
            items.append(_item("剪后时间轴一致", "passed",
                               f"{len(segments)} 段，剪后末段 {total:.3f}s 与任务记录一致"))
    else:
        items.append(_item("剪后时间轴一致", "not_tested", "无速度/剪段计划，按原时间轴核验"))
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
    reviews = ctx.get("card_review")
    chapters = result.get("chapters")
    cards_meta = ctx.get("cards_meta")
    if reviews or chapters or cards_meta:
        problems = []
        warnings = []
        for row in reviews or []:
            if isinstance(row, dict) and row.get("needs_review") and row.get("review_reason"):
                problems.append(f"卡片 {row.get('id') or row.get('text')}：{row.get('review_reason')}")
        cards = chapters if isinstance(chapters, list) else []
        if not cards and isinstance(cards_meta, list):
            cards = [
                dict(label=row.get("label"),
                     start=(_num(row.get("start_ms")) or 0.0) / 1000.0,
                     end=(_num(row.get("end_ms")) or 0.0) / 1000.0)
                for row in cards_meta
                if isinstance(row, dict)
            ]
        output_time = _num((ctx["output_info"] or {}).get("duration"))
        previous = None
        for number, row in enumerate(cards, 1):
            if not isinstance(row, dict):
                continue
            at = _num(row.get("start"))
            if at is None or at < 0:
                problems.append(f"第 {number} 张卡时间无效")
            elif previous is not None and at < previous - TIME_TOLERANCE:
                problems.append(f"第 {number} 张卡早于上一张")
            elif output_time is not None and at > output_time + 0.05:
                problems.append(f"第 {number} 张卡超出成片时长")
            previous = at
        # 对照原配置里的章节时间和剪后计划，检查 D 是否把章节卡映射到剪后时间。
        raw_chapters = (ctx.get("options") or {}).get("chapters")
        plan = result.get("plan") if isinstance(result.get("plan"), dict) else None
        segments = plan.get("segments") if plan else None
        if (cards_meta and isinstance(raw_chapters, str) and raw_chapters.strip()
                and isinstance(segments, list) and segments):
            chunks = []
            for line in raw_chapters.strip().splitlines():
                match = re.fullmatch(r"(\d+):([0-5]\d)(?:\.(\d{1,3}))?\s+(.{1,12})", line.strip())
                if match:
                    seconds = int(match[1]) * 60 + int(match[2])
                    if match[3]:
                        seconds += int(match[3]) / (10 ** len(match[3]))
                    chunks.append((seconds, match[4]))
            intro = 1.2 if ctx.get("visible_manifest") and any(t == 0 for t, _ in chunks) else 0.0
            if len(chunks) == len(cards):
                for number, ((original, label), card) in enumerate(zip(chunks, cards), 1):
                    if original == 0:
                        expected = 0.0
                    else:
                        expected = None
                        for segment in segments:
                            start = _num(segment.get("start"))
                            end = _num(segment.get("end"))
                            out_start = _num(segment.get("out_start"))
                            speed = _num(segment.get("speed")) or 1.0
                            if None in (start, end, out_start):
                                continue
                            if start <= original < end:
                                expected = out_start + (original - start) / speed
                                break
                        if expected is not None:
                            expected += intro
                    actual = _num(card.get("start"))
                    if expected is not None and actual is not None and abs(actual - expected) > 0.25:
                        warnings.append(
                            f"第 {number} 张卡「{label}」在 {actual:.2f}s，按剪后计划应在 {expected:.2f}s")
        if problems:
            items.append(_item("卡片时间与关联", "partial" if reviews else "failed",
                               "；".join(problems[:4])))
        elif warnings:
            items.append(_item("卡片时间与关联", "partial", "；".join(warnings[:4])))
        else:
            items.append(_item("卡片时间与关联", "passed",
                               f"{len(cards)} 张卡片时间递增、在成片范围内且与剪后计划一致，无待复核卡片"))
    else:
        items.append(_item("卡片时间与关联", "not_tested", "没有章节卡或卡片复核记录"))
    return _category("视觉与动效", items)


def _check_output(result, ctx):
    items = []
    video, srt = ctx["video"], ctx["srt"]
    missing = []
    if not (video and video.is_file() and video.stat().st_size):
        missing.append("成片 MP4 缺失或为空")
    srt_empty_allowed = bool(ctx["allow_empty"] and not ctx["visible_manifest"])
    if not (srt and srt.is_file()) or (not srt.stat().st_size and not srt_empty_allowed):
        missing.append("SRT 缺失或为空")
    if missing:
        items.append(_item("成片与字幕文件", "failed", "；".join(missing)))
    else:
        visible = ctx["visible_manifest"]
        if srt.stat().st_size:
            items.append(_item("成片与字幕文件", "passed",
                               f"成片 {video.stat().st_size / 1048576:.1f}MB、SRT 存在非空"))
        else:
            items.append(_item("成片与字幕文件", "passed",
                               f"成片 {video.stat().st_size / 1048576:.1f}MB、SRT 存在且为空"
                               f"（{len(ctx['manifest'])} 条字幕全部主动隐藏）"))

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
    expected, expected_reason = _expected_output_duration(result, ctx, source, removed, spans)
    actual = _num(info.get("duration"))
    if expected is None or actual is None:
        items.append(_item("时长与删段一致", "not_tested", "缺原片或成片时长"))
    else:
        fps = _num(info.get("fps")) or _num(source.get("fps")) or 0
        tolerance = max(2.0 / fps, 0.1) if fps else 0.2
        detail = f"{expected_reason} = {expected:.3f}s，成片 {actual:.3f}s"
        ok = abs(actual - expected) <= tolerance
        items.append(_item("时长与删段一致", "passed" if ok else "failed",
                           detail + (f"，相差 {abs(actual - expected):.3f}s 在 {tolerance:.3f}s 容差内"
                                     if ok else f"，相差 {abs(actual - expected):.3f}s 超出 {tolerance:.3f}s 容差")))

    status, detail = _decode_media(video, actual)
    items.append(_item("整片可解码", status, detail))

    visible = ctx["visible_manifest"]
    if visible:
        problems = _srt_delivery_problems(ctx["srt_entries"], ctx["manifest"])
        if problems:
            items.append(_item("SRT 可交付", "failed", "；".join(problems[:4])))
        else:
            items.append(_item("SRT 可交付", "passed",
                               f"{len(ctx['srt_entries'])} 条可解析，编号连续、文本与起止时间都与可见清单一致"))
    elif ctx["allow_empty"] and srt and srt.is_file():
        if ctx["srt_entries"]:
            items.append(_item("SRT 可交付", "failed",
                               f"全部字幕已主动隐藏，但 SRT 仍有 {len(ctx['srt_entries'])} 条"))
        else:
            items.append(_item("SRT 可交付", "passed",
                               f"全部 {len(ctx['manifest'])} 条字幕主动隐藏，SRT 为空、无残留条目"))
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
                elif not visible and not events:
                    items.append(_item("ASS 字幕可交付", "passed",
                                       "全部字幕主动隐藏，ASS 未烧录任何可见字幕"))
                else:
                    items.append(_item("ASS 字幕可交付", "passed",
                                       f"ASS 正文层 {len(events)} 条，正文与起止时间与可见清单一致"))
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
    base_task = result.get("base_task") or (ctx.get("options") or {}).get("base_task")
    if base_task:
        valid = isinstance(base_task, str) and len(base_task) == 32 and base_task.isalnum()
        problems = []
        if not valid:
            problems.append("base_task 不是 32 位任务标识")
        if result.get("base_task") and ctx.get("options") and ctx["options"].get("base_task") \
                and result["base_task"] != ctx["options"]["base_task"]:
            problems.append("结果与原任务记录的 base_task 不一致")
        if ctx.get("reburn") and not ctx.get("edited"):
            problems.append("重烧任务缺少编辑字幕")
        if problems:
            items.append(_item("重生成关联", "failed", "；".join(problems)))
        elif result.get("expected_duration") is None and not result.get("plan"):
            items.append(_item("重生成关联", "partial", "关联原任务存在，但没有剪后计划或预计时长"))
        else:
            items.append(_item("重生成关联", "passed",
                               "关联原任务已保留，剪后计划/预计时长齐全"))
    return _category("输出完整", items)


def _srt_delivery_problems(entries, manifest):
    """交付用的一致性比对：条数、文本、起止时间任一不一致都要报出来。"""
    problems = []
    manifest = _visible_rows(manifest)
    if len(entries) != len(manifest):
        problems.append(f"条数不一致：SRT {len(entries)} 条、清单 {len(manifest)} 条")
    problems.extend(_srt_number_problems(entries))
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


def _expected_output_duration(result, ctx, source, removed, spans=0):
    """按剪后时间轴（变速/转场/章节开场）计算预期时长。"""
    options = ctx.get("options") or {}
    visible = ctx.get("visible_manifest") or []
    intro = 0.0
    try:
        from .studio import has_opening_chapter
        # B 的开场章节卡只在有可见字幕、确实生成 asset 时才垫 1.2s；
        # 全部字幕主动隐藏时 asset 为空，不会垫开场，不能把 1.2s 算进预期。
        if visible and has_opening_chapter(options.get("chapters")):
            intro = 1.2
    except Exception:  # noqa: BLE001 - 章节模块缺失时按无开场处理
        intro = 0.0
    plan = result.get("plan") if isinstance(result.get("plan"), dict) else None
    segments = plan.get("segments") if plan else None
    if isinstance(segments, list) and segments:
        last = _num(segments[-1].get("out_end"))
        if last is not None:
            detail = f"剪后时间轴 {last:.3f}s"
            if intro:
                detail += f" + 开场章节卡 {intro:.3f}s"
            return max(0.0, last + intro), detail
    if ctx.get("reburn") and result.get("clean_source"):
        clean = Path(str(result["clean_source"]))
        if clean.is_file():
            info, _error = _probe_media(clean)
            duration = _num(info.get("duration")) if isinstance(info, dict) else None
            if duration is not None:
                if clean.name == "intro_padded.mp4":
                    # 上次成片的素材已经含 1.2s 开场；重烧时不再重复垫开场。
                    return duration, f"重烧输入素材 {clean.name} 已含开场，时长 {duration:.3f}s"
                if intro:
                    return duration + intro, (
                        f"重烧输入素材 {clean.name} 时长 {duration:.3f}s + 开场章节卡 {intro:.3f}s")
                return duration, f"重烧输入素材 {clean.name} 时长 {duration:.3f}s"
    planned = _num(result.get("expected_duration"))
    if planned is not None:
        detail = f"任务记录的剪后时长 {planned:.3f}s"
        if intro:
            detail += f" + 开场章节卡 {intro:.3f}s"
        return max(0.0, planned + intro), detail
    base = _num(source.get("duration")) if source else None
    if base is not None:
        return max(0.0, base - removed), f"原片 {base:.3f}s 减去 {removed:.3f}s（{spans} 段）"
    return None, ""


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
