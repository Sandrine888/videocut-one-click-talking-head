"""Quality filters for the one-click pipeline. Never modify the import or ASR audio."""
from fractions import Fraction
import json
import math
import os
import re

from .media import MediaError, run_process, tool


def rate(value):
    try:
        return float(Fraction(value))
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def video_plan(info):
    filters = []
    hdr = info.get("transfer") in {"smpte2084", "arib-std-b67"}
    if hdr:
        # Linear RGB first. Do not infer HDR from 10-bit depth alone.
        primaries = "709" if info.get("primaries") == "bt709" else "2020"
        matrix = "709" if info.get("matrix") == "bt709" else "2020_ncl"
        filters.extend([
            f"zscale=pin={primaries}:min={matrix}:t=linear:npl=100",
            "format=gbrpf32le", "zscale=p=709", "tonemap=tonemap=mobius:desat=2",
            "zscale=t=709:m=709:r=limited:dither=error_diffusion", "format=yuv420p",
        ])
    nominal, average = rate(info.get("nominal_rate")), info.get("fps", 0)
    target = None
    if average and nominal and abs(nominal - average) > 0.001:
        # An LCM in r_frame_rate (e.g. 90000) is not a usable export rate.
        choices = ["15", "20", "24000/1001", "24", "25", "30000/1001", "30",
                   "48", "50", "60000/1001", "60", "100", "120"]
        basis = nominal if average * .98 <= nominal <= min(120, average * 1.5) else average
        target = min(choices, key=lambda r: abs(rate(r) - basis))
        filters.append(f"fps=fps={target}:round=near")
    return dict(hdr_to_sdr=hdr, cfr=target, filters=filters)


def color_args(plan):
    return (["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
             "-color_range", "tv"] if plan["hdr_to_sdr"] else [])


def prepare_for_edit(source, dest, plan):
    """Preserve HDR metadata until tone mapping, before any lossy intermediate."""
    if not plan["filters"]:
        return source
    run_process([tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", source,
                 "-map", "0:V:0", "-map", "0:a:0", "-vf", ",".join(plan["filters"]),
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", *color_args(plan),
                 "-c:a", "copy", dest])
    return str(dest)


def loudness(path):
    """Integrated LUFS of a media file via ffmpeg ebur128; None when unmeasurable."""
    try:
        log = run_process([tool("ffmpeg"), "-nostdin", "-hide_banner", "-nostats",
                           "-i", path, "-map", "0:a:0", "-af", "ebur128=framelog=quiet",
                           "-f", "null", "-"], timeout=300).stderr
    except (MediaError, OSError, ValueError):
        return None
    match = re.search(r"(?:Integrated|I):[^-\d]*(-?[\d.]+)\s+LUFS", log)
    if not match:
        return None
    value = float(match.group(1))
    return value if math.isfinite(value) and value > -70 else None


def audio_plan(source, mode=None):
    """Measure the edited dialogue once. Keep inaudible or silent tracks untouched."""
    if mode is None:
        mode = os.getenv("VIDEOCUT_AUDIO", "normalize").lower()
    if mode == "original":
        return dict(filters=[], status="original")
    if mode not in {"normalize", "denoise"}:
        raise MediaError("音频模式只能为 original、normalize 或 denoise。")
    chain = ["afftdn=nr=6:nf=-45:tn=1"] if mode == "denoise" else []
    target = "loudnorm=I=-16:TP=-1.5:LRA=11"
    log = run_process([tool("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-i", source,
                       "-map", "0:a:0", "-af", ",".join(chain + [target + ":print_format=json"]),
                       "-f", "null", "-"]).stderr
    match = re.search(r'\{\s*"input_i"[^{}]+\}', log)
    if not match:
        raise MediaError("无法读取响度测量结果，检查 FFmpeg loudnorm 支持。")
    data = json.loads(match.group())
    metrics = {k: float(data[k]) for k in
               ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    if not all(math.isfinite(v) for v in metrics.values()) or metrics["input_i"] < -55:
        return dict(filters=[], status="silent_or_too_quiet")
    chain.append(target + (
        ":measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}"
        ":measured_thresh={input_thresh}:offset={target_offset}:linear=true"
    ).format(**metrics))
    return dict(filters=chain, status=mode, input_lufs=metrics["input_i"], target_lufs=-16)
