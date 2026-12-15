"""Populate the ignored models directory for a repeatable Studio build."""
import hashlib
from pathlib import Path
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1] / "models"
SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
VOICE = "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/"
FILES = {
    "speaker.onnx":(SHERPA+"speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
                    "e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25"),
    "sensevoice/tokens.txt":(VOICE+"tokens.txt","f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"),
    "sensevoice/model.int8.onnx":(VOICE+"model.int8.onnx","c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
    "ct-punc/model.int8.onnx":(SHERPA+"punctuation-models/sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8.tar.bz2",
                              "65a3fb9f5ad7bfb96bf69e0dc4481df97f6ee60513c1d94ce981ba6effd524b1"),
}


def main():
    for name,(url,expected) in FILES.items():
        path = ROOT/name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            raw = Path(work)/"download"
            with urlopen(url,timeout=180) as response, raw.open("wb") as target:
                while chunk := response.read(1024*1024):
                    target.write(chunk)
            if url.endswith("bz2"):
                with tarfile.open(raw) as archive:
                    member = next(m for m in archive if m.isfile() and m.name.endswith("/model.int8.onnx"))
                    data = archive.extractfile(member).read()
                raw.write_bytes(data)
            if hashlib.sha256(raw.read_bytes()).hexdigest()!=expected:
                raise ValueError(f"Model checksum mismatch: {name}")
            raw.replace(path)


if __name__=="__main__":
    main()
