"""Local inference. Use only pre-installed models and retain the original timeline."""
from dataclasses import replace
from functools import lru_cache
import os
import re
from pathlib import Path
import wave

from .runtime import application_root


def assets(name):
    return application_root() / "models" / name


def available():
    return dict(lite=not (assets("paraformer-zh") / "model.pt").is_file() and
                (assets("sensevoice")/"model.int8.onnx").is_file(),
                speakers=(application_root()/"models"/"speaker.onnx").is_file(),
                punctuation=(assets("ct-punc") / "model.int8.onnx").is_file(),
                sensevoice=all((assets("sensevoice") / f).is_file()
                               for f in ("model.int8.onnx", "tokens.txt")))


@lru_cache(maxsize=2)
def punctuation_session(cpu):
    import onnxruntime as ort
    opt = ort.SessionOptions()
    opt.enable_mem_pattern = False
    opt.intra_op_num_threads = 3
    opt.log_severity_level = 3
    providers = ["CPUExecutionProvider"]
    if not cpu:
        for name in ("CUDAExecutionProvider", "DmlExecutionProvider"):
            if name in ort.get_available_providers():
                providers.insert(0, name)
                break
    session = ort.InferenceSession(str(assets("ct-punc") / "model.int8.onnx"), opt, providers=providers)
    meta = session.get_modelmeta().custom_metadata_map
    vocab = {v:i for i,v in enumerate(meta["tokens"].split("|"))}
    return session, vocab, meta["punctuations"].split("|")


def predict(tokens):
    import numpy as np
    def run(cpu):
        session, vocab, marks = punctuation_session(cpu)
        ids = [vocab.get(t.lower(), vocab["<unk>"]) for t in tokens]
        logits = session.run(None, {"inputs":np.asarray([ids], np.int32),
                                   "text_lengths":np.asarray([len(ids)], np.int32)})[0]
        return [marks[i] for i in logits[0].argmax(-1)], session.get_providers()[0]
    if os.getenv("VIDEOCUT_DEVICE") != "cpu":
        try:
            return run(False)
        except Exception:
            pass
    return run(True)


def punctuate(transcript):
    # Only insert marks. The speech characters keep every original timestamp.
    text = transcript.full_text
    matches = list(re.finditer(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]", text))
    additions, provider = {}, "none"
    for i in range(0, len(matches), 120):
        window = matches[max(0, i-16):i+136]
        marks, provider = predict([m.group() for m in window])
        skip = min(16, i)
        for match, mark in list(zip(window, marks))[skip:skip+120]:
            pos = match.end()
            if mark in "，。？、" and (pos == len(text) or text[pos].isalnum()):
                additions[pos] = mark
    chars = []
    for i, char in enumerate(transcript.chars, 1):
        chars.append(char)
        if i in additions:
            chars.append(replace(char, char=additions[i], start=max(char.start, char.end-.001)))
    return replace(transcript, chars=chars, full_text="".join(c.char for c in chars)), dict(
        provider=provider, inserted=len(additions))


@lru_cache(maxsize=1)
def sensevoice():
    import sherpa_onnx
    root = assets("sensevoice")
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(root/"model.int8.onnx"), tokens=str(root/"tokens.txt"), num_threads=4, language="zh")


def sense_segment(recognizer, wav_path, start, duration):
    import numpy as np
    from .transcribe import CharTimestamp
    stream = recognizer.create_stream()
    with wave.open(wav_path) as wav:
        samples = np.frombuffer(wav.readframes(wav.getnframes()), np.int16).astype(np.float32)
    stream.accept_waveform(16000, samples/32768)
    recognizer.decode_stream(stream)
    tokens, times = stream.result.tokens, stream.result.timestamps
    if len(tokens) != len(times):
        raise ValueError("SenseVoice 缺少逐字时间戳，请切换识别模型。")
    out = []
    for i, (token, t) in enumerate(zip(tokens, times)):
        token = token.replace("▁", "").strip()
        if not token or token.startswith("<|") or t >= duration:
            continue
        # Keep a token that starts just before the keep window.  Transcribe
        # applies the final nominal-window filter so the overlap guard can
        # recover the first/last character without changing the timeline.
        stop = min(duration, times[i+1] if i+1 < len(times) else t+.24, t+.55)
        if stop <= 0:
            continue
        delta = (stop-t)/len(token)
        for j, char in enumerate(token):
            a, b = round(start+t+j*delta, 3), round(start+t+(j+1)*delta, 3)
            if b > a:
                out.append(CharTimestamp(char,a,b))
    return out


_HAN = re.compile(r"[\u3400-\u9fff]")


def elongation_runs(chars, *, strong_span=0.55, strong_gap=0.06,
                    weak_span=0.36, weak_gap=0.12):
    """Classify adjacent identical-character runs without changing the raw text.

    A single stretched syllable may be returned as two identical characters by
    an ASR decoder.  A real repetition has a perceptible gap or punctuation
    between its two syllables.  The classification is deliberately
    conservative: only a long, gap-free pair is safe to collapse; shorter
    pairs stay as stutter candidates, and evidence of a gap is protected from
    audio deletion.  No decision here edits audio or the stored transcript.
    """
    chars = list(chars or [])
    result = []
    i = 0
    while i < len(chars):
        ch = chars[i].char
        if not ch or not _HAN.fullmatch(ch):
            i += 1
            continue
        j = i + 1
        while j < len(chars) and chars[j].char == ch and _HAN.fullmatch(chars[j].char):
            j += 1
        count = j - i
        if count < 2:
            i += 1
            continue
        gaps = [max(0.0, chars[k].start - chars[k - 1].end) for k in range(i + 1, j)]
        gap = max(gaps, default=0.0)
        span = round(float(chars[j - 1].end) - float(chars[i].start), 3)
        if count == 2 and gap <= strong_gap and span >= strong_span:
            kind, confidence, protect = "likely_elongation", "strong", True
        elif count == 2 and gap <= strong_gap and span >= weak_span:
            kind, confidence, protect = "possible_elongation", "weak", True
        elif count == 2 and gap >= 0.14:
            kind, confidence, protect = "separated_repeat", "strong", True
        elif count == 2 and gap <= weak_gap and span >= 0.30:
            kind, confidence, protect = "possible_elongation", "weak", True
        else:
            kind, confidence, protect = "stutter_repeat", "strong", False
        result.append(dict(
            kind=kind, confidence=confidence, text=ch * count,
            char_from=i, char_to=j, start=round(float(chars[i].start), 3),
            end=round(float(chars[j - 1].end), 3), duration=span,
            max_gap=round(gap, 3), protected_from_cut=protect,
            evidence={"char_count": count, "max_gap": round(gap, 3),
                      "span": span, "strong_span": strong_span},
        ))
        i = j
    return result


def collapse_elongations(chars, *, skip_spans=()):
    """Collapse only strong gap-free stretched pairs, keeping the whole span.

    ``skip_spans`` contains (char_from, char_to) ranges already protected as
    legitimate reduplications or cross-word repeats.  Returns the display
    characters and an audit record, leaving the caller's raw transcript intact.
    """
    chars = list(chars or [])
    runs = elongation_runs(chars)
    merges = [r for r in runs if r["kind"] == "likely_elongation" and not any(
        r["char_from"] < stop and r["char_to"] > start for start, stop in skip_spans)]
    if not merges:
        return chars, []
    by_start = {m["char_from"]: m for m in merges}
    skip = set()
    records = []
    for merge in merges:
        skip.update(range(merge["char_from"] + 1, merge["char_to"]))
        records.append(dict(kind="display_elongation_merge", text=merge["text"],
                            start=merge["start"], end=merge["end"],
                            char_from=merge["char_from"], char_to=merge["char_to"],
                            reason="相邻同字无停顿且覆盖一次拖长发音，仅合并显示文字；原声与原始转写不变"))
    output = []
    for index, char in enumerate(chars):
        if index in skip:
            continue
        merge = by_start.get(index)
        if merge:
            output.append(replace(char, start=merge["start"], end=merge["end"]))
        else:
            output.append(char)
    return output, records


def build_display_transcript(transcript, *, hide_fillers=False,
                             hidden_filler_ids=(), visible_filler_ids=(),
                             merge_elongations=True):
    """Build the subtitle-facing characters while preserving raw transcript.

    Hiding a filler removes only its display characters; duration, audio and
    the raw transcript are untouched.  Strong stretched pairs are collapsed to
    one character whose interval still covers the complete spoken tail.  The
    returned audit is the source for per-item restore decisions.
    """
    from .slip_detect import filler_candidates, protected_repetition_rules

    raw_chars = list(getattr(transcript, "chars", []) or [])
    candidates = filler_candidates(raw_chars, duration=float(transcript.duration))
    hidden_ids = {int(value) for value in hidden_filler_ids or ()}
    visible_ids = {int(value) for value in visible_filler_ids or ()}
    selected = []
    for item in candidates:
        hide = (bool(hide_fillers) and item["default_hidden"]) or item["id"] in hidden_ids
        if item["id"] in visible_ids:
            hide = False
        if hide:
            selected.append(item)

    hidden_positions = set()
    for item in selected:
        hidden_positions.update(range(item["char_from"], item["char_to"]))
    if hidden_positions and len(hidden_positions) >= len(raw_chars):
        # Never create an empty transcript silently: a caller can still show
        # the original and decide outside this helper.
        selected = []
        hidden_positions = set()

    visible_chars = [char for index, char in enumerate(raw_chars)
                     if index not in hidden_positions]
    merges = []
    display_chars = visible_chars
    if merge_elongations and visible_chars:
        protected = protected_repetition_rules(visible_chars)
        strong = {(run["char_from"], run["char_to"]) for run in elongation_runs(visible_chars)
                  if run["kind"] == "likely_elongation"}
        skip = []
        for rule in protected:
            span = (rule["char_from"], rule["char_to"])
            # An AA dictionary word can still be a single dragged-out syllable
            # (for example "好——" decoded as "好好").  Only an exact strong
            # gap-free two-character run overrides that legal default; AABB
            # idioms and every other protected span remain untouched.
            if (rule["kind"] == "legal_reduplication" and span in strong and
                    len(rule["text"]) == 2 and len(set(rule["text"])) == 1):
                continue
            if rule["kind"] != "likely_elongation":
                skip.append(span)
        display_chars, merges = collapse_elongations(visible_chars, skip_spans=skip)
    audit = dict(
        schema_version=1, owner="C",
        fillers=candidates, hidden_fillers=selected,
        hidden_filler_ids=[item["id"] for item in selected],
        restored_filler_ids=[item["id"] for item in candidates
                             if item["id"] in visible_ids],
        merged_elongations=merges,
        raw_text="".join(c.char for c in raw_chars),
        display_text="".join(c.char for c in display_chars),
        raw_char_count=len(raw_chars), display_char_count=len(display_chars),
        duration=float(transcript.duration),
        audio_changed=False,
    )
    return replace(transcript, chars=display_chars,
                   full_text="".join(c.char for c in display_chars)), audit


def backend_report():
    """Describe usable local backends and missing assets without blocking quick edit."""
    para_dir = assets("paraformer-zh")
    para = (para_dir / "model.pt").is_file() and (para_dir / "config.yaml").is_file()
    sense_dir = assets("sensevoice")
    sense_files = ("model.int8.onnx", "tokens.txt")
    sense = all((sense_dir / name).is_file() for name in sense_files)
    punc_dir = assets("ct-punc")
    punc = (punc_dir / "model.int8.onnx").is_file()
    speaker = (application_root() / "models" / "speaker.onnx").is_file()
    backends = [
        dict(id="paraformer-zh", label="Paraformer · 本地中文", available=para,
             hotwords=True, punctuation=bool(punc),
             model_path=str(para_dir),
             reason="" if para else "未找到 models/paraformer-zh/model.pt 或 config.yaml"),
        dict(id="sensevoice", label="SenseVoice · 轻量识别", available=sense,
             hotwords=False, punctuation=False,
             model_path=str(sense_dir),
             reason="" if sense else "缺少 models/sensevoice/model.int8.onnx 或 tokens.txt"),
    ]
    fallback = next((item["id"] for item in backends if item["available"]), None)
    return dict(schema_version=1, owner="C", backends=backends,
                punctuation=dict(available=bool(punc), path=str(punc_dir),
                                 reason="" if punc else "未找到 models/ct-punc/model.int8.onnx；可继续使用规则标点。"),
                speakers=dict(available=bool(speaker),
                              path=str(application_root() / "models" / "speaker.onnx"),
                              reason="" if speaker else "未找到说话人模型；不影响基础快剪。"),
                local_fallback=fallback,
                error_locations=[
                    dict(name=item["id"], path=item["model_path"], reason=item["reason"])
                    for item in backends if item["reason"]
                ] + ([dict(name="punctuation", path=str(punc_dir),
                            reason="未找到 models/ct-punc/model.int8.onnx")] if not punc else [])
                  + ([dict(name="speakers", path=str(application_root() / "models" / "speaker.onnx"),
                            reason="未找到 models/speaker.onnx")] if not speaker else []))


_GENERIC_WINDOW_WORDS = frozenset({
    "时间", "时候", "对", "大家", "我们", "他们", "你们", "这个", "那个",
    "什么", "怎么", "可以", "没有", "就是", "然后", "所以", "但是", "因为",
    "现在", "今天", "一个", "知道", "觉得", "这里", "那里", "一下", "不是",
})
_CONTEXT_CUES = (
    "走访", "队员", "志愿", "服务", "活动", "调研", "宣讲", "社区", "乡村",
    "学院", "学校", "团队", "组织", "部门", "单位", "工作", "完成", "参加",
    "开展", "暑期", "三下乡", "实践", "项目", "小组",
)


def _han_term(value):
    return bool(value) and all(_HAN.fullmatch(ch) for ch in value)


def _syllables(value):
    from pypinyin import Style, lazy_pinyin
    return tuple(lazy_pinyin(value, style=Style.NORMAL, errors=lambda chars: list(chars)))


def _sentence_at(text, start, end):
    left = max(text.rfind(mark, 0, start) for mark in "。！？；\n") + 1
    right_candidates = [text.find(mark, end) for mark in "。！？；\n"]
    right_candidates = [i for i in right_candidates if i >= 0]
    right = min(right_candidates) + 1 if right_candidates else len(text)
    return text[left:right].strip(), left


def local_term_suggestions(transcript, glossary=None, *, hotwords=""):
    """Suggest same-reading specialized terms without global replacements.

    Only a whole candidate window with the same full reading as the term is
    considered.  Generic windows (for example "时间对") additionally need a
    nearby organization/activity cue; otherwise "时间到了" or "对大家说" can
    never turn into a term correction.  Nothing is applied here.
    """
    from .subtitle_segmentation import Glossary, Term

    if glossary is None:
        glossary = Glossary.default()
    terms = list(glossary.terms)
    known_surfaces = set(glossary.surface_terms())
    extra = []
    for token in re.split(r"\s+", str(hotwords or "").strip()):
        if len(token) >= 2 and token not in known_surfaces:
            extra.append(Term(token, "hotword"))
    terms.extend(extra)
    # Avoid suggesting a private term over an already correctly written term.
    protected_spans = [(start, end) for start, end, _term in glossary.find(transcript.full_text)]
    if not transcript.chars:
        return []

    try:
        import jieba
        jieba.setLogLevel(60)
    except Exception:  # pragma: no cover - dependency guard for old portable builds
        jieba = None

    raw = transcript.full_text
    used = []
    suggestions = []
    for term in sorted(terms, key=lambda item: (-len(item.term), item.term)):
        target = term.term
        if len(target) < 2 or not _han_term(target):
            continue
        target_reading = _syllables(target)
        for start in range(0, len(raw) - len(target) + 1):
            window = raw[start:start + len(target)]
            if window == target or not _han_term(window):
                continue
            if window in known_surfaces or _syllables(window) != target_reading:
                continue
            stop = start + len(target)
            if any(start < end and stop > begin for begin, end in protected_spans):
                continue
            if any(start < end and stop > begin for begin, end in used):
                continue
            generic = False
            if jieba is not None:
                pieces = [piece for piece in jieba.cut(window) if piece.strip()]
                generic = bool(pieces) and all(piece in _GENERIC_WINDOW_WORDS for piece in pieces)
            before = raw[max(0, start - 12):start]
            after = raw[stop:stop + 12]
            local = before + after
            support = next((cue for cue in _CONTEXT_CUES if cue in local), "")
            if generic and not support:
                continue
            sentence, offset = _sentence_at(raw, start, stop)
            first, last = transcript.chars[start], transcript.chars[stop - 1]
            suggestions.append(dict(
                id=len(suggestions) + 1, kind="术语", before=window, after=target,
                start=round(float(first.start), 3), end=round(float(last.end), 3),
                char_from=start, char_to=stop,
                position=start - offset + 1, sentence=sentence,
                reason=("同音专业词；附近语境为「" + support + "」" if support
                        else "术语表同音词，需人工确认"),
                confidence="medium" if support else "low",
                requires_review=True, source="local_terms",
            ))
            used.append((start, stop))
            if len(suggestions) >= 80:
                return suggestions
    return sorted(suggestions, key=lambda item: item["start"])
