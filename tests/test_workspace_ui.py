import json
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
            assert 'id="delete-cue"' in page
            assert 'id="new-start"' in page and 'id="new-end"' in page
            assert 'id="add-cue"' in page
            assert 'id="advanced-rerun"' in page and "进阶版重新分析" in page
            assert 'id="cue-text"' in page and "字幕文字（可直接修改）" in page
            assert "新增字幕" in page and "调整当前字幕时间与分段" in page
            assert "起点默认始终跟随当前音频光标" in page
            assert "手动输入后固定不再跟随" in page
            assert page.index('id="add-cue"') < page.index('class="cue-tools"')
            assert 'data-edit="start-"' not in page and 'data-edit="start+"' not in page
            assert 'data-edit="end-"' not in page and 'data-edit="end+"' not in page
            assert "起点 −0.1 秒" not in page and "终点 +0.1 秒" not in page
            assert "多条字幕可以同时存在" in page
            assert "cue-split-help" in page
            assert 'id="subtitle-length-help"' in page
            assert 'id="strip-periods"' in page
            assert 'id="subtitle-length"' in page
            assert "标题、重点与章节原话候选" in page
            assert "一至两行" not in page
            assert 'data-edit="snap-start"' in page and 'data-edit="snap-end"' in page
            assert 'id="duration-seconds"' in page
            assert 'id="now">0.0</b><span class="now-unit">秒</span>' in page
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
            assert '$("now").textContent = fmtSecondsTenth(t)' in script
            assert "CueTime.splitAtCursor" in script
            assert "CueTime.stripSentencePeriods" in script
            assert "subtitle-length" in script
            assert "置信 " in script and "confidence_reason" in script
            assert '$("add-cue").onclick' in script
            assert '$("delete-cue").onclick' in script
            assert '$("advanced-rerun").onclick' in script
            assert '$("new-start").value = t.toFixed(2)' in script
            assert '$("new-start").value = $("new-end").value = ""' in script
            assert "newStartManual" in script
            assert "cue.end - 0.001" in script
            assert '$("cue-text").oninput' in script
            assert "syncCueTexts" in script
            assert "rawCaret" in script and "ed.caret" in script
            assert '.length > 2' not in script
            assert "applyCueTimes" in script
            assert "changed(true, c.start + 0.01)" in script
        with client.open(base + "/studio.css") as response:
            css = response.read().decode()
            assert ".cue-time-panel" in css and "#duration" in css
            assert ".duration-seconds" in css and ".now-unit" in css
            assert ".cue-add" in css and ".cue-tools button.danger" in css
            assert ".cue-text-editor" in css
        for paused in (True, False):
            with client.open(base + "/api/queue", json.dumps(dict(paused=paused)).encode()) as response:
                assert json.load(response)["paused"] is paused
            with client.open(base + "/api/jobs") as response:
                assert json.load(response)["paused"] is paused
        assert {"default", "gold", "mint", "white"} <= {p["id"] for p in json.load(client.open(base + "/api/presets?studio=1"))["presets"]}
    finally:
        server.shutdown()
        server.server_close()
        server.manager.close()
        thread.join(3)
