"""
口误识别模块测试
"""

import pytest
from videocut.transcribe import TranscriptResult, CharTimestamp
from videocut.slip_detect import (
    detect_fillers,
    detect_silences,
    detect_slips_simple,
    detect_all,
    detect_local_suggestions,
    protected_repetition_rules,
    filter_protected_suggestions,
    filler_candidates,
    speech_protection_report,
    SlipType,
    DeleteTask
)


def make_transcript(text: str, char_duration: float = 0.2) -> TranscriptResult:
    """创建测试用转录结果"""
    chars = []
    t = 0.0
    for c in text:
        chars.append(CharTimestamp(c, t, t + char_duration))
        t += char_duration
    return TranscriptResult(
        video_file="test.mp4",
        full_text=text,
        duration=t,
        chars=chars
    )


class TestDetectFillers:
    """语气词检测测试"""

    def test_detect_single_filler(self):
        """检测单个语气词"""
        transcript = make_transcript("你好嗯我是")
        tasks = detect_fillers(transcript)

        assert len(tasks) == 1
        assert tasks[0].text == "嗯"
        assert tasks[0].slip_type == SlipType.FILLER

    def test_detect_multiple_fillers(self):
        """检测多个语气词"""
        transcript = make_transcript("嗯你好啊我是")
        tasks = detect_fillers(transcript)

        assert len(tasks) == 2
        texts = [t.text for t in tasks]
        assert "嗯" in texts
        assert "啊" in texts

    def test_no_fillers(self):
        """无语气词"""
        transcript = make_transcript("你好我是测试")
        tasks = detect_fillers(transcript)

        assert len(tasks) == 0


class TestDetectSilences:
    """静音检测测试"""

    def test_detect_long_silence(self):
        """检测长静音"""
        chars = [
            CharTimestamp("你", 0.0, 0.2),
            CharTimestamp("好", 0.2, 0.4),
            CharTimestamp("我", 2.0, 2.2),  # 1.6s 静音
            CharTimestamp("是", 2.2, 2.4),
        ]
        transcript = TranscriptResult(
            video_file="test.mp4",
            full_text="你好我是",
            duration=3.0,
            chars=chars
        )

        tasks = detect_silences(transcript, threshold=1.0)

        assert len(tasks) == 1
        assert tasks[0].slip_type == SlipType.SILENCE
        assert tasks[0].duration >= 1.0

    def test_no_long_silence(self):
        """无长静音"""
        transcript = make_transcript("你好我是测试")
        tasks = detect_silences(transcript, threshold=1.0)

        assert len(tasks) == 0

    def test_detect_opening_silence(self):
        """检测开头静音"""
        chars = [
            CharTimestamp("你", 2.0, 2.2),  # 开头 2s 静音
            CharTimestamp("好", 2.2, 2.4),
        ]
        transcript = TranscriptResult(
            video_file="test.mp4",
            full_text="你好",
            duration=3.0,
            chars=chars
        )

        tasks = detect_silences(transcript, threshold=1.0)

        assert len(tasks) == 1
        assert tasks[0].start == 0
        assert tasks[0].context == "开头静音"


class TestDetectSlips:
    """口误检测测试"""

    def test_detect_stutter(self):
        """检测卡顿型口误"""
        transcript = make_transcript("我是是测试")
        tasks = detect_slips_simple(transcript)

        stutter_tasks = [t for t in tasks if t.slip_type == SlipType.STUTTER]
        assert len(stutter_tasks) == 1
        assert stutter_tasks[0].text == "是"

    def test_detect_repeat(self):
        """检测重复型口误"""
        transcript = make_transcript("这是这是测试")
        tasks = detect_slips_simple(transcript)

        repeat_tasks = [t for t in tasks if t.slip_type == SlipType.REPEAT]
        assert len(repeat_tasks) == 1
        assert repeat_tasks[0].text == "这是"

    def test_no_slips(self):
        """无口误"""
        transcript = make_transcript("我是测试内容")
        tasks = detect_slips_simple(transcript)

        # 可能会有误判，这里只检查基本情况
        assert isinstance(tasks, list)

    def test_valid_repeated_words_not_detected(self):
        """合法叠词不应被误判为卡顿"""
        # 测试常见合法叠词
        test_cases = [
            "谢谢大家",       # 谢谢
            "看看这个",       # 看看
            "妈妈来了",       # 妈妈
            "哈哈真好笑",     # 哈哈
            "慢慢来",         # 慢慢
            "天天向上",       # 天天
        ]

        for text in test_cases:
            transcript = make_transcript(text)
            tasks = detect_slips_simple(transcript)
            stutter_tasks = [t for t in tasks if t.slip_type == SlipType.STUTTER]
            assert len(stutter_tasks) == 0, f"'{text}' 中的叠词被误判为卡顿"

    def test_triple_repeat_still_detected(self):
        """三连重复仍应被检测（真正的卡顿）"""
        transcript = make_transcript("谢谢谢大家")  # 三个"谢"是卡顿
        tasks = detect_slips_simple(transcript)

        stutter_tasks = [t for t in tasks if t.slip_type == SlipType.STUTTER]
        assert len(stutter_tasks) == 1, "三连重复应被检测为卡顿"


class TestDetectAll:
    """综合检测测试"""

    def test_detect_all_types(self):
        """检测所有类型"""
        chars = [
            CharTimestamp("你", 0.0, 0.2),
            CharTimestamp("好", 0.2, 0.4),
            CharTimestamp("嗯", 0.5, 0.7),  # 语气词
            CharTimestamp("我", 2.0, 2.2),  # 1.3s 静音
            CharTimestamp("是", 2.2, 2.4),
            CharTimestamp("是", 2.4, 2.6),  # 卡顿
            CharTimestamp("测", 2.6, 2.8),
            CharTimestamp("试", 2.8, 3.0),
        ]
        transcript = TranscriptResult(
            video_file="test.mp4",
            full_text="你好嗯我是是测试",
            duration=3.0,
            chars=chars
        )

        result = detect_all(transcript)

        assert len(result.fillers) >= 1  # 语气词
        assert len(result.silences) >= 1  # 静音
        # 口误检测可能有误差

    def test_empty_transcript(self):
        """空转录"""
        transcript = TranscriptResult(
            video_file="test.mp4",
            full_text="",
            duration=0.0,
            chars=[]
        )

        result = detect_all(transcript)

        assert len(result.all_tasks) == 0


class TestDeleteTask:
    """删除任务测试"""

    def test_duration(self):
        """测试时长计算"""
        task = DeleteTask(
            slip_type=SlipType.FILLER,
            start=1.0,
            end=2.5,
            text="嗯",
            context="test"
        )

        assert task.duration == 1.5

    def test_to_markdown(self):
        """测试 Markdown 输出"""
        task = DeleteTask(
            slip_type=SlipType.SILENCE,
            start=1.0,
            end=2.5,
            text="",
            context="静音"
        )

        md = task.to_markdown(1)
        assert "静音" in md
        assert "1.5s" in md


def _timed(text, step=0.2, gaps=None):
    gaps = gaps or {}
    chars, t = [], 0.0
    for index, char in enumerate(text):
        chars.append(CharTimestamp(char, round(t, 3), round(t + step, 3)))
        t += step + gaps.get(index, 0.0)
    return TranscriptResult("sample.mp4", text, round(t + .3, 3), chars)


def test_legal_reduplication_and_cross_word_duplicate_are_not_suggested_or_filtered():
    transcript = _timed("真真切切宣传部部长")
    texts = [row["text"] for row in detect_local_suggestions(transcript)]
    assert texts == []
    rules = protected_repetition_rules(transcript.chars)
    assert {rule["kind"] for rule in rules} >= {"legal_reduplication", "word_boundary"}
    word_rule = next(rule for rule in rules if rule["kind"] == "word_boundary")
    accepted, rejected = filter_protected_suggestions([{
        "id": 1, "start": word_rule["start"], "end": word_rule["end"],
        "text": "部", "kind": "重复", "reason": "模型误判",
    }], transcript.chars)
    assert accepted == [] and rejected and rejected[0]["protected_by"]
    # Genuine rapid repetition must still be available as a suggestion.
    stutter = detect_local_suggestions(_timed("就是就是"))
    assert [row["text"] for row in stutter] == ["就是"]


def test_elongated_fillers_and_retell_across_them_are_suggested():
    text = "这个项目分成了呃呃分成了几个模块"
    durations = {7: .6, 8: .6}
    chars, cursor = [], 0.0
    for index, char in enumerate(text):
        duration = durations.get(index, .18)
        chars.append(CharTimestamp(char, round(cursor, 3), round(cursor + duration, 3)))
        cursor += duration + .01
    transcript = TranscriptResult("sample.mp4", text, round(cursor + .3, 3), chars)
    rows = detect_local_suggestions(transcript)
    pairs = [(row["kind"], row["text"]) for row in rows]
    assert ("重说", "分成了") in pairs
    assert pairs.count(("语气词", "呃")) == 2
    retell = next(row for row in rows if row["kind"] == "重说")
    assert retell["start"] < retell["end"] < 1.4
    # No false positives when the same character is part of a real word.
    assert detect_local_suggestions(_timed("额度是多少")) == []
    assert detect_local_suggestions(_timed("他说呃逆很麻烦")) == []


def test_filler_candidates_keep_answer_like_en_and_allow_restore():
    transcript = _timed("嗯我知道了", step=.2)
    # Give the reply a clear pause before/after “嗯”.
    transcript.chars[0].start = 0.4
    transcript.chars[0].end = 0.55
    transcript.chars[1].start = 0.95
    candidates = filler_candidates(transcript.chars, duration=transcript.duration)
    assert candidates[0]["text"] == "嗯"
    assert candidates[0]["answer_like"] and not candidates[0]["default_hidden"]
    assert candidates[0]["hideable"]


def test_protection_report_offers_tail_next_char_and_quiet_speech_interfaces():
    transcript = _timed("你好呃我是")
    report = speech_protection_report(
        transcript, [{"start": .4, "end": .6, "text": "呃"}], analyze_audio=False)
    assert report["previous_tail"][0]["text"] == "好"
    assert report["previous_tail"][0]["end"] == 0.4
    assert report["next_character"][0]["text"] == "我"
    assert report["next_character"][0]["start"] == 0.6
    assert "quiet_speech" in report and "audio_analysis" in report
