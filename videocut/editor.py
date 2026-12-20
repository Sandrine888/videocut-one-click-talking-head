"""
视频剪辑模块

根据删除任务、变速和转场执行 FFmpeg 剪辑，并提供原片时间到成片时间的统一映射。
预览、字幕、配乐、卡片和章节都复用这里的映射，避免各自重算。
"""

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence, Tuple

from rich.console import Console

from .slip_detect import DeleteTask

console = Console()

SPEED_CHOICES = (0.5, 1.0, 1.5, 2.0)
TRANSITION_KINDS = ("hard", "xfade")
DEFAULT_TRANSITION_MS = 200
TRANSITION_MS_RANGE = (120, 250)
DEFAULT_AUDIO_FADE_MS = 15
_MIN_RANGE = 0.001


@dataclass
class KeepSegment:
    """保留片段"""
    start: float
    end: float

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)


@dataclass
class SegmentPlan:
    """保留片段在成片时间轴上的排布：源区间、倍速，以及与上一段的衔接。"""
    start: float
    end: float
    speed: float = 1.0
    cut_before: bool = False
    transition: str = "hard"
    transition_ms: int = 0
    out_start: float = 0.0
    out_end: float = 0.0

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)

    @property
    def output_duration(self) -> float:
        return round((self.end - self.start) / self.speed, 3)


def _finite(value, name):
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"{name}必须是有效数字。")
    return value


def _task_bounds(task):
    if isinstance(task, dict):
        return (float(task.get("start", 0.0)), float(task.get("end", 0.0)),
                bool(task.get("confirmed", True)))
    return (float(task.start), float(task.end), bool(getattr(task, "confirmed", True)))


def normalize_deletions(tasks, duration) -> List[Tuple[float, float]]:
    """把删除任务收敛成夹在片长内、互不重叠的区间。"""
    ranges = []
    for task in tasks or ():
        start, end, confirmed = _task_bounds(task)
        if not confirmed:
            continue
        start = max(0.0, min(_finite(start, "删除起点"), duration))
        end = max(0.0, min(_finite(end, "删除终点"), duration))
        if end - start > _MIN_RANGE:
            ranges.append((start, end))
    ranges.sort()
    merged: List[Tuple[float, float]] = []
    for start, end in ranges:
        if merged and start <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def calculate_keep_segments(
    tasks: List[DeleteTask],
    video_duration: float
) -> List[KeepSegment]:
    """
    根据删除任务计算需要保留的时间段

    Args:
        tasks: 删除任务列表
        video_duration: 视频总时长

    Returns:
        保留片段列表
    """
    if video_duration <= 0:
        return []
    deletions = normalize_deletions(tasks, video_duration)
    if not deletions:
        return [KeepSegment(0.0, round(video_duration, 3))]
    keep_segments: List[KeepSegment] = []
    cursor = 0.0
    for start, end in deletions:
        if start - cursor > 1e-6:
            keep_segments.append(KeepSegment(round(cursor, 3), round(start, 3)))
        cursor = max(cursor, end)
    if video_duration - cursor > 1e-6:
        keep_segments.append(KeepSegment(round(cursor, 3), round(video_duration, 3)))
    return keep_segments


def normalize_speed_ranges(ranges, duration):
    """选段变速：区间夹在片长内，倍速只用首批支持的四档。"""
    rows = []
    for row in ranges or ():
        if not isinstance(row, dict):
            raise ValueError("变速选区必须是对象。")
        start = max(0.0, _finite(row.get("start", 0.0), "变速起点"))
        end = min(duration, _finite(row.get("end", 0.0), "变速终点"))
        speed = _finite(row.get("speed", 1.0), "倍速")
        if speed not in SPEED_CHOICES:
            raise ValueError("倍速仅支持 0.5、1、1.5、2 倍。")
        if end - start <= _MIN_RANGE:
            raise ValueError("变速选区的起止时间无效。")
        rows.append((start, end, speed))
    rows.sort()
    return rows


def normalize_transitions(rows):
    """相邻片段转场：位置用原片时间，硬切不占时长。"""
    result = []
    for row in rows or ():
        if not isinstance(row, dict):
            raise ValueError("转场设置必须是对象。")
        kind = row.get("kind", "hard")
        if kind not in TRANSITION_KINDS:
            raise ValueError("转场类型只能是 hard 或 xfade。")
        ms = int(row.get("duration_ms", DEFAULT_TRANSITION_MS)) if kind == "xfade" else 0
        if kind == "xfade" and not TRANSITION_MS_RANGE[0] <= ms <= TRANSITION_MS_RANGE[1]:
            raise ValueError("交叉淡化时长应在 120 至 250 毫秒之间。")
        result.append((_finite(row.get("at", 0.0), "转场位置"), kind, ms))
    return result


def speed_for(position, speed, ranges):
    for start, end, value in ranges:
        if start <= position < end:
            return value
    return speed


def _runs(plans):
    """按交叉淡化边界把片段分组，返回每组在 plans 中的下标。"""
    runs, current = [], []
    for index, item in enumerate(plans):
        if current and item.cut_before and item.transition == "xfade":
            runs.append(current)
            current = []
        current.append(index)
    if current:
        runs.append(current)
    return runs


def _layout(plans):
    """排布成片时间：交叉淡化只折算一次重叠时长。"""
    cursor = 0.0
    for index, run in enumerate(_runs(plans)):
        overlap = 0.0
        if index:
            head = plans[run[0]]
            overlap = min(head.transition_ms / 1000.0, cursor,
                          sum(plans[i].output_duration for i in run))
        position = cursor - overlap
        for i in run:
            item = plans[i]
            item.out_start = round(position, 3)
            item.out_end = round(position + (item.end - item.start) / item.speed, 3)
            position = item.out_end
        cursor = position
    return cursor


def build_plan(tasks, duration, *, speed=1.0, speed_ranges=(), transitions=()):
    """把删除任务、变速和转场合成一条成片时间轴。"""
    if _finite(speed, "倍速") not in SPEED_CHOICES:
        raise ValueError("倍速仅支持 0.5、1、1.5、2 倍。")
    keeps = calculate_keep_segments(tasks, duration)
    ranges = normalize_speed_ranges(speed_ranges, duration)
    chosen = normalize_transitions(transitions)
    plans: List[SegmentPlan] = []
    for index, keep in enumerate(keeps):
        bounds = {keep.start, keep.end}
        for start, end, _ in ranges:
            bounds.update(b for b in (start, end) if keep.start < b < keep.end)
        ordered = sorted(bounds)
        for position, (a, b) in enumerate(zip(ordered, ordered[1:])):
            if b - a <= _MIN_RANGE:
                continue
            plans.append(SegmentPlan(a, b, speed_for((a + b) / 2, speed, ranges),
                                     cut_before=index > 0 and position == 0))
    for item in plans:
        if not item.cut_before:
            continue
        match = next((row for row in chosen if abs(row[0] - item.start) <= 0.05), None)
        if match:
            item.transition, item.transition_ms = match[1], match[2]
    _layout(plans)
    return plans


def plan_duration(plans) -> float:
    return plans[-1].out_end if plans else 0.0


def map_time(plans, position):
    """原片时间映射到成片时间；被删掉的时间返回 None。"""
    position = _finite(position, "时间")
    for item in plans:
        if item.start - 1e-9 <= position <= item.end + 1e-9:
            return round(item.out_start + (position - item.start) / item.speed, 3)
    return None


def map_span(plans, start, end):
    """把一段原片时间映射到成片；跨切点时只取重叠最长的一段，不重复出现。"""
    best = None
    for item in plans:
        left, right = max(start, item.start), min(end, item.end)
        if right - left <= 1e-6:
            continue
        if best is None or right - left > best[2]:
            best = (item.out_start + (left - item.start) / item.speed,
                    item.out_start + (right - item.start) / item.speed,
                    right - left)
    if best is None:
        return None
    return round(best[0], 3), round(best[1], 3)


def _as_plans(segments) -> List[SegmentPlan]:
    """接受保留片段或已排布的片段，统一成排布结果。"""
    if not segments:
        return []
    if all(isinstance(item, SegmentPlan) for item in segments):
        plans = [SegmentPlan(item.start, item.end, item.speed, item.cut_before,
                             item.transition, item.transition_ms) for item in segments]
        _layout(plans)
        return plans
    plans = [SegmentPlan(item.start, item.end, cut_before=index > 0)
             for index, item in enumerate(segments)]
    _layout(plans)
    return plans


def generate_ffmpeg_filter(segments, *, audio_fade_ms: int = DEFAULT_AUDIO_FADE_MS) -> str:
    """
    生成 FFmpeg filter_complex 脚本

    使用 trim + concat 方式实现无损剪辑；多段拼接时在内部剪辑点增加短音频
    微淡入淡出（默认 15ms），避免硬切产生“咔哒”爆音。选段变速用 setpts/atempo，
    交叉淡化用 xfade/acrossfade，重叠时长与成片时间映射只折算一次。

    Args:
        segments: 保留片段或已排布的片段列表
        audio_fade_ms: 内部拼接点音频微淡入淡出时长（毫秒），0 表示关闭

    Returns:
        filter_complex 字符串
    """
    plans = _as_plans(segments)
    if not plans:
        return ""

    fade_s = max(0.0, audio_fade_ms / 1000.0)
    runs = _runs(plans)
    crossfade = len(runs) > 1
    parts = []

    for index, item in enumerate(plans):
        video_chain = [f"trim=start={item.start:.3f}:end={item.end:.3f}"]
        video_chain.append("setpts=PTS-STARTPTS" if item.speed == 1.0
                           else f"setpts=(PTS-STARTPTS)/{item.speed}")
        parts.append(f"[0:v]{','.join(video_chain)}[v{index}]")

        audio_chain = [f"atrim=start={item.start:.3f}:end={item.end:.3f}", "asetpts=PTS-STARTPTS"]
        if item.speed != 1.0:
            audio_chain.append(f"atempo={item.speed}")
        duration = (item.end - item.start) / item.speed
        if fade_s > 0 and duration > 0.004:
            step = min(fade_s, duration / 3.0)
            if index and item.cut_before and item.transition == "hard":
                audio_chain.append(f"afade=t=in:st=0:d={step:.4f}")
            following = plans[index + 1] if index + 1 < len(plans) else None
            if following and following.cut_before and following.transition == "hard":
                audio_chain.append(
                    f"afade=t=out:st={max(0.0, duration - step):.4f}:d={step:.4f}")
        if crossfade:
            audio_chain.append("aresample=48000")
        parts.append(f"[0:a]{','.join(audio_chain)}[a{index}]")

    if not crossfade:
        parts.append("".join(f"[v{index}][a{index}]" for index in range(len(plans)))
                     + f"concat=n={len(plans)}:v=1:a=1[outv][outa]")
        return ";".join(parts)

    run_labels, run_spans = [], []
    for number, run in enumerate(runs):
        parts.append("".join(f"[v{i}][a{i}]" for i in run)
                     + f"concat=n={len(run)}:v=1:a=1[rv{number}][ra{number}]")
        run_labels.append((f"rv{number}", f"ra{number}"))
        run_spans.append((plans[run[0]].out_start, plans[run[-1]].out_end))

    video_label, audio_label = run_labels[0]
    for number in range(1, len(runs)):
        overlap = run_spans[number - 1][1] - run_spans[number][0]
        if overlap <= 0:
            raise ValueError("交叉淡化时长超出相邻片段长度。")
        parts.append(f"[{video_label}][{run_labels[number][0]}]"
                     f"xfade=transition=fade:duration={overlap:.3f}:offset={run_spans[number][0]:.3f}"
                     f"[xv{number}]")
        parts.append(f"[{audio_label}][{run_labels[number][1]}]acrossfade=d={overlap:.3f}[xa{number}]")
        video_label, audio_label = f"xv{number}", f"xa{number}"

    parts.append(f"[{video_label}]null[outv]")
    parts.append(f"[{audio_label}]anull[outa]")
    return ";".join(parts)


def cut_video(
    input_path: str,
    output_path: str,
    tasks: List[DeleteTask],
    video_duration: float,
    *,
    speed: float = 1.0,
    speed_ranges: Sequence[dict] = (),
    transitions: Sequence[dict] = (),
    audio_fade_ms: int = DEFAULT_AUDIO_FADE_MS,
) -> bool:
    """
    执行视频剪辑

    Args:
        input_path: 输入视频路径
        output_path: 输出视频路径
        tasks: 删除任务列表
        video_duration: 视频总时长
        speed: 整片倍速
        speed_ranges: 选段变速
        transitions: 相邻片段转场
        audio_fade_ms: 剪辑点音频微淡入淡出时长

    Returns:
        是否成功
    """
    confirmed_tasks = [task for task in tasks
                       if _task_bounds(task)[2]]
    plans = build_plan(confirmed_tasks, video_duration, speed=speed,
                       speed_ranges=speed_ranges, transitions=transitions)
    if not plans:
        console.print("[red]剪辑会删掉全部内容[/red]")
        return False

    untouched = (not confirmed_tasks and speed == 1.0
                 and not speed_ranges and not transitions)
    if untouched:
        console.print("[yellow]没有需要删除的内容，跳过剪辑[/yellow]")
        shutil.copy(input_path, output_path)
        return True

    console.print("⏳ 正在剪辑视频...")
    console.print(f"   删除 {len(confirmed_tasks)} 处内容，保留 {len(plans)} 个片段")
    console.print(f"   成片时长: {plan_duration(plans):.1f}s")

    filter_script = generate_ffmpeg_filter(plans, audio_fade_ms=audio_fade_ms)
    from .media import run_process, tool
    try:
        run_process([
            tool("ffmpeg"), "-y", "-i", input_path,
            "-filter_complex", filter_script,
            "-map", "[outv]", "-map", "[outa]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k",
            output_path,
        ])
    except Exception as exc:
        console.print("[red]剪辑失败[/red]")
        console.print(str(exc)[-500:])
        return False

    output_size = Path(output_path).stat().st_size / (1024 * 1024)
    console.print("[green]✓ 剪辑完成[/green]")
    console.print(f"   输出: {output_path}")
    console.print(f"   大小: {output_size:.1f}MB")
    return True


def get_output_path(input_path: str, suffix: str = "_cut") -> str:
    """
    生成输出文件路径

    Args:
        input_path: 输入文件路径
        suffix: 文件名后缀

    Returns:
        输出文件路径
    """
    path = Path(input_path)
    return str(path.parent / f"{path.stem}{suffix}{path.suffix}")


if __name__ == "__main__":
    from .slip_detect import SlipType

    test_tasks = [
        DeleteTask(SlipType.FILLER, 2.0, 2.5, "嗯", "你【嗯】好"),
        DeleteTask(SlipType.SILENCE, 5.0, 6.5, "", "静音"),
        DeleteTask(SlipType.STUTTER, 8.0, 8.5, "是", "我是是", keep_text="是"),
    ]

    segments = calculate_keep_segments(test_tasks, 10.0)
    print("保留片段:")
    for seg in segments:
        print(f"  {seg.start:.2f} - {seg.end:.2f} ({seg.duration:.2f}s)")

    filter_script = generate_ffmpeg_filter(segments)
    print(f"\nFFmpeg filter_complex:\n{filter_script}")
