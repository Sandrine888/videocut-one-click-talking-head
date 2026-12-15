"""Run on each test computer, then merge JSONL files using --combine."""
import argparse
import json
import math
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def summary(rows):
    times = sorted(row["elapsed"] for row in rows if row["ok"])
    return dict(runs=len(rows), success=len(times), machines=len({r["machine"] for r in rows}),
                success_rate=round(len(times)/len(rows), 4) if rows else None,
                cached=sum(bool(r.get("cached")) for r in rows),
                p90_seconds=times[math.ceil(len(times)*.9)-1] if times else None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--machine", default="local")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--combine", action="store_true")
    parser.add_argument("--model", default="paraformer-zh")
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False, parents=True)
    rows = []
    if args.combine:
        for path in args.inputs:
            rows.extend(json.loads(line) for line in path.read_text(encoding="utf8").splitlines())
    else:
        from videocut.pipeline import GenerateOptions, generate
        from videocut.media import run_process, tool
        for i in range(args.repeat):
            for path in args.inputs:
                row = dict(machine=args.machine, source=path.name, ok=False)
                start = time.monotonic()
                try:
                    result = generate(GenerateOptions(str(path), str(args.output/"results"), model_name=args.model))
                    run_process([tool("ffmpeg"), "-xerror", "-v", "error", "-i", result["video"], "-f", "null", "-"])
                    row.update(ok=True, duration=result["input_media"]["duration"], cached=result["cache_hit"],
                               quality=result["quality_status"], task=result["task_id"])
                except Exception as exc:
                    row.update(error=str(exc))
                row["elapsed"] = round(time.monotonic()-start, 3)
                rows.append(row)
                with (args.output/"runs.jsonl").open("a", encoding="utf8") as log:
                    print(json.dumps(row, ensure_ascii=False), file=log)
    report = dict(total=summary(rows), by_source={name:summary([r for r in rows if r["source"] == name])
                                                for name in sorted({r["source"] for r in rows})})
    (args.output/"summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
    print(report)


if __name__ == "__main__":
    main()
