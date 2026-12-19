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
