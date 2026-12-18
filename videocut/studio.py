"""Optional local finishing tools. Do not change the edited timeline."""
from dataclasses import replace
from pathlib import Path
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


def score(path):
    """An original, quiet 16-second loop of softly plucked chords."""
    import numpy as np
    sr = 48000
    mix = np.zeros(sr*16)
    t = np.arange(sr*2)/sr
    for bar, chord in enumerate([(50,57,62,66), (47,54,62,69), (43,50,59,66), (45,52,61,64)]):
        for beat, index in enumerate((0,2,1,3,1,2,3,2)):
            freq = 440 * 2**((chord[index]-69)/12)
            offset = int((bar*4 + beat*.5)*sr)
            env = (1-np.exp(-t*55))*np.exp(-t*3)*(1-t/2)
            note = np.sin(t*freq*2*np.pi)+.19*np.sin(t*freq*4*np.pi)
            np.add.at(mix, (offset+np.arange(len(t)))%len(mix), note*env)
    with wave.open(str(path),"wb") as wav:
        wav.setparams((1,2,sr,0,"NONE",""))
        wav.writeframes((mix*1150).astype("<i2").tobytes())


def has_opening_chapter(raw):
    for line in str(raw or "").strip().splitlines():
        match = re.fullmatch(r"(\d+):([0-5]\d)\s+(.{1,12})", line.strip())
        if match and int(match[1]) == 0 and int(match[2]) == 0:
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
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(output_path),
    ]
    run_process(cmd)
    return output_path


def cards(asset, raw, duration, folder, shift_ms=0):
    import pysubs2
    from .subtitle_style import _ass_text
    subs = pysubs2.load(str(asset), encoding="utf8")
    if shift_ms:
        for ev in subs.events:
            ev.start += shift_ms
            ev.end += shift_ms
    w,h = int(subs.info["PlayResX"]), int(subs.info["PlayResY"])
    font = max(24, int(min(w,h)*.115))
    subs.styles["Chapter"] = pysubs2.SSAStyle(fontname="Source Han Sans SC", fontsize=font,
        bold=True, shadow=0, outline=0, alignment=5)
    last = -1
    bar_w, bar_h = max(36, int(min(w,h)*.14)), max(3, int(min(w,h)*.008))
    bar_y = h // 2 - int(font * 0.95)
    for line in raw.strip().splitlines():
        match = re.fullmatch(r"(\d+):([0-5]\d)\s+(.{1,12})", line.strip())
        if not match:
            raise ValueError("章节格式应为「00:00 标题」，标题最多 12 字。")
        start = int(match[1])*60+int(match[2])
        if start < last or start >= duration:
            raise ValueError("章节时间必须按顺序排列、至少相隔两秒且不能超过成片时长。")
        last = start+2
        card_start_ms = 0 if (shift_ms and start == 0) else (start * 1000 + shift_ms)
        total_ms = int(round((duration * 1000) + shift_ms))
        timing = dict(style="Chapter", start=card_start_ms, end=min(card_start_ms + 1200, total_ms))
        # High layers cover underlying subtitles cleanly during the full-frame card transition.
        subs.append(pysubs2.SSAEvent(**timing, layer=10, text=(
            r"{\an7\pos(0,0)\p1\bord0\shad0\1c&H201B18&\fad(200,260)}"
            f"m 0 0 l {w} 0 {w} {h} 0 {h}")))
        subs.append(pysubs2.SSAEvent(**timing, layer=11, text=(
            rf"{{\an5\pos({w//2},{bar_y})\p1\bord0\shad0\1c&H96DAFF&\fad(220,240)}}"
            f"m 0 0 l {bar_w} 0 {bar_w} {bar_h} 0 {bar_h}")))
        subs.append(pysubs2.SSAEvent(**timing, layer=11, text=(
            rf"{{\an5\pos({w//2},{h//2})\1c&HFFF9EE&\fscx93\fscy93\t(0,240,\fscx100\fscy100)\fad(220,250)}}"
            + _ass_text(match[3]))))
    output = folder/"chapters.ass"
    subs.save(str(output),encoding="utf8")
    return output
