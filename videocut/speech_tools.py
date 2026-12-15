"""Local inference. Use only pre-installed models and retain the original timeline."""
from dataclasses import replace
from functools import lru_cache
import os
import re
import wave

from .runtime import application_root


def assets(name):
    return application_root() / "models" / name


def available():
    return dict(lite=not (assets("paraformer-zh") / "model.pt").is_file() and
                (assets("sensevoice")/"model.int8.onnx").is_file(),
                speakers=(application_root()/"models"/"speaker.onnx").is_file(),
                punctuation=(assets("ct-punc") / "model.int8.onnx").is_file(),
                sensevoice=all((assets("sensevoice") / f).is_file()
                               for f in ("model.int8.onnx", "tokens.txt")))


@lru_cache(maxsize=2)
def punctuation_session(cpu):
    import onnxruntime as ort
    opt = ort.SessionOptions()
    opt.enable_mem_pattern = False
    opt.intra_op_num_threads = 3
    opt.log_severity_level = 3
    providers = ["CPUExecutionProvider"]
    if not cpu:
        for name in ("CUDAExecutionProvider", "DmlExecutionProvider"):
            if name in ort.get_available_providers():
                providers.insert(0, name)
                break
    session = ort.InferenceSession(str(assets("ct-punc") / "model.int8.onnx"), opt, providers=providers)
    meta = session.get_modelmeta().custom_metadata_map
    vocab = {v:i for i,v in enumerate(meta["tokens"].split("|"))}
    return session, vocab, meta["punctuations"].split("|")


def predict(tokens):
    import numpy as np
    def run(cpu):
        session, vocab, marks = punctuation_session(cpu)
        ids = [vocab.get(t.lower(), vocab["<unk>"]) for t in tokens]
        logits = session.run(None, {"inputs":np.asarray([ids], np.int32),
                                   "text_lengths":np.asarray([len(ids)], np.int32)})[0]
        return [marks[i] for i in logits[0].argmax(-1)], session.get_providers()[0]
    if os.getenv("VIDEOCUT_DEVICE") != "cpu":
        try:
            return run(False)
        except Exception:
            pass
    return run(True)


def punctuate(transcript):
    # Only insert marks. The speech characters keep every original timestamp.
    text = transcript.full_text
    matches = list(re.finditer(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]", text))
    additions, provider = {}, "none"
    for i in range(0, len(matches), 120):
        window = matches[max(0, i-16):i+136]
        marks, provider = predict([m.group() for m in window])
        skip = min(16, i)
        for match, mark in list(zip(window, marks))[skip:skip+120]:
            pos = match.end()
            if mark in "，。？、" and (pos == len(text) or text[pos].isalnum()):
                additions[pos] = mark
    chars = []
    for i, char in enumerate(transcript.chars, 1):
        chars.append(char)
        if i in additions:
            chars.append(replace(char, char=additions[i], start=max(char.start, char.end-.001)))
    return replace(transcript, chars=chars, full_text="".join(c.char for c in chars)), dict(
        provider=provider, inserted=len(additions))


@lru_cache(maxsize=1)
def sensevoice():
    import sherpa_onnx
    root = assets("sensevoice")
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(root/"model.int8.onnx"), tokens=str(root/"tokens.txt"), num_threads=4, language="zh")


def sense_segment(recognizer, wav_path, start, duration):
    import numpy as np
    from .transcribe import CharTimestamp
    stream = recognizer.create_stream()
    with wave.open(wav_path) as wav:
        samples = np.frombuffer(wav.readframes(wav.getnframes()), np.int16).astype(np.float32)
    stream.accept_waveform(16000, samples/32768)
    recognizer.decode_stream(stream)
    tokens, times = stream.result.tokens, stream.result.timestamps
    if len(tokens) != len(times):
        raise ValueError("SenseVoice 缺少逐字时间戳，请切换识别模型。")
    out = []
    for i, (token, t) in enumerate(zip(tokens, times)):
        token = token.replace("▁", "").strip()
        if not token or token.startswith("<|") or t >= duration:
            continue
        stop = min(duration, times[i+1] if i+1 < len(times) else t+.24, t+.55)
        delta = (stop-t)/len(token)
        for j, char in enumerate(token):
            a, b = round(start+t+j*delta, 3), round(start+t+(j+1)*delta, 3)
            if b > a:
                out.append(CharTimestamp(char,a,b))
    return out
