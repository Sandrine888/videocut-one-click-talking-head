"""D 模块 · 视频动效（PRD.md）

功能：字幕淡入（80–150ms）、每条最多 1 个重点词高亮、章节角标、
「无动效/轻动效」对照样片、逐帧几何自检；
横竖屏缩放/裁切互转（crop_plan/fit_video，保证人物保守区不被裁掉）。

技术路线（已定死，见 PRD 2.2）：
    pysubs2 生成 ASS 特效标签 -> ffmpeg 内置 libass 单次烧录（-c:a copy，不改时长）。

边界：只读 A 的模板配置；不改 C 的断句文本；不碰 B/E 的文件。
独立运行：python -m videocut.render.effects --demo

跨模块接口契约（与 A/B/C/E 配对用，详见 docs/D模块_接口契约.md）
------------------------------------------------------------------
输入（均为 JSON 可序列化对象；时间单位：字幕/章节一律「秒(float, s)」，淡入「毫秒(int, ms)」）：
  segments : List[Dict]  必填。C 的字幕片段，每条字段：
      index : int   可选，缺省按 1 起序号补齐
      start : float 必填，秒，>= 0
      end   : float 必填，秒，> start
      text  : str   必填，非空；C 断句后的最终文本，D 不改内容
  template : Dict | str 必填。A 的模板配置 dict 或 JSON 文件路径；
      缺字段自动用 DEFAULT_TEMPLATE 补齐；effects.fade_in_ms 单位 ms，越界钳制 80–150，
      0=完整关闭淡入（不被钳制重启）；effects.fade_out_ms 单位 ms，默认 0（B 契约要求
      \fad(in,0)），模板显式给出时启用淡出；可选 short_cue_s（秒）开启短字幕动画缩短
  segments 可选字段 highlight_at : float 秒 —— 词级时间可靠时高亮变色时刻（会把该条
      拆为变色前后两个连续事件，B 的 cue_count 契约需关闭此项才能使用）
  chapters : List[Dict] | None 可选。章节切换点，每条字段：
      start : float 必填，秒，>= 0，整体按 start 单调递增
      label : str   必填，非空；None/[] 表示不加角标
  video    : str | Path 必填（仅 render / render_pair / burn）。原片路径，须存在。
输出：
  render_ass(segments, template, chapters, ..., meta_path=None) -> str  ASS 路径
  highlight_metadata(segments, template) -> List[Dict]
      v1.5 每条字幕实际高亮词 [{index,start,end,text,highlight_word}]（秒），
      轻动效版 ASS 的 [Script Info] D-Highlights 内嵌同一份 JSON；
      render()/render_pair() 另落盘 <out_dir>/d_highlights.json（RenderResult.highlight_meta）
  render(video, segments, template, chapters, ..., fit="off|auto|crop|pad") -> RenderResult
      字段：orientation / ass_light / ass_noeffects / mp4_light / mp4_noeffects
            / report_path / checks（挡脸/贴边/超两行违规计数）/ valid / fit
            （缩放裁切方案）/ highlight_meta（元数据 JSON 路径），可 .to_dict()
  crop_plan(src_w, src_h, dst_w, dst_h, mode) -> Dict    纯几何缩放/裁切方案
  fit_video(video, out_path, target, mode) -> Dict       烧字幕前的横竖屏互转
错误处理（全部继承 EffectsError；CLI 退出码 2）：
  InputError  (ValueError)  字段缺失/类型错/时间非法/配置非法
  MediaError  (RuntimeError) 视频不存在、ffprobe 读不出分辨率或时长
  RenderError (RuntimeError) ffmpeg 烧录失败（消息含 stderr 尾部）
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import pysubs2


# ---------------------------------------------------------------------------
# 0. 接口错误类型（跨模块配对用，见模块 docstring 契约）
# ---------------------------------------------------------------------------

class EffectsError(Exception):
    """D 模块错误基类。"""


class InputError(EffectsError, ValueError):
    """输入字段缺失、类型错误、时间非法（start>=end、负数、空列表）、配置非法。"""


class MediaError(EffectsError, RuntimeError):
    """视频文件不存在，或 ffprobe 读不出分辨率/时长。"""


class RenderError(EffectsError, RuntimeError):
    """ffmpeg 烧录失败、ASS 落盘失败（消息含 stderr 尾部）。"""


def _num(value, name: str, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{where} 的 {name} 必须是数字（秒），收到 {type(value).__name__}: {value!r}")
    return float(value)


def _normalize_text(text: str) -> str:
    """把真实换行统一成 ASS 分行符 `\\N`（字面反斜杠+N）。

    pysubs2 从 SRT 载入的内部换行本身就是字面 `\\N`；API 调用方可能传真实
    `\\n`。真实换行写进 ASS 会把 Dialogue 行截断（第二行丢失），必须归一。
    C 已排好的分行一律保留，不合并、不重排。
    """
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\\N".join(re.split(r"\\N|\n", t))


def validate_segments(segments) -> List[Dict]:
    """校验并规范化 segments（补 index、时间转 float 秒、分行归一为 \\N）。非法时抛 InputError。"""
    if not isinstance(segments, (list, tuple)) or not segments:
        raise InputError("segments 必须是非空列表")
    out: List[Dict] = []
    for i, seg in enumerate(segments, 1):
        where = f"segments[{i - 1}]"
        if not isinstance(seg, dict):
            raise InputError(f"{where} 必须是对象(dict)，收到 {type(seg).__name__}")
        for key in ("start", "end", "text"):
            if key not in seg:
                raise InputError(f"{where} 缺少必填字段 {key!r}")
        start = _num(seg["start"], "start", where)
        end = _num(seg["end"], "end", where)
        if start < 0:
            raise InputError(f"{where}.start 不能为负: {start}")
        if end <= start:
            raise InputError(f"{where} 需要 end > start，收到 start={start} end={end}")
        if not isinstance(seg["text"], str) or not seg["text"].strip():
            raise InputError(f"{where}.text 必须是非空字符串")
        index = seg.get("index", i)
        if not isinstance(index, int) or isinstance(index, bool):
            raise InputError(f"{where}.index 必须是整数，收到 {index!r}")
        out_seg = {"index": index, "start": start, "end": end,
                   "text": _normalize_text(seg["text"].strip())}
        if seg.get("highlight_at") is not None:
            # 15：词级时间（可选）——高亮变色时刻，秒；越界值保留给 build_ass
            # 做保守回退（回退为整条静态高亮），不在校验层丢弃。
            out_seg["highlight_at"] = _num(seg["highlight_at"], "highlight_at", where)
        if seg.get("quote"):
            # 进阶版金句标记：True 时该条按模板 quote_ms 上浮淡入一次。
            if not isinstance(seg["quote"], bool):
                raise InputError(f"{where}.quote 必须是布尔值，收到 {seg['quote']!r}")
            out_seg["quote"] = True
        out.append(out_seg)
    return out


def validate_chapters(chapters) -> List[Dict]:
    """校验并规范化 chapters（None/[] 合法=不加角标）。非法时抛 InputError。"""
    if chapters is None:
        return []
    if not isinstance(chapters, (list, tuple)):
        raise InputError(f"chapters 必须是列表或 None，收到 {type(chapters).__name__}")
    out: List[Dict] = []
    for i, ch in enumerate(chapters):
        where = f"chapters[{i}]"
        if not isinstance(ch, dict):
            raise InputError(f"{where} 必须是对象(dict)，收到 {type(ch).__name__}")
        for key in ("start", "label"):
            if key not in ch:
                raise InputError(f"{where} 缺少必填字段 {key!r}")
        start = _num(ch["start"], "start", where)
        if start < 0:
            raise InputError(f"{where}.start 不能为负: {start}")
        if not isinstance(ch["label"], str) or not ch["label"].strip():
            raise InputError(f"{where}.label 必须是非空字符串")
        out.append({"start": start, "label": ch["label"].strip()})
    for a, b in zip(out, out[1:]):
        if b["start"] <= a["start"]:
            raise InputError(f"chapters 必须按 start 严格递增: {a['start']} -> {b['start']}")
    return out


# ---------------------------------------------------------------------------
# 默认数据（PRD 3.1：v1 用自造样例，字段约定即内部接口）
# ---------------------------------------------------------------------------

DEFAULT_TEMPLATE: Dict = {
    "orientation": "portrait",
    "chars_per_line": {"portrait": [12, 16], "landscape": [18, 24]},
    "english_chars_per_line": [35, 45],
    "max_lines": 2,
    "manual_text": False,
    "safe_area": {"left_pct": 8, "right_pct": 8, "bottom_pct": 15},
    "font": {"name": "Microsoft YaHei", "size_portrait": 48, "size_landscape": 36},
    "colors": {
        "primary": "&H00FFFFFF",
        "outline": "&H00000000",
        "highlight": "&H0000FFFF",
    },
    "effects": {
        "fade_in_ms": 100,
        "fade_out_ms": 0,
        "quote_ms": 0,
        "highlight_max_per_segment": 1,
        "badge": {"enabled": True, "position": "top_right", "shrink_when_speaking": True},
    },
}

# v1 内置样例术语表（正式术语表归 C 维护，这里仅供 demo 与选词规则使用）
SAMPLE_GLOSSARY: List[str] = [
    "FunASR", "VideoCut", "FFmpeg", "OpenAI", "Claude", "GPT",
    "API", "SRT", "ASS", "MP4", "H.264", "AAC", "Whisper",
    "ASR", "LLM",
]

DEMO_SEGMENTS: List[Dict] = [
    {"index": 1, "start": 0.5, "end": 3.0, "text": "大家好，欢迎来到我的频道。"},
    {"index": 2, "start": 3.2, "end": 6.0, "text": "今天聊聊 FunASR 的用法。"},
    {"index": 3, "start": 6.5, "end": 9.0, "text": "这个功能提升了 30% 的效率。"},
    {"index": 4, "start": 9.2, "end": 11.5, "text": "我们下期再见。"},
]

DEMO_CHAPTERS: List[Dict] = [
    {"start": 0.0, "label": "开场"},
    {"start": 6.5, "label": "第2节 · 实操"},
]

PLAY_RES = {"portrait": (1080, 1920), "landscape": (1920, 1080)}

FADE_MIN_MS, FADE_MAX_MS = 80, 150


# ---------------------------------------------------------------------------
# 1. load_template
# ---------------------------------------------------------------------------

def _deep_merge(base: Dict, override: Dict) -> Dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _check_template_structure(user: Dict, defaults: Dict, path: str = "template") -> None:
    """合并前先校验嵌套小节结构：默认值为 dict 的键，用户值必须是 dict。

    防止 {"effects": null} 之类在深层字段读取时才炸出裸 TypeError。
    """
    for k, v in (user or {}).items():
        d = defaults.get(k)
        if isinstance(d, dict):
            if not isinstance(v, dict):
                raise InputError(f"{path}.{k} 必须是对象(dict)，收到 {v!r}")
            _check_template_structure(v, d, f"{path}.{k}")


def load_template(path: Optional[Union[str, Dict]] = None) -> Dict:
    """读配置、校验区间、缺字段用默认值补齐。fade_in_ms 越界钳制到 80–150。

    参数可为 JSON 文件路径、已解析的 dict，或 None（全默认）。
    配置非法时抛 InputError。
    """
    user: Dict = {}
    if isinstance(path, dict):
        user = copy.deepcopy(path)
    elif path:
        p = Path(path)
        if not p.exists():
            raise InputError(f"模板配置 JSON 文件不存在: {path}")
        try:
            user = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise InputError(f"模板配置 JSON 解析失败: {path}: {e}") from e
        if not isinstance(user, dict):
            raise InputError(f"模板配置必须是 JSON 对象，收到 {type(user).__name__}")
    _check_template_structure(user, DEFAULT_TEMPLATE)
    tpl = _deep_merge(DEFAULT_TEMPLATE, user)

    if not isinstance(tpl["orientation"], str) or tpl["orientation"] not in PLAY_RES:
        raise InputError(f"orientation 必须是 portrait/landscape，收到 {tpl['orientation']!r}")
    fade = tpl["effects"]["fade_in_ms"]
    if isinstance(fade, bool) or not isinstance(fade, (int, float)):
        raise InputError(f"effects.fade_in_ms 必须是毫秒数(int, ms)或 0=关闭，收到 {fade!r}")
    if fade == 0:
        pass  # 15：0 = 完整关闭淡入，不参与 80–150 钳制，防止下限把动效“夹回来”
    elif not (FADE_MIN_MS <= fade <= FADE_MAX_MS):
        clamped = max(FADE_MIN_MS, min(FADE_MAX_MS, fade))
        print(f"[effects] 警告: fade_in_ms={fade} 越界，钳制为 {clamped}")
        tpl["effects"]["fade_in_ms"] = int(clamped)
    else:
        tpl["effects"]["fade_in_ms"] = int(fade)
    fade_out = tpl["effects"].get("fade_out_ms", 0)
    if isinstance(fade_out, bool) or not isinstance(fade_out, (int, float)):
        raise InputError(f"effects.fade_out_ms 必须是毫秒数(int, ms)，收到 {fade_out!r}")
    if fade_out:
        # 15 建议淡出 80ms；上限放宽到 1000ms，越界钳制并警告。
        clamped = max(FADE_MIN_MS, min(1000, fade_out)) if fade_out < FADE_MIN_MS \
            else min(1000, fade_out)
        if clamped != fade_out:
            print(f"[effects] 警告: fade_out_ms={fade_out} 越界，钳制为 {clamped}")
        tpl["effects"]["fade_out_ms"] = int(clamped)
    else:
        tpl["effects"]["fade_out_ms"] = 0
    quote_ms = tpl["effects"].get("quote_ms", 0)
    if isinstance(quote_ms, bool) or not isinstance(quote_ms, (int, float)):
        raise InputError(f"effects.quote_ms 必须是毫秒数(int, ms)，收到 {quote_ms!r}")
    if quote_ms:
        # 进阶版金句上浮：0=关闭；建议 150ms，钳制 80–600ms。
        clamped = max(80, min(600, quote_ms))
        if clamped != quote_ms:
            print(f"[effects] 警告: quote_ms={quote_ms} 越界，钳制为 {clamped}")
        tpl["effects"]["quote_ms"] = int(clamped)
    else:
        tpl["effects"]["quote_ms"] = 0
    short_cue = tpl.get("short_cue_s", tpl["effects"].get("short_cue_s"))
    if short_cue is not None and (isinstance(short_cue, bool)
                                  or not isinstance(short_cue, (int, float))
                                  or short_cue <= 0):
        raise InputError(f"short_cue_s 必须是正秒数，收到 {short_cue!r}")
    for orient in ("portrait", "landscape"):
        cpl = tpl["chars_per_line"].get(orient)
        if not (isinstance(cpl, list) and len(cpl) == 2
                and all(isinstance(v, int) and not isinstance(v, bool) for v in cpl)):
            raise InputError(f"chars_per_line.{orient} 必须是 2 个整数的列表，收到 {cpl!r}")
    ecpl = tpl.get("english_chars_per_line")
    if not (isinstance(ecpl, list) and len(ecpl) == 2
            and all(isinstance(v, int) and not isinstance(v, bool) for v in ecpl)):
        raise InputError(f"english_chars_per_line 必须是 2 个整数的列表，收到 {ecpl!r}")
    if not isinstance(tpl.get("manual_text"), bool):
        raise InputError(f"manual_text 必须是布尔值，收到 {tpl.get('manual_text')!r}")
    return tpl


def _burn_font(name: str) -> str:
    """A-1：把界面字体名映射为随包字体的内部字族名，保证 libass 烧录命中真实字形。

    未知名称原样透传（系统字体仍可用）；manifest 缺失时同样透传。
    """
    try:
        from videocut.subtitle_style import resolve_bundled_font
        return resolve_bundled_font(name) or name
    except Exception:
        return name


# ---------------------------------------------------------------------------
# 2. pick_highlight_word（PRD F2：术语 -> 数字 -> 中文数字量词 -> 不高亮，每条最多 1 个）
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")

# D-1（验收 B 清单）：C 未把「十二个社区」规范化为「12个」时，中文数字+量词兜底高亮。
# 必须带量词才触发，避免「一切 / 是否 / 第一」等误高亮。
_CN_NUM_RE = re.compile(
    r"[零〇一二两三四五六七八九十百千万亿]{1,8}"
    r"[个份段条件种名位次天年月日块句项张台间元秒倍成回轮篇集期档家口]位?")


def pick_highlight_word(text: str, glossary: Optional[List[str]] = None) -> Optional[str]:
    """返回文本中应高亮的词；无命中返回 None。规则机械可验证。

    优先级：术语表 -> 阿拉伯数字 -> 中文数字+量词（D-1 兜底，见 _CN_NUM_RE）。
    """
    glossary = SAMPLE_GLOSSARY if glossary is None else glossary
    best: Optional[Tuple[int, int, str]] = None  # (pos, -len, word)
    for term in glossary:
        pos = text.find(term)
        if pos >= 0:
            key = (pos, -len(term))
            if best is None or key < (best[0], best[1]):
                best = (pos, -len(term), term)
    if best:
        return best[2]
    m = _NUM_RE.search(text)
    if m:
        return m.group(0)
    m = _CN_NUM_RE.search(text)
    return m.group(0) if m else None


def _template_terms(template: Dict) -> Optional[List[str]]:
    """A 预设的高亮词表（accent_terms，兼容 glossary 键）；None=未配置，用 D 内置样例词表。

    词表顺序即优先级（与 A 的 _accent_span「列表顺序优先」口径一致）。
    """
    terms = template.get("accent_terms", template.get("glossary"))
    if terms is None:
        return None
    if not isinstance(terms, (list, tuple)) or any(
            not isinstance(t, str) or not t.strip() for t in terms):
        raise InputError(
            f"accent_terms/glossary 必须是非空字符串列表，收到 {terms!r}")
    return [t.strip() for t in terms]


def _pick_highlight(c_lines: List[str], max_chars: int, template: Dict) -> Optional[str]:
    """高亮选词唯一口径（build_ass 与 highlight_metadata 共用，保证预览=成片）。

    配置了 A 预设词表时按词表顺序取第一个命中的词（不再落到数字规则，
    避免 D 单方面高亮、A/E 预览不高的不一致）；未配置时沿用
    pick_highlight_word（样例词表最早出现优先，其次数字）。
    词跨 C 分行、或可见字数超一行时放弃高亮，绝不拆词。
    """
    text = "".join(c_lines)
    terms = _template_terms(template)
    if terms is not None:
        cand = next((t for t in terms if t in text), None)
    else:
        cand = pick_highlight_word(text)
    if cand and _visible_len(cand) <= max_chars and any(cand in ln for ln in c_lines):
        return cand
    return None


def highlight_metadata(segments: List[Dict],
                       template: Union[str, Dict, None] = None) -> List[Dict]:
    """v1.5：暴露每条字幕实际选中的高亮词，供 E 前端叠加层同步高亮。

    与 build_ass 完全相同的选词逻辑（含分行/字数约束），返回
    [{"index", "start", "end", "text", "highlight_word": str|None}]，
    时间单位为秒(float)。非法输入抛 InputError。
    """
    tpl = load_template(template)
    max_chars = tpl["chars_per_line"][tpl["orientation"]][1]
    out: List[Dict] = []
    for seg in validate_segments(segments):
        hl = _pick_highlight(seg["text"].split("\\N"), max_chars, tpl)
        out.append({"index": seg["index"], "start": seg["start"], "end": seg["end"],
                    "text": seg["text"], "highlight_word": hl})
    return out


def write_highlight_metadata(segments: List[Dict], template: Union[str, Dict, None],
                             path: str) -> str:
    """把 highlight_metadata() 以 d_contract.json 同款 schema 头写入 JSON，返回路径。"""
    payload = {"schema_version": 1, "owner": "D",
               "generated_by": "videocut.render.effects",
               "highlights": highlight_metadata(segments, template)}
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as e:
        raise RenderError(f"高亮元数据写入失败: {p}: {e}") from e
    return str(p)


# ---------------------------------------------------------------------------
# 文本折行与宽度估算（几何自检用）
# ---------------------------------------------------------------------------

def _visible_len(text: str) -> int:
    """与 A/C 统一的可见字数口径：不计空白字符，标点计一字。"""
    return sum(1 for ch in text if not ch.isspace())


def wrap_text(text: str, max_chars: int, keep_word: Optional[str] = None) -> List[str]:
    """按每行最大可见字数贪心折行（含标点、不计空白，与 A/C 口径一致）。

    keep_word 给出时，该词作为不可分割整体参与折行：放不下就把整词挪到
    下一行开头，保证高亮标签不跨行（AC2 每条 ≤1 个高亮标签）。
    text 不应含分行符（调用方先按 \\N 拆开再逐行折）。
    """
    if keep_word and 0 < _visible_len(keep_word) <= max_chars and keep_word in text:
        pos = text.find(keep_word)
        tokens = (list(text[:pos]) + [keep_word]
                  + list(text[pos + len(keep_word):]))
    else:
        tokens = list(text)
    lines, cur = [], ""
    for tk in tokens:
        if cur and _visible_len(cur) + _visible_len(tk) > max_chars:
            lines.append(cur)
            cur = tk
        else:
            cur += tk
    if cur:
        lines.append(cur)
    return lines or [""]


_CJK_IDEOGRAPH = re.compile(r"[\u3400-\u9fff]")
_ASCII_LETTER = re.compile(r"[A-Za-z]")


def _is_english_line(text: str) -> bool:
    return bool(_ASCII_LETTER.search(text)) and not _CJK_IDEOGRAPH.search(text)


def _est_line_width(line: str, fs: float) -> float:
    """保守估算行宽：CJK 全角=fs，ASCII≈0.55fs。"""
    return sum(fs if ord(c) > 0x2E80 else fs * 0.55 for c in line)


def _inline_color(style_color: str) -> str:
    """ASS 样式色 &HAABBGGRR -> 内联 \\c 用的 &HBBGGRR&。"""
    s = style_color.replace("&H", "").replace("&", "")
    if len(s) == 8:
        s = s[2:]
    return f"&H{s}&"


# ---------------------------------------------------------------------------
# 3. build_ass（核心：同一输入，effects_on 开关决定有无特效标签）
# ---------------------------------------------------------------------------

def build_ass(
    segments: List[Dict],
    template: Dict,
    chapters: Optional[List[Dict]] = None,
    effects_on: bool = True,
) -> pysubs2.SSAFile:
    """核心：同一份输入，effects_on 开关决定有无特效标签。

    输入校验见模块 docstring 契约；非法输入抛 InputError。
    """
    segments = validate_segments(segments)
    chapters = validate_chapters(chapters)
    if not isinstance(template, dict):
        raise InputError(f"template 必须是 dict（可先经 load_template 补齐），收到 {type(template).__name__}")
    orient = template["orientation"]
    w, h = PLAY_RES[orient]
    fs = template["font"]["size_portrait" if orient == "portrait" else "size_landscape"]
    max_chars = template["chars_per_line"][orient][1]
    english_max_chars = int(template.get("english_chars_per_line", [35, 45])[1])
    manual_text = bool(template.get("manual_text"))
    safe = template["safe_area"]
    margin_lr = int(w * safe["left_pct"] / 100)
    margin_v = int(h * safe["bottom_pct"] / 100)
    colors = template["colors"]
    fade_ms = template["effects"]["fade_in_ms"]
    fade_out_ms = template["effects"].get("fade_out_ms", 0)
    quote_ms = int(template["effects"].get("quote_ms", 0) or 0)
    short_cue_s = template.get("short_cue_s", template["effects"].get("short_cue_s"))
    hl_inline = _inline_color(colors["highlight"])
    pr_inline = _inline_color(colors["primary"])

    subs = pysubs2.SSAFile()
    subs.info["Title"] = "videocut D-module effects"
    subs.info["PlayResX"] = str(w)
    subs.info["PlayResY"] = str(h)
    subs.info["WrapStyle"] = "2"  # 不自动折行，只认 \N
    subs.info["ScaledBorderAndShadow"] = "yes"

    subs.styles["Default"] = pysubs2.SSAStyle(
        fontname=_burn_font(template["font"]["name"]),
        fontsize=fs,
        primarycolor=colors["primary"],
        secondarycolor=colors["primary"],
        outlinecolor=colors["outline"],
        backcolor="&H80000000",
        bold=False,
        borderstyle=1,
        outline=2,
        shadow=0,
        alignment=pysubs2.Alignment.BOTTOM_CENTER,  # 底部居中
        marginl=margin_lr,
        marginr=margin_lr,
        marginv=margin_v,
        encoding=1,
    )

    # ---- 字幕事件（C 的分行是 canonical：先按 \N 拆，再逐行折行）----
    max_lines = int(template.get("max_lines", 2))
    highlights: List[Dict] = []
    for seg in segments:
        text = seg["text"]
        c_lines = text.split("\\N")

        hl_word = _pick_highlight(c_lines, max_chars, template) if effects_on else None
        highlights.append({"index": seg["index"], "start": seg["start"],
                           "end": seg["end"], "text": text, "highlight_word": hl_word})

        final_lines: List[str] = []
        if manual_text:
            final_lines = list(c_lines)
        else:
            for cl in c_lines:
                limit = english_max_chars if _is_english_line(cl) else max_chars
                final_lines.extend(wrap_text(cl, limit, hl_word))
            if len(final_lines) > max_lines:
                raise InputError(
                    f"第 {seg['index']} 条字幕折行后 {len(final_lines)} 行，"
                    f"超过 max_lines={max_lines}（D 不改 C 文本，请 C 侧重新断句）: "
                    f"{text.replace(chr(92) + 'N', ' / ')[:30]}…")

        rendered = []
        hl_done = False
        for line in final_lines:
            if hl_word and not hl_done and hl_word in line:
                p = line.find(hl_word)
                line = (line[:p]
                        + "{\\c" + hl_inline + "}"
                        + line[p:p + len(hl_word)]
                        + "{\\c" + pr_inline + "}"
                        + line[p + len(hl_word):])
                hl_done = True
            rendered.append(line)

        body = "\\N".join(rendered)
        events: List[pysubs2.SSAEvent] = []
        seg_start = pysubs2.make_time(s=seg["start"])
        seg_end = pysubs2.make_time(s=seg["end"])
        if not effects_on:
            events.append(pysubs2.SSAEvent(start=seg_start, end=seg_end,
                                           text=body, style="Default", layer=0))
        else:
            fi, fo = int(fade_ms), int(fade_out_ms)
            if short_cue_s is not None and (seg["end"] - seg["start"]) < float(short_cue_s):
                # 15：短字幕用更短动画，淡入不吃掉大半显示时间。
                cap = int((seg["end"] - seg["start"]) * 300)  # ≤30% 时长
                fi, fo = min(fi, cap), min(fo, cap)
            at = seg.get("highlight_at")
            quote = bool(quote_ms and seg.get("quote"))
            split = (hl_word and hl_done and at is not None and effects_on
                     and not isinstance(at, bool) and isinstance(at, (int, float))
                     and seg["start"] < float(at) < seg["end"])
            if quote:
                # 金句整条只做一次「上浮+淡入」，词级分事件会让移动落在半截事件上，
                # 因此金句段禁用 split，保留整条静态高亮。
                split = False
            if split:
                # 词级时间可靠时：变色只发生在读到该词的一刻（一个前色后色的
                # 连续事件对）；时间缺失/越界则维持整条静态高亮（保守回退）。
                cut = pysubs2.make_time(s=float(at))
                events.append(pysubs2.SSAEvent(
                    start=seg_start, end=cut, style="Default", layer=0,
                    text=("{\\fad(%d,0)}" % fi if fi else "") + "\\N".join(final_lines)))
                events.append(pysubs2.SSAEvent(start=cut, end=seg_end,
                                               text=body, style="Default", layer=0))
            elif fi or fo or quote:
                # 金句段全事件只允许一组淡入标签：\move 与 \fad 各一次，
                # 淡入关闭时借用 quote_ms 保证「上浮淡入一次」而非两次。
                tag = ""
                if quote:
                    tag += (r"{\move(%d,%d,%d,%d,0,%d)}"
                            % (w // 2, h - margin_v + fs // 2, w // 2, h - margin_v,
                               quote_ms))
                fi_eff = fi or (quote_ms if quote else 0)
                if fi_eff or fo:
                    tag += "{\\fad(%d,%d)}" % (fi_eff, fo)
                events.append(pysubs2.SSAEvent(
                    start=seg_start, end=seg_end, text=tag + body,
                    style="Default", layer=0))
            else:
                # 关闭（fade_in_ms=0 且无淡出、非金句）时动效完整移除，不被钳制重启。
                events.append(pysubs2.SSAEvent(start=seg_start, end=seg_end,
                                               text=body, style="Default", layer=0))
        subs.events.extend(events)

    # ---- 章节角标事件（仅轻动效版；PRD F3）----
    badge_cfg = template["effects"]["badge"]
    if effects_on:
        # v1.5：高亮元数据随 ASS 一起落盘（B/E 从 d_raw.ass 或 sidecar 读取）
        subs.info["D-Highlights"] = json.dumps(
            highlights, ensure_ascii=False, separators=(",", ":"))
    if effects_on and badge_cfg.get("enabled", True) and chapters:
        badge_fs = int(fs * 0.55)
        badge_margin_top = int(h * 0.06)
        pos_x = w - margin_lr  # 右上角，锚点在安全区内
        subs.styles["Badge"] = pysubs2.SSAStyle(
            fontname=_burn_font(template["font"]["name"]),
            fontsize=badge_fs,
            primarycolor=colors["primary"],
            outlinecolor=colors["outline"],
            backcolor="&H80000000",
            borderstyle=1,
            outline=2,
            shadow=0,
            alignment=pysubs2.Alignment.TOP_RIGHT,  # 右上锚点
            marginl=margin_lr,
            marginr=margin_lr,
            marginv=badge_margin_top,
            encoding=1,
        )
        # v1.5：每条章节固定生成 1 个角标（数量=章节数，满足 B 的 chapter_count 契约），
        # 显示时长封顶到 A 模板的 chapter_badge_ms（默认 1200ms），不再占满整章，
        # 避免长章节持续遮挡画面、且与 B 的 chapter_duration_exceeded 校验兼容。
        raw_ms = template.get("chapter_badge_ms",
                              template["effects"].get("chapter_badge_ms", 1200))
        if (isinstance(raw_ms, bool) or not isinstance(raw_ms, (int, float))
                or raw_ms <= 0):
            raise InputError(f"chapter_badge_ms 必须是正毫秒数，收到 {raw_ms!r}")
        badge_s = max(raw_ms / 1000.0, 0.01)  # ASS 最小时间刻度 10ms
        for i, ch in enumerate(chapters):
            c_start = ch["start"]
            if i + 1 < len(chapters):
                span = chapters[i + 1]["start"] - c_start
                c_end = c_start + min(max(span, 0.0), badge_s)
                if c_end <= c_start:
                    c_end = c_start + badge_s  # 异常重叠章节也保证有角标、不丢数量
            else:
                c_end = c_start + badge_s  # 末章不拖到片尾，同样按时长封顶
            speaking = any(
                s["start"] < c_end and s["end"] > c_start for s in segments
            )
            tag = "{\\pos(%d,%d)}" % (pos_x, badge_margin_top)
            if speaking and badge_cfg.get("shrink_when_speaking", True):
                tag += "{\\fs%d\\1a&H80&}" % int(badge_fs * 0.6)
            subs.append(pysubs2.SSAEvent(
                start=pysubs2.make_time(s=c_start),
                end=pysubs2.make_time(s=c_end),
                text=tag + ch["label"],
                style="Badge",
                layer=1,
            ))
    return subs


def render_fullscreen_card(*args, **kwargs):
    """全屏章节卡：v1 刻意不做，仅留接口占位（PRD F3 / 第5节）。v2 可选。"""
    raise NotImplementedError("全屏卡不在 v1 范围，见 PRD.md 第5节")


# ---------------------------------------------------------------------------
# 4. burn（ffmpeg + libass 单次烧录，音频 copy，不改时长）
# ---------------------------------------------------------------------------

def _escape_filter_path(path: str) -> str:
    p = Path(path).as_posix()
    return p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def burn(video: str, ass_path: str, out_path: str) -> bool:
    """ffmpeg + libass 单次烧录，-c:a copy 不改时长。失败抛 RenderError（含 stderr 尾部）。"""
    if not Path(video).exists():
        raise MediaError(f"视频文件不存在: {video}")
    if not Path(ass_path).exists():
        raise InputError(f"ASS 字幕文件不存在: {ass_path}")
    vf = "ass='%s'" % _escape_filter_path(ass_path)
    cmd = [
        "ffmpeg", "-y", "-i", str(video),
        "-vf", vf,
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        str(out_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        raise RenderError("未找到 ffmpeg，请安装并加入 PATH") from e
    if result.returncode != 0:
        raise RenderError(f"FFmpeg 烧录失败 (exit {result.returncode}): {result.stderr[-800:]}")
    return True


# ---------------------------------------------------------------------------
# 5. render_pair（无动效/轻动效对照，时间轴逐条一致）
# ---------------------------------------------------------------------------

def render_pair(
    video: str,
    segments: List[Dict],
    template: Dict,
    chapters: Optional[List[Dict]],
    out_dir: str,
) -> Dict:
    """一键出「无动效/轻动效」两版成片 + 两份 ASS + 高亮元数据 JSON。

    返回 {"noeffects": {...}, "light": {...}, "meta": d_highlights.json 路径}。
    """
    if not Path(video).exists():
        raise MediaError(f"视频文件不存在: {video}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(video).stem
    paths = {}
    meta_raw = None
    for key, effects_on in (("noeffects", False), ("light", True)):
        ass_path = out / f"{stem}_{key}.ass"
        mp4_path = out / f"{stem}_{key}.mp4"
        subs = build_ass(segments, template, chapters, effects_on=effects_on)
        if effects_on:
            meta_raw = subs.info.get("D-Highlights")
        try:
            subs.save(str(ass_path), encoding="utf-8")
        except OSError as e:
            raise RenderError(f"ASS 写入失败: {ass_path}: {e}") from e
        burn(video, str(ass_path), str(mp4_path))
        paths[key] = {"ass": str(ass_path), "mp4": str(mp4_path)}
    if meta_raw is not None:  # v1.5：与轻动效 ASS 内嵌元数据逐字一致，供 E 前端叠加层
        meta_path = out / "d_highlights.json"
        payload = {"schema_version": 1, "owner": "D", "generated_by": "render_pair",
                   "highlights": json.loads(meta_raw)}
        try:
            meta_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        except OSError as e:
            raise RenderError(f"高亮元数据写入失败: {meta_path}: {e}") from e
        paths["meta"] = str(meta_path)
    return paths


# ---------------------------------------------------------------------------
# 5b. 跨模块配对入口（接口契约，见模块 docstring 与 docs/D模块_接口契约.md）
# ---------------------------------------------------------------------------

def render_ass(
    segments: List[Dict],
    template: Union[str, Dict, None] = None,
    chapters: Optional[List[Dict]] = None,
    out_path: Optional[str] = None,
    effects_on: bool = True,
    meta_path: Optional[str] = None,
) -> str:
    """只生成 ASS 字幕、不碰视频。返回 ASS 文件路径（str）。

    template 可为 None（全默认）、dict 或 JSON 路径；非法输入抛 InputError，
    落盘失败抛 RenderError。meta_path 给出时（v1.5）同步写高亮元数据 JSON，
    内容与实际烧录的高亮词逐条一致（effects_on=False 时 highlight_word 全为 null）。
    """
    tpl = load_template(template)
    subs = build_ass(segments, tpl, chapters, effects_on=effects_on)
    if out_path is None:
        name = "light.ass" if effects_on else "noeffects.ass"
        out_path = str(Path("effects_output") / name)
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        subs.save(str(p), encoding="utf-8")
    except OSError as e:
        raise RenderError(f"ASS 写入失败: {p}: {e}") from e
    if meta_path is not None:
        raw = subs.info.get("D-Highlights")
        highlights = (json.loads(raw) if raw
                      else [{"index": s["index"], "start": s["start"], "end": s["end"],
                             "text": s["text"], "highlight_word": None}
                            for s in validate_segments(segments)])
        payload = {"schema_version": 1, "owner": "D", "generated_by": "render_ass",
                   "highlights": highlights}
        mp = Path(meta_path)
        try:
            mp.parent.mkdir(parents=True, exist_ok=True)
            mp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        except OSError as e:
            raise RenderError(f"高亮元数据写入失败: {mp}: {e}") from e
    return str(p)


@dataclass
class RenderResult:
    """render() 的渲染结果对象（字段全部可 JSON 序列化）。"""

    orientation: str                      # portrait / landscape
    video: str                            # 输入原片路径
    ass_light: str                        # 轻动效 ASS 路径
    ass_noeffects: str                    # 无动效 ASS 路径
    mp4_light: str                        # 轻动效成片路径
    mp4_noeffects: str                    # 无动效成片路径
    report_path: Optional[str] = None     # 自检报告 JSON（run_check=False 时为 None）
    checks: Dict[str, int] = field(default_factory=dict)  # face_block/edge_touch/over_two_lines 违规数
    valid: bool = True                    # 抽帧是否覆盖了每条字幕（无覆盖记录时视为未自检=通过占位）
    fit: Optional[Dict] = None            # 缩放/裁切方案（fit="off" 时为 None，v1.4）
    highlight_meta: Optional[str] = None  # 高亮元数据 JSON 路径（v1.5，含每条实际高亮词）

    @property
    def ok(self) -> bool:
        return not any(self.checks.values()) and self.valid

    def to_dict(self) -> Dict:
        return asdict(self)


def render(
    video: str,
    segments: List[Dict],
    template: Union[str, Dict, None] = None,
    chapters: Optional[List[Dict]] = None,
    out_dir: str = "effects_output",
    orientation: str = "auto",
    run_check: bool = True,
    fit: str = "off",
) -> RenderResult:
    """顶层配对入口：视频路径 + segments/template/chapters -> RenderResult。

    orientation="auto" 时按视频宽高判定并覆盖 template.orientation。
    fit="off|auto|crop|pad"：横竖屏互转时先缩放/裁切到目标画幅再烧字幕
    （auto=优先裁切且保证人物不被裁，放不下自动黑边；见 crop_plan）。
    错误：InputError（输入非法）/ MediaError（视频缺失或读不出分辨率）/
    RenderError（烧录、落盘失败）。
    """
    if orientation not in ("auto", "portrait", "landscape"):
        raise InputError(f"orientation 必须是 auto/portrait/landscape，收到 {orientation!r}")
    if fit not in ("off", "auto", "crop", "pad", "blurpad"):
        raise InputError(f"fit 必须是 off/auto/crop/pad/blurpad，收到 {fit!r}")
    if not Path(video).exists():
        raise MediaError(f"视频文件不存在: {video}")
    tpl = load_template(template)
    if orientation == "auto":
        tpl["orientation"] = detect_orientation(video)
    elif orientation in ("portrait", "landscape"):
        tpl["orientation"] = orientation
    if chapters is None:
        chapters = auto_chapters(validate_segments(segments))
    fit_plan = None
    if fit != "off":
        fit_plan = fit_video(video, str(Path(out_dir) / f"{Path(video).stem}_fitted.mp4"),
                             tpl["orientation"], fit)
        if not fit_plan["skipped"]:
            video = fit_plan["video"]
    paths = render_pair(video, segments, tpl, chapters, out_dir)
    report_path = str(Path(out_dir) / "check_report.json")
    checks: Dict[str, int] = {}
    valid = True
    if run_check:
        report = check_frames(paths["light"]["mp4"], paths["light"]["ass"], tpl, report_path)
        checks = report["checks"]
        valid = report["valid"]
    return RenderResult(
        orientation=tpl["orientation"],
        video=str(video),
        ass_light=paths["light"]["ass"],
        ass_noeffects=paths["noeffects"]["ass"],
        mp4_light=paths["light"]["mp4"],
        mp4_noeffects=paths["noeffects"]["mp4"],
        report_path=report_path if run_check else None,
        checks=checks,
        valid=valid,
        fit=fit_plan,
        highlight_meta=paths.get("meta"),
    )


# ---------------------------------------------------------------------------
# 6. check_frames（抽帧 + 几何自检；PRD F5，不引入人脸检测模型）
# ---------------------------------------------------------------------------

_TAG_RE = re.compile(r"\{[^}]*\}")
_FS_RE = re.compile(r"\\fs(\d+)")
_POS_RE = re.compile(r"\\pos\(([\d.]+),([\d.]+)\)")
_FAD_RE = re.compile(r"\\fad\((\d+),(\d+)\)")


def _ffprobe_duration(video: str) -> float:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        return 0.0
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def ffprobe_size(video: str) -> Tuple[int, int]:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_streams", "-of", "json", str(video)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        return 0, 0
    if r.returncode != 0:
        return 0, 0
    try:
        streams = json.loads(r.stdout).get("streams", [])
    except ValueError:
        return 0, 0
    stream = next((s for s in streams if s.get("codec_type") == "video"
                   and not s.get("disposition", {}).get("attached_pic")), None)
    if not stream or not stream.get("width") or not stream.get("height"):
        return 0, 0
    w, h = int(stream["width"]), int(stream["height"])
    rotation = float(stream.get("tags", {}).get("rotate", 0) or 0)
    for entry in stream.get("side_data_list", []):
        if "rotation" in entry:
            rotation = float(entry["rotation"])
    if round(rotation) % 180:
        w, h = h, w
    return w, h


def _ffprobe_audio_codec(video: str) -> Optional[str]:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        return None
    codec = r.stdout.strip().splitlines()
    return codec[0].strip().lower() if codec and codec[0].strip() else None


def detect_orientation(video: str) -> str:
    w, h = ffprobe_size(video)
    if not w or not h:
        raise MediaError(f"无法读取视频分辨率（ffprobe 失败或文件不存在）: {video}")
    return "landscape" if w >= h else "portrait"


# ---------------------------------------------------------------------------
# 3b. 横竖屏缩放/裁切（分工说明新版 D：处理缩放、裁切，确保人物不被裁掉）
# ---------------------------------------------------------------------------

# 人物保守区（源画面归一化坐标 x0,y0,x1,y1）：中央 38% 宽 × 14%~55% 高，
# 覆盖近景口播人像的头顶、头发、双耳与双肩安全边距；裁切窗口必须完整容纳它，
# 否则 auto 模式自动回退不裁切（pad），避免 16:9→9:16 切掉头发/耳朵/双肩。
SUBJECT_BOX = (0.31, 0.14, 0.69, 0.55)


def _even(n: float) -> int:
    v = int(round(n))
    return v - (v % 2)


def crop_plan(src_w: float, src_h: float, dst_w: int, dst_h: int,
              mode: str = "auto") -> Dict:
    """计算缩放/裁切方案（纯几何，可单测）。

    mode：
      crop    —— 等比放大铺满目标画幅，裁切窗口偏移保证 SUBJECT_BOX 完整保留；
      pad     —— 等比缩到画幅内，居中留黑边（人物必然不裁）；
      blurpad —— 等比缩到画幅内，背景铺满柔和模糊原画（人物必然不裁，观感优于纯黑边）；
      auto    —— 保守区放得下用 crop，放不下自动回退 pad；
      multi   —— 进阶版多人跟拍入口：静态口径同 auto，动态由 framing.dynamic_plan
                 （身份锁定轨迹）决定，跟踪失败同样回退 pad。
    返回 {"mode", "filter"(ffmpeg -vf), "crop"(x,y,w,h|None),
          "subject_box_px", "subject_kept"}。非法参数抛 InputError。
    """
    for name, v in (("src_w", src_w), ("src_h", src_h),
                    ("dst_w", dst_w), ("dst_h", dst_h)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            raise InputError(f"crop_plan: {name} 必须是正数，收到 {v!r}")
    if mode not in ("crop", "pad", "blurpad", "auto", "multi"):
        raise InputError(f"crop_plan: mode 必须是 crop/pad/blurpad/auto/multi，收到 {mode!r}")

    bx0, by0 = SUBJECT_BOX[0] * src_w, SUBJECT_BOX[1] * src_h
    bx1, by1 = SUBJECT_BOX[2] * src_w, SUBJECT_BOX[3] * src_h
    box_px = [round(bx0), round(by0), round(bx1 - bx0), round(by1 - by0)]
    # 后续钳制一律用取整像素，保证与 subject_box_px 断言口径一致
    bx0, by0 = box_px[0], box_px[1]
    bx1, by1 = box_px[0] + box_px[2], box_px[1] + box_px[3]

    def _pad() -> Dict:
        vf = (f"scale={dst_w}:{dst_h}:force_original_aspect_ratio=decrease,"
              f"pad={dst_w}:{dst_h}:(ow-iw)/2:(oh-ih)/2,format=yuv420p")
        return {"mode": "pad", "filter": vf, "crop": None,
                "subject_box_px": box_px, "subject_kept": True}

    def _blurpad() -> Dict:
        vf = (
            f"split=2[bg][fg];"
            f"[bg]scale={dst_w}:{dst_h}:force_original_aspect_ratio=increase,"
            f"crop={dst_w}:{dst_h},boxblur=luma_radius=min(h\\,w)/10:luma_power=5:chroma_radius=min(cw\\,ch)/10:chroma_power=5,eq=brightness=-0.15:saturation=0.85[bgb];"
            f"[fg]scale={dst_w}:{dst_h}:force_original_aspect_ratio=decrease[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
        )
        return {"mode": "blurpad", "filter": vf, "crop": None,
                "subject_box_px": box_px, "subject_kept": True}

    src_ar, dst_ar = src_w / src_h, dst_w / dst_h
    if abs(src_ar - dst_ar) < 1e-6:
        return {"mode": "scale",
                "filter": f"scale={dst_w}:{dst_h},format=yuv420p",
                "crop": None, "subject_box_px": box_px, "subject_kept": True}
    if mode == "blurpad":
        return _blurpad()

    if src_ar > dst_ar:  # 源更宽：裁宽保高，横向移动窗口
        cw, ch = min(_even(src_h * dst_ar), _even(src_w)), _even(src_h)
        x = _even((src_w - cw) / 2)
        if cw < bx1 - bx0:
            kept = False
        else:
            x = max(x, bx1 - cw)           # 左界：窗口右缘盖住 box 右边
            x = min(x, bx0)                # 右界：窗口左缘不越过 box 左边
            x = max(0, min(x, src_w - cw))
            kept = x <= bx0 and x + cw >= bx1
        y = 0
    else:                # 源更窄（竖屏转横屏）：裁高保宽，纵向移动窗口
        cw, ch = _even(src_w), min(_even(src_w / dst_ar), _even(src_h))
        y = _even((src_h - ch) / 2)
        if ch < by1 - by0:
            kept = False
        else:
            y = max(y, by1 - ch)
            y = min(y, by0)
            y = max(0, min(y, src_h - ch))
            kept = y <= by0 and y + ch >= by1
        x = 0

    if mode == "pad" or (mode in ("auto", "multi") and not kept):
        return _pad()
    return {"mode": "crop",
            "filter": f"crop={cw}:{ch}:{x}:{y},scale={dst_w}:{dst_h},format=yuv420p",
            "crop": [x, y, cw, ch], "subject_box_px": box_px,
            "subject_kept": kept}


def fit_video(video: str, out_path: str,
              target: Union[str, Tuple[int, int]], mode: str = "auto") -> Dict:
    """烧字幕前把原片缩放/裁切到目标画幅（横屏↔竖屏互转入口）。

    target 取 "portrait"/"landscape"（1080x1920/1920x1080）或 (w, h) 元组。
    单次 ffmpeg、-c:a copy，不裁剪时间、不改时长与帧率。返回 crop_plan 结果
    附加 src_res/dst_res/video 路径。视频缺失或读不出分辨率抛 MediaError，
    ffmpeg 失败抛 RenderError。
    """
    if not Path(video).exists():
        raise MediaError(f"视频文件不存在: {video}")
    if isinstance(target, str):
        if target not in PLAY_RES:
            raise InputError(f"target 必须是 portrait/landscape 或 (w, h)，收到 {target!r}")
        dst_w, dst_h = PLAY_RES[target]
    elif isinstance(target, (tuple, list)) and len(target) == 2:
        dst_w, dst_h = int(target[0]), int(target[1])
    else:
        raise InputError(f"target 必须是 portrait/landscape 或 (w, h)，收到 {target!r}")
    src_w, src_h = ffprobe_size(video)
    if not src_w or not src_h:
        raise MediaError(f"无法读取视频分辨率（ffprobe 失败或文件损坏）: {video}")

    plan = crop_plan(src_w, src_h, dst_w, dst_h, mode)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if (src_w, src_h) == (dst_w, dst_h):
        plan.update({"src_res": [src_w, src_h], "dst_res": [dst_w, dst_h],
                     "video": str(video), "skipped": True})
        return plan
    audio_codec = _ffprobe_audio_codec(video)
    audio_opts = (["-c:a", "copy"] if audio_codec in (None, "aac")
                  else ["-c:a", "aac", "-b:a", "192k"])
    from tempfile import TemporaryDirectory
    from videocut.framing import dynamic_plan
    try:
        with TemporaryDirectory(prefix="videocut-fit-") as work:
            plan = dynamic_plan(video, plan, (src_w, src_h), (dst_w, dst_h), mode, Path(work))
            cmd = ["ffmpeg", "-y", "-i", str(Path(video).resolve()), "-vf", plan["filter"],
                   "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                   *audio_opts, "-metadata:s:v:0", "rotate=0",
                   "-movflags", "+faststart", str(out.resolve())]
            r = subprocess.run(cmd, capture_output=True, text=True, cwd=work,
                               encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        raise RenderError("未找到 ffmpeg，请安装并加入 PATH") from e
    if r.returncode != 0:
        raise RenderError(f"缩放/裁切失败 (exit {r.returncode}): {r.stderr[-800:]}")
    plan.update({"src_res": [src_w, src_h], "dst_res": [dst_w, dst_h],
                 "video": str(out), "skipped": False})
    return plan


def segments_from_srt(path: str) -> List[Dict]:
    """SRT -> segments（时间换算为秒 float；C 的分行保留为字面 \\N）。

    文件缺失/解析失败抛 InputError。
    """
    if not Path(path).exists():
        raise InputError(f"字幕文件不存在: {path}")
    try:
        subs = pysubs2.load(str(path), encoding="utf-8")
    except Exception as e:
        raise InputError(f"SRT 解析失败: {path}: {e}") from e
    return [
        {"index": i + 1, "start": e.start / 1000.0, "end": e.end / 1000.0,
         "text": _normalize_text(str(e.text).strip())}
        for i, e in enumerate(subs) if str(e.text).strip()
    ]


def auto_chapters(segments: List[Dict], min_s: float = 12.0) -> List[Dict]:
    """按累计口播时长切章节，章节点对齐到某条字幕的起点（角标不跳在半句中间）。"""
    chapters, cur_start, acc = [], 0.0, 0.0
    for i, seg in enumerate(segments):
        if i and acc >= min_s:
            chapters.append({"start": seg["start"], "label": f"第{len(chapters) + 1}节"})
            acc = 0.0
        acc += seg["end"] - seg["start"]
    if chapters:
        chapters.insert(0, {"start": 0.0, "label": "开场"})
    return chapters


TRANSITION_MODES = ("cut", "crossfade", "push", "wipe")
TRANSITION_DIRECTIONS = ("left", "right")
FADE_MS_MIN, FADE_MS_MAX, FADE_MS_DEFAULT = 120, 250, 200
# 进阶版：方向推入/遮罩过渡默认 300ms，可调 250–400ms（文档建议区间）。
MOTION_MS_MIN, MOTION_MS_MAX, MOTION_MS_DEFAULT = 250, 400, 300
_XFADE_TRANSITION = {"crossfade": "fade", "push": "slide", "wipe": "wipe"}
TRANSITION_MIN_SEC = 0.06  # 短于此重叠长度叠化听看不出来，直接退回硬切


def _xfade_name(mode, direction="left"):
    """crossfade→fade；push/wipe 按用户方向取 slideleft/right、wipeleft/right。"""
    base = _XFADE_TRANSITION[mode]
    return base if base == "fade" else base + direction


def transition_plan(durations, mode="cut", fade_ms=None,
                    clip_ratio=0.4, direction="left") -> Dict:
    """05 协作：按各片段时长算出每个拼接点的**实际**重叠时长（秒）。

    - `mode="cut"`（默认）：全部硬切，overlaps 恒为 0，时长不缩水。
    - `mode="crossfade"`：请求时长钳制到 120–250ms（默认 200ms）。
    - `mode="push" / "wipe"`（进阶版方向推入/遮罩）：钳制到 250–400ms
      （默认 300ms），`direction` 选 "left"/"right"（新内容自左/右推入），
      xfade 分别用 slideleft/slideright、wipeleft/wiperight。
    - 某拼接点两侧片段太短时先缩短（不超过较短侧的 clip_ratio），仍不足
      60ms 则该点退回硬切。
    - **重叠时长从成片总时长中扣除一次**：B 做变速/时间映射时直接读
      `overlaps` / `total_overlap`，不得再自行扣，避免双重扣时。

    durations 为秒的正数列表（≥2 项），非法抛 InputError。返回
    `{"mode", "fade_ms", "direction", "overlaps": [float], "fallbacks": [int],
    "total_overlap"}`，fallbacks 记录退回硬切的拼接点下标。
    """
    if mode not in TRANSITION_MODES:
        raise InputError(f"转场模式只能为 {'/'.join(TRANSITION_MODES)}。")
    if direction not in TRANSITION_DIRECTIONS:
        raise InputError("转场方向只能为 left/right。")
    if fade_ms is None:
        fade_ms = (MOTION_MS_DEFAULT if mode in ("push", "wipe")
                   else FADE_MS_DEFAULT)
    if isinstance(fade_ms, bool) or not isinstance(fade_ms, (int, float)):
        raise InputError("fade_ms 必须是数字（毫秒）。")
    try:
        durs = [float(d) for d in durations]
    except (TypeError, ValueError) as e:
        raise InputError(f"片段时长必须是数字列表: {e}") from e
    if len(durs) < 2 or any(d <= 0 for d in durs):
        raise InputError("crossfade 至少需要 2 个时长为正的片段。")
    lo, hi = ((MOTION_MS_MIN, MOTION_MS_MAX) if mode in ("push", "wipe")
              else (FADE_MS_MIN, FADE_MS_MAX))
    fade = min(hi, max(lo, float(fade_ms))) / 1000.0
    overlaps, fallbacks = [], []
    for i in range(len(durs) - 1):
        if mode == "cut":
            overlaps.append(0.0)
            continue
        want = min(fade, clip_ratio * min(durs[i], durs[i + 1]))
        if want < TRANSITION_MIN_SEC:
            want = 0.0
            fallbacks.append(i)
        overlaps.append(round(want, 3))
    return {"mode": mode, "fade_ms": round(fade * 1000),
            "direction": direction if mode in ("push", "wipe") else None,
            "overlaps": overlaps, "fallbacks": fallbacks,
            "total_overlap": round(sum(overlaps), 3)}


def apply_transitions(clips, out_path, mode="cut", fade_ms=None,
                      direction="left") -> Dict:
    """落地执行：把已裁好的片段按 plan 串成一个成片（同画幅/帧率约定）。

    硬切用 concat；crossfade/push/wipe 用 xfade(视频，fade/slide*/wipe*)
    +acrossfade(音频) 链，逐拼接点串联；push/wipe 方向由 direction 决定。
    返回 `{"video", "plan", "duration"}`；片段缺失抛 InputError，ffmpeg
    失败抛 RenderError。字幕/时间轴请由调用方按 plan.overlaps 平移。
    """
    clips = [str(c) for c in clips]
    if len(clips) < 2:
        raise InputError("至少需要 2 个片段才能拼接。")
    for clip in clips:
        if not Path(clip).exists():
            raise InputError(f"片段不存在: {clip}")
    durs = [_ffprobe_duration(c) for c in clips]
    plan = transition_plan(durs, mode, fade_ms, direction=direction)
    inputs, v_cur, a_cur = [], "0:v", "0:a"
    graph: List[str] = []
    acc = durs[0]
    for i, clip in enumerate(clips[1:], start=1):
        v_next, a_next = f"{i}:v", f"{i}:a"
        overlap = plan["overlaps"][i - 1]
        if overlap <= 0:
            v_out, a_out = f"[vc{i}]", f"[ac{i}]"
            graph.append(f"[{v_cur}][{a_cur}][{v_next}][{a_next}]"
                         f"concat=n=2:v=1:a=1{v_out}{a_out}")
        else:
            offset = max(0.0, acc - overlap)
            v_out, a_out = f"[vx{i}]", f"[ax{i}]"
            graph.append(f"[{v_cur}][{v_next}]xfade=transition="
                         f"{_xfade_name(mode, plan['direction'] or 'left')}:"
                         f"duration={overlap:.3f}:offset={offset:.3f}{v_out}")
            graph.append(f"[{a_cur}][{a_next}]acrossfade=d={overlap:.3f}:"
                         f"c1=tri:c2=tri{a_out}")
        v_cur, a_cur = v_out.strip("[]"), a_out.strip("[]")
        acc = acc + durs[i] - overlap
    cmd = ["ffmpeg", "-hide_banner", "-y"]
    for clip in clips:
        cmd += ["-i", clip]
    cmd += ["-filter_complex", ";".join(graph), "-map", f"[{v_cur}]",
            "-map", f"[{a_cur}]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(out_path)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=3600,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except FileNotFoundError as e:
        raise RenderError("未找到 ffmpeg，无法拼接转场。") from e
    except subprocess.CalledProcessError as e:
        raise RenderError(f"转场拼接失败: {(e.stderr or '')[-2000:]}") from e
    except subprocess.TimeoutExpired as e:
        raise RenderError("转场拼接超时。") from e
    return {"video": str(out_path), "plan": plan,
            "duration": _ffprobe_duration(str(out_path))}


def _event_geometry(event, style, w: int, h: int, template: Dict) -> Dict:
    """从 ASS 事件推算渲染包围盒（保守估算）。"""
    raw = event.text
    plain = _TAG_RE.sub("", raw)
    lines = plain.split("\\N")
    fs = float(style.fontsize)
    m = _FS_RE.search(raw)
    if m:
        fs = float(m.group(1))
    line_h = fs * 1.25
    box_h = line_h * len(lines)
    box_w = max(_est_line_width(ln, fs) for ln in lines)

    pos = _POS_RE.search(raw)
    if pos:  # 角标：右上锚点
        x1, y0 = float(pos.group(1)), float(pos.group(2))
        x0, y1 = x1 - box_w, y0 + box_h
    else:  # 字幕：底部居中
        x0 = (w - box_w) / 2
        x1 = x0 + box_w
        y1 = h - style.marginv
        y0 = y1 - box_h
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "lines": len(lines), "fs": fs, "plain": plain}


def check_frames(
    video: str,
    ass_path: str,
    template: Dict,
    report_path: str,
) -> Dict:
    """抽帧 + 几何自检（PRD F5 / AC5）。

    有效性红线：视频缺失/时长读不出抛 MediaError；抽帧全部失败抛 RenderError；
    报告含每条字幕的抽帧覆盖记录 coverage，未被覆盖的条目使 valid=False，
    调用方不得把空 checks 当通过。违规计数按该条覆盖到的帧数累计（按帧不按条）。
    """
    if not Path(video).exists():
        raise MediaError(f"视频文件不存在: {video}")
    orient = template["orientation"]
    w, h = PLAY_RES[orient]
    safe = template["safe_area"]
    left, right = w * safe["left_pct"] / 100, w * (100 - safe["right_pct"]) / 100
    bottom = h * (100 - safe["bottom_pct"]) / 100
    max_lines = template["max_lines"]
    # 人脸保守区：画面中央 50% 宽 × 上半 60% 高（PRD F5）
    face = (w * 0.25, 0.0, w * 0.75, h * 0.6)
    tol = 1.0  # 像素容差

    subs = pysubs2.load(str(ass_path), encoding="utf-8")
    duration = _ffprobe_duration(video)
    if duration <= 0:
        raise MediaError(f"无法读取视频时长（文件损坏、无视频流或非视频）: {video}")

    hl_re = re.compile(r"\\1?c" + re.escape(_inline_color(template["colors"]["highlight"])))
    fade_ms = template["effects"]["fade_in_ms"]

    events: List[Dict] = []
    fade_vals: List[int] = []
    fade_out_vals: List[int] = []
    hl_counts: List[int] = []
    timestamps: List[float] = []

    for ev in subs:
        style = subs.styles[ev.style]
        t0, t1 = ev.start / 1000.0, ev.end / 1000.0
        geo = _event_geometry(ev, style, w, h, template)
        is_badge = ev.style == "Badge"

        for fad in _FAD_RE.finditer(ev.text):
            fade_vals.append(int(fad.group(1)))
            fade_out_vals.append(int(fad.group(2)))
        hl_n = 0
        if not is_badge:
            hl_n = len(hl_re.findall(ev.text))
            hl_counts.append(hl_n)

        kinds: List[str] = []
        # 贴边
        if geo["x0"] < left - tol or geo["x1"] > right + tol or (not is_badge and geo["y1"] > bottom + tol):
            kinds.append("edge_touch")
        # 超两行
        if geo["lines"] > max_lines:
            kinds.append("over_two_lines")
        # 挡脸（角标侵入人脸保守区）
        if is_badge:
            fx0, fy0, fx1, fy1 = face
            if geo["x0"] < fx1 and geo["x1"] > fx0 and geo["y0"] < fy1 and geo["y1"] > fy0:
                kinds.append("face_block")

        events.append({"t0": t0, "t1": t1, "is_badge": is_badge, "kinds": kinds,
                       "geo": geo, "hl": hl_n})
        # 抽帧时间点：start / start+淡入 / end 附近 + 角标切换点
        timestamps += [t0 + 0.02, min(t0 + fade_ms / 1000.0, t1 - 0.02), t1 - 0.02]

    # 1fps 兜底
    timestamps += [i + 0.5 for i in range(int(duration))]
    timestamps = sorted({round(min(max(t, 0.0), max(duration - 0.05, 0.0)), 3)
                         for t in timestamps if t >= 0})

    report_dir = Path(report_path).parent
    frame_dir = report_dir / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    ok_ts: List[float] = []
    for i, t in enumerate(timestamps):
        fp = frame_dir / f"f_{i:04d}_{t:.3f}s.png"
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{t:.3f}", "-i", str(video),
                 "-frames:v", "1", str(fp)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
        except FileNotFoundError as e:
            raise RenderError("未找到 ffmpeg，请安装并加入 PATH") from e
        if r.returncode == 0 and fp.exists():
            ok_ts.append(t)
    if not ok_ts:
        raise RenderError(f"抽帧全部失败（0/{len(timestamps)} 张），无法出具有效自检报告: {video}")

    counts = {"face_block": 0, "edge_touch": 0, "over_two_lines": 0}
    violations: List[Dict] = []
    coverage: List[Dict] = []
    uncovered: List[Dict] = []
    for info in events:
        frames = sum(1 for t in ok_ts if info["t0"] <= t <= info["t1"])
        if not info["is_badge"]:
            entry = {"start_s": round(info["t0"], 3), "end_s": round(info["t1"], 3),
                     "frames": frames, "text": info["geo"]["plain"][:24]}
            coverage.append(entry)
            if frames == 0:
                uncovered.append(entry)
        for kind in info["kinds"]:
            counts[kind] += frames
            violations.append({"t": round(info["t0"], 3), "kind": kind,
                               "frames": frames, "detail": info["geo"]["plain"][:40]})

    rel = lambda p: os.path.relpath(str(p), str(report_dir)).replace(os.sep, "/")
    report = {
        "video": rel(video),
        "ass": rel(ass_path),
        "orientation": orient,
        "play_res": [w, h],
        "duration_s": round(duration, 3),
        "frames_expected": len(timestamps),
        "frames_extracted": len(ok_ts),
        "frame_dir": rel(frame_dir),
        "valid": not uncovered,
        "checks": counts,
        "violations": violations,
        "coverage": {"per_segment": coverage, "uncovered": uncovered},
        "fade": {"count": len(fade_vals),
                 "min_ms": min(fade_vals) if fade_vals else None,
                 "max_ms": max(fade_vals) if fade_vals else None,
                 "max_fade_out_ms": max(fade_out_vals) if fade_out_vals else 0},
        "highlight": {"total_segments": len(hl_counts),
                      "max_per_segment": max(hl_counts) if hl_counts else 0,
                      "segments_with_highlight": sum(1 for c in hl_counts if c > 0)},
    }
    try:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    except OSError as e:
        raise RenderError(f"自检报告写入失败: {report_path}: {e}") from e
    return report


# ---------------------------------------------------------------------------
# demo：独立跑通 F1–F6（不依赖 A/B/C/E）
# ---------------------------------------------------------------------------

def _make_test_video(path: Path, orient: str, seconds: int = 12) -> None:
    w, h = PLAY_RES[orient]
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c=0x336699:s={w}x{h}:d={seconds}:r=30",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
        str(path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("测试片生成失败:\n" + r.stderr[-500:])


def run_demo(out_dir: str = "demo_output") -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    exit_code = 0
    for orient in ("portrait", "landscape"):
        print(f"\n===== demo: {orient} =====")
        video = out / f"test_{orient}.mp4"
        if not video.exists():
            _make_test_video(video, orient)
        tpl = load_template()
        tpl["orientation"] = orient
        paths = render_pair(str(video), DEMO_SEGMENTS, tpl, DEMO_CHAPTERS, str(out / orient))
        report = check_frames(
            str(paths["light"]["mp4"]), paths["light"]["ass"], tpl,
            str(out / orient / "check_report.json"),
        )
        print(f"  无动效版: {paths['noeffects']['mp4']}")
        print(f"  轻动效版: {paths['light']['mp4']}")
        if paths.get("meta"):
            print(f"  高亮元数据: {paths['meta']}")
        print(f"  抽帧 {report['frames_extracted']} 张 -> {report['frame_dir']}")
        print(f"  自检: {report['checks']}  淡入: {report['fade']}  高亮: {report['highlight']}  有效: {report['valid']}")
        if any(report["checks"].values()) or not report["valid"]:
            print("  [!] 存在违规帧或字幕未被抽帧覆盖，详见报告")
            exit_code = 1
    return exit_code


class _ArgParser(argparse.ArgumentParser):
    """用法错误按接口契约退出 64（argparse 默认 2 与契约冲突）。"""

    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"[effects] 参数错误: {message}（用法错误退出码 64，见接口契约）",
              file=sys.stderr)
        sys.exit(64)


def main() -> int:
    """CLI。退出码：0 成功；1 自检有违规；2 输入/媒体/渲染错误；64 参数用法错误。"""
    parser = _ArgParser(description="D 模块 · 基础动效（见 PRD.md）")
    parser.add_argument("--demo", action="store_true", help="用内置样例独立跑通全部功能")
    parser.add_argument("--video", help="输入视频路径")
    parser.add_argument("--srt", help="字幕 SRT 路径（与 --segments 二选一）")
    parser.add_argument("--segments", help="字幕片段 JSON 路径")
    parser.add_argument("--template", help="模板配置 JSON 路径（缺省用内置默认）")
    parser.add_argument("--orientation", choices=("auto", "portrait", "landscape"),
                        default="auto", help="按视频实际宽高自动判定方向（默认）")
    parser.add_argument("--fit", choices=("off", "auto", "crop", "pad", "blurpad"), default="off",
                        help="横竖屏互转：先缩放/裁切到目标画幅再烧字幕（auto 保证头肩不被裁，blurpad 模糊背景保完整画面）")
    parser.add_argument("--chapters", help="章节切换点 JSON 路径（缺省自动生成）")
    parser.add_argument("--out", default="effects_output", help="输出目录")
    args = parser.parse_args()

    if args.demo:
        return run_demo(args.out)

    if not args.video or not (args.srt or args.segments):
        parser.error("非 demo 模式需要 --video 与 --srt/--segments")
    try:
        rc = _run_cli(args, parser)
    except EffectsError as e:
        print(f"[effects] {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    return rc


def _run_cli(args, parser) -> int:
    if args.srt:
        segments = segments_from_srt(args.srt)
    else:
        try:
            segments = json.loads(Path(args.segments).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise InputError(f"segments JSON 读取失败: {args.segments}: {e}") from e
    segments = validate_segments(segments)
    tpl = load_template(args.template)
    if args.orientation == "auto":
        tpl["orientation"] = detect_orientation(args.video)
        print(f"[effects] 方向自动判定: {tpl['orientation']} "
              f"({'x'.join(map(str, ffprobe_size(args.video)))})")
    else:
        tpl["orientation"] = args.orientation
    if args.chapters:
        try:
            chapters = json.loads(Path(args.chapters).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise InputError(f"chapters JSON 读取失败: {args.chapters}: {e}") from e
        chapters = validate_chapters(chapters)
    else:
        chapters = auto_chapters(segments)
        print(f"[effects] 自动生成章节 {len(chapters)} 节: "
              + " / ".join(c["label"] for c in chapters))
    video = args.video
    if args.fit != "off":
        fit_plan = fit_video(args.video, str(Path(args.out) / f"{Path(args.video).stem}_fitted.mp4"),
                             tpl["orientation"], args.fit)
        print(f"[effects] 缩放/裁切: {fit_plan['mode']} "
              f"{'x'.join(map(str, fit_plan['src_res']))} -> "
              f"{'x'.join(map(str, fit_plan['dst_res']))} "
              f"人物保留: {fit_plan['subject_kept']}")
        if not fit_plan["skipped"]:
            video = fit_plan["video"]
    paths = render_pair(video, segments, tpl, chapters, args.out)
    report = check_frames(paths["light"]["mp4"], paths["light"]["ass"], tpl,
                          str(Path(args.out) / "check_report.json"))
    print(json.dumps({"outputs": paths, "checks": report["checks"],
                      "valid": report["valid"]}, ensure_ascii=False, indent=2))
    return 0 if not any(report["checks"].values()) and report["valid"] else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
