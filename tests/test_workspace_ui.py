import json
from pathlib import Path
from threading import Event
from urllib.request import build_opener, HTTPCookieProcessor
from http.cookiejar import CookieJar
from threading import Thread

from videocut.jobs import JobManager
from videocut.pipeline import GenerateOptions, list_presets
from videocut.web import create_server


def test_pause_and_remove_waiting(tmp_path):
    started, gate = Event(), Event()
    order = []

    def runner(options, **kwargs):
        order.append(options.video)
        started.set()
        gate.wait(4)
        return {}

    manager = JobManager(tmp_path, runner=runner)
    try:
        manager.start(GenerateOptions("first"))
        assert started.wait(2)
        manager.pause_queue(True)
        second = manager.start(GenerateOptions("second"), enqueue=True)
        third = manager.start(GenerateOptions("third"), enqueue=True)
        manager.cancel_waiting(second["task_id"])
        gate.set()
        assert manager.snapshot(third["task_id"])["status"] == "queued"
        assert manager.paused
        manager.pause_queue(False)
    finally:
        gate.set()
        manager.close()
    assert order == ["first", "third"]
    assert manager.snapshot(second["task_id"])["status"] == "cancelled"


def test_workspace_resources_and_queue(tmp_path):
    server = create_server(tmp_path, port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    client = build_opener(HTTPCookieProcessor(CookieJar()))
    try:
        with client.open(base + "/") as response:
            page = response.read().decode()
            assert all(f'id="{panel}"' in page for panel in ("home", "editor", "queue"))
            assert "__SESSION_TOKEN__" not in page
            assert 'id="reference-file"' in page and 'id="reference-pick"' in page
            assert 'id="reference-text-download"' in page
            assert 'id="cue-start"' in page and 'id="cue-end"' in page
            assert 'id="cue-apply"' in page
            assert 'id="cue-split-help"' in page
            assert 'id="subtitle-length-help"' in page
            assert "一至两行" not in page
            assert 'data-edit="snap-start"' in page and 'data-edit="snap-end"' in page
            assert 'id="duration-seconds"' in page
            assert '<script defer src="/cue_time.js"></script>' in page
        for path in ("studio.js", "studio.css", "cue_time.js", "icons.js",
                     "import.svg", "valley.svg", "green.svg"):
            with client.open(base + "/" + path) as response:
                assert response.read()
        with client.open(base + "/studio.js") as response:
            script = response.read().decode()
            assert "/api/reference" in script and "reference_id" in script
            assert "reference-alignment-download" in script
            assert "CueTime.parseInput" in script
            assert "CueTime.validateChange" in script
            assert "CueTime.formatTenth" in script
            assert "CueTime.formatSecondsTenth" in script
            assert "CueTime.splitAtCursor" in script
            assert "rawCaret" in script and "ed.caret" in script
            assert '.length > 2' not in script
            assert "applyCueTimes" in script
            assert "changed(true, c.start + 0.01)" in script
        with client.open(base + "/studio.css") as response:
            css = response.read().decode()
            assert ".cue-time-panel" in css and "#duration" in css
            assert ".duration-seconds" in css
        for paused in (True, False):
            with client.open(base + "/api/queue", json.dumps(dict(paused=paused)).encode()) as response:
                assert json.load(response)["paused"] is paused
            with client.open(base + "/api/queue") as response:
                assert json.load(response)["paused"] is paused
            with client.open(base + "/api/jobs") as response:
                assert json.load(response)["paused"] is paused
        assert {"default", "gold", "mint", "white"} <= {p["id"] for p in json.load(client.open(base + "/api/presets?studio=1"))["presets"]}
    finally:
        server.shutdown()
        server.server_close()
        server.manager.close()
        thread.join(3)


def test_studio_editor_exposes_draft_timeline_and_review_controls():
    root = Path(__file__).resolve().parents[1] / "videocut" / "webui"
    page = (root / "index.html").read_text(encoding="utf-8")
    script = (root / "studio.js").read_text(encoding="utf-8")
    for element in ("edit-plan", "cut-start", "cut-end", "cut-add", "cuts", "edit-speed",
                    "edit-transition", "silences", "candidates", "plans", "save-plan",
                    "plan-restore", "listen-source", "edit-music-track", "edit-music-volume",
                    "bgm-preview", "bgm-mix-preview", "selection", "music-preview",
                    "compare", "compare-dialog", "compare-source", "compare-final",
                    "range-speed", "speed-range-add", "speed-ranges", "local-terms"):
        assert f'id="{element}"' in page, element
    for token in ("persistServerDraft", "/edit-draft", "/plans", "/candidates",
                  "allow_empty_subtitles", "playSourceRange",
                  'localStorage.getItem("studio-"', "/music-preview?",
                  "resetMusicButtons", "pauseOtherAudio(audio)",
                  "compare-dialog", "/source_video", "renderSpeedRanges",
                  "speed_ranges", "上次成片实际缩短", "与预计差",
                  "term_suggestions", "renderTermItems", "setTermStatus"):
        assert token in script, token
