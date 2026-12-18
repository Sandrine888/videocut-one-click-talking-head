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
