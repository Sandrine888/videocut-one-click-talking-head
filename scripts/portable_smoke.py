"""Exercise a delivered portable folder with isolated Python, cold ASR and HTTP.

Run with runtime/python.exe -I path/to/portable_smoke.py --app-root ...
Only loopback connections are allowed. Advanced service uses a local fixture;
no real credentials, paid API calls or ASR cache are used for the first job.
"""

import argparse
import http.cookiejar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, build_opener, HTTPCookieProcessor
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-root", type=Path, required=True)
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root, output = args.app_root.resolve(), args.output.resolve()
    if output.exists():
        parser.error("Choose a fresh output directory for uncached recognition")
    output.mkdir(parents=True)
    sys.path.insert(0, str(root))
    from videocut import advanced, web
    from videocut.runtime import prepare_runtime
    prepare_runtime()
    external, requests = [], []
    original_connect = socket.socket.connect

    def local_connect(sock, address):
        if address[0] not in {"127.0.0.1", "::1", "localhost"}:
            external.append(str(address))
            raise AssertionError("External connection blocked during offline acceptance")
        return original_connect(sock, address)

    state = {"fail": False}

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = data["messages"][0]["content"]
            requests.append(prompt)
            content = "OK"
            if "\n" in prompt:
                groups = json.loads(prompt.split("\n")[-1])
                text = groups[0]["text"]
                content = json.dumps([dict(id=groups[0]["id"], quote=text[:2],
                                           occurrence=1, kind="冗余", reason="本机接口测试删减")], ensure_ascii=False)
            status = 429 if state["fail"] else 200
            body = json.dumps({"error": {"message": "Quota"}} if state["fail"] else {
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]
            }).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    report = dict(app_root=str(root), python=sys.executable, runs=[],
                  external_connections=external, advanced_provider="loopback fixture, not a paid service",
                  manual_review="not_tested")
    with patch.object(socket.socket, "connect", local_connect), patch.object(
            advanced, "settings_path", lambda: output / "fixture_settings.json"):
        provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=provider.serve_forever, daemon=True).start()
        server = web.create_server(output / "workspace", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))

        def call(path, data=None):
            body = None if data is None else json.dumps(data).encode()
            return json.loads(client.open(Request(url + path, data=body,
                              headers={"Content-Type": "application/json"}), timeout=30).read())

        def job(options, failed=False):
            started = time.monotonic()
            current = call("/api/jobs", options)
            while time.monotonic() - started < 600:
                current = call("/api/jobs/" + current["task_id"])
                if current["status"] in {"completed", "failed"}:
                    break
                time.sleep(.25)
            assert current["status"] == ("failed" if failed else "completed"), current
            if not failed:
                result = current["result"]
                checks = call("/files/" + current["task_id"] + "/checks")
                assert all(result["integration"].values()) and result["completion_level"] == "integrated"
                assert checks["owner"].startswith("E 自检")
                assert next(c for c in checks["checks"] if c["category"] == "输出完整")["status"] == "passed"
                assert result["quality_status"] == "partial"
                report["runs"].append(dict(task_id=current["task_id"], mode=result["mode"],
                    action=result["action"], cache_hit=result["cache_hit"], quality=result["quality_status"],
                    elapsed=time.monotonic() - started, video=result["video"], applied_ids=result["applied_ids"]))
            return current

        try:
            page = client.open(url + "/", timeout=30).read().decode("utf-8")
            assert "已接入字幕、基础动效和自动自检" in page
            health = call("/api/health")
            assert health["ready"], health
            report["health"] = health
            imported = json.loads(client.open(Request(url + "/api/import", data=args.video.read_bytes(),
                headers={"X-Filename": quote("冷启动 口播.mp4")}), timeout=30).read())
            options = dict(import_id=imported["import_id"], mode="quick")
            first = job(options)
            assert not first["result"]["cache_hit"] and first["result"]["deletions"] == []
            print("PASS: isolated portable HTTP cold ASR, encode and E report", flush=True)
            base = "/files/" + first["task_id"]
            with client.open(Request(url + base + "/video", headers={"Range": "bytes=0-1023"}), timeout=30) as response:
                assert response.status == 206 and len(response.read()) == 1024
            assert client.open(url + base + "/srt", timeout=30).read()
            trimmed = job(dict(options, trim_silence=True))
            assert trimmed["result"]["cache_hit"]
            configured = call("/api/advanced/settings", dict(provider="compatible", model="fixture",
                key="portable-test-only", base_url=f"http://127.0.0.1:{provider.server_port}/v1"))
            assert configured["configured"]
            assert "portable-test-only" not in (output / "fixture_settings.json").read_text(encoding="utf-8")
            review = job(dict(options, mode="advanced"))
            assert review["result"]["suggestions"] and not review["result"]["deletions"]
            selected = review["result"]["suggestions"][0]["id"]
            before = len(requests)
            applied = job(dict(options, mode="advanced", review_task=review["task_id"], selected_ids=[selected]))
            assert applied["result"]["applied_ids"] == [selected] and len(requests) == before
            automatic = job(dict(options, mode="advanced", auto_apply=True))
            assert automatic["result"]["applied_ids"]
            state["fail"] = True
            failure = job(dict(options, mode="advanced"), failed=True)
            assert "额度" in failure["message"]
            recovered = job(options)
            assert recovered["result"]["cache_hit"]
            report["http"] = dict(range_video=True, srt_download=True, checks_download=True,
                advanced_settings=True, selected_apply=True, automatic_apply=True, fallback=True)
            print("PASS: review, selected apply, automatic apply, failure and quick fallback", flush=True)
        finally:
            server.shutdown()
            server.server_close()
            server.manager.close()
            thread.join(3)
            provider.shutdown()
            provider.server_close()
        assert not external, external
        (output / "portable_smoke.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
