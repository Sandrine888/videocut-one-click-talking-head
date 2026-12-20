"""Optional local finishing tools. Do not change the edited timeline."""
from dataclasses import replace
from pathlib import Path
import json
import math
import re
import tempfile
import wave

from .runtime import application_root
from .media import run_process, tool


def cluster_speakers(embeddings, *, threshold=.4, min_cluster_size=2, labels=None):
    """Assign local speaker labels with an explicit pending-review label.

    A cluster seen only once is not enough evidence to give a person a name;
    such cues stay "待确认".  The caller may later replace a label through
    ``labels`` (for example {"说话人1": "张三"}) and re-run this pure helper
    without re-extracting audio embeddings.
    """
    import numpy as np

    vectors = []
    for value in embeddings:
        if value is None:
            vectors.append(None)
            continue
        vector = np.asarray(value, dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        vectors.append(vector / max(norm, 1.e-9) if norm else None)
    sums, counts, assignments, cluster_order = [], [], [], []
    for vector in vectors:
        if vector is None:
            assignments.append(None)
            continue
        scores = [float(centroid @ vector) for centroid in sums]
        if not scores or max(scores) < threshold:
            idx = len(sums)
            sums.append(vector.copy())
            counts.append(1)
            cluster_order.append(idx)
        else:
            idx = int(np.argmax(scores))
            sums[idx] = sums[idx] + vector
            counts[idx] += 1
        assignments.append(idx)
    centroids = [sums[i] / max(counts[i], 1) for i in range(len(sums))]
    centroids = [value / max(float(np.linalg.norm(value)), 1.e-9)
                 for value in centroids]
    # Only clusters with at least two cues are named. Number named speakers by
    # first appearance so an unknown interjection does not create a gap.
    named = {}
    for idx in sorted(cluster_order):
        if counts[idx] >= max(2, int(min_cluster_size)):
            named[idx] = f"说话人{len(named) + 1}"
    custom = dict(labels or {})
    rows = []
    for position, (vector, assigned) in enumerate(zip(vectors, assignments)):
        if vector is None or assigned is None or assigned not in named:
            rows.append(dict(position=position, label="待确认", cluster=None,
                             confidence=0.0, needs_review=True))
            continue
        confidence = float(centroids[assigned] @ vector)
        label = named[assigned]
        label = custom.get(label, custom.get(str(label),
                          custom.get(assigned, custom.get(str(assigned), label))))
        needs_review = confidence < 0.45
        rows.append(dict(position=position, label=str(label),
                         cluster=int(assigned), confidence=round(confidence, 3),
                         needs_review=needs_review))
    return rows


def speaker_cues(video, segments, *, labels=None, return_report=False):
    """Cluster cue-level embeddings within this clip only, without identifying people."""
    import numpy as np
    import sherpa_onnx as sh
    model = application_root() / "models/speaker.onnx"
    if not model.is_file():
        raise ValueError("本地说话人模型不可用。")
    extractor = sh.SpeakerEmbeddingExtractor(sh.SpeakerEmbeddingExtractorConfig(
        model=str(model), num_threads=3))
    embeddings = []
    with tempfile.TemporaryDirectory() as work:
        audio = Path(work)/"speech.wav"
        run_process([tool("ffmpeg"), "-v", "error", "-i", video, "-vn", "-ar", "16000",
                     "-ac", "1", "-c:a", "pcm_s16le", audio])
        with wave.open(str(audio)) as wav:
            for cue in segments:
                wav.setpos(min(wav.getnframes(), int(cue.start*16000)))
                samples = np.frombuffer(wav.readframes(int(min(8, cue.end-cue.start)*16000)), np.int16)
                vector = None
                if len(samples) >= 14400:
                    stream = extractor.create_stream()
                    stream.accept_waveform(16000, samples.astype(np.float32)/32768)
                    stream.input_finished()
                    if extractor.is_ready(stream):
                        value = np.asarray(extractor.compute(stream))
                        if np.linalg.norm(value) > 0:
                            vector = value
                embeddings.append(vector)
    rows = cluster_speakers(embeddings, labels=labels)
    labelled = []
    for cue, row in zip(segments, rows):
        row = dict(row, cue_index=cue.index, start=cue.start, end=cue.end,
                   text=cue.text, speaker=row["label"])
        labelled.append(replace(cue, text=f"【{row['label']}】{cue.text}"))
    report = dict(schema_version=1, owner="C", unknown_count=sum(
        1 for row in rows if row["label"] == "待确认"), cues=rows,
        quality_status="partial", manual_review="not_tested",
        message="说话人标签仅基于本片片段聚类；归属不明使用“待确认”，标签可人工纠正后重新应用。")
    if return_report:
        return labelled, report
    return labelled


# ---------------------------------------------------------------------------
# 06b 选曲与音量：三首自合成伴奏（生成方式= numpy 和弦合成，无任何第三方素材，
# 可自由分发）。预览与导出共用 music_graph / music_settings，保证同一配置。
# ---------------------------------------------------------------------------

TRACKS = (
    dict(id="bright", label="轻快", note="明快的拨弦琶音，适合知识分享、日常口播。",
         chords=((50, 57, 62, 66), (47, 54, 62, 69), (43, 50, 59, 66), (45, 52, 61, 64)),
         pattern=(0, 2, 1, 3, 1, 2, 3, 2), beat=0.5, attack=55, decay=3.0,
         harm=(1.0, 0.19, 0.05), rms_db=-27.0),
    dict(id="calm", label="舒缓", note="慢速铺底和弦，适合叙述、访谈、情感向内容。",
         chords=((45, 52, 57, 64), (43, 50, 55, 62), (41, 48, 53, 60), (43, 50, 57, 62)),
         pattern=(0, 1, 2, 3), beat=1.0, attack=8, decay=1.1,
         harm=(1.0, 0.08, 0.02), rms_db=-29.0),
    dict(id="restrained", label="克制", note="极简低音脉冲，存在感低，适合严肃话题与密集字幕。",
         chords=((33,), (31,), (29,), (31,)),
         pattern=(0, 1, 0, 2, 1, 3), beat=0.5, attack=30, decay=4.5,
         harm=(1.0, 0.12, 0.03), rms_db=-29.0),
)
TRACK_IDS = tuple(t["id"] for t in TRACKS)
_TRACK_MAP = {t["id"]: t for t in TRACKS}


def score(path, track="bright", seconds=16, sr=48000):
    """An original seamless loop (numpy 和弦合成，无任何第三方素材，可自由分发)。

    06a 修复：按目标 RMS 电平归一（旧版峰值 *1150 约合 -39 LUFS，比响度归一后的
    人声低 20dB 以上，混音后伴奏基本听不见）。
    """
    import numpy as np
    spec = _TRACK_MAP.get(track)
    if spec is None:
        raise ValueError(f"未知曲目 {track!r}，可选：{'/'.join(TRACK_IDS)}")
    mix = np.zeros(sr * seconds)
    note_len = max(0.4, spec["beat"] * 2.4)
    t = np.arange(int(sr * note_len)) / sr
    env = ((1 - np.exp(-t * spec["attack"])) * np.exp(-t * spec["decay"])
           * (1 - t / note_len).clip(0))
    steps = int(seconds / spec["beat"])
    for step in range(steps):
        chord = spec["chords"][step * len(spec["chords"]) // steps]
        midi = chord[spec["pattern"][step % len(spec["pattern"])] % len(chord)]
        freq = 440 * 2 ** ((midi - 69) / 12)
        tone = sum(amp * np.sin(2 * np.pi * freq * mult * t)
                   for mult, amp in enumerate(spec["harm"], start=1))
        np.add.at(mix, (step * int(spec["beat"] * sr)
                        + np.arange(len(t))) % len(mix), tone * env)
    rms = float(np.sqrt(np.mean(mix.astype(np.float64) ** 2)))
    if rms > 0:  # 归一到曲目目标电平，与人声 -16 LUFS 混音后可闻但不喧宾夺主
        mix *= 10 ** ((spec["rms_db"] - 20 * math.log10(rms)) / 20)
    clip = float(np.max(np.abs(mix)))
    if clip > 0.9:
        mix *= 0.9 / clip
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, sr, 0, "NONE", ""))
        wav.writeframes((mix * 32767).astype("<i2").tobytes())
    return path


def music_settings(value):
    """把 True/False/dict 统一为 {enabled, track, volume, gain_db}（非法输入抛 ValueError）。"""
    if value is None or value is False:
        return dict(enabled=False, track=TRACK_IDS[0], volume=0.0, gain_db=None)
    if value is True:
        value = {}
    if not isinstance(value, dict):
        raise ValueError("配乐配置必须是布尔值或对象。")
    track = value.get("track", TRACK_IDS[0])
    if not isinstance(track, str) or track not in _TRACK_MAP:
        raise ValueError(f"未知曲目 {track!r}，可选：{'/'.join(TRACK_IDS)}")
    volume = value.get("volume", 1.0)
    if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 <= volume <= 1.5:
        raise ValueError("配乐音量必须是 0–1.5 之间的数字（0=关闭）。")
    enabled = bool(value.get("enabled", True)) and volume > 0
    gain = 20 * math.log10(volume) if enabled and volume != 1 else 0.0
    return dict(enabled=enabled, track=track, volume=float(volume),
                gain_db=round(gain, 2) if enabled else None)


def music_graph(duration, voice_filters, settings, *, voice_label="0:a", out_label="[mixed]"):
    """唯一的「人声+伴奏」混音图（导出、预览、试听共用，06b：预览=导出同配置）。

    处理顺序固定为：人声先降噪/响度（voice_filters），伴奏后叠加电平微调，
    amix normalize=0 保持各自电平，limiter 防削波。调用方需以
    ``-stream_loop -1 -i score.wav`` 提供循环伴奏轨。
    """
    end = float(duration)
    if end <= 0:
        raise ValueError("混音时长必须为正。")
    if isinstance(voice_filters, (list, tuple)):
        voice_filters = ",".join(voice_filters)
    voice = voice_filters or "anull"
    gain = f",volume={settings['gain_db']:.2f}dB" if settings.get("gain_db") else ""
    fade_out = min(1.0, end / 4)
    return (f"[{voice_label}]{voice},aresample=48000[voice];"
            f"[1:a]atrim=0:{end:.3f},asetpts=PTS-STARTPTS{gain},"
            f"afade=t=in:d=0.4,afade=t=out:st={max(0, end - fade_out):.3f}:d={fade_out:.3f}[bg];"
            f"[voice][bg]amix=inputs=2:duration=first:normalize=0,"
            f"alimiter=limit=0.94:level=false:latency=1{out_label}")


def track_preview(out_path, track=TRACK_IDS[0], seconds=8):
    """曲目试听输出：与导出一致的循环素材 + 淡入淡出（不含人声）。"""
    out_path = Path(out_path)
    with tempfile.TemporaryDirectory() as work:
        loop = Path(work) / "score.wav"
        score(loop, track)
        fade_out = min(1.0, seconds / 4)
        run_process([tool("ffmpeg"), "-hide_banner", "-y", "-stream_loop", "-1",
                     "-i", loop, "-t", str(seconds),
                     "-af", f"afade=t=in:d=0.4,afade=t=out:st={seconds - fade_out:.3f}:d={fade_out:.3f}",
                     "-c:a", "aac", "-aac_coder", "fast", "-b:a", "160k", out_path])
    return out_path


def music_preview(video, out_dir, music=True, *, start=0.0, seconds=12.0, audio_mode=None):
    """06a 交接物：给 E 可直接试听的人声 / 伴奏 / 混音三段音频 + 响度对照报告。

    混音走与 render_video 完全相同的 music_graph，因此试听听到的电平即成片电平。
    返回 {"mix", "voice", "accompaniment", "report", "settings"}（关闭配乐时
    mix/accompaniment/report 为 None，人声轨仍产出，供对照）。
    """
    from .quality import audio_plan, loudness
    video = Path(video).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = music_settings(music)
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        # audio_mode 与 render_video 同步传入（None 走同一环境变量默认），
        # 保证试听的人声滤镜 = 成片的人声滤镜。
        voice = ",".join(audio_plan(video, audio_mode)["filters"])
        seek = ["-ss", f"{start:.3f}", "-t", f"{seconds:.3f}"]
        voice_out = out_dir / "preview_voice.m4a"
        run_process([tool("ffmpeg"), "-hide_banner", "-y", *seek, "-i", video,
                     "-vn", "-af", f"{voice or 'anull'},aresample=48000",
                     "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", voice_out], cwd=work)
        if not settings["enabled"]:
            return dict(mix=None, voice=voice_out, accompaniment=None,
                        report=None, settings=settings)
        loop = work / "score.wav"
        score(loop, settings["track"])
        accompaniment = out_dir / "preview_accompaniment.m4a"
        bg = ("aresample=48000"
              + (f",volume={settings['gain_db']:.2f}dB" if settings["gain_db"] else "")
              + f",afade=t=in:d=0.4,afade=t=out:st={max(0, seconds - 1):.3f}:d=1")
        run_process([tool("ffmpeg"), "-hide_banner", "-y",
                     "-stream_loop", "-1", "-i", loop, "-t", f"{seconds:.3f}",
                     "-vn", "-af", bg, "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k",
                     accompaniment], cwd=work)
        mix_out = out_dir / "preview_mix.m4a"
        run_process([tool("ffmpeg"), "-hide_banner", "-y", *seek, "-i", video,
                     "-stream_loop", "-1", "-i", loop,
                     "-filter_complex", music_graph(seconds, voice, settings),
                     "-map", "[mixed]", "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k",
                     mix_out], cwd=work)
    report = dict(settings=settings, seconds=seconds,
                  voice_lufs=loudness(voice_out), music_lufs=loudness(accompaniment),
                  mix_lufs=loudness(mix_out))
    report["audible"] = (report["music_lufs"] is not None
                         and report["voice_lufs"] is not None
                         and report["voice_lufs"] - report["music_lufs"] < 20)
    report_path = out_dir / "music_report.json"
    import json
    report_path.write_text(json.dumps(
        dict(schema_version=1, owner="D", **report), ensure_ascii=False, indent=2),
        encoding="utf-8")
    return dict(mix=mix_out, voice=voice_out, accompaniment=accompaniment,
                report=report_path, settings=settings)


def has_opening_chapter(raw):
    for line in str(raw or "").strip().splitlines():
        match = re.fullmatch(r"(\d+):([0-5]\d)(?:\.(\d{1,3}))?\s+(.{1,12})", line.strip())
        if (match and int(match[1]) == 0 and int(match[2]) == 0
                and int(match[3] or 0) == 0):
            return True
    return False


def prepend_silent_intro(video_path, output_path, seconds=1.2):
    from .media import run_process, tool
    ms = int(round(seconds * 1000))
    cmd = [
        tool("ffmpeg"), "-y", "-i", str(video_path),
        "-vf", f"tpad=start_duration={seconds:.3f}:start_mode=add:color=0x181B20",
        "-af", f"adelay={ms}:all=1",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-movflags", "+faststart",
        str(output_path),
    ]
    run_process(cmd)
    return output_path


def cards(asset, raw, duration, folder, shift_ms=0, shift_existing=True):
    import pysubs2
    from .subtitle_style import _ass_text
    subs = pysubs2.load(str(asset), encoding="utf8")
    if shift_ms and shift_existing:
        for ev in subs.events:
            ev.start += shift_ms
            ev.end += shift_ms
    w,h = int(subs.info["PlayResX"]), int(subs.info["PlayResY"])
    font = max(24, int(min(w,h)*.115))
    subs.styles["Chapter"] = pysubs2.SSAStyle(fontname="Source Han Sans SC", fontsize=font,
        bold=True, shadow=0, outline=0, alignment=5)
    last = -1
    placed = []
    bar_w, bar_h = max(36, int(min(w,h)*.14)), max(3, int(min(w,h)*.008))
    bar_y = h // 2 - int(font * 0.95)
    for line in raw.strip().splitlines():
        match = re.fullmatch(r"(\d+):([0-5]\d)(?:\.(\d{1,3}))?\s+(.{1,12})", line.strip())
        if not match:
            raise ValueError("章节格式应为「00:00 标题」，标题最多 12 字。")
        start = int(match[1])*60+int(match[2]) + (int(match[3]) / (10 ** len(match[3])) if match[3] else 0)
        if start < last or start >= duration:
            raise ValueError("章节时间必须按顺序排列、至少相隔两秒且不能超过成片时长。")
        last = start+2
        card_start_ms = 0 if (shift_ms and start == 0) else (int(round(start * 1000)) + shift_ms)
        total_ms = int(round((duration * 1000) + shift_ms))
        timing = dict(style="Chapter", start=card_start_ms, end=min(card_start_ms + 1200, total_ms))
        placed.append(dict(label=match[4], start_ms=int(timing["start"]),
                           end_ms=int(timing["end"])))
        # High layers cover underlying subtitles cleanly during the full-frame card transition.
        subs.append(pysubs2.SSAEvent(**timing, layer=10, text=(
            r"{\an7\pos(0,0)\p1\bord0\shad0\1c&H201B18&\fad(200,260)}"
            f"m 0 0 l {w} 0 {w} {h} 0 {h}")))
        subs.append(pysubs2.SSAEvent(**timing, layer=11, text=(
            rf"{{\an5\pos({w//2},{bar_y})\p1\bord0\shad0\1c&H96DAFF&\fad(220,240)}}"
            f"m 0 0 l {bar_w} 0 {bar_w} {bar_h} 0 {bar_h}")))
        subs.append(pysubs2.SSAEvent(**timing, layer=11, text=(
                             rf"{{\an5\pos({w//2},{h//2})\1c&HFFF9EE&\fscx93\fscy93\t(0,240,\fscx100\fscy100)\fad(220,250)}}"
            + _ass_text(match[4]))))
    output = folder/"chapters.ass"
    subs.save(str(output),encoding="utf8")
    # 16：片头偏移 + 每张卡片时间回传给 B（改字重烧、时间轴核对用），与 ASS 同源生成。
    (folder/"cards_meta.json").write_text(json.dumps(dict(
        schema_version=1, owner="D", offset_ms=int(shift_ms), cards=placed),
        ensure_ascii=False, indent=2), encoding="utf-8")
    return output


# 进阶滑入卡最短停留：滑入（≤600ms）+ 淡出（200ms）必须留得住，动画不能吞卡。
CARD_MIN_MS = 800


def summary_cards(asset, items, folder, shift_ms=0, video=None, info=None, anim_ms=0):
    r"""16「已讲重点」：C 原话结束后的单行总结卡（位置可换；进阶版 anim_ms>0 时滑入一次）。

    items 每项：{"text": ≤24 字单行, "start": 秒（取 C 该段原话结束时间）,
    "duration_ms": 默认静态 1600 / 滑入 2500（进阶版建议 2000–4000，停留 2–4 秒）,
    "position": top/left/right/auto, "enabled": 默认 True}。
    anim_ms=0（默认）保持基础版静态卡（只写 \pos）；>0 时卡片自侧边滑入并淡入一次
    （只写 \move，不与之冲突），滑入钳制 120–600ms 且 ≤ 卡片时长 1/3；滑入卡
    duration_ms 不得低于 CARD_MIN_MS（800ms），过短直接拒绝而不是生成吞卡动画。
    meta 里的 slide_ms/duration_ms 一律是执行后的有效值，可直接对账画面。
    传入 video/info 且有脸检数据时用 framing.card_placement
    自动避开人脸与字幕区；检测失败一律回退用户指定（或顶部）位置，绝不猜位。
    位置不足抛 ValueError，提示改位或关闭。返回 {"ass", "meta"}。
    """
    import pysubs2
    from .subtitle_style import _ass_text
    out_dir = Path(folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    subs = pysubs2.load(str(asset), encoding="utf-8")
    if shift_ms:
        for ev in subs.events:
            ev.start += shift_ms
            ev.end += shift_ms
    w, h = int(subs.info["PlayResX"]), int(subs.info["PlayResY"])
    font = max(22, int(min(w, h) * .05))
    subs.styles["Summary"] = pysubs2.SSAStyle(
        fontname="Source Han Sans SC", fontsize=font, bold=True,
        primarycolor="&H00FFF9EE", outlinecolor="&H00201B18", backcolor="&H80000000",
        borderstyle=3, outline=0, shadow=6, alignment=pysubs2.Alignment.TOP_CENTER)
    frames = None
    if video is not None and info is not None:
        from .framing import detect
        frames, fstatus = detect(video, info["width"], info["height"])
        if fstatus != "detected":
            frames = None  # 保守回退：检测失败不改位
    meta = []
    for n, item in enumerate(items, 1):
        if not item.get("enabled", True):
            meta.append(dict(index=n, status="disabled", text=str(item.get("text", ""))))
            continue
        text = str(item.get("text", "")).strip()
        if not text or len(text) > 24 or "\n" in text or r"\N" in text:
            raise ValueError(f"第 {n} 条总结卡必须是 ≤24 字的单行文本。")
        start = float(item.get("start", 0)) + shift_ms / 1000
        # 基础版静态卡默认 1600ms；进阶滑入卡默认 2500ms（约定停留 2–4 秒区间中值）。
        dur = int(item.get("duration_ms", 2500 if anim_ms else 1600))
        if start < 0 or dur <= 0:
            raise ValueError(f"第 {n} 条总结卡时间无效。")
        if anim_ms and dur < CARD_MIN_MS:
            raise ValueError(
                f"第 {n} 条总结卡停留时长至少 {CARD_MIN_MS}ms（收到 {dur}ms），"
                "否则滑入加淡出会吞掉整张卡；请延长 duration_ms 或关闭动画。")
        position = item.get("position", "auto")
        if position == "bottom":
            position = "top"  # 底部是字幕区，总结卡不允许
        align, pos_x, pos_y = 8, w // 2, int(h * 0.16)
        if video is None or info is None:
            frames = None
        if position in {"left", "right"} or (position == "auto" and frames):
            from .framing import card_placement
            slot = card_placement(frames, w, h, int(font * 1.3 * len(text)), int(font * 1.8),
                                  preferred=position if position != "auto" else None)
            if slot["status"] == "insufficient":
                raise ValueError(f"第 {n} 条总结卡位置不足：请改用其它 position 或 enabled=false 关闭。")
            base = (slot["position"] or "top").split("_")[0]
            align = {"top": 8, "left": 7, "right": 9}[base]
            pos_x, pos_y = slot["x"], slot["y"]
        elif position not in {"top", "auto"}:
            raise ValueError(f"第 {n} 条总结卡 position 只能是 top/left/right/auto。")
        slide = ""
        if anim_ms:
            # 滑入先钳制到 120–600ms，再按卡片时长 1/3 封顶；短卡宁短勿超，
            # 不再用 120ms 下限覆盖 1/3 上限（旧写法会让动画比卡片更长）。
            ms = min(max(120, min(600, int(anim_ms))), dur // 3)
            edge = w if align == 9 else 0  # 右锚点从右侧滑入，其余从左侧
            # libass 中 \pos 与 \move 冲突时 \pos 生效：动态卡只发 \move，
            # 落点由 \move 终点 + \an 决定，绝不与 \pos 混写。
            slide = rf"{{\move({edge},{pos_y},{pos_x},{pos_y},0,{ms})\fad({ms},200)}}"
            subs.append(pysubs2.SSAEvent(start=int(start * 1000),
                                         end=int(start * 1000) + dur,
                                         layer=12, style="Summary",
                                         text=rf"{{\an{align}}}" + slide
                                         + _ass_text(text)))
        else:
            subs.append(pysubs2.SSAEvent(start=int(start * 1000),
                                         end=int(start * 1000) + dur,
                                         layer=12, style="Summary",
                                         text=rf"{{\an{align}\pos({pos_x},{pos_y})}}"
                                         + _ass_text(text)))
        meta.append(dict(index=n, text=text, start_ms=int(start * 1000),
                         end_ms=int(start * 1000) + dur, position=position,
                         slide_ms=ms if anim_ms else 0, duration_ms=dur,
                         status="placed"))
    output = out_dir / "summaries.ass"
    subs.save(str(output), encoding="utf-8")
    (out_dir / "summaries_meta.json").write_text(json.dumps(dict(
        schema_version=1, owner="D", offset_ms=int(shift_ms), cards=meta),
        ensure_ascii=False, indent=2), encoding="utf-8")
    return dict(ass=output, meta=meta)


# Compatibility with B's catalogue endpoint and existing calm defaults.
DEFAULT_TRACK = "calm"

def track_names():
    return list(TRACK_IDS)

def track_info(name):
    name = "restrained" if name == "deep" else (name or DEFAULT_TRACK)
    if name not in _TRACK_MAP:
        raise ValueError("配乐曲目不存在。")
    row = _TRACK_MAP[name]
    return dict(id=name, label=row["label"], note=row["note"])
