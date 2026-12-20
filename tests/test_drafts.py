import concurrent.futures

import pytest

from videocut.drafts import DraftError, DraftStore


def test_modified_draft_preserves_edit_settings_and_needs_regeneration(tmp_path):
    store = DraftStore(tmp_path)
    task, output = "a" * 32, "b" * 32
    options = dict(manual_cuts=[dict(start=1, end=2)], speed=2,
                   transitions=[], chapters="00:00 开场", text_color="#FFFFFF",
                   effects={"enabled": False}, hide_fillers=True)
    store.save(task, dict(text=[""], options=options), result_task=output)
    saved = store.save(task, dict(text=["改字"], options=options), base_version=1)
    assert saved["state"] == "draft"
    assert saved["result_task"] == output
    assert DraftStore(tmp_path).read(task)["options"] == options


def test_concurrent_saves_cannot_overwrite_same_version(tmp_path):
    store = DraftStore(tmp_path)
    task = "a" * 32
    store.save(task, dict(text=["原稿"]))
    def save(text):
        try:
            return store.save(task, dict(text=[text]), base_version=1)["version"]
        except DraftError:
            return "conflict"
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, ["甲", "乙"]))
    assert sorted(map(str, results)) == ["2", "conflict"]


def test_saved_plan_keeps_an_independent_full_snapshot(tmp_path):
    store = DraftStore(tmp_path)
    task = "a" * 32
    body = dict(text=["香蕉"], cues=[dict(start=0, end=1, text="香蕉")],
                options=dict(speed=2), candidates=[], decisions=[])
    plan = store.save_plan(task, label="方案一", decisions=[], options=body["options"], snapshot=body)
    store.save(task, dict(text=["橙子"], options=dict(speed=.5)))
    saved = DraftStore(tmp_path).read_plan(task, plan["version"])
    assert saved["snapshot"]["text"] == ["香蕉"]
    assert saved["snapshot"]["cues"][0]["index"] == 1
    assert saved["snapshot"]["options"]["speed"] == 2


@pytest.mark.parametrize("start,end", [(float("nan"), 1), (0, float("inf"))])
def test_invalid_time_does_not_replace_saved_draft(tmp_path, start, end):
    store = DraftStore(tmp_path)
    task = "a" * 32
    original = store.save(task, dict(text=["原稿"]))
    with pytest.raises(DraftError):
        store.save(task, dict(text=["新"], cues=[dict(start=start, end=end)]))
    assert store.read(task) == original
