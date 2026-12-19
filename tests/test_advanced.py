import json
from dataclasses import replace
from pathlib import Path

import pytest

from videocut import advanced, pipeline
from videocut.transcribe import TranscriptResult, CharTimestamp
from tests.test_generate_media import real_video


def speech(path):
    return TranscriptResult(str(path), '周三周四', 3.0, [CharTimestamp(c, s, e) for c, s, e in
        zip('周三周四', (.4, .8, 1.6, 2.0), (.8, 1.2, 2.0, 2.4))])


def response():
    return [{'id':1, 'quote':'周三', 'kind':'重说', 'reason':'随后更正为周四'},
            {'id':2, 'quote':'不存在', 'kind':'冗余', 'reason':'不应采纳'}]


def test_review_and_selected_cut_share_real_video_and_subtitle_clock(real_video, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline,'transcribe_with_cache',lambda path, **kw: speech(path))
    monkeypatch.setattr(advanced,'configured_client', lambda: object())
    monkeypatch.setattr(advanced,'ask',lambda *a:json.dumps(response()))
    opts=pipeline.GenerateOptions(str(real_video),str(tmp_path/'out'),mode='advanced')
    review=pipeline.generate(opts)
    assert review['deletions']==[] and [r['text'] for r in review['suggestions']]==['周三']
    automatic=pipeline.generate(replace(opts,auto_apply=True))
    monkeypatch.setattr(advanced,'ask',lambda *a:pytest.fail('已审核的建议不应再次调用模型'))
    selected=pipeline.generate(replace(opts,review_task=review['task_id'],selected_ids=(1,)))
    for result in (automatic, selected):
        assert all(result['integration'].values()) and result['quality_status'] == 'partial'
        checks=json.loads(Path(result['checks']).read_text('utf-8'))['checks']
        assert next(c for c in checks if c['category']=='输出完整')['status']=='passed'
        assert result['applied_ids']==[1] and abs(result['output_media']['duration']-2.2)<.051
        subs=json.loads(Path(result['subtitles']).read_text('utf-8'))
        # C restores punctuation and leads speech by its configured 50 ms.
        # The retained speech starts at .8 s after exactly one cut mapping.
        assert subs[0]['text']=='周四。' and subs[0]['start']==.75
        assert '00:00:00,750' in Path(result['srt']).read_text('utf-8')
    with pytest.raises(pipeline.GenerationError,match='有效的建议'):
        pipeline.generate(replace(opts,review_task=review['task_id'],selected_ids=(23,)))


def test_ambiguous_substrings_need_occurrence_and_all_speech_is_protected(monkeypatch):
    monkeypatch.setattr(advanced,'configured_client',lambda:object())
    transcript=TranscriptResult('x','周三周三',2,[CharTimestamp(c,i*.2,(i+1)*.2) for i,c in enumerate('周三周三')])
    row=response()[0]
    monkeypatch.setattr(advanced,'ask',lambda *a:json.dumps([row]))
    assert advanced.analyze(transcript)==[]
    row['occurrence']=2
    assert advanced.analyze(transcript)[0]['start']==.4
    row.update(quote='周三周三',occurrence=1)
    with pytest.raises(ValueError,match='全部发言'):
        advanced.analyze(transcript)


def test_compatible_service_and_fallback_reuse_cached_speech(real_video, tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from videocut import transcribe

    prompts = []
    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            prompts.append(data['messages'][0]['content'])
            status = 429 if len(prompts) == 2 else 200
            reply = {'choices':[{'index':0,'message':{'role':'assistant','content':'OK'}}]} if status == 200 else {'error':{'message':'Quota'}}
            body = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(('127.0.0.1',0), Provider)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    config_file = tmp_path/'advanced.json'
    monkeypatch.setattr(advanced,'settings_path',lambda:config_file)
    model = tmp_path/'model'
    model.mkdir()
    for name in ('config.yaml','model.pt'):
        (model/name).touch()
    called = []
    def recognize(path, **kwargs):
        called.append(path)
        return speech(path)
    monkeypatch.setattr(transcribe,'transcribe_video',recognize)
    opts = pipeline.GenerateOptions(str(real_video), str(tmp_path/'out'), model_name=str(model), mode='advanced')
    try:
        settings = advanced.configure(dict(provider='compatible',key='offline-test-only',model='fixture',
            base_url=f'http://127.0.0.1:{server.server_port}/v1'))
        assert settings['configured'] and 'offline-test-only' not in config_file.read_text('utf-8')
        with pytest.raises(pipeline.GenerationError, match='额度'):
            pipeline.generate(opts)
        result = pipeline.generate(replace(opts,mode='quick'))
        assert result['cache_hit'] and len(called)==1 and len(prompts)==2
        sent=json.loads(prompts[1].split('\n')[-1]); assert sent==[{'id':1,'text':'周三周四'}]
    finally:
        server.shutdown()
        server.server_close()


def test_model_timeout_or_empty_reply_keeps_the_original_untouched(real_video, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'transcribe_with_cache', lambda path, **kw: speech(path))
    monkeypatch.setattr(advanced, 'configured_client', lambda: object())
    opts = pipeline.GenerateOptions(str(real_video), str(tmp_path / 'out'), mode='advanced')
    monkeypatch.setattr(advanced, 'ask', lambda *a: (_ for _ in ()).throw(TimeoutError('模型超时')))
    with pytest.raises(pipeline.GenerationError):
        pipeline.generate(opts)
    monkeypatch.setattr(advanced, 'ask', lambda *a: '')
    with pytest.raises(pipeline.GenerationError, match='没有返回正文'):
        pipeline.generate(opts)
    # 原片可恢复：没有任何成片、删除或字幕被写入。
    assert Path(real_video).is_file()
    assert not list((tmp_path / 'out').glob('*/result.json'))
    assert not list((tmp_path / 'out').glob('*/final.mp4'))


def test_accepting_one_cut_and_one_card_survives_retry_and_rollback(real_video, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'transcribe_with_cache', lambda path, **kw: speech(path))
    items = (dict(type='cut', start=0.4, end=0.8, quote='周三', reason='重说'),
             dict(type='cut', start=1.6, end=2.0, quote='周四', reason='冗余'),
             dict(type='chapter', start=1.6, end=2.4, quote='周四', text='重点'))
    decisions = (dict(id='cut-0.400-0.800', decision='accepted'),
                 dict(id='cut-1.600-2.000', decision='rejected'),
                 dict(id='chapter-1.600-2.400', decision='accepted'))
    opts = pipeline.GenerateOptions(str(real_video), str(tmp_path / 'out'),
                                    candidates=items, decisions=decisions)
    first = pipeline.generate(opts)
    retry = pipeline.generate(opts)
    assert [row['candidate_id'] for row in first['deletions']] == ['cut-0.400-0.800']
    assert first['deletions'] == retry['deletions']
    assert first['applied_ids'] == retry['applied_ids'] == []
    assert abs(first['output_media']['duration'] - 2.6) < .051
    cards = json.loads(Path(first['card_review']).read_text('utf-8'))
    assert cards[0]['needs_review'] is True
    # 撤销：回到不选择任何候选的重新生成，成片与原片一致。
    rollback = pipeline.generate(replace(opts, candidates=(), decisions=()))
    assert rollback['deletions'] == []
    assert abs(rollback['output_media']['duration'] - 3.0) < .051

def test_advanced_analyze_adds_evidence_and_rejects_protected_repetitions(monkeypatch):
    def transcript_for(text):
        return TranscriptResult("x.mp4", text, len(text) * .2,
                                [CharTimestamp(ch, i * .2, (i + 1) * .2)
                                 for i, ch in enumerate(text)])

    monkeypatch.setattr(advanced, "configured_client", lambda: object())
    monkeypatch.setattr(advanced, "ask", lambda *a: json.dumps([
        {"id": 1, "quote": "就是", "occurrence": 1, "kind": "重说", "reason": "旧起句"},
    ]))
    result = advanced.analyze(transcript_for("就是就是"))
    assert result[0]["evidence"]["sentence"] == "就是就是"
    assert result[0]["retell"]["old_text"] == "就是"
    assert result[0]["start"] == 0.0 and result[0]["end"] == 0.4

    monkeypatch.setattr(advanced, "ask", lambda *a: json.dumps([
        {"id": 1, "quote": "真真", "occurrence": 1, "kind": "重复", "reason": "误判"},
    ]))
    assert advanced.analyze(transcript_for("真真切切")) == []


def test_content_candidates_are_quoted_and_never_displayed_before_their_end():
    transcript = TranscriptResult(
        "x.mp4", "我认为核心是把事情做好。然后我们继续走访。", 7.0,
        [CharTimestamp(ch, i * .4, (i + 1) * .4)
         for i, ch in enumerate("我认为核心是把事情做好。然后我们继续走访。")])
    report = advanced.content_candidates(transcript)
    assert report["highlights"] and report["chapters"]
    for item in report["highlights"]:
        assert item["text"] in transcript.full_text
        assert item["earliest_display_time"] == item["end_time"] == item["end"]
        assert item["evidence"] and item["requires_review"]
    for chapter in report["chapters"]:
        assert chapter["evidence"]["start_quote"]
        assert chapter["end_time"] == chapter["end"]
