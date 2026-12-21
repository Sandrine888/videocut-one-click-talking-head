"""Review and edit the current clean video, always using its own timeline."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path

from .transcribe import CharTimestamp, TranscriptResult


def load_mapped_transcript(result, directory):
    """Old results may omit the manifest field while retaining the sidecar."""
    paths = [Path(result["mapped_transcript"])] if result.get("mapped_transcript") else []
    paths.append(Path(directory) / "mapped_transcript.json")
    for path in paths:
        if path.is_file():
            return TranscriptResult.load(str(path))
    raise ValueError("该旧任务缺少剪辑时间轴记录，请从原片重新生成后编辑；已保存草稿未删除。")


def current_transcript(result, source):
    raw = load_mapped_transcript(result, result.get("task_dir") or Path(source).parent).to_dict()
    # Intro cards prepend silent frames after transcription; keep this offset
    # when reopening the clean source instead of cutting the wrong syllable.
    offset = max(0.0, float(result.get("output_media", {}).get("duration", raw["duration"]))
                 - float(raw["duration"]))
    if offset > 1.3:
        raise ValueError("原稿与当前视频时间轴不一致，请重新生成后剪辑。")
    offset = 1.2 if abs(offset - 1.2) < .12 else 0.0
    return TranscriptResult(str(source), raw["full_text"], raw["duration"] + offset,
                            [CharTimestamp(c["char"], c["start"] + offset, c["end"] + offset)
                             for c in raw["chars"]])


def suggestions(result, *, refresh=False):
    from .media import inspect_media, silence_candidates
    from .slip_detect import detect_local_suggestions, filter_protected_suggestions
    source = Path(result.get("clean_source") or "")
    if not source.is_file():
        raise ValueError("当前无字幕剪辑素材已清理，请重新生成后检测。")
    cache = Path(result["task_dir"]) / "clip_review.json"
    # A newer C detector must not keep serving candidates from an older build.
    package = Path(__file__).parent
    detector_revision = hashlib.sha256(b"".join(
        (package / name).read_bytes() for name in ("clip_review.py", "slip_detect.py", "speech_tools.py", "media.py")
    )).hexdigest()
    if cache.is_file() and not refresh:
        cached = json.loads(cache.read_text(encoding="utf8"))
        if cached.get("detector_revision") == detector_revision:
            return cached
    media = inspect_media(source)
    transcript = current_transcript(result, source)
    rows = detect_local_suggestions(transcript, media) or []
    # Advanced semantic suggestions were analysed against the original input.
    # Show them beside local suggestions only after mapping to this video.
    if result.get("action") == "review":
        from .editor import SegmentPlan, map_span
        plans = [SegmentPlan(**p) for p in result.get("plan", {}).get("segments", [])]
        offset = transcript.duration - json.loads(Path(result["mapped_transcript"]).read_text(encoding="utf8"))["duration"]
        for item in result.get("suggestions", []):
            span = map_span(plans, item["start"], item["end"]) if plans else (item["start"], item["end"])
            if span and not any(span[0] + offset < r["end"] and span[1] + offset > r["start"] for r in rows):
                rows.append(dict(item, start=span[0] + offset, end=span[1] + offset))
    rows, _ = filter_protected_suggestions(rows, transcript.chars)
    rows = [dict(r, deletable=True) for r in rows if r.get("kind") not in ("长停顿", "停顿")]
    rows += silence_candidates(str(source), media["duration"],
                               protected=[(c.start, c.end) for c in transcript.chars])
    for row in rows:
        key = f"{row['start']:.3f}:{row['end']:.3f}:{row.get('kind', '')}"
        row["id"] = hashlib.sha256(key.encode()).hexdigest()[:16]
        row["reason"] = row.get("reason") or row.get("protect_reason") or "请试听前后文再确认"
    report = dict(timeline="current", detector_revision=detector_revision, duration=media["duration"], suggestions=sorted(rows, key=lambda r: r["start"]),
                  note="本地检测语气词、重说及疑似无人声；不会自动删除。语义废话分析请使用进阶 API。")
    from .pipeline import write_json
    write_json(cache, report)
    return report


def remap_edited_cues(cues, plans, evidence):
    """Assign each visible character to one retained run; never repeat a cue.

    Exact ASR matches use its character timestamps. Edited text without matching
    evidence uses proportional timings, as no new ASR should overwrite edits.
    """
    from .editor import map_span
    from .output.local import SubtitleSegment
    import re
    rows, origins = [], {}
    for cue in cues:
        start, end, text = float(cue["start"]), float(cue["end"]), str(cue["text"])
        chars = [c for c in evidence.chars if c.start < end and c.end > start]
        plain = re.sub(r"[\W_]", "", text, flags=re.UNICODE)
        exact = bool(plain) and plain == "".join(c.char for c in chars if re.match(r"\w", c.char))
        timed, j = [], 0
        speech_chars = [c for c in chars if re.match(r"\w", c.char)]
        for i, char in enumerate(text):
            if exact and re.match(r"\w", char):
                item = speech_chars[j]
                a, b = item.start, item.end
                j += 1
            elif exact:
                item = speech_chars[max(0, j - 1)]
                a, b = item.start, item.end
            else:
                a, b = start + (end - start) * i / max(1, len(text)), start + (end - start) * (i + 1) / max(1, len(text))
            span = map_span(plans, a, b)
            if span:
                # map_span picks just one run even if a character straddles a cut.
                run = max(range(len(plans)), key=lambda n: min(b, plans[n].end) - max(a, plans[n].start))
                timed.append((run, span, char))
        if not text:
            span = map_span(plans, start, end)
            if span:
                rows.append(SubtitleSegment(len(rows) + 1, *span, ""))
                origins[str(len(rows))] = str(cue["index"])
        for run in dict.fromkeys(t[0] for t in timed):
            group = [t for t in timed if t[0] == run]
            body = "".join(t[2] for t in group).strip()
            if body:
                rows.append(SubtitleSegment(len(rows) + 1, group[0][1][0], group[-1][1][1], body))
                origins[str(len(rows))] = str(cue["index"])
    # Trimming at character boundaries can leave sub-frame overlaps.
    for i in range(1, len(rows)):
        if rows[i].start < rows[i - 1].end:
            rows[i - 1] = replace(rows[i - 1], end=rows[i].start)
    return [r for r in rows if r.end > r.start], origins


def project_plan_subtitles(options, root, plans, original_transcript):
    """Recover edited captions on the original axis, then apply the new plan.

    Every rebuild starts from the same input. Selecting an already accepted cut
    twice therefore never cuts the shortened output a second time.
    """
    from dataclasses import asdict
    from .editor import SegmentPlan
    from .pipeline import canonical_segments
    evidence = TranscriptResult.load(str(original_transcript))
    cues = list(options.edited_subtitles or [])
    task = options.reburn_task
    seen = set()
    while task:
        if task in seen:
            raise ValueError("剪辑版本关联存在循环。")
        seen.add(task)
        directory = root / task
        result = json.loads((directory / "result.json").read_text(encoding="utf8"))
        mapped = load_mapped_transcript(result, directory)
        delta = result["output_media"]["duration"] - mapped.duration
        shift = 1.2 if abs(delta - 1.2) < .12 else 0
        cues = [dict(c, start=max(0, c["start"] - shift), end=c["end"] - shift)
                for c in cues if c["end"] > shift]
        old = result.get("plan", {}).get("segments") or []
        if old:
            inverse = [SegmentPlan(p["out_start"], p["out_end"], speed=1 / p["speed"],
                                   out_start=p["start"], out_end=p["end"]) for p in old]
            rows, _ = remap_edited_cues(cues, inverse, mapped)
            cues = [asdict(r) for r in rows]
        config = json.loads((directory / "effective_config.json").read_text(encoding="utf8"))["options"]
        # A rebuilt plan already uses original input times; ordinary reburns
        # may be chained current-video edits, so walk those parents as well.
        task = config.get("reburn_task") if not config.get("rebuild_plan") else None
    if plans:
        rows, _ = remap_edited_cues(cues, plans, evidence)
        return rows
    return canonical_segments(cues, evidence.duration, allow_empty=True)
