"""Render only explicitly accepted, supported cards on the shared edit axis."""
from pathlib import Path


def prepare(asset, candidates, deletions, plans, duration, media, directory):
    import pysubs2
    from .candidates import mark_cards, overlaps
    from .editor import map_time
    from .subtitle_style import _ass_text
    report = mark_cards(candidates, deletions)
    if not any(r["type"] == "highlight" and r["decision"] == "accepted" for r in candidates):
        return asset, report
    by_id = {r["id"]: r for r in report}
    subs = pysubs2.load(str(asset), encoding="utf8") if asset else pysubs2.SSAFile()
    subs.info.update(PlayResX=str(media["width"]), PlayResY=str(media["height"]))
    size = max(16, round(min(media["width"], media["height"]) * .042))
    subs.styles["BHighlight"] = pysubs2.SSAStyle(fontname="Source Han Sans SC", fontsize=size,
        alignment=pysubs2.Alignment.TOP_RIGHT, marginr=round(media["width"]*.05),
        marginv=round(media["height"]*.09), marginl=round(media["width"]*.5),
        outline=2, shadow=0, borderstyle=3, backcolor=pysubs2.Color(24,27,32,30))
    rendered = False
    spans = [(r["start"], r["end"]) for r in deletions]
    evidence_path = Path(directory)/"transcript.json"
    if not evidence_path.is_file():
        evidence_path = Path(directory)/"mapped_transcript.json"
    import json, re
    evidence = json.loads(evidence_path.read_text(encoding="utf8")).get("chars", [])
    for row in candidates:
        if row["type"] != "highlight" or row["decision"] != "accepted":
            continue
        item = by_id[row["id"]]
        spoken = "".join(c["char"] for c in evidence if c["start"] < row["end"] and c["end"] > row["start"])
        compact = lambda text: re.sub(r"[\W_]", "", text)
        if row["quote"] and compact(row["quote"]) not in compact(spoken):
            item.update(needs_review=True, rendered=False, review_reason="原话证据与当前识别不一致，请复核后重新定位。")
            continue
        at = map_time(plans, row["end"]) if plans else row["end"]
        if overlaps(row["start"], row["end"], spans) or at is None or duration-at < .2:
            item.update(needs_review=True, rendered=False, review_reason="原话被删或结束后没有展示空间，请重新定位。")
            continue
        end = min(duration, at + 3)
        text = row["text"] or row["quote"]
        if not text.strip():
            raise ValueError("接受的重点卡片缺少文字。")
        # Text is escaped and line-wrapped; never inject user strings as ASS tags.
        lines = [text[i:i+12] for i in range(0, len(text), 12)]
        subs.events.append(pysubs2.SSAEvent(start=round(at*1000), end=round(end*1000),
            style="BHighlight", text=r"{\fad(150,150)}" + r"\N".join(_ass_text(line) for line in lines)))
        item.update(rendered=True, needs_review=False, display_start=at, display_end=end)
        rendered = True
    if rendered:
        asset = Path(directory)/"plan_cards.ass"
        subs.save(str(asset), encoding="utf8")
    return asset, report
