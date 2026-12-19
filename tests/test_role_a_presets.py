import json
import shutil
import subprocess

import pytest

from videocut.media import with_bundled_fonts
from videocut.output.local import SubtitleSegment
from videocut.output.styled import prepare_subtitles
from videocut.subtitle_style import PRESET_NAMES, list_presets, load_style, load_template


@pytest.mark.parametrize("width,height", [(720, 1280), (1280, 720)])
@pytest.mark.parametrize("preset", PRESET_NAMES)
def test_preview_and_burn_share_geometry(tmp_path, width, height, preset):
    style = load_style(width, height, preset=preset)
    line = "测" * style.max_chars
    segments = [SubtitleSegment(1, 0, 1, line + "\n" + line)]
    asset, report = prepare_subtitles(
        segments, {"preset": preset}, tmp_path, dict(width=width, height=height), preserve_lines=True,
    )
    layout = json.loads(report.read_text(encoding="utf-8"))
    assert layout["ok"] and layout["cues"][0]["lines"] == [line, line]
    preview = next(p["preview"] for p in list_presets(width, height) if p["name"] == preset)
    assert layout["preview"] == preview
    assert preview["bottom_px"] == style.bottom_px
    assert (preview["box_opacity"] > 0) == (preset == "clean_box")
    assert preview["accent_color"] == style.accent_color
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required for pixel checks")
    result = subprocess.run([
        "ffmpeg", "-hide_banner", "-f", "lavfi", "-i", f"color=gray:s={width}x{height}:d=1",
        "-vf", with_bundled_fonts(f"ass={asset.name}"), "-frames:v", "1",
        "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ], capture_output=True, check=True, cwd=tmp_path)
    assert preview["font_file"].removesuffix(".otf").encode() in result.stderr
    pixels = result.stdout
    assert len(pixels) == width * height
    visible = pixels.translate(bytes(int(abs(value - pixels[0]) > 8) for value in range(256)))
    assert any(visible)
    assert not any(visible[(height - style.margin_y) * width:])
    for offset in range(0, len(visible), width):
        row = visible[offset:offset + width]
        assert not any(row[:style.margin_x]) and not any(row[-style.margin_x:])


def test_preset_overrides_are_isolated_and_names_are_restricted():
    assert [item["name"] for item in list_presets()] == ["default", "bold_short", "clean_box", "minimal"]
    template = load_template({"preset": "minimal", "text_color": "#123456"})
    assert load_style(1280, 720, template=template).text_color == "#123456"
    assert load_template()["text_color"] == "#FFF9EE"
    with pytest.raises(ValueError):
        load_template(preset="../template_defaults")


@pytest.mark.parametrize("name", (*PRESET_NAMES, "mint", "white", "gold"))
def test_studio_palette_is_independent_of_preset(name):
    from videocut.subtitle_style import PALETTES
    base = load_template(preset=name)
    for palette, values in PALETTES.items():
        custom = dict(palette=palette, accent_color="#00aabb", box_opacity=0, effects=False)
        merged = load_template({"subtitle_style": custom}, preset=name)
        assert merged["preset"] == name
        assert merged["text_color"] == values["text_color"]
        assert merged["box_color"] == values["box_color"]
        assert merged["accent_color"] == "#00AABB"
        assert merged["box_opacity"] == 0 and merged["effects"] is False
        assert merged["portrait"] == base["portrait"]
        assert load_template(merged) == merged
        assert load_template(preset=name) == base


@pytest.mark.parametrize("bad", [{"text_color": "#fff"}, {"box_opacity": True}, {"box_opacity": 1.1},
                                 {"palette": []}, {"font_weight": 750}, {"effects": 0}, {"font": "X"}])
def test_invalid_custom_style_is_rejected(bad):
    with pytest.raises(ValueError):
        load_template({"subtitle_style": bad})


def test_font_fallback_is_visible(monkeypatch):
    from videocut import subtitle_style as a
    monkeypatch.setattr(a, "available_fonts", lambda: [a.HAN[0]])
    preview = a.preview_style(load_style(720, 1280, font="幼圆", preset="bold_short"))
    assert preview["requested_font"] == "YouYuan"
    assert preview["font"] == a.HAN[0] and preview["font_weight"] == 500
    assert a.HAN[0] in preview["font_warning"] and "YouYuan" in preview["font_warning"]


@pytest.mark.parametrize("width,height", [(1280, 720), (720, 1280)])
@pytest.mark.parametrize("scale", [75, 125])
@pytest.mark.parametrize("family", ["SimSun", "Source Han Sans SC"])
def test_static_c_rows_and_box_pixels(tmp_path, width, height, scale, family):
    from videocut.team_adapters import build_d_effects
    template = load_template(dict(font_windows=family, font_other=family, subtitle_scale=scale,
                                  subtitle_style=dict(palette="纸白墨蓝", effects=False)))
    for name in ("portrait", "landscape"):
        template[name]["font_short_edge_ratio"] *= scale / 100
    style = load_style(width, height, template=template)
    row = "测" * style.max_chars
    segments = [SubtitleSegment(1, 0, .5, "实践队走访了 12 个社区"),
                SubtitleSegment(2, .5, 1, row + "\n" + row)]
    asset = build_d_effects(segments, template, tmp_path, dict(width=width, height=height))
    ass = asset.read_text("utf8")
    assert r"\fad" not in ass and r"\t(" not in ass and r"\N" in ass
    assert "1836A3" in ass and "EAF8FF" in ass
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required for pixel checks")
    # Compare every frame, including both cue starts, on an invariant background.
    raw = subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=gray:s={width}x{height}:r=10:d=1",
        "-vf", with_bundled_fonts(f"ass={asset.name}"), "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ], capture_output=True, check=True, cwd=tmp_path).stdout
    size = width * height
    assert len(raw) == size * 10
    for start in (0, size * 5):
        frame = raw[start:start + size]
        assert raw[start:start + 5 * size] == frame * 5
        mask = frame.translate(bytes(int(abs(value - frame[0]) > 8) for value in range(256)))
        assert any(mask) and not any(mask[(height - style.margin_y) * width:])
        for i in range(0, size, width):
            assert not any(mask[i:i + style.margin_x])
            assert not any(mask[i + width - style.margin_x:i + width])


def test_studio_catalog_and_font_aliases():
    from videocut.subtitle_style import normalize_font_name
    assert [p["name"] for p in list_presets(studio=True)] == [
        *PRESET_NAMES, "mint", "white", "gold", "quote", "steps", "interview"]
    for label, family in zip(("楷体", "仿宋", "隶书", "华文行楷", "华文新魏"),
                             ("KaiTi", "FangSong", "LiSu", "STXingkai", "STXinwei")):
        assert normalize_font_name(label) == family


@pytest.mark.parametrize("width,height", [(1280, 720), (720, 1280)])
@pytest.mark.parametrize("preset", ["quote", "steps", "interview"])
def test_three_layouts_keep_body_and_anchor(tmp_path, width, height, preset):
    import pysubs2
    from videocut.team_adapters import build_d_effects
    rows = {"1": dict(speaker="教授" * 20, side="right", number="02", title="准备材料", zone="upper"),
            "2": dict(speaker="小张", side="left")}
    t = load_template({"preset": preset, "subtitle_style": dict(
        effects=False, layout_rows=rows, text_color="#FFFFFF", accent_color="#FFFFFF")})
    segments = [SubtitleSegment(1, 0, 1, "实践队走访了\n12 个社区"),
                SubtitleSegment(2, 1, 2, "第二句"), SubtitleSegment(3, 2, 3, "身份未知")]
    asset = build_d_effects(segments, t, tmp_path, dict(width=width, height=height))
    events = pysubs2.load(str(asset))
    tags = [e for e in events if e.style == "RoleATag"]
    body = [e for e in events if e.style == "RoleA"]
    assert len(tags) == len(body) == 3
    assert all((a.start, a.end) == (b.start, b.end) for a, b in zip(tags, body))
    assert all(r"\fad" not in e.text for e in events)
    assert body[0].plaintext.split() == ["实践队走访了", "12", "个社区"]
    plan = json.loads((tmp_path/"layout.json").read_text("utf8"))["cues"][0]["layout"]
    assert 0 < plan["bounds"][1] < plan["bounds"][3] < height
    if preset == "quote":
        assert r"\p1" in tags[0].text and r"\N" not in body[0].text
    elif preset == "steps":
        assert tags[0].plaintext == "02  准备材料" and body[0].marginv > height / 2
    else:
        assert tags[0].plaintext.endswith("…") and r"\an3" in body[0].text
        assert tags[1].plaintext == "小张" and r"\an1" in body[1].text
        assert tags[2].plaintext == "说话人"


@pytest.mark.parametrize("row", [{"number": "1a"}, {"side": "center"}, {"speaker": r"{\pos(1,1)}"},
                                 {"title": "x\nDialogue: "}, {"zone": "off"}])
def test_layout_rows_reject_invalid_tags(row):
    with pytest.raises(ValueError):
        load_template({"subtitle_style": {"layout_rows": {"1": row}}})


def test_long_quote_and_tag_face_avoidance(tmp_path, monkeypatch):
    import pysubs2
    from videocut import framing
    from videocut.subtitle_style import SubtitleCue, layout_cue, check_layout
    style = load_style(720, 1280, preset="quote")
    cue = SubtitleCue("1", 0, 1000, "重要观点" * 6)
    check = check_layout(cue, layout_cue(cue, style), style)
    assert check["ok"] and 30 <= check["layout"]["scale_x"] < 100
    asset, _ = prepare_subtitles([SubtitleSegment(1, 0, 1, "正文")], {"preset": "interview"},
                                 tmp_path, dict(width=720, height=1280))
    monkeypatch.setattr(framing, "detect", lambda *a: ([[ (.1, .65, .8, .94) ]] * 5, "detected"))
    moved, info = framing.avoid_faces("clip", asset, dict(width=720, height=1280), tmp_path)
    assert info["moved"] == 1
    def gap(path):
        sub = pysubs2.load(str(path))
        margins = {e.style: e.marginv or sub.styles[e.style].marginv for e in sub}
        return margins["RoleATag"] - margins["RoleA"]
    assert gap(moved) == gap(asset) > 0


def test_close_up_moves_label_and_subtitle_below_face(tmp_path, monkeypatch):
    from videocut import framing
    asset, _ = prepare_subtitles([SubtitleSegment(1, 0, 1, "实践队走访了 12 个社区")],
                                 {"preset": "interview"}, tmp_path, dict(width=1280, height=720))
    monkeypatch.setattr(framing, "detect", lambda *a: ([[(.42, .12, .63, .66)]] * 5, "detected"))
    _, info = framing.avoid_faces("clip", asset, dict(width=1280, height=720), tmp_path)
    assert info["layout_shift_up"]["0"] < 0 and not info["unresolved"]
