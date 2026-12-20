"""HTTP boundary regression: local session, imports, jobs and playable ranges."""
import http.cookiejar
import json
from pathlib import Path
import threading
import time
import zipfile
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, Request, urlopen

import pytest

from videocut import web


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "inspect_media", lambda path: {"path": str(path), "duration": 2,
                        "width": 640, "height": 360, "direction": "横屏"})
    server = web.create_server(tmp_path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with client.open(url + "/") as response:
        assert "__SESSION_TOKEN__" not in response.read().decode("utf-8-sig")
    try:
        yield server, url, client
    finally:
        server.shutdown(); server.server_close(); server.manager.close(); thread.join(3)


def test_cut_suggestions_endpoint_uses_completed_job_and_current_timeline(service, monkeypatch):
    from videocut import clip_review
    server, url, client = service
    task_id = "c" * 32
    server.manager._jobs[task_id] = dict(task_id=task_id, status="completed", result={"marker": "current"})
    seen = []
    def detect(result, **kwargs):
        seen.append((result, kwargs))
        return {"timeline": "current", "suggestions": [{"id": "one", "start": .1, "end": .5, "deletable": True}]}
    monkeypatch.setattr(clip_review, "suggestions", detect)
    data = json.load(client.open(Request(url + f"/api/jobs/{task_id}/cut-suggestions", data=b'{"refresh":true}')))
    assert data["timeline"] == "current" and data["suggestions"][0]["id"] == "one"
    assert seen == [({"marker": "current"}, {"refresh": True})]
    server.manager._jobs[task_id]["status"] = "running"
    with pytest.raises(HTTPError) as error:
        client.open(Request(url + f"/api/jobs/{task_id}/cut-suggestions", data=b'{}'))
    assert error.value.code == 400 and len(seen) == 1


def test_api_rejects_missing_session(service):
    _, url, _ = service
    with pytest.raises(HTTPError) as error:
        urlopen(url + "/api/health")
    assert error.value.code == 403


def test_post_rejects_cross_origin_even_with_cookie(service):
    _, url, client = service
    request = Request(url + "/api/jobs", data=b"{}",
                      headers={"Origin": "https://other.example"})
    with pytest.raises(HTTPError) as error:
        client.open(request)
    assert error.value.code == 403


def test_import_keeps_unicode_filename_and_reports_media(service):
    _, url, client = service
    from urllib.parse import quote
    request = Request(url + "/api/import", data=b"test video",
                      headers={"X-Filename": quote("中文 视频.mp4")})
    data = json.loads(client.open(request).read())
    assert data["name"] == "中文 视频.mp4"
    assert data["media"]["duration"] == 2
    assert Path(data["media"]["path"]).read_bytes() == b"test video"


def test_import_rejects_non_video_extension(service):
    _, url, client = service
    with pytest.raises(HTTPError) as error:
        client.open(Request(url + "/api/import", data=b"text", headers={"X-Filename": "file.txt"}))
    assert error.value.code == 400


def test_jobs_reject_truthy_string_for_trim_switch(service):
    _, url, client = service
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    with pytest.raises(HTTPError) as error:
        client.open(Request(url + "/api/jobs", data=json.dumps({
            "import_id": imported["import_id"], "trim_silence": "false"}).encode()))
    assert error.value.code == 400


def test_job_options_carry_hide_fillers_and_single_line(service):
    server, url, client = service
    captured = {}
    server.manager.runner = lambda options, **kwargs: captured.update(options=options) or {}
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    job = json.loads(client.open(Request(url + "/api/jobs", data=json.dumps({
        "import_id": imported["import_id"], "hide_fillers": True,
        "line_mode": "single", "hidden_filler_ids": [2],
    }).encode())).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    assert captured["options"].hide_fillers is True
    assert captured["options"].line_mode == "single"
    assert captured["options"].hidden_filler_ids == (2,)


def test_reference_upload_is_cleaned_and_passed_to_job_options(service):
    from urllib.parse import quote
    server, url, client = service
    captured = {}
    server.manager.runner = lambda options, **kwargs: captured.update(options=options) or {}
    reference_text = "欢迎使用拾言剪辑，这里是香蕉。"
    uploaded = json.loads(client.open(Request(
        url + "/api/reference",
        data=reference_text.encode("gb18030"),
        headers={"X-Filename": quote("参考文稿.txt")},
    )).read())
    assert uploaded["name"] == "参考文稿.txt"
    assert uploaded["chars"] == len(reference_text)
    assert uploaded["format"] == "text"
    assert len(uploaded["digest"]) == 64
    reference_dir = Path(server.manager.root) / "imports" / uploaded["reference_id"]
    assert (reference_dir / "reference.txt").read_text(encoding="utf-8") == reference_text
    assert json.loads((reference_dir / "reference.json").read_text(encoding="utf-8"))["digest"] == uploaded["digest"]

    imported = json.loads(client.open(Request(
        url + "/api/import", data=b"video", headers={"X-Filename": "source.mp4"})).read())
    job = json.loads(client.open(Request(url + "/api/jobs", data=json.dumps({
        "import_id": imported["import_id"],
        "reference_id": uploaded["reference_id"],
    }).encode())).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    options = captured["options"]
    assert options.reference_id == uploaded["reference_id"]
    assert options.reference_name == "参考文稿.txt"
    assert Path(options.reference_file).is_file()

    # Cleanup must keep a reference still used by a job.
    cleaned = json.loads(client.open(Request(
        url + "/api/storage/cleanup", data=b"{}",
        headers={"Content-Type": "application/json"})).read())
    assert cleaned["removed_imports"] == 0
    assert reference_dir.is_dir()

    client.open(Request(url + "/api/jobs/" + job["task_id"], method="DELETE"))
    cleaned = json.loads(client.open(Request(
        url + "/api/storage/cleanup", data=b"{}",
        headers={"Content-Type": "application/json"})).read())
    assert not reference_dir.exists()


def test_reference_upload_rejects_bad_or_oversize_files(service):
    _, url, client = service
    cases = [
        (b"\x00\x01\x02\xff\xfe" * 100, "bad.bin"),
        (b"", "empty.txt"),
        ("字" * (50_001), "long.txt"),
    ]
    for payload, name in cases:
        headers = {"X-Filename": name}
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        with pytest.raises(HTTPError) as error:
            client.open(Request(url + "/api/reference", data=payload, headers=headers))
        assert error.value.code == 400


def test_reference_upload_accepts_word_pdf_and_image_documents(service):
    from urllib.parse import quote

    server, url, client = service
    captured = []
    server.manager.runner = lambda options, **kw: captured.append(options) or {}
    imported = json.load(client.open(Request(url + "/api/import", data=b"video", headers={"X-Filename": "source.mp4"})))
    fixtures = Path(__file__).parent / "fixtures"
    cases = [
        ("reference_textbox.docx", "口播稿.docx", "docx", "文本框里的文稿。"),
        ("reference_zh.pdf", "参考稿.pdf", "pdf", "拾言"),
        ("reference_scan.png", "扫描稿.png", "image-ocr", "拾言"),
    ]
    for filename, upload_name, expected_format, expected_text in cases:
        uploaded = json.loads(client.open(Request(
            url + "/api/reference",
            data=(fixtures / filename).read_bytes(),
            headers={"X-Filename": quote(upload_name)},
        )).read())
        assert uploaded["format"] == expected_format
        reference_dir = Path(server.manager.root) / "imports" / uploaded["reference_id"]
        saved = (reference_dir / "reference.txt").read_text(encoding="utf-8")
        assert expected_text in saved
        meta = json.loads((reference_dir / "reference.json").read_text(encoding="utf-8"))
        assert meta["format"] == expected_format
        job = json.load(client.open(Request(url + "/api/jobs", data=json.dumps({
            "import_id": imported["import_id"], "reference_id": uploaded["reference_id"]}).encode())))
        for _ in range(100):
            if json.load(client.open(url + "/api/jobs/" + job["task_id"]))["status"] == "completed":
                break
            time.sleep(.01)
        assert captured[-1].reference_format == expected_format


def test_font_library_api_import_and_face_serving(service, tmp_path, monkeypatch):
    server, url, client = service
    from videocut import fonts
    library = tmp_path / "字体素材库"
    monkeypatch.setenv("VIDEOCUT_FONT_LIBRARY", str(library))
    archive = tmp_path / "fonts.zip"
    source = fonts.application_root() / "videocut" / "presets" / "fonts" / "SourceHanSansSC-Medium.otf"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.write(source, "商用字体素材包2026/01_黑体/思源黑体SC/SourceHanSansSC-Medium.otf")
    response = client.open(Request(url + "/api/fonts/import", data=json.dumps(
        {"path": str(archive)}).encode(), headers={"Content-Type": "application/json"}))
    imported = json.loads(response.read())
    assert imported["family_count"] == 1
    listed = json.loads(client.open(url + "/api/fonts").read())
    entry = listed["families"][0]
    assert entry["family"] == "Source Han Sans SC"
    face = entry["faces"][0]
    face_url = url + "/api/fonts/face/" + entry["id"] + "/" + face["face_id"]
    with client.open(face_url) as served:
        assert served.read() == source.read_bytes()


def test_result_supports_video_seeking_and_subtitle_download(service):
    server, url, client = service
    def runner(options, **kwargs):
        directory = Path(options.output_dir) / kwargs["task_id"]
        directory.mkdir(parents=True)
        video, srt = directory / "final.mp4", directory / "subtitles.srt"
        video.write_bytes(b"0123456789")
        srt.write_text("你好", encoding="utf-8")
        subtitles = directory / "subtitles.json"
        subtitles.write_text('[{"text":"你好"}]', encoding="utf-8")
        text_review = directory / "text_review.json"
        text_review.write_text('{"ok":true,"counts":{}}', encoding="utf-8")
        fit_report = directory / "fit_report.json"
        fit_report.write_text('{"mode":"crop","subject_kept":true}', encoding="utf-8")
        extras = {
            "transcript": '{"full_text":"raw"}',
            "mapped_transcript": '{"full_text":"mapped"}',
            "display_transcript": '{"full_text":"display"}',
            "display_edits": '{"hidden_fillers":[],"audio_changed":false}',
            "reference_text": "参考文稿",
            "reference_alignment": '{"reference_name":"参考文稿.txt"}',
            "term_suggestions": "[]",
            "content_candidates": '{"highlights":[]}',
            "speech_protections": '{"intervals":[]}',
            "speaker_report": '{"speakers":[]}',
        }
        for key, payload in extras.items():
            (directory / (key + ".json")).write_text(payload, encoding="utf-8")
        return {"video": str(video), "srt": str(srt), "task_dir": str(directory),
                "subtitles": str(subtitles), "text_review": str(text_review),
                "fit_report": str(fit_report), "effect_report": None,
                **{key: str(directory / (key + ".json")) for key in extras}}
    server.manager.runner = runner
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    job = json.loads(client.open(Request(url + "/api/jobs",
                    data=json.dumps({"import_id": imported["import_id"]}).encode())).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    assert status["status"] == "completed"
    base = url + "/files/" + job["task_id"]
    with client.open(Request(base + "/video", headers={"Range": "bytes=2-5"})) as response:
        assert response.status == 206
        assert response.headers["Content-Range"] == "bytes 2-5/10"
        assert response.read() == b"2345"
    with client.open(base + "/srt") as response:
        assert "attachment" in response.headers["Content-Disposition"]
        assert response.read().decode() == "你好"
    with client.open(base + "/subtitles") as response:
        assert json.loads(response.read()) == [{"text": "你好"}]
    with client.open(base + "/text_review") as response:
        assert json.loads(response.read())["ok"] is True
    with client.open(base + "/fit_report") as response:
        assert json.loads(response.read())["mode"] == "crop"
    for key in ("transcript", "mapped_transcript", "display_transcript", "display_edits",
                "reference_text", "reference_alignment",
                "term_suggestions", "content_candidates", "speech_protections",
                "speaker_report"):
        with client.open(base + "/" + key) as response:
            assert response.status == 200 and response.read()
    with pytest.raises(HTTPError) as unavailable:
        client.open(base + "/effect_report")
    assert unavailable.value.code == 404
    with pytest.raises(HTTPError) as error:
        client.open(Request(base + "/video", headers={"Range": "bytes=99-100"}))
    assert error.value.code == 416


def test_jobs_pass_font_choice_to_generate_options(service):
    server, url, client = service
    captured = {}

    def runner(options, **kwargs):
        captured["font"] = options.font
        directory = Path(options.output_dir) / kwargs["task_id"]
        directory.mkdir(parents=True)
        for name in ("final.mp4", "subtitles.srt", "subtitles.json"):
            (directory / name).write_bytes(b"ok")
        return {"video": str(directory / "final.mp4"), "srt": str(directory / "subtitles.srt"),
                "task_dir": str(directory), "subtitles": str(directory / "subtitles.json"),
                "text_review": None, "fit_report": None, "effect_report": None}

    server.manager.runner = runner
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    job = json.loads(client.open(Request(url + "/api/jobs", data=json.dumps({
        "import_id": imported["import_id"], "font": "KaiTi"}).encode())).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    assert status["status"] == "completed"
    assert captured["font"] == "KaiTi"


def test_jobs_reject_arbitrary_audio_filter(service):
    _, url, client = service
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    with pytest.raises(HTTPError) as error:
        client.open(Request(url + "/api/jobs", data=json.dumps({
            "import_id": imported["import_id"], "audio_mode": "volume=10"}).encode()))
    assert error.value.code == 400


def test_jobs_validate_fit_options(service):
    _, url, client = service
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    with pytest.raises(HTTPError) as error:
        client.open(Request(url + "/api/jobs", data=json.dumps({
            "import_id": imported["import_id"], "fit_mode": "auto"}).encode()))
    assert error.value.code == 400
    with pytest.raises(HTTPError) as error2:
        client.open(Request(url + "/api/jobs", data=json.dumps({
            "import_id": imported["import_id"], "target_orientation": "square"}).encode()))
    assert error2.value.code == 400
    with pytest.raises(HTTPError) as error3:
        client.open(Request(url + "/api/jobs", data=json.dumps({
            "import_id": imported["import_id"], "reburn_task": "bad-id",
            "edited_subtitles": [{"index": 1, "start": 0, "end": 1, "text": "好"}]}).encode()))
    assert error3.value.code == 400
    with pytest.raises(HTTPError) as error4:
        client.open(Request(url + "/api/jobs", data=json.dumps({
            "import_id": imported["import_id"], "font": "KaiTi,Red"}).encode()))
    assert error4.value.code == 400


def test_presets_fonts_source_video_jobs_list_delete_and_cleanup(service):
    server, url, client = service
    # 1. GET /api/presets (delegates to Role A's subtitle_style.list_presets)
    presets = json.loads(client.open(url + "/api/presets?width=720&height=1280").read())["presets"]
    assert [p["name"] for p in presets] == ["default", "bold_short", "clean_box", "minimal"]
    assert presets[0]["preview"]["orientation"] == "portrait"
    assert presets[0]["preview"]["font_file"] == "SourceHanSansSC-Medium.otf"

    # 1b. GET /api/fonts/{font_file} serves bundled OTF and rejects traversal
    with client.open(url + "/api/fonts/SourceHanSansSC-Medium.otf") as fresp:
        assert fresp.status == 200 and len(fresp.read(16)) == 16
    with pytest.raises(HTTPError) as bad_font:
        client.open(url + "/api/fonts/other.otf")
    assert bad_font.value.code == 404

    def runner(options, **kwargs):
        directory = Path(options.output_dir) / kwargs["task_id"]
        directory.mkdir(parents=True)
        video = directory / "final.mp4"
        video.write_bytes(b"final-bytes")
        return {"video": str(video), "task_dir": str(directory),
                "input_media": {"path": options.video}, "action": "quick", "preset": "default"}

    server.manager.runner = runner
    imp1 = json.loads(client.open(Request(url + "/api/import", data=b"0123456789",
                                          headers={"X-Filename": "first.mp4"})).read())
    imp2 = json.loads(client.open(Request(url + "/api/import", data=b"unused-video-data",
                                          headers={"X-Filename": "unused.mp4"})).read())
    job = json.loads(client.open(Request(url + "/api/jobs", data=json.dumps({
        "import_id": imp1["import_id"], "preset": "default"}).encode())).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    assert status["status"] == "completed"

    # 2. GET /files/{task_id}/source_video with Range for auditioning
    with client.open(Request(f"{url}/files/{job['task_id']}/source_video",
                             headers={"Range": "bytes=1-4"})) as resp:
        assert resp.status == 206
        assert resp.read() == b"1234"

    # 3. GET /api/jobs lists history
    listing = json.loads(client.open(url + "/api/jobs").read())
    assert len(listing["jobs"]) == 1 and listing["jobs"][0]["task_id"] == job["task_id"]

    # 4. POST /api/storage/cleanup removes unreferenced import imp2 but keeps imp1
    cleaned = json.loads(client.open(Request(url + "/api/storage/cleanup", data=b"{}")).read())
    assert cleaned["removed_imports"] == 1 and cleaned["freed_bytes"] > 0
    assert not Path(imp2["media"]["path"]).exists()
    assert Path(imp1["media"]["path"]).exists()

    # 5. DELETE /api/jobs/{task_id} removes task and metadata
    deleted = json.loads(client.open(Request(f"{url}/api/jobs/{job['task_id']}", method="DELETE")).read())
    assert deleted["deleted"] == job["task_id"]
    assert json.loads(client.open(url + "/api/jobs").read())["jobs"] == []
    # Now imp1 is also unreferenced and cleaned up
    cleaned2 = json.loads(client.open(Request(url + "/api/storage/cleanup", data=b"{}")).read())
    assert cleaned2["removed_imports"] == 1


TASK = "b" * 32


def post(client, url, path, payload):
    return client.open(Request(url + path, data=json.dumps(payload).encode("utf-8")))


def make_job(server, url, client):
    """Create one finished job and return its task id."""
    def runner(options, **kwargs):
        directory = Path(options.output_dir) / kwargs["task_id"]
        directory.mkdir(parents=True)
        (directory / "final.mp4").write_bytes(b"final")
        return {"video": str(directory / "final.mp4"), "task_dir": str(directory)}

    server.manager.runner = runner
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    job = json.loads(post(client, url, "/api/jobs", {"import_id": imported["import_id"]}).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    assert status["status"] == "completed"
    return job["task_id"]


def test_edit_draft_round_trip_version_conflict_and_legacy_migration(service):
    server, url, client = service
    task = make_job(server, url, client)
    assert json.loads(client.open(url + f"/api/jobs/{task}/edit-draft").read())["draft"] is None
    # E 的旧浏览器草稿形状直接迁入，并标记 legacy。
    legacy = post(client, url, f"/api/jobs/{task}/edit-draft", {
        "preset": "bold_short", "font": "KaiTi", "subtitle_scale": 110,
        "subtitle_bottom": 18, "audio_mode": "normalize", "music": True,
        "text": ["你好", ""], "cues": [{"start": 0.2, "end": 0.7, "text": "你好"}]})
    saved = json.loads(legacy.read())
    assert saved["version"] == 1 and saved["legacy"] is True and saved["state"] == "draft"
    assert saved["options"]["font"] == "KaiTi" and saved["text"] == ["你好", ""]

    with pytest.raises(HTTPError) as stale:
        post(client, url, f"/api/jobs/{task}/edit-draft", {"text": ["旧"], "base_version": 0})
    assert stale.value.code == 400
    with pytest.raises(HTTPError) as broken:
        post(client, url, f"/api/jobs/{task}/edit-draft", {"text": "不是列表", "base_version": 1})
    assert broken.value.code == 400
    # 保存失败后旧草稿必须原样保留，界面不能显示“已保存”。
    assert json.loads(client.open(url + f"/api/jobs/{task}/edit-draft").read())["draft"]["text"] == ["你好", ""]

    regenerated = post(client, url, f"/api/jobs/{task}/edit-draft",
                       {"text": ["你好", "世界"], "base_version": 1, "result_task": TASK})
    record = json.loads(regenerated.read())
    assert record["version"] == 2 and record["state"] == "regenerated"
    assert record["result_task"] == TASK and record["base_task"] == task

    cleared = json.loads(client.open(Request(url + f"/api/jobs/{task}/edit-draft",
                                             method="DELETE")).read())
    assert cleared["cleared"] is True
    assert json.loads(client.open(url + f"/api/jobs/{task}/edit-draft").read())["draft"] is None
    # 草稿只属于它的任务：任务不存在时不提供接口。
    with pytest.raises(HTTPError) as orphan:
        client.open(url + f"/api/jobs/{TASK}/edit-draft")
    assert orphan.value.code == 404


def test_plan_versions_can_be_saved_listed_and_restored(service):
    server, url, client = service
    task = make_job(server, url, client)
    first = json.loads(post(client, url, f"/api/jobs/{task}/plans", {
        "label": "只删一处", "decisions": [{"id": "cut-1.000-1.500", "decision": "accepted"}],
        "options": {"preset": "default"}}).read())
    second = json.loads(post(client, url, f"/api/jobs/{task}/plans", {
        "label": "全删", "decisions": [{"id": "cut-1.000-1.500", "decision": "accepted"},
                                        {"id": "cut-2.000-2.500", "decision": "accepted"}]}).read())
    assert (first["version"], second["version"]) == (1, 2)
    plans = json.loads(client.open(url + f"/api/jobs/{task}/plans").read())["plans"]
    assert [row["label"] for row in plans] == ["只删一处", "全删"]

    restored = json.loads(post(client, url, f"/api/jobs/{task}/plans/1/restore", {}).read())
    assert [row["id"] for row in restored["draft"]["decisions"]] == ["cut-1.000-1.500"]
    assert restored["draft"]["options"]["preset"] == "default"
    with pytest.raises(HTTPError) as missing:
        post(client, url, f"/api/jobs/{task}/plans/9/restore", {})
    assert missing.value.code == 400


def test_plan_snapshot_restores_text_and_rejects_stale_restores(service):
    server, url, client = service
    task = make_job(server, url, client)
    plan = json.loads(post(client, url, f"/api/jobs/{task}/plans", dict(
        label="香蕉方案", decisions=[], options=dict(speed=2),
        snapshot=dict(text=["香蕉"], cues=[dict(start=0, end=1, text="香蕉")],
                      candidates=[], decisions=[], options=dict(speed=2)))).read())
    server.manager.drafts.save(task, dict(text=["橙子"], options=dict(speed=.5)))
    with pytest.raises(HTTPError) as conflict:
        post(client, url, f"/api/jobs/{task}/plans/{plan['version']}/restore", {"base_version": 0})
    assert conflict.value.code == 400
    assert server.manager.drafts.read(task)["text"] == ["橙子"]
    restored = json.loads(post(client, url, f"/api/jobs/{task}/plans/{plan['version']}/restore", {"base_version": 1}).read())
    assert restored["draft"]["text"] == ["香蕉"] and restored["draft"]["options"]["speed"] == 2
    assert restored["draft"]["cues"][0]["index"] == 1
    with pytest.raises(HTTPError) as unknown:
        post(client, url, f"/api/jobs/{'f'*32}/plans", dict(label="孤儿", decisions=[]))
    assert unknown.value.code == 404


def test_music_tracks_expose_an_audition_address(service):
    _, url, client = service
    tracks = json.loads(client.open(url + "/api/music").read())
    assert tracks["default"] == "calm" and "calm" in [row["id"] for row in tracks["tracks"]]
    with client.open(url + "/api/music/calm") as response:
        assert response.read(4) == b"RIFF"
    with pytest.raises(HTTPError) as unknown:
        client.open(url + "/api/music/nope")
    assert unknown.value.code == 400


def test_music_mix_preview_endpoint(service, monkeypatch):
    server, url, client = service
    import videocut.studio as studio

    calls = []

    def fake_preview(video, work, settings, *, start, seconds, audio_mode):
        calls.append((settings, start, seconds, audio_mode))
        Path(work).mkdir(parents=True, exist_ok=True)
        mix = Path(work) / "mix.m4a"
        voice = Path(work) / "voice.m4a"
        mix.write_bytes(b"mix")
        voice.write_bytes(b"voice")
        return {"mix": str(mix), "voice": str(voice)}

    monkeypatch.setattr(studio, "music_preview", fake_preview)

    def runner(options, **kwargs):
        directory = Path(options.output_dir) / kwargs["task_id"]
        directory.mkdir(parents=True)
        video = directory / "final.mp4"
        video.write_bytes(b"final")
        return {"video": str(video), "task_dir": str(directory)}

    server.manager.runner = runner
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    job = json.loads(post(client, url, "/api/jobs", {"import_id": imported["import_id"]}).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    base = url + f"/api/jobs/{job['task_id']}/music-preview"
    with client.open(base + "?track=calm&volume=0.4&voice=normalize&start=0.5&seconds=5") as response:
        assert response.read() == b"mix"
    assert calls[0][0] == {"enabled": True, "track": "calm", "volume": 0.4}
    assert calls[0][1:] == (0.5, 5.0, "normalize")
    with client.open(base + "?track=calm&volume=0&voice=original") as response:
        assert response.read() == b"voice"
    assert calls[1][0]["enabled"] is False
    with pytest.raises(HTTPError) as bad:
        client.open(base + "?track=calm&volume=2")
    assert bad.value.code == 400
    for query in ("volume=nan", "start=inf", "start=-1", "start=999999", "seconds=31"):
        with pytest.raises(HTTPError) as bad:
            client.open(base + "?track=calm&" + query)
        assert bad.value.code == 400, query


def test_candidates_endpoint_reports_impact_and_preview(service):
    server, url, client = service

    def runner(options, **kwargs):
        directory = Path(options.output_dir) / kwargs["task_id"]
        directory.mkdir(parents=True)
        video = directory / "final.mp4"
        video.write_bytes(b"final")
        return {"video": str(video), "task_dir": str(directory),
                "candidates": [{"id": "cut-1.000-1.500", "decision": "accepted",
                                "preview": {"url": f"/files/{kwargs['task_id']}/source_video",
                                            "start": 1.0, "end": 1.5}}],
                "candidate_impact": [{"id": "cut-1.000-1.500", "saving": 0.5, "kept": False}],
                "expected_duration": 9.5,
                "source_preview": {"url": f"/files/{kwargs['task_id']}/source_video"}}

    server.manager.runner = runner
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    job = json.loads(post(client, url, "/api/jobs", {"import_id": imported["import_id"]}).read())
    for _ in range(100):
        status = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    data = json.loads(client.open(url + f"/api/jobs/{job['task_id']}/candidates").read())
    assert data["expected_duration"] == 9.5
    assert data["candidates"][0]["preview"]["start"] == 1.0
    assert data["impact"][0]["saving"] == 0.5


def test_existing_job_exposes_stored_c_quote_candidates_without_reupload(service):
    server, url, client = service
    task = make_job(server, url, client)
    folder = server.manager.root / "results" / task
    folder.mkdir(parents=True, exist_ok=True)
    content = folder / "content_candidates.json"
    content.write_text(json.dumps(dict(highlights=[dict(start=.1, end=1., text="这是一条完整的重点原话", confidence=.6)], chapters=[])), encoding="utf8")
    with server.manager._lock:
        server.manager._jobs[task]["result"].update(content_candidates=str(content), input_media=dict(duration=2))
    result = json.load(client.open(url+f"/api/jobs/{task}/candidates"))
    row = result["candidates"][0]
    assert row["type"] == "highlight" and row["decision"] == "pending" and row["evidence_end"] == 1
    again = json.load(client.open(url+f"/api/jobs/{task}/candidates"))
    assert again["candidates"][0]["id"] == row["id"]


def test_jobs_validate_new_editing_parameters(service):
    _, url, client = service
    imported = json.loads(client.open(Request(url + "/api/import", data=b"video",
                                             headers={"X-Filename": "source.mp4"})).read())
    base = {"import_id": imported["import_id"]}
    bad_payloads = [
        dict(manual_cuts=[{"start": 1.0, "end": 9.0}]),
        dict(manual_cuts="not-a-list"),
        dict(speed=3),
        dict(speed_ranges=[{"start": 0, "end": 1, "speed": 3}]),
        dict(transitions=[{"at": 1.0, "kind": "xfade", "duration_ms": 400}]),
        dict(silence_ids=["silence-0.500-1.000"]),
        dict(music_track="calm"),
        dict(music=True, music_volume=2),
        dict(allow_empty_subtitles="yes"),
        dict(candidates=[{"type": "unknown", "start": 0, "end": 1}]),
        dict(decisions=[{"id": "x", "decision": "maybe"}]),
        dict(base_task="not-a-task"),
    ]
    for payload in bad_payloads:
        with pytest.raises(HTTPError) as error:
            post(client, url, "/api/jobs", {**base, **payload})
        assert error.value.code == 400, payload
