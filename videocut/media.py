"""Media inspection and checked subprocesses shared by the noninteractive pipeline."""

import json
from array import array
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time


class MediaError(RuntimeError):
    pass


class JobCancelled(RuntimeError):
    """The user stopped a running local task."""


_worker = threading.local()


def set_cancel_event(event):
    _worker.cancel_event = event


def run_process(args, *, timeout=3600, cwd=None):
    cancel = getattr(_worker, "cancel_event", None)
    if cancel and cancel.is_set():
        raise JobCancelled("用户已终止任务。")
    kwargs = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  text=True, encoding="utf-8", errors="replace", cwd=cwd,
                  creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    with subprocess.Popen([str(a) for a in args], **kwargs) as process:
        done = threading.Event()
        holder = {}
        def collect():
            try:
                holder["out"] = process.communicate()
            except BaseException as exc:
                holder["error"] = exc
            finally:
                done.set()
        waiter = threading.Thread(target=collect, daemon=True)
        waiter.start()
        started = time.monotonic()
        while not done.wait(0.15):
            if (cancel and cancel.is_set()) or time.monotonic() - started >= timeout:
                process.kill()
                done.wait(5)
                if cancel and cancel.is_set():
                    raise JobCancelled("用户已终止任务。")
                raise subprocess.TimeoutExpired(args, timeout)
        if "error" in holder:
            raise holder["error"]
        stdout, stderr = holder["out"]
        if cancel and cancel.is_set():
            raise JobCancelled("用户已终止任务。")
        if process.returncode:
            raise MediaError(stderr[-4000:] or f"程序退出码 {process.returncode}")
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def tool(name):
    from .runtime import prepare_runtime
    prepare_runtime()
    executable = shutil.which(name)
    if not executable:
        raise MediaError(f"缺少 {name}，请安装 FFmpeg 并重新打开工具。")
    return executable


def check_tools():
    filters = run_process([tool("ffmpeg"), "-hide_banner", "-filters"], timeout=30).stdout
    encoders = run_process([tool("ffmpeg"), "-hide_banner", "-encoders"], timeout=30).stdout
    tool("ffprobe")
    if not re.search(r"\bsubtitles\b", filters):
        raise MediaError("FFmpeg 缺少字幕渲染功能，请使用包含 libass 的版本。")
    if not re.search(r"\blibx264\b", encoders) or not re.search(r"\baac\b", encoders):
        raise MediaError("FFmpeg 缺少 H.264 或 AAC 编码器。")


def inspect_media(path, *, require_audio=True):
    path = Path(path).resolve()
    if not path.is_file():
        raise MediaError("找不到视频文件，请重新选择。")
    if not path.stat().st_size:
        raise MediaError("文件是空的，请选择有效视频。")
    try:
        raw = json.loads(run_process([
            tool("ffprobe"), "-v", "error", "-show_format", "-show_streams",
            "-of", "json", path,
        ], timeout=60).stdout)
    except (MediaError, ValueError) as exc:
        raise MediaError("无法读取视频，文件可能损坏或编码不受支持。请换一段原片重试。") from exc
    video = next((s for s in raw.get("streams", []) if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in raw.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not video:
        raise MediaError("文件不包含可用的视频画面。")
    if require_audio and not audio:
        raise MediaError("视频没有音轨，当前版本需要带口播原声的视频。")
    duration = float(raw.get("format", {}).get("duration") or video.get("duration") or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise MediaError("无法读取有效的视频时长。")
    width, height = int(video["width"]), int(video["height"])
    rotation = float(video.get("tags", {}).get("rotate", 0))
    for entry in video.get("side_data_list", []):
        if "rotation" in entry:
            rotation = float(entry["rotation"])
    if round(rotation) % 180:
        width, height = height, width
    num, _, den = video.get("avg_frame_rate", "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0
    return dict(path=str(path), duration=duration, width=width, height=height,
                rotation=rotation, direction="竖屏" if height > width else "横屏",
                fps=fps, nominal_rate=video.get("r_frame_rate"), transfer=video.get("color_transfer"),
                primaries=video.get("color_primaries"), matrix=video.get("color_space"),
                pixel_format=video.get("pix_fmt"), video_codec=video.get("codec_name"),
                audio_codec=audio.get("codec_name") if audio else None,
                audio_channels=int(audio.get("channels", 0)) if audio else 0)


def _link_or_copy(source, target):
    if target.exists():
        return
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def with_bundled_fonts(filter_arg, extra_fonts=(), workdir=None):
    """Escape the font directory for FFmpeg's option and filtergraph parsers.

    When imported commercial faces are requested, stage the bundled Source Han
    files plus those faces in the task work directory. libass resolves the
    chosen family from this private directory, so no system-wide font install
    is needed and user font selection cannot leak between tasks.
    """
    bundled_dir = Path(__file__).resolve().parent / "presets" / "fonts"
    bundled = [bundled_dir / f"SourceHanSansSC-{weight}.otf" for weight in ("Medium", "Bold")]
    for font in bundled:
        if not font.is_file():
            raise MediaError(f"缺少内置字幕字体：{font.name}")
    extra = [Path(path) for path in (extra_fonts or ())]
    if extra:
        if workdir is None:
            raise MediaError("导入字体渲染需要任务字体目录。")
        directory = Path(workdir) / "render_fonts"
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
        for font in [*bundled, *extra]:
            if not font.is_file():
                raise MediaError(f"缺少字幕字体：{font.name}")
            _link_or_copy(font, directory / font.name)
    else:
        directory = bundled_dir
    path = directory.as_posix().replace(":", r"\:").replace("'", r"\'")
    return filter_arg + ":fontsdir=" + re.sub(r"([\\'\[\],;])", r"\\\1", path)


def render_video(input_path, subtitle_asset, output_path, *, audio_mode=None, music=False,
                 music_track=None, music_volume=None, extra_fonts=()):
    # Use a short relative asset name and a private cwd: Windows drive letters,
    # apostrophes and Unicode input paths never become FFmpeg filter syntax.
    input_media = inspect_media(input_path)
    from .quality import audio_plan, video_plan, color_args
    video = video_plan(input_media)
    audio = audio_plan(input_path, audio_mode)
    if subtitle_asset is None:
        # 12：没有任何可见字幕时只生成音画，不让空字幕文件参与渲染。
        workdir = Path(output_path).resolve().parent
        filter_arg = ",".join(video["filters"])
    else:
        subtitle_asset = Path(subtitle_asset).resolve()
        workdir = subtitle_asset.parent
        suffix = subtitle_asset.suffix.lower()
        safe_asset = workdir / ("render_subtitles" + suffix)
        if subtitle_asset != safe_asset:
            shutil.copyfile(subtitle_asset, safe_asset)
        filter_arg = f"subtitles=filename={safe_asset.name}"
        if suffix == ".ass":
            filter_arg = with_bundled_fonts(filter_arg, extra_fonts=extra_fonts, workdir=workdir)
        filter_arg = ",".join([*video["filters"], filter_arg])
    # High-bitrate mono AAC can stall the native encoder on a leading silent
    # intro. 128k is sufficient for one channel; keep 192k for stereo tracks.
    audio_bitrate = "128k" if input_media.get("audio_channels") == 1 else "192k"
    audio_options = (["-c:a", "copy"] if input_media["audio_codec"] == "aac" else
                     ["-c:a", "aac", "-aac_coder", "fast", "-b:a", audio_bitrate,
                      "-t", str(input_media["duration"])])
    if audio["filters"]:
        # Dynamic loudnorm can pad its last block to 100 ms. Bound audio only,
        # leaving video frames and the existing duration check untouched.
        audio["filters"].append(f"atrim=end={input_media['duration']:.9f}")
        audio_options = ["-af", ",".join(audio["filters"]), "-ar", "48000",
                         "-c:a", "aac", "-aac_coder", "fast", "-b:a", audio_bitrate]
    music_input = []
    audio_map = ["-map", "0:a:0"]
    if music is not None and music is not False:
        from .studio import music_graph, music_settings, score
        config = music
        if music_track is not None or music_volume is not None:
            config = dict(music) if isinstance(music, dict) else dict(enabled=bool(music))
            if music_track is not None:
                config["track"] = "restrained" if music_track == "deep" else music_track
            if music_volume is not None:
                config["volume"] = music_volume
        settings = music_settings(config)
        audio["music"] = settings
        if settings["enabled"]:
            score(workdir / "score.wav", track=settings["track"])
            end = input_media["duration"]
            graph = music_graph(end, audio["filters"], settings, voice_label="0:a:0")
            music_input = ["-stream_loop", "-1", "-i", "score.wav", "-filter_complex", graph]
            audio_map = ["-map", "[mixed]"]
            audio_options = ["-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ar", "48000"]
    video_args = ["-vf", filter_arg] if filter_arg else []
    result = run_process([
        tool("ffmpeg"), "-hide_banner", "-y", "-i", Path(input_path).resolve(),
        *music_input, "-map", "0:V:0", *audio_map, *video_args,
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", *color_args(video), *audio_options,
        "-metadata:s:v:0", "rotate=0", "-movflags", "+faststart",
        Path(output_path).resolve(),
    ], cwd=workdir)
    fonts = sorted(set(re.findall(r"fontselect: .*? -> ([^,\r\n]+)", result.stderr)))
    missing = sorted(set(re.findall(r"Glyph (0x[0-9A-Fa-f]+) not found", result.stderr)))
    return dict(video=video, audio=audio, render_fonts=fonts, missing_glyphs=missing)


def verified_silences(video, duration, *, threshold=1.8, padding=0.25):
    """Conservative audio-energy gate; never infer silence from ASR text gaps."""
    if threshold < 0.5 or padding < 0.1 or padding * 2 >= threshold:
        raise ValueError("停顿参数无效。")
    result = run_process([
        tool("ffmpeg"), "-hide_banner", "-i", video, "-vn",
        "-af", f"silencedetect=noise=-45dB:d={threshold}", "-f", "null", "-",
    ])
    ranges, start = [], None
    for line in result.stderr.splitlines():
        found = re.search(r"silence_start: ([0-9.eE+\-]+)", line)
        if found:
            start = max(0.0, float(found.group(1)))
        found = re.search(r"silence_end: ([0-9.eE+\-]+)", line)
        if found and start is not None:
            end = min(duration, float(found.group(1)))
            if end - start >= threshold:
                ranges.append((round(start + padding, 3), round(end - padding, 3)))
            start = None
    if start is not None and duration - start >= threshold:
        ranges.append((round(start + padding, 3), round(duration - padding, 3)))
    return [(s, e) for s, e in ranges if e > s]


def _db(value):
    return round(20 * math.log10(max(value, 1e-7)), 1)


def _probe_span(video, start, end, window=800):
    """Measure one quiet span; return None when the audio cannot be decoded."""
    if end - start < 0.1:
        return None
    try:
        result = subprocess.run([
            tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-ss", str(start),
            "-t", str(end - start), "-i", str(video), "-vn", "-ac", "1",
            "-ar", "16000", "-f", "s16le", "pipe:1",
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError, MediaError):
        return None
    samples = array("h")
    samples.frombytes(result.stdout)
    if len(samples) < window * 2:
        return None
    levels, crossings = [], []
    for pos in range(0, len(samples) - window + 1, window):
        chunk = samples[pos:pos + window]
        levels.append(math.sqrt(sum(v * v for v in chunk) / window) / 32768)
        crossings.append(sum(1 for i in range(1, window) if (chunk[i - 1] < 0) != (chunk[i] < 0)))
    ordered = sorted(levels)
    median = ordered[len(ordered) // 2]
    mid = sorted(crossings)[len(crossings) // 2]
    # A steady low zero-crossing rate means a sustained pitch, i.e. music under the voice.
    tonal = mid <= 60 and max(crossings) - min(crossings) <= 12
    return dict(peak_db=_db(max(levels)), floor_db=_db(median),
                typical_peak_db=_db(ordered[min(len(ordered)-1, int(len(ordered)*.9))]),
                typical_spread_db=round(_db(ordered[min(len(ordered)-1, int(len(ordered)*.9))]) - _db(ordered[int(len(ordered)*.1)]), 1),
                spread_db=round(_db(max(levels)) - _db(min(levels)), 1),
                crossing_rate=int(mid), tonal=bool(tonal))


def silence_candidates(video, duration, *, threshold=1.8, padding=0.25, protected=()):
    """04：把每处无字幕停顿分成交付给 E 逐处确认的候选。

    ``protected`` 是 C 给出的正常字幕字符时间区间，凡是与之重叠的候选都保留原话。
    探测失败时回退到保守边界，候选仍然给出，但必须由用户确认后才允许剪。
    """
    if threshold < 0.5 or padding < 0.1 or padding * 2 >= threshold:
        raise ValueError("停顿参数无效。")
    result = run_process([
        tool("ffmpeg"), "-hide_banner", "-i", video, "-vn",
        "-af", f"silencedetect=noise=-45dB:d={threshold}", "-f", "null", "-",
    ])
    spans, start = [], None
    for line in result.stderr.splitlines():
        found = re.search(r"silence_start: ([0-9.eE+\-]+)", line)
        if found:
            start = max(0.0, float(found.group(1)))
        found = re.search(r"silence_end: ([0-9.eE+\-]+)", line)
        if found and start is not None:
            spans.append((start, min(duration, float(found.group(1)))))
            start = None
    if start is not None and duration - start >= threshold:
        spans.append((start, duration))

    # ASR gaps are candidates only. Never equate a missing transcript with silence.
    protected = sorted((max(0.0, float(a)), min(duration, float(b)))
                       for a, b in protected if b > a)
    adaptive = set()
    if protected:
        cursor = 0.0
        for a, b in [*protected, (duration, duration)]:
            if a - cursor >= threshold and not any(s < a and e > cursor for s, e in spans):
                spans.append((cursor, a))
                adaptive.add((cursor, a))
            cursor = max(cursor, b)
    spans.sort()
    items = []
    for detected_start, detected_end in spans:
        if detected_end - detected_start < threshold:
            continue
        start = round(detected_start + padding, 3)
        end = round(detected_end - padding, 3)
        if end <= start:
            continue
        item = dict(
            id=f"silence-{start:.3f}-{end:.3f}",
            kind="待确认", start=start, end=end, duration=round(end - start, 3),
            detected_start=round(detected_start, 3), detected_end=round(detected_end, 3),
            saving=round(end - start, 3), evidence={}, protect_reason="",
            deletable=True, needs_review=True, status="pending",
        )
        overlap = next(((a, b) for a, b in protected if a < end and b > start), None)
        stats = _probe_span(video, detected_start, detected_end)
        from_gap = (detected_start, detected_end) in adaptive
        item["detection"] = "speech_gap_audio_review" if from_gap else "energy_threshold"
        if stats is None:
            item["evidence"] = {"probed": False}
            item["protect_reason"] = "音频探测失败，已回退到保守边界，需要人工确认。"
            if overlap is not None:
                item.update(kind="轻声人声", deletable=False,
                            protect_reason="与已识别原话重叠，探测失败时仍保护正常字词。")
            elif from_gap:
                item.update(deletable=False, protect_reason="语音间隙音频探测失败，暂不允许剪切。")
            items.append(item)
            continue
        item["evidence"] = dict(stats, probed=True)
        if overlap is not None:
            item.update(kind="轻声人声", deletable=False,
                        protect_reason="与已识别的字幕原话重叠，删除会丢掉正常字词。")
        elif from_gap:
            # Loud steady noise can exceed -30 dBFS. It remains a manual decision.
            steady = (stats.get("typical_spread_db", stats["spread_db"]) <= 10
                      and stats.get("typical_peak_db", stats["peak_db"]) < -24
                      and stats["peak_db"] < -16)
            item.update(kind="底噪候选" if steady else "待试听语音间隙",
                        needs_review=True, deletable=steady,
                        protect_reason="此处可能有漏识别的轻声或原片音乐，请试听前后文再勾选。"
                        if steady else "音量变化明显或过响，可能有未识别讲话，已保护。")
        elif stats["peak_db"] > -30:
            item.update(kind="轻声人声", deletable=False,
                        protect_reason="停顿内有明显的人声能量，可能是轻声口播或气口。")
        elif stats["tonal"] and stats["floor_db"] > -55:
            item.update(kind="原片音乐", deletable=False,
                        protect_reason="停顿内有持续的旋律，可能是原片配乐。")
        elif stats["peak_db"] <= -40 and stats["floor_db"] <= -55:
            item.update(kind="静音", needs_review=False,
                        protect_reason="")
        else:
            item.update(kind="稳定底噪", needs_review=True,
                        protect_reason="")
        items.append(item)
    return items


def refine_filler_end(video, end, limit):
    """Extend a filler cut to the first quiet boundary after its ASR end."""
    stop = min(float(limit), float(end) + 0.9)
    if stop <= end + 0.08:
        return end
    try:
        result = subprocess.run([
            tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-ss", str(end),
            "-t", str(stop - end), "-i", str(video), "-vn", "-ac", "1",
            "-ar", "16000", "-f", "s16le", "pipe:1",
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        return end
    samples = array("h")
    samples.frombytes(result.stdout)
    window = 800  # 50 ms
    for pos in range(0, len(samples) - 2 * window, window):
        a = samples[pos:pos + window]
        b = samples[pos + window:pos + 2 * window]
        rms_a = math.sqrt(sum(v * v for v in a) / window) / 32768
        rms_b = math.sqrt(sum(v * v for v in b) / window) / 32768
        if max(rms_a, rms_b) < 0.01:  # approximately -40 dBFS
            return round(min(stop, end + (pos + window / 2) / 16000), 3)
    return end
