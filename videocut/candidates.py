"""进阶版候选契约（B 定义，C 产出候选，E 逐项接受/拒绝/未决）。

契约要点：
* 每个候选有稳定 ID：同一类型、同一原片区间永远得到同一个 ID。
* 默认状态是 ``pending``，只有显式 ``accepted`` 的项才会进入成片。
* 重复 ID、越界时间、未知 ID 的决定都在接触视频之前报错，原片保持可恢复。
* ``rejected`` 的区间是禁区：任何其他入口（停顿、建议、自动应用）都不能再剪它。
"""

import math

SCHEMA = "videocut.candidates/1"
CANDIDATE_TYPES = ("cut", "correction", "chapter", "highlight", "speaker")
DECISIONS = ("pending", "accepted", "rejected")


class CandidateError(ValueError):
    """候选或决定不满足契约。"""


def stable_id(kind, start, end):
    return f"{kind}-{float(start):.3f}-{float(end):.3f}"


def from_content_report(report, plans, duration):
    """Expose C's stored quote evidence to the plan editor, including old jobs."""
    from .editor import SegmentPlan, map_span
    inverse = [SegmentPlan(p.out_start, p.out_end, speed=1/p.speed,
        out_start=p.start, out_end=p.end) for p in plans or []]
    proposed = []
    for kind, key in (("highlight", "highlights"), ("chapter", "chapters")):
        for row in report.get(key, []):
            quote = row.get("text") or row.get("quote") or row.get("evidence", {}).get("start_quote", "")
            if len(quote) < 8:
                continue
            if plans and not any(p.out_start <= row["start"] and p.out_end >= row["end"] for p in plans):
                # Evidence crossing a deleted region needs fresh recognition;
                # do not pretend it is one contiguous original quote.
                continue
            span = map_span(inverse, row["start"], row["end"]) if inverse else (row["start"], row["end"])
            if span:
                proposed.append(dict(type=kind, start=span[0], end=span[1], quote=quote,
                    text=row.get("label") or quote, source="C", confidence=row.get("confidence"), reason=row.get("reason")))
    unique = {stable_id(r["type"], r["start"], r["end"]): r for r in proposed}
    return normalize(list(unique.values()), duration)


def _number(value, label, number):
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise CandidateError(f"第 {number} 个候选的{label}不是数字。") from None
    if not math.isfinite(result):
        raise CandidateError(f"第 {number} 个候选的{label}不是有效时间。")
    return result


def normalize(items, duration):
    """校验并规范化候选；不改动任何视频或字幕。"""
    if items is None:
        return []
    if isinstance(items, dict):
        items = items.get("items")
    if not isinstance(items, (list, tuple)):
        raise CandidateError("候选必须是一个列表。")
    rows, seen = [], set()
    for number, raw in enumerate(items, 1):
        if not isinstance(raw, dict):
            raise CandidateError(f"第 {number} 个候选不是对象。")
        kind = raw.get("type") or raw.get("kind")
        if kind not in CANDIDATE_TYPES:
            raise CandidateError(f"第 {number} 个候选的类型无效：{kind!r}")
        start = _number(raw.get("start"), "开始时间", number)
        end = _number(raw.get("end"), "结束时间", number)
        if start < 0 or end <= start or end > duration + 0.05:
            raise CandidateError(f"第 {number} 个候选的时间超出原片范围：{start}–{end} 秒。")
        item_id = raw.get("id") or stable_id(kind, start, end)
        if not isinstance(item_id, str) or not item_id.strip():
            raise CandidateError(f"第 {number} 个候选的 ID 无效。")
        if item_id in seen:
            raise CandidateError(f"候选 ID 重复：{item_id}")
        seen.add(item_id)
        confidence = raw.get("confidence")
        if confidence is not None:
            confidence = _number(confidence, "置信度", number)
            if not 0 <= confidence <= 1:
                raise CandidateError(f"第 {number} 个候选的置信度应在 0 到 1 之间。")
        quote = raw.get("quote")
        text = raw.get("text")
        if quote is not None and not isinstance(quote, str):
            raise CandidateError(f"第 {number} 个候选的原话必须是文本。")
        if text is not None and not isinstance(text, str):
            raise CandidateError(f"第 {number} 个候选的建议文本必须是文本。")
        rows.append(dict(
            id=item_id, type=kind, start=round(start, 3), end=round(end, 3),
            quote=(quote or "").strip(), text=text or "",
            reason=str(raw.get("reason") or ""),
            source=str(raw.get("source") or "model"),
            confidence=confidence,
            needs_review=bool(raw.get("needs_review", True)),
            decision="pending",
        ))
        if kind == "highlight":
            evidence_end = _number(raw.get("evidence_end", end), "原话结束时间", number)
            if evidence_end > end + .001 or evidence_end < start:
                raise CandidateError("重点卡片不能提前到原话说完之前。")
            rows[-1]["evidence_end"] = evidence_end
    rows.sort(key=lambda row: (row["start"], row["end"], row["id"]))
    return rows


def decide(rows, decisions):
    """把用户的逐项决定写回候选；未知 ID 或重复决定都会报错。"""
    by_id = {row["id"]: row for row in rows}
    if decisions is None:
        decisions = ()
    if isinstance(decisions, dict):
        decisions = [{"id": key, "decision": value} for key, value in decisions.items()]
    if not isinstance(decisions, (list, tuple)):
        raise CandidateError("决定必须是一个列表。")
    for number, raw in enumerate(decisions, 1):
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            raise CandidateError(f"第 {number} 个决定缺少候选 ID。")
        item_id, decision = raw["id"], raw.get("decision")
        if decision not in DECISIONS:
            raise CandidateError(f"第 {number} 个决定的状态无效：{decision!r}")
        if item_id not in by_id:
            raise CandidateError(f"未知的候选 ID：{item_id}")
        if by_id[item_id]["decision"] != "pending":
            raise CandidateError(f"候选 {item_id} 已有决定，重复提交不会再次生效。")
        by_id[item_id]["decision"] = decision
    return rows


def of_type(rows, kind, decision=None):
    return [row for row in rows
            if row["type"] == kind and (decision is None or row["decision"] == decision)]


def rejected_spans(rows):
    """拒绝项的禁区：其他入口不得再剪掉这些区间。"""
    return [(row["start"], row["end"]) for row in rows if row["decision"] == "rejected"]


def overlaps(start, end, spans, *, margin=0.0):
    return any(start < span_end + margin and end > span_start - margin
               for span_start, span_end in spans)


def impact(rows, plans, duration):
    """逐项影响：删除后原片时长变化，以及该项映射到剪后时间轴的位置。"""
    from .editor import map_span
    report = []
    for row in rows:
        span = map_span(plans, row["start"], row["end"]) if plans else None
        report.append(dict(
            id=row["id"], type=row["type"], decision=row["decision"],
            start=row["start"], end=row["end"],
            saving=round(row["end"] - row["start"], 3) if row["type"] == "cut" else 0.0,
            mapped_start=None if span is None else span[0],
            mapped_end=None if span is None else span[1],
            kept=span is not None,
        ))
    return report


def apply_corrections(segments, rows, plans=None):
    """仅纠字：只替换字幕文本，绝不移动任何字幕的起止时间。"""
    from .editor import map_span
    applied, skipped = [], []
    for row in of_type(rows, "correction", "accepted"):
        quote, text = row["quote"], row["text"]
        if not quote or not text:
            raise CandidateError(f"纠字候选 {row['id']} 缺少原话或建议文字。")
        span = (row["start"], row["end"]) if plans is None else map_span(plans, row["start"], row["end"])
        if span is None:
            skipped.append(dict(id=row["id"], reason="原话已被剪掉，未改动任何文字。"))
            continue
        target = next((s for s in segments if s.start < span[1] and s.end > span[0]), None)
        if target is None or quote not in target.text:
            skipped.append(dict(id=row["id"], reason="原话不在当前字幕中，未改动任何文字。"))
            continue
        if target.text.count(quote) != 1:
            skipped.append(dict(id=row["id"], reason="该条字幕中原话重复，无法唯一定位，请手动复核。"))
            continue
        target.text = target.text.replace(quote, text, 1)
        applied.append(dict(id=row["id"], cue=target.index, before=quote, after=text))
    return applied, skipped


def mark_cards(rows, deletions):
    """原话被剪掉时，把关联的章节卡/重点项标记为待复核。"""
    spans = [(float(row["start"]), float(row["end"])) for row in deletions]
    cards = []
    for row in rows:
        if row["type"] not in ("chapter", "highlight") or row["decision"] != "accepted":
            continue
        cut = overlaps(row["start"], row["end"], spans)
        cards.append(dict(id=row["id"], type=row["type"], text=row["text"],
                          start=row["start"], end=row["end"],
                          needs_review=True if cut else row["needs_review"],
                          review_reason="原话已被剪掉，卡片位置需要人工复核。" if cut else ""))
    return cards
