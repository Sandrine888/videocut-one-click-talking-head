"""D 模块（render/effects.py）单元测试 —— PRD AC1/AC2 的机械检查 + v1.2 接口契约。"""

from pathlib import Path
import json
import re
import subprocess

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
                      "valid", "fit", "highlight_meta"}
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


def test_english_line_uses_english_character_budget(tmp_path):
    tpl = fx.load_template()
    segs = [{"start": 0.0, "end": 3.0, "text": "A" * 40}]
    subs = _save_reload(fx.build_ass(segs, tpl, [], True), tmp_path, "en.ass")
    assert _plain(subs[0].text) == "A" * 40


def test_manual_text_is_not_rewrapped_or_capped(tmp_path):
    tpl = fx.load_template({"manual_text": True})
    lines = ["测" * 60, "A" * 120, "第三行", "第四行"]
    segs = [{"start": 0.0, "end": 3.0, "text": "\n".join(lines)}]
    subs = _save_reload(fx.build_ass(segs, tpl, [], True), tmp_path, "manual.ass")
    assert _plain(subs[0].text) == "\\N".join(lines)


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


# ---------------------------------------------------------------------------
# v1.5 多预设尊重（角标时长封顶 / accent_terms 选词）+ 高亮元数据 + B 契约回归
# ---------------------------------------------------------------------------

def _body(subs):
    return [e for e in subs if e.style != "Badge"]


def _badges(subs):
    return [e for e in subs if e.style == "Badge"]


LONG_CHAPTERS = [{"start": 0.0, "label": "开场"},
                 {"start": 6.5, "label": "第2节"},
                 {"start": 12.0, "label": "结尾章"}]


def test_badge_capped_by_chapter_badge_ms():
    """角标不再占满整章/拖到片尾：时长封顶到 A 模板 chapter_badge_ms（B 契约）。"""
    tpl = fx.load_template({"chapter_badge_ms": 900})
    subs = fx.build_ass(fx.DEMO_SEGMENTS, tpl, LONG_CHAPTERS, effects_on=True)
    badges = _badges(subs)
    assert len(badges) == len(LONG_CHAPTERS)
    for ch, b in zip(LONG_CHAPTERS, badges):
        assert b.start == round(ch["start"] * 1000)
        assert 0 < b.end - b.start <= 900 + 5


def test_badge_default_1200_and_last_chapter_beyond_video():
    tpl = fx.load_template()
    subs = fx.build_ass(fx.DEMO_SEGMENTS, tpl, [{"start": 20.0, "label": "超出片尾"}])
    badges = _badges(subs)
    assert len(badges) == 1  # v1.5：每章恒 1 个角标，不再因超出 last_end 被丢弃
    assert 1200 - 5 <= badges[0].end - badges[0].start <= 1200 + 5


def test_badge_count_kept_on_tiny_chapter_gap():
    subs = fx.build_ass(fx.DEMO_SEGMENTS, fx.load_template(),
                        [{"start": 7.0, "label": "A"}, {"start": 7.0005, "label": "B"}])
    assert len(_badges(subs)) == 2  # 章节间隔再小也不掉角标（防 chapter_count_changed）


def test_accent_terms_list_order_first():
    """预设词表按列表顺序取词（与 A 的 _accent_span 口径一致），非出现位置优先。"""
    segs = [{"index": 1, "start": 0.0, "end": 2.0, "text": "先看30%再看效率"}]
    tpl = fx.load_template({"accent_terms": ["效率", "30%"]})
    assert fx.highlight_metadata(segs, tpl)[0]["highlight_word"] == "效率"
    ev = _body(fx.build_ass(segs, tpl))[0]
    m = re.search(r"\\c&H00FFFF&}([^{}]*)", ev.text)
    assert m and m.group(1) == "效率"


def test_accent_terms_no_number_fallback_but_legacy_keeps_it():
    segs = [{"index": 1, "start": 0.0, "end": 2.0, "text": "提升了 30% 的效率"}]
    tpl = fx.load_template({"accent_terms": ["API", "SDK"]})
    assert fx.highlight_metadata(segs, tpl)[0]["highlight_word"] is None
    # 未配置词表时维持 v1.0–v1.4 行为：样例词表 -> 数字兜底
    assert fx.highlight_metadata(segs)[0]["highlight_word"] == "30%"


@pytest.mark.parametrize("bad", [["", "x"], [3], "API", {"a": 1}])
def test_accent_terms_bad_input_is_input_error(bad):
    with pytest.raises(fx.InputError):
        fx.highlight_metadata(fx.DEMO_SEGMENTS, fx.load_template({"accent_terms": bad}))


@pytest.mark.parametrize("bad", [0, -5, "1200", True])
def test_badge_ms_bad_input_is_input_error(bad):
    with pytest.raises(fx.InputError):
        fx.build_ass(fx.DEMO_SEGMENTS, fx.load_template({"chapter_badge_ms": bad}),
                     [{"start": 0.0, "label": "A"}])


def test_ass_embeds_highlights_matching_rendered_tags(tmp_path):
    """ASS 内嵌 D-Highlights == highlight_metadata == 画面实际高亮词。"""
    tpl = fx.load_template({"accent_terms": ["效率", "FunASR", "SRT"]})
    subs = fx.build_ass(fx.DEMO_SEGMENTS, tpl, fx.DEMO_CHAPTERS, effects_on=True)
    reloaded = _save_reload(subs, tmp_path)
    embedded = json.loads(reloaded.info["D-Highlights"])
    assert embedded == fx.highlight_metadata(fx.DEMO_SEGMENTS, tpl)
    for meta, ev in zip(embedded, _body(reloaded)):
        hl = meta["highlight_word"]
        if hl is None:
            assert "&H00FFFF&" not in ev.text
        else:
            m = re.search(r"\\c&H00FFFF&}([^{}]*)", ev.text)
            assert m and m.group(1) == hl


def test_render_ass_meta_path(tmp_path):
    fx.render_ass(fx.DEMO_SEGMENTS, None, fx.DEMO_CHAPTERS,
                  str(tmp_path / "d_raw.ass"), meta_path=str(tmp_path / "hl.json"))
    data = json.loads((tmp_path / "hl.json").read_text(encoding="utf-8"))
    assert data["owner"] == "D" and len(data["highlights"]) == len(fx.DEMO_SEGMENTS)
    fx.render_ass(fx.DEMO_SEGMENTS, None, None, str(tmp_path / "n.ass"),
                  effects_on=False, meta_path=str(tmp_path / "n.json"))
    nd = json.loads((tmp_path / "n.json").read_text(encoding="utf-8"))
    assert all(h["highlight_word"] is None for h in nd["highlights"])


# --- 模拟 B 的 team_adapters.build_d_effects 校验口径（不依赖 B 文件在场） ---

PRESETS = {
    # A 计划的 4 套预设的代表性字段形态（颜色按 &HAABBGGRR）
    "default":    {"primary": "&H00FFFFFF", "outline": "&H00000000",
                   "highlight": "&H00FFDA96", "fade": 120, "badge_ms": 1200},
    "bold_short": {"primary": "&H00FFFFFF", "outline": "&H00101010",
                   "highlight": "&H0000E5FF", "fade": 90, "badge_ms": 1500},
    "clean_box":  {"primary": "&H00F2F2F2", "outline": "&H00000000",
                   "highlight": "&H009CDCFE", "fade": 150, "badge_ms": 1000},
    "minimal":    {"primary": "&H00E8E8E8", "outline": "&H00202020",
                   "highlight": "&H00A0F0A0", "fade": 80, "badge_ms": 800},
}


def _preset_template(name, orient):
    p = PRESETS[name]
    return fx.load_template({
        "orientation": orient,
        "colors": {"primary": p["primary"], "outline": p["outline"],
                   "highlight": p["highlight"]},
        "effects": {"fade_in_ms": p["fade"]},
        "accent_terms": ["效率", "FunASR"],
        "chapter_badge_ms": p["badge_ms"],
    })


def _assert_b_contract(subs, segments, tpl):
    """复刻 build_d_effects 的 text/timing/fade/highlight/badge 契约检查。"""
    body, badges = _body(subs), _badges(subs)
    assert len(body) == len(segments)
    fade = tpl["effects"]["fade_in_ms"]
    hl = tpl["colors"]["highlight"][-6:].upper()
    for seg, ev in zip(segments, body):
        assert _plain(ev.text) == seg["text"]
        assert abs(ev.start - round(seg["start"] * 1000)) <= 5
        assert abs(ev.end - round(seg["end"] * 1000)) <= 5
        assert re.findall(r"\\fad\((\d+),(\d+)\)", ev.text) == [(str(fade), "0")]
        colors = re.findall(r"\\(?:1?c)&H([0-9A-Fa-f]+)&", ev.text)
        assert len(colors) <= 2
        assert sum(c[-6:].upper() == hl for c in colors) <= 1
    assert len(badges) == len(LONG_CHAPTERS)
    cap = tpl["chapter_badge_ms"] + 5
    for ch, b in zip(LONG_CHAPTERS, badges):
        assert _plain(b.text) == ch["label"]
        assert abs(b.start - round(ch["start"] * 1000)) <= 5
        assert b.end - b.start <= cap


@pytest.mark.parametrize("orient", ["portrait", "landscape"])
@pytest.mark.parametrize("name", list(PRESETS))
def test_presets_pass_simulated_b_contract(name, orient):
    tpl = _preset_template(name, orient)
    subs = fx.build_ass(fx.DEMO_SEGMENTS, tpl, LONG_CHAPTERS, effects_on=True)
    _assert_b_contract(subs, fx.validate_segments(fx.DEMO_SEGMENTS), tpl)


_SKIP_FFMPEG = pytest.mark.skipif(
    not __import__("shutil").which("ffmpeg"), reason="需要 ffmpeg")


@_SKIP_FFMPEG
def test_render_e2e_blurpad_preset_no_drift(tmp_path):
    """横转竖 blurpad × 预设：烧录无遮挡、时长零漂移、元数据落盘。"""
    src = tmp_path / "wide.mp4"
    fx._make_test_video(src, "landscape", seconds=12)
    src_dur = fx._ffprobe_duration(str(src))
    tpl = _preset_template("clean_box", "portrait")
    res = fx.render(str(src), fx.DEMO_SEGMENTS, tpl, LONG_CHAPTERS,
                    out_dir=str(tmp_path / "blur"), orientation="portrait",
                    run_check=True, fit="blurpad")
    assert res.fit["mode"] == "blurpad" and res.fit["subject_kept"]
    assert res.valid and all(v == 0 for v in res.checks.values())  # 挡脸/贴边/超两行 = 0
    assert res.highlight_meta and Path(res.highlight_meta).exists()
    assert json.loads(Path(res.highlight_meta).read_text(encoding="utf-8"))["highlights"]
    out_dur = fx._ffprobe_duration(res.mp4_light)
    assert abs(out_dur - src_dur) < 0.05  # 无时长漂移
    _assert_b_contract(pysubs2.load(res.ass_light, encoding="utf-8"),
                       fx.validate_segments(fx.DEMO_SEGMENTS), tpl)


@pytest.mark.parametrize("mode", ["pad", "auto"])
@_SKIP_FFMPEG
def test_render_e2e_fit_modes(tmp_path, mode):
    src = tmp_path / "wide.mp4"
    fx._make_test_video(src, "landscape", seconds=4)
    res = fx.render(str(src), fx.DEMO_SEGMENTS[:2], None, [],
                    out_dir=str(tmp_path / mode), orientation="portrait",
                    run_check=False, fit=mode)
    assert res.fit["mode"] == "pad" and res.fit["subject_kept"]
    assert res.highlight_meta and Path(res.highlight_meta).name == "d_highlights.json"
    assert abs(fx._ffprobe_duration(res.mp4_light)
               - fx._ffprobe_duration(str(src))) < 0.05

# ---------------------------------------------------- 05 转场（默认硬切可对照）
def test_transition_plan_defaults_to_hard_cut():
    plan = fx.transition_plan([10, 10, 10])
    assert plan["mode"] == "cut" and plan["overlaps"] == [0.0, 0.0]
    assert plan["total_overlap"] == 0.0


def test_transition_plan_clamps_and_shortens():
    assert fx.transition_plan([10, 10], "crossfade")["fade_ms"] == 200
    assert fx.transition_plan([10, 10], "crossfade", fade_ms=500)["fade_ms"] == 250
    assert fx.transition_plan([10, 10], "crossfade", fade_ms=50)["fade_ms"] == 120
    # 0.12s 短片段：0.4*0.12=48ms 低于最短叠化 → 该点回退硬切并记录
    plan = fx.transition_plan([10, 0.12, 10], "crossfade")
    assert plan["overlaps"] == [0.0, 0.0] and plan["fallbacks"] == [0, 1]
    mid = fx.transition_plan([10, 0.5, 10], "crossfade")
    assert mid["overlaps"] == [0.2, 0.2]


def test_transition_plan_rejects_bad_input():
    with pytest.raises(fx.InputError):
        fx.transition_plan([5, 5], "dissolve")
    with pytest.raises(fx.InputError):
        fx.transition_plan([5], "crossfade")
    with pytest.raises(fx.InputError):
        fx.transition_plan([5, -1], "crossfade")
    with pytest.raises(fx.InputError):
        fx.transition_plan([5, 5], "crossfade", fade_ms="x")


@_SKIP_FFMPEG
def test_apply_transitions_cut_vs_crossfade(tmp_path):
    clips = []
    for i, secs in enumerate((1, 2, 3), 1):
        clip = tmp_path / f"cl{i}.mp4"
        run = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                              "-f", "lavfi", "-i", f"testsrc2=size=160x120:rate=25:duration={secs}",
                              "-f", "lavfi", "-i", f"sine=frequency={200+i*100}:duration={secs}",
                              "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", clip],
                             check=True)
        clips.append(clip)
    cut = fx.apply_transitions(clips, tmp_path / "cut.mp4")
    assert cut["plan"]["total_overlap"] == 0.0
    assert abs(fx._ffprobe_duration(cut["video"]) - 6.0) < 0.15
    xf = fx.apply_transitions(clips, tmp_path / "xf.mp4", "crossfade")
    # 每个拼接点重叠只扣一次：6.0 - 0.4 ≈ 5.6
    assert abs(fx._ffprobe_duration(xf["video"]) - (6.0 - xf["plan"]["total_overlap"])) < 0.2
    with pytest.raises(fx.InputError):
        fx.apply_transitions([tmp_path / "missing.mp4", clips[1]], tmp_path / "x.mp4")


# ------------------------------------------- 15 字幕动效（关闭可完整移除）
def _render_ass_tmp(tmp_path, segments, template=None):
    out = fx.render_ass(segments, template=template, out_path=tmp_path / "a.ass")
    return pysubs2.load(str(out), encoding="utf-8")


def _seg(start, end, text="今天聊聊 FunASR 的用法。", **kw):
    return dict(index=1, start=start, end=end, text=text, **kw)


def test_fade_default_is_cue_in_only(tmp_path):
    events = _render_ass_tmp(tmp_path, [_seg(0, 5)])
    assert re.findall(r"\\fad\((\d+),(\d+)\)", events[0].text) == [("100", "0")]


def test_fade_off_is_not_reenabled_by_clamp(tmp_path):
    events = _render_ass_tmp(tmp_path, [_seg(0, 5)], {"effects": {"fade_in_ms": 0}})
    assert "\\fad" not in events[0].text  # 0=关闭，不被 80ms 下限钳制重启


def test_fade_out_opt_in_and_clamped(tmp_path):
    events = _render_ass_tmp(tmp_path, [_seg(0, 5)],
                             {"effects": {"fade_in_ms": 100, "fade_out_ms": 80}})
    assert re.findall(r"\\fad\((\d+),(\d+)\)", events[0].text) == [("100", "80")]
    events = _render_ass_tmp(tmp_path, [_seg(0, 5)],
                             {"effects": {"fade_in_ms": 100, "fade_out_ms": 50}})
    assert re.findall(r"\\fad\((\d+),(\d+)\)", events[0].text) == [("100", "80")]


def test_short_cue_gets_shorter_animation(tmp_path):
    tpl = {"effects": {"fade_in_ms": 120}, "short_cue_s": 1.5}
    events = _render_ass_tmp(tmp_path, [_seg(0, 0.3, "短句。")], tpl)
    assert re.findall(r"\\fad\((\d+),(\d+)\)", events[0].text) == [("90", "0")]
    # 未开启 short_cue_s 时保持模板值——B 的 fade_changed 契约逐字匹配 \fad(in,0)
    events = _render_ass_tmp(tmp_path, [_seg(0, 0.3, "短句。")], {"effects": {"fade_in_ms": 120}})
    assert re.findall(r"\\fad\((\d+),(\d+)\)", events[0].text) == [("120", "0")]


def test_highlight_at_splits_once_static_fallback(tmp_path):
    events = _render_ass_tmp(tmp_path, [_seg(0, 6, highlight_at=3.0)])
    assert len(events) == 2
    assert events[0].end == 3000 and "\\c&H" not in events[0].text
    assert events[1].start == 3000 and events[1].text.count("\\c&H") == 2  # 上色+回色各一次
    for bad in (9.0, -1.0, None, "x"):
        kw = {} if bad is None or isinstance(bad, str) else dict(highlight_at=bad)
        if isinstance(bad, str):
            with pytest.raises(fx.InputError):
                fx.validate_segments([_seg(0, 6, highlight_at=bad)])
            continue
        static = _render_ass_tmp(tmp_path, [_seg(0, 6, **kw)])
        assert len(static) == 1 and static[0].text.count("\\c&H") == 2  # 词级时间不可靠→静态高亮


def test_effects_off_removes_all_animation(tmp_path):
    out = fx.render_ass([_seg(0, 5)], template=None, out_path=tmp_path / "b.ass",
                        effects_on=False)
    text = pysubs2.load(str(out), encoding="utf-8")[0].text
    assert "\\fad" not in text and "\\1c" not in text


# ---------------------------------------------------------------- D-1 中文数字高亮
def test_pick_highlight_chinese_numeral_with_measure():
    assert fx.pick_highlight_word("我们走访了十二个社区") == "十二个"
    assert fx.pick_highlight_word("收回十二份调查材料") == "十二份"
    assert fx.pick_highlight_word("坚持了三十天") == "三十天"


def test_pick_highlight_chinese_numeral_needs_measure():
    for text in ("一切都会好的", "是否可行", "第三阶段", "一二三四"):
        assert fx.pick_highlight_word(text) is None, text


def test_pick_highlight_digits_beat_chinese_numerals():
    assert fx.pick_highlight_word("第12个和第 3 项") == "12"


def test_pick_highlight_glossary_beats_chinese_numeral():
    assert fx.pick_highlight_word("十二个社区都用 ASR 转写") == "ASR"


def test_chinese_numeral_highlight_in_ass_and_metadata(tmp_path):
    segs = [_seg(0, 6, text="我们走访了十二个社区。")]
    events = _render_ass_tmp(tmp_path, segs)
    assert "十二个" in events[0].text and "\\c&H" in events[0].text
    meta = fx.highlight_metadata(segs)
    assert meta[0]["highlight_word"] == "十二个"


def test_burn_font_resolves_ui_names(tmp_path):
    assert fx._burn_font("宋体") == "Source Han Serif SC"
    assert fx._burn_font("楷体") == "霞鶩文楷"
    assert fx._burn_font("Arial") == "Arial"
    out = fx.render_ass([_seg(0, 5)], template={"font": {"name": "宋体"}},
                        out_path=tmp_path / "f.ass")
    import pysubs2 as _p
    subs = _p.load(str(out), encoding="utf-8")
    assert subs.styles["Default"].fontname == "Source Han Serif SC"


# ---------------------------------------------------------------- 进阶版动效
def test_quote_float_is_opt_in(tmp_path):
    segs = [_seg(0, 5, text="坚持就是胜利。", quote=True), _seg(6, 10)]
    base = _render_ass_tmp(tmp_path, segs)  # quote_ms 默认 0 → 无 move 标签
    assert "\\move" not in base[0].text
    out = _render_ass_tmp(tmp_path, segs, template={"effects": {"quote_ms": 150}})
    assert r"\move(" in out[0].text and r"\fad(100,0)" in out[0].text
    assert out[0].text.count("\\fad") == 1 and out[0].text.count("\\move") == 1  # 只一组淡入/上浮
    assert "\\move" not in out[1].text  # 非金句条不受影响
    assert len(out) == 2


def test_quote_single_fade_with_highlight_split_and_fade_off(tmp_path):
    # 金句 + 词级时间：合并为单事件，移动不落在分出的半截事件上
    segs = [_seg(0, 5, text="FunASR 坚持就是胜利。", quote=True, highlight_at=2.0)]
    out = _render_ass_tmp(tmp_path, segs, template={"effects": {"quote_ms": 150}})
    assert len(out) == 1
    assert out[0].text.count("\\fad") == 1 and out[0].text.count("\\move") == 1
    # 淡入关闭时金句仍「上浮淡入一次」：借用 quote_ms 作唯一淡入
    off = _render_ass_tmp(tmp_path, segs,
                          template={"effects": {"quote_ms": 150, "fade_in_ms": 0}})
    assert off[0].text.count("\\fad") == 1 and r"\fad(150,0)" in off[0].text
    # 普通字幕不受影响：仍是原有单组淡入
    plain = _render_ass_tmp(tmp_path, [_seg(0, 5, text="FunASR 的用法。")],
                            template={"effects": {"quote_ms": 150, "fade_in_ms": 0}})
    assert len(plain) == 1 and "\\move" not in plain[0].text and "\\fad" not in plain[0].text


def test_quote_ms_clamped_and_validated():
    tpl = fx.load_template({"effects": {"quote_ms": 30}})
    assert tpl["effects"]["quote_ms"] == 80
    assert fx.load_template({"effects": {"quote_ms": 5000}})["effects"]["quote_ms"] == 600
    assert fx.load_template({"effects": {"quote_ms": 0}})["effects"]["quote_ms"] == 0
    with pytest.raises(fx.InputError):
        fx.load_template({"effects": {"quote_ms": True}})
    with pytest.raises(fx.InputError):
        fx.validate_segments([_seg(0, 5, quote="yes")])


def test_transition_push_and_wipe_defaults():
    plan = fx.transition_plan([6, 6, 6], "push")
    assert plan["mode"] == "push" and plan["fade_ms"] == 300
    assert plan["overlaps"] == [0.3, 0.3] and plan["total_overlap"] == 0.6
    plan = fx.transition_plan([6, 6], "wipe", fade_ms=100)  # 钳到下限 250
    assert plan["fade_ms"] == 250
    plan = fx.transition_plan([6, 6], "wipe", fade_ms=900)  # 钳到上限 400
    assert plan["fade_ms"] == 400
    assert fx.TRANSITION_MODES == ("cut", "crossfade", "push", "wipe")


@_SKIP_FFMPEG
def test_apply_transitions_push_shortens_once(tmp_path):
    clips = []
    for i, d in enumerate((2, 3)):
        c = tmp_path / f"c{i}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        f"testsrc=size=320x240:rate=25:duration={d}",
                        "-f", "lavfi", "-i", f"sine=frequency={300+i*100}:duration={d}",
                        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
                        "-shortest", str(c)], check=True, capture_output=True)
        clips.append(c)
    res = fx.apply_transitions(clips, tmp_path / "push.mp4", "push", 300)
    assert abs(res["duration"] - (5 - 0.3)) < 0.15
    assert res["plan"]["overlaps"] == [0.3]


