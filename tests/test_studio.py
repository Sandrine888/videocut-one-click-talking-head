import base64
import json
from pathlib import Path
from threading import Event

import pytest

from videocut import pipeline, review_tools, speech_tools, transcribe, updates
from videocut.jobs import JobManager, BusyError


def test_queue_fifo_and_failure_isolation(tmp_path):
    gate = Event()
    order = []
    def runner(opts, **kwargs):
        order.append(opts.video)
        gate.wait(3)
        if opts.video == "a":
            raise ValueError("test")
        return {}
    manager = JobManager(tmp_path, runner=runner)
    try:
        first = manager.start(pipeline.GenerateOptions("a"))
        second = manager.start(pipeline.GenerateOptions("b"), enqueue=True, request_key="b")
        assert manager.start(pipeline.GenerateOptions("b"), enqueue=True, request_key="b") == second
        with pytest.raises(BusyError):
            manager.delete_job(second["task_id"])
    finally:
        gate.set()
        manager.close()
    assert order == ["a","b"]
    assert manager.snapshot(first["task_id"])["status"] == "failed"
    assert manager.snapshot(second["task_id"])["status"] == "completed"


def test_restart_resumes_local_only(tmp_path):
    from dataclasses import asdict
    src = tmp_path/"video.mp4"
    src.touch()
    for i, mode in enumerate(("quick","advanced")):
        task = str(i)*32
        options = pipeline.GenerateOptions(str(src), str(tmp_path/"results"), mode=mode)
        pipeline.write_json(tmp_path/"jobs"/(task+".json"),
            dict(status="running", task_id=task, resume_version=1,
                 options=asdict(options), created_at=0, events=[]))
        (tmp_path/"results"/task).mkdir(parents=True)
    started = []
    def runner(opts, **kwargs):
        started.append(opts.mode)
        return {}
    manager = JobManager(tmp_path, runner=runner)
    manager.close()
    assert started == ["quick"]
    assert manager.snapshot("1"*32)["status"] == "failed"


def test_model_diff_is_homophone_only(monkeypatch):
    pytest.importorskip("pypinyin")
    values = ["是实","日期","数字1","不行","知道","真是"]
    proposed = ["事实","日记","数字2","步行","知道了","真实"]
    def ask(client, prompt, limit):
        assert "start" not in prompt and "end" not in prompt
        return json.dumps([dict(index=i,text=t) for i,t in enumerate(proposed,1)])
    monkeypatch.setattr(review_tools.advanced, "configured_client", lambda:None)
    monkeypatch.setattr(review_tools.advanced, "ask", ask)
    result = review_tools.corrections([dict(index=i,text=t,start=0,end=1) for i,t in enumerate(values,1)])
    assert [e["index"] for e in result] == [1]


def test_contextual_term_change_requires_a_supported_term(monkeypatch):
    cases = [
        ("时间对完成走访", "实践队完成走访", True),
        ("时间到了", "实践到了", False),
        ("时间对", "实践对", False),
    ]
    for before, after, accepted in cases:
        monkeypatch.setattr(review_tools.advanced, "configured_client", lambda: None)
        monkeypatch.setattr(review_tools.advanced, "ask", lambda *a, after=after:
                            json.dumps([dict(index=1, text=after)]))
        result = review_tools.corrections([
            dict(index=1, text=before, start=0.3, end=1.8)])
        assert bool(result) is accepted, (before, after, result)
        if accepted:
            assert result[0]["context_term"] == "实践队"
            assert result[0]["start"] == 0.3 and result[0]["end"] == 1.8
            assert "时间对" in result[0]["sentence"]


def test_punctuation_preserves_timestamps(monkeypatch):
    chars = [transcribe.CharTimestamp(c,i,i+1) for i,c in enumerate("你好")]
    src = transcribe.TranscriptResult("a","你好",2,chars)
    monkeypatch.setattr(speech_tools,"predict",lambda tokens: (["_","？"],"test"))
    out, report = speech_tools.punctuate(src)
    assert out.full_text == "你好？" and out.chars[:2] == chars and report["inserted"] == 1
    assert src.full_text == "你好"


def test_checkpoint_after_failure(tmp_path,monkeypatch):
    import wave
    calls=[]
    class Model:
        def generate(self,**kw):
            calls.append(Path(kw["input"]).name)
            if len(calls)==2:
                raise ValueError("interrupted")
            # Speech is well inside each nominal 30 s window; the guard around
            # the cut is not retained by design.
            return [dict(text="字",timestamp=[[1000,1200]])]
    def audio(src,start,duration,out):
        with wave.open(out,"wb") as f:
            f.setparams((1,2,16000,0,"NONE",""))
            f.writeframes(bytes(32000))
    monkeypatch.setattr(transcribe,"get_video_duration",lambda path:60.028)
    monkeypatch.setattr(transcribe,"_load_model",lambda name: Model())
    monkeypatch.setattr(transcribe,"extract_audio_segment",audio)
    with pytest.raises(ValueError,match="interrupted"):
        transcribe.transcribe_video("a",checkpoint=tmp_path)
    assert transcribe.transcribe_video("a",checkpoint=tmp_path).full_text=="字字"
    assert calls==["segment_0.wav","segment_1.wav","segment_1.wav"]


def test_updates_verify_signature_and_reject_tamper():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.exceptions import InvalidSignature
    key=Ed25519PrivateKey.generate()
    public=base64.b64encode(key.public_key().public_bytes_raw())
    data=json.dumps(dict(version=55,lite=True)).encode()
    envelope=dict(payload=base64.b64encode(data),signature=base64.b64encode(key.sign(data)))
    assert updates.verify(envelope,public)["version"]==55
    envelope["payload"]=base64.b64encode(b"{}")
    with pytest.raises(InvalidSignature):
        updates.verify(envelope,public)


def test_benchmark_uses_nearest_rank():
    from scripts.benchmark import summary
    report=summary([dict(machine="m",ok=True,elapsed=i) for i in range(1,11)]+[dict(machine="m",ok=False)])
    assert report["p90_seconds"]==9 and report["success"]==10 and report["runs"]==11

def test_no_truncation_after_500_cues():
    from videocut import subtitle_segmentation as c
    policy = c.SubtitlePolicy.from_template()
    atoms = [c._Atom("好", i, i+.8, "cjk", i, i+1) for i in range(520)]
    result = c._refine_cues(atoms, [(i,i+1,"好。") for i in range(520)], policy)
    assert len(result) == 520 and result[-1].char_to == 520


def test_unwrappable_short_cue_stays_separate(monkeypatch):
    from videocut import subtitle_segmentation as c
    policy = c.SubtitlePolicy.from_template()
    cues = [c.SubtitleCue(1,0,2,"前面的话，",["前面的话，"],5),
            c.SubtitleCue(2,2,3,"末尾。",["末尾。"],3)]
    monkeypatch.setattr(c,"wrap_text",lambda *a:None)
    assert len(c._merge_short_cues(cues,policy)) == 2


def test_chunk_dedupe_keeps_same_chunk_rapid_repetition():
    from videocut.transcribe import CharTimestamp, _merge_chunk_duplicates

    # Both 好 come from the same decoder chunk: they are a real rapid reply,
    # not the same syllable seen twice at a chunk seam.
    same_chunk = [CharTimestamp("好", 29.90, 30.10), CharTimestamp("好", 29.92, 30.12)]
    assert len(_merge_chunk_duplicates([same_chunk, []], [30.0])) == 2
    # The same pair across two nominal chunks is the seam-duplicate case.
    assert len(_merge_chunk_duplicates(
        [[CharTimestamp("好", 29.90, 30.10)], [CharTimestamp("好", 29.91, 30.11)]],
        [30.0])) == 1


def test_chunk_guard_recovers_boundary_characters_once(tmp_path, monkeypatch):
    calls, ranges = [], []

    class Model:
        def generate(self, **kw):
            name = Path(kw["input"]).name
            calls.append(name)
            if name == "segment_0.wav":
                return [dict(text="甲乙", timestamp=[[29900, 30000], [30100, 30200]])]
            return [dict(text="甲乙", timestamp=[[900, 1000], [1100, 1200]])]

    def audio(src, start, duration, out):
        import wave
        ranges.append((round(start, 3), round(duration, 3)))
        with wave.open(out, "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(bytes(32000))

    monkeypatch.setattr(transcribe, "get_video_duration", lambda path: 45.0)
    monkeypatch.setattr(transcribe, "_load_model", lambda name: Model())
    monkeypatch.setattr(transcribe, "extract_audio_segment", audio)
    result = transcribe.transcribe_video("a", checkpoint=tmp_path)
    assert calls == ["segment_0.wav", "segment_1.wav"]
    assert ranges == [(0.0, 31.0), (29.0, 16.0)]
    assert result.full_text == "甲乙"
    assert [round(c.start, 3) for c in result.chars] == [29.9, 30.1]


def test_recognition_config_records_guard_and_sensevoice_hotword_limit(monkeypatch):
    config = transcribe.recognition_config({})
    assert config["chunk_algorithm"] == transcribe.CHUNK_ALGORITHM_VERSION
    assert config["chunk_guard"] > 0 and config["hotwords_supported"] is True
    sensed = transcribe.recognition_config({
        "model_name": "sensevoice", "hotword": "实践队"})
    assert sensed["backend"] == "sensevoice"
    assert sensed["hotwords_supported"] is False


def test_speaker_clustering_leaves_ambiguous_speakers_unknown_and_allows_relabel():
    from videocut.studio import cluster_speakers
    rows = cluster_speakers([[1, 0], [.99, .1], None, [0, 1], [.98, .2]],
                            labels={"说话人1": "张三"})
    assert rows[0]["label"] == rows[1]["label"] == rows[4]["label"] == "张三"
    assert rows[2]["label"] == "待确认" and rows[3]["label"] == "待确认"
    assert rows[2]["needs_review"] and rows[3]["needs_review"]
