"""Build a self-contained Windows folder from a prepared Python environment.

No credentials, user settings, caches or videos are included. Source-backed
Python packages retain the source required by FunASR and Torch inspection.
"""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from datetime import datetime, timezone


ROOT = Path(__file__).resolve().parents[1]


def ignore_runtime(directory, names):
    return [name for name in names if name in {
        "__pycache__", "site-packages", ".git", ".pytest_cache", "test", "tests",
        "idlelib", "ensurepip",
    }]


def ignore_packages(directory, names):
    return [name for name in names if name == "__pycache__" or name.startswith("__editable__")
            or name.endswith(".pth")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output folder; never overwrites")
    parser.add_argument("--model", type=Path, required=True, help="Complete prepared paraformer directory")
    parser.add_argument("--ffmpeg-bin", type=Path, required=True, help="Matching ffmpeg.exe / ffprobe.exe folder")
    parser.add_argument("--extra-site", type=Path, action="append", default=[])
    parser.add_argument("--zip", action="store_true", help="Also create a ZIP alongside the folder")
    args = parser.parse_args()
    output, model, binaries = args.output.resolve(), args.model.resolve(), args.ffmpeg_bin.resolve()
    if output.exists():
        parser.error("Output already exists; choose a new folder")
    if output == ROOT or ROOT.is_relative_to(output):
        parser.error("Output must not contain the source checkout")
    for path in (model / "model.pt", model / "config.yaml", model / "tokens.json",
                 binaries / "ffmpeg.exe", binaries / "ffprobe.exe"):
        if not path.is_file():
            parser.error(f"Missing required asset: {path}")
    base = Path(sys.base_prefix)
    if not (base / "python.exe").is_file():
        parser.error("Build on Windows with the prepared project Python")
    output.mkdir(parents=True)
    runtime = output / "runtime"
    runtime.mkdir()
    print("Copying Python runtime and dependencies...", flush=True)
    for pattern in ("*.exe", "*.dll", "LICENSE*.txt"):
        for source in base.glob(pattern):
            shutil.copy2(source, runtime / source.name)
    for name in ("Lib", "DLLs", "tcl"):
        if (base / name).is_dir():
            shutil.copytree(base / name, runtime / name, ignore=ignore_runtime)
    sites = [Path(sysconfig.get_path("purelib")), *args.extra_site]
    target = runtime / "Lib" / "site-packages"
    for site in sites:
        shutil.copytree(site, target, dirs_exist_ok=True, ignore=ignore_packages)
    shutil.copytree(ROOT / "videocut", output / "videocut", ignore=ignore_runtime)
    bundled_fonts = False
    if (ROOT / "fonts").is_dir():
        shutil.copytree(ROOT / "fonts", output / "fonts", ignore=shutil.ignore_patterns(".git", "__pycache__"))
        bundled_fonts = True
    shutil.copy2(ROOT / "launch_web.pyw", output / "launch_web.pyw")
    shutil.copy2(ROOT / "scripts" / "portable_smoke.py", output / "portable_smoke.py")
    print("Copying media tools and local recognition model...", flush=True)
    (output / "bin").mkdir()
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        shutil.copy2(binaries / name, output / "bin" / name)
    shutil.copytree(model, output / "models" / "paraformer-zh", ignore=shutil.ignore_patterns(".git", "__pycache__"))
    licenses = output / "licenses"
    licenses.mkdir()
    for source in (ROOT / "LICENSE", binaries.parent / "LICENSE", binaries.parent / "README.txt"):
        if source.is_file():
            prefix = "project_" if source.parent == ROOT else "ffmpeg_"
            shutil.copy2(source, licenses / (prefix + source.name))
    shutil.copy2(ROOT / "docs" / "快剪试用步骤.md", output / "使用说明.md")
    # Batch contents use ASCII so non-UTF8 Windows command processors work.
    (output / "Start.bat").write_text(
        '@echo off\ncd /d "%~dp0"\nstart "" "%~dp0runtime\\pythonw.exe" -I "%~dp0launch_web.pyw"\n',
        encoding="ascii")
    shutil.copy2(output / "Start.bat", output / "打开快剪.bat")
    print("Checking isolated runtime imports and tools...", flush=True)
    code = (
        "import sys; from pathlib import Path; sys.path.insert(0, str(Path.cwd())); "
        "import torch,torchaudio,funasr,modelscope,pysubs2,openai,anthropic,cryptography,tkinter; "
        "from videocut.runtime import prepare_runtime; prepare_runtime(); "
        "from videocut.pipeline import list_presets, load_adapters; "
        "a=load_adapters(); assert a.effect_builder and a.verifier and a.local_analyzer; "
        "assert len(list_presets()) == 4; "
        "from videocut.subtitle_segmentation import merge_cues, split_cue; "
        "from videocut.media import with_bundled_fonts; with_bundled_fonts('subtitles=x.ass'); "
        "from videocut import readable, text_review; "
        "from videocut.render.effects import crop_plan, fit_video; "
        "assert crop_plan(1920, 1080, 1080, 1920, 'auto')['subject_kept']; "
        "assert crop_plan(1920, 1080, 1080, 1920, 'blurpad')['mode'] == 'blurpad'; "
        "from videocut.transcribe import resolve_model_name; "
        "assert Path(resolve_model_name('paraformer-zh')) == Path.cwd()/'models'/'paraformer-zh'; "
        "from videocut.media import check_tools; check_tools(); print('Portable runtime preflight passed')"
    )
    result = subprocess.run([str(runtime / "python.exe"), "-I", "-c", code], cwd=output,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    (output / "preflight.txt").write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"Portable preflight failed; see {output / 'preflight.txt'}")
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    changed = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    sources = {str(p.relative_to(output)).replace('\\', '/'): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in (output / "videocut").rglob("*") if p.is_file()}
    manifest = dict(built_at=datetime.now(timezone.utc).isoformat(), base_revision=revision,
                    source_worktree_changes=changed, source_sha256=sources, python=sys.version,
                    offline_model=True, bundled_media_tools=True, bundled_fonts=bundled_fonts,
                    preflight="passed", manual_review="not_tested")
    (output / "build_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.zip:
        print("Creating ZIP...", flush=True)
        archive = shutil.make_archive(str(output), "zip", output.parent, output.name)
        print(archive, flush=True)
    print(f"PASS: {output}", flush=True)


if __name__ == "__main__":
    main()
