"""B's conservative readability review of the final displayed subtitle text.

Rules report suspicious text for a person to check; they never rewrite speech.
"""

from copy import deepcopy
import re


REVIEW_TERMS = ("概念", "操控", "物理", "风险", "利用", "媒体", "物质")
_NORMAL_REDUPLICATIONS = frozenset({
    "年年", "天天", "常常", "慢慢", "好好", "刚刚", "看看", "想想", "说说", "听听",
    "试试", "走走", "坐坐", "聊聊", "谢谢", "人人", "处处", "家家", "时时", "事事",
    "渐渐", "悄悄", "轻轻", "紧紧", "稳稳", "远远", "深深", "小小", "大大", "多多",
    "少少", "早早", "晚晚", "息息", "方方", "面面", "种种", "层层", "步步", "次次",
    "个个", "条条", "句句", "字字", "点点", "滴滴", "往往", "仅仅", "偏偏", "明明",
    "默默", "纷纷", "阵阵", "片片", "颗颗", "朵朵", "堂堂", "满满", "实实", "真真",
    "切切", "踏踏", "肯肯", "恳恳", "勤勤", "碌碌", "兢兢", "业业", "兢兢业业",
})
_HAN = re.compile(r"[\u3400-\u9fff]")
_REPEAT = re.compile(r"([\u3400-\u9fff]{1,4})\1+")
_COMMA = re.compile(r"[，,、]")
_PUNCT_CATEGORY = frozenset("PZ")


def _is_spoken_character(char):
    import unicodedata
    return bool(char) and not char.isspace() and unicodedata.category(char)[0] not in _PUNCT_CATEGORY


def _align_timeline(characters, chars):
    """Map flattened display positions to the transcript's character timeline.

    C adds punctuation that ASR did not return.  Only spoken characters are
    compared; if the caller edited text or hid a character the two sequences
    differ and timing is left unspecified rather than guessed.
    """
    if not chars:
        return None
    display = [i for i, char in enumerate(characters) if _is_spoken_character(char)]
    source = [c for c in chars if _is_spoken_character(getattr(c, "char", ""))]
    if len(display) != len(source):
        return None
    if any(characters[index] != source[n].char for n, index in enumerate(display)):
        return None
    return {index: source[n] for n, index in enumerate(display)}


def _legal_text_positions(characters, text):
    """Positions protected by the dictionary / cross-word repetition rules."""
    try:
        from .slip_detect import (_LEGAL_AABB, _jieba_tokens, VALID_REPEATED_WORDS)
    except Exception:
        return set()
    legal = set(_NORMAL_REDUPLICATIONS) | set(VALID_REPEATED_WORDS) | set(_LEGAL_AABB)
    protected = set()
    tokens = _jieba_tokens(text)
    previous = None
    for piece, start, stop in tokens:
        word = text[start:stop]
        tag = str(getattr(piece, "flag", ""))
        if word.strip() and (word in legal or (
                len(word) >= 2 and len(set(word)) == 1 and
                tag in {"n", "v", "a", "ad", "d", "i", "l", "nz", "nr", "ns"})):
            protected.update(range(start, stop))
        if (previous and word.strip() and previous[0] and len(previous[0]) >= 2 and
                len(word) >= 2 and previous[0][-1] == word[0] and previous[0] != word and
                previous[2] == start):
            protected.update((start - 1, start))
        if word.strip() and not re.fullmatch(r"[\s，。！？；：、,.!?;:（）()《》【】]+", word):
            previous = (word, start, stop)
    return protected


def _sentence_bounds(text, index, row_start, row_end):
    left = max([row_start - 1] + [i for i in range(row_start, index) if text[i] in "。！？；\n"])
    start = left + 1
    right_candidates = [i for i in range(index, row_end) if text[i] in "。！？；\n"]
    end = (min(right_candidates) + 1) if right_candidates else row_end
    return start, max(start, end)


def _neighbor_piece(pieces, index, step):
    position = index + step
    while 0 <= position < len(pieces):
        word = str(pieces[position].word)
        if word and _is_spoken_character(word[0]):
            return position, word, str(pieces[position].flag)
        position += step
    return None


def _grammar_matches(rows, row_offsets, text):
    """Context-checked 的/地/得 candidates; never modifies the text."""
    try:
        import jieba
        import jieba.posseg as pseg
        jieba.setLogLevel(60)
    except Exception:
        return []
    results = []
    for cue, row_number, row_text, row_start in zip(
            [item[0] for item in rows], [item[1] for item in rows], [item[2] for item in rows],
            row_offsets):
        pieces = list(pseg.cut(row_text))
        offset = 0
        for index, piece in enumerate(pieces):
            word, tag = str(piece.word), str(piece.flag)
            if word in "的地得" and len(word) == 1:
                previous = _neighbor_piece(pieces, index, -1)
                following = _neighbor_piece(pieces, index, 1)
                after = _neighbor_piece(pieces, following[0], 1) if following else None
                suggested, confidence, reason = None, "", ""
                if previous and following:
                    _p_index, p_word, p_tag = previous
                    _n_index, n_word, n_tag = following
                    _a_index, a_word, a_tag = after if after else (None, "", "")
                    adjective = p_tag in {"a", "ad"} or p_word in {
                        "认真", "仔细", "努力", "快乐", "高兴", "安静", "美丽", "漂亮",
                        "清楚", "明白", "干净", "整齐", "努力", "踏实", "老实", "真实",
                    }
                    # AABB/idiomatic manner words are tagged i/z by jieba, while
                    # ordinary manner adverbs are tagged a/ad/d.  Treat them as
                    # modifiers before a genuine verb (not vn, which is often a
                    # noun such as 认真的研究).
                    adverbial = adjective or p_tag in {"d", "i", "z", "l"} or p_word in {
                        "认认真真", "真真切切", "高高兴兴", "快快乐乐", "仔仔细细",
                        "踏踏实实", "安安静静", "认认真真地",
                    }
                    if word == "的" and p_tag.startswith("v") and n_tag in {"a", "ad", "d"}:
                        suggested, confidence = "得", "medium"
                        reason = "动词后接程度/结果补语，标准写法应为“得”"
                    elif word == "的" and adverbial and n_tag == "v":
                        suggested, confidence = "地", "medium"
                        reason = "状语修饰动词，标准写法应为“地”"
                    elif word == "地" and n_tag.startswith("n") and adjective:
                        suggested, confidence = "的", "medium"
                        reason = "形容词后接名词，定语标记应为“的”"
                    elif word == "地" and p_tag.startswith("v") and n_tag in {"a", "ad", "d"}:
                        suggested, confidence = "得", "high"
                        reason = "动词后接补语，标准写法应为“得”"
                    elif word == "得" and adjective and n_tag.startswith("n"):
                        suggested, confidence = "的", "medium"
                        reason = "形容词后接名词，定语标记应为“的”"
                if suggested:
                    flat = row_start + offset
                    left, right = _sentence_bounds(text, flat, row_start,
                                                   row_start + len(row_text))
                    results.append(dict(
                        id=f"g-{flat:05d}", before=word, after=suggested,
                        reason=reason, confidence=confidence, requires_review=True,
                        status="pending", sentence=text[left:right],
                        position=flat - left + 1, char_index=flat,
                        cue_from=cue.index, cue_to=cue.index,
                        row_from=row_number, row_to=row_number,
                    ))
            offset += len(word)
    return results


def review_subtitle_text(segments, *, timeline=None, protected_rules=None):
    """Review canonical display rows, including punctuation added by a builder.

    ``timeline`` may be the mapped transcript or its character list.  When it
    matches the displayed spoken characters, timing evidence separates one
    stretched syllable from two real pronunciations and protects legal
    repetitions.  Without a timeline the old conservative text rules remain.
    """
    from .subtitle_segmentation import _COMMON_WORDS

    rows, row_offsets = [], []
    for cue in segments:
        for number, text in enumerate(cue.text.splitlines(), 1):
            row_offsets.append(sum(len(item[2]) for item in rows))
            rows.append((cue, number, text))
    characters, locations = [], []
    for cue, row, text in rows:
        for column, char in enumerate(text):
            characters.append(char)
            locations.append((cue, row, column))
    text = "".join(characters)
    source_chars = getattr(timeline, "chars", timeline) or []
    flat_to_source = _align_timeline(characters, source_chars)
    rules = []
    timed_protected = set()
    if flat_to_source:
        from .slip_detect import protected_repetition_rules
        spoken_source = [char for char in source_chars if _is_spoken_character(char.char)]
        rules = (protected_rules if protected_rules is not None
                 else protected_repetition_rules(spoken_source))
        for flat, source in flat_to_source.items():
            if any(float(rule["start"]) - 0.002 <= float(source.start) and
                   float(source.end) <= float(rule["end"]) + 0.002 for rule in rules):
                timed_protected.add(flat)
    protected_positions = set(_legal_text_positions(characters, text)) | timed_protected
    issues = {"common_word_split": [], "adjacent_repetition": [],
              "suspicious_punctuation": []}

    def evidence(start, end, **extra):
        first, last = locations[start], locations[end - 1]
        return dict(cue_from=first[0].index, cue_to=last[0].index,
                    row_from=first[1], row_to=last[1],
                    start=first[0].start, end=last[0].end,
                    text=text[start:end], **extra)

    # Match only adjacent Han characters or commas/spaces inserted between them.
    # A Latin token or a sentence boundary must not join unrelated Chinese words.
    terms = sorted(set(_COMMON_WORDS) | set(REVIEW_TERMS), key=lambda word: (-len(word), word))
    for word in terms:
        pattern = re.compile(r"[，,、\s]*".join(map(re.escape, word)))
        for match in pattern.finditer(text):
            positions = [p for p in range(match.start(), match.end()) if _HAN.fullmatch(text[p])]
            boundaries = {(locations[p][0].index, locations[p][1]) for p in positions}
            if len(boundaries) > 1 or _COMMA.search(match.group()):
                issues["common_word_split"].append(evidence(match.start(), match.end(), word=word))

    # Keep punctuation locations so "就，会就会" and cross-cue repetitions
    # have useful evidence, without treating a full stop as a repetition boundary.
    for run in re.finditer(r"[\u3400-\u9fff，,、\s]+", text):
        positions = [p for p in range(run.start(), run.end()) if _HAN.fullmatch(text[p])]
        clean = "".join(text[p] for p in positions)
        for match in _REPEAT.finditer(clean):
            span_start = positions[match.start()]
            span_end = positions[match.end() - 1] + 1
            occurrences = len(match.group()) // len(match[1])
            if (occurrences == 2 and match.group() in _NORMAL_REDUPLICATIONS
                    and text[span_start:span_end] == match.group()):
                continue
            if positions and all(p in protected_positions for p in positions[match.start():match.end()]):
                continue
            issues["adjacent_repetition"].append(evidence(
                span_start, span_end, unit=match[1], occurrences=occurrences))

    # No dictionary is needed for this heuristic. A comma after a lone Han
    # fragment can indicate an interrupted word, but can also be valid speech.
    # Report it as a review reminder, never an automatic correction/hard failure.
    for cue, row, value in rows:
        for match in re.finditer(r"(?<![\u3400-\u9fff])([\u3400-\u9fff])[，,、](?=[\u3400-\u9fff])", value):
            following_char = value[match.end()] if match.end() < len(value) else ""
            if flat_to_source is not None:
                previous_char = next(
                    (char for char in reversed(value[:match.start()])
                     if _is_spoken_character(char)), "")
                if match.group(1) == following_char or match.group(1) == previous_char:
                    # "好，好，我知道了" is a real repeated reply, not a word
                    # cut inside a two-character word. Timing/context must
                    # confirm it; the old timeline-free heuristic stays strict.
                    continue
            issues["suspicious_punctuation"].append(dict(
                cue_from=cue.index, cue_to=cue.index, row_from=row, row_to=row,
                start=cue.start, end=cue.end, text=value, fragment=match.group()))
    counts = {name: len(values) for name, values in issues.items()}
    grammar = _grammar_matches(rows, row_offsets, text)
    for item in grammar:
        flat = item["char_index"]
        cue, row, column = locations[flat]
        source = flat_to_source.get(flat) if flat_to_source else None
        item.update(cue_from=cue.index, cue_to=cue.index,
                    row_from=row, row_to=row, column=column,
                    start=round(cue.start, 3), end=round(cue.end, 3),
                    char_start=round(float(source.start), 3) if source else None,
                    char_end=round(float(source.end), 3) if source else None)
    elongation_review, seen_elongation = [], set()
    for rule in rules:
        if rule.get("kind") != "possible_elongation":
            continue
        key = (rule["start"], rule["end"], rule["text"])
        if key in seen_elongation:
            continue
        seen_elongation.add(key)
        elongation_review.append(dict(
            text=rule["text"], start=rule["start"], end=rule["end"],
            reason=rule.get("reason", "拖音证据不足，保留原文并提示校对"),
            decision="keep", requires_review=True,
        ))
    total = sum(counts.values())
    message = "规则只发现可疑文本；字幕是否通顺、错字和语义仍需人工对照原声。未自动改字或删音频。"
    if grammar:
        message = ("规则发现 " + str(total) + " 处可疑文本；另有 " + str(len(grammar)) +
                   " 条本地“的/地/得”校对建议，需人工接受或拒绝；未自动改字或删音频。")
    return dict(schema_version=2, owner="B", counts=counts, issues=issues,
                ok=not any(counts.values()), quality_status="partial",
                manual_review="not_tested", grammar=grammar,
                elongation_review=elongation_review,
                protected_repetitions=rules, timeline_available=bool(flat_to_source),
                message=message)


def apply_grammar_decisions(segments, corrections, decisions):
    """Apply accepted local grammar corrections without touching cue times.

    ``decisions`` maps correction id -> "accept"/"reject"/"undo".  Only
    accepted, still-matching characters are rewritten.  The function is
    stateless, so passing a smaller accepted set is the undo path; rejected
    and undone entries leave the original text byte-for-byte unchanged.
    """
    accepted = {key for key, value in dict(decisions or {}).items() if value == "accept"}
    if not accepted:
        return list(segments), dict(applied=[], rejected=list(corrections), changes=[])
    selected = [item for item in corrections if item.get("id") in accepted]
    by_cue = {}
    for segment in segments:
        by_cue[segment.index] = segment
    changed = {}
    audit = []
    for item in selected:
        cue = by_cue.get(item.get("cue_from"))
        if cue is None:
            audit.append(dict(id=item.get("id"), status="rejected", reason="cue_not_found"))
            continue
        lines = cue.text.splitlines()
        row, column = int(item.get("row_from", 1)) - 1, int(item.get("column", -1))
        if not (0 <= row < len(lines) and 0 <= column < len(lines[row])):
            audit.append(dict(id=item.get("id"), status="rejected", reason="position_not_found"))
            continue
        if lines[row][column] != item.get("before"):
            audit.append(dict(id=item.get("id"), status="rejected",
                              reason="text_changed", expected=item.get("before"),
                              actual=lines[row][column]))
            continue
        changed.setdefault(cue.index, {}).setdefault(row, []).append((column, item["after"]))
        audit.append(dict(id=item.get("id"), status="accepted",
                          before=item.get("before"), after=item.get("after")))
    output = []
    for segment in segments:
        updates = changed.get(segment.index)
        if not updates:
            output.append(segment)
            continue
        lines = segment.text.splitlines()
        for row, replacements in updates.items():
            chars = list(lines[row])
            for column, after in sorted(replacements, reverse=True):
                chars[column] = after
            lines[row] = "".join(chars)
        cloned = deepcopy(segment)
        cloned.text = "\n".join(lines)
        output.append(cloned)
    return output, dict(applied=[item for item in audit if item["status"] == "accepted"],
                        rejected=[item for item in audit if item["status"] != "accepted"],
                        changes=audit)


_CLAIM_MARKERS = (
    "核心", "关键", "重点", "本质", "我认为", "我觉得", "其实", "因此", "所以",
    "意味着", "说明", "结论", "必须", "一定要", "我们要", "希望大家", "最重要的是",
)


def content_candidates(transcript, *, min_highlight_chars=8, min_chapter_chars=35,
                       pause=0.65, timeline_label="cut"):
    """Extract review-only title, original-quote and chapter candidates.

    Uses complete sentences, sentence-ending punctuation and paragraph pauses.
    No sentence is rewritten and no candidate is displayed before its end.
    The timestamps belong to the transcript timeline supplied by the caller;
    when B calls this after cuts, that is the playback timeline.
    """
    from .subtitle_segmentation import visible_len

    chars = list(getattr(transcript, "chars", transcript) or [])
    if not chars:
        return dict(schema_version=1, owner="C", timeline=timeline_label,
                    title=None, highlights=[], chapters=[],
                    note="未提供字级转写，无法提取标题、重点或章节候选。")
    sentences, start = [], 0
    for index, char in enumerate(chars):
        following = chars[index + 1] if index + 1 < len(chars) else None
        gap = (following.start - char.end) if following else float("inf")
        end = (index + 1 == len(chars) or char.char in "。！？；\n" or gap >= pause)
        if end:
            end = index + 1
            text = "".join(c.char for c in chars[start:end]).strip()
            if text:
                sentences.append(dict(char_from=start, char_to=end, text=text,
                                      start=round(float(chars[start].start), 3),
                                      end=round(float(chars[end - 1].end), 3),
                                      ends_sentence=bool(char.char in "。！？；\n"),
                                      paragraph_break=bool(following is None or gap >= pause * 1.25)))
            start = end
    title = None
    if sentences:
        first = sentences[0]
        title = dict(
            id="t_001", text=first["text"], label_requires_edit=True,
            start=0.0, end=first["end"], end_time=first["end"],
            earliest_display_time=first["end"],
            char_from=first["char_from"], char_to=first["char_to"],
            confidence=0.6, requires_review=True,
            evidence=dict(source="first_complete_sentence", start_quote=first["text"]),
            reason="从首句提取的标题候选；需人工确认或改写，不补造事实",
        )
    highlights, chapters = [], []
    for count, sentence in enumerate(sentences, 1):
        text = sentence["text"]
        visible = visible_len(text)
        markers = [marker for marker in _CLAIM_MARKERS if marker in text]
        if (min_highlight_chars <= visible <= 80 and
                (markers or sentence["ends_sentence"] or sentence["paragraph_break"])):
            confidence = 0.55 + (0.20 if markers else 0.0) + (0.10 if sentence["paragraph_break"] else 0.0)
            highlights.append(dict(
                id=f"h_{count:03d}", text=text,
                char_from=sentence["char_from"], char_to=sentence["char_to"],
                start=sentence["start"], end=sentence["end"],
                end_time=sentence["end"], earliest_display_time=sentence["end"],
                confidence=round(min(confidence, 0.95), 2), requires_review=True,
                evidence=dict(markers=markers, source="sentence_end"),
                reason="完整句末提出的可选原话；仅可作为观点讲完后的摘录",
            ))
    chapter_start = 0
    chapter_chars = 0
    for index, sentence in enumerate(sentences):
        chapter_chars += visible_len(sentence["text"])
        if chapter_chars >= min_chapter_chars and (sentence["paragraph_break"] or sentence["ends_sentence"]):
            last = sentences[index]
            first = sentences[chapter_start]
            if len(chapters) == 0 and last["end"] >= 2.0:
                chapters.append(dict(
                    id=f"c_{len(chapters) + 1:03d}", start=0.0,
                    end=last["end"], end_time=last["end"],
                    char_from=first["char_from"], char_to=last["char_to"],
                    label=("开场" if not chapters else ""),
                    label_requires_edit=bool(chapters),
                    confidence=0.5, requires_review=True,
                    evidence=dict(source="sentence_end_or_paragraph_pause",
                                  start_quote=first["text"], end_quote=last["text"]),
                    reason="按完整句末/段落停顿得到的章节分界候选",
                ))
            elif len(chapters) > 0:
                chapters.append(dict(
                    id=f"c_{len(chapters) + 1:03d}", start=first["start"],
                    end=last["end"], end_time=last["end"],
                    char_from=first["char_from"], char_to=last["char_to"],
                    label=first["text"][:12], label_requires_edit=True,
                    confidence=0.5, requires_review=True,
                    evidence=dict(source="sentence_end_or_paragraph_pause",
                                  start_quote=first["text"], end_quote=last["text"]),
                    reason="按完整句末/段落停顿得到的章节分界候选；标签需人工改写",
                ))
            chapter_start = index + 1
            chapter_chars = 0
    if chapter_start < len(sentences):
        first, last = sentences[chapter_start], sentences[-1]
        chapters.append(dict(
            id=f"c_{len(chapters) + 1:03d}", start=first["start"], end=last["end"],
            end_time=last["end"], char_from=first["char_from"], char_to=last["char_to"],
            label=first["text"][:12], label_requires_edit=True, confidence=0.5,
            requires_review=True,
            evidence=dict(source="sentence_end_or_paragraph_pause",
                          start_quote=first["text"], end_quote=last["text"]),
            reason="末尾章节候选；标签需人工改写",
        ))
    return dict(schema_version=1, owner="C", timeline=timeline_label,
                title=title, highlights=highlights, chapters=chapters,
                note="候选只提取原话和句末/停顿边界，不补造事实；展示不得早于 end_time。"
                     "剪掉原话后 B 必须重新定位并复核。")


def attach_text_review(report, review, path):
    """Keep E's evidence and add B's review without allowing an unchecked pass."""
    report = deepcopy(report)
    count = sum(review["counts"].values())
    detail = (f"B 发现 {count} 处可疑文本，详情见 text_review.json；" if count else
              "B 文本规则未发现可疑项；") + "字幕可读性、错字和语义尚未人工核验。"
    for check in report["checks"]:
        if check["category"] != "断句与标点":
            continue
        if check["status"] == "passed":
            check["status"] = "partial"
        items = check.get("items")
        if not isinstance(items, list):
            items = []
            check["items"] = items
        items.append(dict(name="B 文本可读性复核", status="partial", detail=detail))
        check["message"] = str(check.get("message") or "") + detail
    report["b_text_review"] = dict(path=str(path), counts=review["counts"], manual_review="not_tested")
    # E may have supplied a summary counting passes before B's extra evidence.
    statuses = [check["status"] for check in report["checks"]]
    report["summary"] = (f"{len(statuses)} 类：{statuses.count('passed')} 类通过、"
                         f"{statuses.count('partial')} 类待复核、{statuses.count('failed')} 类未通过、"
                         f"{statuses.count('not_tested')} 类未测。字幕文本仍需人工对照原声。")
    return report
