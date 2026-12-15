"""Optional staged updates. No service is contacted without publisher configuration."""
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen


def fetch(url):
    if urlsplit(url).scheme != "https":
        raise ValueError("更新只接受 HTTPS 地址。")
    response = urlopen(url, timeout=25)
    if urlsplit(response.geturl()).scheme != "https":
        response.close()
        raise ValueError("更新地址不安全。")
    return response


def verify(envelope, public_key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    raw = base64.b64decode(envelope["payload"], validate=True)
    Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True)).verify(
        base64.b64decode(envelope["signature"], validate=True), raw)
    data = json.loads(raw)
    if type(data["version"]) is not int or type(data["lite"]) is not bool:
        raise ValueError("更新清单版本无效。")
    return data


def stage(root, work):
    config_file = root/"publisher.json"
    if not config_file.is_file():
        return
    cfg = json.loads(config_file.read_text(encoding="utf8"))
    current = json.loads((root/"build_manifest.json").read_text(encoding="utf8"))
    with fetch(cfg["feed"]) as feed:
        data = verify(json.loads(feed.read(65536)), cfg["public_key"])
    if data["version"] <= current["version"] or data["lite"] != current["lite"]:
        return
    directory = work/"updates"
    directory.mkdir(exist_ok=True)
    installer = directory / f"VideoCut-{data['version']}.exe"
    digest = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        part = Path(tmp)/"download"
        with fetch(data["url"]) as response, part.open("wb") as f:
            while chunk := response.read(1024*1024):
                if f.tell()+len(chunk) > 3*1024**3:
                    raise ValueError("更新文件过大。")
                digest.update(chunk)
                f.write(chunk)
        if digest.hexdigest() != data["sha256"]:
            raise ValueError("更新文件校验失败。")
        os.replace(part, installer)
    return installer


def check(root, work):
    if not (root/"publisher.json").is_file():
        return
    try:
        ready = stage(root, work)
        if ready:
            from .pipeline import write_json
            write_json(work/"update.json", dict(installer=str(ready)))
    except Exception as exc:
        print("本次更新检查未完成", type(exc).__name__)
