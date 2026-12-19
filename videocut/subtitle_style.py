"""Static styling and layout contract shared by render, effects, and verification."""

from dataclasses import dataclass, replace
from importlib.resources import files
import json
import math
import os
import re
import unicodedata


@dataclass(frozen=True)
class SubtitleStyle:
    width: int
    height: int
    orientation: str
    font: str
    font_px: int
    margin_x: int
    margin_y: int
    padding_px: int
    outline_px: float
    target_min_chars: int
    max_chars: int
    max_lines: int
    text_color: str
    outline_color: str
    shadow_color: str
    shadow_opacity: float
    accent_color: str
    fade_in_ms: int
    chapter_badge_ms: int
    preset: str = "default"
    font_weight: int = 500
    scale_x: int = 100
    box_color: str = "#000000"
    box_opacity: float = 0
    english_max_chars: int = 45
    english_target_min_chars: int = 35

    @property
    def bottom_px(self) -> int:
        blur = 0 if self.box_opacity else round(self.font_px * 0.10, 2)
        return self.margin_y + self.padding_px + math.ceil(self.outline_px + blur)

    @property
    def text_width_px(self) -> int:
        return self.width - 2 * (self.margin_x + self.padding_px + math.ceil(self.outline_px))


@dataclass(frozen=True)
class SubtitleCue:
    cue_id: str
    start_ms: int
    end_ms: int
    text: str


PRESET_NAMES = ("default", "bold_short", "clean_box", "minimal")


def load_template(overrides: dict | None = None, *, preset: str | None = None) -> dict:
    """Combine the bundled A template with task-specific overrides."""
    template = json.loads(files("videocut").joinpath("template_defaults.json").read_text(encoding="utf-8"))
    if overrides is not None and not isinstance(overrides, dict):
        raise ValueError("模板配置必须是一个对象。")
    overrides = overrides or {}
    name = overrides.get("preset", "default") if preset is None else preset
    if name not in (*PRESET_NAMES, "white", "mint", "gold") or overrides.get("preset", name) != name:
        raise ValueError(f"字幕预设无效或冲突：{name!r}")
    path = files("videocut").joinpath("presets", f"{name}.json")
    for layer in (json.loads(path.read_text(encoding="utf-8")), overrides):
        if "side_margin_ratio" in layer:
            for profile in ("portrait", "landscape"):
                template[profile].pop("side_margin_ratio", None)
        for key, value in layer.items():
            if isinstance(value, dict) and isinstance(template.get(key), dict):
                template[key] = {**template[key], **value}
            else:
                template[key] = value
    return template


def normalize_font_name(value: str | None) -> str:
    """Validate an optional subtitle font family name.

    Empty means "keep the template default".  Commas, braces and newlines are
    rejected because they would break the ASS style line; path separators are
    rejected to keep this a family name rather than a font file path.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("字幕字体名称必须是文本。")
    value = value.strip()
    if len(value) > 100:
        raise ValueError("字幕字体名称不能超过 100 个字符。")
    if any(char in value for char in ",\r\n{}"):
        raise ValueError("字幕字体名称不能包含逗号、花括号或换行。")
    if "/" in value or "\\" in value:
        raise ValueError("字幕字体请填写字体名称，不要填写文件路径。")
    return value


def load_style(width: int, height: int, *, font: str | None = None,
               template: dict | None = None, preset: str | None = None) -> SubtitleStyle:
    """Resolve the shared template in square-pixel output-frame units."""
    if min(width, height) < 1:
        raise ValueError("Video dimensions must be positive")
    template = load_template(template, preset=preset)
    orientation = "portrait" if height > width else "landscape"
    preset = template[orientation]
    english = template.get("english", {}) or {}
    font_px = max(1, round(min(width, height) * preset["font_short_edge_ratio"]))
    font_name = normalize_font_name(font) or normalize_font_name(
        template["font_windows" if os.name == "nt" else "font_other"])
    if not font_name:
        raise ValueError("字幕字体名称不能为空。")
    return SubtitleStyle(
        width=width,
        height=height,
        orientation=orientation,
        font=font_name,
        font_px=font_px,
        margin_x=math.ceil(width * preset.get("side_margin_ratio", template["side_margin_ratio"])),
        margin_y=math.ceil(height * template["bottom_margin_ratio"]),
        padding_px=max(1, math.ceil(font_px * 0.20)),
        outline_px=round(font_px * template["outline_ratio"], 2),
        preset=template["preset"],
        font_weight=template["font_weight"],
        scale_x=template["scale_x"],
        box_color=template["box_color"],
        box_opacity=template["box_opacity"],
        target_min_chars=preset["target_min_chars"],
        max_chars=preset["max_chars"],
        max_lines=template["max_lines"],
        text_color=template["text_color"],
        outline_color=template["outline_color"],
        shadow_color=template["shadow_color"],
        shadow_opacity=template["shadow_opacity"],
        accent_color=template["accent_color"],
        fade_in_ms=template["fade_in_ms"],
        chapter_badge_ms=template["chapter_badge_ms"],
        english_max_chars=int(english.get("max_chars", 45)),
        english_target_min_chars=int(english.get("target_min_chars", 35)),
    )


def preview_style(style: SubtitleStyle) -> dict:
    """Return JSON values in output pixels and ratios of the displayed video."""
    # Source Han's 1000-unit em spans 1448 units in libass's line-height coordinates.
    bundled = style.font in ("Source Han Sans SC", "Source Han Sans SC Medium")
    font_file = "SourceHanSansSC-Bold.otf" if style.font_weight == 700 else "SourceHanSansSC-Medium.otf"
    return {
        "schema_version": 1, "preset": style.preset, "orientation": style.orientation,
        "width": style.width, "height": style.height, "font": style.font,
        "font_weight": style.font_weight, "font_px": style.font_px,
        "font_file": font_file if bundled else None,
        "css_font_px": round(style.font_px / 1.448, 3) if bundled else style.font_px,
        "line_height_px": style.font_px,
        "font_short_edge_ratio": style.font_px / min(style.width, style.height),
        "scale_x": style.scale_x, "bottom_px": style.bottom_px,
        "bottom_margin_ratio": style.bottom_px / style.height,
        "margin_x": style.margin_x, "max_lines": style.max_lines,
        "text_color": style.text_color, "accent_color": style.accent_color,
        "outline_color": style.outline_color, "outline_px": style.outline_px,
        "outline_opacity": 0.79, "box_color": style.box_color,
        "box_opacity": style.box_opacity, "box_padding_px": style.padding_px if style.box_opacity else 0,
        "shadow_color": style.shadow_color, "shadow_opacity": style.shadow_opacity,
    }


def list_presets(width: int = 1280, height: int = 720) -> list[dict]:
    result = []
    for name in PRESET_NAMES:
        template = load_template(preset=name)
        style = load_style(width, height, template=template)
        result.append({"name": name, "label": template["label"], "preview": preview_style(style)})
    return result


def _is_visible(character: str) -> bool:
    return not character.isspace() and unicodedata.category(character)[0] not in {"C", "M"}


def visible_count(text: str) -> int:
    """Count visible base code points, including punctuation, excluding spaces and marks."""
    return sum(map(_is_visible, text))


def estimated_width(text: str, style: SubtitleStyle) -> int:
    """Approximate libass glyph advance. Visual QA still uses rendered frames."""
    widths = []
    for character in text:
        if character.isspace():
            widths.append(0.43)
        elif _is_visible(character):
            if unicodedata.east_asian_width(character) in {"F", "W", "A"}:
                widths.append(0.90)
            elif character in "MWmw@%":
                widths.append(1.02)
            elif character.isascii():
                widths.append(0.74)
            else:
                widths.append(1.1)
    return math.ceil(sum(widths) * style.font_px * style.scale_x / 100)


_ASCII_LETTER = re.compile(r"[A-Za-z]")
_CJK_IDEOGRAPH = re.compile(r"[\u3400-\u9fff]")


def _is_english_line(text: str) -> bool:
    return bool(_ASCII_LETTER.search(text)) and not _CJK_IDEOGRAPH.search(text)


def check_layout(cue: SubtitleCue, lines: tuple[str, ...], style: SubtitleStyle) -> dict:
    """Structured, JSON-compatible diagnostics for E. Rows are indexed from 1."""
    issues = []
    if len(lines) > style.max_lines:
        issues.append({"code": "too_many_lines", "actual": len(lines), "limit": style.max_lines})
    for number, line in enumerate(lines, 1):
        count = visible_count(line)
        limit = style.english_max_chars if _is_english_line(line) else style.max_chars
        if count > limit:
            issues.append({"code": "too_many_characters", "line": number, "actual": count, "limit": limit})
    return {
        "cue_id": cue.cue_id,
        "start_ms": cue.start_ms,
        "end_ms": cue.end_ms,
        "lines": list(lines),
        "ok": not issues,
        "issues": issues,
    }


_CLOSING = "，。！？：；、）》】」』〉〕］｝,.!?;:%)]}”’…"
_OPENING = "（《【「『〈〔［｛([{“‘"
_NUMBER = r"[+\-−]?[¥￥$€£]?\d+(?:[.,:/\-]\d+)*(?:\s*(?:万亿|万元|亿美元|美元|亿元|公里|毫秒|个月|kg|ms|km|cm|GB|MB|[%％年月日元亿万秒岁米]))*"
_WORD = r"[A-Za-z]+[A-Za-z0-9]*(?:(?:[._+\-/'’][A-Za-z0-9]+)|[+#])*"


def _fits(line: str, style: SubtitleStyle) -> bool:
    limit = style.english_max_chars if _is_english_line(line) else style.max_chars
    return 0 < visible_count(line) <= limit


def layout_cue(cue: SubtitleCue, style: SubtitleStyle, *, protected_terms=(),
               preserve_lines: bool = False) -> tuple[str, ...]:
    """Keep authoritative rows verbatim or wrap an unformatted cue at a token boundary."""
    if preserve_lines:
        return tuple(cue.text.split("\n"))
    original = tuple(line.strip() for line in cue.text.splitlines() if line.strip())
    if len(original) != 1 or not original or _fits(original[0], style):
        return original

    text = original[0]
    terms = sorted({term for term in protected_terms if term}, key=lambda term: (-len(term), term))
    prefixes = [re.escape(term) for term in terms]
    tokens = re.finditer("|".join([*prefixes, _WORD, _NUMBER, r"\s+", r"."]), text)
    candidates = []
    for token in tokens:
        left, right = text[:token.end()].rstrip(), text[token.end():].lstrip()
        if not left or not right or left[-1] in _OPENING or right[0] in _CLOSING:
            continue
        if unicodedata.category(right[0])[0] in {"C", "M"}:
            continue
        if not (_fits(left, style) and _fits(right, style)):
            continue
        boundary_bonus = style.font_px * (3 if left[-1] in _CLOSING else int(token.group().isspace()))
        balance = abs(estimated_width(left, style) - estimated_width(right, style))
        candidates.append((balance - boundary_bonus, left, right))
    if not candidates:
        return original
    _, left, right = min(candidates)
    return left, right


def _ass_color(color: str, opacity: float = 1.0) -> str:
    red, green, blue = (color[index:index + 2] for index in (1, 3, 5))
    alpha = round(255 * (1 - opacity))
    return f"&H{alpha:02X}{blue}{green}{red}".upper()


def _ass_time(milliseconds: int) -> str:
    centiseconds = (milliseconds + 5) // 10
    seconds, fraction = divmod(centiseconds, 100)
    minutes, second = divmod(seconds, 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour}:{minute:02d}:{second:02d}.{fraction:02d}"


def _ass_text(line: str) -> str:
    # Guard literal backslashes and escape override delimiters before joining explicit lines.
    return line.replace("\\", "\\\u200b").replace("{", r"\{").replace("}", r"\}")


def _accent_span(lines: tuple[str, ...], terms: tuple[str, ...]) -> tuple[int, int, int] | None:
    for term in terms:
        if not term.strip():
            continue
        pattern = re.escape(term)
        if term[0].isascii() and term[0].isalnum():
            pattern = r"(?<![A-Za-z0-9])" + pattern
        if term[-1].isascii() and term[-1].isalnum():
            pattern += r"(?![A-Za-z0-9])"
        for row, line in enumerate(lines):
            match = re.search(pattern, line)
            if match:
                return row, match.start(), match.end()
    return None


def _styled_text(lines: tuple[str, ...], span: tuple[int, int, int] | None, style: SubtitleStyle, *,
                 source_han: bool, shadow: bool = False) -> str:
    rows = list(map(_ass_text, lines))
    if span is not None:
        row, start, end = span
        line = lines[row]
        accent = _ass_color(style.accent_color)[4:]
        base = _ass_color(style.text_color)[4:]
        accent_tags = "" if shadow else rf"\1c&H{accent}&"
        base_tags = "" if shadow else rf"\1c&H{base}&"
        if source_han:
            accent_tags += r"\fnSource Han Sans SC\b700"
            base_tags += r"\fnSource Han Sans SC Medium\b0"
        if accent_tags:
            rows[row] = (
                _ass_text(line[:start]) + "{" + accent_tags + "}"
                + _ass_text(line[start:end]) + "{" + base_tags + "}" + _ass_text(line[end:])
            )
    return r"\N".join(rows)


def build_ass(cues: list[SubtitleCue], style: SubtitleStyle, *, protected_terms=(), accent_terms=(),
              source_han: bool = False, opening_title: str | None = None,
              preserve_lines: bool = False,
              manual_text: bool = False) -> tuple[str, list[dict]]:
    """Return styled libass events and the exact display rows checked by E."""
    accent_terms = tuple(accent_terms)
    protected_terms = (*protected_terms, *accent_terms)
    preserve_lines = preserve_lines or manual_text
    shadow = _ass_color(style.shadow_color, style.shadow_opacity)
    shadow_blur = round(style.font_px * 0.10, 2)
    side = style.margin_x + style.padding_px
    bottom = style.bottom_px
    bold = -1 if style.font_weight >= 700 else 0
    border = 3 if style.box_opacity else 1
    outline = (_ass_color(style.box_color, style.box_opacity) if style.box_opacity
               else _ass_color(style.outline_color, 0.79))
    thickness = style.padding_px if style.box_opacity else style.outline_px
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {style.width}
PlayResY: {style.height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: RoleA,{style.font},{style.font_px},{_ass_color(style.text_color)},{_ass_color(style.accent_color)},{outline},{shadow},{bold},0,0,0,{style.scale_x},100,0,0,{border},{thickness},0,2,{side},{side},{bottom},1
Style: RoleAShadow,{style.font},{style.font_px},{shadow},{shadow},{shadow},{shadow},{bold},0,0,0,{style.scale_x},100,0,0,1,{style.outline_px * 1.6:.2f},0,2,{side},{side},{bottom - max(1, round(style.font_px * 0.05))},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    checks = []
    for cue in cues:
        lines = layout_cue(cue, style, protected_terms=protected_terms, preserve_lines=preserve_lines)
        if manual_text:
            check = {"cue_id": cue.cue_id, "start_ms": cue.start_ms,
                     "end_ms": cue.end_ms, "lines": list(lines),
                     "ok": True, "issues": []}
        else:
            check = check_layout(cue, lines, style)
        checks.append(check)
        start, end = _ass_time(cue.start_ms), _ass_time(cue.end_ms)
        if start == end:
            check["issues"].append({"code": "below_render_time_resolution", "actual": cue.end_ms - cue.start_ms, "limit": 10})
            check["ok"] = False
        if check["ok"]:
            span = _accent_span(lines, accent_terms)
            check["accent"] = lines[span[0]][span[1]:span[2]] if span is not None else None
            plain = _styled_text(lines, span, style, source_han=source_han, shadow=True)
            shadow_text = rf"{{\blur{shadow_blur}}}" + plain
            face = _styled_text(lines, span, style, source_han=source_han)
            events.append(f"Dialogue: 0,{start},{end},RoleAShadow,,0,0,0,,{shadow_text}\n")
            events.append(f"Dialogue: 1,{start},{end},RoleA,,0,0,0,,{face}\n")
    if opening_title is not None:
        title = opening_title.strip()
        title_size = max(1, round(min(style.width, style.height) * 0.086))
        if not title or len(title.splitlines()) != 1 or any(unicodedata.category(c)[0] == "C" for c in title):
            raise ValueError("The opening title must be a non-empty single line of text")
        if not source_han:
            raise ValueError("The opening title requires the Source Han font preset")
        if estimated_width(title, replace(style, font_px=title_size)) > style.text_width_px:
            raise ValueError("The opening title does not fit within the safe area")
        x, y = style.margin_x + max(1, round(style.width * 0.004)), round(style.height * 0.061)
        tags = rf"{{\an7\pos({x},{y})\fnSource Han Serif SC SemiBold\fs{title_size}\b0\bord0\shad0\1c&H251E18&\fad(170,240)}}"
        events.append(f"Dialogue: 2,0:00:00.25,0:00:03.05,RoleA,,0,0,0,,{tags}{_ass_text(title)}\n")
    return header + "".join(events), checks
