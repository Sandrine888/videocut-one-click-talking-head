import json
import pytest
from videocut.candidates import normalize, decide, CandidateError
from videocut.plan_cards import prepare


@pytest.mark.parametrize("deleted,quote,reason", [
    ([dict(start=.2, end=.4)], "你好", "原话被删"),
    ([], "没有说过", "证据")])
def test_accepted_card_without_intact_evidence_is_not_rendered(tmp_path, deleted, quote, reason):
    (tmp_path/"transcript.json").write_text(json.dumps(dict(chars=[
        dict(char="你", start=.2, end=.5), dict(char="好", start=.5, end=.9)])), encoding="utf8")
    rows = normalize([dict(id="card", type="highlight", start=.2, end=.9, quote=quote, text="重点")], 4)
    decide(rows, [dict(id="card", decision="accepted")])
    asset, report = prepare(None, rows, deleted, None, 4, dict(width=640, height=360), tmp_path)
    assert asset is None and report[0]["needs_review"] and not report[0]["rendered"]
    assert reason in report[0]["review_reason"]


def test_card_cannot_be_dragged_before_the_end_of_its_evidence():
    with pytest.raises(CandidateError, match="提前"):
        normalize([dict(type="highlight", start=0, end=1, evidence_end=2, quote="原话", text="重点")], 4)


def test_ambiguous_correction_never_changes_the_first_matching_word():
    from videocut.candidates import apply_corrections
    from videocut.output.local import SubtitleSegment
    cue = SubtitleSegment(1, 0, 2, "好好")
    rows = normalize([dict(id="fix", type="correction", start=1, end=2, quote="好", text="号")], 2)
    decide(rows, [dict(id="fix", decision="accepted")])
    applied, skipped = apply_corrections([cue], rows)
    assert cue.text == "好好" and not applied and skipped
