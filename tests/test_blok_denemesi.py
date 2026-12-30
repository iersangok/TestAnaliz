# -*- coding: utf-8 -*-
"""Blok kontrolcunun tam metin secenegi ve iki halin denemesi (sahte modelle; metin kalitesini olcmez)."""
import json
import os
import sys

import pytest

import agent_decide
import agentic
import block_controller
import evidence
import live
import runner
from conftest import DEMO, ROOT, reply
from test_loops import run

sys.path.append(os.path.join(ROOT, 'app'))
import blok_denemesi as deneme  # noqa: E402

KEYS = ['2001', '2002', '2003']
CFG = {'model': 'm', 'test_workers': 2, 'output_tokens': 1000}
FIND = {'test': '2003', 'severity': 'major', 'issue': 'VREF_2V5 GIZLIMETIN çelişiyor', 'correction': 'düzelt'}


@pytest.fixture
def audited(model, tmp_path, monkeypatch):
    """Demo kartin testleri analiz edilmis, bloklari denetlenmis."""
    monkeypatch.setattr(agentic, 'OUTPUT', str(tmp_path / 'output'))
    for t in evidence.execution_order_keys(DEMO):
        run(t)
    block_controller.audit_card(DEMO, {})
    model.calls.clear()
    yield model
    evidence.set_options({})


def spy(monkeypatch, answer=None):
    """Blok istegini yakalar; answer(kacinci, istek) cevabi yazar."""
    seen = []

    def chat(cfg, messages, max_tokens=None, **kw):
        seen.append((messages[0]['content'], messages[1]['content'], max_tokens))
        return answer(messages, max_tokens) if answer else reply({'findings': []})
    monkeypatch.setattr(runner, 'chat', chat)
    return seen


def tree(path):
    out = {}
    for d, _, files in os.walk(path):
        for f in files:
            p = os.path.join(d, f)
            if 'blok_denemesi' not in p:
                out[p] = open(p, 'rb').read()
    return out


def test_full_text_is_off_by_default_and_changes_nothing(audited, monkeypatch, tmp_path):
    env = tmp_path / '.env'
    env.write_text('WORKER_BASE_URL=http://x/v1\nWORKER_API_KEY=a\nWORKER_MODEL=m\n', encoding='utf-8')
    monkeypatch.delenv('WORKER_BASE_URL', raising=False)
    assert agent_decide.load_env(str(env))['block_full_text'] is False
    env.write_text(env.read_text(encoding='utf-8') + 'BLOCK_FULL_TEXT=1\n', encoding='utf-8')
    assert agent_decide.load_env(str(env))['block_full_text'] is True
    seen = spy(monkeypatch)
    block_controller.audit_chunk(DEMO, 'a', KEYS, {})
    system, user, _ = seen[0]
    assert system == agentic.system_prompt('block_controller_system.md') and 'en fazla 3 major' in system
    assert 'analizi ozetlerini aile' in user and '"limit"' not in user and block_controller._options() == []


def test_full_text_gives_every_field_and_the_limit(audited, monkeypatch):
    path = block_controller._result_path(DEMO, '2003')
    r = json.load(open(path, encoding='utf-8'))
    r['analysis'].update(q1='AÇIKLAMA ' * 60 + 'SON1', q5=['adım %d' % i for i in range(9)] + ['SON5'], q3='AMAÇ')
    json.dump(r, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    seen = spy(monkeypatch)
    block_controller.audit_chunk(DEMO, 'a', KEYS, {}, full=False)
    block_controller.audit_chunk(DEMO, 'a', KEYS, {}, full=True)
    (_, short, _), (system, full, _) = seen
    assert not any(x in short for x in ('SON1', 'SON5', 'AMAÇ')) and all(x in full for x in ('SON1', 'SON5', 'AMAÇ'))
    row = json.loads(full.split('AILE_KAYITLARI:\n')[1])[2]
    assert row['key'] == '2003' and row['limit']['limit_text'] == r['condition_card']['facts']['limit_text']
    assert '## Tam metinler' in system and 'yüksek güvenli' in system
    assert 'en fazla 3 major' not in system and 'kısaltılmıştır' not in system


def test_option_renews_saved_audits_only_while_it_is_on(audited):
    def pending():
        return [d['sub'] for d in block_controller._chunk_descs(DEMO, block_controller.CHUNK, None)
                if not block_controller._reusable(DEMO, d, block_controller._load_json(d['fpath']))]
    assert pending() == []
    evidence.set_options({'block_full_text': True})
    assert pending()
    evidence.set_options({})
    assert pending() == []


def test_trial_runs_both_ways_once_and_leaves_saved_results_alone(audited, monkeypatch, tmp_path):
    seen = spy(monkeypatch, lambda *_: reply({'findings': [FIND]}))
    before = tree(tmp_path / 'output')
    blocks, done = deneme.trial(CFG)
    assert len(done) == len(seen) == 2 * len(blocks) and tree(tmp_path / 'output') == {
        **before, **{p: v for p, v in tree(tmp_path / 'output').items() if os.path.basename(p) in deneme.NAMES}}
    assert sorted('## Tam metinler' in s for s, _, _ in seen) == [False] * len(blocks) + [True] * len(blocks)
    text, own = deneme.report(blocks, done)
    assert 'GIZLIMETIN' in own and not any(x in text for x in ('GIZLIMETIN', 'VREF', DEMO, '2003', blocks[0][0]))
    assert deneme.trial(CFG)[1].keys() == done.keys() and len(seen) == 2 * len(blocks)      # bitenler yinelenmez
    os.remove(next(p for p in map(str, (tmp_path / 'output' / 'blok_denemesi').glob('*.json'))))
    deneme.trial(CFG)
    assert len(seen) == 2 * len(blocks) + 1
    deneme.trial(CFG, again=True)
    assert len(seen) == 4 * len(blocks) + 1


def test_failed_call_does_not_stop_the_others_and_is_tried_again(audited, monkeypatch):
    def answer(messages, _):
        if '## Tam metinler' in messages[0]['content']:
            raise agent_decide.ApiError('GIZLIADRES cevap yok')
        return reply({'findings': []})
    spy(monkeypatch, answer)
    blocks, done = deneme.trial(CFG)
    assert all(done[n, 'tam']['failed'] and not done[n, 'ozet']['failed'] for n in range(1, len(blocks) + 1))
    text, own = deneme.report(blocks, done)
    assert 'model cevap vermedi' in text and 'GIZLIADRES' not in text and 'GIZLIADRES' in own
    seen = spy(monkeypatch)
    deneme.trial(CFG)
    assert len(seen) == len(blocks)


def test_summary_tells_long_thinking_from_repetition(audited, monkeypatch):
    fresh = ' '.join('kelime%s' % ''.join(chr(97 + int(c)) for c in str(i)) for i in range(4000))
    loop = fresh[:9000] + ' yine aynı yere bakıyorum ve tekrar yazıyorum' * 900

    def answer(messages, limit):
        text = fresh if '## Tam metinler' in messages[0]['content'] else loop
        live.progress(0, len(text) // 2, text[:len(text) // 2], True, last=True)
        live.progress(0, len(text), text, True, last=True)
        return {'choices': [{'message': {'content': '', 'reasoning_content': text}, 'finish_reason': 'length'}],
                'usage': {'prompt_tokens': 14000, 'completion_tokens': limit}}
    monkeypatch.setattr(agent_decide, 'context_window', lambda cfg: 0)
    # canli kayit tek olayda en cok 6000 harf tasir; gercek akis saniyede bir yazar
    real = live.progress

    def small_steps(chars, think, text, thinking, last=False):
        for i in range(5000, len(text) + 5000, 5000):
            real(0, min(i, len(text)), text[:i], thinking, last=True)
    monkeypatch.setattr(live, 'progress', small_steps)
    spy(monkeypatch, answer)
    blocks, done = deneme.trial(CFG)
    a, b = done[1, 'ozet'], done[1, 'tam']
    assert deneme.cause(a) == 'tekrar' and a['cuts'] == [1000]              # tekrarda sinir artmaz
    assert deneme.cause(b) == 'uzun düşünme' and b['cuts'] == [1000, 1500, 2000]
    assert b['in'] == 3 * 14000 and b['out'] == 4500 and deneme.verdict(b) == 'sonuç çıkmadı, sınırda kesildi'
    assert 'neden: uzun düşünme' in deneme.report(blocks, done)[0]


def test_token_limited_block_is_picked_first(audited):
    desc = block_controller._chunk_descs(DEMO, block_controller.CHUNK, None)
    small = min((d for d in desc if len(d['sub']) > 1), key=lambda d: len(d['sub']))
    c = block_controller._load_json(small['fpath'])
    c['error'] = 'cevap 200.000 token sınırında kesildi, en yüksek sınıra ulaşıldı'
    block_controller._save_json(small['fpath'], c)
    card, blocks = deneme.pick()
    assert card == DEMO and blocks[0][1:] == (small['sub'], 'daha önce sınıra takılmış')
    assert len({tuple(b[1]) for b in blocks}) == len(blocks) <= deneme.BLOCKS
