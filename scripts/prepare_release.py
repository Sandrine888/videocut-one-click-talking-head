"""Stage clean application sources on a previously verified Windows runtime.

Only runtime, models, bin and licenses are reused. User jobs, settings, videos,
glossaries and caches are never copied from the base application's root.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--version', type=int, required=True)
    p.add_argument('--lite', action='store_true')
    p.add_argument('--hardlink-assets', action='store_true',
                   help='Same-volume local staging only; do not modify linked vendor assets')
    args = p.parse_args()
    base, out = args.base.resolve(), args.output.resolve()
    if out.exists():
        p.error('Choose a new output directory')
    for name in ('runtime/python.exe', 'bin/ffmpeg.exe', 'models/sensevoice'):
        if not (base / name).exists():
            p.error(f'Missing verified runtime asset: {name}')
    if not args.lite and not (base / 'models/paraformer-zh').is_dir():
        p.error('Full release requires the local Paraformer model')
    out.mkdir(parents=True)

    def ignore(folder, names):
        return [n for n in names if n in {'__pycache__', '.git', '.pytest_cache', '.videocut-work'}
                or n.endswith(('.pyc', '.log'))]

    asset_copy = os.link if args.hardlink_assets else shutil.copy2
    for name in ('runtime', 'models', 'bin', 'licenses'):
        shutil.copytree(base / name, out / name, copy_function=asset_copy, ignore=ignore)
    shutil.copytree(ROOT / 'videocut', out / 'videocut', ignore=ignore)
    for name in ('launch_web.pyw', 'pyproject.toml'):
        shutil.copy2(ROOT / name, out / name)
    shutil.copy2(ROOT / 'scripts/portable_smoke.py', out / 'portable_smoke.py')
    for name in ('Start.bat', '打开快剪.bat'):
        shutil.copy2(base / name, out / name)
    shutil.copy2(ROOT / 'docs/批量快剪使用说明.md', out / '使用说明.md')
    shutil.copy2(ROOT / 'docs/人工核验清单_按责任人_2026-12-20.md', out / '人工核验清单_按责任人.md')
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    hashes = {str(f.relative_to(out)).replace('\\', '/'): hashlib.sha256(f.read_bytes()).hexdigest()
              for f in (out / 'videocut').rglob('*') if f.is_file()}
    manifest = dict(version=args.version, lite=args.lite, base_revision=revision,
                    built_at=datetime.now(timezone.utc).isoformat(), hashes=hashes,
                    manual_review='not_tested', runtime_base=str(base.name),
                    source_worktree_changes=subprocess.check_output(
                        ['git', 'status', '--porcelain'], cwd=ROOT, text=True))
    (out / 'build_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'STAGED {out} revision={revision} files={len(hashes)}', flush=True)


if __name__ == '__main__':
    main()
