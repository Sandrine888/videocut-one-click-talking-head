"""
语音转录模块

使用 FunASR 实现 30s 分段转录，获取字符级时间戳
"""

import os
import json
import subprocess
import hashlib
import importlib.metadata
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, asdict

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn

from .runtime import configure_console

configure_console()
console = Console()


@dataclass
class CharTimestamp:
    """字符时间戳"""
    char: str
    start: float  # 秒
    end: float    # 秒


@dataclass
class TranscriptResult:
    """转录结果"""
    video_file: str
    full_text: str
    duration: float  # 秒
    chars: List[CharTimestamp]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_file": self.video_file,
            "full_text": self.full_text,
            "duration": self.duration,
            "chars": [asdict(c) for c in self.chars]
        }

    def save(self, output_path: str):
        """保存为 JSON"""
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, json_path: str) -> "TranscriptResult":
        """从 JSON 加载"""
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        chars = [CharTimestamp(**c) for c in data["chars"]]
        return cls(
            video_file=data["video_file"],
            full_text=data["full_text"],
            duration=data["duration"],
            chars=chars
        )


def get_video_duration(video_path: str) -> float:
    """
    获取视频时长（秒）
    """
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return float(result.stdout.strip())


def extract_audio_segment(video_path: str, start: float, duration: float, output_path: str):
    """
    提取视频片段的音频

    Args:
        video_path: 视频文件路径
        start: 起始时间（秒）
        duration: 时长（秒）
        output_path: 输出音频路径
    """
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start),
        "-i", video_path,
        "-t", str(duration),
        "-vn",  # 不要视频
        "-acodec", "pcm_s16le",  # 16-bit PCM
        "-ar", "16000",  # 16kHz 采样率
        "-ac", "1",  # 单声道
        output_path
    ]
    subprocess.run(cmd, capture_output=True, check=True)


CHUNK_ALGORITHM_VERSION = "boundary-guard-v2"


def boundary_guard(segment_length: float) -> float:
    """Seconds of audio context on each side of a nominal ASR segment.

    The guard moves a possible cut character away from both decoder edges.
    Without it fast speech can lose a final/first syllable exactly at 30 s.
    """
    length = float(segment_length)
    return round(min(1.0, max(0.20, min(length * 0.25, length * 0.08))), 3)


def _merge_chunk_duplicates(groups, boundaries=()):
    """Combine nominal chunk groups without erasing genuine rapid repeats."""
    entries = [
        (char, chunk)
        for chunk, group in enumerate(groups)
        for char in group
    ]
    entries.sort(key=lambda item: (float(item[0].start), float(item[0].end)))
    boundaries = [float(value) for value in boundaries]
    if not boundaries:
        return [char for char, _chunk in entries]
    merged = []
    for char, chunk in entries:
        if merged:
            prev, prev_chunk = merged[-1]
            overlap = min(float(prev.end), float(char.end)) - max(float(prev.start), float(char.start))
            shorter = max(1e-6, min(float(prev.end) - float(prev.start),
                                    float(char.end) - float(char.start)))
            prev_center = (float(prev.start) + float(prev.end)) / 2
            char_center = (float(char.start) + float(char.end)) / 2
            near_center = abs(prev_center - char_center)
            near_boundary = any(
                abs(prev_center - boundary) <= 0.20
                or abs(char_center - boundary) <= 0.20
                for boundary in boundaries
            )
            if (prev_chunk != chunk and char.char == prev.char and near_boundary
                    and (overlap / shorter >= 0.60 or near_center <= 0.03)):
                # Keep the copy that reaches farther into the trailing audio.
                if float(char.end) > float(prev.end):
                    merged[-1] = (char, chunk)
                continue
        merged.append((char, chunk))
    return [char for char, _chunk in merged]


@lru_cache(maxsize=1)
def _load_model(model_name: str):
    from funasr import AutoModel
    import torch
    device = "cuda" if torch.cuda.is_available() and os.getenv("VIDEOCUT_DEVICE") != "cpu" else "cpu"
    try:
        return AutoModel(model=model_name, device=device, disable_update=True)
    except RuntimeError:
        if device == "cpu":
            raise
        return AutoModel(model=model_name, device="cpu", disable_update=True)


def transcribe_video(video_path: str, segment_length: int = 30,
                     model_name: str = "paraformer-zh", on_progress=None,
                     hotword: str = "", checkpoint=None, *,
                     chunk_guard: float | None = None) -> TranscriptResult:
    """
    转录视频

    使用 30s 分段策略避免时间戳漂移。每段实际送入识别器的音频会在左右
    各多保留一小段上下文，识别结果只保留该段名义时间范围内的字，因此
    既不把交界处的字截断，也不会重复拼接相邻段。原始转写时间仍是原片时间。

    Args:
        video_path: 视频文件路径
        segment_length: 分段长度（秒），默认 30

    Returns:
        TranscriptResult 转录结果
    """
    # 获取视频时长
    duration = get_video_duration(video_path)
    console.print(f"视频时长: {duration:.1f}秒")

    # 加载模型
    console.print("⏳ 加载语音识别模型...")
    use_sense = model_name == "sensevoice"
    if use_sense:
        from .speech_tools import sensevoice, sense_segment
        model = sensevoice()
    else:
        model = _load_model(model_name)

    # 计算分段
    import math
    if segment_length <= 0:
        raise ValueError("识别分段长度必须大于零。")
    guard = boundary_guard(segment_length) if chunk_guard is None else float(chunk_guard)
    if guard < 0 or guard * 2 >= segment_length + 1e-6:
        raise ValueError("分段上下文长度无效。")
    num_segments = max(1, math.ceil(duration / segment_length))
    chunk_groups: List[List[CharTimestamp]] = [[] for _ in range(num_segments)]

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        console=console
    ) as progress:
        task = progress.add_task("正在转录...", total=num_segments)

        for i in range(num_segments):
            start = i * segment_length
            stop = min(duration, start + segment_length)
            seg_duration = min(segment_length, duration - start)

            if seg_duration < .04:
                break

            # The model sees a little context outside the nominal segment.
            # A lost first/last syllable is then away from the decoder edge.
            audio_start = max(0.0, start - guard)
            audio_stop = min(duration, stop + guard)
            audio_duration = max(0.0, audio_stop - audio_start)

            part = checkpoint / f"{i}.json" if checkpoint else None
            if part and part.is_file():
                try:
                    saved = json.loads(part.read_text(encoding="utf-8"))
                    chars = [CharTimestamp(**c) for c in saved["chars"]]
                    if (saved.get("algorithm") != CHUNK_ALGORITHM_VERSION
                            or saved.get("range") != [start, seg_duration]
                            or saved.get("audio_range") != [audio_start, audio_duration]
                            or any(not start - 0.002 <= c.start < stop - 1e-6 for c in chars)):
                        raise ValueError()
                    chunk_groups[i] = list(chars)
                    progress.update(task, advance=1)
                    continue
                except (ValueError, KeyError, TypeError, OSError):
                    pass
            # 提取带上下文的音频段
            temp_dir = tempfile.TemporaryDirectory(prefix="videocut_audio_")
            wav_path = str(Path(temp_dir.name) / f"segment_{i}.wav")

            # FunASR 转录
            chunk_chars = []
            try:
                extract_audio_segment(video_path, audio_start, audio_duration, wav_path)
                import wave
                with wave.open(wav_path) as pcm:
                    if pcm.getnframes() < 400:
                        continue
                gen_kwargs = dict(
                    input=wav_path,
                    return_raw_text=True,
                    timestamp_granularity="character",
                )
                if hotword and hotword.strip():
                    gen_kwargs["hotword"] = hotword.strip()
                if use_sense:
                    recognized = sense_segment(model, wav_path, audio_start, audio_duration)
                    result = []
                else:
                    result = model.generate(**gen_kwargs)
                    recognized = []

                # 解析结果
                for item in result:
                    if "timestamp" in item and "text" in item:
                        text = item["text"].replace(" ", "")
                        timestamps = item["timestamp"]

                        for j, (char, ts) in enumerate(zip(text, timestamps)):
                            if j < len(timestamps):
                                recognized.append(CharTimestamp(
                                    char=char,
                                    start=round(audio_start + ts[0] / 1000, 3),
                                    end=round(audio_start + ts[1] / 1000, 3)
                                ))

                # Keep only the nominal segment.  Characters in the guard
                # belong to the adjacent segment and are intentionally dropped
                # here; the other decoder pass has them far from its edge.
                chunk_chars = [c for c in recognized
                               if start - 0.002 <= c.start < stop - 1e-6
                               and c.end > c.start]
                chunk_groups[i] = list(chunk_chars)

            finally:
                # 清理临时文件
                if os.path.exists(wav_path):
                    os.remove(wav_path)
                temp_dir.cleanup()

            if part:
                from .pipeline import write_json
                write_json(part, {
                    "algorithm": CHUNK_ALGORITHM_VERSION,
                    "range": [start, seg_duration],
                    "audio_range": [audio_start, audio_duration],
                    "chars": [asdict(c) for c in chunk_chars],
                })
            progress.update(task, advance=1)
            if on_progress:
                on_progress((i + 1) / num_segments)

    # A timestamp jitter at a segment boundary can place the same character in
    # both passes.  Remove only coincident same-character duplicates; true
    # consecutive repetitions have distinct intervals and stay intact.
    all_chars = _merge_chunk_duplicates(
        chunk_groups, [index * segment_length for index in range(1, num_segments)])
    # 构建完整文本
    full_text = "".join(c.char for c in all_chars)

    console.print(f"[green]✓ 转录完成，共 {len(full_text)} 字[/green]")

    return TranscriptResult(
        video_file=video_path,
        full_text=full_text,
        duration=duration,
        chars=all_chars
    )


def source_digest(video_path):
    digest = hashlib.sha256()
    with open(video_path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_model_name(model):
    from .runtime import application_root
    if model == "paraformer-zh":
        # Known default FunASR alias: use already downloaded weights directly,
        # avoiding a hub metadata request on every local run.
        cache_root = Path(os.environ.get("MODELSCOPE_CACHE", str(Path.home() / ".cache" / "modelscope")))
        name = "speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
        for candidate in (application_root() / "models" / model, cache_root / "models" / ("iic--" + name) / "snapshots" / "master",
                          cache_root / "hub" / "models" / "iic" / name,
                          cache_root / "hub" / "iic" / name):
            if (candidate / "model.pt").is_file() and (candidate / "config.yaml").is_file():
                return str(candidate.resolve())
    return model


def recognition_config(config=None):
    config = dict(config or {})
    if set(config) - {"model_name", "segment_length", "model_revision", "hotword"}:
        raise ValueError("存在不支持的语音识别配置。")
    # A local model directory identifies its actual weights as well as its name.
    model = resolve_model_name(str(config.get("model_name", "paraformer-zh")))
    model_path = Path(model)
    local_version = None
    if model_path.is_dir():
        weights = model_path / "model.pt"
        if weights.exists():
            stat = weights.stat()
            local_version = [stat.st_size, stat.st_mtime_ns]
    try:
        version = importlib.metadata.version("funasr")
    except importlib.metadata.PackageNotFoundError:
        version = "unavailable"
    # Revision is metadata for cache invalidation, passed to supported backends
    # by the adapter; the current backend supports only its installed default.
    if config.get("model_revision"):
        raise ValueError("当前 FunASR 适配器暂不支持指定模型版本。")
    hotword = " ".join(str(config.get("hotword") or "").split())
    result = {"backend": "funasr", "model_name": model,
              "segment_length": int(config.get("segment_length", 30)),
              "chunk_algorithm": CHUNK_ALGORITHM_VERSION,
              "chunk_guard": boundary_guard(int(config.get("segment_length", 30))),
              "hotwords_supported": True,
              "funasr_version": version, "local_weights": local_version,
              "adapter_version": 4}
    if model == "sensevoice":
        from .speech_tools import assets
        weights = assets("sensevoice") / "model.int8.onnx"
        meta = [weights.stat().st_size, weights.stat().st_mtime_ns] if weights.is_file() else None
        # SenseVoice has no hotword input. Do not fail the local edit entry:
        # report that it cannot take hotwords and let the local term reviewer
        # offer context-checked suggestions after recognition.
        result.update(backend="sensevoice", local_weights=meta,
                      hotwords_supported=False)
    if hotword:
        result["hotword"] = hotword
    return result


def validate_transcript(transcript):
    import math
    if not math.isfinite(transcript.duration) or transcript.duration <= 0:
        raise ValueError("识别结果时长无效。")
    previous = -1.0
    for char in transcript.chars:
        if (not char.char or not math.isfinite(char.start) or not math.isfinite(char.end)
                or char.start < 0 or char.end <= char.start
                or char.start < previous or char.end > transcript.duration + 0.05):
            raise ValueError("识别结果包含无效的逐字时间戳。")
        previous = char.start
    if transcript.full_text != "".join(c.char for c in transcript.chars):
        raise ValueError("识别文本与逐字结果不一致。")


def transcribe_with_cache(video_path: str, *, cache_dir=None, config=None,
                          on_event=None, recognizer=None, local_only=False) -> TranscriptResult:
    """Content/config-addressed cache. Unverified legacy JSON is never trusted."""
    video_path = Path(video_path).resolve()
    settings = recognition_config(config)
    if settings["segment_length"] <= 0:
        raise ValueError("识别分段长度必须大于零。")
    source_hash = source_digest(video_path)
    config_hash = hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
    directory = Path(cache_dir) if cache_dir else video_path.parent / ".videocut-cache"
    directory.mkdir(parents=True, exist_ok=True)
    # Keep cache filenames well under Windows MAX_PATH; full SHA-256 and
    # configuration are still verified inside the JSON payload.
    json_path = directory / f"{source_hash[:24]}_{config_hash[:24]}.transcript.json"
    legacy_path = directory / f"{source_hash}_{config_hash}.transcript.json"
    read_path = None
    for candidate in (json_path, legacy_path):
        try:
            if candidate.exists():
                read_path = candidate
                break
        except OSError:
            continue
    if read_path is not None:
        try:
            data = json.loads(read_path.read_text(encoding="utf-8"))
            if (data["schema_version"] != 2 or data["source_sha256"] != source_hash
                    or data["configuration"] != settings or data["complete"] is not True):
                raise ValueError("缓存身份不匹配")
            raw = data["transcript"]
            result = TranscriptResult(str(video_path), raw["full_text"],
                                      raw["duration"], [CharTimestamp(**c) for c in raw["chars"]])
            validate_transcript(result)
            if on_event:
                on_event("cache_hit", str(read_path))
            return result
        except (ValueError, KeyError, TypeError, OSError):
            if on_event:
                on_event("cache_invalid", str(read_path))
    if on_event:
        on_event("recognizing", "正在识别语音，首次准备模型可能需要较长时间。")
    if local_only and settings["backend"] != "sensevoice":
        path = Path(settings['model_name'])
        if not ((path / 'config.yaml').is_file() and (path / 'model.pt').is_file()):
            raise ValueError('本地识别模型尚未准备好。请将完整模型目录放入工具目录下的 models/paraformer-zh。')
    recognize = recognizer or transcribe_video
    rec_kwargs = dict(segment_length=settings["segment_length"],
                      model_name=settings["model_name"])
    if settings.get("hotword"):
        rec_kwargs["hotword"] = settings["hotword"]
    if recognizer is None:
        rec_kwargs["checkpoint"] = directory / (source_hash[:24] + config_hash[:24] + ".parts")
    result = recognize(str(video_path), **rec_kwargs)
    validate_transcript(result)
    payload = dict(schema_version=2, source_sha256=source_hash, configuration=settings,
                   complete=True, transcript=result.to_dict())
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                     prefix="vc", suffix=".tmp", delete=False) as temporary:
        temp_path = Path(temporary.name)
        json.dump(payload, temporary, ensure_ascii=False, indent=2)
    try:
        os.replace(temp_path, json_path)
    finally:
        temp_path.unlink(missing_ok=True)
    if on_event:
        on_event("cache_saved", str(json_path))
    return result


if __name__ == "__main__":
    # 测试
    import sys
    if len(sys.argv) > 1:
        video = sys.argv[1]
        result = transcribe_with_cache(video)
        print(f"\n完整文本:\n{result.full_text[:200]}...")
        print(f"\n前10个字符时间戳:")
        for c in result.chars[:10]:
            print(f"  {c.char}: {c.start:.2f}s - {c.end:.2f}s")
