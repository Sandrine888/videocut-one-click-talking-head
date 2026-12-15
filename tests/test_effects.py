"""D 模块（render/effects.py）单元测试 —— PRD AC1/AC2 的机械检查 + v1.2 接口契约。"""

from pathlib import Path
import re

import pysubs2
import pytest

from videocut.render import effects as fx


def test_pick_highlight_glossary_first():
    assert fx.pick_highlight_word("今天聊聊 FunASR 的用法。") == "FunASR"


def test_pick_highlight_number_fallback():
    assert fx.pick_highlight_word("这个功能提升了 30% 的效率。") == "30%"


def test_pick_highlight_none():
    assert fx.pick_highlight_word("我们下期再见。") is None


def test_pick_highlight_earliest_term_wins():
    # 两个术语都在时取最先出现的
    assert fx.pick_highlight_word("先说 ASS 再说 SRT") == "ASS"


def test_fade_clamp():
    tpl = fx._deep_merge(fx.DEFAULT_TEMPLATE, {"effects": {"fade_in_ms": 500}})
    # load_template 需要文件，这里直接验证钳制逻辑入口
    import json, tempfile, os
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(tpl, f)
        p = f.name
    try:
        loaded = fx.load_template(p)
        assert loaded["effects"]["fade_in_ms"] == 150
    finally:
        os.unlink(p)


def _events(subs):
    return [e for e in subs if e.style == "Default"]


def test_build_ass_fade_and_highlight_counts():
    tpl = fx.load_template()
    subs = fx.build_ass(fx.DEMO_SEGMENTS, tpl, fx.DEMO_CHAPTERS, effects_on=True)
    segs = _events(subs)
    assert len(segs) == len(fx.DEMO_SEGMENTS)
    # AC1: 每条都有 \fad，且 80<=N<=150
    for e in segs:
        m = fx._FAD_RE.search(e.text)
        assert m, e.text
        assert 80 <= int(m.group(1)) <= 150
    # AC2: 每条高亮标签 <=1
    hl_tag = "{\\c" + fx._inline_color(tpl["colors"]["highlight"]) + "}"
    for e in segs:
        assert e.text.count(hl_tag) <= 1


def test_noeffects_has_no_tags_and_same_timeline():
    tpl = fx.load_template()
    on = fx.build_ass(fx.DEMO_SEGMENTS, tpl, fx.DEMO_CHAPTERS, effects_on=True)
    off = fx.build_ass(fx.DEMO_SEGMENTS, tpl, fx.DEMO_CHAPTERS, effects_on=False)
    on_segs, off_segs = _events(on), _events(off)
    # AC4: 时间轴逐条一致
    assert [(e.start, e.end) for e in on_segs] == [(e.start, e.end) for e in off_segs]
    for e in off_segs:
        assert "\\fad" not in e.text and "\\c" not in e.text
    # 无动效版没有角标
    assert not any(e.style == "Badge" for e in off)
    assert any(e.style == "Badge" for e in on)


def test_badge_shrink_when_speaking():
    tpl = fx.load_template()
    subs = fx.build_ass(fx.DEMO_SEGMENTS, tpl, fx.DEMO_CHAPTERS, effects_on=True)
    badges = [e for e in subs if e.style == "Badge"]
    assert len(badges) == len(fx.DEMO_CHAPTERS)
    # demo 中两个章节都与说话时段重叠 -> 都带缩小标签
    for b in badges:
        assert "\\fs" in b.text and "\\1a&H80&" in b.text


def test_wrap_max_two_lines_demo():
    tpl = fx.load_template()
    for seg in fx.DEMO_SEGMENTS:
        lines = fx.wrap_text(seg["text"], tpl["chars_per_line"]["portrait"][1])
        assert len(lines) <= 2


# ---------------------------------------------------------------------------
# v1.2 跨模块接口契约（docs/D模块_接口契约.md）
# ---------------------------------------------------------------------------

def test_error_hierarchy():
    assert issubclass(fx.InputError, (fx.EffectsError, ValueError))
    assert issubclass(fx.MediaError, (fx.EffectsError, RuntimeError))
    assert issubclass(fx.RenderError, (fx.EffectsError, RuntimeError))


def test_validate_segments_normalizes():
    segs = fx.validate_segments([{"start": 0, "end": 1.5, "text": " 你好 "}])
    assert segs == [{"index": 1, "start": 0.0, "end": 1.5, "text": "你好"}]


@pytest.mark.parametrize("bad", [
    [],
    "not-a-list",
    [{}],                                                     # 缺 start/end/text
    [{"start": 2.0, "end": 2.0, "text": "a"}],                # end == start
    [{"start": -1.0, "end": 2.0, "text": "a"}],               # 负时间
    [{"start": 1.0, "end": 2.0, "text": ""}],                 # 空文本
    [{"start": "1.0", "end": 2.0, "text": "a"}],              # 时间类型错
    [{"index": 1.5, "start": 0.0, "end": 1.0, "text": "a"}],  # index 非整数
])
def test_validate_segments_errors(bad):
    with pytest.raises(fx.InputError):
        fx.validate_segments(bad)


def test_validate_chapters():
    assert fx.validate_chapters(None) == []
    assert fx.validate_chapters([]) == []
    with pytest.raises(fx.InputError):
        fx.validate_chapters([{"start": 5.0, "label": "b"}, {"start": 1.0, "label": "a"}])  # 非递增
    with pytest.raises(fx.InputError):
        fx.validate_chapters([{"start": 1.0}])  # 缺 label
    with pytest.raises(fx.InputError):
        fx.validate_chapters([{"start": 1.0, "label": "  "}])  # 空白 label


def test_build_ass_rejects_bad_inputs():
    tpl = fx.load_template()
    with pytest.raises(fx.InputError):
        fx.build_ass([{"start": 1.0, "end": 2.0}], tpl)          # 缺 text
    with pytest.raises(fx.InputError):
        fx.build_ass(fx.DEMO_SEGMENTS, tpl, [{"start": -1, "label": "x"}])
    with pytest.raises(fx.InputError):
        fx.build_ass(fx.DEMO_SEGMENTS, "not-a-dict")


def test_load_template_accepts_dict_and_validates(tmp_path):
    tpl = fx.load_template({"effects": {"fade_in_ms": 999}})
    assert tpl["effects"]["fade_in_ms"] == 150  # 钳制
    assert fx.load_template({"orientation": "landscape"})["orientation"] == "landscape"
    with pytest.raises(fx.InputError):
        fx.load_template({"orientation": "square"})
    with pytest.raises(fx.InputError):
        fx.load_template({"effects": {"fade_in_ms": "fast"}})
    with pytest.raises(fx.InputError):
        fx.load_template(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(fx.InputError):
        fx.load_template(str(bad))


def test_render_ass_returns_existing_path(tmp_path):
    out = tmp_path / "sub" / "x.ass"
    p = fx.render_ass(fx.DEMO_SEGMENTS, fx.DEFAULT_TEMPLATE,
                      fx.DEMO_CHAPTERS, out_path=str(out))
    assert p == str(out) and Path(p).exists()
    subs = pysubs2.load(str(out), encoding="utf-8")
    assert len([e for e in subs if e.style == "Default"]) == len(fx.DEMO_SEGMENTS)
    assert any(e.style == "Badge" for e in subs)


def test_render_media_error_missing_video():
    with pytest.raises(fx.MediaError):
        fx.render("Z:/definitely/not/here.mp4", fx.DEMO_SEGMENTS)


def test_burn_errors(tmp_path):
    with pytest.raises(fx.MediaError):
        fx.burn("Z:/nope.mp4", str(tmp_path / "a.ass"), str(tmp_path / "o.mp4"))
    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"not a video")
    with pytest.raises(fx.RenderError):
        fx.burn(str(fake), str(fake), str(tmp_path / "o.mp4"))


def test_render_result_to_dict_shape(tmp_path):
    res = fx.RenderResult(orientation="portrait", video="v.mp4",
                          ass_light="l.ass", ass_noeffects="n.ass",
                          mp4_light="l.mp4", mp4_noeffects="n.mp4",
                          report_path=None, checks={"face_block": 0, "edge_touch": 0, "over_two_lines": 0})
    d = res.to_dict()
    assert set(d) == {"orientation", "video", "ass_light", "ass_noeffects",
                      "mp4_light", "mp4_noeffects", "report_path", "checks",
                      "valid", "fit"}
    assert res.ok and d["checks"]["face_block"] == 0
    # v1.3: 零帧假阳性防护——valid=False 时 ok 必须为 False
    res.valid = False
    assert not res.ok


# ---------------------------------------------------------------------------
# v1.4 横竖屏缩放/裁切（分工说明新版 D：处理缩放、裁切，确保人物不被裁掉）
# ---------------------------------------------------------------------------

def _subject_in_window(plan):
    """断言人物保守区完整落在裁切窗口内。"""
    if plan["crop"] is None:
        return True
    x, y, cw, ch = plan["crop"]
    bx, by, bw, bh = plan["subject_box_px"]
    return x <= bx and x + cw >= bx + bw and y <= by and y + ch >= by + bh


def test_crop_plan_same_aspect_scale_only():
    p = fx.crop_plan(1280, 720, 1920, 1080, "crop")
    assert p["mode"] == "scale" and p["crop"] is None
    assert "crop=" not in p["filter"]
    assert p["subject_kept"]


def test_crop_plan_landscape_to_portrait_keeps_subject():
    # 16:9 -> 4:5：裁切窗宽 45% >= 保守区 38%，安全裁切且居中
    p = fx.crop_plan(1920, 1080, 1080, 1350, "crop")
    assert p["mode"] == "crop" and p["subject_kept"]
    x, y, cw, ch = p["crop"]
    assert (y, ch) == (0, 1080)      # 保全高，只裁宽
    assert cw < 1920                  # 确实裁掉了两侧
    assert x == (1920 - cw) // 2      # 主体已居中时裁切窗口保持居中，不偏移
    assert _subject_in_window(p)
    # 16:9 -> 9:16：裁切窗仅 31.6% < 头肩保守区 38%，auto 自动回退 pad 不切头肩
    auto_916 = fx.crop_plan(1920, 1080, 1080, 1920, "auto")
    assert auto_916["mode"] == "pad" and auto_916["subject_kept"]
    forced_916 = fx.crop_plan(1920, 1080, 1080, 1920, "crop")
    assert not forced_916["subject_kept"]
    # blurpad：柔和模糊背景保留完整头肩画面
    blur = fx.crop_plan(1920, 1080, 1080, 1920, "blurpad")
    assert blur["mode"] == "blurpad" and blur["subject_kept"] and "boxblur=" in blur["filter"]


def test_crop_plan_portrait_to_landscape_keeps_subject():
    # 9:16 -> 4:3：裁切窗高 42.2% >= 保守区 41%，安全裁切且完整包含头肩
    p = fx.crop_plan(1080, 1920, 1440, 1080, "crop")
    assert p["mode"] == "crop" and p["subject_kept"]
    x, y, cw, ch = p["crop"]
    assert (x, cw) == (0, 1080)      # 保全宽，只裁高
    assert y <= p["subject_box_px"][1] and y + ch >= p["subject_box_px"][1] + p["subject_box_px"][3]
    assert _subject_in_window(p)


def test_crop_plan_extreme_ratio_auto_falls_back_to_pad():
    # 超宽 32:9 -> 9:16：保守区比裁切窗口还宽，auto 必须回退黑边而不是裁掉人
    p = fx.crop_plan(3840, 1080, 1080, 1920, "auto")
    assert p["mode"] == "pad" and p["subject_kept"]
    assert "force_original_aspect_ratio=decrease" in p["filter"]
    forced = fx.crop_plan(3840, 1080, 1080, 1920, "crop")
    assert not forced["subject_kept"]   # 显式 crop 不隐瞒风险，由调用方决定


def test_crop_plan_rejects_bad_args():
    for bad in ((0, 1080, 1080, 1920), (1920, 1080, 1080, -1),
                (1920, "1080", 1080, 1920)):
        with pytest.raises(fx.InputError):
            fx.crop_plan(*bad)
    with pytest.raises(fx.InputError):
        fx.crop_plan(1920, 1080, 1080, 1920, "zoom")


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="需要 ffmpeg")
def test_fit_video_convert_and_keep_duration(tmp_path):
    src = tmp_path / "wide.mp4"
    fx._make_test_video(src, "landscape", seconds=3)
    out = tmp_path / "tall.mp4"
    plan = fx.fit_video(str(src), str(out), "portrait", "auto")
    assert plan["mode"] == "pad" and plan["subject_kept"] and out.exists()
    w, h = fx.ffprobe_size(str(out))
    assert (w, h) == (1080, 1920)
    assert abs(fx._ffprobe_duration(str(out)) -
               fx._ffprobe_duration(str(src))) < 0.05  # 时长不变
    assert fx.detect_orientation(str(out)) == "portrait"
    blur_out = tmp_path / "tall_blur.mp4"
    blur_plan = fx.fit_video(str(src), str(blur_out), "portrait", "blurpad")
    assert blur_plan["mode"] == "blurpad" and blur_plan["subject_kept"] and blur_out.exists()
    assert fx.ffprobe_size(str(blur_out)) == (1080, 1920)


def test_fit_video_missing_and_bad_target(tmp_path):
    with pytest.raises(fx.MediaError):
        fx.fit_video("Z:/nope.mp4", str(tmp_path / "o.mp4"), "portrait")
    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"nope")
    with pytest.raises(fx.MediaError):
        fx.fit_video(str(fake), str(tmp_path / "o.mp4"), "portrait")
    with pytest.raises(fx.InputError):
        fx.fit_video(str(fake), str(tmp_path / "o.mp4"), "square")


def test_render_rejects_bad_fit():
    with pytest.raises(fx.InputError):
        fx.render("Z:/nope.mp4", fx.DEMO_SEGMENTS, fit="zoom")


# ---------------------------------------------------------------------------
# v1.3 PRD 验收四项阻塞回归（D分支PRD验收.md 2026-12-01）
# ---------------------------------------------------------------------------

def _plain(text: str) -> str:
    """去特效标签，只留可见文本与 \\N 分行（与 B 的 _plain_ass 口径一致）。"""
    return fx._TAG_RE.sub("", text)


def _save_reload(subs, tmp_path, name="x.ass"):
    p = tmp_path / name
    subs.save(str(p), encoding="utf-8")
    return pysubs2.load(str(p), encoding="utf-8")


def _highlight_tags(text: str) -> int:
    # 真实 ASS 是单反斜杠；此处按文件原文统计，不复现旧测试的双反斜杠口径错误
    return len(re.findall(r"\\(?:1?c)&H00FFFF&", text))


# ---- 阻塞 1：C 的换行与文字保真 ----

def test_srt_two_line_breaks_preserved(tmp_path):
    """C 排好两行的 SRT：行数与文字逐条保留，不得变成三行或丢行。"""
    srt = tmp_path / "b.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:03,200\n大家好，欢迎来到\n我的频道。\n\n"
        "2\n00:00:03,400 --> 00:00:06,100\n也就是生成式人工智能\n它背后就涉及深度的数据安全。\n\n",
        encoding="utf-8",
    )
    segs = fx.segments_from_srt(str(srt))
    assert segs[0]["text"] == "大家好，欢迎来到\\N我的频道。"
    assert segs[1]["text"] == "也就是生成式人工智能\\N它背后就涉及深度的数据安全。"
    tpl = fx.load_template()
    subs = _save_reload(fx.build_ass(segs, tpl, [], True), tmp_path)
    events = _events(subs)
    for src, ev in zip(segs, events):
        assert _plain(ev.text) == src["text"]  # 文字与分行均无损
        assert len(_plain(ev.text).split("\\N")) == 2


def test_api_real_newline_roundtrip(tmp_path):
    """API 传真实换行 \\n：保存重解析后两行都必须在（旧缺陷只剩第一行）。"""
    segs = [{"start": 1.0, "end": 3.0, "text": "第一行。\n第二行。"}]
    tpl = fx.load_template()
    subs = _save_reload(fx.build_ass(segs, tpl, [], True), tmp_path, "nl.ass")
    assert _plain(subs[0].text) == "第一行。\\N第二行。"


def test_over_max_lines_raises_input_error():
    tpl = fx.load_template()
    segs = [{"start": 0.0, "end": 2.0, "text": "\\N".join(["一二三四五六七八九十一二三四五六"] * 3)}]
    with pytest.raises(fx.InputError):
        fx.build_ass(segs, tpl)


# ---- 阻塞 3：跨行重点词高亮标签 ≤1 ----

def test_highlight_word_not_split_across_lines(tmp_path):
    """验收反例：14 个“甲”+FunASR 术语，FunASR 曾被拆两行产生 2 个标签。"""
    tpl = fx.load_template()
    segs = [{"start": 0.0, "end": 2.0, "text": "甲" * 14 + "FunASR用法"}]
    subs = _save_reload(fx.build_ass(segs, tpl, [], True), tmp_path, "hl.ass")
    text = subs[0].text
    assert _highlight_tags(text) <= 1
    lines = _plain(text).split("\\N")
    assert len(lines) <= 2
    assert "FunASR" in lines[1] and "FunASR" not in lines[0]  # 整词挪行，不切开


def test_highlight_dropped_when_crossing_c_linebreak():
    tpl = fx.load_template()
    segs = [{"start": 0.0, "end": 2.0, "text": "聊聊Fun\\NASR的用法"}]
    subs = fx.build_ass(segs, tpl, [], True)
    assert _highlight_tags(subs[0].text) == 0  # 跨 C 分行 -> 放弃高亮而非拆词


def test_all_demo_segments_one_highlight_max(tmp_path):
    tpl = fx.load_template()
    subs = _save_reload(fx.build_ass(fx.DEMO_SEGMENTS, tpl, fx.DEMO_CHAPTERS, True),
                        tmp_path, "demo.ass")
    for ev in _events(subs):
        assert _highlight_tags(ev.text) <= 1


# ---- 阻塞 2：无效媒体不得报告零违规 ----

def test_check_frames_corrupt_video_raises_media_error(tmp_path):
    fake = tmp_path / "broken.mp4"
    fake.write_bytes(b"this is not a video")
    tpl = fx.load_template()
    ass = tmp_path / "s.ass"
    fx.build_ass(fx.DEMO_SEGMENTS, tpl, fx.DEMO_CHAPTERS, True).save(str(ass), encoding="utf-8")
    with pytest.raises(fx.MediaError):
        fx.check_frames(str(fake), str(ass), tpl, str(tmp_path / "r.json"))


def test_check_frames_missing_video_raises_media_error(tmp_path):
    tpl = fx.load_template()
    with pytest.raises(fx.MediaError):
        fx.check_frames("Z:/definitely/not/here.mp4", "x.ass", tpl, str(tmp_path / "r.json"))


# ---- 阻塞 4：错误类型与 CLI 退出码 ----

@pytest.mark.parametrize("bad_tpl", [
    {"effects": None},
    {"colors": None},
    {"safe_area": "8"},
    {"font": [1, 2]},
    {"chars_per_line": {"portrait": None}},
])
def test_load_template_nested_bad_type_is_input_error(bad_tpl):
    with pytest.raises(fx.InputError):
        fx.load_template(bad_tpl)


def test_cli_usage_error_exit_64():
    import subprocess as sp
    import sys
    repo_root = Path(fx.__file__).resolve().parents[2]
    r = sp.run([sys.executable, "-m", "videocut.render.effects", "--no-such-flag"],
               capture_output=True, text=True, encoding="utf-8", errors="replace",
               cwd=str(repo_root))
    assert r.returncode == 64, r.stderr[-300:]