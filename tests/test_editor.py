"""
视频剪辑模块测试
"""

import pytest
from pathlib import Path
from videocut.editor import (
    build_plan,
    calculate_keep_segments,
    generate_ffmpeg_filter,
    get_output_path,
    map_span,
    map_time,
    plan_duration,
    KeepSegment
)
from videocut.slip_detect import DeleteTask, SlipType


def make_delete_task(start: float, end: float) -> DeleteTask:
    """创建测试用删除任务"""
    return DeleteTask(
        slip_type=SlipType.FILLER,
        start=start,
        end=end,
        text="test",
        context="test"
    )


class TestCalculateKeepSegments:
    """保留片段计算测试"""

    def test_no_deletions(self):
        """无删除任务"""
        segments = calculate_keep_segments([], 10.0)

        assert len(segments) == 1
        assert segments[0].start == 0
        assert segments[0].end == 10.0

    def test_single_deletion(self):
        """单个删除任务"""
        tasks = [make_delete_task(3.0, 5.0)]
        segments = calculate_keep_segments(tasks, 10.0)

        assert len(segments) == 2
        assert segments[0].start == 0
        assert segments[0].end == 3.0
        assert segments[1].start == 5.0
        assert segments[1].end == 10.0

    def test_multiple_deletions(self):
        """多个删除任务"""
        tasks = [
            make_delete_task(2.0, 3.0),
            make_delete_task(5.0, 6.0),
            make_delete_task(8.0, 9.0),
        ]
        segments = calculate_keep_segments(tasks, 10.0)

        assert len(segments) == 4
        assert segments[0].end == 2.0
        assert segments[1].start == 3.0
        assert segments[1].end == 5.0

    def test_overlapping_deletions(self):
        """重叠的删除区间"""
        tasks = [
            make_delete_task(2.0, 5.0),
            make_delete_task(4.0, 6.0),  # 与上一个重叠
        ]
        segments = calculate_keep_segments(tasks, 10.0)

        # 应该合并为一个删除区间 2.0-6.0
        assert len(segments) == 2
        assert segments[0].end == 2.0
        assert segments[1].start == 6.0

    def test_deletion_at_start(self):
        """开头删除"""
        tasks = [make_delete_task(0.0, 2.0)]
        segments = calculate_keep_segments(tasks, 10.0)

        assert len(segments) == 1
        assert segments[0].start == 2.0
        assert segments[0].end == 10.0

    def test_deletion_at_end(self):
        """结尾删除"""
        tasks = [make_delete_task(8.0, 10.0)]
        segments = calculate_keep_segments(tasks, 10.0)

        assert len(segments) == 1
        assert segments[0].start == 0
        assert segments[0].end == 8.0

    def test_unsorted_tasks(self):
        """未排序的任务"""
        tasks = [
            make_delete_task(5.0, 6.0),
            make_delete_task(2.0, 3.0),  # 在前面
        ]
        segments = calculate_keep_segments(tasks, 10.0)

        # 应该正确排序后处理
        assert len(segments) == 3


class TestGenerateFFmpegFilter:
    """FFmpeg filter 生成测试"""

    def test_single_segment(self):
        """单个片段"""
        segments = [KeepSegment(0, 10.0)]
        filter_str = generate_ffmpeg_filter(segments)

        assert "trim" in filter_str
        assert "concat" in filter_str
        assert "n=1" in filter_str

    def test_multiple_segments(self):
        """多个片段（内部拼接点带 15ms 防爆音微淡入淡出）"""
        segments = [
            KeepSegment(0, 3.0),
            KeepSegment(5.0, 8.0),
            KeepSegment(9.0, 10.0),
        ]
        filter_str = generate_ffmpeg_filter(segments)

        assert "n=3" in filter_str
        assert "[v0]" in filter_str
        assert "[v1]" in filter_str
        assert "[v2]" in filter_str
        assert "afade=t=out:st=2.9850:d=0.0150" in filter_str
        assert "afade=t=in:st=0:d=0.0150" in filter_str
        # 首段无淡入、末段无淡出
        seg0_audio = filter_str.split(";")[1]
        seg2_audio = filter_str.split(";")[5]
        assert "afade=t=in" not in seg0_audio
        assert "afade=t=out" not in seg2_audio

    def test_single_segment_has_no_splice_fade(self):
        filter_str = generate_ffmpeg_filter([KeepSegment(0, 5.0)])
        assert "afade" not in filter_str

    def test_short_segment_clamps_audio_fade(self):
        filter_str = generate_ffmpeg_filter([KeepSegment(0, 0.03), KeepSegment(1.0, 2.0)])
        assert "afade=t=out:st=0.0200:d=0.0100" in filter_str

    def test_empty_segments(self):
        """空片段列表"""
        filter_str = generate_ffmpeg_filter([])

        assert filter_str == ""


class TestSpeedAndTransitions:
    """05 变速与转场：同一条时间映射，重叠只计一次。"""

    def plan(self):
        tasks = [make_delete_task(3.0, 5.0), make_delete_task(7.0, 7.5)]
        return build_plan(tasks, 10.0, speed=1.0,
                          speed_ranges=[{"start": 6.0, "end": 8.0, "speed": 2}],
                          transitions=[{"at": 5.0, "kind": "xfade", "duration_ms": 200}])

    def test_plan_covers_cut_speed_and_transition(self):
        plans = self.plan()
        assert [(item.start, item.end, item.speed) for item in plans] == [
            (0.0, 3.0, 1.0), (5.0, 6.0, 1.0), (6.0, 7.0, 2.0), (7.5, 8.0, 2.0), (8.0, 10.0, 1.0)]
        # 10 秒 − 2 秒 − 0.5 秒删除，6–8 秒两倍速省 1 秒，交叉淡化重叠 0.2 秒只算一次。
        assert plan_duration(plans) == 6.55

    def test_transition_overlap_is_counted_once(self):
        plans = self.plan()
        assert plans[1].out_start == 2.8 and plans[1].transition == "xfade"
        assert plans[1].out_end - plans[0].out_end == pytest.approx(0.8)

    def test_map_time_and_span_share_the_plan(self):
        plans = self.plan()
        assert map_time(plans, 4.0) is None
        assert map_time(plans, 6.0) == 3.8
        # 跨剪切点的字只映射一次，取重叠最长的一段。
        assert map_span(plans, 4.5, 5.5) == (2.8, 3.3)

    def test_filter_uses_speed_and_crossfade(self):
        script = generate_ffmpeg_filter(self.plan())
        assert "setpts=(PTS-STARTPTS)/2.0" in script
        assert "atempo=2.0" in script
        assert "xfade=transition=fade:duration=0.200:offset=2.800" in script
        assert "acrossfade=d=0.200" in script
        assert script.endswith("[xa1]anull[outa]")

    def test_unsupported_speed_is_rejected(self):
        with pytest.raises(ValueError, match="倍速"):
            build_plan([], 10.0, speed=3.0)

    def test_transition_duration_range_is_enforced(self):
        with pytest.raises(ValueError, match="120"):
            build_plan([make_delete_task(3.0, 5.0)], 10.0,
                       transitions=[{"at": 5.0, "kind": "xfade", "duration_ms": 400}])

    def test_whole_clip_speed_shortens_the_plan(self):
        plans = build_plan([], 10.0, speed=2.0)
        assert plan_duration(plans) == 5.0
        assert map_time(plans, 4.0) == 2.0


class TestGetOutputPath:
    """输出路径生成测试"""

    def test_default_suffix(self):
        """默认后缀"""
        path = get_output_path("/path/to/video.mp4")

        assert Path(path) == Path("/path/to/video_cut.mp4")

    def test_custom_suffix(self):
        """自定义后缀"""
        path = get_output_path("/path/to/video.mp4", "_final")

        assert Path(path) == Path("/path/to/video_final.mp4")

    def test_different_extension(self):
        """不同扩展名"""
        path = get_output_path("/path/to/video.mov", "_cut")

        assert Path(path) == Path("/path/to/video_cut.mov")


class TestKeepSegment:
    """保留片段测试"""

    def test_duration(self):
        """时长计算"""
        seg = KeepSegment(1.5, 4.5)

        assert seg.duration == 3.0

    def test_zero_duration(self):
        """零时长"""
        seg = KeepSegment(1.0, 1.0)

        assert seg.duration == 0.0
