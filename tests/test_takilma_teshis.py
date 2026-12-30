# -*- coding: utf-8 -*-
"""Teshis araci: motorun yazdigi canli olaylardan takilan cevabi bulur, ozete kart bilgisi yazmaz."""
import importlib.util
import os
import random

import pytest

import live

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app', 'takilma_teshis.py')
spec = importlib.util.spec_from_file_location('takilma_teshis', PATH)
teshis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(teshis)
TESTS = ['04010000', '04020000', '04030000']


def prose(n, seed=1):
    r = random.Random(seed)
    return ' '.join(''.join(r.choices('abcdefgklmnprst', k=6)) for _ in range(n)) + ' '


@pytest.fixture
def root(tmp_path, monkeypatch):
    """Kosu kaydi, motorun kendi olay yazicisiyla uretilir."""
    run = tmp_path / 'TestAnaliz_v3' / 'output' / 'agent' / 'runs' / 'r1'
    run.mkdir(parents=True)
    f = open(run / 'events.jsonl', 'w', encoding='utf-8')
    monkeypatch.setattr(live, '_file', f)
    monkeypatch.setattr(live, '_calls', [])
    monkeypatch.setenv('TESTANALIZ_OUTPUT', str(tmp_path / 'TestAnaliz_v3' / 'output' / 'agent'))

    def stream(think, answer='', step=900):
        full = think + answer
        for pos in list(range(step, len(full), step)) + [len(full)]:
            a = full[len(think):pos]
            live._local.task.sent = 0
            live.progress(len(a), min(pos, len(think)), a or full[:pos], not a, last=True)
    with live.context(key='2001', round=2), live.task('verifier', thinking=True):
        live.step('call', n=1, max=3, thinking=True)
        stream(prose(900), '{"pass": true}')
    try:
        with live.context(key='3001', round=2, source='final_control'), live.task('verifier', thinking=True):
            live.step('call', n=1, max=3, thinking=True)
            stream(prose(50), '{"ref": "U77"}')
            live.step('tool', name='get_net', args='x')
            live.step('call', n=2, max=3, thinking=True)
            stream(prose(900, 2) + ''.join('Wait, check VREF_X step %d again. ' % i for i in range(300)))
            raise live.Aborted('x')
    except live.Aborted:
        pass
    with live.task('blok', family='GIZLI', tests=TESTS, thinking=True):
        live.step('call', n=1, max=4, thinking=True)
        stream(''.join('%s: %s' % (t, prose(700, i * 10 + n)) for i in range(5) for n, t in enumerate(TESTS)), step=5000)
        live.record_call(status='tamam', seconds=0, temperature=0.6)
        live.step('cut', limit=100000, next=None, why='x')
    for extra in ({'changed': TESTS[:1]}, {'recheck': TESTS[:1]}):
        with live.task('blok', family='GIZLI', tests=TESTS, thinking=True, **extra):
            live.step('call', n=1, max=1, thinking=True)
            stream(prose(60), '{"findings": []}')
    f.close()
    return tmp_path / 'TestAnaliz_v3'


def test_loop_is_found_and_card_words_are_hidden(root, monkeypatch):
    monkeypatch.setattr('sys.argv', ['x', str(root)])
    teshis.main()
    out = root / 'output' / 'agent'
    text = (out / 'takilma_teshis.txt').read_text(encoding='utf-8-sig')
    assert '1 döngü, 2 normal biten' in text and 'araç kullandıktan sonra : döngü 1/1, normal 0/2' in text
    assert 'final_control 1' in text and 'Wait , check ▢ step ▢ again' in text
    row = next(x for x in text.splitlines() if x.startswith('   3 '))
    assert 'sınır' in row and ' 5.0 ' in row and row.split()[-5:] == ['100'] * 5
    assert not [w for w in ['VREF', 'U77', 'GIZLI', '3001'] + TESTS if w in text]
    assert 'VREF_X' in (out / 'takilma_ornekleri.txt').read_text(encoding='utf-8-sig')


def test_short_block_checks_are_counted_apart(root, monkeypatch):
    monkeypatch.setattr('sys.argv', ['x', str(root)])
    teshis.main()
    text = (root / 'output' / 'agent' / 'takilma_teshis.txt').read_text(encoding='utf-8-sig')
    assert 'tam denetimde 1 uzun/kesilen, 0 kısa biten' in text
    table = {x.split()[0]: x.split()[1:6] for x in text.splitlines() if x.startswith(('tam ', 'değişen ', 'düzeltme '))}
    assert table['tam'] == ['0.6', '1', '|', '1', '1']      # sicaklik, denetim, sinira carpan, sinirda biten
    assert table['değişen'][1:] == table['düzeltme'][1:] == ['1', '|', '0', '0']


def test_heat_is_unknown_when_two_calls_cannot_be_told_apart():
    rows = [(0, 100, 0.6), (50, 101, 1.0)]
    assert teshis.heat_of(rows, 0, 100) == 0.6 and teshis.heat_of(rows, 50, 100) == 1.0
    assert teshis.heat_of(rows + [(1, 100, 1.0)], 0, 100) is None and teshis.heat_of(rows, 0, 500) is None


def test_without_records_it_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['x', str(tmp_path / 'bos')])
    teshis.main()
    assert 'Kayıt bulunamadı' in capsys.readouterr().out
