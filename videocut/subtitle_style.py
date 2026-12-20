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
    requested_font: str = ""
    font_warning: str = ""
    layout_rows: dict | None = None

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


ADVANCED = ("quote", "steps", "interview")
STUDIO_PRESETS = (*PRESET_NAMES, "mint", "white", "gold", *ADVANCED)
COLOR_KEYS = ("text_color", "accent_color", "outline_color", "box_color")
PALETTES = {
    name: dict(zip((*COLOR_KEYS, "box_opacity"), values))
    for name, values in {
        "暖白金黄": ("#FFF9EE", "#FFDA66", "#201B18", "#201B18", 0),
        "深海薄荷": ("#F5FFFF", "#65F2CE", "#092D37", "#092D37", .65),
        "纸白墨蓝": ("#14253B", "#A33618", "#FFFFFF", "#FFF8EA", .94),
        "夜幕冰蓝": ("#FFFFFF", "#89D9FF", "#09172F", "#09172F", .75),
        "梅紫浅桃": ("#FFF5FB", "#FFB3C6", "#34182F", "#34182F", .80),
    }.items()
}


def validate_rows(rows):
    if not isinstance(rows, dict):
        raise ValueError("逐条排版配置必须是对象。")
    for index, row in rows.items():
        if not isinstance(index, str) or not re.fullmatch(r"[1-9][0-9]{0,6}", index) or not isinstance(row, dict):
            raise ValueError("字幕序号无效。")
        for key, value in row.items():
            if (key not in ("title", "speaker", "side", "number", "zone") or not isinstance(value, str)
                    or len(value) > 64 or not value.isprintable() or any(c in value for c in "{}\\")
                    or (key == "zone" and value not in ("upper", "lower"))
                    or (key == "side" and value not in ("left", "right"))
                    or (key == "number" and not re.fullmatch("[0-9]{1,4}", value))):
                raise ValueError("步骤或人物标签格式无效。")
    return rows


def validate_style(data):
    """Only explicit choices travel with a job. Never accept arbitrary ASS fields."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("字幕样式必须是对象。")
    result = {}
    for key, value in data.items():
        if key == "layout_rows":
            value = validate_rows(value)
        elif key in COLOR_KEYS and isinstance(value, str) and re.fullmatch("#[0-9a-fA-F]{6}", value):
            value = value.upper()
        elif not (
            (key == "palette" and isinstance(value, str) and value in PALETTES)
            or (key == "box_opacity" and type(value) in (int, float) and 0 <= value <= 1)
            or (key == "font_weight" and type(value) is int and value in (500, 700))
            or (key == "effects" and type(value) is bool)
        ):
            raise ValueError(f"字幕样式参数无效：{key}")
        result[key] = value
    return result


def load_template(overrides: dict | None = None, *, preset: str | None = None) -> dict:
    """Combine the bundled A template with task-specific overrides."""
    template = json.loads(files("videocut").joinpath("template_defaults.json").read_text(encoding="utf-8"))
    if overrides is not None and not isinstance(overrides, dict):
        raise ValueError("模板配置必须是一个对象。")
    overrides = overrides or {}
    name = overrides.get("preset", "default") if preset is None else preset
    if name not in STUDIO_PRESETS or overrides.get("preset", name) != name:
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
    template["preset"] = name
    custom = validate_style(template.get("subtitle_style"))
    template.update(PALETTES.get(custom.get("palette"), {}))
    template.update(custom)
    return template


_BUNDLED_FONT_MANIFEST = os.path.join(
    os.path.dirname(__file__), "presets", "fonts", "manifest.json")
_bundled_font_index = None


def bundled_fonts():
    """Bundled burn-in font catalog from presets/fonts/manifest.json ([] if absent)."""
    global _bundled_font_index
    if _bundled_font_index is None:
        try:
            with open(_BUNDLED_FONT_MANIFEST, encoding="utf-8") as handle:
                _bundled_font_index = json.load(handle).get("fonts", [])
        except (OSError, ValueError):
            _bundled_font_index = []
    return _bundled_font_index


def _font_key(value):
    return unicodedata.normalize("NFKC", str(value)).casefold().replace(" ", "")


def resolve_bundled_font(value: str | None) -> str:
    """Map common UI/system font names to a bundled font's internal family name.

    libass matches ASS ``Fontname`` against the font's internal family, so
    "宋体"/"SimSun" would otherwise silently fall back to the default. Names not
    covered by the manifest pass through untouched (system fallback still works).
    """
    name = normalize_font_name(value)
    if not name:
        return name
    key = _font_key(name)
    for entry in bundled_fonts():
        if key == _font_key(entry["family"]):
            return entry["family"]
        if any(key == _font_key(alias) for alias in entry.get("aliases", ())):
            return entry["family"]
    return name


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
    if any(char in value for char in ",{}") or (value and not value.isprintable()):
        raise ValueError("字幕字体名称不能包含逗号、花括号或换行。")
    if "/" in value or "\\" in value:
        raise ValueError("字幕字体请填写字体名称，不要填写文件路径。")
    return FONT_ALIASES.get(value, value)


HAN = ("Source Han Sans SC Medium", "Source Han Sans SC")
FONT_ALIASES = {"宋体": "SimSun", "幼圆": "YouYuan", "黑体": "SimHei", "微软雅黑": "Microsoft YaHei",
                "楷体": "KaiTi", "仿宋": "FangSong", "隶书": "LiSu", "华文行楷": "STXingkai", "华文新魏": "STXinwei"}
FONT_RATIOS = {"Microsoft YaHei": 1.32, "STXingkai": 1.05, "STXinwei": 1.017}
SYSTEM_FONTS = {"LiSu": "simli.ttf", "FangSong": "simfang.ttf",
                "STXingkai": "STXINGKA.TTF", "STXinwei": "STXINWEI.TTF",
                "SimSun": "simsun.ttc", "YouYuan": "simyou.ttf", "SimHei": "simhei.ttf",
                "Microsoft YaHei": "msyh.ttc", "KaiTi": "simkai.ttf"}


def available_fonts():
    directory = files("videocut").joinpath("presets", "fonts")
    result = [name for name, weight in zip(HAN, ("Medium", "Bold"))
              if directory.joinpath(f"SourceHanSansSC-{weight}.otf").is_file()]
    for entry in bundled_fonts():
        # v1.7（A-1）：随包字体文件在仓库内即恒可用，不再依赖系统安装。
        if entry["family"] not in result and directory.joinpath(entry["file"]).is_file():
            result.append(entry["family"])
    if os.name == "nt":
        result.extend(name for name, filename in SYSTEM_FONTS.items()
                      if os.path.isfile(os.path.join(os.environ["WINDIR"], "Fonts", filename)))
    return result


def _custom_font_available(name):
    """Keep command-line font overrides, including locally installed families."""
    if os.name != "nt":
        return True  # An external font provider may supply the family.
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    entry = winreg.EnumValue(key, i)[0].split(" (")[0]
                    if name.casefold() in entry.casefold().split(" & "):
                        return True
        except OSError:
            continue
    return False


def resolve_font(request, weight):
    available = available_fonts()
    preferred = HAN[weight == 700] if request in HAN else request
    bundled = resolve_bundled_font(preferred)
    if bundled != preferred and bundled in available:
        # v1.7（A-1）：常见中文字体名优先命中随包字体，烧录字形真实切换。
        return bundled, weight, ""
    if preferred in available or (preferred not in (*HAN, *SYSTEM_FONTS)
                                  and _custom_font_available(preferred)):
        return preferred, weight, ""
    if not available:
        raise ValueError("没有可用的字幕字体，请恢复内置思源黑体。")
    actual = HAN[weight == 700] if HAN[weight == 700] in available else available[0]
    if actual in HAN:
        weight = 700 if actual == HAN[1] else 500
    return actual, weight, f"缺少字体 {preferred}，已改用 {actual}（{weight}）。"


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
    actual, weight, warning = ((font_name, template["font_weight"], "")
                              if template.get("resolved_library_font") == font_name
                              else resolve_font(font_name, template["font_weight"]))
    margin = math.ceil(width * preset.get("side_margin_ratio", template["side_margin_ratio"]))
    padding = max(1, math.ceil(font_px * .20))
    outline = round(font_px * template["outline_ratio"], 2)
    scale = template["scale_x"]
    # Keep C's approved line breaks even at 125% or with full-em system fonts.
    usable = width - 2 * (margin + padding + math.ceil(outline))
    advance = .90 if actual in HAN else 1.02
    scale = min(scale, max(1, int(100 * usable / (font_px * preset["max_chars"] * advance))))
    return SubtitleStyle(
        width=width,
        height=height,
        orientation=orientation,
        font=actual, requested_font=font_name, font_warning=warning,
        font_px=font_px,
        margin_x=margin,
        margin_y=math.ceil(height * template["bottom_margin_ratio"]),
        padding_px=padding,
        outline_px=outline,
        preset=template["preset"], layout_rows=template.get("layout_rows"),
        font_weight=weight,
        scale_x=scale,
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
    bundled = style.font in HAN
    line_ratio = 1.448 if bundled else FONT_RATIOS.get(style.font, 1)
    font_file = "SourceHanSansSC-Bold.otf" if style.font_weight == 700 else "SourceHanSansSC-Medium.otf"
    return {
        "schema_version": 1, "preset": style.preset, "orientation": style.orientation,
        "width": style.width, "height": style.height, "font": style.font,
        "font_weight": style.font_weight, "font_px": style.font_px,
        "requested_font": style.requested_font, "font_warning": style.font_warning,
        "summary_safe_rect": [style.margin_x, math.ceil(style.height * .08),
                              style.width - style.margin_x,
                              max(0, style.height - style.bottom_px - style.max_lines * style.font_px
                                  - 2 * style.padding_px)],
        "font_file": font_file if bundled else None,
        "css_font_px": round(style.font_px / line_ratio, 3),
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


def list_presets(width: int = 1280, height: int = 720, *, studio=False) -> list[dict]:
    result = []
    for name in (STUDIO_PRESETS if studio else PRESET_NAMES):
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


def layout_plan(cue, lines, style):
    """All geometry uses output pixels. Metadata never becomes part of the SRT."""
    row = (style.layout_rows or {}).get(str(cue.cue_id), {})
    px, pad = style.font_px, style.padding_px
    side = "center"
    title = number = ""
    scale = style.scale_x
    if style.preset == "quote":
        width = max(1, estimated_width(lines[0], style))
        if style.font not in HAN:
            width = math.ceil(width * 1.14)
        scale = min(scale, int(scale * style.text_width_px / width))
    elif style.preset == "steps":
        side = "left"
        number = row.get("number", str(cue.cue_id)).zfill(2)
        title = row.get("title") or "操作步骤"
    elif style.preset == "interview":
        side = row.get("side", "left")
        title = row.get("speaker") or "说话人"
    limit = min(12, max(4, int(style.text_width_px / px) - 5))
    if len(title) > limit:
        title = title[:limit - 1] + "…"
    bottom = style.height - style.bottom_px
    tag_height = math.ceil(px * (.14 if style.preset == "quote" else .86))
    gap = len(lines) * px + 2 * pad
    if style.preset == "steps" and row.get("zone") == "upper":
        bottom = math.ceil(style.height * .08) + tag_height + pad + gap
    tag_bottom = bottom - gap
    return dict(anchor=side, title=title, number=number, scale_x=scale,
                tag_bottom=tag_bottom, tag_height=tag_height, bottom=bottom,
                bounds=[style.margin_x, tag_bottom - tag_height - pad,
                        style.width - style.margin_x, bottom + pad])

_ASCII_LETTER = re.compile(r"[A-Za-z]")
_CJK_IDEOGRAPH = re.compile(r"[\u3400-\u9fff]")


def _is_english_line(text: str) -> bool:
    return bool(_ASCII_LETTER.search(text)) and not _CJK_IDEOGRAPH.search(text)


def check_layout(cue: SubtitleCue, lines: tuple[str, ...], style: SubtitleStyle) -> dict:
    """Structured, JSON-compatible diagnostics for E. Rows are indexed from 1."""
    issues = []
    plan = layout_plan(cue, lines, style) if style.preset in ADVANCED and lines else None
    if plan and (plan["bounds"][1] < 0 or plan["scale_x"] < 30):
        issues.append({"code": "layout_too_dense", "hint": "请拆分长句或减小字号"})
    if len(lines) > style.max_lines:
        issues.append({"code": "too_many_lines", "actual": len(lines), "limit": style.max_lines})
    for number, line in enumerate(lines, 1):
        count = visible_count(line)
        width = estimated_width(line, style)
        if style.preset == "quote":
            continue
        limit = style.english_max_chars if _is_english_line(line) else style.max_chars
        if count > limit:
            issues.append({"code": "too_many_characters", "line": number, "actual": count, "limit": limit})
        if width > style.text_width_px and not _is_english_line(line):
            issues.append({"code": "estimated_width_overflow", "line": number, "actual": width, "limit": style.text_width_px})
    return {
        **({"layout": plan} if plan else {}),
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
    if style.preset == "quote":
        return (" ".join(cue.text.splitlines()),)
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


def layout_tags(plan):
    align = {"left": 1, "center": 2, "right": 3}[plan["anchor"]]
    return rf"{{\an{align}\fscx{plan['scale_x']}}}"


def decoration(plan, style):
    accent = _ass_color(style.accent_color)[4:]
    primary = _ass_color(style.text_color)[4:]
    h = plan["tag_height"]
    if style.preset == "quote":
        w = round(style.font_px * 1.8)
        return rf"{{\an2\p1\bord0\1c&H{accent}&}}m 0 0 l {w} 0 {w} {h} 0 {h}"
    align = 3 if plan["anchor"] == "right" else 1
    prefix = rf"{{\an{align}\fs{h}\1c&H{accent}&}}"
    if plan["number"]:
        prefix += _ass_text(plan["number"]) + rf"  {{\fs{round(h * .84)}\1c&H{primary}&}}"
    return prefix + _ass_text(plan["title"])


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
    outline = _ass_color(style.outline_color, .79)
    backing = _ass_color(style.box_color, style.box_opacity) if style.box_opacity else shadow
    fill = "&HFF000000" if style.box_opacity else shadow
    thickness = style.padding_px if style.box_opacity else round(style.outline_px * 1.6, 2)
    backing_bottom = bottom if style.box_opacity else bottom - max(1, round(style.font_px * .05))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {style.width}
PlayResY: {style.height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: RoleA,{style.font},{style.font_px},{_ass_color(style.text_color)},{_ass_color(style.accent_color)},{outline},{shadow},{bold},0,0,0,{style.scale_x},100,0,0,1,{style.outline_px},0,2,{side},{side},{bottom},1
Style: RoleAShadow,{style.font},{style.font_px},{fill},{fill},{backing},{shadow},{bold},0,0,0,{style.scale_x},100,0,0,{border},{thickness},0,2,{side},{side},{backing_bottom},1
Style: RoleATag,{style.font},{style.font_px},{_ass_color(style.accent_color)},{_ass_color(style.accent_color)},{_ass_color(style.outline_color,.8)},{shadow},{bold},0,0,0,100,100,0,0,1,{round(style.font_px*.045,2)},0,2,{side},{side},{bottom},1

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
            shadow_text = plain if style.box_opacity else rf"{{\blur{shadow_blur}}}" + plain
            face = _styled_text(lines, span, style, source_han=source_han)
            if lines and all(_is_english_line(line) for line in lines):
                width = max(estimated_width(line, style) for line in lines)
                squeeze = min(style.scale_x, int(style.scale_x * style.text_width_px / max(1, width)))
                prefix = rf"{{\fscx{squeeze}}}"
                shadow_text, face = prefix + shadow_text, prefix + face
            offset = 0
            if plan := check.get("layout"):
                offset = style.height - plan["bottom"] - bottom
                tag = layout_tags(plan)
                shadow_text, face = tag + shadow_text, tag + face
                margin = style.height - plan["tag_bottom"]
                events.append(f"Dialogue: 2,{start},{end},RoleATag,,0,0,{margin},,{decoration(plan, style)}\n")
            events.append(f"Dialogue: 0,{start},{end},RoleAShadow,,0,0,{backing_bottom + offset if offset else 0},,{shadow_text}\n")
            events.append(f"Dialogue: 1,{start},{end},RoleA,,0,0,{bottom + offset if offset else 0},,{face}\n")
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
