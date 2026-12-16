"""Compile a per-user installer, uninstall only files included in this release."""
import argparse
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("compiler", type=Path)
parser.add_argument("source", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--name", default="拾言剪辑（轻量版）")
parser.add_argument("--app-id", default="ShiyanCutLite")
args = parser.parse_args()

compiler, source, output = args.compiler.resolve(), args.source.resolve(), args.output.resolve()
if output.exists() or not (source / "build_manifest.json").is_file():
    raise ValueError("Choose an empty output and a verified package")
with tempfile.TemporaryDirectory() as tmp:
    paths = [p.relative_to(source) for p in source.rglob("*")
             if not {"__pycache__", ".videocut-work"}.intersection(p.parts)]
    uninstall = Path(tmp) / "files.nsh"
    with uninstall.open("w", encoding="utf-8-sig") as script:
        for path in sorted(paths, key=lambda p: -len(p.parts)):
            op = "Delete" if (source / path).is_file() else "RMDir"
            print(f'{op} "$INSTDIR\\{str(path).replace("$","$$")}"', file=script)
    subprocess.run([
        str(compiler), "/V2", "/INPUTCHARSET", "UTF8",
        f"/DSOURCE={source}", f"/DOUTPUT={output}", f"/DFILELIST={uninstall}",
        f"/DAPPNAME={args.name}", f"/DAPPID={args.app_id}",
        str(Path(__file__).with_name("studio.nsi")),
    ], check=True)
