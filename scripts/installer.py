"""Compile a per-user installer, uninstall only files included in this release."""
from pathlib import Path
import subprocess
import sys
import tempfile

compiler, source, output = [Path(p).resolve() for p in sys.argv[1:]]
if output.exists() or not (source/"build_manifest.json").is_file():
    raise ValueError("Choose an empty output and a verified package")
with tempfile.TemporaryDirectory() as tmp:
    paths = [p.relative_to(source) for p in source.rglob("*")
             if not {"__pycache__", ".videocut-work"}.intersection(p.parts)]
    uninstall = Path(tmp)/"files.nsh"
    with uninstall.open("w", encoding="utf-8-sig") as script:
        for path in sorted(paths, key=lambda p:-len(p.parts)):
            op = "Delete" if (source/path).is_file() else "RMDir"
            print(f'{op} "$INSTDIR\\{str(path).replace("$","$$")}"', file=script)
    subprocess.run([compiler, "/V2", "/INPUTCHARSET", "UTF8", f"/DSOURCE={source}",
                    f"/DOUTPUT={output}", f"/DFILELIST={uninstall}", Path(__file__).with_name("studio.nsi")],
                   check=True)
