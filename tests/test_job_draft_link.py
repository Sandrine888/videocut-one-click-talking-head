import threading

import pytest

from videocut.jobs import JobManager
from videocut.pipeline import GenerateOptions


@pytest.mark.parametrize("edit_during_render", [False, True])
def test_result_links_only_to_submitted_draft_version(tmp_path, edit_during_render):
    entered, release = threading.Event(), threading.Event()
    def runner(options, **kwargs):
        entered.set()
        assert release.wait(5)
        return {"task_id": kwargs["task_id"]}
    manager = JobManager(tmp_path, runner=runner)
    source = "a" * 32
    manager.drafts.save(source, dict(text=["旧稿"], options={"subtitle_style": {"effects": False}}))
    try:
        job = manager.start(GenerateOptions("input.mp4", str(tmp_path / "results"),
                                            reburn_task=source))
        assert entered.wait(5)
        if edit_during_render:
            manager.drafts.save(source, dict(text=["新稿"]), base_version=1)
    finally:
        release.set()
        manager.close()
    result = manager.snapshot(job["task_id"])
    assert result["status"] == "completed"
    draft = manager.drafts.read(source)
    if edit_during_render:
        assert draft["state"] == "draft" and draft["text"] == ["新稿"]
        assert draft["result_task"] is None
    else:
        assert draft["state"] == "regenerated"
        assert draft["result_task"] == job["task_id"]
        assert draft["options"]["subtitle_style"]["effects"] is False
