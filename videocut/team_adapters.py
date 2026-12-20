"""B-owned bridges for the independently delivered A, C and D modules.

C, D and E are bundled in the default release workflow. Imports remain lazy
so command help and startup do not load the speech recognition model.
"""

from copy import deepcopy
from dataclasses import asdict
import importlib
import inspect
from pathlib import Path
import re

from .output.local import SubtitleSegment
from .subtitle_style import load_style, _ass_color


def build_subtitles(transcript, template, media):
    """Consume B's already mapped seconds timeline, without applying cuts again."""
    from . import subtitle_segmentation as c

    style = load_style(media["width"], media["height"], template=template)
    line_mode = str(template.get("line_mode", "double"))
    profile = template.get(style.orientation, {}) or {}
    english = template.get("english", {}) or {}
    policy = c.SubtitlePolicy(
        width=style.width, height=style.height, orientation=style.orientation,
        max_lines=1 if line_mode == "single" else style.max_lines,
        line_mode=line_mode, max_chars=style.max_chars,
        min_chars=style.target_min_chars,
        max_cue_chars_limit=(int(profile["max_cue_chars"])
                             if profile.get("max_cue_chars") is not None else None),
        english_max_chars=style.english_max_chars,
        english_min_chars=style.english_target_min_chars,
        english_max_cue_chars=int(english.get("max_cue_chars", 90)),
        side_margin_ratio=style.margin_x / style.width,
        bottom_margin_ratio=template["bottom_margin_ratio"],
        fade_in_ms=style.fade_in_ms,
        font_short_edge_ratio=template[style.orientation]["font_short_edge_ratio"],
    )
    policy.validate()
    terms = (*template.get("protected_terms", ()), *template.get("accent_terms", ()))
    if any(not isinstance(term, str) or not term.strip() for term in terms):
        raise ValueError("保护词和高亮词必须是非空文本。")
    glossary = c.Glossary.default().merged(c.Glossary(c.Term(term, "custom") for term in terms))
    chars = [c.CharTimestamp(ch.char, ch.start, ch.end, index)
             for index, ch in enumerate(transcript.chars)]
    mapped = c.TranscriptResult(transcript.video_file, transcript.full_text, transcript.duration, chars)
    cues = c.create_subtitle_segments(chars, policy, glossary)
    plan = c.SubtitlePlan(cues, mapped, mapped, policy, glossary)
    report = dict(schema_version=1, owner="C", version=c.VERSION,
                  policy=policy.to_dict(), validation=c.validate_plan(plan),
                  stats=c.compute_stats(plan), cues=[cue.to_dict() for cue in cues])
    # C's display rows, rather than its unbroken semantic text, are canonical.
    segments = [SubtitleSegment(cue.index, cue.start, cue.end, cue.display_text) for cue in cues]
    return segments, report


def map_d_template(template, media):
    """Map A's effective template to D's documented schema, without defaults drift."""
    style = load_style(media["width"], media["height"], template=template)
    mapped = {
        "orientation": style.orientation,
        "preset": style.preset,
        "chars_per_line": {name: [template[name]["target_min_chars"], template[name]["max_chars"]]
                           for name in ("portrait", "landscape")},
        "english_chars_per_line": [
            template.get("english", {}).get("target_min_chars", 35),
            template.get("english", {}).get("max_chars", 45),
        ],
        "max_lines": style.max_lines,
        "manual_text": bool(template.get("manual_text")),
        "safe_area": {"left_pct": style.margin_x / style.width * 100,
                      "right_pct": style.margin_x / style.width * 100,
                      "bottom_pct": template["bottom_margin_ratio"] * 100},
        "font": {"name": style.font, "size_portrait": style.font_px,
                 "size_landscape": style.font_px},
        "colors": {"primary": _ass_color(style.text_color),
                   "outline": _ass_color(style.outline_color),
                   "highlight": _ass_color(style.accent_color)},
        "chapter_badge_ms": style.chapter_badge_ms,
        "effects": {"fade_in_ms": style.fade_in_ms, "highlight_max_per_segment": 1,
                    "badge": {"enabled": True, "position": "top_right", "shrink_when_speaking": True}},
    }
    if template.get("accent_terms"):
        mapped["accent_terms"] = list(template["accent_terms"])
    if template.get("music"):
        # 06b：曲目和音量随任务交给 D，D 不碰音轨但必须看到同一份选择。
        mapped["music"] = dict(template["music"])
    return mapped


def _plain_ass(text):
    return re.sub(r"\{[^}]*\}", "", text).replace(r"\N", "\n").replace(r"\n", "\n").replace(r"\h", " ")


def build_d_effects(segments, template, task_dir, media):
    """Call only D.render_ass, fail before encoding on text/timing contract drift."""
    from .pipeline import write_json
    from .output.styled import prepare_subtitles

    try:
        effects = importlib.import_module("videocut.render.effects")
        import pysubs2
    except ModuleNotFoundError as exc:
        raise ValueError("动效模块或 pysubs2 缺失，请重新解压完整试用包或安装项目依赖。") from exc
    task_dir = Path(task_dir)
    # A owns the final frame geometry and styles; D owns the effect tags.
    baseline_path, _ = prepare_subtitles(segments, template, task_dir, media, preserve_lines=True)
    baseline = pysubs2.load(str(baseline_path), encoding="utf-8")
    d_template = map_d_template(template, media)
    write_json(task_dir / "d_effective_config.json", d_template)
    values = [asdict(segment) for segment in segments]
    chapters = template.get("chapters")
    render_kwargs = dict(template=deepcopy(d_template),
                         chapters=deepcopy(chapters),
                         out_path=str(task_dir / "d_raw.ass"), effects_on=True)
    if "meta_path" in inspect.signature(effects.render_ass).parameters:
        render_kwargs["meta_path"] = str(task_dir / "d_highlights.json")
    rendered = effects.render_ass(deepcopy(values), **render_kwargs)
    generated = pysubs2.load(str(rendered), encoding="utf-8")
    body = [event for event in generated if not event.is_comment and event.style != "Badge"]
    issues = []
    if len(body) != len(segments):
        issues.append({"code": "cue_count_changed", "expected": len(segments), "actual": len(body)})
    for segment, event in zip(segments, body):
        if _plain_ass(event.text) != segment.text:
            issues.append({"cue": segment.index, "code": "text_or_lines_changed"})
        if max(abs(event.start - round(segment.start * 1000)),
               abs(event.end - round(segment.end * 1000))) > 5:
            issues.append({"cue": segment.index, "code": "timing_changed"})
        colors = re.findall(r"\\(?:1?c)&H([0-9A-Fa-f]+)&", event.text)
        highlight = d_template["colors"]["highlight"][-6:].upper()
        primary = d_template["colors"]["primary"][-6:].upper()
        if (len(colors) > 2 or (highlight != primary and
                sum(color[-6:].upper() == highlight for color in colors) > 1)):
            issues.append({"cue": segment.index, "code": "multiple_highlight_spans"})
        fades = re.findall(r"\\fad\((\d+),(\d+)\)", event.text)
        if fades != [(str(template["fade_in_ms"]), "0")]:
            issues.append({"cue": segment.index, "code": "fade_changed"})
    badges = [event for event in generated if not event.is_comment and event.style == "Badge"]
    if not chapters and badges:
        issues.append({"code": "unexpected_chapter"})
    if chapters:
        if len(badges) != len(chapters):
            issues.append({"code": "chapter_count_changed"})
        for chapter, event in zip(chapters, badges):
            if (_plain_ass(event.text) != chapter["label"]
                    or abs(event.start - round(chapter["start"] * 1000)) > 5):
                issues.append({"code": "chapter_changed"})
            if event.end - event.start > template["chapter_badge_ms"] + 5:
                issues.append({"code": "chapter_duration_exceeded"})
    report = dict(schema_version=1, owner="B", quality_status="not_tested",
                  accepted=False, ok=not issues, issues=issues,
                  message="本次只检查跨模块契约；实际画面观感仍需人工复核。")
    write_json(task_dir / "d_contract.json", report)
    if issues:
        raise ValueError("D 输出改变字幕正文、分行、时间或动效约定，已阻止导出；详情见 d_contract.json。")

    # Keep A's actual resolution, typeface, outline, shadow and safe margins.
    # D's fixed virtual canvas must not stretch A's text on arbitrary aspect ratios.
    faces = [event for event in baseline if event.style == "RoleA"]
    shadows = [event for event in baseline if event.style == "RoleAShadow"]
    for face, shadow, event in zip(faces, shadows, body):
        # Preserve A's alignment and per-cue width while applying D's highlight tags.
        prefix = re.match(r"\{\\an[123]\\fscx\d+\}", face.text)
        # Keep D's static highlights when the user turns subtitle animation off.
        face.text = event.text if template.get("effects", True) else re.sub(
            r"\{\\fad\([^)]*\)\}", "", event.text)
        if prefix:
            if template.get("preset") == "quote":
                face.text = face.text.replace(r"\N", " ")
            face.text = prefix.group() + face.text
        fade = re.search(r"\\fad\([^)]*\)", face.text)
        if fade:
            shadow.text = "{" + fade.group() + "}" + shadow.text
    if badges:
        width, height = media["width"], media["height"]
        scale_x = width / float(generated.info["PlayResX"])
        scale_y = height / float(generated.info["PlayResY"])
        badge_style = deepcopy(generated.styles["Badge"])
        badge_style.marginl = round(badge_style.marginl * scale_x)
        badge_style.marginr = round(badge_style.marginr * scale_x)
        badge_style.marginv = round(badge_style.marginv * scale_y)
        baseline.styles["Badge"] = badge_style
        for event in badges:
            event.text = re.sub(r"\\pos\((\d+),(\d+)\)",
                                lambda m: rf"\pos({round(int(m[1]) * scale_x)},{round(int(m[2]) * scale_y)})",
                                event.text)
            event.layer = 2
            baseline.append(event)
    output = task_dir / "effects.ass"
    baseline.save(str(output), encoding="utf-8")
    return output


def d_preview_adapters():
    """Explicit opt-in factory. Does not imply D has passed acceptance."""
    from .pipeline import PipelineAdapters

    return PipelineAdapters(effect_builder=build_d_effects)


def release_adapters():
    """One default workflow for Python, CLI, HTTP and the double-click launcher."""
    from .pipeline import PipelineAdapters
    from .slip_detect import detect_local_suggestions
    from .verify import verify

    return PipelineAdapters(
        effect_builder=build_d_effects,
        verifier=verify,
        local_analyzer=detect_local_suggestions,
    )


def static_adapters():
    """Explicit static rendering option, retaining E's quality report."""
    from .pipeline import PipelineAdapters
    from .slip_detect import detect_local_suggestions
    from .verify import verify

    return PipelineAdapters(verifier=verify, local_analyzer=detect_local_suggestions)
