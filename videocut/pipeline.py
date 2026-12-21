"""B-owned noninteractive workflow; UI and CLI use this exact function."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import importlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
import traceback
from typing import Callable, Optional
import uuid

from . import candidates as candidate_contract
from .media import check_tools, inspect_media, render_video, silence_candidates, verified_silences
from .transcribe import transcribe_with_cache
from .subtitle_style import list_presets, load_template, normalize_font_name

STAGES = ("识别", "字幕", "动效", "导出")
CHECK_CATEGORIES = ("字幕准确", "断句与标点", "同步与时间轴", "视觉与动效", "输出完整", "速度与可靠性")


def validate_quality_report(report):
    if not isinstance(report, dict) or not isinstance(report.get("checks"), list):
        raise ValueError("自检模块必须返回含六类 checks 的报告对象。")
    checks = report["checks"]
    if (len(checks) != len(CHECK_CATEGORIES)
            or any(not isinstance(check, dict) for check in checks)
            or {check.get("category") for check in checks} != set(CHECK_CATEGORIES)
            or any(check.get("status") not in {"passed", "failed", "partial", "not_tested"}
                   for check in checks)):
        raise ValueError("自检报告必须包含六个不重复的类别与有效状态。")
    json.dumps(report, ensure_ascii=False, allow_nan=False)
    statuses = {check["status"] for check in checks}
    return ("failed" if "failed" in statuses else "passed" if statuses == {"passed"}
            else "partial" if "partial" in statuses or "passed" in statuses else "not_tested")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     suffix=".tmp", delete=False) as handle:
        pending = Path(handle.name)
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


@dataclass
class GenerateOptions:
    video: str
    output_dir: str = "results"
    trim_silence: bool = False
    template: Optional[str] = None
    model_name: str = "paraformer-zh"
    segment_length: int = 30
    silence_threshold: float = 1.8
    silence_padding: float = 0.25
    mode: str = "quick"
    auto_apply: bool = False
    review_task: Optional[str] = None
    selected_ids: tuple = ()
    target_orientation: Optional[str] = None
    fit_mode: str = "off"
    hotword: str = ""
    reference_file: str = ""
    reference_name: str = ""
    reference_id: str = ""
    reference_format: str = ""
    font: str = ""
    reburn_task: Optional[str] = None
    rebuild_plan: bool = False
    edited_subtitles: Optional[tuple] = None
    preset: Optional[str] = None
    local_review: bool = False
    audio_mode: Optional[str] = None
    punctuation: bool = False
    speakers: bool = False
    music: bool = False
    chapters: str = ""
    subtitle_scale: int = 100
    subtitle_bottom: Optional[int] = None
    subtitle_style: Optional[dict] = None
    # 03 手动剪段：原片时间轴上的多段删除，区间重叠会自动合并。
    manual_cuts: tuple = ()
    # 05 变速与转场：整片倍率、分段倍率和转场点，全部走同一条时间映射。
    speed: float = 1.0
    speed_ranges: tuple = ()
    transitions: tuple = ()
    # 04 无人声逐处审阅：开关只产出候选，silence_ids 里的确认项才会被剪。
    silence_ids: tuple = ()
    # 06b 配乐曲目与音量。
    music_track: Optional[str] = None
    music_volume: Optional[float] = None
    # 12 允许空字幕：主动清空时保留空字幕条目，并允许只导出音画。
    allow_empty_subtitles: bool = False
    # 进阶版：C 的候选与用户的逐项决定。
    candidates: tuple = ()
    decisions: tuple = ()
    base_task: Optional[str] = None
    subtitle_style: Optional[dict] = None
    hide_fillers: bool = False
    line_mode: str = "double"
    hidden_filler_ids: tuple = ()
    visible_filler_ids: tuple = ()


@dataclass
class PipelineAdapters:
    # A: () -> JSON-serializable template
    template_loader: Optional[Callable] = None
    # C: (TranscriptResult, template) -> SubtitleSegment[]; None uses bundled C.
    subtitle_builder: Optional[Callable] = None
    # D: (SubtitleSegment[], template, task_dir, media) -> ASS/SRT Path
    effect_builder: Optional[Callable] = None
    # E: (result_manifest) -> six-category quality report
    verifier: Optional[Callable] = None
    # C (Phase 2): (TranscriptResult, media) -> list[dict] local slip/filler suggestions
    local_analyzer: Optional[Callable] = None


def load_adapters(spec=None):
    if not spec:
        from .team_adapters import release_adapters
        return release_adapters()
    module, separator, factory = spec.partition(":")
    if not separator:
        raise ValueError("适配器请使用 模块名:工厂函数 格式。")
    adapters = getattr(importlib.import_module(module), factory)()
    if not isinstance(adapters, PipelineAdapters):
        raise TypeError("适配器工厂必须返回 PipelineAdapters。")
    return adapters


class GenerationError(RuntimeError):
    def __init__(self, stage, message, task_dir):
        super().__init__(message)
        self.stage, self.task_dir = stage, str(task_dir)


def canonical_segments(segments, duration, *, allow_empty=False):
    """Normalize cue order and timing.

    ``allow_empty`` keeps deliberately cleared cues recoverable (12) while still
    rejecting impossible timing; recognition failures are reported earlier.
    """
    from .output.local import SubtitleSegment
    result, previous_end = [], 0.0
    for number, value in enumerate(segments, 1):
        value = value if isinstance(value, SubtitleSegment) else SubtitleSegment(**value)
        start, end = round(float(value.start), 3), round(float(value.end), 3)
        if (not math.isfinite(start) or not math.isfinite(end) or start < 0
                or end <= start or start < previous_end or end > duration + 0.05
                or not isinstance(value.text, str)
                or (not value.text.strip() and not allow_empty)
                or "\n\n" in value.text or "\r" in value.text):
            raise ValueError(f"第 {number} 条字幕的文本或时间轴无效，请检查字幕模块。")
        result.append(SubtitleSegment(number, start, end, value.text))
        previous_end = end
    if not result and not allow_empty:
        raise ValueError("没有可用字幕，请检查原片是否包含可识别的口播。")
    return result


def write_srt(segments, path):
    """Skip empty cues and renumber continuously so players never show blank rows."""
    def timestamp(seconds):
        millis = round(seconds * 1000)
        hours, millis = divmod(millis, 3600000)
        minutes, millis = divmod(millis, 60000)
        secs, millis = divmod(millis, 1000)
        return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"
    visible = [s for s in segments if str(s.text).strip()]
    body = "\n\n".join(
        f"{number}\n{timestamp(s.start)} --> {timestamp(s.end)}\n{s.text}"
        for number, s in enumerate(visible, 1))
    Path(path).write_text(body + "\n" if body else "", encoding="utf-8")


def protect_candidates(rows, transcript, template):
    """08：合并本地与模型候选后重新执行 C 的保护规则。"""
    terms = [term for term in (*template.get("protected_terms", ()),
                               *template.get("accent_terms", ()))
             if isinstance(term, str) and term.strip()]
    text, chars = transcript.full_text, transcript.chars
    spans = []
    for term in terms:
        position = text.find(term)
        while position >= 0:
            last = position + len(term) - 1
            if last < len(chars):
                spans.append((chars[position].start, chars[last].end))
            position = text.find(term, position + 1)
    kept, dropped = [], []
    for row in rows:
        start, end = float(row["start"]), float(row["end"])
        if (start < 0 or end <= start or end > transcript.duration + 0.05
                or any(start < span_end and end > span_start for span_start, span_end in spans)):
            dropped.append(dict(row, blocked_reason="与受保护的术语或正常原话冲突。"))
        else:
            kept.append(row)
    return kept, dropped


def generate(options, *, adapters=None, on_event=None, task_id=None):
    """Produce checked outputs or raise GenerationError. Never prompts for input."""
    adapters = adapters if adapters is not None else load_adapters()
    task_id = task_id or uuid.uuid4().hex
    if not task_id.isalnum() or len(task_id) > 64:
        raise ValueError("任务标识无效。")
    task_dir = Path(options.output_dir).resolve() / task_id
    task_dir.mkdir(parents=True, exist_ok=False)
    stage, started, stage_started = "校验", time.monotonic(), time.monotonic()
    timings = {}
    warnings = []
    integration = {"A": True, "C": True,
                   "D": bool(adapters.effect_builder), "E": bool(adapters.verifier)}
    events = []

    def emit(name, status, message):
        nonlocal stage, stage_started
        now = time.monotonic()
        if name != stage:
            timings[stage] = round(now - stage_started, 3)
            stage_started, stage = now, name
        event = dict(task_id=task_id, stage=name, status=status, message=message,
                     elapsed_seconds=round(now - started, 3),
                     timestamp=datetime.now(timezone.utc).isoformat())
        events.append(event)
        write_json(task_dir / "progress.json", events)
        if on_event:
            on_event(event)

    try:
        emit("校验", "running", "正在检查视频和处理环境。")
        if type(options.trim_silence) is not bool:
            raise ValueError("自动删停顿必须是开启或关闭。")
        if options.mode not in ("quick", "advanced") or type(options.auto_apply) is not bool or type(options.local_review) is not bool:
            raise ValueError("无效的剪辑模式。")
        if options.mode == "quick" and options.auto_apply:
            raise ValueError("快剪不支持自动应用精简，请先审阅后勾选。")
        if options.mode == "advanced" and options.local_review:
            raise ValueError("本地口误审阅仅用于快剪模式。")
        if options.selected_ids and not options.review_task or options.review_task and options.auto_apply:
            raise ValueError("请选择一种应用建议的方式。")
        if options.review_task and options.local_review:
            raise ValueError("不能同时生成建议并应用已有建议。")
        if options.target_orientation not in (None, "portrait", "landscape"):
            raise ValueError("目标画幅只能是 portrait、landscape 或留空。")
        if options.fit_mode not in ("off", "auto", "crop", "pad", "blurpad", "multi"):
            raise ValueError("缩放/裁切模式只能是 off、auto、crop、pad、blurpad 或 multi（多人跟拍）。")
        if options.fit_mode != "off" and not options.target_orientation:
            raise ValueError("开启缩放/裁切时请指定目标画幅（portrait 或 landscape）。")
        if not isinstance(options.hotword, str) or len(options.hotword) > 1000:
            raise ValueError("识别热词必须是 1000 字以内的文本。")
        for key in ("reference_file", "reference_name", "reference_id", "reference_format"):
            if not isinstance(getattr(options, key), str):
                raise ValueError("参考文稿参数无效。")
        reference_text, reference_name, reference_format = "", "", ""
        if options.reference_file:
            from .reference_text import read_reference_file
            loaded_reference = read_reference_file(
                options.reference_file, name=options.reference_name or None)
            reference_text = loaded_reference["text"]
            reference_name = loaded_reference["name"]
            reference_format = options.reference_format or loaded_reference.get("format", "")
        elif options.reference_name or options.reference_id:
            raise ValueError("参考文稿文件无效，请重新上传。")
        font = normalize_font_name(options.font)
        if type(options.hide_fillers) is not bool:
            raise ValueError("字幕隐藏语气词必须是开启或关闭。")
        if options.line_mode not in ("double", "single"):
            raise ValueError("字幕行模式只能是 double 或 single。")
        for key in ("hidden_filler_ids", "visible_filler_ids"):
            values = getattr(options, key)
            if not isinstance(values, (tuple, list)) or any(type(item) is not int for item in values):
                raise ValueError("语气词逐条隐藏/恢复标识无效。")
        if bool(options.reburn_task) != (options.edited_subtitles is not None):
            raise ValueError("重新烧录字幕必须同时提供原任务标识和修改后的字幕列表。")
        if type(options.allow_empty_subtitles) is not bool:
            raise ValueError("允许空字幕必须是开启或关闭。")
        if options.silence_ids and not options.trim_silence:
            raise ValueError("请先开启无人声审阅，再选择要剪掉的停顿。")
        if any(not isinstance(item, str) for item in options.silence_ids):
            raise ValueError("停顿候选标识无效。")
        if options.base_task is not None and (
                not isinstance(options.base_task, str) or len(options.base_task) != 32
                or not options.base_task.isalnum()):
            raise ValueError("关联的原任务标识无效。")
        if options.music_track is not None:
            from .studio import TRACK_IDS
            if options.music_track not in (*TRACK_IDS, "deep"):
                raise ValueError(f"配乐曲目不存在：{options.music_track}")
        if options.music_volume is not None:
            if type(options.music_volume) not in (int, float) or not 0 <= options.music_volume <= 1:
                raise ValueError("配乐音量应在 0 到 1 之间。")
        if options.music_track is not None or options.music_volume is not None:
            if not options.music:
                raise ValueError("未开启配乐时不能设置曲目或音量。")
        from .editor import SPEED_CHOICES, normalize_transitions
        if options.speed not in SPEED_CHOICES:
            raise ValueError("变速倍率只能是 0.5、1、1.5 或 2。")
        transitions = normalize_transitions(options.transitions)
        effective_fit = ("auto" if options.target_orientation and options.fit_mode == "off"
                         else options.fit_mode)
        check_tools()
        media = inspect_media(options.video)
        from .editor import normalize_speed_ranges
        normalize_speed_ranges(options.speed_ranges, media["duration"])
        manual_cuts = []
        for number, row in enumerate(options.manual_cuts or (), 1):
            if not isinstance(row, dict):
                raise ValueError(f"第 {number} 段手动剪段无效。")
            try:
                start, end = float(row["start"]), float(row["end"])
            except (KeyError, TypeError, ValueError):
                raise ValueError(f"第 {number} 段手动剪段缺少起止时间。") from None
            if not (math.isfinite(start) and math.isfinite(end)) or start < 0 \
                    or end <= start or (not options.reburn_task and end > media["duration"] + 0.05):
                raise ValueError(f"第 {number} 段手动剪段超出原片范围。")
            manual_cuts.append(dict(start=round(start, 3), end=round(end, 3)))
        candidate_items = candidate_contract.normalize(options.candidates, media["duration"])
        candidate_contract.decide(candidate_items, options.decisions)
        raw_template = {}
        if options.template:
            raw_template = json.loads(Path(options.template).read_text(encoding="utf-8-sig"))
        elif adapters.template_loader:
            raw_template = adapters.template_loader()
        if not isinstance(raw_template, dict):
            raise ValueError("模板配置必须是一个对象。")
        # Never pass {"preset": None} into Role A's load_template().
        if "preset" in raw_template and raw_template["preset"] in (None, ""):
            raw_template = {k: v for k, v in raw_template.items() if k != "preset"}
        preset_arg = options.preset if options.preset else None
        if options.subtitle_style is not None:
            raw_template = {**raw_template, "subtitle_style": options.subtitle_style}
        template = load_template(raw_template, preset=preset_arg)
        template["line_mode"] = options.line_mode
        template["manual_text"] = bool(options.edited_subtitles)
        if font:
            # A owns typography; apply the user's choice to both platform slots
            # so the same task stays portable and preserves one subtitle style.
            template["font_windows"] = font
            template["font_other"] = font
        if type(options.subtitle_scale) is not int or not 75 <= options.subtitle_scale <= 125:
            raise ValueError("字幕大小应在 75% 至 125% 之间。")
        template["subtitle_scale"] = options.subtitle_scale
        for profile in ("portrait", "landscape"):
            template[profile]["font_short_edge_ratio"] *= options.subtitle_scale / 100
        if options.subtitle_bottom is not None:
            if type(options.subtitle_bottom) is not int or not 8 <= options.subtitle_bottom <= 35:
                raise ValueError("字幕底边距应在 8% 至 35% 之间。")
            template["bottom_margin_ratio"] = options.subtitle_bottom / 100
        protected_terms = template.setdefault("protected_terms", [])
        if not isinstance(protected_terms, list):
            raise ValueError("模板保护词必须是列表。")
        for term in re.split(r"\s+", options.hotword.strip()):
            if term and term not in protected_terms:
                protected_terms.append(term)
        selected_font = normalize_font_name(
            font or template["font_windows" if os.name == "nt" else "font_other"])
        extra_fonts, font_entry = [], None
        try:
            from .fonts import resolve_font_choice
            # Only a font explicitly chosen by the user (the settings value)
            # participates in pack resolution, so the bundled default keeps
            # working identically on machines without the font archive.
            if font:
                resolution = resolve_font_choice(font, template.get("font_weight", 500))
                if resolution is not None:
                    selected_font = resolution["ass_font"]
                    extra_fonts = resolution["files"]
                    font_entry = resolution["entry"]
                    template["font_windows"] = template["font_other"] = selected_font
                    template["resolved_library_font"] = selected_font
                elif str(font).lower().startswith("pack:"):
                    raise ValueError("所选字体包字体不可用，请重新导入字体素材包或改选系统字体。")
        except ValueError:
            raise
        except Exception as exc:
            warnings.append("商用字体库读取失败，将使用系统/内置字体：" + str(exc))
        write_json(task_dir / "effective_config.json",
                   dict(options=asdict(options), template=template, integration=integration))
        write_json(task_dir / "input_media.json", media)
        emit("校验", "completed", f"检查通过：{media['direction']}，{media['duration']:.1f} 秒。")

        emit("识别", "running", "正在准备本地语音识别，首次加载模型可能较慢。")
        cache_hit = False
        deleted, effective_video = [], media["path"]
        suggestions, chosen = [], []
        silence_items, blocked_rows = [], []
        plans, expected_duration = None, media["duration"]
        effective_media = dict(media)
        punctuation_report = None
        reburn_segments = None
        from .quality import video_plan, prepare_for_edit
        source_plan = video_plan(media)
        fit_plan, fit_report = None, None
        protection_path = None
        if options.reburn_task and not options.rebuild_plan:
            previous = options.reburn_task
            if not isinstance(previous, str) or len(previous) != 32 or not previous.isalnum():
                raise ValueError("重新烧录来源任务无效。")
            prev_dir = task_dir.parent / previous
            prev_result = json.loads((prev_dir / "result.json").read_text(encoding="utf-8"))
            from .transcribe import CharTimestamp, TranscriptResult
            raw_mapped = json.loads((prev_dir / "mapped_transcript.json").read_text(encoding="utf-8"))
            transcript = TranscriptResult(
                raw_mapped["video_file"], raw_mapped["full_text"], raw_mapped["duration"],
                [CharTimestamp(**c) for c in raw_mapped["chars"]],
            )
            deleted = list(prev_result.get("deletions") or [])
            fit_plan = prev_result.get("fit")
            saved_source = prev_result.get("clean_source")
            saved_path = Path(saved_source).resolve() if saved_source else None
            saved_source_ok = bool(
                saved_path and saved_path.is_file()
                and (saved_path == Path(media["path"]).resolve()
                     or saved_path.is_relative_to(task_dir.parent.resolve())))
            if saved_source_ok:
                # 优先沿用上次成片实际使用的 clean_source；它已经包含剪段、画幅适配
                # 和开场章节（intro_padded.mp4），不能再被 prev_dir/fitted.mp4 覆盖。
                effective_video = str(saved_path)
                effective_media = inspect_media(effective_video)
                if fit_plan and not fit_plan.get("skipped"):
                    fit_report = task_dir / "fit_report.json"
                    write_json(fit_report, fit_plan)
            else:
                if deleted or (fit_plan and not fit_plan.get("skipped")):
                    if not any((prev_dir / n).is_file() for n in ("trimmed.mp4", "fitted.mp4")):
                        raise ValueError("上次剪辑素材已清理，请重新生成。")
                if fit_plan and not fit_plan.get("skipped") and (prev_dir / "fitted.mp4").is_file():
                    effective_video = str(prev_dir / "fitted.mp4")
                    effective_media = inspect_media(effective_video)
                    fit_report = task_dir / "fit_report.json"
                    write_json(fit_report, fit_plan)
                elif deleted and (prev_dir / "trimmed.mp4").is_file():
                    effective_video = str(prev_dir / "trimmed.mp4")
                    effective_media = inspect_media(effective_video)
            # Current-video edits must run on the clean output timeline, never
            # on the original input. Preserve text edits and avoid a new ASR pass.
            if manual_cuts:
                from .clip_review import current_transcript, remap_edited_cues
                from .editor import build_plan, plan_duration, cut_video
                from .commands.cut_cmd import remap_transcript_for_cut
                if not saved_source_ok:
                    raise ValueError("当前无字幕素材不可用，不能安全剪辑，请重新生成。")
                transcript = current_transcript(prev_result, effective_video)
                duration = effective_media["duration"]
                if any(r["end"] > duration + .05 for r in manual_cuts):
                    raise ValueError("手动剪段超出当前视频范围。")
                # Use actual current media duration including an optional intro.
                transcript.duration = duration
                plans = build_plan(manual_cuts, duration)
                expected_duration = plan_duration(plans)
                if expected_duration < .2:
                    raise ValueError("剪辑将删除全部内容，请至少保留 0.2 秒。")
                source_cues = list(options.edited_subtitles if options.edited_subtitles is not None else json.loads(Path(prev_result["subtitles"]).read_text(encoding="utf8")))
                source_cues = [asdict(s) for s in canonical_segments(source_cues, duration, allow_empty=True)]
                reburn_segments, origins = remap_edited_cues(source_cues, plans, transcript)
                layout_rows = template.get("layout_rows", {})
                template["layout_rows"] = {new: layout_rows[old] for new, old in origins.items() if old in layout_rows}
                template["subtitle_style"] = {**(template.get("subtitle_style") or {}), "layout_rows": template["layout_rows"]}
                edited_video = task_dir / "trimmed.mp4"
                if not cut_video(effective_video, str(edited_video), manual_cuts, duration):
                    raise RuntimeError("手动剪辑失败，请查看详细日志。")
                effective_video = str(edited_video)
                effective_media = inspect_media(effective_video)
                if abs(effective_media["duration"] - expected_duration) > max(.1, expected_duration * .02):
                    raise ValueError("剪辑结果时长与计划不一致。")
                transcript = remap_transcript_for_cut(transcript, manual_cuts)
                deleted = [dict(row, manual=True) for row in manual_cuts]
                fit_plan = None
                warnings.append("已按当前视频时间轴剪辑，保留原任务可随时返回；跨切点的自改文字需预览复核。")
            cache_hit = True
            write_json(task_dir / "deletions.json", deleted)
            transcript.save(str(task_dir / "mapped_transcript.json"))
            emit("识别", "completed", "已复用原任务的识别与剪辑结果，跳过重新识别。")
        else:
            def recognition_event(kind, message):
                nonlocal cache_hit
                if kind == "cache_hit":
                    cache_hit = True
                    emit("识别", "running", "正在使用匹配的已有识别结果。")
                elif kind == "cache_invalid":
                    emit("识别", "running", "已有识别结果不匹配，正在重新识别。")

            rec_cfg = dict(model_name=options.model_name, segment_length=options.segment_length)
            if options.hotword.strip():
                rec_cfg["hotword"] = options.hotword.strip()
            transcript = transcribe_with_cache(
                media["path"], cache_dir=Path(options.output_dir).resolve() / "cache",
                config=rec_cfg,
                on_event=recognition_event, local_only=True)
            if not transcript.chars:
                raise ValueError("未识别到语音，请选择包含清晰口播的原片。")
            if abs(transcript.duration - media["duration"]) > 0.2:
                raise ValueError("识别结果与原片时长不一致，请重新识别。")
            transcript.save(str(task_dir / "transcript.json"))
            if options.review_task:
                previous = options.review_task
                if not isinstance(previous, str) or len(previous) != 32 or not previous.isalnum():
                    raise ValueError("建议来源无效。")
                review_dir = task_dir.parent / previous
                review = json.loads((review_dir / "result.json").read_text(encoding="utf-8"))
                original = json.loads((review_dir / "transcript.json").read_text(encoding="utf-8"))
                if review.get("mode") != options.mode or review.get("action") != "review" or original != transcript.to_dict():
                    raise ValueError("原片或转写已改变，请重新生成建议。")
                suggestions = review["suggestions"]
                ids = options.selected_ids
                if not ids or any(type(i) is not int for i in ids) or not set(ids) <= {r['id'] for r in suggestions}:
                    raise ValueError("请选择有效的建议。")
                chosen = [row for row in suggestions if row["id"] in ids]
            elif options.mode == "advanced":
                from .advanced import analyze
                emit("识别", "running", "正在分析口播内容，查找可以精简的原话。")
                suggestions = list(analyze(transcript))
                if adapters.local_analyzer:
                    local_rows = list(adapters.local_analyzer(transcript, media) or [])
                    for row in local_rows:
                        if row.get("kind") in ("长停顿", "停顿"):
                            continue
                        s, e = float(row["start"]), float(row["end"])
                        if not any(s < float(x["end"]) and e > float(x["start"]) for x in suggestions):
                            suggestions.append(dict(row))
                    suggestions.sort(key=lambda item: float(item["start"]))
                    for idx, item in enumerate(suggestions, 1):
                        item["id"] = idx
                if options.auto_apply:
                    chosen = suggestions
            elif options.local_review:
                emit("识别", "running", "正在本地检测可疑口误与重复，生成待审阅建议。")
                if adapters.local_analyzer:
                    suggestions = list(adapters.local_analyzer(transcript, media) or [])
                else:
                    suggestions = []
            if (options.mode == "advanced" or options.local_review) and not options.review_task:
                # B merges local and model suggestions; 08 protection must be
                # re-applied to the merged list, not only inside each producer.
                from .slip_detect import filter_protected_suggestions
                suggestions, _protected = filter_protected_suggestions(suggestions, transcript.chars)
                suggestions.sort(key=lambda item: float(item["start"]))
                chosen = []
                for index, item in enumerate(suggestions, 1):
                    item["id"] = index
                if options.mode == "advanced" and options.auto_apply:
                    chosen = list(suggestions)
            protection_path = None
            if suggestions or options.trim_silence:
                from .slip_detect import speech_protection_report
                protection_path = task_dir / "speech_protections.json"
                write_json(protection_path, speech_protection_report(
                    transcript, suggestions, media_path=media["path"]))
            if options.trim_silence:
                emit("识别", "running", "正在逐处检测无人声片段。")
                silence_items = silence_candidates(
                    media["path"], media["duration"],
                    threshold=options.silence_threshold, padding=options.silence_padding,
                    protected=[(c.start, c.end) for c in transcript.chars])
                wanted = set(options.silence_ids)
                if not wanted <= {item["id"] for item in silence_items}:
                    raise ValueError("请选择有效的停顿候选。")
                for item in silence_items:
                    if item["id"] not in wanted:
                        continue
                    if not item["deletable"]:
                        raise ValueError(f"该停顿已被保护，不能删除：{item['protect_reason']}")
                    deleted.append(dict(start=item["start"], end=item["end"], silence_id=item["id"]))
            for row in manual_cuts:
                deleted.append(dict(start=row["start"], end=row["end"], manual=True))
            for row in candidate_contract.of_type(candidate_items, "cut", "accepted"):
                deleted.append(dict(start=row["start"], end=row["end"], candidate_id=row["id"]))
            for row in chosen:
                end = float(row['end'])
                if str(row.get('text', '')).strip() in {'呃', '额', '嗯', '啊'}:
                    from .media import refine_filler_end
                    following = next((c for c in transcript.chars if c.start >= end and c.char not in {'呃', '额', '嗯', '啊'}), None)
                    limit = min(media['duration'], (following.start + 0.18) if following else end + 0.9)
                    end = refine_filler_end(media['path'], end, limit)
                deleted.append(dict(start=row['start'], end=end, suggestion_id=row['id']))
            # 08：所有来源合并后重新执行保护规则；被拒绝的候选区间是其他入口的禁区。
            deleted, protected_rows = protect_candidates(deleted, transcript, template)
            blocked_rows = list(protected_rows)
            for row in blocked_rows:
                warnings.append(f"已按保护规则放弃删除 {row['start']}–{row['end']} 秒：{row['blocked_reason']}")
            rejected = candidate_contract.rejected_spans(candidate_items)
            if rejected:
                guarded = []
                for row in deleted:
                    if candidate_contract.overlaps(row["start"], row["end"], rejected):
                        blocked_rows.append(row)
                        warnings.append(f"已拒绝的候选区间不会被其他入口删除：{row['start']}–{row['end']} 秒。")
                    else:
                        guarded.append(row)
                deleted = guarded
            deleted.sort(key=lambda item: item['start'])
            time_edit = bool(deleted) or options.speed != 1.0 or bool(options.speed_ranges) or bool(options.transitions)
            if (time_edit or effective_fit != "off") and source_plan["filters"]:
                emit("识别", "running", "正在转换原片色彩或帧率。")
                effective_video = prepare_for_edit(effective_video, task_dir / "prepared.mkv", source_plan)
            if time_edit:
                from .slip_detect import DeleteTask, SlipType
                from .editor import build_plan, plan_duration, cut_video
                from .commands.cut_cmd import remap_transcript_for_cut
                tasks = [DeleteTask(SlipType.REPLACE if 'suggestion_id' in r else SlipType.SILENCE,
                                    r['start'], r['end'], '', '') for r in deleted]
                # Keep the plain four-argument call when nothing changes speed or transitions.
                extra = {}
                if options.speed != 1.0 or options.speed_ranges or options.transitions:
                    extra = dict(speed=options.speed, speed_ranges=options.speed_ranges,
                                 transitions=options.transitions)
                plans = build_plan(tasks, transcript.duration, **extra)
                expected_duration = plan_duration(plans)
                if not plans or expected_duration < 0.2:
                    raise ValueError("剪辑将删除全部内容，请保留更多片段。")
                edit_source = effective_video
                effective_video = str(task_dir / "trimmed.mp4")
                if not cut_video(edit_source, effective_video, tasks, transcript.duration, **extra):
                    raise RuntimeError("剪辑失败，请查看日志后重试。")
                # 05：按实际渲染输入时长核对变速与转场后的结果。
                actual_duration = inspect_media(effective_video)["duration"]
                if abs(actual_duration - expected_duration) > max(0.1, expected_duration * 0.02):
                    raise ValueError("剪辑结果时长与计划不一致，请查看详细日志。")
                transcript = remap_transcript_for_cut(transcript, tasks, **extra)
            write_json(task_dir / "deletions.json", deleted)
            transcript.save(str(task_dir / "mapped_transcript.json"))
            if effective_fit != "off" and options.target_orientation:
                emit("识别", "running", "正在按目标画幅缩放/裁切视频（保护人物主体）。")
                from .render.effects import fit_video
                fitted_path = task_dir / "fitted.mp4"
                fit_plan = fit_video(effective_video, str(fitted_path),
                                     options.target_orientation, effective_fit)
                fit_report = task_dir / "fit_report.json"
                write_json(fit_report, fit_plan)
                if not fit_plan.get("skipped"):
                    effective_video = fit_plan["video"]
                    effective_media = inspect_media(effective_video)
                if not fit_plan.get("subject_kept", True):
                    warnings.append("强制裁切模式下人物保守区未能完整保留，建议改用 auto、blurpad 或 pad 模式。")
            emit("识别", "completed", "语音识别完成。" +
                 (f"已剪去 {len(deleted)} 处。" if deleted else "保留全部原片内容。"))

        if options.rebuild_plan:
            from .clip_review import project_plan_subtitles
            reburn_segments = project_plan_subtitles(options, task_dir.parent, plans, task_dir / "transcript.json")

        # C 的“原文 -> 显示文字”独立成层。隐藏语气词和拖音合并只影响
        # 字幕字符，不删音视频；原始转写和映射后的原稿仍分别保存。
        from .speech_tools import build_display_transcript, local_term_suggestions
        display_transcript, display_audit = build_display_transcript(
            transcript, hide_fillers=options.hide_fillers,
            hidden_filler_ids=options.hidden_filler_ids or (),
            visible_filler_ids=options.visible_filler_ids or (),
            hotword=options.hotword, reference_text=reference_text,
            reference_name=reference_name)
        display_audit["timeline"] = "cut"
        if reference_text and isinstance(display_audit.get("reference_alignment"), dict):
            display_audit["reference_alignment"]["source_format"] = reference_format
        write_json(task_dir / "display_transcript.json", display_transcript.to_dict())
        write_json(task_dir / "display_edits.json", display_audit)
        reference_text_path = reference_alignment_path = None
        if reference_text:
            reference_text_path = task_dir / "reference_text.txt"
            reference_text_path.write_text(reference_text, encoding="utf-8")
            reference_report = display_audit.get("reference_alignment") or {}
            reference_alignment_path = task_dir / "reference_alignment.json"
            write_json(reference_alignment_path, reference_report)
            reference_counts = reference_report.get("counts") or {}
            corrected = int(reference_counts.get("homophone_corrections", 0))
            changed_chars = int(reference_counts.get("homophone_chars", 0))
            differences = int(reference_counts.get("voice_differences", 0))
            if corrected or changed_chars:
                message = f"参考文稿已校正 {corrected} 处同音写法（{changed_chars} 个字）"
                message += (f"；另有 {differences} 处与语音不同，按人声保留。"
                            if differences else "；其余内容以人声识别为准。")
                warnings.append(message)
            elif differences:
                warnings.append(
                    f"参考文稿与语音有 {differences} 处不同，全部按人声保留；未改字幕字词。")
            if (reference_report.get("matched_asr_chars") == 0
                    and reference_report.get("reference_chars", 0) > 0):
                warnings.append("参考文稿与本次语音没有可对齐的连续同音片段，已完全按人声处理。")
        if display_audit["hidden_fillers"]:
            warnings.append(
                f"字幕已隐藏 {len(display_audit['hidden_fillers'])} 处语气词；"
                "原声、时长和原始转写均未改动，可在 display_edits.json 逐条恢复。")
        if display_audit["merged_elongations"]:
            warnings.append(
                f"已合并 {len(display_audit['merged_elongations'])} 处拖音重复用于显示；"
                "合并后的字覆盖完整发音时间，原声和原始转写未改。")
        if display_audit.get("hotword_corrections"):
            warnings.append(
                f"已按用户热词纠正显示层 {len(display_audit['hotword_corrections'])} 处近音字；"
                "原始转写保留，处理见 display_edits.json。")
        if display_audit.get("number_normalizations"):
            warnings.append(
                f"已将显示层 {len(display_audit['number_normalizations'])} 处中文数量词规范为阿拉伯数字；"
                "原始转写保留。")
        if (font_entry is not None and not font_entry.get("has_cjk")
                and re.search(r"[\u3400-\u9fff]", display_transcript.full_text)):
            warnings.append(
                f"所选商用字体「{font_entry.get('label') or font_entry.get('family')}」"
                "缺少部分中文字形，缺失字会回退到内置字体；请预览确认实际字形。")
        # 术语建议只做整词、同音、带语境的候选；不全局替换“时间/对”。
        term_suggestions, term_error = [], ""
        try:
            from .subtitle_segmentation import Glossary, Term
            extra_terms = [term for source in (
                template.get("protected_terms", ()), template.get("accent_terms", ()))
                for term in source if isinstance(term, str) and term.strip()]
            term_suggestions = local_term_suggestions(
                display_transcript,
                Glossary.default().merged(Glossary(Term(term, "custom") for term in extra_terms)),
                hotwords=options.hotword)
        except Exception as exc:
            term_error = str(exc)
            warnings.append("本地术语建议暂不可用：" + term_error)
        term_report = dict(
            schema_version=1, owner="C", backend=options.model_name,
            hotwords_supported=options.model_name != "sensevoice",
            hotword=options.hotword, suggestions=term_suggestions,
            applied_hotword_corrections=display_audit.get("hotword_corrections", []),
            error=term_error,
            note=("热词由 Paraformer 送入识别器，并在显示层按同音近写校正；原始转写保留。"
                  if options.model_name != "sensevoice"
                  else "SenseVoice 不支持模型热词；显示层按热词校正同音近写，原始转写保留；其余候选须人工接受。"),
        )
        term_path = task_dir / "term_suggestions.json"
        write_json(term_path, term_report)
        # 16: original-quote and chapter boundaries for D/E, after B's cut
        # timeline is known. No candidate is shown before its valid end.
        content_path = None
        try:
            from .advanced import content_candidates
            content_report = content_candidates(display_transcript)
            content_path = task_dir / "content_candidates.json"
            write_json(content_path, content_report)
            if not options.candidates and not options.reburn_task:
                candidate_items.extend(candidate_contract.from_content_report(content_report, plans, media["duration"]))
                proposed = []
                for row in suggestions:
                    proposed.append(dict(type="cut", start=row["start"], end=row["end"], quote=row.get("text", ""),
                        text=row.get("text", ""), reason=row.get("reason", ""), source="C"))
                unique = {candidate_contract.stable_id(r["type"], r["start"], r["end"]): r for r in proposed}
                candidate_items.extend(candidate_contract.normalize(list(unique.values()), media["duration"]))
        except Exception as exc:
            warnings.append("重点/章节原话候选未生成：" + str(exc))

        emit("字幕", "running", "正在整理字幕与时间轴。")
        if reburn_segments is not None:
            segments = reburn_segments
            subtitle_report = None
        elif options.edited_subtitles is not None:
            segments = list(options.edited_subtitles)
            subtitle_report = None
        elif adapters.subtitle_builder:
            segments = adapters.subtitle_builder(display_transcript, template)
            subtitle_report = None
        else:
            from .team_adapters import build_subtitles
            caption_input = display_transcript
            if options.punctuation:
                try:
                    from .speech_tools import punctuate
                    caption_input, punctuation_report = punctuate(display_transcript)
                except Exception as exc:
                    warnings.append(f"标点模型不可用，已使用规则标点。{exc}")
            segments, c_report = build_subtitles(caption_input, template, effective_media)
            c_report["display"] = dict(
                raw_char_count=display_audit["raw_char_count"],
                display_char_count=display_audit["display_char_count"],
                hidden_filler_ids=display_audit["hidden_filler_ids"],
                merged_elongations=len(display_audit["merged_elongations"]),
                raw_text="".join(c.char for c in transcript.chars),
                display_text=display_transcript.full_text,
            )
            subtitle_report = task_dir / "subtitle_report.json"
            write_json(subtitle_report, c_report)
            hard_failures = ("protected_term_split", "number_unit_split", "abbreviation_split",
                             "uncovered_chars", "empty_cue", "overlap")
            if any(c_report["validation"]["counts"][name] for name in hard_failures):
                raise ValueError("C 字幕存在丢字、术语拆分或时间轴错误；详情见 subtitle_report.json。")
            if not c_report["validation"]["ok"]:
                warnings.append("C 字幕规则检查有待复核项，详情见 subtitle_report.json；未计为质量验收通过。")
        allow_empty = bool(options.allow_empty_subtitles or options.edited_subtitles)
        # 校对文字重烧时，字幕清单来自上一次成片时间轴；若上一次带开场章节，
        # effective_media 已包含 1.2s 开场，不能再用原转写时长校验而误判越界。
        subtitle_duration = effective_media["duration"] if options.edited_subtitles else transcript.duration
        segments = canonical_segments(segments, subtitle_duration, allow_empty=allow_empty)
        applied_corrections, skipped_corrections = candidate_contract.apply_corrections(
            segments, candidate_items, plans)
        for row in skipped_corrections:
            warnings.append(f"纠字候选 {row['id']} 未生效：{row['reason']}")
        visible_segments = [s for s in segments if str(s.text).strip()]
        from .text_review import review_subtitle_text, attach_text_review
        text_review = review_subtitle_text(visible_segments, timeline=display_transcript)
        text_review_path = task_dir / "text_review.json"
        write_json(text_review_path, text_review)
        if subtitle_report:
            # Retain C's raw evidence and expose B's extra checks in the shared report.
            c_report["b_text_review"] = text_review
            c_report["c_validation"] = c_report["validation"]
            counts = dict(c_report["validation"]["counts"])
            issues = dict(c_report["validation"]["issues"])
            for name, count in text_review["counts"].items():
                counts[name] = max(counts.get(name, 0), count)
                issues[name] = list(issues.get(name, [])) + text_review["issues"][name]
            c_report["validation"] = dict(c_report["validation"], counts=counts, issues=issues,
                ok=c_report["validation"]["ok"] and text_review["ok"])
            write_json(subtitle_report, c_report)
        warnings.append("字幕文本需要人工复核：" +
                        (f"发现 {sum(text_review['counts'].values())} 处重复词、拆词或可疑标点。"
                         if not text_review["ok"] else "规则未发现可疑项。") +
                        "详情见 text_review.json；未自动改字或删音频。")
        srt_path = task_dir / "subtitles.srt"
        write_srt(segments, srt_path)
        speaker_file, speaker_report_path = None, None
        if options.speakers:
            from .studio import speaker_cues
            speaker_file = task_dir / "speakers.srt"
            labelled, speaker_report = speaker_cues(
                effective_video, segments, return_report=True)
            write_srt(labelled, speaker_file)
            speaker_report_path = task_dir / "speaker_report.json"
            write_json(speaker_report_path, speaker_report)
            if template["preset"] == "interview":
                rows = dict(template.get("layout_rows", {}))
                for segment in labelled:
                    label = segment.text.partition("】")[0].lstrip("【")
                    if label.startswith("说话人") and label[3:].isdigit():
                        key = str(segment.index)
                        rows[key] = {"speaker": label, "side": "left" if int(label[3:]) % 2 else "right",
                                     **rows.get(key, {})}
                template["layout_rows"] = rows
                template["subtitle_style"] = {**(template.get("subtitle_style") or {}), "layout_rows": rows}
                write_json(task_dir / "effective_config.json",
                           dict(options=asdict(options), template=template, integration=integration))
        write_json(task_dir / "subtitles.json", [asdict(s) for s in segments])
        emit("字幕", "completed", f"字幕已生成，共 {len(visible_segments)} 条。")

        chapter_rows = candidate_contract.of_type(candidate_items, "chapter", "accepted")
        if chapter_rows:
            from .editor import map_time
            mapped_chapters = []
            for row in chapter_rows:
                at = map_time(plans, row["start"]) if plans else row["start"]
                if at is None:
                    warnings.append(f"章节「{row['text']}」的原话已被剪掉，未生成章节卡。")
                    continue
                mapped_chapters.append(dict(label=row["text"][:12], start=round(at, 3)))
            if mapped_chapters:
                template["chapters"] = sorted(mapped_chapters, key=lambda item: item["start"])
        if options.music:
            # 06b：曲目和音量随任务交给 D，并在成片清单里给出 E 的试听地址。
            from .studio import DEFAULT_TRACK
            template["music"] = dict(track=options.music_track or DEFAULT_TRACK,
                                     volume=1.0 if options.music_volume is None else options.music_volume)
        card_review = task_dir / "card_review.json"
        write_json(card_review, candidate_contract.mark_cards(candidate_items, deleted))

        emit("动效", "running", "正在准备字幕渲染。")
        layout_report = None
        if not visible_segments:
            # 12：没有任何可见字幕时只导出音画，不让空字幕文件参与渲染。
            asset = None
            warnings.append("本次没有可见字幕，成片只保留音画。")
        elif adapters.effect_builder:
            # Cleared cues remain in the editable draft, but are not drawable text.
            asset = Path(adapters.effect_builder(visible_segments, template, task_dir, effective_media)).resolve()
            if asset.suffix.lower() not in {".srt", ".ass"} or not asset.is_file():
                raise ValueError("动效模块没有提供有效的 ASS 或 SRT 渲染文件。")
        else:
            from .output.styled import prepare_subtitles
            asset, layout_report = prepare_subtitles(segments, template, task_dir, effective_media,
                                                     preserve_lines=not adapters.subtitle_builder)
        if layout_report is None and (task_dir / "layout.json").is_file():
            layout_report = task_dir / "layout.json"
        if (task_dir / "d_contract.json").is_file():
            warnings.append("动效契约检查已执行；实际画面观感和音画同步仍需人工复核。")
        missing = [name for name, connected in integration.items() if not connected]
        if missing:
            warnings.append("联调版本：" + "、".join(missing) + " 模块尚未正式接入，未通过全队成片验收。")
        emit("动效", "completed", "动效文件已准备。" if adapters.effect_builder
             else "已准备 A 的静态字幕排版，动效模块尚未接入。")

        emit("导出", "running", "正在渲染视频，完成后检查输出文件。")
        from .plan_cards import prepare as prepare_plan_cards
        asset, card_items = prepare_plan_cards(asset, candidate_items, deleted, plans,
            effective_media["duration"], effective_media, task_dir)
        write_json(card_review, card_items)
        final_path = task_dir / "final.mp4"
        from .framing import avoid_faces
        if asset is None:
            faces = dict(status="skipped", samples=0, moved=0, unresolved=0)
        else:
            asset, faces = avoid_faces(effective_video, asset, effective_media, task_dir)
        if faces.get("unresolved"):
            warnings.append("部分字幕没有足够空间避开人脸，请预览确认。")
        if faces["status"] in {"missing_opencv", "missing_model", "detector_failed", "decode_failed"}:
            warnings.append("人脸检测不可用，已沿用保守构图和原字幕位置。")
        audio_options = {"audio_mode": options.audio_mode} if options.audio_mode else {}
        if options.music:
            audio_options.update(music=True, music_track=options.music_track or DEFAULT_TRACK,
                                 music_volume=options.music_volume)
        if extra_fonts:
            audio_options["extra_fonts"] = tuple(str(path) for path in extra_fonts)
        if options.reburn_task and manual_cuts and options.chapters.strip():
            warnings.append("手动剪辑后的章节卡需重新定位，本次未叠加旧章节卡。")
        elif options.chapters.strip() and asset is None:
            warnings.append("本次没有可见字幕，章节卡未生成。")
        elif options.chapters.strip():
            from .studio import cards, has_opening_chapter, prepend_silent_intro
            chapter_text = options.chapters
            if plans:
                from .editor import map_time
                mapped_lines = []
                last_start = None
                for line in options.chapters.strip().splitlines():
                    match = re.fullmatch(r"(\d+):([0-5]\d)\s+(.{1,12})", line.strip())
                    if not match:
                        raise ValueError("章节格式应为「00:00 标题」，标题最多 12 字。")
                    original = int(match[1]) * 60 + int(match[2])
                    at = map_time(plans, original)
                    if at is None:
                        warnings.append(f"章节「{match[3]}」的原话已被剪掉，未生成章节卡。")
                        continue
                    if last_start is not None and at < last_start + 2:
                        warnings.append(f"章节「{match[3]}」剪后与其他章节间隔不足两秒，未生成章节卡。")
                        continue
                    last_start = at
                    total_ms = int(round(at * 1000))
                    mapped_lines.append(
                        f"{total_ms // 60000:02d}:{(total_ms // 1000) % 60:02d}.{total_ms % 1000:03d} {match[3]}")
                chapter_text = "\n".join(mapped_lines)
            shift_ms = 0
            intro_already_present = Path(effective_video).name == "intro_padded.mp4"
            if has_opening_chapter(chapter_text):
                from .output.local import SubtitleSegment
                # 重烧输入若已是上次生成的 intro_padded.mp4，说明 1.2s 开场已存在，
                # 字幕时间轴也已在旧任务里平移过，不能再叠加第二次开场或第二次平移；
                # 章节卡仍按 1.2s 偏移放置，但不应再次平移已含偏移的字幕事件。
                if not intro_already_present:
                    intro_video = task_dir / "intro_padded.mp4"
                    prepend_silent_intro(effective_video, intro_video, seconds=1.2)
                    effective_video = str(intro_video)
                    segments = [
                        SubtitleSegment(s.index, round(float(s.start) + 1.2, 3), round(float(s.end) + 1.2, 3), s.text)
                        for s in segments
                    ]
                    write_json(task_dir / "subtitles.json", [asdict(s) for s in segments])
                    write_srt(segments, task_dir / "subtitles.srt")
                shift_ms = 1200
            if chapter_text.strip():
                asset = cards(asset, chapter_text, expected_duration, task_dir, shift_ms=shift_ms,
                              shift_existing=not intro_already_present)
            else:
                warnings.append("所有章节时间都被剪掉，未生成章节卡。")
        rendered = render_video(effective_video, asset, final_path, **audio_options)
        processing = rendered if isinstance(rendered, dict) else {}
        if layout_report:
            layout = json.loads(Path(layout_report).read_text(encoding="utf-8"))
            if shifts := faces.get("layout_shift_up"):
                for cue in layout["cues"]:
                    plan = cue.get("layout")
                    start = str(((cue["start_ms"] + 5) // 10) * 10)
                    if plan and start in shifts:
                        dy = shifts[start]
                        plan["shift_up"] = dy
                        plan["bottom"] -= dy
                        plan["tag_bottom"] -= dy
                        plan["bounds"][1] -= dy
                        plan["bounds"][3] -= dy
                write_json(layout_report, layout)
            if warning := layout.get("preview", {}).get("font_warning"):
                warnings.append(warning)
        if processing.get("missing_glyphs"):
            warnings.append("字幕有缺字，请核对导出画面。实际加载字体：" +
                            "、".join(processing["render_fonts"]))
        processing["source_plan"] = source_plan
        processing["faces"] = faces
        processing["punctuation"] = punctuation_report
        write_json(task_dir / "processing.json", processing)
        output_media = inspect_media(final_path)
        render_input_media = inspect_media(effective_video)
        tolerance = max(1.0 / effective_media["fps"] if effective_media["fps"] else 0.05, 0.05)
        if (output_media["video_codec"] != "h264" or output_media["audio_codec"] != "aac"
                or output_media["width"] != effective_media["width"]
                or output_media["height"] != effective_media["height"]
                or abs(output_media["duration"] - render_input_media["duration"]) > tolerance + 0.001
                or (bool(visible_segments) and not srt_path.stat().st_size)):
            raise ValueError("导出文件的编码、画幅或时长不符合预期，请查看详细日志。")
        timings[stage] = round(time.monotonic() - stage_started, 3)
        action = (
            "apply" if (options.auto_apply or options.review_task)
            else "review" if (options.mode == "advanced" or options.local_review)
            else "quick"
        )
        result = dict(task_id=task_id, status="completed",
                      completion_level="integrated" if not missing else "integration",
                      mode=options.mode, suggestions=suggestions, applied_ids=[r['id'] for r in chosen],
                      action=action,
                      preset=options.preset or "default",
                      task_dir=str(task_dir), video=str(final_path), srt=str(srt_path),
                      subtitle_asset=str(asset), layout_report=str(layout_report) if layout_report else None,
                      subtitle_report=str(subtitle_report) if subtitle_report else None,
                      text_review=str(text_review_path),
                      transcript=(str(task_dir / "transcript.json")
                                  if (task_dir / "transcript.json").is_file() else None),
                      mapped_transcript=(str(task_dir / "mapped_transcript.json")
                                         if (task_dir / "mapped_transcript.json").is_file() else None),
                      display_transcript=str(task_dir / "display_transcript.json"),
                      display_edits=str(task_dir / "display_edits.json"),
                      reference_name=reference_name or None,
                      reference_text=str(reference_text_path) if reference_text_path else None,
                      reference_alignment=(str(reference_alignment_path)
                                           if reference_alignment_path else None),
                      reference_format=reference_format or None,
                      term_suggestions=str(term_path),
                      content_candidates=str(content_path) if content_path else None,
                      speech_protections=str(protection_path) if protection_path else None,
                      speakers=str(speaker_file) if speaker_file else None,
                      speaker_report=str(speaker_report_path) if speaker_report_path else None,
                      clean_source=str(effective_video if Path(effective_video).name != "prepared.mkv" else media["path"]),
                      fit=fit_plan,
                      fit_report=str(fit_report) if fit_report else None,
                      effect_report=str(task_dir / "d_contract.json") if (task_dir / "d_contract.json").is_file() else None,
                      highlights=str(task_dir / "d_highlights.json") if (task_dir / "d_highlights.json").is_file() else None,
                      quality_status="not_tested",
                      subtitles=str(task_dir / "subtitles.json"), input_media=media,
                      processing=processing, output_media=output_media, trim_silence=options.trim_silence,
                      deletions=deleted, cache_hit=cache_hit, integration=integration,
                      warnings=warnings, stage_seconds=timings,
                      elapsed_seconds=round(time.monotonic() - started, 3))
        # 03/04/05/12 与进阶版：给 E 的逐项影响、预览地址和版本关联。
        result.update(
            base_task=options.base_task,
            source_preview=dict(url=f"/files/{task_id}/source_video",
                                duration=media["duration"]),
            expected_duration=round(expected_duration, 3),
            plan=dict(speed=options.speed, speed_ranges=list(options.speed_ranges),
                      transitions=list(options.transitions),
                      segments=[asdict(item) for item in plans or ()]),
            silence_candidates=silence_items,
            applied_silences=[row["silence_id"] for row in deleted if "silence_id" in row],
            blocked=blocked_rows,
            candidates=candidate_items,
            candidate_impact=candidate_contract.impact(candidate_items, plans, media["duration"]),
            applied_corrections=applied_corrections,
            card_review=str(card_review),
            chapters=template.get("chapters"),
            visible_subtitles=len(visible_segments),
            music=dict(track=options.music_track, volume=options.music_volume,
                       preview=f"/api/music/{options.music_track or 'calm'}") if options.music else None,        )
        for row in candidate_items:
            row["preview"] = dict(url=f"/files/{task_id}/source_video",
                                  start=row["start"], end=row["end"])
        # E owns semantic/visual verification; this baseline never claims it ran.
        checks = [{"category": name, "status": "not_tested"} for name in CHECK_CATEGORIES]
        checks[4].update(status="partial", message="B 已核验编码、画幅、时长与文件；独立播放和 SRT 视觉对照待 E 核验。")
        if layout_report:
            checks[3].update(status="partial", message="已检查 A 字幕的行数和估算宽度；实际画面、遮挡和动效仍待核验。")
        report = {"owner": "B 联调基础检查，尚非 E 正式自检", "checks": checks}
        if adapters.verifier:
            try:
                verified_report = adapters.verifier(dict(result))
                result["quality_status"] = validate_quality_report(verified_report)
                report = verified_report
            except Exception as exc:
                warnings.append(f"自检模块运行失败，成片已保存，请重新自检：{exc}")
                report["error"] = str(exc)
        report = attach_text_review(report, text_review, text_review_path)
        if result["quality_status"] != "not_tested":
            result["quality_status"] = validate_quality_report(report)
        write_json(task_dir / "checks.json", report)
        result["checks"] = str(task_dir / "checks.json")
        write_json(task_dir / "result.json", result)
        emit("导出", "completed", "联调视频已生成，请查看尚未接入的模块。" if missing else "视频已生成，请预览并检查。")
        return result
    except Exception as exc:
        (task_dir / "result.json").unlink(missing_ok=True)
        (task_dir / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        error = dict(task_id=task_id, status="failed", stage=stage, message=str(exc),
                     next_action="请修正输入或查看详细日志后重试；原片未被覆盖。",
                     log=str(task_dir / "error.log"), task_dir=str(task_dir))
        write_json(task_dir / "error.json", error)
        emit(stage, "failed", str(exc))
        raise GenerationError(stage, str(exc), task_dir) from exc
    finally:
        try:
            (task_dir / "prepared.mkv").unlink(missing_ok=True)
        except OSError:
            pass  # A Windows file lock must not mask an export error or invalidate a finished job.
