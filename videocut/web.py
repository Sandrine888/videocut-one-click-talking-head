"""Loopback HTTP adapter for the local editing workspace."""

import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import secrets
import shutil
import threading
from urllib.parse import parse_qs, unquote, urlsplit
import uuid
import webbrowser

from .jobs import BusyError, JobManager
from .media import check_tools, inspect_media
from .pipeline import GenerateOptions, load_adapters, write_json
from .reference_text import (MAX_REFERENCE_BYTES, MAX_REFERENCE_CHARS,
                             REFERENCE_SUFFIXES, load_reference_bytes,
                             sanitize_reference_name)
from .subtitle_style import FONT_ALIASES, FONT_RATIOS, PALETTES, available_fonts, list_presets, normalize_font_name, validate_style

MAX_UPLOAD = 2 * 1024 ** 3


def create_server(workspace, port=8765, *, adapters_spec=None):
    manager = JobManager(workspace, adapters=load_adapters(adapters_spec))
    root = manager.root
    imports = root / "imports"
    imports.mkdir(exist_ok=True)
    preview_lock = threading.Lock()
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def send_bytes(self, payload, status=200, content_type="application/json; charset=utf-8"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(payload)

        def json(self, value, status=200):
            self.send_bytes(json.dumps(value, ensure_ascii=False).encode("utf-8"), status)

        def authorize(self, api=True):
            port = self.server.server_port
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if self.headers.get("Host") not in allowed:
                raise PermissionError("仅允许从本机打开工具。")
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + h for h in allowed}:
                raise PermissionError("请求来源不匹配，请从工具页面操作。")
            if api:
                cookie = self.headers.get("Cookie", "")
                supplied = self.headers.get("X-Videocut-Token", "")
                cookies = dict(pair.strip().split("=", 1) for pair in cookie.split(";") if "=" in pair)
                if not (secrets.compare_digest(supplied, token) or
                        secrets.compare_digest(cookies.get("videocut_session", ""), token)):
                    raise PermissionError("会话已失效，请刷新页面。")

        def do_GET(self):
            try:
                path = urlsplit(self.path).path
                self.authorize(api=path != "/")
                if path == "/":
                    page = (Path(__file__).parent / "webui" / "index.html").read_text(encoding="utf-8")
                    page = page.replace("__SESSION_TOKEN__", token)
                    payload = page.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Set-Cookie", f"videocut_session={token}; HttpOnly; SameSite=Strict; Path=/")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'")
                    self.end_headers()
                    self.wfile.write(payload)
                elif path in {"/studio.css", "/studio.js", "/cue_time.js", "/icons.js",
                              "/import.svg", "/valley.svg", "/green.svg"}:
                    asset = Path(__file__).parent / "webui" / path[1:]
                    mime = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
                    self.send_bytes(asset.read_bytes(), content_type=mime[asset.suffix])
                elif path == "/api/fonts":
                    from .fonts import list_families
                    self.json(list_families(auto_import=False))
                elif match := re.fullmatch(r"/api/fonts/face/([a-f0-9]{12})/(f\d{2})", path):
                    from .fonts import face_path
                    self.send_file(face_path(match[1], match[2]), download=False)
                elif path == "/api/advanced/settings":
                    from .advanced import public_settings
                    self.json(public_settings())
                elif path == "/api/features":
                    from .speech_tools import available, backend_report
                    status = root / "update.json"
                    update = json.loads(status.read_text(encoding="utf8")) if status.is_file() else {}
                    self.json({**available(), **update, "backend_report": backend_report(),
                               "reference_text": dict(
                                   max_chars=MAX_REFERENCE_CHARS,
                                   max_bytes=MAX_REFERENCE_BYTES,
                                   suffixes=sorted(REFERENCE_SUFFIXES))})
                elif path == "/api/presets":
                    query = parse_qs(urlsplit(self.path).query)
                    width = int(query.get("width", ["1280"])[0])
                    height = int(query.get("height", ["720"])[0])
                    studio = query.get("studio") == ["1"]
                    items = list_presets(width, height, studio=studio)
                    if studio:
                        from .subtitle_style import load_template
                        for item in items:
                            item.update(id=item["name"], template=load_template(preset=item["name"]))
                        self.json({"presets": items, "palettes": PALETTES, "fonts": available_fonts(),
                                   "font_aliases": FONT_ALIASES, "font_ratios": FONT_RATIOS})
                    else:
                        self.json({"presets": items})
                elif match := re.fullmatch(r"/api/fonts/(SourceHanSansSC-(?:Medium|Bold)\.otf)", path):
                    font_path = Path(__file__).resolve().parent / "presets" / "fonts" / match[1]
                    if not font_path.is_file():
                        raise KeyError("内置字体文件不可用。")
                    self.send_file(font_path, download=False)
                elif path == "/api/jobs":
                    jobs = manager.list_jobs()
                    self.json({"jobs": jobs, "paused": manager.paused,
                               "storage_bytes": manager._dir_size(root)})
                elif path == "/api/queue":
                    self.json({"paused": manager.paused})
                elif path == "/api/health":
                    issues = []
                    try:
                        check_tools()
                    except Exception as exc:
                        issues.append(str(exc))
                    from .speech_tools import available
                    lite = available()["lite"]
                    if not lite and importlib.util.find_spec("funasr") is None:
                        issues.append("当前 Python 环境缺少 FunASR，请使用已配置的识别环境。")
                    if manager.adapters.effect_builder and importlib.util.find_spec("pysubs2") is None:
                        issues.append("当前 Python 环境缺少 pysubs2，无法运行动效模块，请安装项目依赖或重新解压完整试用包。")
                    from .transcribe import resolve_model_name
                    if not lite and not Path(resolve_model_name("paraformer-zh")).is_dir():
                        issues.append("缺少本地模型。请把完整识别模型复制到工具目录下的 models/paraformer-zh，再刷新页面。")
                    self.json(dict(ready=not issues, issues=issues, max_upload_bytes=MAX_UPLOAD,
                                   note="语音识别使用本地模型。"))
                elif path == "/api/music":
                    from .studio import DEFAULT_TRACK, track_info, track_names
                    self.json({"tracks": [track_info(name) for name in track_names()],
                               "default": DEFAULT_TRACK})
                elif match := re.fullmatch(r"/api/music/([a-z]{1,16})", path):
                    from .studio import score
                    folder = root / "music"
                    folder.mkdir(exist_ok=True)
                    wav = folder / (match[1] + ".wav")
                    if not wav.is_file():
                        score(wav, track=match[1])
                    self.send_file(wav, download=False)
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/music-preview", path):
                    from .studio import TRACK_IDS, music_preview
                    job = manager.snapshot(match[1])
                    if job["status"] != "completed":
                        raise ValueError("请先完成出片再试听混音。")
                    query = parse_qs(urlsplit(self.path).query)
                    track = query.get("track", ["calm"])[0]
                    if track not in TRACK_IDS:
                        raise ValueError("未知配乐曲目。")
                    try:
                        volume = float(query.get("volume", ["0.35"])[0])
                        start = float(query.get("start", ["0"])[0])
                        seconds = float(query.get("seconds", ["10"])[0])
                    except ValueError:
                        raise ValueError("试听参数不是数字。") from None
                    import math
                    if (not all(math.isfinite(v) for v in (volume, start, seconds))
                            or not (0 <= volume <= 1.5) or not (1 <= seconds <= 30)
                            or start < 0 or start > 24 * 3600):
                        raise ValueError("试听参数超出范围。")
                    voice = query.get("voice", ["normalize"])[0]
                    if voice not in {"original", "normalize", "denoise"}:
                        raise ValueError("音频模式无效。")
                    result = job.get("result") or {}
                    video = Path(result.get("clean_source") or result.get("video") or "")
                    if not video.is_file():
                        raise ValueError("找不到可试听的画面音频。")
                    folder = root / "previews" / match[1]
                    folder.mkdir(parents=True, exist_ok=True)
                    out = folder / f"{track}-{volume:.2f}-{voice}-{start:.2f}-{seconds:.1f}.m4a"
                    if not out.is_file():
                        with preview_lock:
                            if not out.is_file():
                                work = folder / ("tmp-" + uuid.uuid4().hex)
                                try:
                                    built = music_preview(
                                        video, work,
                                        dict(enabled=volume > 0, track=track, volume=volume),
                                        start=start, seconds=seconds, audio_mode=voice)
                                    source_audio = (built.get("mix") if volume > 0 else built.get("voice")) or built.get("voice")
                                    if not source_audio:
                                        raise ValueError("混音试听生成失败。")
                                    shutil.move(str(source_audio), str(out))
                                finally:
                                    shutil.rmtree(work, ignore_errors=True)
                    self.send_file(out, download=False)
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/(edit-draft|plans|candidates)", path):
                    job = manager.snapshot(match[1])
                    if match[2] == "candidates":
                        result = job.get("result") or {}
                        items = result.get("candidates") or []
                        impacts = result.get("candidate_impact") or []
                        content_path = Path(result.get("content_candidates") or "")
                        if not items and content_path.is_file() and content_path.resolve().is_relative_to(root):
                            from .candidates import from_content_report, impact
                            from .editor import SegmentPlan
                            plans = [SegmentPlan(**p) for p in result.get("plan", {}).get("segments", [])]
                            duration = (result.get("input_media") or {}).get("duration", 0)
                            items = from_content_report(json.loads(content_path.read_text(encoding="utf8")), plans, duration)
                            impacts = impact(items, plans or None, duration)
                        self.json(dict(candidates=items,
                                       impact=impacts,
                                       expected_duration=result.get("expected_duration"),
                                       source_preview=result.get("source_preview")))
                    elif match[2] == "plans":
                        self.json({"plans": manager.drafts.list_plans(match[1])})
                    else:
                        self.json({"draft": manager.drafts.read(match[1])})
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})", path):
                    self.json(manager.snapshot(match[1]))
                elif match := re.fullmatch(r"/files/([a-f0-9]{32})/(video|clean_source|waveform|source_video|srt|speakers|checks|log|subtitles|layout_report|subtitle_report|effect_report|highlights|text_review|fit_report|card_review|transcript|mapped_transcript|display_transcript|display_edits|reference_text|reference_alignment|term_suggestions|content_candidates|speech_protections|speaker_report)", path):
                    job = manager.snapshot(match[1])
                    result = job.get("result", {})
                    kind = match[2]
                    if kind == "log":
                        directory = job.get("task_dir") or result.get("task_dir")
                        file = Path(directory) / "error.log" if directory else None
                    elif kind == "waveform" and job["status"] == "completed":
                        from .waveform import peaks
                        self.json(peaks(Path(result["video"]), root))
                        return
                    elif kind == "source_video":
                        source = (result.get("input_media") or {}).get("path") or (job.get("options") or {}).get("video")
                        file = Path(source) if source else None
                    else:
                        file = Path(result[kind]) if job["status"] == "completed" and result.get(kind) else None
                    if not file or not file.is_file() or not file.resolve().is_relative_to(root):
                        raise KeyError("该结果尚不可用。")
                    self.send_file(file, download=kind not in {"video", "source_video", "clean_source"})
                else:
                    raise KeyError("找不到该页面。")
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                self.handle_error(exc)

        def do_POST(self):
            try:
                self.authorize()
                self.connection.settimeout(120)
                path = urlsplit(self.path).path
                length = int(self.headers.get("Content-Length", "-1"))
                if length < 0:
                    raise ValueError("请求缺少文件长度。")
                if path == "/api/import":
                    if length <= 0 or length > MAX_UPLOAD:
                        raise ValueError("请选择非空视频，当前单文件上限为 2 GB。")
                    name = unquote(self.headers.get("X-Filename", "video.mp4"))
                    suffix = Path(name).suffix.lower()
                    if suffix not in {".mp4", ".mov"}:
                        raise ValueError("当前网页先支持 MP4 和 MOV。")
                    import_id = uuid.uuid4().hex
                    directory = imports / import_id
                    directory.mkdir()
                    target = directory / ("source" + suffix)
                    try:
                        with target.open("wb") as stream:
                            remaining = length
                            while remaining:
                                chunk = self.rfile.read(min(1024 * 1024, remaining))
                                if not chunk:
                                    raise ValueError("视频传入中断，请重新选择。")
                                stream.write(chunk)
                                remaining -= len(chunk)
                        media = inspect_media(target)
                        data = dict(import_id=import_id, name=Path(name).name, media=media)
                        write_json(directory / "media.json", data)
                        self.json(data, 201)
                    except Exception:
                        target.unlink(missing_ok=True)
                        raise
                elif path == "/api/reference":
                    if length <= 0 or length > MAX_REFERENCE_BYTES:
                        raise ValueError("请选择 20 MB 以内的非空参考文稿。")
                    name = sanitize_reference_name(
                        unquote(self.headers.get("X-Filename", "参考文稿.txt")))
                    payload = self.rfile.read(length)
                    loaded = load_reference_bytes(payload, name)
                    reference_id = uuid.uuid4().hex
                    directory = imports / reference_id
                    directory.mkdir()
                    try:
                        (directory / "reference.txt").write_text(
                            loaded["text"], encoding="utf-8")
                        meta = dict(
                            reference_id=reference_id, name=loaded["name"],
                            chars=loaded["chars"], digest=loaded["digest"],
                            bytes=length, format=loaded.get("format", ""),
                        )
                        write_json(directory / "reference.json", meta)
                        self.json(meta, 201)
                    except Exception:
                        shutil.rmtree(directory, ignore_errors=True)
                        raise
                elif path == "/api/advanced/settings":
                    if length > 16384:
                        raise ValueError("配置过长。")
                    from .advanced import configure
                    self.json(configure(json.loads(self.rfile.read(length))))
                elif path == "/api/queue" or (match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/cancel", path)):
                    if length > 1024:
                        raise ValueError("请求过大。")
                    data = json.loads(self.rfile.read(length))
                    if path == "/api/queue":
                        manager.pause_queue(data.get("paused"))
                    else:
                        manager.cancel_running(match[1])
                    self.json(dict(paused=manager.paused))
                elif path == "/api/storage/cleanup":
                    if length > 65536:
                        raise ValueError("请求过长。")
                    self.rfile.read(length)
                    self.json(manager.cleanup_storage())
                elif path == "/api/fonts/import":
                    if length > 65536:
                        raise ValueError("请求过长。")
                    data = json.loads(self.rfile.read(length) or b"{}")
                    from .fonts import import_font_archive, find_archive
                    archive = data.get("path") or None
                    if archive is not None:
                        archive_path = Path(str(archive)).expanduser().resolve()
                        if not archive_path.is_file() or archive_path.suffix.lower() != ".zip":
                            raise ValueError("请选择本机的字体 ZIP 文件。")
                        archive = str(archive_path)
                    elif find_archive() is None:
                        raise ValueError("未找到字体素材包 ZIP，请通过命令行或 VIDEOCUT_FONT_ARCHIVE 指定。")
                    self.json(import_font_archive(archive, force=bool(data.get("force"))))
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/(correct|draft)", path):
                    if length > 1024:
                        raise ValueError("请求过大。")
                    self.rfile.read(length)
                    job = manager.snapshot(match[1])
                    if job["status"] != "completed":
                        raise ValueError("请先完成出片。")
                    from .review_tools import export_draft, corrections
                    result = job["result"]
                    if match[2] == "draft":
                        self.json(export_draft(result, root))
                    else:
                        rows = json.loads(Path(result["subtitles"]).read_text(encoding="utf8"))
                        self.json(dict(suggestions=corrections(rows)))
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/cut-suggestions", path):
                    if length > 1024:
                        raise ValueError("请求过大。")
                    payload = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(payload, dict):
                        raise ValueError("请求必须是一个对象。")
                    job = manager.snapshot(match[1])
                    if job["status"] != "completed":
                        raise ValueError("请先完成出片。")
                    from .clip_review import suggestions
                    self.json(suggestions(job["result"], refresh=payload.get("refresh") is True))
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/edit-draft", path):
                    manager.snapshot(match[1])
                    if length > 1048576:
                        raise ValueError("草稿过大。")
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError("草稿必须是一个对象。")
                    base_version = payload.pop("base_version", None)
                    result_task = payload.pop("result_task", None)
                    # 保存失败必须如实报错，不能让界面显示“已保存”。
                    self.json(manager.drafts.save(match[1], payload, base_version=base_version,
                                                 result_task=result_task))
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/plans", path):
                    manager.snapshot(match[1])
                    if length > 262144:
                        raise ValueError("方案过大。")
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError("方案必须是一个对象。")
                    self.json(manager.drafts.save_plan(
                        match[1], label=payload.get("label", ""),
                        decisions=payload.get("decisions") or [],
                        options=payload.get("options") or {}, snapshot=payload.get("snapshot")))
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/plans/(\d+)/restore", path):
                    manager.snapshot(match[1])
                    payload = json.loads(self.rfile.read(length) or b"{}")
                    plan = manager.drafts.read_plan(match[1], int(match[2]))
                    draft = manager.drafts.read(match[1]) or {}
                    restored_payload = dict(
                        options=plan.get("options") or draft.get("options") or {},
                        text=draft.get("text") or [], cues=draft.get("cues"),
                        decisions=plan["decisions"], base_task=draft.get("base_task"))
                    restored_payload.update(plan.get("snapshot") or {})
                    restored = manager.drafts.save(match[1], restored_payload, base_version=payload.get("base_version", draft.get("version", 0)))
                    self.json({"plan": plan, "draft": restored})
                elif path == "/api/shutdown":
                    if length > 65536:
                        raise ValueError("请求过长。")
                    self.rfile.read(length)
                    manager.begin_shutdown()
                    self.json({"message": "工具已退出。"})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                elif path == "/api/jobs":
                    if length > 262144:
                        raise ValueError("启动参数过长。")
                    data = json.loads(self.rfile.read(length))
                    import_id = data.get("import_id", "")
                    if not re.fullmatch(r"[a-f0-9]{32}", import_id):
                        raise ValueError("请先选择视频。")
                    metadata = json.loads((imports / import_id / "media.json").read_text(encoding="utf-8"))
                    trim = data.get("trim_silence", False)
                    if type(trim) is not bool:
                        raise ValueError("自动删停顿的选项无效。")
                    mode = data.get('mode', 'quick')
                    music = data.get("music", False)
                    speakers = data.get("speakers", False)
                    chapters = data.get("chapters", "")
                    if (type(music) is not bool or type(speakers) is not bool or
                            not isinstance(chapters, str) or len(chapters)>4096):
                        raise ValueError("音轨或章节设置无效。")
                    enqueue = data.get("enqueue", False)
                    punctuation = data.get("punctuation", False)
                    from .speech_tools import available
                    model = data.get("asr", "sensevoice" if available()["lite"] else "paraformer-zh")
                    if (type(enqueue) is not bool or type(punctuation) is not bool
                            or model not in ("paraformer-zh", "sensevoice")):
                        raise ValueError("无效的识别或排队设置。")
                    if model == "sensevoice":
                        if not available()["sensevoice"]:
                            raise ValueError("未安装 SenseVoice。")
                    auto = data.get('auto_apply', False)
                    review = data.get('review_task')
                    ids = data.get('selected_ids', [])
                    target_orientation = data.get('target_orientation') or None
                    fit_mode = data.get('fit_mode', 'off')
                    hotword = data.get('hotword', '')
                    custom = validate_style(data.get("subtitle_style"))
                    scale = data.get("subtitle_scale", 100)
                    bottom = data.get("subtitle_bottom")
                    if type(scale) is not int or not 75 <= scale <= 125 or (
                            bottom is not None and (type(bottom) is not int or not 8 <= bottom <= 35)):
                        raise ValueError("字幕大小或底边距超出范围。")
                    font = normalize_font_name(data.get('font', ''))
                    preset = data.get('preset') or None
                    local_review = data.get('local_review', False)
                    hide_fillers = data.get('hide_fillers', False)
                    line_mode = data.get('line_mode', 'double')
                    hidden_filler_ids = data.get('hidden_filler_ids', [])
                    visible_filler_ids = data.get('visible_filler_ids', [])
                    if (type(hide_fillers) is not bool or line_mode not in ('double', 'single') or
                            not isinstance(hidden_filler_ids, list) or
                            not isinstance(visible_filler_ids, list) or
                            any(type(item) is not int for item in (*hidden_filler_ids, *visible_filler_ids))):
                        raise ValueError('字幕隐藏语气词或行模式设置无效。')
                    audio_mode = data.get('audio_mode')
                    if audio_mode not in (None, 'normalize', 'denoise', 'original'):
                        raise ValueError('无效的音频处理模式。')
                    reburn_task = data.get('reburn_task')
                    rebuild_plan = data.get('rebuild_plan', False)
                    if type(rebuild_plan) is not bool or (rebuild_plan and not reburn_task):
                        raise ValueError('重建方案必须指定原任务。')
                    edited_subtitles = data.get('edited_subtitles')
                    if mode not in ('quick', 'advanced') or type(auto) is not bool or type(local_review) is not bool or not isinstance(ids, list) or any(type(i) is not int for i in ids):
                        raise ValueError('无效的剪辑选项。')
                    if target_orientation not in (None, 'portrait', 'landscape') or fit_mode not in ('off', 'auto', 'crop', 'pad', 'blurpad', 'multi'):
                        raise ValueError('无效的画幅缩放/裁切选项。')
                    if fit_mode != 'off' and not target_orientation:
                        raise ValueError('开启缩放/裁切时请指定目标画幅。')
                    if not isinstance(hotword, str) or len(hotword) > 1000:
                        raise ValueError('识别热词必须是 1000 字以内的文本。')
                    reference_id = data.get('reference_id', '')
                    reference_file = reference_name = reference_digest = reference_format = ''
                    if not isinstance(reference_id, str):
                        raise ValueError('参考文稿参数无效。')
                    if reference_id:
                        if not re.fullmatch(r"[a-f0-9]{32}", reference_id):
                            raise ValueError('参考文稿标识无效，请重新上传。')
                        ref_dir = imports / reference_id
                        meta_path = ref_dir / 'reference.json'
                        text_path = ref_dir / 'reference.txt'
                        if not meta_path.is_file() or not text_path.is_file():
                            raise ValueError('参考文稿已失效，请重新上传。')
                        reference_meta = json.loads(meta_path.read_text(encoding='utf-8'))
                        reference_file = str(text_path)
                        reference_name = reference_meta.get('name') or '参考文稿.txt'
                        reference_digest = reference_meta.get('digest') or ''
                        reference_format = reference_meta.get('format') or 'text'
                    if preset is not None and (not isinstance(preset, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", preset)):
                        raise ValueError('无效的字幕预设名称。')
                    if reburn_task is not None or edited_subtitles is not None:
                        if not isinstance(reburn_task, str) or not re.fullmatch(r"[a-f0-9]{32}", reburn_task):
                            raise ValueError('重新烧录来源任务无效。')
                        if not isinstance(edited_subtitles, list) or (not edited_subtitles and data.get("allow_empty_subtitles") is not True):
                            raise ValueError('修改后的字幕列表不能为空。')
                        edited_subtitles = tuple(edited_subtitles)
                    if mode == 'quick' and auto:
                        raise ValueError('快剪不支持自动应用精简，请先审阅后勾选。')
                    duration = metadata["media"]["duration"]
                    if reburn_task:
                        prior = manager.snapshot(reburn_task)
                        if prior["status"] != "completed" or Path(prior["options"]["video"]).resolve() != Path(metadata["media"]["path"]).resolve():
                            raise ValueError("剪辑来源与当前视频不一致。")
                        if not rebuild_plan:
                            duration = prior["result"]["output_media"]["duration"]

                    def rows(name, limit=200):
                        value = data.get(name, [])
                        if not isinstance(value, list) or len(value) > limit:
                            raise ValueError(f"{name} 必须是长度不超过 {limit} 的列表。")
                        return value

                    manual_cuts = rows("manual_cuts")
                    for number, row in enumerate(manual_cuts, 1):
                        if not isinstance(row, dict):
                            raise ValueError(f"第 {number} 段手动剪段无效。")
                        try:
                            start, end = float(row["start"]), float(row["end"])
                        except (KeyError, TypeError, ValueError):
                            raise ValueError(f"第 {number} 段手动剪段缺少起止时间。") from None
                        if not 0 <= start < end <= duration + 0.05:
                            raise ValueError(f"第 {number} 段手动剪段超出原片范围。")
                    speed = data.get("speed", 1)
                    if speed not in (0.5, 1, 1.5, 2):
                        raise ValueError("变速倍率只能是 0.5、1、1.5 或 2。")
                    speed_ranges = rows("speed_ranges")
                    for row in speed_ranges:
                        if not isinstance(row, dict) or row.get("speed") not in (0.5, 1, 1.5, 2):
                            raise ValueError("变速选区无效。")
                    transitions = rows("transitions")
                    for row in transitions:
                        if not isinstance(row, dict) or row.get("kind", "hard") not in ("hard", "xfade"):
                            raise ValueError("转场类型无效。")
                        ms = row.get("duration_ms", 200)
                        if row.get("kind", "hard") == "xfade" and (type(ms) is not int or not 120 <= ms <= 250):
                            raise ValueError("交叉淡化时长应在 120 至 250 毫秒之间。")
                    silence_ids = data.get("silence_ids", [])
                    if not isinstance(silence_ids, list) or any(not isinstance(i, str) for i in silence_ids):
                        raise ValueError("停顿候选标识无效。")
                    if silence_ids and not trim:
                        raise ValueError("请先开启无人声审阅，再选择要剪掉的停顿。")
                    allow_empty = data.get("allow_empty_subtitles", False)
                    if type(allow_empty) is not bool:
                        raise ValueError("允许空字幕必须是开启或关闭。")
                    from .studio import TRACK_IDS
                    music_track = data.get("music_track")
                    music_volume = data.get("music_volume")
                    if (music_track is not None or music_volume is not None) and not music:
                        raise ValueError("未开启配乐时不能设置曲目或音量。")
                    if music_track is not None and music_track not in (*TRACK_IDS, "deep"):
                        raise ValueError("配乐曲目不存在。")
                    if music_volume is not None and (
                            type(music_volume) not in (int, float) or not 0 <= music_volume <= 1):
                        raise ValueError("配乐音量应在 0 到 1 之间。")
                    from .candidates import CANDIDATE_TYPES, DECISIONS
                    candidates = rows("candidates", 500)
                    for row in candidates:
                        if not isinstance(row, dict) or (row.get("type") or row.get("kind")) not in CANDIDATE_TYPES:
                            raise ValueError("候选类型无效。")
                    decisions = rows("decisions", 500)
                    for row in decisions:
                        if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                                or row.get("decision") not in DECISIONS):
                            raise ValueError("候选决定无效。")
                    base_task = data.get("base_task")
                    if base_task is not None and not re.fullmatch(r"[a-f0-9]{32}", str(base_task)):
                        raise ValueError("关联的原任务标识无效。")
                    if mode == 'advanced' and local_review:
                        raise ValueError('本地口误审阅仅用于快剪模式。')
                    if mode == 'advanced' and not review and not reburn_task:
                        from .advanced import public_settings
                        if not public_settings()['configured']:
                            raise ValueError('请先测试并保存 API 设置。')
                    options = GenerateOptions(video=metadata["media"]["path"],
                                              output_dir=str(root / "results"), trim_silence=trim, mode=mode, auto_apply=auto,
                                              review_task=review, selected_ids=tuple(ids),
                                              target_orientation=target_orientation, fit_mode=fit_mode,
                                              hotword=hotword, font=font, reburn_task=reburn_task, rebuild_plan=rebuild_plan, audio_mode=audio_mode,
                                              reference_file=reference_file,
                                              reference_name=reference_name,
                                              reference_id=reference_id,
                                              reference_format=reference_format,
                                              edited_subtitles=edited_subtitles,
                                              music=music, speakers=speakers, chapters=chapters,
                                              model_name=model, punctuation=punctuation,
                                              subtitle_style=custom, subtitle_scale=scale, subtitle_bottom=bottom,
                                              preset=preset, local_review=local_review,
                                              manual_cuts=tuple(manual_cuts), speed=speed,
                                              speed_ranges=tuple(speed_ranges),
                                              transitions=tuple(transitions),
                                              silence_ids=tuple(silence_ids),
                                              music_track=music_track, music_volume=music_volume,
                                              allow_empty_subtitles=allow_empty,
                                              candidates=tuple(candidates), decisions=tuple(decisions),
                                              base_task=base_task, hide_fillers=hide_fillers, line_mode=line_mode,
                                              hidden_filler_ids=tuple(hidden_filler_ids), visible_filler_ids=tuple(visible_filler_ids))
                    extra_key = f":{speed}:{speed_ranges}:{transitions}:{silence_ids}:{music_track}:{music_volume}:{allow_empty}:{candidates}:{decisions}:{base_task}:{hide_fillers}:{line_mode}:{hidden_filler_ids}:{visible_filler_ids}"
                    req_ref = f":{reference_digest}" if reference_id else ""
                    req_suffix = (f":{uuid.uuid4().hex}" if reburn_task
                                  else f":{hotword}:{preset}:{local_review}:{audio_mode}:{scale}:{bottom}:{manual_cuts}{extra_key}:{sorted(custom.items())}")
                    self.json(manager.start(options, enqueue=enqueue, request_key=f"{import_id}:{music}:{speakers}:{chapters}:{model}:{punctuation}:{trim}:{mode}:{auto}:{review}:{ids}:{target_orientation}:{fit_mode}:{font}{req_suffix}{req_ref}"), 202)
                else:
                    raise KeyError("找不到该接口。")
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                self.close_connection = True
                self.handle_error(exc)

        def do_DELETE(self):
            try:
                self.authorize()
                path = urlsplit(self.path).path
                if match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})/edit-draft", path):
                    self.json({"cleared": True, "freed_bytes": manager.drafts.clear(match[1])})
                elif match := re.fullmatch(r"/api/jobs/([a-f0-9]{32})", path):
                    self.json(manager.delete_job(match[1]))
                else:
                    raise KeyError("找不到该接口。")
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                self.close_connection = True
                self.handle_error(exc)

        def handle_error(self, exc):
            status = 403 if isinstance(exc, PermissionError) else 409 if isinstance(exc, BusyError) else 404 if isinstance(exc, (KeyError, FileNotFoundError)) else 400
            self.json({"error": str(exc)}, status)

        def send_file(self, path, download=False):
            size = path.stat().st_size
            start, end, status = 0, size - 1, 200
            range_header = self.headers.get("Range")
            if range_header:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
                if not match or (not match[1] and not match[2]):
                    self.send_bytes(b"", 416)
                    return
                if match[1]:
                    start = int(match[1])
                    end = min(int(match[2]), size - 1) if match[2] else size - 1
                else:
                    start = max(0, size - int(match[2]))
                if start >= size or start > end:
                    self.send_bytes(b"", 416)
                    return
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
            self.end_headers()
            with path.open("rb") as stream:
                stream.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = stream.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.manager, server.session_token = manager, token
    server.daemon_threads = True
    return server


def serve(port=8765, open_browser=True, workspace=".videocut-work", adapters_spec=None):
    # Avoid two servers changing the same job/cache workspace.
    from .workspace_lock import workspace_lock
    with workspace_lock(workspace):
        server = create_server(workspace, port, adapters_spec=adapters_spec)
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"本机口播工具：{url}\n首次加载模型可能较慢。按 Ctrl+C 停止服务。", flush=True)
        if open_browser:
            threading.Timer(0.5, lambda: webbrowser.open(url)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            server.manager.close()
