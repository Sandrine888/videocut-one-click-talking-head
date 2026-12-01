"""Real media/HTTP integration run using an existing verified recognition cache.

Run with Python -m scripts.b_integration_smoke --help from the checkout root.
No ASR inference or external API requests are performed by this validation.
"""

import argparse
import http.cookiejar
import importlib.util
import json
from pathlib import Path
import shutil
import socket
import sys
import threading
import time
from unittest.mock import patch
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

from videocut import pipeline, transcribe, web
from videocut.media import run_process, tool
from videocut.output.styled import read_srt


def validate_result(result):
    def read(path):
        return json.loads(Path(path).read_text(encoding="utf-8"))

    cues = read(result["subtitles"])
    srt = read_srt(result["srt"])
    layout = read(result["layout_report"])
    assert len(cues) == len(srt) == len(layout["cues"])
    for cue, srt_cue, display in zip(cues, srt, layout["cues"]):
        assert cue["text"] == srt_cue.text == "\n".join(display["lines"])
        assert round(cue["start"] * 1000) == srt_cue.start_ms == display["start_ms"]
        assert round(cue["end"] * 1000) == srt_cue.end_ms == display["end_ms"]
    assert result["quality_status"] == "not_tested"
    assert result["integration"] == dict(A=True, C=True, D=False, E=False)
    assert result["cache_hit"]
    run_process([tool("ffmpeg"), "-v", "error", "-i", result["video"], "-f", "null", "-"])
    return dict(task_id=result["task_id"], video=result["video"],
                duration=result["output_media"]["duration"], cue_count=len(cues),
                dimensions=[result["output_media"]["width"], result["output_media"]["height"]],
                deletions=result["deletions"], warnings=result["warnings"],
                quality_status=result["quality_status"], cache_hit=result["cache_hit"],
                full_decode=True, canonical_subtitles=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True, help="Verified B recognition cache directory")
    parser.add_argument("--output", type=Path, default=Path("results/b-integration-validation"))
    parser.add_argument("--d-source", type=Path, help="Optional D effects.py; loaded only for contract probes")
    args = parser.parse_args()
    output = args.output.resolve()
    cache = output / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    for source in args.cache.glob("*.transcript.json"):
        shutil.copyfile(source, cache / source.name)

    report = dict(asr="Existing verified cache; no new recognition accuracy claim", runs=[], d=[])
    blocked = []
    connect = socket.socket.connect
    def local_connect(sock, address):
        if address[0] not in {"127.0.0.1", "::1", "localhost"}:
            blocked.append(str(address))
            raise AssertionError("Unexpected external connection")
        return connect(sock, address)

    # An accidental cache miss must fail instead of starting model downloads.
    def no_recognizer(*args, **kwargs):
        raise AssertionError("Expected existing verified recognition cache")

    with patch.object(socket.socket, "connect", local_connect), patch.object(transcribe, "transcribe_video", no_recognizer):
        video = args.video.resolve()
        for trim in (False, True):
            result = pipeline.generate(pipeline.GenerateOptions(str(video), str(output), trim_silence=trim))
            report["runs"].append(dict(case="trim" if trim else "default", **validate_result(result)))
        # Real portrait encode: isolate media/layout from ASR, reusing this speech
        # and explicitly seeding a content/config-verified cache for the rotated fixture.
        portrait = output / "portrait.mov"
        run_process([tool("ffmpeg"), "-v", "error", "-y", "-i", video,
                     "-vf", "transpose=1", "-c:v", "libx264", "-c:a", "copy", portrait])
        speech = transcribe.transcribe_with_cache(video, cache_dir=cache)
        transcribe.transcribe_with_cache(portrait, cache_dir=cache, recognizer=lambda *a, **k: speech)
        result = pipeline.generate(pipeline.GenerateOptions(str(portrait), str(output)))
        report["runs"].append(dict(case="portrait_fixture", **validate_result(result)))

        workspace = output / "http"
        server = web.create_server(workspace, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            client.open(url + "/").close()
            request = Request(url + "/api/import", data=video.read_bytes(),
                              headers={"X-Filename": quote("中文 原片.mp4")})
            imported = json.loads(client.open(request).read())
            http_cache = workspace / "results" / "cache"
            http_cache.mkdir(parents=True, exist_ok=True)
            for source in cache.glob("*.transcript.json"):
                shutil.copyfile(source, http_cache / source.name)
            request = Request(url + "/api/jobs", data=json.dumps({"import_id": imported["import_id"]}).encode())
            job = json.loads(client.open(request).read())
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                job = json.loads(client.open(url + "/api/jobs/" + job["task_id"]).read())
                if job["status"] in {"completed", "failed"}:
                    break
                time.sleep(.05)
            assert job["status"] == "completed", job
            report["runs"].append(dict(case="http", **validate_result(job["result"])))
            base = url + "/files/" + job["task_id"]
            for kind in ("subtitles", "subtitle_report", "layout_report", "checks"):
                assert isinstance(json.loads(client.open(base + "/" + kind).read()), (list, dict))
            with client.open(Request(base + "/video", headers={"Range": "bytes=0-1023"})) as response:
                assert response.status == 206 and len(response.read()) == 1024
            assert client.open(base + "/srt").read()
            report["http"] = dict(import_video=True, four_stages={event["stage"] for event in job["events"]} == {"校验", *pipeline.STAGES},
                                  range_video=True, srt_download=True, structured_reports=True)
        finally:
            server.shutdown()
            server.server_close()
            server.manager.close()
            thread.join(3)

        if args.d_source:
            from videocut import team_adapters
            from videocut.output.local import SubtitleSegment
            from videocut.subtitle_style import load_template
            spec = importlib.util.spec_from_file_location("videocut.render.effects", args.d_source.resolve())
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            for label, text in (("one_line", "检查FunASR字幕。"), ("two_lines", "第一行。\n第二行。")):
                directory = output / ("d_" + label)
                directory.mkdir(exist_ok=True)
                try:
                    asset = team_adapters.build_d_effects([SubtitleSegment(1, .2, 1.8, text)],
                        load_template(), directory, dict(width=640, height=360))
                    if label == "two_lines":
                        raise AssertionError("Expected current D multiline acceptance defect to be blocked")
                    final = directory / "final.mp4"
                    pipeline.render_video(video, asset, final)
                    run_process([tool("ffmpeg"), "-v", "error", "-i", final, "-f", "null", "-"])
                    report["d"].append(dict(case=label, status="contract_passed", quality_status="not_tested"))
                except ValueError as exc:
                    if label != "two_lines":
                        raise
                    assert not (directory / "final.mp4").exists()
                    report["d"].append(dict(case=label, status="blocked_before_encode", reason=str(exc)))
    report["external_connections"] = blocked
    assert not blocked
    pipeline.write_json(output / "smoke.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
