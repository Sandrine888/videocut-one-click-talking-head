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


# ---------------------------------------------------------------- 06a/06b 配乐
def test_track_catalog_has_three_source_declared_tracks():
    from videocut.studio import TRACKS, TRACK_IDS
    assert list(TRACK_IDS) == ["bright", "calm", "restrained"]
    assert len(TRACKS) == 3
    for track in TRACKS:
        assert {"id", "label", "note", "rms_db", "chords", "pattern"} <= track.keys()
        assert -40 <= track["rms_db"] <= -18
    # 06b 交付要求：首批轻快/舒缓/克制各一首，来源/可分发方式须声明
    assert [t["label"] for t in TRACKS] == ["轻快", "舒缓", "克制"]
    import videocut.studio as studio
    assert "无任何第三方素材" in studio.score.__doc__


def test_score_is_seamless_and_normalized(tmp_path):
    import wave
    import numpy as np
    from videocut.studio import score
    path = tmp_path / "loop.wav"
    score(path, "calm", seconds=8)
    with wave.open(str(path)) as wav:
        assert wav.getnchannels() == 1 and wav.getframerate() == 48000
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(float)
    rms = float(np.sqrt((data ** 2).mean())) / 32768
    assert 0.02 < rms < 0.2  # ≈-33..-14 dBFS，旧版 *1150 峰值方案只有 ~-39 LUFS
    jump = abs(data[0] - data[-1]) / (np.abs(data).max() + 1e-9)
    assert jump < 0.02  # 首尾样本连续，循环处无爆音


def test_score_rejects_unknown_track():
    from videocut.studio import score
    with pytest.raises(ValueError, match="未知曲目"):
        score("x.wav", "nope")


def test_music_settings_normalizes_bool_and_dict():
    from videocut.studio import music_settings
    assert music_settings(False) == dict(enabled=False, track="bright",
                                         volume=0.0, gain_db=None)
    on = music_settings(True)
    assert on["enabled"] and on["gain_db"] == 0.0
    half = music_settings(dict(track="calm", volume=0.5))
    assert half["track"] == "calm" and abs(half["gain_db"] + 6.02) < 0.01
    assert music_settings(dict(volume=0))["enabled"] is False  # 0=关闭
    assert music_settings(dict(enabled=False, volume=1))["enabled"] is False
    for bad in ("loud", 3, dict(track="x"), dict(volume=True), dict(volume=2)):
        with pytest.raises(ValueError):
            music_settings(bad)


def test_music_graph_is_shared_and_ordered():
    from videocut.studio import music_graph, music_settings
    graph = music_graph(10, ["afftdn=nr=6", "loudnorm=I=-16"], music_settings(dict(volume=0.5)))
    voice, bg, tail = graph.split(";")
    assert voice.startswith("[0:a]afftdn=nr=6,loudnorm=I=-16")  # 人声降噪/响度先于混音
    assert "normalize=0" in tail and "alimiter" in tail
    assert f"volume={music_settings(dict(volume=0.5))['gain_db']:.2f}dB" in bg
    assert "afade=t=in" in bg and "afade=t=out" in bg
    silent = music_graph(2, [], music_settings(True), voice_label="0:a:0")
    assert silent.startswith("[0:a:0]anull")


# ---------------------------------------------------------------- 16 卡片
def test_cards_meta_reports_offset_and_card_times(tmp_path):
    from videocut.render import effects as fx
    from videocut.studio import cards
    segs = [dict(index=1, start=0.0, end=5.0, text="第一段内容。"),
            dict(index=2, start=5.0, end=10.0, text="第二段内容。")]
    asset = fx.render_ass(segs, out_path=tmp_path / "base.ass")
    cards(asset, "0:00 开场\n0:06 要点", 10.0, tmp_path, shift_ms=1200)
    meta = json.loads((tmp_path / "cards_meta.json").read_text(encoding="utf-8"))
    assert meta["offset_ms"] == 1200 and len(meta["cards"]) == 2
    assert meta["cards"][0] == dict(label="开场", start_ms=0, end_ms=1200)
    assert meta["cards"][1]["start_ms"] == 7200  # 6s 章节 + 片头 1.2s 偏移
    for card in meta["cards"]:
        assert card["end_ms"] - card["start_ms"] <= 1200  # ~1.2s 片头卡保持


def test_cards_support_fractional_mapped_chapter_times(tmp_path):
    from videocut.render import effects as fx
    from videocut.studio import cards
    segs = [dict(index=1, start=0.0, end=5.0, text="第一段内容。")]
    asset = fx.render_ass(segs, out_path=tmp_path / "base.ass")
    cards(asset, "00:07.733 第一部分", 26.2, tmp_path, shift_ms=1200)
    meta = json.loads((tmp_path / "cards_meta.json").read_text(encoding="utf-8"))
    assert meta["cards"][0]["start_ms"] == 8933
    assert meta["cards"][0]["label"] == "第一部分"


def test_cards_can_keep_already_shifted_subtitle_events(tmp_path):
    import pysubs2
    from videocut.render import effects as fx
    from videocut.studio import cards
    segs = [dict(index=1, start=1.4, end=2.0, text="已含偏移的字幕。")]
    asset = fx.render_ass(segs, out_path=tmp_path / "base.ass")
    cards(asset, "0:00 开场\n0:06 要点", 10.0, tmp_path, shift_ms=1200,
          shift_existing=False)
    subs = pysubs2.load(str(tmp_path / "chapters.ass"), encoding="utf-8")
    body = [e for e in subs if e.style != "Chapter"]
    assert len(body) == 1 and body[0].start == 1400 and body[0].end == 2000
    meta = json.loads((tmp_path / "cards_meta.json").read_text(encoding="utf-8"))
    assert meta["cards"][0]["start_ms"] == 0
    assert meta["cards"][1]["start_ms"] == 7200


def test_summary_cards_are_static_one_line_and_editable(tmp_path):
    import pysubs2
    from videocut.render import effects as fx
    from videocut.studio import summary_cards
    segs = [dict(index=1, start=0.0, end=5.0, text="第一段内容。")]
    asset = fx.render_ass(segs, out_path=tmp_path / "base.ass")
    result = summary_cards(asset, [
        dict(text="核心结论一句话", start=4.9, duration_ms=1500),
        dict(text="用户关闭的卡", start=6.0, enabled=False),
    ], tmp_path, shift_ms=1200)
    subs = pysubs2.load(str(result["ass"]), encoding="utf-8")
    events = [e for e in subs if e.style == "Summary"]
    assert len(events) == 1  # enabled=False 不渲染
    assert events[0].start == 6100 and events[0].end == 7600
    assert "\\fad" not in events[0].text and "\\t(" not in events[0].text  # 静态
    assert events[0].layer > max(e.layer for e in subs if e.style == "Default")  # 不露底
    assert [m["status"] for m in result["meta"]] == ["placed", "disabled"]
    assert (tmp_path / "summaries_meta.json").is_file()
    with pytest.raises(ValueError, match="单行"):
        summary_cards(asset, [dict(text="太" .join(["长"]) * 25 + "！" * 30, start=1)], tmp_path)


def test_card_placement_conservative_fallback():
    from videocut.framing import card_placement
    assert card_placement([], 1080, 1920, 300, 80)["status"] == "fallback"
    assert card_placement(None, 1080, 1920, 300, 80, preferred="left")["position"] == "left"
    faces = [[(0.0, 0.0, 1.0, 0.95)]]  # 全遮脸：必须报位置不足而不是硬放
    assert card_placement(faces, 1080, 1920, 900, 300)["status"] == "insufficient"
    faces = [[(0.35, 0.10, 0.65, 0.40)]]
    slot = card_placement(faces, 1080, 1920, 300, 80)
    assert slot["status"] == "placed" and slot["y"] > 0.40 * 1920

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

# ---------------------------------------------------------------- 进阶版
def test_summary_cards_slide_is_opt_in(tmp_path):
    import pysubs2
    from videocut.render import effects as fx
    from videocut.studio import summary_cards
    segs = [dict(index=1, start=0.0, end=5.0, text="第一段内容。")]
    asset = fx.render_ass(segs, out_path=tmp_path / "base.ass")
    static = summary_cards(asset, [dict(text="滑入卡", start=4.9)], tmp_path)
    subs = pysubs2.load(str(static["ass"]), encoding="utf-8")
    ev = [e for e in subs if e.style == "Summary"][0]
    assert "\\move" not in ev.text and r"\pos(" in ev.text  # 静态卡只 pos
    assert ev.end - ev.start == 1600  # 基础版默认停留
    moved = summary_cards(asset, [dict(text="滑入卡", start=4.9, duration_ms=2600)],
                          tmp_path, anim_ms=300)
    subs = pysubs2.load(str(moved["ass"]), encoding="utf-8")
    ev = [e for e in subs if e.style == "Summary"][0]
    assert r"\move(" in ev.text and r"\fad(300,200)" in ev.text
    assert r"\pos(" not in ev.text  # 动态卡只 move，避免 libass 定位指令冲突
    assert ev.end - ev.start == 2600
    assert [m["slide_ms"] for m in moved["meta"]] == [300]
    assert [m["slide_ms"] for m in static["meta"]] == [0]


def test_summary_cards_effective_meta_and_defaults(tmp_path):
    import pysubs2
    from videocut.render import effects as fx
    from videocut.studio import summary_cards
    segs = [dict(index=1, start=0.0, end=5.0, text="第一段内容。")]
    asset = fx.render_ass(segs, out_path=tmp_path / "base2.ass")
    # 请求 900ms 必须回报钳制后的有效值 600，不能与实际画面不一致
    result = summary_cards(asset, [dict(text="长动画卡", start=1.0)],
                           tmp_path, anim_ms=900)
    meta = result["meta"][0]
    assert meta["slide_ms"] == 600
    assert meta["duration_ms"] == 2500  # 进阶滑入卡默认停留 2.5s
    # 短卡片（<800ms）开滑入：拒绝输入，而不是生成比卡片更长的动画
    for tiny in (100, 300):
        with pytest.raises(ValueError, match="800"):
            summary_cards(asset, [dict(text="极短卡", start=1.0, duration_ms=tiny)],
                          tmp_path / "s", anim_ms=600)
    # 恰好 800ms：滑入按 1/3 封顶为 266ms，加 200ms 淡出仍不吞卡
    edge = summary_cards(asset, [dict(text="边界卡", start=1.0, duration_ms=800)],
                         tmp_path / "e", anim_ms=900)
    assert edge["meta"][0]["slide_ms"] == 266
    subs = pysubs2.load(str(edge["ass"]), encoding="utf-8")
    ev = [e for e in subs if e.style == "Summary"][0]
    assert r"\move(" in ev.text and rf"\fad(266,200)" in ev.text
    assert ev.end - ev.start == 800 and 266 + 200 < 800


def test_tracking_multi_face_modes():
    from videocut.framing import tracking
    # 每帧两大一小脸：默认拒绝，allow_multi 取主导主体跟踪
    frames = [[(0.1, 0.1, 0.3, 0.3), (0.5, 0.1, 0.7, 0.3), (0.8, 0.1, 0.85, 0.15)]
              for _ in range(3)]
    assert tracking(frames, 1080, 608)[1] == "multiple_faces"
    path, status = tracking(frames, 1080, 608, allow_multi=True)
    assert status == "tracked_multi" and len(path) == 3


def test_tracking_multi_identity_lock():
    """核验清单 #3：检测框大小交替波动不得反复换人；往复横跳回退安全画幅。"""
    from videocut.framing import tracking
    a = (0.05, 0.10, 0.35, 0.40)
    b = (0.55, 0.10, 0.85, 0.40)
    frames = [[a, (b[0], b[1], b[2] + .006, b[3] + .006)] if i % 2 == 0
              else [(a[0] - .006, a[1], a[2], a[3] + .006), b] for i in range(8)]
    path, status = tracking(frames, 1080, 608, allow_multi=True)
    assert status == "tracked_multi"
    xs = [x for _, x in path]
    assert max(xs) - min(xs) < 608 * .05  # 旧实现这里会 80/296 来回翻
    # 相近大小交替占主导同样不跳
    f2 = [[a, (b[0], b[1], b[2] + .01, b[3] + .01)] if i % 2 == 0
          else [(a[0] - .01, a[1], a[2], a[3] + .01), b] for i in range(8)]
    xs2 = [x for _, x in tracking(f2, 1080, 608, allow_multi=True)[0]]
    assert xs2 and max(xs2) - min(xs2) < 608 * .05
    # 主体离开：滞回后一次性平移可接受，但绝不允许往复跳动
    leave = [[a, b], [a, b], [a, b], [b], [b], [b], [b]]
    path3, status3 = tracking(leave, 1080, 608, allow_multi=True)
    assert status3 in ("tracked_multi", "abrupt_motion")
    if status3 == "tracked_multi":
        diffs = [path3[i][1] - path3[i - 1][1] for i in range(1, len(path3))]
        assert sum(1 for x, y in zip(diffs, diffs[1:])
                   if x * y < 0 and min(abs(x), abs(y)) > 60.8) < 3
    # 大幅往复振荡：判为不稳定，交回调用方回退 pad
    osc = [[(0.22, 0.1, 0.52, 0.3)], [(0.5, 0.1, 0.8, 0.3)]] * 4
    assert tracking(osc, 1080, 608)[1] == "unstable_track"


def test_tracking_low_coverage_no_ghost_boxes():
    """进阶复核 #1：持续丢检不得沿用旧框充数，真实检测覆盖率单独统计。"""
    from videocut.framing import tracking
    a = (0.10, 0.10, 0.40, 0.45)
    b = (0.55, 0.10, 0.85, 0.45)
    # 只首帧有两张脸、其后 17 个采样全空：必须 low_coverage 且零轨迹点
    path, status = tracking([[a, b]] + [[]] * 17, 1080, 608, allow_multi=True)
    assert status == "low_coverage" and path == []
    # 主体中途离开：沿用窗口封顶，绝不把空样本补满成整段轨迹
    path2, status2 = tracking([[a]] * 6 + [[]] * 12, 1080, 608)
    assert status2 == "low_coverage" and len(path2) <= 6
    # 短暂遮挡 2 个采样后重新出现：允许有限保持，仍判 tracked
    frames = [[(0.2, 0.1, 0.5, 0.4)]] * 6 + [[], []] + [[(0.3, 0.1, 0.6, 0.4)]] * 10
    path3, status3 = tracking(frames, 1080, 608)
    assert status3 == "tracked" and len(path3) == 16


def test_dynamic_plan_pads_when_subject_lost(monkeypatch):
    """进阶复核 #1 端到端：丢脸回退安全画幅，不再报跟踪成功并继续裁切。"""
    from videocut import framing
    a, b = (0.10, 0.10, 0.40, 0.45), (0.55, 0.10, 0.85, 0.45)
    monkeypatch.setattr(framing, "detect",
                        lambda *args: ([[a, b]] + [[]] * 17, "detected"))
    plan = framing.dynamic_plan("x.mp4", dict(mode="crop"), (1920, 1080),
                                (720, 1280), "multi", ".")
    assert plan["tracking"]["status"] == "low_coverage"
    assert plan["mode"] == "pad"


def test_track_direction_summary():
    from videocut.framing import track_direction
    assert track_direction([], 600) == "none"
    assert track_direction([(0, 100), (1, 110)], 600) == "stationary"
    assert track_direction([(0, 100), (1, 500)], 600) == "left_to_right"
    assert track_direction([(0, 500), (1, 100)], 600) == "right_to_left"


def test_summary_card_slide_renders_real_displacement(tmp_path):
    """核验清单 #1：用真实 libass 渲染帧验证滑入起点/中点/终点确实位移。"""
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required for pixel checks")
    from videocut.media import with_bundled_fonts
    from videocut.render import effects as fx
    from videocut.studio import summary_cards
    segs = [dict(index=1, start=0.0, end=1.0, text="第一段内容。")]
    asset = fx.render_ass(segs, out_path=tmp_path / "slide_base.ass")
    res = summary_cards(asset, [dict(text="滑入测试", start=2.0, duration_ms=1000)],
                        tmp_path, anim_ms=300)
    w, h = 270, 480  # 1/4 缩放：libass 等比位移，锚点 0→540 映射为 0→135
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"color=black:s={w}x{h}:r=25:d=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(tmp_path / "slide_bg.mp4")], check=True)

    def center(t):  # -copyts 保留原时间戳，libass 才能落在正确 cue 上
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-copyts", "-ss", str(t),
             "-i", str(tmp_path / "slide_bg.mp4"), "-vf",
             with_bundled_fonts(f"ass={res['ass'].name}"), "-frames:v", "1",
             "-pix_fmt", "gray", "-f", "rawvideo", "-"],
            capture_output=True, check=True, cwd=tmp_path)
        px = proc.stdout
        xs = [x for y in range(h) for x in range(w)
              if abs(px[y * w + x] - px[0]) > 24]
        assert xs, f"t={t} 无可见像素"
        return (min(xs) + max(xs)) / 2

    c0, c1, c2, c3 = (center(t) for t in (2.04, 2.16, 2.36, 2.52))
    assert c1 - c0 > 5, (c0, c1)          # 起段在移动
    assert c2 - c1 > 5, (c1, c2)          # 中段仍在移动
    assert abs(c3 - c2) <= 2, (c2, c3)    # 到位后停住
    assert abs(c2 - 135) <= 2, c2  # 终点即卡片锚点（居中位）
