"""Build an isolated test release from the preceding verified Windows runtime."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
DROP = set("""torch torchaudio torchgen torch_complex functorch transformers tokenizers
funasr modelscope modelscope_hub llvmlite llvmlite.libs numba scipy scipy.libs sklearn
librosa jieba sympy huggingface_hub safetensors umap networkx pynndescent tensorboardX
jamo kaldiio hf_xet sentencepiece sentencepiece.libs""".split())


def build(args):
    src, out = args.base.resolve(), args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    def ignore(folder, names):
        return [n for n in names if n in ("__pycache__", "tests", "test", ".pytest_cache")
                or n.endswith((".whl", ".pyc")) or
                (Path(folder).name == "site-packages" and
                 (n in ("_pytest", "pytest", "PyInstaller", "pip") or (args.lite and n in DROP)))]
    for folder in ("runtime", "licenses", "bin"):
        shutil.copytree(src/folder, out/folder, ignore=ignore)
    for folder in ("ct-punc", "sensevoice"):
        shutil.copytree(ROOT/"models"/folder, out/"models"/folder)
    if (ROOT/"models/speaker.onnx").exists():
        shutil.copy2(ROOT/"models/speaker.onnx", out/"models")
    if not args.lite:
        shutil.copytree(src/"models/paraformer-zh", out/"models/paraformer-zh")
    target = out/"runtime/Lib/site-packages"
    for path in args.extras.iterdir():
        if path.is_dir() and path.name.startswith(("sherpa_onnx", "onnxruntime", "pypinyin")):
            shutil.copytree(path, target/path.name, ignore=ignore)
    shutil.copytree(ROOT/"videocut", out/"videocut", ignore=ignore)
    for name in ("Start.bat", "打开快剪.bat"):
        shutil.copy2(src/name, out/name)
    shutil.copy2(ROOT/"launch_web.pyw", out)
    shutil.copy2(ROOT/"scripts/portable_smoke.py", out)
    shutil.copy2(ROOT/"docs/批量快剪使用说明.md", out/"使用说明.md")
    code = """import sys
sys.path.insert(0,'.')
from videocut.runtime import prepare_runtime
prepare_runtime()
import pyJianYingDraft, cv2, pypinyin, openai, anthropic, pysubs2
from videocut.speech_tools import sensevoice, predict
from videocut.web import create_server
from videocut.media import check_tools
check_tools()
sensevoice()
print(predict('你好欢迎使用快剪'))
"""
    if not args.lite:
        code += "import funasr,torch,torchaudio\n"
    subprocess.run([out/"runtime/python.exe", "-I", "-B", "-c", code], cwd=out, check=True)
    manifest = dict(version=2026121601, lite=args.lite,
        base_revision=subprocess.check_output(["git","rev-parse","HEAD"], cwd=ROOT, text=True).strip(),
        hashes={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest()
                for folder in ("videocut","models") for p in (out/folder).rglob("*") if p.is_file()})
    (out/"build_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    print("PASS", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for option in ("base","extras","output"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--lite", action="store_true")
    build(parser.parse_args())
