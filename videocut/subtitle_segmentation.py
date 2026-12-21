# -*- coding: utf-8 -*-
"""
字幕断句模块（独立交付版）
============================

目标
----
1. 取代 output/local.py 中「满 15 字硬切」：按语义、停顿、标点断句，并补标点。
2. 用术语表 + 断句约束，保证专业词、公司名、数字、英文缩写不跨条。
3. 复用 remap_transcript_for_cut 与 generate_srt，让预览、烧录、SRT 共用
   剪辑后的同一条时间轴。
4. 控制单条字幕节奏：竖屏每行 12–16 字、横屏每行 18–24 字、最多两行；
   中文单条竖屏约 ≤30 字、横屏约 ≤45 字；英文每行 35–45 字符、最多两行。
   左右各留 8%、底部留 15%，淡入 120 ms（80–150 ms 区间），阅读速度不快于
   9 字/秒。

边界
----
本模块只负责「文字与时间」：cue 的文本、分行、起止时间、标点、术语保护、
阅读速度、剪辑时间轴映射。字体、字号、颜色、描边、阴影、位置等样式由
subtitle_style.py 负责。本模块输出 layout_contract() 供样式模块读取，
不写入任何样式文件，避免互相覆盖。

设计要点
--------
* 原子（atom）：不可再拆的最小语义单位。术语、数字+单位、英文缩写/型号、
  「第 N」等都会被合并为一个原子，断句只允许发生在原子边界。
* 动态规划（DP）：在原子序列上寻找全局代价最小的切分，代价综合了停顿、
  标点、篇章连接词、句末语气词、目标字数、时长、阅读速度。
* 断点打分：停顿越长、越靠近标点/连接词，越适合断条；「的、了、吗、
  个、很、不、把、被」等粘着成分前后不允许硬断。
* 时间轴：所有 cue 的时间都来自字符级时间戳；先 remap 到剪辑后时间轴，
  再断句。预览、烧录、SRT 共用同一份 cue 列表。

用法
----
    from subtitle_segmentation import (
        SubtitlePolicy, Glossary, build_subtitle_plan, write_srt,
        remap_transcript_for_cut, create_subtitle_segments,
    )

    policy = SubtitlePolicy.from_template(
        orientation="portrait", width=720, height=1280,
        template_path="videocut/template_defaults.json",
    )
    glossary = Glossary.from_json("subtitle_glossary.json")
    plan = build_subtitle_plan(transcript, cuts, policy, glossary)
    write_srt(plan, "out.srt")

命令行
------
    python subtitle_segmentation.py glossary --out subtitle_glossary.json
    python subtitle_segmentation.py seg --transcript-json t.json --cuts cuts.json --out out.srt
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

VERSION = "1.0.0"
SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# 标点与词法常量
# ---------------------------------------------------------------------------

PUNCT_STRONG = "。！？!?…"
PUNCT_WEAK = "，、；：,;:"
PUNCT_ALL = PUNCT_STRONG + PUNCT_WEAK
PUNCT_CLOSE = "，。！？：；、）》】」』〉〕］｝,.!?;:%)]}”’…"
PUNCT_OPEN = "（《【「『〈〔［｛([{“‘"

# 不能作为条首的粘着成分（单字原子）
BIND_LEFT = set("的了着过地得吗呢吧啊嘛呀么们个位名家种项条次岁倍")
# 不能作为条尾的粘着成分（单字原子）
BIND_RIGHT = set("很最更太挺不没别把被让给对向从在和与及或而但却就都也还又才只越")
# 句末语气词：断在它们后面是自然的
FINAL_PARTICLES = set("吗呢吧啊嘛呀啦咯哦")
# 篇章连接词：断在它们前面通常成立
DISCOURSE = (
    "总而言之", "换句话说", "也就是说", "也就是", "就是说", "一方面", "另一方面",
    "首先", "其次", "最后", "另外", "此外", "不过", "但是", "所以", "因为",
    "因此", "然后", "接着", "其实", "比如", "例如", "总之", "同时", "而且",
    "并且", "如果", "只要", "只有", "无论", "虽然", "尽管", "即使", "于是",
    "接下来", "这件事", "这时候",
)
# 这些词组之后不应断条/断行（它们必须带出后面的内容）
BIND_RIGHT_PHRASES = (
    "也就是", "就是说", "也就是说", "特别是", "尤其是", "主要是",
    "而不是", "并不是", "而是", "就是", "还是", "还有", "没有",
    "可以", "可能", "应该", "需要", "已经", "正在", "一直", "一起",
    "就会", "就能", "就要", "才会", "才能", "将会", "正是", "不会",
    "不能", "不要", "背后",
)
# 常用双字/多字词：只用于避免把词拆到两行/两条，不参与术语保护口径
_COMMON_WORDS = set(
    """
    我们 你们 他们 她们 它们 咱们 人们 自己 大家 别人 这个 那个 哪个 每个
    一个 一些 这些 那些 什么 怎么 为什么 因为 所以 但是 可是 不过 如果
    虽然 尽管 即使 然后 而且 并且 就是 还有 没有 可以 可能 应该 需要 已经
    正在 一直 一起 这样 那样 现在 今天 明天 昨天 时候 问题 方面 生活 时代
    技术 数据 安全 国家 人民 企业 社会 世界 中国 美国 公司 产品 市场 用户 超越
    内容 信息 网络 人工智能 大模型 生成式 深度 伪造 网络诈骗 法律 风险 核心
    保护 利用 延伸 涉及 影响 关系 重要 关键 比如 例如 其实 当然 只是 另外
    概念 操控 物理 物质 媒体
    此外 因此 于是 接着 首先 其次 最后 总之 换句话说 也就是说 话题 间谍 泄密
    抓间谍 防泄密 每个人 息息相关 方方面面 宏大 以为 很多 早就 这个时代 合规
    合规性 企业 重视 面临 严重 经常 用来 关键点 互联网 操纵 舆论 媒介 素养
    太空 深海 生物 粮食 竞争 激烈 坚持 总体 国家安全 国家安全观 人人有责
    聊天 内容 需要 提高 不能 随便 带偏 节奏 另外 甚至 非常 领域 这些
    这件 件事 这件事 这种 这次 这个时代 背后 面前 之后 之前 其中 同时
    就会 就能 就要 才会 才能 将会 正是 而是 不会 不能 不要 而是 就是
    它背后 他背后 她背后
    废话 草稿 这句 前稿 原文 苹果 保存 改成 香蕉 草面 草莓 社区
    到这里 说的是 调查 材料 模块 项目 分成 保留 测试
    """.split()
)
# 说完这些「框架词」后通常要停顿/换条
_FRAME_ENDS = ("很多人以为", "大家以为", "很多人觉得", "很多人认为", "我们都知道", "你会发现")


@lru_cache(maxsize=8192)
def _jieba_splits_boundary(left_tail: str, right_head: str) -> bool:
    """Return True when jieba's lexical token spans the candidate break."""
    if not left_tail or not right_head:
        return False
    joined = left_tail + right_head
    cut = len(left_tail)
    try:
        import jieba
        jieba.setLogLevel(60)
        position = 0
        for token in jieba.cut(joined, HMM=True):
            stop = position + len(token)
            if position < cut < stop:
                return True
            position = stop
    except Exception:
        return False
    return False


def _splits_word(left: str, right: str) -> bool:
    """断点是否落在常用词内部（如 我|们、生|活、数|据）。

    Latin text is tokenized at word boundaries already; its spaces are the
    intended line-break points, so the Chinese lexicon guard must not veto
    those boundaries.
    """
    if not left or not right:
        return False
    if not _RE_HAS_CJK.search(left) and not _RE_HAS_CJK.search(right):
        return False
    tail = left[-4:]
    head = right[:4]
    joined = tail + head
    cut = len(tail)
    for length in range(2, 5):
        for start in range(max(0, cut - length + 1), cut):
            if start + length > len(joined):
                continue
            if start < cut < start + length and joined[start:start + length] in _COMMON_WORDS:
                return True
    return _jieba_splits_boundary(tail, head)


# 疑问句特征
QUESTION_HEADS = (
    "为什么", "怎么", "怎样", "如何", "是不是", "有没有", "能不能", "要不要",
    "对不对", "好不好", "难道", "什么", "哪些", "哪里", "是否",
)
# 祈使/感叹特征
IMPERATIVE_HEADS = ("记住", "注意", "千万", "一定", "别", "不要", "千万别", "务必")

# 数字：金额、百分比、日期、数量、单位
_ARABIC_NUM = r"[+\-−]?[¥￥$€£]?\d+(?:[.,:：/\-]\d+)*"
_CHINESE_NUM = r"[零〇一二两三四五六七八九十百千万亿点]+"
_UNIT = (
    r"(?:万亿|亿元|万美元|个百分点|毫秒|分钟|小时|公里|千米|厘米|毫米|"
    r"公斤|千克|万吨|万人|亿美元|欧元|美元|英镑|日元|万元|"
    r"GB|MB|TB|KB|GHz|MHz|kg|km|cm|mm|ms|ml|℃|°C|%|％|"
    r"万|亿|千|百|元|年|个月|月|日|号|岁|秒|米|克|吨|倍|人|次|个)"
)
_RE_NUMBER = re.compile(r"(?:" + _ARABIC_NUM + r"|" + _CHINESE_NUM + r")(?:\s*" + _UNIT + r")?")
_RE_PERCENT = re.compile(r"(?:" + _ARABIC_NUM + r"|" + _CHINESE_NUM + r")\s*[%％]")
_RE_DATE = re.compile(r"\d{4}\s*年(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*[日号])?")
_RE_ORDINAL = re.compile(r"第[0-9０-９一二三四五六七八九十百千两]+(?:名|位|个|条|次|年|月|日|届|期|章|页|节|批|轮)?")
_RE_LATIN = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]*"
    r"(?:['’][A-Za-z]+)*"
    r"(?:[_+\-/.]{1,2}[A-Za-z0-9%]+)*"
    r"(?![A-Za-z0-9])"
)
_RE_ACRONYM = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,}(?:[0-9]+)?(?![A-Za-z0-9])")
_RE_HAS_CJK = re.compile(r"[\u3400-\u9fff]")
_RE_CJK = re.compile(r"[\u3400-\u9fff]")
_RE_ASCII_LETTER = re.compile(r"[A-Za-z]")


def is_english_text(text: str) -> bool:
    """Return True for a line/cue made of Latin text without CJK ideographs."""
    return bool(_RE_ASCII_LETTER.search(text)) and not _RE_HAS_CJK.search(text)


def _line_char_limit(text: str, policy: "SubtitlePolicy") -> int:
    return policy.english_max_chars if is_english_text(text) else policy.max_chars


def _cue_char_limit(text: str, policy: "SubtitlePolicy") -> int:
    return policy.max_english_cue_chars if is_english_text(text) else policy.max_cue_chars


def visible_len(text: str) -> int:
    """可见基础字符数：标点算 1，空格/组合符号不算。与 A 的 visible_count 同口径。"""
    import unicodedata

    total = 0
    for ch in text:
        if ch.isspace():
            continue
        if unicodedata.category(ch)[0] in {"C", "M"}:
            continue
        total += 1
    return total


def width_units(text: str) -> float:
    """粗略显示宽度（以「一个汉字」为 1.0），只用于分行，不用于最终样式。"""
    import unicodedata

    total = 0.0
    for ch in text:
        if ch.isspace():
            total += 0.30
            continue
        if unicodedata.category(ch)[0] in {"C", "M"}:
            continue
        if unicodedata.east_asian_width(ch) in {"F", "W", "A"}:
            total += 1.0
        elif ch.isascii():
            total += 0.55 if ch.isalnum() else 0.45
        else:
            total += 1.0
    return total


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass
class CharTimestamp:
    """单个字符及其在时间轴上的起止秒数。src_index 指向原转录下标。"""

    char: str
    start: float
    end: float
    src_index: int = -1


@dataclass
class TranscriptResult:
    """与项目 transcribe.TranscriptResult 字段兼容。"""

    video_file: str = ""
    full_text: str = ""
    duration: float = 0.0
    chars: list[CharTimestamp] = field(default_factory=list)


@dataclass(frozen=True)
class Term:
    term: str
    category: str
    aliases: tuple[str, ...] = ()
    note: str = ""


@dataclass
class SubtitlePolicy:
    """可序列化的断句/版式策略。数值来自 PRD 第 7 页口径与 template_defaults.json。"""

    width: int = 720
    height: int = 1280
    orientation: str = "portrait"
    max_lines: int = 2
    max_chars: int = 16          # 每行上限
    min_chars: int = 12          # 每行目标下限（仅用于配平，不是硬上限）
    min_cue_chars: int = 6       # 单条至少多少字（短句除外）
    max_cue_chars_limit: int | None = None  # 单条总字数覆盖（来自模板）
    english_max_chars: int = 45  # 英文每行上限（字符）
    english_min_chars: int = 35  # 英文每行目标下限（字符）
    english_max_cue_chars: int = 90  # 英文单条总字符上限
    max_cps: float = 9.0         # 阅读速度上限：字/秒
    min_cps: float = 1.5
    max_duration: float = 6.0
    min_duration: float = 0.60
    lead_in: float = 0.05        # 字幕提前于字音
    tail: float = 0.10           # 字幕晚于字音
    max_sync_offset: float = 0.20
    side_margin_ratio: float = 0.08
    bottom_margin_ratio: float = 0.15
    fade_in_ms: int = 120
    font_short_edge_ratio: float = 0.055
    line_mode: str = "double"
    length_preference: str = "standard"

    @property
    def max_cue_chars(self) -> int:
        total = self.max_chars * self.max_lines
        if self.max_cue_chars_limit is not None:
            total = min(total, self.max_cue_chars_limit)
        return total

    @property
    def max_english_cue_chars(self) -> int:
        return min(self.english_max_chars * self.max_lines, self.english_max_cue_chars)

    @classmethod
    def from_template(
        cls,
        orientation: str | None = None,
        width: int | None = None,
        height: int | None = None,
        template_path: str | os.PathLike[str] | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> "SubtitlePolicy":
        """读取 A 的 template_defaults.json，但只消费文字/时间相关字段。"""
        template: dict[str, Any] = {}
        candidates = []
        if template_path:
            candidates.append(Path(template_path))
        here = Path(__file__).resolve().parent
        candidates += [
            here / "template_defaults.json",
            here.parent / "videocut" / "template_defaults.json",
        ]
        for path in candidates:
            if path.is_file():
                template = json.loads(path.read_text(encoding="utf-8"))
                break

        if width is None or height is None:
            if orientation == "landscape":
                width, height = width or 1280, height or 720
            else:
                width, height = width or 720, height or 1280
        orientation = orientation or ("portrait" if height >= width else "landscape")
        preset = template.get(orientation, {})
        english = template.get("english", {}) or {}
        line_mode = str(template.get("line_mode", "double"))
        policy = cls(
            width=width,
            height=height,
            orientation=orientation,
            max_lines=1 if line_mode == "single" else int(template.get("max_lines", 2)),
            line_mode=line_mode,
            length_preference=str(template.get("length_preference", "standard")),
            max_chars=int(preset.get("max_chars", 16 if orientation == "portrait" else 24)),
            min_chars=int(preset.get("target_min_chars", 12 if orientation == "portrait" else 18)),
            max_cue_chars_limit=(int(preset["max_cue_chars"])
                                 if preset.get("max_cue_chars") is not None else None),
            english_max_chars=int(english.get("max_chars", 45)),
            english_min_chars=int(english.get("target_min_chars", 35)),
            english_max_cue_chars=int(english.get("max_cue_chars", 90)),
            side_margin_ratio=float(template.get("side_margin_ratio", 0.08)),
            bottom_margin_ratio=float(template.get("bottom_margin_ratio", 0.15)),
            fade_in_ms=int(template.get("fade_in_ms", 120)),
            font_short_edge_ratio=float(preset.get("font_short_edge_ratio", 0.055)),
        )
        if overrides:
            for key, value in overrides.items():
                if hasattr(policy, key):
                    setattr(policy, key, value)
        policy.validate()
        return policy

    def validate(self) -> None:
        if self.orientation not in {"portrait", "landscape"}:
            raise ValueError("orientation 必须是 portrait 或 landscape")
        if self.max_lines < 1:
            raise ValueError("max_lines 必须 >= 1")
        if self.line_mode not in {"double", "single"}:
            raise ValueError("line_mode 必须是 double 或 single")
        if self.length_preference not in {"short", "standard", "long"}:
            raise ValueError("length_preference 必须是 short/standard/long")
        if self.max_chars < 4:
            raise ValueError("max_chars 过小")
        if self.max_cue_chars_limit is not None and self.max_cue_chars_limit < self.max_chars:
            raise ValueError("max_cue_chars 不能小于 max_chars")
        if self.english_max_chars < 4:
            raise ValueError("english_max_chars 过小")
        if self.english_max_cue_chars < self.english_max_chars:
            raise ValueError("english_max_cue_chars 不能小于 english_max_chars")
        if not (0 < self.max_cps <= 20):
            raise ValueError("max_cps 不合理")
        if not (80 <= self.fade_in_ms <= 150):
            raise ValueError("fade_in_ms 必须在 80–150 ms（PRD 第 7 页）")
        if not (0 <= self.lead_in <= self.max_sync_offset):
            raise ValueError("lead_in 必须 <= max_sync_offset")
        if not (0 <= self.tail <= self.max_sync_offset):
            raise ValueError("tail 必须 <= max_sync_offset")

    def to_dict(self) -> dict[str, Any]:
        return {
            "orientation": self.orientation,
            "width": self.width,
            "height": self.height,
            "max_lines": self.max_lines,
            "line_mode": self.line_mode,
            "length_preference": self.length_preference,
            "max_chars_per_line": self.max_chars,
            "target_min_chars_per_line": self.min_chars,
            "max_cue_chars": self.max_cue_chars,
            "english_max_chars_per_line": self.english_max_chars,
            "english_target_min_chars_per_line": self.english_min_chars,
            "english_max_cue_chars": self.max_english_cue_chars,
            "max_cps": self.max_cps,
            "max_duration": self.max_duration,
            "min_duration": self.min_duration,
            "lead_in": self.lead_in,
            "tail": self.tail,
            "max_sync_offset": self.max_sync_offset,
            "side_margin_ratio": self.side_margin_ratio,
            "bottom_margin_ratio": self.bottom_margin_ratio,
            "fade_in_ms": self.fade_in_ms,
        }


@dataclass
class SubtitleCue:
    index: int
    start: float
    end: float
    text: str
    lines: list[str] = field(default_factory=list)
    chars: int = 0
    cps: float = 0.0
    atom_from: int = 0
    atom_to: int = 0
    char_from: int = 0
    char_to: int = 0
    flags: list[str] = field(default_factory=list)

    @property
    def display_text(self) -> str:
        return "\n".join(self.lines) if self.lines else self.text

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
            "lines": self.lines,
            "chars": self.chars,
            "cps": round(self.cps, 2),
            "flags": self.flags,
        }


@dataclass
class SubtitlePlan:
    cues: list[SubtitleCue]
    source_transcript: TranscriptResult
    cut_transcript: TranscriptResult
    policy: SubtitlePolicy
    glossary: "Glossary"
    edl: list[dict[str, float]] = field(default_factory=list)
    validation: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return self.cut_transcript.duration

    def to_role_a_cues(self) -> list[dict[str, Any]]:
        """A 的 build_ass 需要的字段；文本已按 ≤2 行切好。"""
        return [
            {
                "cue_id": f"cue_{cue.index:04d}",
                "start_ms": int(round(cue.start * 1000)),
                "end_ms": int(round(cue.end * 1000)),
                "text": "\n".join(cue.lines),
            }
            for cue in self.cues
        ]

    def layout_contract(self) -> dict[str, Any]:
        p = self.policy
        side = int(round(p.width * p.side_margin_ratio))
        bottom = int(round(p.height * p.bottom_margin_ratio))
        return {
            "schema_version": SCHEMA_VERSION,
            "owner": {
                "text_and_time": "subtitle_segmentation.py",
                "visual_style": "subtitle_style.py",
            },
            "orientation": p.orientation,
            "canvas": {"width": p.width, "height": p.height},
            "safe_area": {
                "left_px": side,
                "right_px": side,
                "bottom_px": bottom,
                "horizontal_ratio_each": p.side_margin_ratio,
                "bottom_ratio": p.bottom_margin_ratio,
            },
            "text_box": {
                "max_lines": p.max_lines,
                "chars_per_line": {"target_min": p.min_chars, "max": p.max_chars},
                "max_cue_chars": p.max_cue_chars,
                "english_chars_per_line": {
                    "target_min": p.english_min_chars,
                    "max": p.english_max_chars,
                },
                "english_max_cue_chars": p.max_english_cue_chars,
                "length_preference": p.length_preference,
                "reading_speed_max_cps": p.max_cps,
            },
            "fade_in_ms": p.fade_in_ms,
            "timing": {
                "lead_in_s": p.lead_in,
                "tail_s": p.tail,
                "max_sync_offset_s": p.max_sync_offset,
            },
            "fields_owned_by_text": ["text", "lines", "start", "end", "punctuation"],
            "fields_owned_by_style": [
                "font", "font_size", "color", "outline", "shadow", "position", "fade",
            ],
        }


# ---------------------------------------------------------------------------
# 术语表
# ---------------------------------------------------------------------------

_DEFAULT_TERMS: dict[str, list[str]] = {
    "org": [
        "国家安全部", "公安部", "中央网信办", "国家网信办", "国务院", "发改委",
        "工信部", "教育部", "中国人民银行", "证监会", "银保监会", "最高人民法院",
        "最高人民检察院", "字节跳动", "腾讯", "阿里巴巴", "蚂蚁集团", "百度",
        "华为", "小米", "京东", "美团", "拼多多", "网易", "快手", "哔哩哔哩",
        "宁德时代", "比亚迪", "中芯国际", "大疆", "科大讯飞", "商汤科技",
        "旷视科技", "智谱AI", "月之暗面", "深度求索", "OpenAI", "Anthropic",
        "实践队",
        "Google", "Microsoft", "Apple", "Meta", "Amazon", "NVIDIA", "英伟达",
        "英特尔", "台积电", "三星", "纳斯达克", "纽交所", "港交所", "上交所",
        "深交所", "科创板", "创业板",
    ],
    "tech": [
        "总体国家安全观", "国家安全", "生成式人工智能", "人工智能", "大语言模型",
        "大模型", "机器学习", "深度学习", "神经网络", "自然语言处理",
        "计算机视觉", "语音识别", "自动语音识别", "数据安全", "网络安全",
        "信息安全", "认知战", "媒介素养", "深度伪造", "深度伪造技术", "算法推荐", "隐私计算",
        "联邦学习", "区块链", "云计算", "边缘计算", "数字孪生", "元宇宙",
        "芯片", "半导体", "光刻机", "新能源汽车", "自动驾驶", "动力电池",
        "储能", "光伏", "碳中和", "碳达峰", "数字经济", "平台经济", "反垄断",
        "知识产权", "供应链", "产业链", "国产替代", "关键信息基础设施",
        "网络诈骗", "电信诈骗", "舆论战", "信息茧房", "算法黑箱",
    ],
    "law": [
        "中华人民共和国国家安全法", "反间谍法", "数据安全法", "网络安全法",
        "个人信息保护法", "密码法", "关键信息基础设施安全保护条例",
    ],
    "metric": [
        "国内生产总值", "人均可支配收入", "居民消费价格指数", "采购经理指数",
        "固定资产投资", "社会消费品零售总额", "研发投入", "市场占有率",
        "居民人均消费支出", "工业增加值",
    ],
    "product": [
        "ChatGPT", "GPT-4o", "GPT-4", "DeepSeek", "Claude", "Gemini", "Sora",
        "Transformer", "BERT", "iPhone", "鸿蒙", "HarmonyOS", "安卓", "Android",
        "抖音", "微信", "视频号", "小红书", "淘宝", "天猫", "支付宝",
    ],
    "en": [
        "AIGC", "AGI", "LLM", "NLP", "ASR", "TTS", "OCR", "GPU", "CPU", "TPU",
        "API", "SDK", "SaaS", "PaaS", "IaaS", "IPO", "CEO", "CTO", "CFO", "COO",
        "GDP", "CPI", "PMI", "5G", "6G", "Wi-Fi", "IoT", "VR", "AR", "XR", "MR",
        "UGC", "PGC", "O2O", "B2B", "B2C", "C2C", "ToB", "ToC", "A/B测试",
        "AI", "IT", "PC", "App",
    ],
}

# ASR 常见同音/错字，仅作为「保护匹配别名」，不改写原文
_DEFAULT_ALIASES: dict[str, tuple[str, ...]] = {
    "生成式人工智能": ("生成是人工智能", "生成式 AI", "生成式AI"),
    "总体国家安全观": ("总体国家安全观", "总体国家安全"),
    "深度伪造": ("深度伪造", "Deepfake", "DeepFake"),
    "关键信息基础设施": ("关键信息基础设施", "关基"),
}


def _default_glossary_path() -> Path:
    """The shipped glossary file, resolved from the package, not the cwd."""
    return Path(__file__).resolve().parent.parent / "subtitle_glossary.json"


class Glossary:
    """最长匹配优先的术语表；匹配结果只用于断句保护。"""

    def __init__(self, terms: Iterable[Term] = ()) -> None:
        merged: dict[str, Term] = {}
        for term in terms:
            surfaces = [term.term, *term.aliases]
            for surface in surfaces:
                surface = surface.strip()
                if not surface:
                    continue
                existing = merged.get(surface)
                # 同一 surface 保留更长/更具体的规范词
                if existing is None or len(term.term) > len(existing.term):
                    merged[surface] = term
        self.terms = tuple(merged.values())
        self._surfaces: dict[str, Term] = merged
        # 规范词条去重：别名只参与匹配，不在术语表里重复列同一词条
        unique_terms: list[Term] = []
        seen_terms: set[str] = set()
        for term in merged.values():
            if term.term in seen_terms:
                continue
            seen_terms.add(term.term)
            unique_terms.append(term)
        self.terms = tuple(unique_terms)
        self._by_first: dict[str, list[str]] = {}
        for surface in sorted(merged, key=lambda s: (-len(s), s)):
            self._by_first.setdefault(surface[0], []).append(surface)
        self._by_first_lower: dict[str, list[str]] = {}
        for surface in sorted(merged, key=lambda s: (-len(s), s)):
            if surface[0].isascii():
                self._by_first_lower.setdefault(surface[0].lower(), []).append(surface)

    @classmethod
    def from_json(cls, path: str | os.PathLike[str]) -> "Glossary":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        terms = []
        for item in data.get("terms", []):
            if isinstance(item, str):
                terms.append(Term(item, "tech"))
            else:
                terms.append(
                    Term(
                        item["term"],
                        item.get("category", "tech"),
                        tuple(item.get("aliases", ())),
                        item.get("note", ""),
                    )
                )
        return cls(terms)

    @classmethod
    def default(cls) -> "Glossary":
        # Load the file that the repository ships as the glossary source of
        # truth.  Earlier this method rebuilt a separate hard-coded list, so an
        # external JSON update (for example adding 实践队) never reached
        # team_adapters.build_subtitles.  Keep the built-in list only as a
        # fallback for source distributions that omit the JSON file.
        path = _default_glossary_path()
        if path.is_file():
            return cls.from_json(path)
        terms: list[Term] = []
        for category, items in _DEFAULT_TERMS.items():
            for item in items:
                terms.append(Term(item, category, _DEFAULT_ALIASES.get(item, ())))
        return cls(terms)

    def merged(self, other: "Glossary") -> "Glossary":
        return Glossary([*self.terms, *other.terms])

    def surface_terms(self) -> list[str]:
        return sorted(self._surfaces, key=lambda s: (-len(s), s))

    def find(self, text: str) -> list[tuple[int, int, str]]:
        """返回 [(start, end, canonical_term)]，互不重叠、最长优先。"""
        spans: list[tuple[int, int, str]] = []
        i = 0
        n = len(text)
        while i < n:
            best: str | None = None
            candidates = list(self._by_first.get(text[i], ()))
            if text[i].isascii():
                candidates += self._by_first_lower.get(text[i].lower(), ())
            # 去重并保持长词优先
            seen: set[str] = set()
            for surface in sorted(set(candidates), key=lambda s: (-len(s), s)):
                if surface in seen:
                    continue
                seen.add(surface)
                if not text.startswith(surface, i) and not (
                    surface[0].isascii()
                    and text[i:i + len(surface)].lower() == surface.lower()
                ):
                    continue
                if not self._boundary_ok(text, i, i + len(surface)):
                    continue
                best = surface
                break
            if best is None:
                i += 1
                continue
            term = self._surfaces[best]
            spans.append((i, i + len(best), term.term))
            i += len(best)
        return spans

    @staticmethod
    def _boundary_ok(text: str, start: int, end: int) -> bool:
        def alnum(ch: str) -> bool:
            return ch.isascii() and ch.isalnum()

        if start > 0 and alnum(text[start]) and alnum(text[start - 1]):
            return False
        if end < len(text) and alnum(text[end - 1]) and alnum(text[end]):
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "version": VERSION,
            "description": "字幕断句术语表：专业词/公司名/数字/英文缩写不跨条。",
            "policy": {
                "match": "longest_first",
                "protect_categories": ["org", "tech", "law", "metric", "product", "en"],
                "never_split_across_cues": True,
                "number_and_unit_is_atomic": True,
                "ascii_boundary_aware": True,
                "punctuation_counts_as_one_visible_char": True,
            },
            "patterns": [
                {"name": "number_unit", "category": "number", "regex": _RE_NUMBER.pattern,
                 "note": "数字+单位整体保护，如 120 亿元、5 亿、30 秒"},
                {"name": "percent", "category": "number", "regex": _RE_PERCENT.pattern,
                 "note": "百分比整体保护"},
                {"name": "date", "category": "number", "regex": _RE_DATE.pattern,
                 "note": "日期整体保护"},
                {"name": "ordinal", "category": "number", "regex": _RE_ORDINAL.pattern,
                 "note": "第 N / 第 N 条整体保护"},
                {"name": "latin_phrase", "category": "en", "regex": _RE_LATIN.pattern,
                 "note": "英文词组/型号整体保护，如 GPT-4o、OpenAI"},
                {"name": "acronym", "category": "en", "regex": _RE_ACRONYM.pattern,
                 "note": "英文缩写整体保护，如 AI、GDP、IPO"},
            ],
            "terms": [
                {
                    "term": t.term,
                    "category": t.category,
                    "aliases": list(t.aliases),
                    "note": t.note,
                }
                for t in sorted(self.terms, key=lambda t: (t.category, t.term))
            ],
        }


def write_default_glossary(path: str | os.PathLike[str]) -> str:
    glossary = Glossary.default()
    Path(path).write_text(
        json.dumps(glossary.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return str(path)


# ---------------------------------------------------------------------------
# 原子化
# ---------------------------------------------------------------------------


@dataclass
class _Atom:
    text: str
    start: float
    end: float
    kind: str                 # term / number / latin / cjk / punct
    char_from: int
    char_to: int
    term: str | None = None

    @property
    def length(self) -> int:
        return visible_len(self.text)


def _normalize_punctuation(text: str) -> str:
    """半角标点转全角；保留数字/英文内部的 . , : / -。"""
    out = list(text)
    mapping = {",": "，", ";": "；", ":": "：", "?": "？", "!": "！", ".": "。"}
    for i, ch in enumerate(text):
        if ch not in mapping:
            continue
        prev = text[i - 1] if i > 0 else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if ch in ".:：,，" and prev.isdigit() and nxt.isdigit():
            continue
        if ch == "." and prev.isascii() and prev.isalpha() and nxt.isascii() and nxt.isalpha():
            continue
        if ch == ":" and prev.isascii() and nxt.isascii() and (prev.isalnum() and nxt.isalnum()):
            continue
        out[i] = mapping[ch]
    return "".join(out)


def _select_spans(
    text: str,
    glossary: Glossary,
) -> list[tuple[int, int, str, str | None]]:
    """合并术语/数字/英文候选区间；返回 (start,end,kind,term)。"""
    candidates: list[tuple[int, int, int, str, str | None]] = []
    for start, end, term in glossary.find(text):
        candidates.append((start, end, 0, "term", term))
    for regex, kind in (
        (_RE_DATE, "number"),
        (_RE_ORDINAL, "number"),
        (_RE_PERCENT, "number"),
        (_RE_NUMBER, "number"),
        (_RE_LATIN, "latin"),
        (_RE_ACRONYM, "latin"),
    ):
        for match in regex.finditer(text):
            if match.end() > match.start():
                candidates.append((match.start(), match.end(), 1, kind, None))
    # 同一位置：术语优先，其次更长
    candidates.sort(key=lambda c: (c[0], c[2], -(c[1] - c[0])))
    selected: list[tuple[int, int, str, str | None]] = []
    last_end = -1
    for start, end, _priority, kind, term in candidates:
        if start < last_end:
            continue
        selected.append((start, end, kind, term))
        last_end = end
    return selected


def _atomize(
    chars: list[CharTimestamp],
    glossary: Glossary,
) -> tuple[str, list[_Atom]]:
    """字符级时间戳 -> 不可再拆的原子序列。"""
    if not chars:
        return "", []
    raw = "".join(c.char for c in chars)
    text = _normalize_punctuation(raw)
    spans = _select_spans(text, glossary) if text else []
    span_at = {start: (end, kind, term) for start, end, kind, term in spans}
    atoms: list[_Atom] = []
    i = 0
    n = len(text)

    def add(start: int, end: int, kind: str, term: str | None = None) -> None:
        t = text[start:end]
        if not t:
            return
        s = chars[start].start
        e = chars[end - 1].end
        if e <= s:
            e = s + 0.01
        atoms.append(_Atom(t, s, e, kind, start, end, term))

    while i < n:
        if i in span_at:
            end, kind, term = span_at[i]
            add(i, end, kind, term)
            i = end
            continue
        ch = text[i]
        if ch.isspace():
            add(i, i + 1, "space")
            i += 1
            continue
        if ch in PUNCT_ALL:
            j = i + 1
            while j < n and text[j] in PUNCT_ALL:
                j += 1
            add(i, j, "punct")
            i = j
            continue
        if ch.isascii() and ch.isalnum():
            match = _RE_LATIN.match(text, i) or _RE_NUMBER.match(text, i)
            if match and match.end() > i:
                add(i, match.end(), "latin")
                i = match.end()
                continue
        add(i, i + 1, "cjk")
        i += 1

    # 标点并入前一个原子（句首标点并入后一个），避免出现以标点开头的条
    merged: list[_Atom] = []
    pending_prefix = ""
    for atom in atoms:
        if atom.kind == "punct":
            if merged:
                prev = merged[-1]
                prev.text += atom.text
                prev.end = max(prev.end, atom.end)
                prev.char_to = atom.char_to
            else:
                pending_prefix += atom.text
            continue
        if pending_prefix:
            atom.text = pending_prefix + atom.text
            atom.char_from = max(0, atom.char_from - len(pending_prefix))
            pending_prefix = ""
        merged.append(atom)
    if pending_prefix and merged:
        merged[-1].text += pending_prefix
    return text, merged


# ---------------------------------------------------------------------------
# 断点打分与动态规划
# ---------------------------------------------------------------------------


def _can_break_before(atoms: list[_Atom], i: int) -> bool:
    if i <= 0 or i >= len(atoms):
        return True
    prev, nxt = atoms[i - 1], atoms[i]
    if nxt.text[0] in PUNCT_CLOSE or nxt.text[0] in PUNCT_ALL:
        return False
    if prev.text[-1] in PUNCT_OPEN:
        return False
    if prev.text == "第" and nxt.kind == "number":
        return False
    if len(nxt.text) == 1 and nxt.text in BIND_LEFT:
        return False
    if len(prev.text) == 1 and prev.text in BIND_RIGHT:
        return False
    if nxt.text[0] in "个位名家种项条次岁倍" and prev.kind == "number":
        return False
    if nxt.text in {"和", "与", "或", "及"}:
        return False
    left_tail = "".join(atom.text for atom in atoms[max(0, i - 8):i])
    right_head = "".join(atom.text for atom in atoms[i:i + 4])
    if left_tail.endswith(BIND_RIGHT_PHRASES):
        return False
    if _splits_word(left_tail, right_head):
        return False
    return True


def _boundary_score(atoms: list[_Atom], i: int) -> float:
    """断点质量：越高越适合断条。"""
    if i <= 0 or i >= len(atoms):
        return 12.0
    prev, nxt = atoms[i - 1], atoms[i]
    gap = max(0.0, nxt.start - prev.end)
    score = min(gap, 0.90) * 14.0
    last = prev.text[-1]
    if last in PUNCT_STRONG:
        score += 42.0
    elif last in PUNCT_WEAK:
        score += 18.0
    if nxt.text[0] in PUNCT_ALL:
        score -= 45.0
    left_text = "".join(atom.text for atom in atoms[max(0, i - 8):i])
    right_text = "".join(atom.text for atom in atoms[i:i + 4])
    if right_text.startswith(DISCOURSE):
        score += 9.0
    if left_text.endswith(BIND_RIGHT_PHRASES):
        score -= 40.0
    if left_text.endswith(_FRAME_ENDS):
        score += 35.0
    if nxt.text in {"和", "与", "或", "及"}:
        score -= 60.0
    if nxt.text[0] in "但可所因如若虽尽即于" and len(nxt.text) == 1:
        score += 4.0
    if last in FINAL_PARTICLES:
        score += 7.0
    if last in "的了着过地得":
        score -= 6.0
    if nxt.text[0] in BIND_LEFT:
        score -= 22.0
    if prev.text[-1] in BIND_RIGHT or prev.text in BIND_RIGHT:
        score -= 16.0
    if nxt.kind in {"term", "number", "latin"}:
        score += 2.0
    if _splits_word(left_text, right_text):
        score -= 120.0
    return score


def _cue_cost(
    atoms: list[_Atom],
    i: int,
    j: int,
    length: int,
    duration: float,
    policy: SubtitlePolicy,
    is_last: bool,
    english: bool = False,
) -> float:
    if length <= 0 or duration <= 0:
        return 1e9
    cost = 0.0
    max_line = policy.english_max_chars if english else policy.max_chars
    min_line = policy.english_min_chars if english else policy.min_chars
    min_cue = policy.english_min_chars if english else policy.min_cue_chars
    if policy.length_preference == "short":
        target_line, over_penalty = min_line, 0.65
    elif policy.length_preference == "long":
        target_line, over_penalty = max_line * 0.95, 0.18
    else:
        target_line, over_penalty = max_line * 0.82, 0.42
    # 目标长度：优先 1 行，其次 2 行；过长/过短都惩罚
    if length <= max_line:
        cost += abs(length - target_line) * 0.22
    else:
        cost += (length - max_line) * over_penalty
    if length < min_cue and not is_last:
        cost += (min_cue - length) * 5.0
    # 阅读速度：硬约束的软化版本，超速重罚
    cps = length / max(duration, 0.05)
    if cps > policy.max_cps:
        cost += (cps - policy.max_cps) * 140.0
    elif cps < policy.min_cps:
        cost += (policy.min_cps - cps) * 2.5
    if duration > policy.max_duration:
        return 1e9
    if duration < policy.min_duration:
        cost += (policy.min_duration - duration) * 9.0
    # 句末标点：有标点显著更好；末条没有标点重罚
    ends_punct = atoms[j - 1].text[-1] in PUNCT_ALL
    if ends_punct:
        cost -= 5.0
    else:
        cost += 4.0 if not is_last else 14.0
    # 断点质量
    cost -= 0.50 * _boundary_score(atoms, i)
    cost -= 0.65 * _boundary_score(atoms, j)
    return cost


def _dp_segment(atoms: list[_Atom], policy: SubtitlePolicy) -> list[tuple[int, int]]:
    n = len(atoms)
    if n == 0:
        return []
    max_total = max(policy.max_cue_chars, policy.max_english_cue_chars)
    dp = [1e18] * (n + 1)
    back = [0] * (n + 1)
    dp[0] = 0.0
    for j in range(1, n + 1):
        if j < n and not _can_break_before(atoms, j):
            continue
        length = 0
        has_cjk = False
        has_latin = False
        is_last = j == n
        for i in range(j - 1, -1, -1):
            atom = atoms[i]
            if _RE_HAS_CJK.search(atom.text):
                has_cjk = True
            if _RE_ASCII_LETTER.search(atom.text):
                has_latin = True
            english = has_latin and not has_cjk
            limit = policy.max_english_cue_chars if english else policy.max_cue_chars
            length += atom.length
            if length > limit:
                break
            if not _can_break_before(atoms, i):
                continue
            duration = atoms[j - 1].end - atoms[i].start
            if duration > policy.max_duration * 1.35:
                break
            cost = _cue_cost(atoms, i, j, length, duration, policy, is_last, english)
            if dp[i] + cost < dp[j]:
                dp[j] = dp[i] + cost
                back[j] = i
    if dp[n] >= 1e17:
        # 兜底：按每种语言的最大字数硬切，保证永远有输出
        ranges: list[tuple[int, int]] = []
        start = 0
        length = 0
        has_cjk = False
        has_latin = False
        for idx, atom in enumerate(atoms):
            if _RE_HAS_CJK.search(atom.text):
                has_cjk = True
            if _RE_ASCII_LETTER.search(atom.text):
                has_latin = True
            english = has_latin and not has_cjk
            limit = policy.max_english_cue_chars if english else policy.max_cue_chars
            if length and length + atom.length > limit:
                ranges.append((start, idx))
                start = idx
                length = 0
                has_cjk = bool(_RE_HAS_CJK.search(atom.text))
                has_latin = bool(_RE_ASCII_LETTER.search(atom.text))
            length += atom.length
        ranges.append((start, n))
        return ranges
    ranges = []
    cursor = n
    while cursor > 0:
        ranges.append((back[cursor], cursor))
        cursor = back[cursor]
    return list(reversed(ranges))


# ---------------------------------------------------------------------------
# 标点恢复与分行
# ---------------------------------------------------------------------------


def _ends_punct(text: str) -> bool:
    return bool(text) and text[-1] in PUNCT_ALL


_TERMINAL_CLOSERS = "”’」』）》】〕］｝)]}\"'"


def _terminal_parts(text: str) -> tuple[str, str]:
    """Split trailing closing quotes/brackets so punctuation lands inside them."""
    end = len(text)
    while end and text[end - 1] in _TERMINAL_CLOSERS:
        end -= 1
    return text[:end], text[end:]


# 在长句内部补标点：句号用于明显的另起话题，逗号用于转折/举例
_DISCOURSE_PUNCT = (
    ("。", ("这里有个", "这件事", "这时候", "接下来", "很多人以为", "大家以为", "很多人觉得")),
    ("，", ("也就是", "就是说", "也就是说", "但是", "不过", "所以", "因为", "如果", "其实", "但")),
)


def _insert_discourse_punct(text: str) -> str:
    inserted = 0
    for mark, markers in _DISCOURSE_PUNCT:
        for marker in markers:
            if inserted >= 2:
                break
            idx = text.find(marker)
            if idx <= 1 or idx >= len(text) - 1:
                continue
            prev = text[idx - 1]
            if prev in PUNCT_ALL:
                continue
            if marker == "其实" and prev == "但":
                continue
            if marker == "但" and prev in "不非":
                continue
            if marker in {"所以", "因为", "如果"} and prev in "之其如":
                continue
            if _splits_word(text[:idx], text[idx:]):
                continue
            left_chunk = re.split(r"[，。！？；：、,!?;:]", text[:idx])[-1].strip()
            if visible_len(left_chunk) < 2:
                continue
            text = text[:idx] + mark + text[idx:]
            inserted += 1
    return text


def _choose_terminal(text: str, gap_after: float, is_last: bool) -> str:
    stripped = text.rstrip("，、；：,;:")
    if stripped.endswith(("吗", "呢", "么", "嘛")):
        return "？"
    if stripped.startswith(QUESTION_HEADS) or any(q in stripped for q in ("是不是", "有没有", "能不能")):
        return "？"
    if stripped.startswith(IMPERATIVE_HEADS):
        return "！"
    if is_last or gap_after >= 0.45:
        return "。"
    if stripped.endswith(("啊", "呀", "啦")) and any(w in stripped for w in ("太", "真", "非常")):
        return "！"
    return "，"


def _restore_punctuation(
    atoms: list[_Atom],
    ranges: list[tuple[int, int]],
    policy: SubtitlePolicy,
) -> list[tuple[int, int, str]]:
    """为每条补句末标点；在长停顿处补内部逗号。返回 (i,j,text)。"""
    result: list[tuple[int, int, str]] = []
    for k, (i, j) in enumerate(ranges):
        text = "".join(atom.text for atom in atoms[i:j])
        # 内部长停顿补逗号（最多 2 处）
        inserted = 0
        for b in range(i + 1, j):
            if inserted >= 2:
                break
            gap = atoms[b].start - atoms[b - 1].end
            if gap < 0.32:
                continue
            if _ends_punct(atoms[b - 1].text) or atoms[b].text[0] in PUNCT_ALL:
                continue
            if visible_len(text) < max(10, policy.min_cue_chars):
                continue
            left_text = "".join(atom.text for atom in atoms[i:b])
            right_text = "".join(atom.text for atom in atoms[b:j])
            if _splits_word(left_text, right_text):
                continue
            if atoms[b].text[0] in BIND_LEFT or atoms[b - 1].text[-1] in BIND_RIGHT:
                continue
            left_chunk = re.split(r"[，。！？；：、,!?;:]", left_text)[-1].strip()
            if visible_len(left_chunk) < 2 or visible_len(right_text) < 2:
                continue
            atoms[b - 1].text = atoms[b - 1].text + "，"
            text = "".join(atom.text for atom in atoms[i:j])
            inserted += 1
        gap_after = (atoms[j].start - atoms[j - 1].end) if j < len(atoms) else 0.0
        is_last = k == len(ranges) - 1
        next_text = ""
        if k + 1 < len(ranges):
            ni, nj = ranges[k + 1]
            next_text = "".join(atom.text for atom in atoms[ni:nj])
        text = _insert_discourse_punct(text)
        if text.endswith("、"):
            text = text[:-1] + "，"
        strong_next = next_text.startswith(
            ("但", "所以", "因为", "如果", "不过", "其实", "然后", "另外", "因此", "于是", "这里")
        )
        core, tail = _terminal_parts(text)
        if core and not _ends_punct(core):
            mark = _choose_terminal(core, gap_after, is_last)
            if mark in PUNCT_WEAK and strong_next:
                mark = "。"
            text = core + mark + tail
        elif core and core[-1] in PUNCT_WEAK and (
            is_last or gap_after >= 0.60 or strong_next
        ):
            text = core[:-1] + "。" + tail
        result.append((i, j, _normalize_display(text)))
    return result


def _normalize_display(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([，。！？；：、）》】」』])", r"\1", text)
    text = re.sub(r"([（《【「『])\s+", r"\1", text)
    # 中文与英文/数字之间补一个空格（更易读，也避免「AI大模型」挤在一起）
    text = re.sub(r"(?<=[\u3400-\u9fff])(?=[A-Za-z0-9])", " ", text)
    text = re.sub(r"(?<=[A-Za-z0-9%])(?=[\u3400-\u9fff])", " ", text)
    return text


def _line_ok(line: str, policy: SubtitlePolicy) -> bool:
    if not line.strip():
        return False
    count = visible_len(line)
    return count <= _line_char_limit(line, policy)


def _display_tokens(text: str, glossary: Glossary | None = None) -> list[str]:
    """分行用 token：术语/英文/数字/汉字/标点/空格。"""
    glossary = glossary or Glossary.default()
    spans = _select_spans(text, glossary)
    span_at = {s: (e, k) for s, e, k, _ in spans}
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if i in span_at:
            e, _ = span_at[i]
            tokens.append(text[i:e])
            i = e
            continue
        ch = text[i]
        if ch.isspace():
            tokens.append(" ")
            i += 1
        elif ch in PUNCT_ALL:
            j = i + 1
            while j < n and text[j] in PUNCT_ALL:
                j += 1
            tokens.append(text[i:j])
            i = j
        elif ch.isascii() and ch.isalnum():
            m = _RE_LATIN.match(text, i) or _RE_NUMBER.match(text, i)
            if m and m.end() > i:
                tokens.append(text[i:m.end()])
                i = m.end()
            else:
                tokens.append(ch)
                i += 1
        else:
            tokens.append(ch)
            i += 1
    return tokens


def wrap_text(text: str, policy: SubtitlePolicy, glossary: Glossary | None = None) -> list[str] | None:
    """在 ≤max_lines 内分行；无法合法分行时返回 None（由调用方拆条）。"""
    if "\n" in text:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) <= policy.max_lines and all(_line_ok(line, policy) for line in lines):
            return lines
        return None
    if _line_ok(text, policy):
        return [text]
    tokens = _display_tokens(text, glossary)
    if len(tokens) < 2:
        return None
    # 计算 token 累积宽度，寻找最佳切点
    prefix = [0.0]
    for token in tokens:
        prefix.append(prefix[-1] + width_units(token))
    total_w = prefix[-1]
    candidates: list[tuple[float, int]] = []
    for k in range(1, len(tokens)):
        left = "".join(tokens[:k]).strip()
        right = "".join(tokens[k:]).strip()
        if not left or not right:
            continue
        if left[-1] in PUNCT_OPEN or right[0] in PUNCT_CLOSE:
            continue
        if not _line_ok(left, policy) or not _line_ok(right, policy):
            continue
        if left[-1] in BIND_RIGHT or right[0] in BIND_LEFT:
            continue
        if right[0] in "和与或及":
            continue
        if left.endswith(BIND_RIGHT_PHRASES):
            continue
        if _splits_word(left, right):
            continue
        balance = abs(prefix[k] - (total_w - prefix[k]))
        boundary_bonus = 6.0 if left[-1] in PUNCT_ALL else 0.0
        discourse_bonus = 3.0 if right.startswith(DISCOURSE) else 0.0
        if right.startswith(("就会", "就能", "就要", "才会", "才能", "将会", "而是", "所以", "但是", "如果", "因为")):
            discourse_bonus += 3.0
        candidates.append((balance - boundary_bonus - discourse_bonus, k))
    if not candidates:
        return None
    _, k = min(candidates)
    return ["".join(tokens[:k]).strip(), "".join(tokens[k:]).strip()]


# ---------------------------------------------------------------------------
# 剪辑时间轴映射（复用项目 remap_transcript_for_cut 的语义）
# ---------------------------------------------------------------------------


def _task_bounds(task: Any) -> tuple[float, float, bool]:
    if isinstance(task, dict):
        start = float(task.get("start", 0.0))
        end = float(task.get("end", 0.0))
        confirmed = bool(task.get("confirmed", True))
    else:
        start = float(getattr(task, "start", 0.0))
        end = float(getattr(task, "end", 0.0))
        confirmed = bool(getattr(task, "confirmed", True))
    return start, end, confirmed


def calculate_keep_segments(tasks: Sequence[Any], duration: float) -> list[tuple[float, float]]:
    """删除区间取补集，得到保留区间；与 editor.calculate_keep_segments 同语义。"""
    deletions: list[tuple[float, float]] = []
    for task in tasks:
        start, end, confirmed = _task_bounds(task)
        if not confirmed:
            continue
        start = max(0.0, min(start, duration))
        end = max(0.0, min(end, duration))
        if end - start > 0.001:
            deletions.append((start, end))
    if not deletions:
        return [(0.0, round(duration, 3))] if duration > 0 else []
    deletions.sort()
    merged: list[list[float]] = []
    for start, end in deletions:
        if merged and start <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    keeps: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in merged:
        if start - cursor > 1e-6:
            keeps.append((round(cursor, 3), round(start, 3)))
        cursor = max(cursor, end)
    if duration - cursor > 1e-6:
        keeps.append((round(cursor, 3), round(duration, 3)))
    return keeps


def remap_transcript_for_cut(
    transcript: TranscriptResult,
    tasks: Sequence[Any],
    *,
    tolerance: float = 0.012,
    with_edl: bool = False,
) -> TranscriptResult | tuple[TranscriptResult, list[dict[str, float]]]:
    """把字符时间戳从原时间轴映射到剪辑后时间轴。

    与旧实现的关键差异：
    * 字符跨剪切点时按重叠部分裁剪，而不是整字丢弃（避免丢字/错位）。
    * 一个字符最多映射一次，跨多个保留段时取重叠最长的一段。
    * with_edl=True 时额外返回 EDL，便于预览、烧录、SRT 共用同一条时间轴。
    """
    keeps = calculate_keep_segments(tasks, transcript.duration)
    mapped: list[CharTimestamp] = []
    new_pos = 0.0
    used: set[int] = set()
    edl: list[dict[str, float]] = []

    for keep_start, keep_end in keeps:
        offset = keep_start - new_pos
        for index, char in enumerate(transcript.chars):
            if index in used:
                continue
            if char.end <= keep_start + 1e-9 or char.start >= keep_end - 1e-9:
                continue
            start = max(char.start, keep_start)
            end = min(char.end, keep_end)
            if end - start <= tolerance:
                continue
            mapped.append(
                CharTimestamp(
                    char.char,
                    round(start - offset, 3),
                    round(end - offset, 3),
                    src_index=char.src_index if char.src_index >= 0 else index,
                )
            )
            used.add(index)
        edl.append(
            {
                "src_start": round(keep_start, 3),
                "src_end": round(keep_end, 3),
                "dst_start": round(new_pos, 3),
                "dst_end": round(new_pos + keep_end - keep_start, 3),
            }
        )
        new_pos += keep_end - keep_start

    cut = TranscriptResult(
        video_file=transcript.video_file,
        full_text="".join(c.char for c in mapped),
        duration=round(new_pos, 3),
        chars=mapped,
    )
    if with_edl:
        return cut, edl
    return cut


# ---------------------------------------------------------------------------
# 组装、时间与阅读速度
# ---------------------------------------------------------------------------


def _make_cue(
    index: int,
    atoms: list[_Atom],
    i: int,
    j: int,
    text: str,
) -> SubtitleCue:
    return SubtitleCue(
        index=index,
        start=atoms[i].start,
        end=atoms[j - 1].end,
        text=text,
        lines=[],
        chars=visible_len(text),
        cps=0.0,
        atom_from=i,
        atom_to=j,
        char_from=atoms[i].char_from,
        char_to=atoms[j - 1].char_to,
    )


def _split_text(text: str, policy: SubtitlePolicy, glossary: Glossary | None = None) -> list[str] | None:
    """在合法断点把一条文本拆成两条；无法拆时返回 None。"""
    tokens = _display_tokens(text, glossary)
    if len(tokens) < 4:
        return None
    candidates: list[tuple[float, int]] = []
    for k in range(2, len(tokens) - 1):
        left = "".join(tokens[:k]).strip()
        right = "".join(tokens[k:]).strip()
        if not left or not right:
            continue
        if left[-1] in PUNCT_OPEN or right[0] in PUNCT_CLOSE:
            continue
        if visible_len(left) < 2 or visible_len(right) < 2:
            continue
        if left[-1] in BIND_RIGHT or right[0] in BIND_LEFT:
            continue
        if _splits_word(left, right):
            continue
        # 两部分都要能在一行内放下，否则交给更深层拆分
        bonus = 8.0 if left[-1] in PUNCT_ALL else 0.0
        if right.startswith(DISCOURSE):
            bonus += 4.0
        candidates.append((abs(visible_len(left) - visible_len(right)) - bonus, k))
    if not candidates:
        return None
    _, k = min(candidates)
    left = "".join(tokens[:k]).strip()
    right = "".join(tokens[k:]).strip()
    if not _ends_punct(left):
        left += "，"
    return [left, right]


def _speed_ok(chars: int, speech_duration: float, policy: SubtitlePolicy) -> bool:
    # 不用 lead/tail 的固定宽限来「凑」速度，否则会把一句话越拆越碎
    return chars / max(speech_duration, 0.03) <= policy.max_cps + 0.05


def _split_options(
    atoms: list[_Atom], cue: SubtitleCue, policy: SubtitlePolicy,
    glossary: Glossary | None = None,
) -> list[dict[str, Any]]:
    """枚举一条字幕内部的合法拆点，并标注是否真的能解决超速/超宽。"""
    text = cue.text
    tokens = _display_tokens(text, glossary)
    if len(tokens) < 4:
        return []
    options: list[dict[str, Any]] = []
    for k in range(1, len(tokens)):
        left = "".join(tokens[:k]).strip()
        right = "".join(tokens[k:]).strip()
        if not left or not right:
            continue
        if left[-1] in PUNCT_OPEN or right[0] in PUNCT_CLOSE:
            continue
        if left[-1] in BIND_RIGHT or right[0] in BIND_LEFT:
            continue
        if right[0] in "和与或及":
            continue
        if left.endswith(BIND_RIGHT_PHRASES):
            continue
        if visible_len(left) < 2 or visible_len(right) < 2:
            continue
        if _splits_word(left, right):
            continue
        if not _ends_punct(left):
            left += "，"
        b = _best_atom_split(atoms, cue.atom_from, cue.atom_to, left)
        if b <= cue.atom_from or b >= cue.atom_to:
            continue
        left_speech = atoms[b - 1].end - atoms[cue.atom_from].start
        right_speech = atoms[cue.atom_to - 1].end - atoms[b].start
        speed_ok = _speed_ok(visible_len(left), left_speech, policy) and _speed_ok(
            visible_len(right), right_speech, policy
        )
        balance = abs(visible_len(left) - visible_len(right))
        bonus = 8.0 if left[-1] in PUNCT_ALL else 0.0
        if right.startswith(DISCOURSE):
            bonus += 4.0
        options.append(
            {
                "left": left,
                "right": right,
                "b": b,
                "speed_ok": speed_ok,
                "balance": balance - bonus,
            }
        )
    return options


def _refine_cues(
    atoms: list[_Atom],
    ranges: list[tuple[int, int, str]],
    policy: SubtitlePolicy,
    glossary: Glossary | None = None,
) -> list[SubtitleCue]:
    """分行 + 阅读速度控制；只在拆完确实能满足约束时才拆条。"""
    queue: list[SubtitleCue] = []
    for idx, (i, j, text) in enumerate(ranges):
        queue.append(_make_cue(idx, atoms, i, j, text))

    finished: list[SubtitleCue] = []
    guard = 0
    # Splitting consumes at least one atom per leaf. A fixed cap silently
    # discards the end of long recordings.
    while queue:
        if guard > 2 * len(atoms) + len(ranges):
            raise ValueError("字幕拆分未能收敛，请检查分段。")
        guard += 1
        cue = queue.pop(0)
        duration = max(cue.end - cue.start, 0.03)
        lines = wrap_text(cue.text, policy, glossary)
        too_fast = cue.chars / duration > policy.max_cps * 1.04
        if lines is not None and not too_fast:
            cue.lines = lines
            finished.append(cue)
            continue

        options = _split_options(atoms, cue, policy, glossary)
        chosen: dict[str, Any] | None = None
        if too_fast:
            feasible = [o for o in options if o["speed_ok"]]
            if feasible:
                chosen = min(feasible, key=lambda o: o["balance"])
        if chosen is None and lines is None:
            # 版面放不下：优先选两部分都能在一到两行内排下的拆点
            layout_ok = [
                o for o in options
                if visible_len(o["left"]) <= _cue_char_limit(o["left"], policy)
                and visible_len(o["right"]) <= _cue_char_limit(o["right"], policy)
            ]
            if layout_ok:
                chosen = min(layout_ok, key=lambda o: o["balance"])
        if chosen is None:
            if lines is None:
                if policy.line_mode == "single" and policy.max_lines <= 1:
                    # A single-line cue that cannot fit even at its semantic
                    # boundary may fall back to two lines rather than drop
                    # trailing characters. This is the documented 14 fallback.
                    two_line_policy = replace(policy, max_lines=2)
                    fallback = wrap_text(cue.text, two_line_policy, glossary)
                    if fallback:
                        cue.lines = fallback
                        cue.flags.append("single_line_fallback")
                        finished.append(cue)
                        continue
                lines = _hard_wrap(cue.text, policy, glossary)
                cue.flags.append("layout_fallback")
            cue.lines = lines or [cue.text]
            if too_fast:
                cue.flags.append("speed_over")
            finished.append(cue)
            continue

        left = _make_cue(0, atoms, cue.atom_from, chosen["b"], chosen["left"])
        right = _make_cue(0, atoms, chosen["b"], cue.atom_to, chosen["right"])
        queue.insert(0, right)
        queue.insert(0, left)

    finished = [cue for cue in finished if cue.text.strip()]
    finished.sort(key=lambda c: (c.start, c.end))
    for idx, cue in enumerate(finished, 1):
        cue.index = idx
    return finished


def _best_atom_split(
    atoms: list[_Atom], i: int, j: int, left_text: str
) -> int:
    target = visible_len(left_text.rstrip("，。！？、；："))
    best = i + 1
    best_diff = 10 ** 9
    for b in range(i + 1, j):
        length = sum(atom.length for atom in atoms[i:b])
        diff = abs(length - target)
        if diff < best_diff:
            best_diff = diff
            best = b
    return best


def _hard_wrap(text: str, policy: SubtitlePolicy, glossary: Glossary | None = None) -> list[str]:
    if policy.max_lines <= 1:
        # Never truncate recognized text: a layout report may flag this row,
        # but C must not silently lose trailing characters.
        return [text]
    if len(text) <= 1:
        return [text]
    tokens = _display_tokens(text, glossary)
    if len(tokens) > 1:
        prefix, prefix_text = [0.0], [""]
        for token in tokens:
            prefix.append(prefix[-1] + width_units(token))
            prefix_text.append(prefix_text[-1] + token)
        total = prefix[-1]
        candidates: list[tuple[float, int]] = []
        for k in range(1, len(tokens)):
            left, right = prefix_text[k].strip(), text[len(prefix_text[k]):].strip()
            if not left or not right:
                continue
            if left[-1] in PUNCT_OPEN or right[0] in PUNCT_CLOSE:
                continue
            if left[-1] in BIND_RIGHT or right[0] in BIND_LEFT:
                continue
            if right[0] in "和与或及" or left.endswith(BIND_RIGHT_PHRASES):
                continue
            if _splits_word(left, right):
                continue
            candidates.append((abs(prefix[k] - (total - prefix[k])), k))
        if candidates:
            _, k = min(candidates)
            left, right = prefix_text[k].strip(), text[len(prefix_text[k]):].strip()
            if left and right:
                return [left, right]
    half = math.ceil(len(text) / 2)
    half = min(max(half, 1), len(text) - 1)
    return [text[:half], text[half:]]


def _merge_short_cues(
    cues: list[SubtitleCue], policy: SubtitlePolicy, glossary: Glossary | None = None
) -> list[SubtitleCue]:
    if len(cues) <= 1:
        return cues
    merged: list[SubtitleCue] = []
    for cue in cues:
        can_merge = False
        if merged:
            prev = merged[-1]
            gap = cue.start - prev.end
            prev_weak_end = (not _ends_punct(prev.text)) or prev.text[-1] in PUNCT_WEAK
            starts_new_thought = cue.text.startswith(DISCOURSE)
            prev_body = visible_len(prev.text.rstrip(PUNCT_ALL))
            next_body = visible_len(cue.text.rstrip(PUNCT_ALL))
            combined = prev.text + cue.text
            combined_duration = cue.end - prev.start
            # Merge across a weak comma whenever the combined cue can fit.
            # Also rescue short sentence fragments whose "sentence" gap is
            # only an artifact of the ASR/ct-punc mark, not an acoustic pause.
            continuation = prev_weak_end and gap < 0.55
            short_pair = (
                (prev_body <= 4 or next_body <= 4)
                and gap < 0.30
                and not (starts_new_thought and not prev_weak_end)
            )
            can_merge = (
                (continuation or short_pair)
                and 0 <= gap
                and visible_len(combined) <= _cue_char_limit(combined, policy)
                and (policy.length_preference != "short"
                     or visible_len(combined) <= _line_char_limit(combined, policy))
                and combined_duration <= policy.max_duration
                and visible_len(combined) / max(combined_duration, 0.05)
                    <= policy.max_cps * 1.03
            )
        if can_merge and wrap_text(merged[-1].text + cue.text, policy, glossary):
            prev = merged[-1]
            prev.text = prev.text + cue.text
            prev.end = cue.end
            prev.atom_to = cue.atom_to
            prev.char_to = cue.char_to
            prev.chars = visible_len(prev.text)
            prev.lines = wrap_text(prev.text, policy, glossary) or [prev.text]
            continue
        merged.append(cue)
    for idx, cue in enumerate(merged, 1):
        cue.index = idx
    return merged


def _merge_for_speed(
    cues: list[SubtitleCue], policy: SubtitlePolicy, glossary: Glossary | None = None
) -> list[SubtitleCue]:
    """若某条刚超速，而并到相邻条后能回到 9 字/秒内，则合并，避免无意义的短条。"""
    changed = True
    while changed:
        changed = False
        out: list[SubtitleCue] = []
        i = 0
        while i < len(cues):
            cue = cues[i]
            cps = cue.chars / max(cue.end - cue.start, 0.001)
            if cps <= policy.max_cps * 1.02 or i + 1 >= len(cues):
                out.append(cue)
                i += 1
                continue
            nxt = cues[i + 1]
            total_chars = cue.chars + nxt.chars
            total_duration = nxt.end - cue.start
            gap = nxt.start - cue.end
            can = (
                total_chars <= _cue_char_limit(cue.text + nxt.text, policy)
                and (policy.length_preference != "short"
                     or total_chars <= _line_char_limit(cue.text + nxt.text, policy))
                and total_duration > 0.05
                and total_chars / total_duration <= policy.max_cps * 0.98
                and gap < 0.40
                and not (cue.text[-1] in PUNCT_STRONG and gap > 0.15)
            )
            if can and wrap_text(cue.text + nxt.text, policy, glossary):
                cue.text = cue.text + nxt.text
                cue.end = nxt.end
                cue.atom_to = nxt.atom_to
                cue.char_to = nxt.char_to
                cue.chars = visible_len(cue.text)
                cue.lines = wrap_text(cue.text, policy, glossary) or [cue.text]
                cue.cps = cue.chars / max(cue.end - cue.start, 0.001)
                out.append(cue)
                i += 2
                changed = True
            else:
                out.append(cue)
                i += 1
        cues = out
        for idx, cue in enumerate(cues, 1):
            cue.index = idx
    return cues


def _ensure_terminal_punctuation(
    cues: list[SubtitleCue], policy: SubtitlePolicy, glossary: Glossary | None = None
) -> list[SubtitleCue]:
    """A standalone cue may end with 。！？…, never a bare comma/semicolon."""
    for cue in cues:
        if not cue.text:
            continue
        core, tail = _terminal_parts(cue.text)
        if not core or core[-1] in PUNCT_STRONG:
            continue
        base = core[:-1] if core[-1] in PUNCT_WEAK else core
        cue.text = base + _choose_terminal(base, 0.0, True) + tail
        cue.lines = wrap_text(cue.text, policy, glossary) or [cue.text]
        cue.chars = visible_len(cue.text)
    return cues


def _apply_timing(cues: list[SubtitleCue], duration: float, policy: SubtitlePolicy) -> None:
    for idx, cue in enumerate(cues):
        next_start = cues[idx + 1].start if idx + 1 < len(cues) else duration + 1.0
        speech_start = cue.start
        speech_end = cue.end
        cue.start = max(0.0, speech_start - policy.lead_in)
        if idx > 0:
            cue.start = max(cue.start, cues[idx - 1].end + 0.02)
        cue.end = min(speech_end + policy.tail, next_start - 0.012, duration)
        if cue.end <= cue.start:
            cue.end = min(cue.start + 0.12, duration)
        # 太短：优先延长到 0.6s，但最多只比字音晚 0.2s
        if cue.end - cue.start < policy.min_duration:
            limit = min(speech_end + policy.max_sync_offset, next_start - 0.012, duration)
            cue.end = max(cue.end, min(cue.start + policy.min_duration, limit))
        # 阅读速度不足：在 0.2s 同步容差内借时间；仍不够则标记待拆
        need = cue.chars / policy.max_cps
        if cue.end - cue.start < need:
            limit = min(speech_end + policy.max_sync_offset, next_start - 0.012, duration)
            cue.end = max(cue.end, min(cue.start + need, limit))
        cue.cps = cue.chars / max(cue.end - cue.start, 0.001)
        if cue.cps > policy.max_cps + 0.05:
            cue.flags.append("speed_over")
        if cue.end - speech_end > policy.max_sync_offset + 0.001:
            cue.flags.append("sync_end_over")
    if policy.line_mode == "single" or policy.max_lines == 1:
        # Sequential one-line captions should not blink with a few frames of
        # empty screen between adjacent speech. Close only short transition
        # gaps; a real paragraph pause remains a visible gap.
        for index in range(len(cues) - 1):
            gap = cues[index + 1].start - cues[index].end
            if 0 < gap <= 0.14:
                cues[index + 1].start = cues[index].end
                cues[index + 1].cps = cues[index + 1].chars / max(
                    cues[index + 1].end - cues[index + 1].start, 0.001)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def create_subtitle_segments(
    chars: list[CharTimestamp],
    policy: SubtitlePolicy | None = None,
    glossary: Glossary | None = None,
    *,
    max_chars: int | None = None,
    max_duration: float | None = None,
) -> list[SubtitleCue]:
    """语义断句入口（替代旧「满 15 字硬切」）。

    max_chars/max_duration 仅为兼容旧调用签名保留；传入 policy 时以 policy 为准。
    """
    policy = policy or SubtitlePolicy.from_template()
    if max_chars and max_chars != policy.max_chars:
        policy = SubtitlePolicy(**{**policy.__dict__, "max_chars": max_chars})
    if max_duration:
        policy.max_duration = max_duration
    glossary = glossary or Glossary.default()
    if not chars:
        return []
    _, atoms = _atomize(chars, glossary)
    if not atoms:
        return []
    ranges = _dp_segment(atoms, policy)
    texts = _restore_punctuation(atoms, ranges, policy)
    cues = _refine_cues(atoms, texts, policy, glossary)
    cues = _merge_short_cues(cues, policy, glossary)
    cues = _merge_for_speed(cues, policy, glossary)
    cues = _ensure_terminal_punctuation(cues, policy, glossary)
    duration = max(chars[-1].end, 0.1)
    _apply_timing(cues, duration, policy)
    for cue in cues:
        cue.flags = sorted({flag for flag in cue.flags if flag})
    return cues


def build_subtitle_plan(
    transcript: TranscriptResult,
    cuts: Sequence[Any] = (),
    policy: SubtitlePolicy | None = None,
    glossary: Glossary | None = None,
    *,
    validate: bool = True,
) -> SubtitlePlan:
    policy = policy or SubtitlePolicy.from_template()
    glossary = glossary or Glossary.default()
    cut_transcript, edl = remap_transcript_for_cut(transcript, cuts, with_edl=True)
    cues = create_subtitle_segments(cut_transcript.chars, policy, glossary)
    plan = SubtitlePlan(
        cues=cues,
        source_transcript=transcript,
        cut_transcript=cut_transcript,
        policy=policy,
        glossary=glossary,
        edl=edl,
    )
    if validate:
        plan.validation = validate_plan(plan)
        plan.stats = compute_stats(plan)
    return plan


def _cue_at_char(cues: list[SubtitleCue], index: int) -> SubtitleCue | None:
    for cue in cues:
        if cue.char_from <= index < cue.char_to:
            return cue
    return None


def _compare_spans(
    full_text: str,
    cues: list[SubtitleCue],
    spans: Iterable[tuple[int, int, str]],
    kind: str,
    limit: int = 8,
) -> list[dict[str, Any]]:
    issues = []
    for start, end, label in spans:
        if end <= start:
            continue
        first = _cue_at_char(cues, start)
        last = _cue_at_char(cues, end - 1)
        if first is None or last is None:
            continue
        if first.index != last.index:
            issues.append(
                {
                    "kind": kind,
                    "term": label,
                    "text": full_text[start:end],
                    "start": round(first.start, 3),
                    "end": round(last.end, 3),
                    "cue_from": first.index,
                    "cue_to": last.index,
                }
            )
            if len(issues) >= limit:
                break
    return issues


def _common_word_splits(full_text: str, cues: list[SubtitleCue], limit: int = 8) -> list[dict[str, Any]]:
    """Find known words split across cues or interrupted by punctuation inside a cue."""
    normalized_chars = []
    source_positions = []
    for position, char in enumerate(full_text):
        if "\u3400" <= char <= "\u9fff":
            normalized_chars.append(char)
            source_positions.append(position)
    normalized = "".join(normalized_chars)
    issues = []
    for word in sorted(_COMMON_WORDS, key=lambda value: (-len(value), value)):
        start = normalized.find(word)
        while start >= 0:
            positions = source_positions[start:start + len(word)]
            owners = [_cue_at_char(cues, position) for position in positions]
            split_by_cue = any(
                a is not None and b is not None and a.index != b.index
                for a, b in zip(owners, owners[1:])
            )
            split_by_punctuation = any(
                any(not char.isspace() and not ("\u3400" <= char <= "\u9fff")
                    for char in full_text[a + 1:b])
                for a, b in zip(positions, positions[1:])
            )
            if split_by_cue or split_by_punctuation:
                issues.append({"word": word, "text": full_text[positions[0]:positions[-1] + 1],
                               "cue_from": owners[0].index if owners[0] else None,
                               "cue_to": owners[-1].index if owners[-1] else None})
                if len(issues) >= limit:
                    return issues
            start = normalized.find(word, start + 1)
    return issues


def validate_plan(plan: SubtitlePlan) -> dict[str, Any]:
    policy = plan.policy
    cues = plan.cues
    full_text = plan.cut_transcript.full_text
    glossary = plan.glossary

    term_spans = [(s, e, t) for s, e, t in glossary.find(full_text)]
    term_splits = _compare_spans(full_text, cues, term_spans, "protected_term")

    number_spans = [
        (m.start(), m.end(), m.group()) for m in _RE_NUMBER.finditer(full_text) if len(m.group()) > 1
    ]
    number_splits = _compare_spans(full_text, cues, number_spans, "number_unit")
    latin_spans = [
        (m.start(), m.end(), m.group()) for m in _RE_ACRONYM.finditer(full_text) if len(m.group()) > 1
    ]
    latin_splits = _compare_spans(full_text, cues, latin_spans, "abbreviation")
    word_splits = _common_word_splits(full_text, cues)

    missing_punct = [
        {"cue": c.index, "text": c.text} for c in cues if not _ends_punct(c.text)
    ]
    too_many_lines = [
        {"cue": c.index, "lines": len(c.lines)} for c in cues if len(c.lines) > policy.max_lines
    ]
    line_over = []
    for cue in cues:
        for row, line in enumerate(cue.lines, 1):
            if not _line_ok(line, policy):
                line_over.append({"cue": cue.index, "row": row, "text": line, "chars": visible_len(line)})
    speed_over = [
        {"cue": c.index, "cps": round(c.cps, 2), "text": c.text}
        for c in cues
        if c.cps > policy.max_cps + 0.05
    ]
    overlaps = []
    for prev, nxt in zip(cues, cues[1:]):
        if nxt.start < prev.end - 0.001:
            overlaps.append({"prev": prev.index, "next": nxt.index, "overlap": round(prev.end - nxt.start, 3)})
    duration_over = [
        {"cue": c.index, "duration": round(c.end - c.start, 2)}
        for c in cues
        if c.end - c.start > policy.max_duration + 0.05
    ]
    # 覆盖率：剪辑后每个字符都应落在某条里
    uncovered = [
        {"index": i, "char": ch.char}
        for i, ch in enumerate(plan.cut_transcript.chars)
        if not ch.char.isspace() and _cue_at_char(cues, i) is None
    ]
    empty = [c.index for c in cues if not c.text.strip()]

    issues = {
        "protected_term_split": term_splits,
        "number_unit_split": number_splits,
        "abbreviation_split": latin_splits,
        "common_word_split": word_splits,
        "missing_punctuation": missing_punct,
        "too_many_lines": too_many_lines,
        "line_over_limit": line_over,
        "reading_speed_over": speed_over,
        "overlap": overlaps,
        "duration_over": duration_over,
        "uncovered_chars": uncovered[:8],
        "empty_cue": empty,
    }
    counts = {key: len(value) for key, value in issues.items()}
    ok = all(value == 0 for value in counts.values())
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": ok,
        "counts": counts,
        "issues": issues,
        "policy": policy.to_dict(),
        "cue_count": len(cues),
    }


def compute_stats(plan: SubtitlePlan) -> dict[str, Any]:
    cues = plan.cues
    total_chars = sum(c.chars for c in cues)
    cps_values = [c.cps for c in cues]
    return {
        "cue_count": len(cues),
        "total_chars": total_chars,
        "avg_chars": round(total_chars / len(cues), 2) if cues else 0,
        "max_chars": max((c.chars for c in cues), default=0),
        "avg_cps": round(sum(cps_values) / len(cps_values), 2) if cues else 0,
        "max_cps": round(max(cps_values), 2) if cues else 0,
        "over_speed": sum(1 for c in cues if c.cps > plan.policy.max_cps + 0.05),
        "missing_punct": sum(1 for c in cues if not _ends_punct(c.text)),
        "max_lines": max((len(c.lines) for c in cues), default=0),
        "duration": round(plan.cut_transcript.duration, 3),
        "removed": round(plan.source_transcript.duration - plan.cut_transcript.duration, 3),
        "cut_segments": len(plan.edl),
        "sync_budget": round(plan.policy.lead_in + plan.policy.tail, 3),
    }


# ---------------------------------------------------------------------------
# SRT / ASS 契约
# ---------------------------------------------------------------------------


def format_srt_time(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    millis_total = int(round(seconds * 1000))
    hours, rem = divmod(millis_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_srt(cues: Sequence[SubtitleCue]) -> str:
    blocks = []
    for cue in cues:
        blocks.append(
            f"{cue.index}\n{format_srt_time(cue.start)} --> {format_srt_time(cue.end)}\n"
            + "\n".join(cue.lines)
            + "\n"
        )
    return "\n".join(blocks)


def write_srt(plan_or_cues: SubtitlePlan | Sequence[SubtitleCue], path: str | os.PathLike[str]) -> str:
    cues = plan_or_cues.cues if isinstance(plan_or_cues, SubtitlePlan) else list(plan_or_cues)
    Path(path).write_text(build_srt(cues), encoding="utf-8")
    return str(path)


def write_layout_contract(plan: SubtitlePlan, path: str | os.PathLike[str]) -> str:
    Path(path).write_text(
        json.dumps(plan.layout_contract(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return str(path)


def write_report(plan: SubtitlePlan, path: str | os.PathLike[str]) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "module_version": VERSION,
        "clip": plan.source_transcript.video_file,
        "policy": plan.policy.to_dict(),
        "edl": plan.edl,
        "stats": plan.stats,
        "validation": plan.validation,
        "cues": [cue.to_dict() for cue in plan.cues],
        "layout_contract": plan.layout_contract(),
    }
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return str(path)


# ---------------------------------------------------------------------------
# 旧版算法（仅用于前后对照，不参与主流程）
# ---------------------------------------------------------------------------


@dataclass
class LegacySubtitleSegment:
    index: int
    start: float
    end: float
    text: str
    char_from: int
    char_to: int


def create_subtitle_segments_legacy(
    chars: list[CharTimestamp],
    max_chars: int = 15,
    max_duration: float = 3.0,
) -> list[LegacySubtitleSegment]:
    """完全复刻 output/local.py 旧逻辑：满 15 字 / 3 秒 / 遇标点即切。"""
    if not chars:
        return []
    segments: list[LegacySubtitleSegment] = []
    current: list[CharTimestamp] = []
    start_index = 0
    index = 1
    for offset, char in enumerate(chars):
        current.append(char)
        should_break = False
        if len(current) >= max_chars:
            should_break = True
        if current and (char.end - current[0].start) >= max_duration:
            should_break = True
        if char.char in "。！？，、；：":
            should_break = True
        if should_break and current:
            segments.append(
                LegacySubtitleSegment(
                    index=index,
                    start=current[0].start,
                    end=current[-1].end,
                    text="".join(c.char for c in current),
                    char_from=start_index,
                    char_to=offset + 1,
                )
            )
            index += 1
            current = []
            start_index = offset + 1
    if current:
        segments.append(
            LegacySubtitleSegment(
                index=index,
                start=current[0].start,
                end=current[-1].end,
                text="".join(c.char for c in current),
                char_from=start_index,
                char_to=len(chars),
            )
        )
    return segments


def compare_legacy(
    cut_transcript: TranscriptResult,
    glossary: Glossary,
    policy: SubtitlePolicy,
) -> dict[str, Any]:
    """计算旧版指标，用于新旧对照图/验收表。"""
    segments = create_subtitle_segments_legacy(cut_transcript.chars)
    cues = [
        SubtitleCue(
            index=seg.index,
            start=seg.start,
            end=seg.end,
            text=seg.text,
            lines=[seg.text],
            chars=visible_len(seg.text),
            cps=visible_len(seg.text) / max(seg.end - seg.start, 0.001),
            char_from=seg.char_from,
            char_to=seg.char_to,
        )
        for seg in segments
    ]
    full_text = cut_transcript.full_text
    term_splits = _compare_spans(full_text, cues, glossary.find(full_text), "protected_term")
    number_splits = _compare_spans(
        full_text,
        cues,
        [(m.start(), m.end(), m.group()) for m in _RE_NUMBER.finditer(full_text) if len(m.group()) > 1],
        "number_unit",
    )
    latin_splits = _compare_spans(
        full_text,
        cues,
        [(m.start(), m.end(), m.group()) for m in _RE_ACRONYM.finditer(full_text) if len(m.group()) > 1],
        "abbreviation",
    )
    return {
        "cue_count": len(cues),
        "max_cps": round(max((c.cps for c in cues), default=0), 2),
        "avg_cps": round(sum(c.cps for c in cues) / len(cues), 2) if cues else 0,
        "over_speed": sum(1 for c in cues if c.cps > policy.max_cps + 0.05),
        "missing_punctuation": sum(1 for c in cues if not _ends_punct(c.text)),
        "term_splits": term_splits,
        "number_splits": number_splits,
        "latin_splits": latin_splits,
        "term_split_count": len(term_splits) + len(number_splits) + len(latin_splits),
        "max_lines": 1,
        "cues": cues,
    }


# ---------------------------------------------------------------------------
# 兼容旧接口的简单包装
# ---------------------------------------------------------------------------


def generate_srt(
    transcript: TranscriptResult,
    output_path: str,
    max_chars: int | None = None,
    max_duration: float | None = None,
    *,
    policy: SubtitlePolicy | None = None,
    glossary: Glossary | None = None,
    cuts: Sequence[Any] = (),
) -> str:
    """兼容 output.local.generate_srt 的入口；默认走语义断句。

    cuts 传入删除任务时，会先 remap 到剪辑后时间轴再断句，保证 SRT 与成片一致。
    """
    plan = build_subtitle_plan(
        transcript,
        cuts,
        policy or SubtitlePolicy.from_template(),
        glossary or Glossary.default(),
    )
    return write_srt(plan, output_path)


# ---------------------------------------------------------------------------
# Phase 2：字幕条合并 / 拆分纯函数（供前端编辑与重烧复用）
# ---------------------------------------------------------------------------


def _normalize_edit_segments(segments: Sequence[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for pos, seg in enumerate(segments, 1):
        if isinstance(seg, dict):
            start, end, text = float(seg["start"]), float(seg["end"]), str(seg["text"])
        else:
            start = float(getattr(seg, "start"))
            end = float(getattr(seg, "end"))
            text = str(getattr(seg, "display_text", getattr(seg, "text")))
        rows.append({"index": pos, "start": round(start, 3), "end": round(end, 3), "text": text})
    return rows


def merge_cues(
    segments: Sequence[Any],
    first_index: int,
    second_index: int | None = None,
    *,
    max_line_chars: int = 16,
) -> list[dict[str, Any]]:
    """合并相邻两条字幕（1-based 编号），保持时间连续、不丢字、最多两行。"""
    rows = _normalize_edit_segments(segments)
    second_index = first_index + 1 if second_index is None else second_index
    if (first_index < 1 or second_index != first_index + 1 or second_index > len(rows)):
        raise ValueError(f"只能合并相邻且有效的字幕条：{first_index}, {second_index}")
    a = rows[first_index - 1]
    b = rows[second_index - 1]
    a_lines = [ln.strip() for ln in a["text"].splitlines() if ln.strip()]
    b_lines = [ln.strip() for ln in b["text"].splitlines() if ln.strip()]
    a_flat = "".join(a_lines)
    b_flat = "".join(b_lines)
    if len(a_lines) == 1 and len(b_lines) == 1:
        if visible_len(a_flat) + visible_len(b_flat) <= max_line_chars:
            joined = a_flat + b_flat
        else:
            joined = a_flat + "\n" + b_flat
    else:
        joined = a_flat + "\n" + b_flat
    merged = {
        "index": first_index,
        "start": a["start"],
        "end": b["end"],
        "text": joined,
    }
    out = rows[: first_index - 1] + [merged] + rows[second_index:]
    for idx, row in enumerate(out, 1):
        row["index"] = idx
    return out


def split_cue(
    segments: Sequence[Any],
    target_index: int,
    split_pos: int | None = None,
) -> list[dict[str, Any]]:
    """将指定字幕条（1-based 编号）拆成两条，按可见字数比例分配时间，零丢字、无重叠。"""
    rows = _normalize_edit_segments(segments)
    if target_index < 1 or target_index > len(rows):
        raise ValueError(f"字幕条编号超出范围：{target_index}")
    target = rows[target_index - 1]
    text = target["text"].strip()
    if visible_len(text) < 2:
        raise ValueError("字幕条可见字数少于 2 字，无法拆分。")
    start, end = target["start"], target["end"]
    if end - start < 0.02:
        raise ValueError("字幕条时长过短，无法拆分。")

    if split_pos is not None:
        if not isinstance(split_pos, int) or split_pos <= 0 or split_pos >= len(text):
            raise ValueError(f"拆分位置无效：{split_pos}")
        left = text[:split_pos].strip()
        right = text[split_pos:].strip()
    elif "\n" in text:
        part_a, part_b = text.split("\n", 1)
        left, right = part_a.strip(), part_b.strip()
    else:
        mid = len(text) // 2
        best_idx = mid
        best_score = float("inf")
        for idx in range(1, len(text)):
            l_part, r_part = text[:idx].strip(), text[idx:].strip()
            if not l_part or not r_part:
                continue
            dist = abs(idx - mid)
            penalty = float(dist)
            if l_part[-1] in PUNCT_ALL:
                penalty -= 4.0
            if _splits_word(l_part, r_part):
                penalty += 8.0
            if l_part[-1] in BIND_RIGHT or r_part[0] in BIND_LEFT:
                penalty += 5.0
            if r_part[0] in PUNCT_CLOSE:
                penalty += 10.0
            if penalty < best_score:
                best_score = penalty
                best_idx = idx
        left = text[:best_idx].strip()
        right = text[best_idx:].strip()

    if not left or not right:
        raise ValueError("拆分结果包含空字幕条，请调整拆分位置。")

    lw = max(1, visible_len(left))
    rw = max(1, visible_len(right))
    ratio = lw / (lw + rw)
    min_half = min(0.05, (end - start) / 3.0)
    mid_t = round(max(start + min_half, min(end - min_half, start + (end - start) * ratio)), 3)
    first = {"index": target_index, "start": start, "end": mid_t, "text": left}
    second = {"index": target_index + 1, "start": mid_t, "end": end, "text": right}
    out = rows[: target_index - 1] + [first, second] + rows[target_index:]
    for idx, row in enumerate(out, 1):
        row["index"] = idx
    return out


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------


def _load_transcript_json(path: str) -> TranscriptResult:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    chars = [
        CharTimestamp(item["char"], float(item["start"]), float(item["end"]),
                       int(item.get("src_index", -1)))
        for item in data.get("chars", [])
    ]
    text = data.get("text") or data.get("full_text") or "".join(c.char for c in chars)
    duration = float(data.get("duration") or (chars[-1].end if chars else 0.0))
    return TranscriptResult(data.get("video_file", path), text, round(duration, 3), chars)


def _load_cuts_json(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cuts = []
    for item in data if isinstance(data, list) else data.get("cuts", []):
        if isinstance(item, dict):
            cuts.append({"start": float(item["start"]), "end": float(item["end"]),
                         "confirmed": bool(item.get("confirmed", True))})
        else:
            cuts.append({"start": float(item[0]), "end": float(item[1])})
    return cuts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="subtitle_segmentation", description="语义断句 + 术语保护 + 剪辑时间轴")
    sub = parser.add_subparsers(dest="command", required=True)

    gl = sub.add_parser("glossary", help="输出内置术语表 JSON")
    gl.add_argument("--out", default="subtitle_glossary.json")

    seg = sub.add_parser("seg", help="对带字符时间戳的转录做断句，输出 SRT")
    seg.add_argument("--transcript-json", required=True)
    seg.add_argument("--cuts", default=None, help="删除区间 JSON: [[start,end], ...]")
    seg.add_argument("--out", required=True, help="输出 SRT 路径")
    seg.add_argument("--report", default=None, help="输出验收 JSON 路径")
    seg.add_argument("--layout", default=None, help="输出 layout_contract JSON 路径")
    seg.add_argument("--glossary", default=None, help="术语表 JSON；缺省用内置表")
    seg.add_argument("--template", default=None, help="A 的 template_defaults.json 路径")
    seg.add_argument("--orientation", choices=["portrait", "landscape"], default="portrait")
    seg.add_argument("--width", type=int, default=None)
    seg.add_argument("--height", type=int, default=None)

    args = parser.parse_args(argv)
    if args.command == "glossary":
        print(write_default_glossary(args.out))
        return 0

    transcript = _load_transcript_json(args.transcript_json)
    policy = SubtitlePolicy.from_template(
        args.orientation, args.width, args.height, args.template,
    )
    glossary = Glossary.from_json(args.glossary) if args.glossary else Glossary.default()
    plan = build_subtitle_plan(transcript, _load_cuts_json(args.cuts), policy, glossary)
    write_srt(plan, args.out)
    if args.layout:
        write_layout_contract(plan, args.layout)
    if args.report:
        write_report(plan, args.report)
    print(json.dumps({
        "srt": args.out,
        "cues": len(plan.cues),
        "ok": plan.validation.get("ok"),
        "counts": plan.validation.get("counts"),
        "stats": plan.stats,
    }, ensure_ascii=False, indent=2))
    return 0 if plan.validation.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
