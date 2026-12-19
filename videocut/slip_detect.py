"""
口误识别模块

识别口误、语气词、长静音
"""

import re
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from enum import Enum

from rich.console import Console
from rich.table import Table

from .transcribe import TranscriptResult, CharTimestamp

console = Console()


class SlipType(Enum):
    """口误类型"""
    REPEAT = "重复型"      # 如: 拉满新拉满
    REPLACE = "替换型"     # 如: AI就是AI就会
    STUTTER = "卡顿型"     # 如: 听会会
    FILLER = "语气词"      # 如: 嗯、啊
    SILENCE = "静音"       # 长静音 >= 1s


@dataclass
class DeleteTask:
    """删除任务"""
    slip_type: SlipType
    start: float          # 开始时间（秒）
    end: float            # 结束时间（秒）
    text: str             # 要删除的文本
    context: str          # 上下文
    keep_text: str = ""   # 保留的文本（口误时）
    confirmed: bool = True  # 是否确认删除

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 2)

    def to_markdown(self, index: int) -> str:
        """生成 Markdown 格式"""
        checkbox = "[x]" if self.confirmed else "[ ]"
        if self.slip_type == SlipType.SILENCE:
            return f"- {checkbox} {index}. `({self.start:.2f}-{self.end:.2f})` 静音 {self.duration:.1f}s"
        elif self.slip_type == SlipType.FILLER:
            return f"- {checkbox} {index}. `({self.start:.2f}-{self.end:.2f})` 删\"{self.text}\" 上下文: {self.context}"
        else:
            return f"- {checkbox} {index}. `({self.start:.2f}-{self.end:.2f})` 删\"{self.text}\" → 保留\"{self.keep_text}\""


@dataclass
class SlipDetectResult:
    """口误识别结果"""
    slips: List[DeleteTask] = field(default_factory=list)      # 口误
    fillers: List[DeleteTask] = field(default_factory=list)    # 语气词
    silences: List[DeleteTask] = field(default_factory=list)   # 静音

    @property
    def all_tasks(self) -> List[DeleteTask]:
        """所有删除任务"""
        return self.slips + self.fillers + self.silences

    @property
    def confirmed_tasks(self) -> List[DeleteTask]:
        """已确认的删除任务"""
        return [t for t in self.all_tasks if t.confirmed]

    def to_markdown(self) -> str:
        """生成 Markdown 格式的审查稿"""
        lines = ["# 删除任务清单\n"]

        if self.slips:
            lines.append(f"**口误（{len(self.slips)}处）**：")
            for i, task in enumerate(self.slips, 1):
                lines.append(task.to_markdown(i))
            lines.append("")

        if self.fillers:
            lines.append(f"**语气词（{len(self.fillers)}处）**：")
            for i, task in enumerate(self.fillers, 1):
                lines.append(task.to_markdown(i))
            lines.append("")

        if self.silences:
            lines.append(f"**静音（{len(self.silences)}处）**：")
            for i, task in enumerate(self.silences, 1):
                lines.append(task.to_markdown(i))

        return "\n".join(lines)

    def print_summary(self):
        """打印摘要"""
        table = Table(title="识别结果", show_header=True)
        table.add_column("类型", style="cyan")
        table.add_column("数量", justify="right")

        table.add_row("口误", str(len(self.slips)))
        table.add_row("语气词", str(len(self.fillers)))
        table.add_row("静音", str(len(self.silences)))
        table.add_row("总计", str(len(self.all_tasks)), style="bold")

        console.print(table)


# 语气词列表
FILLER_WORDS = ['嗯', '啊', '哎', '诶', '呃', '额', '唉', '哦', '噢', '呀', '欸', '嗯嗯']
_FILLER_CHARS = frozenset("".join(FILLER_WORDS))


def _inside_lexical_word(chars, start, stop, *, tokens=None):
    """True when a candidate filler is only a character inside a real word.

    jieba alone classifies 额 as a possible word, so a bare check of the
    character list would offer to hide 额 in 额度 or 呃 in 呃逆.  The lexical
    token must be longer than the filler span and contain non-filler characters.
    """
    if not tokens:
        return False
    text = "".join(c.char for c in chars)
    spot = text[start:stop]
    for piece, left, right in tokens:
        if left >= stop or right <= start:
            continue
        word = text[left:right]
        if (len(word) > len(spot)
                and all("\u3400" <= ch <= "\u9fff" for ch in word)
                and not all(ch in _FILLER_CHARS for ch in word)):
            return True
    return False

# 合法叠词白名单（不应被识别为卡顿）
# 包含常见的 AABB 型、AA 型词汇
VALID_REPEATED_WORDS = {
    # 称谓类
    '谢谢', '哥哥', '姐姐', '弟弟', '妹妹', '爸爸', '妈妈', '爷爷', '奶奶',
    '叔叔', '阿姨', '姑姑', '舅舅', '婆婆', '公公', '娃娃', '宝宝', '乖乖',
    # 动作类
    '看看', '试试', '想想', '说说', '听听', '走走', '逛逛', '聊聊', '问问',
    '等等', '停停', '动动', '摸摸', '碰碰', '拍拍', '摇摇', '晃晃', '转转',
    # 状态类
    '常常', '往往', '刚刚', '偷偷', '悄悄', '慢慢', '渐渐', '静静', '轻轻',
    '深深', '淡淡', '暖暖', '冷冷', '甜甜', '酸酸', '苦苦', '辣辣',
    # 名词类
    '星星', '点点', '滴滴', '粒粒', '条条', '朵朵', '片片', '层层', '处处',
    # 其他常用
    '哈哈', '呵呵', '嘻嘻', '嘿嘿', '拜拜', '晚晚', '天天', '年年', '岁岁',
}


def detect_fillers(transcript: TranscriptResult) -> List[DeleteTask]:
    """
    检测语气词

    删除边界：从前一个字的 end 到后一个字的 start
    """
    tasks = []
    chars = transcript.chars

    for i, char in enumerate(chars):
        if char.char in FILLER_WORDS:
            # 获取上下文
            prev_char = chars[i - 1] if i > 0 else None
            next_char = chars[i + 1] if i < len(chars) - 1 else None

            # 计算删除边界
            start = prev_char.end if prev_char else char.start
            end = next_char.start if next_char else char.end

            # 上下文显示
            prev_text = prev_char.char if prev_char else ""
            next_text = next_char.char if next_char else ""
            context = f"{prev_text}【{char.char}】{next_text}"

            tasks.append(DeleteTask(
                slip_type=SlipType.FILLER,
                start=start,
                end=end,
                text=char.char,
                context=context
            ))

    return tasks


def detect_silences(transcript: TranscriptResult, threshold: float = 1.0) -> List[DeleteTask]:
    """
    检测长静音

    Args:
        transcript: 转录结果
        threshold: 静音阈值（秒），默认 1.0

    Returns:
        静音删除任务列表
    """
    tasks = []
    chars = transcript.chars

    # 检测开头静音
    if chars and chars[0].start > threshold:
        tasks.append(DeleteTask(
            slip_type=SlipType.SILENCE,
            start=0,
            end=chars[0].start,
            text="",
            context="开头静音"
        ))

    # 检测句间静音
    for i in range(len(chars) - 1):
        gap = chars[i + 1].start - chars[i].end
        if gap >= threshold:
            tasks.append(DeleteTask(
                slip_type=SlipType.SILENCE,
                start=chars[i].end,
                end=chars[i + 1].start,
                text="",
                context=f"{chars[i].char}...{chars[i+1].char}"
            ))

    return tasks


def detect_slips_simple(transcript: TranscriptResult) -> List[DeleteTask]:
    """
    简单口误检测

    基于文本重复模式检测，适合快速处理

    TODO: 后续可以用 LLM 做更智能的检测
    """
    tasks = []
    text = transcript.full_text
    chars = transcript.chars

    # 检测连续重复字（卡顿型）
    # 如: "听会会" -> 删第一个"会"
    # 但跳过合法叠词如"谢谢"、"看看"
    i = 0
    while i < len(text) - 1:
        if text[i] == text[i + 1]:
            # 找到重复
            j = i + 1
            while j < len(text) and text[j] == text[i]:
                j += 1

            repeat_count = j - i
            repeated_text = text[i:j]

            # 检查是否为合法叠词（仅两个相同字符的情况）
            if repeat_count == 2 and repeated_text in VALID_REPEATED_WORDS:
                # 是合法叠词，跳过
                i = j
                continue

            # 只保留最后一个（对于真正的卡顿）
            if repeat_count >= 2:
                tasks.append(DeleteTask(
                    slip_type=SlipType.STUTTER,
                    start=chars[i].start,
                    end=chars[j - 2].end,
                    text=text[i:j-1],
                    context=text[max(0, i-2):min(len(text), j+2)],
                    keep_text=text[j-1]
                ))
            i = j
        else:
            i += 1

    # 检测短语重复（重复型）
    # 简单实现：检测 2-4 字的重复
    for length in range(2, 5):
        i = 0
        while i < len(text) - length * 2:
            phrase = text[i:i + length]
            next_phrase = text[i + length:i + length * 2]

            if phrase == next_phrase:
                # 找到重复，删第一个
                start_idx = i
                end_idx = i + length

                tasks.append(DeleteTask(
                    slip_type=SlipType.REPEAT,
                    start=chars[start_idx].start,
                    end=chars[end_idx - 1].end,
                    text=phrase,
                    context=text[max(0, i-2):min(len(text), i+length*2+2)],
                    keep_text=phrase
                ))

                i += length * 2  # 跳过重复部分
            else:
                i += 1

    return tasks


def detect_all(transcript: TranscriptResult) -> SlipDetectResult:
    """
    执行完整的口误识别

    Returns:
        SlipDetectResult 包含所有检测结果
    """
    console.print("⏳ 正在识别口误...")

    # 检测各类问题
    slips = detect_slips_simple(transcript)
    console.print(f"  口误: {len(slips)}处")

    fillers = detect_fillers(transcript)
    console.print(f"  语气词: {len(fillers)}处")

    silences = detect_silences(transcript)
    console.print(f"  静音: {len(silences)}处")

    result = SlipDetectResult(
        slips=slips,
        fillers=fillers,
        silences=silences
    )

    console.print(f"[green]✓ 识别完成，共 {len(result.all_tasks)} 处需要处理[/green]")

    return result


_NAGE_BLOCK_NEXT = frozenset("时候人事东西地方问题样子意思年代方面")

# AABB reduplications that jieba may return as one token.  Their two AA parts
# are legitimate wording, not a stutter.  The set is intentionally explicit so
# a real rapid "谢谢谢谢" cannot hide behind a generic double-character rule.
_LEGAL_AABB = frozenset({
    "真真切切", "方方面面", "时时刻刻", "分分秒秒", "日日夜夜", "岁岁年年",
    "年年岁岁", "生生世世", "反反复复", "来来回回", "进进出出", "上上下下",
    "前前后后", "左左右右", "是是非非", "风风雨雨", "山山水水", "多多少少",
    "大大小小", "老老少少", "男男女女", "朝朝暮暮", "恩恩爱爱", "和和美美",
    "平平安安", "健健康康", "快快乐乐", "高高兴兴", "开开心心", "干干净净",
    "清清楚楚", "明明白白", "实实在在", "老老实实", "踏踏实实", "认认真真",
    "仔仔细细", "端端正正", "整整齐齐", "简简单单", "轻轻松松", "随随便便",
    "大大方方", "偷偷摸摸", "吞吞吐吐", "结结巴巴", "断断续续", "陆陆续续",
    "密密麻麻", "零零散散", "星星点点", "勉勉强强", "马马虎虎", "跌跌撞撞",
    "摇摇晃晃", "匆匆忙忙", "慌慌张张", "郁郁葱葱", "层层叠叠",
})


def _jieba_tokens(text):
    """Return tokens with their exact offsets, suppressing jieba's console banner."""
    try:
        import jieba
        import jieba.posseg
        jieba.setLogLevel(60)
        pieces = list(jieba.posseg.cut(text))
    except Exception:
        return []
    tokens, position = [], 0
    for piece in pieces:
        word = str(piece.word)
        stop = position + len(word)
        tokens.append((piece, position, stop))
        position = stop
    return tokens


def _rule_text(chars, text, start, end, kind, reason):
    if not chars or start >= end or end > len(chars):
        return None
    return dict(
        kind=kind, text=text[start:end], char_from=start, char_to=end,
        start=round(float(chars[start].start), 3),
        end=round(float(chars[end - 1].end), 3), reason=reason,
    )


def protected_repetition_rules(chars, *, text=None):
    """Return reusable legal-repetition protection spans for a transcript.

    Covers (1) dictionary reduplications and AABB idioms, (2) repeated
    characters that straddle two real words ("宣传部|部长"), and (3) stretched
    or separated same-character runs where deleting one syllable would clip
    real speech.  A genuine short stutter is deliberately not protected.
    """
    from .text_review import _NORMAL_REDUPLICATIONS
    from .speech_tools import elongation_runs

    chars = list(chars or [])
    if not chars:
        return []
    text = "".join(c.char for c in chars) if text is None else str(text)
    if len(text) != len(chars):
        return []
    legal = set(_NORMAL_REDUPLICATIONS) | set(VALID_REPEATED_WORDS) | set(_LEGAL_AABB)
    rules = []
    tokens = _jieba_tokens(text)
    previous = None
    for piece, start, stop in tokens:
        word = text[start:stop]
        tag = str(getattr(piece, "flag", ""))
        if word.strip() and word in legal:
            rule = _rule_text(chars, text, start, stop, "legal_reduplication",
                              "固定叠词/成语，原声原字保留")
            if rule:
                rules.append(rule)
        elif (len(word) >= 2 and len(set(word)) == 1 and tag in {
                "n", "v", "a", "ad", "d", "i", "l", "nz", "nr", "ns"}):
            rule = _rule_text(chars, text, start, stop, "legal_reduplication",
                              "词典叠词，原声原字保留")
            if rule:
                rules.append(rule)
        elif (len(word) == 4 and word[0] == word[1] and word[2] == word[3]
              and tag in {"a", "ad", "d", "i", "l", "v"}):
            rule = _rule_text(chars, text, start, stop, "legal_reduplication",
                              "AABB 叠词，原声原字保留")
            if rule:
                rules.append(rule)
        if (previous and word.strip() and previous[0] and
                len(previous[0]) >= 2 and len(word) >= 2 and
                previous[0][-1] == word[0] and previous[0] != word and
                previous[2] == start):
            # The same character is the end of the previous word and the start
            # of this word: 宣传部 + 部长.  Keep both characters.
            rule = _rule_text(chars, text, start - 1, start + 1, "word_boundary",
                              f"跨词边界重字：{previous[0]}|{word}")
            if rule:
                rules.append(rule)
        if word.strip() and not re.fullmatch(r"[\s，。！？；：、,.!?;:（）()《》【】]+", word):
            previous = (word, start, stop)
    for run in elongation_runs(chars):
        if run["kind"] not in {"likely_elongation", "possible_elongation", "separated_repeat"}:
            continue
        reason = {
            "likely_elongation": "同字无停顿、覆盖一次拖长发音；不作为删除建议",
            "possible_elongation": "拖音证据不足，保留原文并提示校对",
            "separated_repeat": "两次真实发音之间有停顿，保留两声",
        }[run["kind"]]
        rules.append(dict(
            kind=run["kind"], text=run["text"], char_from=run["char_from"],
            char_to=run["char_to"], start=run["start"], end=run["end"], reason=reason,
        ))
    # Remove duplicate spans while retaining the strongest/most specific entry.
    deduped, seen = [], set()
    priority = {"separated_repeat": 0, "word_boundary": 1, "legal_reduplication": 2,
                "likely_elongation": 3, "possible_elongation": 4}
    for rule in sorted(rules, key=lambda item: (item["char_from"], item["char_to"],
                                                priority.get(item["kind"], 9))):
        key = (rule["char_from"], rule["char_to"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(rule)
    return deduped


def filter_protected_suggestions(suggestions, chars):
    """Drop any B/API suggestion that overlaps a protected repetition span."""
    rules = protected_repetition_rules(chars)
    accepted, rejected = [], []
    for row in suggestions:
        try:
            start, end = float(row.get("start", 0.0)), float(row.get("end", 0.0))
        except (TypeError, ValueError):
            accepted.append(row)
            continue
        hits = [rule for rule in rules if start < float(rule["end"]) and end > float(rule["start"])]
        if hits:
            copy = dict(row)
            copy["protected_by"] = [{key: hit[key] for key in
                                     ("kind", "text", "start", "end", "reason")}
                                    for hit in hits]
            rejected.append(copy)
        else:
            accepted.append(row)
    return accepted, rejected


def filler_candidates(chars, *, duration: float | None = None):
    """Mark filler occurrences that can be hidden from subtitles.

    Hiding is text-only.  This function never changes audio timing or deletes
    source transcript characters.  "嗯" at the start of a reply after a pause
    is marked answer-like and is not hidden by default; callers can still
    expose an explicit per-item restore/override control.
    """
    chars = list(chars or [])
    duration = float(duration if duration is not None else
                     (chars[-1].end if chars else 0.0))
    fillers = sorted(set(FILLER_WORDS), key=len, reverse=True)
    tokens = _jieba_tokens("".join(c.char for c in chars))
    result, i = [], 0
    while i < len(chars):
        hit = None
        for word in fillers:
            if "".join(c.char for c in chars[i:i + len(word)]) == word:
                if not _inside_lexical_word(chars, i, i + len(word), tokens=tokens):
                    hit = (word, i, i + len(word))
                break
        if not hit:
            i += 1
            continue
        word, start, stop = hit
        before = chars[start - 1] if start else None
        after = chars[stop] if stop < len(chars) else None
        gap_before = chars[start].start if before is None else max(0.0, chars[start].start - before.end)
        gap_after = (duration - chars[stop - 1].end) if after is None else max(0.0, after.start - chars[stop - 1].end)
        isolated = gap_before >= 0.15 and gap_after >= 0.15
        answer_like = bool(
            word == "嗯" and gap_before >= 0.28 and gap_after >= 0.20
        )
        if word in {"呃", "额"}:
            default_hidden = True
        elif word == "嗯":
            default_hidden = not answer_like
        else:
            default_hidden = isolated and word in {"啊", "哦", "哎", "诶", "唉"}
        context = (("".join(c.char for c in chars[max(0, start - 3):start]))
                   + f"【{word}】" +
                   ("".join(c.char for c in chars[stop:stop + 3])))
        duration_s = round(float(chars[stop - 1].end) - float(chars[start].start), 3)
        result.append(dict(
            id=len(result) + 1, text=word, char_from=start, char_to=stop,
            start=round(float(chars[start].start), 3),
            end=round(float(chars[stop - 1].end), 3),
            context=context, hideable=True, default_hidden=bool(default_hidden),
            answer_like=answer_like, isolated=isolated,
            duration=duration_s, elongated=bool(duration_s >= 0.38),
            pause_before=round(gap_before, 3), pause_after=round(gap_after, 3),
            needs_review=bool(answer_like or word in {"啊", "哦", "哎", "诶", "唉"}),
            reason=("答复用「嗯」，默认保留；可逐条恢复/隐藏" if answer_like
                    else "语气词；隐藏只影响字幕，不影响原声和时长"),
        ))
        i = stop
    return result


def detect_local_suggestions(
    transcript: TranscriptResult,
    media: Optional[dict] = None,
    *,
    padding: float = 0.06,
    filler_gap: float = 0.15,
    silence_threshold: float = 1.8,
    silence_padding: float = 0.25,
) -> List[dict]:
    """C Phase 2 保守本地口误/语气词/长停顿候选建议器（零 API）。

    只生成供人工试听和勾选的建议列表（格式与进阶版一致），绝不静默删词：
    1. 连续卡顿重复（如「就是就是」「不不」「就会就会就会」）：仅建议删前面重复部分，
       保留最后一次流畅发音；复用 text_review._NORMAL_REDUPLICATIONS 排除正常叠词。
    2. 语气填充词：孤立短语气词、长拖音和连续「呃/额」都可成为候选；重叠在
       真实词语内的字（额度/呃逆）不检出。逐条给出理由，交试听后勾选。
    2b. 重说夹语气词（如「分成了呃呃分成了」）：建议只删第一遍，保留后一次；
       两侧真实文本、时间轴和原始转写都不被静默修改。
    3. 长停顿：若传入真实媒体路径，复用音频能量门限 verified_silences 包装为同类建议。
    """
    from .text_review import _NORMAL_REDUPLICATIONS

    chars = list(transcript.chars or [])
    duration = float(transcript.duration or 0.0)
    if not chars or duration <= 0:
        return []

    normal_dups = _NORMAL_REDUPLICATIONS | VALID_REPEATED_WORDS
    candidates: List[dict] = []
    filler_rows = filler_candidates(chars, duration=duration)
    filler_positions = {
        position for row in filler_rows
        for position in range(row["char_from"], row["char_to"])
    }

    def _safe_span(start_idx: int, end_idx: int) -> Optional[tuple[float, float]]:
        raw_s = float(chars[start_idx].start)
        raw_e = float(chars[end_idx].end)
        if raw_e <= raw_s:
            return None
        # Keep a small safety buffer away from neighboring kept characters.
        prev_end = float(chars[start_idx - 1].end) if start_idx > 0 else 0.0
        next_start = float(chars[end_idx + 1].start) if end_idx + 1 < len(chars) else duration
        pad_l = min(padding, max(0.0, (raw_s - prev_end) / 2.0))
        pad_r = min(padding, max(0.0, (next_start - raw_e) / 2.0))
        s = max(prev_end, round(raw_s - pad_l, 3))
        e = min(next_start, round(raw_e + pad_r, 3))
        if e - s < 0.04:
            s, e = round(raw_s, 3), round(raw_e, 3)
        if e <= s:
            return None
        return max(0.0, s), min(duration, e)

    # 1. 连续卡顿重复（1–4 字单元），按最大单元优先匹配，仅删前面重复部分保留最后一遍
    n = len(chars)
    used = [False] * n
    i = 0
    while i < n:
        if used[i] or not ("\u3400" <= chars[i].char <= "\u9fff"):
            i += 1
            continue
        matched = False
        for unit_len in (4, 3, 2, 1):
            if i + unit_len * 2 > n:
                continue
            unit = "".join(chars[k].char for k in range(i, i + unit_len))
            if not all("\u3400" <= ch <= "\u9fff" for ch in unit):
                continue
            if all(ch in _FILLER_CHARS for ch in unit):
                # Consecutive 呃/嗯 are separate fillers, not a stutter to
                # collapse into one suggestion.  They are emitted per
                # occurrence below so each can be auditioned and chosen.
                continue
            count = 1
            while i + (count + 1) * unit_len <= n:
                nxt = "".join(chars[k].char for k in range(i + count * unit_len, i + (count + 1) * unit_len))
                if nxt != unit:
                    break
                count += 1
            if count < 2:
                continue
            full_rep = unit * count
            if count == 2 and full_rep in normal_dups:
                if unit_len == 1:
                    i += 2
                    matched = True
                    break
                continue
            del_end_idx = i + (count - 1) * unit_len - 1
            span = _safe_span(i, del_end_idx)
            if span:
                del_text = unit * (count - 1)
                candidates.append({
                    "start": span[0],
                    "end": span[1],
                    "text": del_text,
                    "kind": "重复卡顿",
                    "reason": f"连续重复「{full_rep}」，建议删去前 {count - 1} 次、保留最后一遍",
                })
                for k in range(i, i + count * unit_len):
                    used[k] = True
            i += count * unit_len
            matched = True
            break
        if not matched:
            i += 1

    # 2. 语气词：长拖音、连续 呃/额 也可以作为可试听删除的候选。
    #    filler_candidates already removed characters inside real words
    #    (额度/呃逆).  Here we add the confidence/reason layer for local review.
    for row_idx, row in enumerate(filler_rows):
        s_idx, e_idx = row["char_from"], row["char_to"] - 1
        if any(used[k] for k in range(s_idx, e_idx + 1)):
            continue
        word = row["text"]
        isolated = (
            row.get("pause_before", 0.0) >= filler_gap
            and row.get("pause_after", 0.0) >= filler_gap
        )
        elongated = bool(row.get("elongated"))
        previous = filler_rows[row_idx - 1] if row_idx else None
        following = filler_rows[row_idx + 1] if row_idx + 1 < len(filler_rows) else None
        near_filler = bool(
            (previous and row["start"] - previous["end"] <= 0.18)
            or (following and following["start"] - row["end"] <= 0.18)
        )
        if word in {"呃", "额"}:
            # The single-character filled pauses are useful even when the
            # decoder did not leave a textbook silent gap around them.  This
            # is the C-1 case: long 呃—— separated by only a short comma.
            allow = True
        elif word == "那个":
            blocked = (row["char_to"] < n
                       and chars[row["char_to"]].char in _NAGE_BLOCK_NEXT)
            allow = not blocked and (isolated or elongated or near_filler)
        elif word in {"嗯", "嗯嗯"}:
            allow = isolated or elongated or near_filler
        else:
            allow = isolated or elongated
        if not allow:
            continue
        span = _safe_span(s_idx, e_idx)
        if not span:
            continue
        if word in {"呃", "额"} and near_filler:
            reason = f"连续语气词「{word}」；建议试听后删除"
            confidence = "medium"
        elif word in {"呃", "额"} and elongated:
            reason = f"拖长的语气词「{word}」；建议试听后删除"
            confidence = "high"
        elif isolated:
            reason = f"前后停顿明显的孤立语气词「{word}」"
            confidence = "high"
        elif elongated:
            reason = f"拖长的语气词「{word}」；建议试听后删除"
            confidence = "medium"
        else:
            reason = f"语气词「{word}」；需试听确认"
            confidence = "low"
        if word == "嗯" and row.get("answer_like"):
            reason += "；可能是回答，默认保留"
            confidence = "low"
        candidates.append({
            "start": span[0],
            "end": span[1],
            "text": word,
            "kind": "语气词",
            "reason": reason,
            "confidence": confidence,
            "requires_review": True,
        })

    # 2b. 重说可能被语气词隔开：「分成了 呃—— 呃—— 分成了」。
    # The old detector only compared adjacent character runs, so the fillers
    # broke the match.  Bridge only punctuation/filler characters and require
    # a filler in the bridge; a plain "分成了分成了" is handled in step 1.
    interrupt_punctuation = set(
        "，。！？；：、,.!?;:…—–-()（）《》【】「」『』“”‘’\"' \t\r\n")
    retell_used: set[int] = set()

    def _bridge_is_interruption(index: int) -> bool:
        return (index in filler_positions
                or chars[index].char in interrupt_punctuation
                or chars[index].char.isspace())

    for i in range(n):
        if used[i] or i in retell_used or i in filler_positions:
            continue
        if not ("\u3400" <= chars[i].char <= "\u9fff"):
            continue
        longest = min(8, n - i)
        for unit_len in range(longest, 1, -1):
            unit = "".join(chars[k].char for k in range(i, i + unit_len))
            if not all("\u3400" <= ch <= "\u9fff" for ch in unit):
                continue
            if any(k in filler_positions or used[k]
                   for k in range(i, i + unit_len)):
                continue
            j = i + unit_len
            bridge_start = j
            while j < n and _bridge_is_interruption(j):
                j += 1
            if j == bridge_start or j + unit_len > n:
                continue
            if not any(k in filler_positions for k in range(bridge_start, j)):
                continue
            if j - bridge_start > 20:
                continue
            if "".join(chars[k].char for k in range(j, j + unit_len)) != unit:
                continue
            if any(k in retell_used or used[k] for k in range(j, j + unit_len)):
                continue
            first_end = float(chars[i + unit_len - 1].end)
            second_start = float(chars[j].start)
            if second_start - first_end > 3.0:
                continue
            span = _safe_span(i, i + unit_len - 1)
            if span:
                candidates.append({
                    "start": span[0],
                    "end": span[1],
                    "text": unit,
                    "kind": "重说",
                    "reason": ("中间夹有语气词后重说；保留后一次，建议只删第一遍"
                               f"「{unit}」"),
                    "confidence": "high",
                    "requires_review": True,
                })
                retell_used.update(range(i, j + unit_len))
            break

    # 3. 音频能量复核的长停顿（仅当真实媒体可读时附加）
    from pathlib import Path
    media_path = (media or {}).get("path") if isinstance(media, dict) else None
    if media_path and Path(media_path).is_file():
        try:
            from .media import verified_silences
            for s, e in verified_silences(media_path, duration,
                                          threshold=silence_threshold, padding=silence_padding):
                if not any(c.start < e and c.end > s for c in chars):
                    candidates.append({
                        "start": round(s, 3),
                        "end": round(e, 3),
                        "text": f"[停顿 {e - s:.1f}s]",
                        "kind": "长停顿",
                        "reason": f"经音频检测的连续低音量停顿（{e - s:.1f} 秒）",
                    })
        except Exception:
            pass

    # 按时间排序并合并重叠区间，统一编号 1..N
    candidates.sort(key=lambda item: (item["start"], item["end"]))
    merged: List[dict] = []
    for item in candidates:
        if merged and item["start"] < merged[-1]["end"]:
            prev = merged[-1]
            prev["end"] = max(prev["end"], item["end"])
            if item["text"] and item["text"] not in prev["text"]:
                prev["text"] = f"{prev['text']} / {item['text']}"
        else:
            merged.append(dict(item))
    # 08 的合法重复/跨词重字/拖音保护必须在本地建议出口再过一次。
    # Advanced/API suggestions are filtered again after merging in pipeline.
    merged, _ = filter_protected_suggestions(merged, chars)
    for idx, item in enumerate(merged, 1):
        item["id"] = idx
    return merged


def _audio_rms(video, *, sample_rate=8000, frame_seconds=0.05):
    """Small offline energy profile for 04 handoff; returns None if unavailable."""
    try:
        import numpy as np
        import subprocess
        from .media import run_process, tool
        result = subprocess.run([
            tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", str(video),
            "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "pipe:1",
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, check=True)
        samples = np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        width = max(1, int(sample_rate * frame_seconds))
        count = len(samples) // width
        if count <= 0:
            return None
        frames = samples[:count * width].reshape(count, width)
        rms = np.sqrt((frames * frames).mean(axis=1))
        return rms, frame_seconds, sample_rate
    except Exception:
        return None


def speech_protection_report(transcript, suggestions=(), *, media_path=None,
                             analyze_audio=True):
    """Intervals B/04 should not treat as removable speech.

    Covers legal/stretched repetitions, the previous character's tail, the next
    character's onset, a kept duplicate after a stutter, and (when audio is
    available) relatively quiet but audible speech.  Intervals are on the
    transcript/source timeline supplied by the caller.
    """
    chars = list(getattr(transcript, "chars", []) or [])
    rules = protected_repetition_rules(chars)
    previous_tail, next_character, adjacent_keep = [], [], []
    for row in suggestions or ():
        try:
            start, end = float(row.get("start", 0.0)), float(row.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        before = [char for char in chars if char.end <= start + 0.002]
        after = [char for char in chars if char.start >= end - 0.002]
        if before:
            char = before[-1]
            previous_tail.append(dict(start=round(float(char.start), 3),
                                      end=round(min(start, float(char.end)), 3),
                                      text=char.char, reason="待删范围前一字及其拖尾保护"))
        if after:
            char = after[0]
            next_character.append(dict(start=round(max(end, float(char.start) - 0.04), 3),
                                       end=round(float(char.end) + 0.04, 3),
                                       text=char.char, reason="待删范围下一字起音保护"))
            deleted_text = str(row.get("text", "")).strip()
            if deleted_text and len(deleted_text) <= 8:
                kept = []
                cursor = after[0].start
                for char in chars:
                    if char.end <= start or char.start < end - 0.01:
                        continue
                    kept.append(char)
                    if len(kept) >= len(deleted_text):
                        break
                if len(kept) == len(deleted_text) and "".join(c.char for c in kept) == deleted_text:
                    adjacent_keep.append(dict(start=round(float(kept[0].start), 3),
                                              end=round(float(kept[-1].end), 3),
                                              text=deleted_text,
                                              reason="重复词只删旧起句，后一次完整保留"))
    quiet = []
    audio_info = dict(available=False, reason="未提供媒体或音频解码不可用")
    if analyze_audio and media_path:
        profile = _audio_rms(media_path)
        if profile is not None:
            rms, frame_seconds, _sample_rate = profile
            char_levels = []
            for char in chars:
                first = max(0, int(float(char.start) / frame_seconds))
                last = min(len(rms), max(first + 1, int(float(char.end) / frame_seconds + 0.999)))
                level = float(rms[first:last].mean()) if last > first else 0.0
                char_levels.append(level)
            audible = sorted(level for level in char_levels if level > 0.004)
            if audible:
                reference = audible[len(audible) // 2]
                for char, level in zip(chars, char_levels):
                    if 0.0025 <= level <= reference * 0.45:
                        quiet.append(dict(start=round(float(char.start), 3),
                                          end=round(float(char.end), 3), text=char.char,
                                          level=round(level, 5),
                                          reason="低声但可听语音，删除前请交 04 试听"))
            audio_info = dict(available=True, reason="", reference_level=round(reference, 5)
                              if audible else None)
    trailing = [dict(start=rule["start"], end=rule["end"], text=rule["text"],
                     kind=rule["kind"], reason=rule["reason"]) for rule in rules
                if rule["kind"] in {"likely_elongation", "possible_elongation",
                                    "separated_repeat"}]
    return dict(
        schema_version=1, owner="C", timeline="source",
        repetition_rules=rules, previous_tail=previous_tail,
        next_character=next_character, adjacent_keep=adjacent_keep,
        trailing_elongation=trailing, quiet_speech=quiet, audio_analysis=audio_info,
        note="保护区间只供 B/04 合并建议和删音频时参考；C 不删除音视频。",
    )


if __name__ == "__main__":
    # 测试
    from .transcribe import TranscriptResult

    # 模拟数据
    test_chars = [
        CharTimestamp("你", 1.0, 1.2),
        CharTimestamp("好", 1.2, 1.4),
        CharTimestamp("嗯", 2.0, 2.2),  # 语气词
        CharTimestamp("我", 2.5, 2.7),
        CharTimestamp("是", 2.7, 2.9),
        CharTimestamp("是", 2.9, 3.1),  # 卡顿
        CharTimestamp("测", 3.1, 3.3),
        CharTimestamp("试", 3.3, 3.5),
    ]

    test_result = TranscriptResult(
        video_file="test.mp4",
        full_text="你好嗯我是是测试",
        duration=10.0,
        chars=test_chars
    )

    result = detect_all(test_result)
    print("\n" + result.to_markdown())
