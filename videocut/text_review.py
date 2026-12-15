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
})
_HAN = re.compile(r"[\u3400-\u9fff]")
_REPEAT = re.compile(r"([\u3400-\u9fff]{1,4})\1+")
_COMMA = re.compile(r"[，,、]")


def review_subtitle_text(segments):
    """Review canonical display rows, including punctuation added by a builder."""
    from .subtitle_segmentation import _COMMON_WORDS

    rows = []
    for cue in segments:
        for number, text in enumerate(cue.text.splitlines(), 1):
            rows.append((cue, number, text))
    characters, locations = [], []
    for cue, row, text in rows:
        for column, char in enumerate(text):
            characters.append(char)
            locations.append((cue, row, column))
    text = "".join(characters)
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
            issues["adjacent_repetition"].append(evidence(
                span_start, span_end, unit=match[1], occurrences=occurrences))

    # No dictionary is needed for this heuristic. A comma after a lone Han
    # fragment can indicate an interrupted word, but can also be valid speech.
    # Report it as a review reminder, never an automatic correction/hard failure.
    for cue, row, value in rows:
        for match in re.finditer(r"(?<![\u3400-\u9fff])([\u3400-\u9fff])[，,、](?=[\u3400-\u9fff])", value):
            issues["suspicious_punctuation"].append(dict(
                cue_from=cue.index, cue_to=cue.index, row_from=row, row_to=row,
                start=cue.start, end=cue.end, text=value, fragment=match.group()))
    counts = {name: len(values) for name, values in issues.items()}
    return dict(schema_version=1, owner="B", counts=counts, issues=issues,
                ok=not any(counts.values()), quality_status="partial",
                manual_review="not_tested",
                message="规则只发现可疑文本；字幕是否通顺、错字和语义仍需人工对照原声。未自动改字或删音频。")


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
