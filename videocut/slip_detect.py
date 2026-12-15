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


_ISOLATED_FILLERS = ("那个", "呃", "嗯", "啊")
_NAGE_BLOCK_NEXT = frozenset("时候人事东西地方问题样子意思年代方面")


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
    2. 孤立语气填充词（呃/嗯/啊/那个）：仅当两侧存在停顿间隙（>= filler_gap）且非词中字时出建议。
    3. 长停顿：若传入真实媒体路径，复用音频能量门限 verified_silences 包装为同类建议。
    """
    from .text_review import _NORMAL_REDUPLICATIONS

    chars = list(transcript.chars or [])
    duration = float(transcript.duration or 0.0)
    if not chars or duration <= 0:
        return []

    normal_dups = _NORMAL_REDUPLICATIONS | VALID_REPEATED_WORDS
    candidates: List[dict] = []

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

    # 2. 孤立语气填充词（两侧停顿 >= filler_gap，避免剪断连读）
    i = 0
    while i < n:
        if used[i]:
            i += 1
            continue
        hit = None
        for filler in _ISOLATED_FILLERS:
            flen = len(filler)
            if i + flen > n or any(used[k] for k in range(i, i + flen)):
                continue
            if "".join(chars[k].char for k in range(i, i + flen)) != filler:
                continue
            if filler == "那个" and i + flen < n and chars[i + flen].char in _NAGE_BLOCK_NEXT:
                continue
            gap_before = chars[i].start if i == 0 else (chars[i].start - chars[i - 1].end)
            gap_after = (duration - chars[i + flen - 1].end) if (i + flen == n) else (chars[i + flen].start - chars[i + flen - 1].end)
            if gap_before >= filler_gap and gap_after >= filler_gap:
                hit = (filler, i, i + flen - 1)
                break
        if hit:
            filler, s_idx, e_idx = hit
            span = _safe_span(s_idx, e_idx)
            if span:
                candidates.append({
                    "start": span[0],
                    "end": span[1],
                    "text": filler,
                    "kind": "语气词",
                    "reason": f"前后停顿明显的孤立语气词「{filler}」",
                })
            i = e_idx + 1
        else:
            i += 1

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
    for idx, item in enumerate(merged, 1):
        item["id"] = idx
    return merged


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
