"""E 自检的可断言回归：覆盖《E分支复验报告》里的每一个反例。

这些测试不依赖网络和模型；媒体探测用替身，另有一个真实坏文件用例
（机器上有 ffmpeg 时才跑）。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import videocut.verify as V
from videocut.pipeline import CHECK_CATEGORIES, load_adapters, validate_quality_report

GOOD_INPUT = dict(path="input.mp4", duration=26.631125, width=720, height=1280,
                  fps=30.0, video_codec="h264", audio_codec="aac")
GOOD_OUTPUT = dict(path="final.mp4", duration=26.631125, width=720, height=1280,
                   fps=30.0, video_codec="h264", audio_codec="aac")

SRT = """1
00:00:00,500 --> 00:00:02,000
第一句话。

2
00:00:02,200 --> 00:00:04,000
第二句话。
"""

MANIFEST = [
    {"index": 1, "start": 0.5, "end": 2.0, "text": "第一句话。"},
    {"index": 2, "start": 2.2, "end": 4.0, "text": "第二句话。"},
]

LAYOUT = {
    "schema_version": 1, "ok": True, "cue_count": 2, "failed_cues": 0,
    "style": {"max_chars": 16, "max_lines": 2, "fade_in_ms": 120,
              "margin_x": 0.08, "margin_y": 0.15, "orientation": "竖屏"},
    "cues": [],
}

C_REPORT_ZERO = {"validation": {"counts": {code: 0 for code in V.HARD_COUNT_CODES + V.SOFT_COUNT_CODES},
                               "ok": True}}


def make_task(tmp_path, *, layout=LAYOUT, counts=None, fade=120, deletions=None,
              integration=None, effect_report=None, warnings=None, stage_seconds=None,
              srt_text=SRT, manifest=None):
    task = tmp_path / "task"
    task.mkdir()
    (task / "subtitles.srt").write_text(srt_text, encoding="utf-8")
    (task / "subtitles.json").write_text(
        json.dumps(manifest if manifest is not None else MANIFEST, ensure_ascii=False), encoding="utf-8")
    (task / "final.mp4").write_bytes(b"\x00" * 4096)
    (task / "input.mp4").write_bytes(b"\x00" * 4096)

    if layout is not None:
        payload = json.loads(json.dumps(layout))
        payload["style"] = dict(payload.get("style") or {})
        payload["style"]["fade_in_ms"] = fade
        (task / "layout.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        layout_path = str(task / "layout.json")
    else:
        layout_path = None

    if counts is not None:
        base = {code: 0 for code in V.HARD_COUNT_CODES + V.SOFT_COUNT_CODES}
        base.update(counts)
        (task / "subtitle_report.json").write_text(
            json.dumps({"validation": {"counts": base, "ok": not any(base.values())}}, ensure_ascii=False),
            encoding="utf-8")
        c_path = str(task / "subtitle_report.json")
    else:
        c_path = None

    if effect_report is not None:
        (task / "d_contract.json").write_text(json.dumps(effect_report, ensure_ascii=False), encoding="utf-8")
        d_path = str(task / "d_contract.json")
    else:
        d_path = None

    result = {
        "task_id": "a" * 32, "task_dir": str(task),
        "video": str(task / "final.mp4"), "srt": str(task / "subtitles.srt"),
        "subtitles": str(task / "subtitles.json"),
        "layout_report": layout_path, "subtitle_report": c_path, "effect_report": d_path,
        "input_media": {key: value for key, value in GOOD_INPUT.items() if key != "path"},
        "output_media": dict(GOOD_OUTPUT),
        "deletions": deletions or [], "integration": integration or {"A": True, "C": True, "D": False, "E": False},
        "warnings": warnings or [], "cache_hit": False,
        "stage_seconds": stage_seconds or {"校验": 0.4, "识别": 160.0, "字幕": 0.1, "动效": 0.1, "导出": 12.0},
        "elapsed_seconds": 173.0,
    }
    return result


def fake_media(output=None):
    """让探测走替身：输入用原片规格，成片用给定规格。"""
    out = output or GOOD_OUTPUT

    def probe(path):
        text = str(path)
        if text.endswith("final.mp4"):
            return dict(out, path=text), None
        return dict(GOOD_INPUT, path=text), None

    return probe


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(V, "_probe_media", fake_media())
    monkeypatch.setattr(V, "_decode_media", lambda path, duration: ("passed", "整片解码无错误"))
    return monkeypatch


def by_category(report, name):
    return next(check for check in report["checks"] if check["category"] == name)


def item(check, prefix):
    return next(entry for entry in check["items"] if entry["name"].startswith(prefix))


# --------------------------------------------------------------------------- #
# 1. 入口与报告形态
# --------------------------------------------------------------------------- #
def test_report_shape_matches_pipeline_contract(tmp_path, patched):
    report = V.verify(make_task(tmp_path, counts={}))
    validate_quality_report(report)  # 不抛异常即合法
    assert [check["category"] for check in report["checks"]] == list(CHECK_CATEGORIES)
    assert all(check["status"] in V.VALID_STATUSES for check in report["checks"])
    assert report["schema_version"] == 2
    assert report["summary"]


def test_entry_point_factory_loads():
    adapters = load_adapters("videocut.verify:adapters")
    assert adapters.verifier is V.verify


def test_module_cli_entry_exists():
    assert callable(V.main)
    assert V.__name__ == "videocut.verify"


def test_rejects_non_dict():
    with pytest.raises(TypeError):
        V.verify(["not", "a", "result"])


# --------------------------------------------------------------------------- #
# 2. 坏文件必须失败（P1-2）
# --------------------------------------------------------------------------- #
def test_corrupt_video_fails_output_integrity(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    patched.setattr(V, "_probe_media", lambda path: (
        (None, "无法读取视频，文件可能损坏或编码不受支持。请换一段原片重试。")
        if str(path).endswith("final.mp4") else (dict(GOOD_INPUT, path=str(path)), None)))
    patched.setattr(V, "_decode_media", lambda path, duration: ("failed", "解码失败：not a valid mp4"))
    report = V.verify(result)
    output = by_category(report, "输出完整")
    assert output["status"] == "failed"
    assert item(output, "重新探测成片")["status"] == "failed"
    assert report["summary"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg 才能真的探测坏文件")
def test_real_fifteen_byte_file_is_rejected(tmp_path):
    task = tmp_path / "broken"
    task.mkdir()
    (task / "final.mp4").write_bytes(b"not a valid mp4")
    (task / "subtitles.srt").write_text(SRT, encoding="utf-8")
    (task / "subtitles.json").write_text(json.dumps(MANIFEST, ensure_ascii=False), encoding="utf-8")
    result = {
        "task_id": "b" * 32, "task_dir": str(task),
        "video": str(task / "final.mp4"), "srt": str(task / "subtitles.srt"),
        "subtitles": str(task / "subtitles.json"), "layout_report": None,
        "subtitle_report": None, "effect_report": None,
        "input_media": {"duration": 26.63, "width": 720, "height": 1280, "fps": 30.0,
                        "video_codec": "h264", "audio_codec": "aac"},
        "deletions": [], "integration": {"A": True, "C": False, "D": False, "E": False},
        "warnings": [], "cache_hit": False, "stage_seconds": {}, "elapsed_seconds": 1.0,
    }
    report = V.verify(result)
    assert by_category(report, "输出完整")["status"] == "failed"


# --------------------------------------------------------------------------- #
# 3. 删停顿后按删段算预期时长（P1-3）
# --------------------------------------------------------------------------- #
def test_deleted_silence_uses_expected_duration(tmp_path, patched):
    deletions = [{"start": 8.709, "end": 10.870}, {"start": 19.213, "end": 20.947}]
    patched.setattr(V, "_probe_media", fake_media(dict(GOOD_OUTPUT, duration=22.764)))
    report = V.verify(make_task(tmp_path, counts={}, deletions=deletions))
    output = by_category(report, "输出完整")
    duration = item(output, "时长与删段一致")
    assert duration["status"] == "passed", duration
    assert "22.736" in duration["detail"]


def test_untrimmed_output_must_match_source_length(tmp_path, patched):
    patched.setattr(V, "_probe_media", fake_media(dict(GOOD_OUTPUT, duration=20.0)))
    report = V.verify(make_task(tmp_path, counts={}))
    assert item(by_category(report, "输出完整"), "时长与删段一致")["status"] == "failed"


def test_overlapping_deletions_are_unioned():
    removed, spans = V._union_removed([{"start": 1.0, "end": 3.0}, {"start": 2.0, "end": 4.0}])
    assert (removed, spans) == (3.0, 2)


# --------------------------------------------------------------------------- #
# 4. 分级：硬错误 / 提醒（问题 6）与失败优先（P2-5）
# --------------------------------------------------------------------------- #
def test_protected_term_split_is_a_hard_failure(tmp_path, patched):
    report = V.verify(make_task(tmp_path, counts={"protected_term_split": 1}))
    segmentation = by_category(report, "断句与标点")
    assert segmentation["status"] == "failed"
    assert item(segmentation, "硬错误计数")["status"] == "failed"


def test_reading_speed_is_a_notice_not_a_failure(tmp_path, patched):
    report = V.verify(make_task(tmp_path, counts={"reading_speed_over": 2}))
    segmentation = by_category(report, "断句与标点")
    assert segmentation["status"] == "partial"
    assert item(segmentation, "待复核计数")["status"] == "partial"
    assert "9 字/秒" in item(segmentation, "待复核计数")["detail"]


def test_failed_is_not_downgraded_by_missing_effect_report(tmp_path, patched):
    """淡入 0ms 已失败，D 接入但没有契约报告，不能把失败盖成 partial。"""
    result = make_task(tmp_path, counts={}, fade=0,
                       integration={"A": True, "C": True, "D": True, "E": True})
    report = V.verify(result)
    visual = by_category(report, "视觉与动效")
    assert item(visual, "淡入时长")["status"] == "failed"
    assert visual["status"] == "failed"


def test_d_contract_without_acceptance_is_partial(tmp_path, patched):
    contract = {"schema_version": 1, "ok": True, "accepted": False, "quality_status": "not_tested"}
    result = make_task(tmp_path, counts={}, effect_report=contract,
                       integration={"A": True, "C": True, "D": True, "E": True})
    visual = by_category(V.verify(result), "视觉与动效")
    assert visual["status"] == "partial"
    assert item(visual, "D 的契约报告")["status"] == "partial"


def test_xfade_plan_overlap_is_allowed(tmp_path, patched):
    """剪段计划里 xfade 的预期重叠不算错误。"""
    plan = {"segments": [
        {"start": 0.0, "end": 2.0, "speed": 1, "cut_before": False,
         "transition": "hard", "transition_ms": 0, "out_start": 0.0, "out_end": 2.0},
        {"start": 2.4, "end": 5.0, "speed": 1, "cut_before": True,
         "transition": "xfade", "transition_ms": 200, "out_start": 1.8, "out_end": 4.4},
    ]}
    result = make_task(tmp_path, counts={})
    result["plan"] = plan
    result["expected_duration"] = 4.4
    timeline = by_category(V.verify(result), "同步与时间轴")
    assert item(timeline, "剪后时间轴一致")["status"] == "passed"


def test_chapter_card_times_are_compared_with_cut_plan(tmp_path, patched):
    """章节卡按原片时间加开场偏移、却未按剪段映射时要报 partial。"""
    result = make_task(tmp_path, counts={})
    task = Path(result["task_dir"])
    (task / "effective_config.json").write_text(
        json.dumps({"options": {"chapters": "00:00 开场\n00:09 第一部分"}}, ensure_ascii=False),
        encoding="utf-8")
    (task / "cards_meta.json").write_text(
        json.dumps({"cards": [
            {"label": "开场", "start_ms": 0, "end_ms": 1200},
            {"label": "第一部分", "start_ms": 10200, "end_ms": 11400},
        ]}, ensure_ascii=False), encoding="utf-8")
    result["plan"] = {"segments": [
        {"start": 0.0, "end": 2.0, "speed": 1, "out_start": 0.0, "out_end": 2.0},
        {"start": 7.0, "end": 27.0, "speed": 1, "out_start": 5.733, "out_end": 25.733},
    ]}
    visual = by_category(V.verify(result), "视觉与动效")
    card = item(visual, "卡片时间与关联")
    assert card["status"] == "partial"
    assert "应在 8.93s" in card["detail"]


# --------------------------------------------------------------------------- #
# 5. 未核验不打勾（P1-4）与 A 缺失不谎报（问题 7）
# --------------------------------------------------------------------------- #
def test_text_match_alone_is_partial_not_passed(tmp_path, patched):
    report = V.verify(make_task(tmp_path, counts={}))
    accuracy = by_category(report, "字幕准确")
    assert item(accuracy, "SRT 与清单一致")["status"] == "passed"
    assert item(accuracy, "与原音逐句核对")["status"] == "not_tested"
    assert accuracy["status"] == "partial"


def test_sync_data_match_alone_is_partial(tmp_path, patched):
    report = V.verify(make_task(tmp_path, counts={}))
    timeline = by_category(report, "同步与时间轴")
    assert item(timeline, "SRT 与清单时间一致")["status"] == "passed"
    assert item(timeline, "音画同步抽检")["status"] == "not_tested"
    assert timeline["status"] == "partial"


def test_reliability_is_partial_without_samples(tmp_path, patched):
    report = V.verify(make_task(tmp_path, counts={}))
    speed = by_category(report, "速度与可靠性")
    assert item(speed, "机器与样本统计")["status"] == "not_tested"
    assert speed["status"] == "partial"


def test_missing_a_layout_never_claims_passed(tmp_path, patched):
    patched.setattr(V, "_a_layout_recheck", lambda rows, style: (None, "无法载入 A 的排版检查：No module"))
    report = V.verify(make_task(tmp_path, counts={}, layout=None))
    segmentation = by_category(report, "断句与标点")
    assert segmentation["status"] != "passed"
    assert item(segmentation, "A 的排版复核")["status"] == "not_tested"
    assert "无法载入 A 的排版检查" in report["checks"][1]["message"]


def test_clean_render_still_reports_overall_not_passed(tmp_path, patched):
    """全绿的单次运行也不该对外宣称"质量通过"：人工与统计项仍未做。"""
    report = V.verify(make_task(tmp_path, counts={}))
    assert validate_quality_report(report) != "passed"


# --------------------------------------------------------------------------- #
# 6. 交付出错必须显形
# --------------------------------------------------------------------------- #
def test_text_mismatch_fails_accuracy(tmp_path, patched):
    manifest = [dict(MANIFEST[0], text="第一句话"), dict(MANIFEST[1])]
    report = V.verify(make_task(tmp_path, counts={}, manifest=manifest))
    assert by_category(report, "字幕准确")["status"] == "failed"


def test_timeline_overlap_fails(tmp_path, patched):
    manifest = [dict(MANIFEST[0], end=2.5), dict(MANIFEST[1])]
    report = V.verify(make_task(tmp_path, counts={}, manifest=manifest))
    assert item(by_category(report, "同步与时间轴"), "时间轴顺序")["status"] == "failed"


def test_missing_video_fails(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    Path(result["video"]).unlink()
    report = V.verify(result)
    assert by_category(report, "输出完整")["status"] == "failed"


# --------------------------------------------------------------------------- #
# 7. 机器上没有 FFmpeg：只能记"未测"，不能诬告文件损坏
# --------------------------------------------------------------------------- #
def test_missing_ffprobe_is_not_tested_not_failed(tmp_path, monkeypatch):
    result = make_task(tmp_path, counts={})
    monkeypatch.setattr(V.shutil, "which", lambda name: None)
    report = V.verify(result)
    output = by_category(report, "输出完整")
    assert output["status"] == "partial"          # 有未核项，但不是"文件坏了"
    probe = item(output, "重新探测成片")
    assert probe["status"] == "not_tested"
    assert "找不到 ffprobe" in probe["detail"]
    assert item(output, "整片可解码")["status"] == "not_tested"
    assert "损坏" not in output["message"]


def test_missing_ffmpeg_decode_is_not_tested(tmp_path, monkeypatch):
    result = make_task(tmp_path, counts={})
    monkeypatch.setattr(V, "_probe_media", fake_media())
    monkeypatch.setattr(V.shutil, "which", lambda name: None)
    report = V.verify(result)
    decode = item(by_category(report, "输出完整"), "整片可解码")
    assert decode["status"] == "not_tested"
    assert "找不到 ffmpeg" in decode["detail"]


# --------------------------------------------------------------------------- #
# 8. 第二份复验报告的 4 条阻塞 + 4 条补充
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "millis, expected",
    [("000", 0.0), ("001", 0.001), ("005", 0.005), ("029", 0.029),
     ("030", 0.03), ("050", 0.05), ("100", 0.1)],
)
def test_srt_millis_keep_leading_zeros(tmp_path, millis, expected):
    srt = f"1\n00:00:01,{millis} --> 00:00:02,{millis}\n一句话。\n"
    path = tmp_path / "a.srt"
    path.write_text(srt, encoding="utf-8")
    entries = V.read_srt(path)
    assert entries[0]["start"] == pytest.approx(1 + expected, abs=1e-9)
    assert entries[0]["end"] == pytest.approx(2 + expected, abs=1e-9)


def test_real_manifest_with_millis_no_longer_misjudged(tmp_path, patched):
    """报告里的真实反例：,005 与 ,030 曾让四份真实产物被判时间轴失败。"""
    srt = ("1\n00:00:00,005 --> 00:00:15,030\n第一句话。\n\n"
           "2\n00:00:15,050 --> 00:00:20,100\n第二句话。\n")
    manifest = [
        {"index": 1, "start": 0.005, "end": 15.030, "text": "第一句话。"},
        {"index": 2, "start": 15.050, "end": 20.100, "text": "第二句话。"},
    ]
    report = V.verify(make_task(tmp_path, counts={}, srt_text=srt, manifest=manifest))
    timeline = by_category(report, "同步与时间轴")
    assert item(timeline, "SRT 与清单时间")["status"] == "passed"
    assert item(timeline, "时间轴顺序")["status"] == "passed"


def test_a_style_is_real_subtitlestyle_instance():
    style = V._a_style_for({"width": 720, "height": 1280})
    assert style is not None
    assert hasattr(style, "max_lines") and hasattr(style, "max_chars")
    bad, error = V._a_layout_recheck(MANIFEST, style)
    assert error is None
    assert isinstance(bad, list)


def test_dict_style_is_rejected_instead_of_crashing():
    bad, error = V._a_layout_recheck(MANIFEST, {"max_chars": 16})
    assert bad is None
    assert "不是 A 的 SubtitleStyle 实例" in error


def test_missing_layout_still_rechecks_with_a_real_style(tmp_path, patched):
    """没有 layout.json 时也要能用 A 的真 SubtitleStyle 复核（原来是 dict 崩掉）。"""
    result = make_task(tmp_path, layout=None, counts={})
    report = V.verify(result)
    layout_item = item(by_category(report, "断句与标点"), "A 的排版复核")
    assert layout_item["status"] == "passed"
    assert "已按 A 的规则重算" in layout_item["detail"]


def test_no_media_size_marks_layout_untested(tmp_path, monkeypatch):
    result = make_task(tmp_path, layout=None, counts={})
    blind = dict(GOOD_INPUT)
    blind.pop("width")
    blind.pop("height")
    result["input_media"] = {key: value for key, value in result["input_media"].items()
                             if key not in ("width", "height")}
    monkeypatch.setattr(V, "_probe_media", lambda path: (dict(blind, path=str(path)), None))
    monkeypatch.setattr(V, "_decode_media", lambda path, duration: ("passed", "整片解码无错误"))
    report = V.verify(result)
    layout_item = item(by_category(report, "断句与标点"), "A 的排版复核")
    assert layout_item["status"] == "not_tested"
    assert "没有可用的排版样式" in layout_item["detail"]


def test_srt_delivery_mismatch_fails_output_completeness(tmp_path, patched):
    """SRT 与清单时间差 0.1 秒：字幕准确可能仍通过，但"输出完整"必须失败。"""
    manifest = [dict(MANIFEST[0], start=0.6, end=2.1), dict(MANIFEST[1])]
    report = V.verify(make_task(tmp_path, counts={}, manifest=manifest))
    output = by_category(report, "输出完整")
    srt_item = item(output, "SRT 可交付")
    assert srt_item["status"] == "failed"
    assert "起止时间" in srt_item["detail"]
    assert output["status"] == "failed"


def test_negative_start_fails_timeline(tmp_path, patched):
    manifest = [dict(MANIFEST[0], start=-0.5), dict(MANIFEST[1])]
    report = V.verify(make_task(tmp_path, counts={}, manifest=manifest))
    order = item(by_category(report, "同步与时间轴"), "时间轴顺序")
    assert order["status"] == "failed"
    assert "为负" in order["detail"]


def test_incomplete_c_counts_are_not_treated_as_zero(tmp_path, patched):
    task = make_task(tmp_path, counts=None)
    (tmp_path / "task" / "subtitle_report.json").write_text(
        json.dumps({"validation": {"counts": {"reading_speed_over": 0}, "ok": True}}),
        encoding="utf-8")
    task["subtitle_report"] = str(tmp_path / "task" / "subtitle_report.json")
    report = V.verify(task)
    segmentation = by_category(report, "断句与标点")
    assert item(segmentation, "C 的规则报告")["status"] == "partial"
    assert item(segmentation, "硬错误计数")["status"] == "not_tested"
    assert "缺失字段不当 0 处理" in item(segmentation, "C 的规则报告")["detail"]


def test_summary_never_counts_untested_as_passed(tmp_path, patched, monkeypatch):
    def make_untested(category):
        return lambda result, ctx: V._category(category, [V._item("证据", "not_tested", "没有核对")])

    for name, category in zip(
            ("_check_subtitles", "_check_segmentation", "_check_timeline",
             "_check_visual", "_check_output", "_check_speed"), CHECK_CATEGORIES):
        monkeypatch.setattr(V, name, make_untested(category))
    report = V.verify(make_task(tmp_path, counts={}))
    assert all(check["status"] == "not_tested" for check in report["checks"])
    assert "6 类中 0 类通过" in report["summary"]
    assert "6 类未测" in report["summary"]


def test_speed_ratio_is_record_only(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    result["elapsed_seconds"] = 1000.0
    report = V.verify(result)
    ratio = item(by_category(report, "速度与可靠性"), "单次耗时倍数")
    assert ratio["status"] == "passed"
    assert "只记录" in ratio["detail"]


# --------------------------------------------------------------------------- #
# 9. Phase 2 新增自检项（ASS 交付、编辑重烧字幕一致、多预设排版复核）
# --------------------------------------------------------------------------- #
def test_ass_delivery_passes_and_skips_badge_shadow_chapter(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    ass_path = Path(result["task_dir"]) / "render.ass"
    ass_path.write_text(
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:01.80,Chapter,,0,0,0,,开场章节卡\n"
        "Dialogue: 0,0:00:00.50,0:00:02.00,RoleAShadow,,0,0,0,,第一句话。\n"
        "Dialogue: 1,0:00:00.50,0:00:02.00,RoleA,,0,0,0,,{\\fad(120,0)}第一句话。\n"
        "Dialogue: 2,0:00:00.50,0:00:03.00,Badge,,0,0,0,,01 重点\n"
        "Dialogue: 1,0:00:02.20,0:00:04.00,RoleA,,0,0,0,,第二句话。\n",
        encoding="utf-8",
    )
    result["subtitle_asset"] = str(ass_path)
    report = V.verify(result)
    ass_item = item(by_category(report, "输出完整"), "ASS 字幕可交付")
    assert ass_item["status"] == "passed"
    assert "2 条" in ass_item["detail"]


def test_ass_delivery_mismatch_fails(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    ass_path = Path(result["task_dir"]) / "render.ass"
    ass_path.write_text(
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 1,0:00:00.50,0:00:02.00,RoleA,,0,0,0,,改过的第一句。\n"
        "Dialogue: 1,0:00:02.20,0:00:04.00,RoleA,,0,0,0,,第二句话。\n",
        encoding="utf-8",
    )
    result["subtitle_asset"] = str(ass_path)
    report = V.verify(result)
    output = by_category(report, "输出完整")
    assert item(output, "ASS 字幕可交付")["status"] == "failed"
    assert output["status"] == "failed"


def test_reburn_delivery_checks_edited_subtitles(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    cfg = Path(result["task_dir"]) / "effective_config.json"
    cfg.write_text(
        json.dumps({"options": {"reburn_task": "a" * 32, "edited_subtitles": MANIFEST}}),
        encoding="utf-8",
    )
    report = V.verify(result)
    assert item(by_category(report, "输出完整"), "编辑重烧字幕一致")["status"] == "passed"

    wrong = [dict(MANIFEST[0], text="没生效的修改。"), dict(MANIFEST[1])]
    cfg.write_text(
        json.dumps({"options": {"reburn_task": "a" * 32, "edited_subtitles": wrong}}),
        encoding="utf-8",
    )
    report_bad = V.verify(result)
    output_bad = by_category(report_bad, "输出完整")
    assert item(output_bad, "编辑重烧字幕一致")["status"] == "failed"
    assert output_bad["status"] == "failed"


def test_multi_preset_layout_recheck_runs_all_presets(tmp_path, patched):
    report = V.verify(make_task(tmp_path, counts={}))
    seg = by_category(report, "断句与标点")
    multi = item(seg, "多预设排版复核")
    assert multi["status"] == "passed"
    assert "4 个预设" in multi["detail"]


def test_srt_number_gap_is_reported(tmp_path, patched):
    srt = SRT.replace("\n2\n", "\n3\n")
    result = make_task(tmp_path, counts={}, srt_text=srt)
    report = V.verify(result)
    timeline = by_category(report, "同步与时间轴")
    assert item(timeline, "SRT 编号连续")["status"] == "failed"
    output = by_category(report, "输出完整")
    assert item(output, "SRT 可交付")["status"] == "failed"


def test_hidden_subtitle_row_is_not_required_in_srt(tmp_path, patched):
    manifest = [
        {"index": 1, "start": 0.5, "end": 2.0, "text": "第一句话。"},
        {"index": 2, "start": 2.2, "end": 3.0, "text": ""},
        {"index": 3, "start": 3.2, "end": 4.0, "text": "第二句话。"},
    ]
    srt = "1\n00:00:00,500 --> 00:00:02,000\n第一句话。\n\n2\n00:00:03,200 --> 00:00:04,000\n第二句话。\n"
    result = make_task(tmp_path, counts={}, manifest=manifest, srt_text=srt)
    cfg = Path(result["task_dir"]) / "effective_config.json"
    cfg.write_text(json.dumps({"options": {"allow_empty_subtitles": True}}), encoding="utf-8")
    report = V.verify(result)
    assert item(by_category(report, "字幕准确"), "SRT 与清单一致")["status"] == "passed"
    assert item(by_category(report, "输出完整"), "SRT 可交付")["status"] == "passed"


def test_all_hidden_subtitles_allow_empty_srt(tmp_path, patched):
    manifest = [
        {"index": 1, "start": 0.5, "end": 2.0, "text": ""},
        {"index": 2, "start": 2.2, "end": 4.0, "text": ""},
    ]
    result = make_task(tmp_path, counts={}, manifest=manifest, srt_text="")
    cfg = Path(result["task_dir"]) / "effective_config.json"
    cfg.write_text(json.dumps({"options": {"allow_empty_subtitles": True}}), encoding="utf-8")
    report = V.verify(result)
    assert item(by_category(report, "字幕准确"), "SRT 可解析")["status"] == "passed"
    assert item(by_category(report, "同步与时间轴"), "SRT 与清单时间一致")["status"] == "passed"
    assert item(by_category(report, "输出完整"), "成片与字幕文件")["status"] == "passed"
    assert item(by_category(report, "输出完整"), "SRT 可交付")["status"] == "passed"


def test_plan_duration_includes_speed_transitions_and_opening_card(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    patched.setattr(V, "_probe_media", fake_media(dict(GOOD_OUTPUT, duration=4.2)))
    cfg = Path(result["task_dir"]) / "effective_config.json"
    cfg.write_text(json.dumps({"options": {"chapters": "00:00 开场"}}), encoding="utf-8")
    result["plan"] = {
        "segments": [
            {"start": 0.0, "end": 4.0, "speed": 2.0, "out_start": 0.0, "out_end": 2.0},
            {"start": 5.2, "end": 7.2, "speed": 2.0, "out_start": 2.0, "out_end": 3.0},
        ]
    }
    result["expected_duration"] = 3.0
    report = V.verify(result)
    duration = item(by_category(report, "输出完整"), "时长与删段一致")
    assert duration["status"] == "passed", duration
    assert "1.200" in duration["detail"]
    assert item(by_category(report, "同步与时间轴"), "剪后时间轴一致")["status"] == "passed"


def test_all_hidden_with_opening_chapter_does_not_add_intro(tmp_path, patched):
    manifest = [{"index": 1, "start": 0.5, "end": 2.0, "text": ""}]
    result = make_task(tmp_path, counts={}, manifest=manifest, srt_text="")
    cfg = Path(result["task_dir"]) / "effective_config.json"
    cfg.write_text(json.dumps({"options": {"allow_empty_subtitles": True,
                                           "chapters": "00:00 开场"}}), encoding="utf-8")
    report = V.verify(result)
    duration = item(by_category(report, "输出完整"), "时长与删段一致")
    assert duration["status"] == "passed", duration
    assert "1.200" not in duration["detail"]


def test_reburn_intro_padded_does_not_double_intro(tmp_path, patched):
    result = make_task(tmp_path, counts={})
    padded = Path(result["task_dir"]) / "intro_padded.mp4"
    padded.write_bytes(b"\x00" * 4096)
    result["clean_source"] = str(padded)
    padded_output = dict(GOOD_OUTPUT, duration=27.831125)

    def probe(path):
        if str(path).endswith(("final.mp4", "intro_padded.mp4")):
            return dict(padded_output, path=str(path)), None
        return dict(GOOD_INPUT, path=str(path)), None

    patched.setattr(V, "_probe_media", probe)
    cfg = Path(result["task_dir"]) / "effective_config.json"
    cfg.write_text(json.dumps({"options": {"chapters": "00:00 开场",
                                           "reburn_task": "a" * 32}}), encoding="utf-8")
    report = V.verify(result)
    duration = item(by_category(report, "输出完整"), "时长与删段一致")
    assert duration["status"] == "passed", duration
    assert "已含开场" in duration["detail"]
