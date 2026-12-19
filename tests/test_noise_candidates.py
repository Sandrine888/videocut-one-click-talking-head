from videocut import media
import subprocess


def test_loud_noise_gap_is_reviewable_but_recognized_words_are_excluded(monkeypatch):
    monkeypatch.setattr(media, 'tool', lambda n: n)
    monkeypatch.setattr(media, 'run_process', lambda *a, **k: subprocess.CompletedProcess([], 0, '', ''))
    monkeypatch.setattr(media, '_probe_span', lambda *a: dict(peak_db=-26, floor_db=-30,
        spread_db=12, typical_peak_db=-28, typical_spread_db=4, tonal=False))
    rows = media.silence_candidates('x', 10, protected=[(0, 2), (6, 10)])
    assert len(rows) == 1
    assert (rows[0]['start'], rows[0]['end']) == (2.25, 5.75)
    assert rows[0]['deletable'] and rows[0]['needs_review']


def test_variable_or_unmeasurable_gap_stays_protected(monkeypatch):
    monkeypatch.setattr(media, 'tool', lambda n: n)
    monkeypatch.setattr(media, 'run_process', lambda *a, **k: subprocess.CompletedProcess([], 0, '', ''))
    for stats in [None, dict(peak_db=-18, floor_db=-35, spread_db=20,
                            typical_peak_db=-22, typical_spread_db=17, tonal=False)]:
        monkeypatch.setattr(media, '_probe_span', lambda *a: stats)
        row = media.silence_candidates('x', 10, protected=[(0, 2), (6, 10)])[0]
        assert not row['deletable']


def test_no_transcript_is_not_assumed_to_be_silence(monkeypatch):
    monkeypatch.setattr(media, 'tool', lambda n: n)
    monkeypatch.setattr(media, 'run_process', lambda *a, **k: subprocess.CompletedProcess([], 0, '', ''))
    assert media.silence_candidates('x', 10) == []
