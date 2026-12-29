# -*- coding: utf-8 -*-
"""Elle duzenleme, elle onay ve yalniz degisikligi okuyan hizli blok kontrolu."""
import json
import os

import pytest

import agentic
import block_controller
import evidence
import manual
from conftest import DEMO
from test_restart import ISSUE, analyses, fast, go, hook, saved  # noqa: F401

QUICK = '# Blok Değişiklik'


def act(go, tmp_path, key, action, *args, fields=None):  # noqa: F811
    p = tmp_path / 'islem.json'
    p.write_text(json.dumps({'test': key, 'action': action, 'fields': fields}), encoding='utf-8')
    return go('--manual', str(p), *args)


def blocks(model):
    """Blok cagrilari: hizli | tam"""
    return ['hizli' if c['system'].startswith(QUICK) else 'tam' for c in model.calls if c['kind'] == 'blok']


def doc():
    return json.load(open(os.path.join(agentic.DOCS, DEMO, 'agentic_%s.json' % DEMO), encoding='utf-8'))


def row(key):
    return next(t for t in doc()['tests'] if t['key'] == key)


TESTS = ('--tests', '2001,2002,2003')


def test_edit_is_checked_but_never_rewritten(go, model, tmp_path):  # noqa: F811
    go(*TESTS)
    old, n = saved('2003'), len(model.calls)
    code, rows = act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q3': 'Referans çıkışı doğrulanır.'})
    new = saved('2003')
    assert code == 0 and [c['kind'] for c in model.calls[n:]] == ['verifier', 'blok', 'blok', 'son']
    assert blocks(model)[-2:] == ['hizli', 'tam']               # sahte model kesin karar vermedi: tam denetim
    assert new['analysis']['q3'] == 'Referans çıkışı doğrulanır.' and new['analysis']['q1'] == old['analysis']['q1']
    assert new['edit']['original']['analysis'] == old['analysis']
    assert 'Referans çıkışı' in model.calls[n]['user']
    t = row('2003')
    assert t['status'] == 'onayli' and t['manual'] == {'edited': new['edit']['at']}
    assert t['analysis']['q3'] == new['analysis']['q3'] and row('2001')['manual'] is None
    assert [e for e in rows if e['type'] == 'test' and e['key'] == '2003'][-1]['edited'] is True
    # degismeyen kosu duzenlemeyi korur, hicbir sey yeniden calismaz
    n = len(model.calls)
    go(*TESTS)
    assert len(model.calls) == n and saved('2003') == new
    act(go, tmp_path, '2003', 'restore', *TESTS)
    back = saved('2003')
    assert back['analysis'] == old['analysis'] and back['verifier'] == old['verifier'] and 'edit' not in back
    assert row('2003')['manual'] is None


def test_objections_to_an_edit_wait_for_the_user(go, model, tmp_path):  # noqa: F811
    go(*TESTS)
    model.verifier_fails, model.findings = model.count('verifier') + 1, ISSUE
    model.final = {'issues': [{'key': '2003', 'issue': 'çelişki'}],
                   'edits': [{'key': '2003', 'field': 'q3', 'old': 'doğrulanır', 'new': 'sınanır'}]}
    n = len(analyses(model, '2003'))
    act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q3': 'Çıkış doğrulanır.'})
    t = row('2003')
    assert len(analyses(model, '2003')) == n and t['analysis']['q3'] == 'Çıkış doğrulanır.'
    assert t['status'] == 'incele' and len(t['review_reasons']) == 3 and not doc()['handoff']['ready']
    # onay hicbir modeli calistirmaz, itirazlari silmez, geri alinabilir
    n = len(model.calls)
    act(go, tmp_path, '2003', 'approve', '--render-only')
    t, d = row('2003'), doc()
    assert len(model.calls) == n and t['status'] == 'onayli' and len(t['review_reasons']) == 3
    assert set(t['manual']) == {'edited', 'approved'}
    assert d['counts']['needs_review'] == 0 and d['handoff'] == {
        'ready': False, 'reasons': ['7 test analiz edilmedi.']}
    act(go, tmp_path, '2003', 'unapprove', '--render-only')
    assert row('2003')['status'] == 'incele'
    act(go, tmp_path, '2003', 'approve', '--render-only')
    go(*TESTS)
    assert row('2003')['status'] == 'onayli'
    model.findings, model.final = [], {'issues': [], 'edits': []}
    act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q3': 'Başka metin.'})      # onay eski metin icindi
    assert 'approved' not in saved('2003')


def test_restart_drops_the_edit_and_the_approval(go, model, tmp_path):  # noqa: F811
    go(*TESTS)
    act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q3': 'Benim metnim.'})
    act(go, tmp_path, '2003', 'approve', '--render-only')
    go(*TESTS, '--restart', '2003')
    r = saved('2003')
    assert r['analysis']['q3'] == 'Amaç.' and 'edit' not in r and 'approved' not in r


def test_edit_survives_changed_input_and_a_failed_check(go, model, monkeypatch, tmp_path):  # noqa: F811
    go(*TESTS)

    def fail(kind, user):
        if kind == 'verifier':
            raise RuntimeError('API hatasi')
    with monkeypatch.context() as m:
        hook(model, m, fail)
        _code, rows = act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q3': 'Benim metnim.'})
    assert [e['kept'] for e in rows if e['type'] == 'test_error'] == ['review']
    assert row('2003')['status'] == 'incele'
    act(go, tmp_path, '2003', 'check', *TESTS)
    assert row('2003')['status'] == 'onayli'
    import card_info
    card_info.save(DEMO, 'U1 dizilmiyor', '2003')
    card_info._RUN.clear()          # yeni kosu yeni surectir
    n = len(analyses(model, '2003'))
    go(*TESTS)
    t = row('2003')
    assert len(analyses(model, '2003')) == n and t['analysis']['q3'] == 'Benim metnim.'
    assert t['status'] == 'incele' and t['input_changed']


def sure(model, monkeypatch, findings=(), full=False):
    """Hizli kontrole kesin cevap verdirir."""
    import runner
    from conftest import reply

    def chat(cfg, messages, **kw):
        out = model(cfg, messages, **kw)
        if messages[0]['content'].startswith(QUICK):
            return reply({'needs_full_audit': full, 'findings': list(findings)})
        return out
    monkeypatch.setattr(runner, 'chat', chat)


def test_block_reads_only_the_change_after_it_has_finished(go, model, monkeypatch, tmp_path):  # noqa: F811
    go(*TESTS)
    assert set(blocks(model)) == {'tam'}
    n = len(blocks(model))
    sure(model, monkeypatch)
    _c, rows = go(*TESTS, '--restart', '2003')
    act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q3': 'Referans çıkışı sınanır.'})
    assert blocks(model)[n:] == ['hizli', 'hizli']
    assert [e['quick'] for e in rows if e['type'] == 'block' and not e['cached']] == [['2003']]
    user = [c for c in model.calls if c['kind'] == 'blok'][-1]['user']
    assert '"yazan": "kullanici"' in user and 'Amaç.' in user and 'Referans çıkışı sınanır.' in user
    go(*TESTS)
    assert len(blocks(model)) == n + 2


def test_quick_check_returns_a_restarted_test_to_the_analyst(go, model, monkeypatch):  # noqa: F811
    go(*TESTS)
    sure(model, monkeypatch, ISSUE)
    n = len(analyses(model, '2003'))
    go(*TESTS, '--restart', '2003')
    assert blocks(model)[-1] == 'hizli' and len(analyses(model, '2003')) == n + 2
    assert row('2003')['status'] == 'onayli'


@pytest.mark.parametrize('why', ['supheli', 'baska test', 'malzeme', 'limit'])
def test_full_audit_when_the_change_is_not_small(go, model, monkeypatch, tmp_path, why):  # noqa: F811
    go(*TESTS)
    n = len(blocks(model))
    sure(model, monkeypatch, [dict(ISSUE[0], test='2001')] if why == 'baska test' else (), why == 'supheli')
    text = {'malzeme': 'D1 üzerinden doğrulanır.', 'limit': 'En az 2,4 V beklenir.'}.get(why, 'Doğrulanır.')
    act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q3': text})
    assert blocks(model)[n:] == (['tam'] if why in ('malzeme', 'limit') else ['hizli', 'tam'])


def test_merge_keeps_the_structure(data):
    a = {'q1': 'a', 'q4': [{'ref': 'U1', 'pin': '1', 'reason': 'x', 'role': 'r'}], 'q5': ['bir', 'iki'],
         'q6': 'ö s', 'q6_prev': 'ö', 'q6_next': 's', 'claims': [{'text': 'a'}], 'facts': {'unit': 'V'}}
    out = manual.merge(a, {'q4': [{'ref': 'U1', 'pin': '1', 'reason': 'y'}], 'q5': ['iki', ' '], 'q6_next': 'yeni'})
    assert out['q4'] == [{'ref': 'U1', 'pin': '1', 'reason': 'y', 'role': 'r'}] and out['q5'] == ['iki']
    assert out['q6'] == 'ö yeni' and out['claims'] == [] and out['facts'] == a['facts'] and set(out) == set(a)
    for bad in ({}, {'q1': 'a'}, {'q4': [{'ref': '', 'reason': 'x'}]}, {'q5': 'x'}, {'q1': 'x' * 20001}, None):
        with pytest.raises(ValueError):
            manual.merge(a, bad)


def test_final_control_reads_only_changed_parts(go, model, monkeypatch, tmp_path):  # noqa: F811
    import final_control
    monkeypatch.setattr(final_control, 'CHUNK', 2)
    go('--all-numbered')
    keys, n = evidence.execution_order_keys(DEMO), model.count('son')
    assert n == -(-len(keys) // 2)
    act(go, tmp_path, '2003', 'edit', '--all-numbered', fields={'q3': 'Yeni amaç.'})
    assert model.count('son') == n + 1 and doc()['final_control']['reviewed'] and doc()['handoff']['ready']
    assert block_controller.TERMINAL_MAJOR


def rows_of(user, name):
    return json.JSONDecoder().raw_decode(user.split(name + ':\n', 1)[1])[0]


def test_full_audit_reads_the_whole_edited_text_with_its_limit(go, model, tmp_path):  # noqa: F811
    go(*TESTS)
    assert 'DEGISEN_METINLER' not in model.calls[-2]['user'] + model.calls[-1]['user']
    text = 'Çıkış ölçülür. ' * 40 + 'Kabul bandı 4,5 V ile 5,5 V arasıdır.'
    act(go, tmp_path, '2003', 'edit', *TESTS, fields={'q1': text})
    call = [c for c in model.calls if c['kind'] == 'blok'][-1]
    row_, = rows_of(call['user'], 'DEGISEN_METINLER')
    limit = saved('2003')['condition_card']['facts']['limit_text']
    assert blocks(model)[-1] == 'tam' and row_['key'] == '2003' and row_['yazan'] == 'kullanici'
    assert row_['yeni']['q1'] == text and row_['eski']['q1'] == 'Ölçüm yapılır.' and row_['limit']['limit_text'] == limit


def test_failed_audit_still_knows_what_changed(go, model, monkeypatch):  # noqa: F811
    go(*TESTS)

    def fail(kind, user):
        if kind == 'blok':
            raise RuntimeError('API hatasi')
    with monkeypatch.context() as m:
        hook(model, m, fail)
        go(*TESTS, '--restart', '2003')
    go(*TESTS)
    user = [c for c in model.calls if c['kind'] == 'blok'][-1]['user']
    assert [r['key'] for r in rows_of(user, 'DEGISEN_METINLER')] == ['2003'] and '"eski"' in user


def rewrite(model, monkeypatch, block=(), text='Son kontrolün istediği amaç.'):
    """Son kontrol 2003'u bir kez geri gonderir, analist metni degistirir; blok hizli kontrolde `block` bulur."""
    import runner
    from conftest import reply
    n = [0]

    def chat(cfg, messages, **kw):
        out, (system, user) = model(cfg, messages, **kw), [m['content'] for m in messages[:2]]
        if system.startswith('# Son'):
            n[0] += 1
            return reply({'issues': [{'key': '2003', 'issue': 'çelişki', 'correction': 'düzelt'}] if n[0] == 1 else [],
                          'edits': []})
        if system.startswith(QUICK):
            return reply({'needs_full_audit': False, 'findings': list(block)})
        if system.startswith('# A') and ('son_kontrol' in user or 'block_controller' in user):
            a = json.loads(out['choices'][0]['message']['content'])
            a['q3'] = text if 'son_kontrol' in user else 'Bloğun istediği amaç.'
            return reply(a)
        return out
    monkeypatch.setattr(runner, 'chat', chat)


def test_block_reads_what_the_final_control_had_rewritten(go, model, monkeypatch):  # noqa: F811
    rewrite(model, monkeypatch)
    _c, rows = go(*TESTS)
    assert blocks(model) == ['tam', 'hizli'] and model.count('son') == 1
    change, = rows_of([c for c in model.calls if c['kind'] == 'blok'][-1]['user'], 'DEGISENLER')
    assert change['eski']['q3'] == 'Amaç.' and change['yeni']['q3'] == 'Son kontrolün istediği amaç.'
    assert row('2003')['status'] == 'onayli' and [e['type'] for e in rows].count('report') == 1
    n = len(model.calls)
    go(*TESTS)
    assert len(model.calls) == n


def test_final_control_rereads_what_the_block_changed_after_it(go, model, monkeypatch):  # noqa: F811
    rewrite(model, monkeypatch, ISSUE)
    go(*TESTS)
    assert blocks(model) == ['tam', 'hizli'] and model.count('son') == 2 and model.count('kontrol') == 1
    t = row('2003')
    assert t['status'] == 'onayli' and t['analysis']['q3'] == 'Bloğun istediği amaç.'
    assert 'Bloğun istediği' in [c for c in model.calls if c['kind'] == 'son'][-1]['user']


def test_final_control_does_not_call_blocks_when_they_are_off(go, model, monkeypatch):  # noqa: F811
    rewrite(model, monkeypatch)
    go(*TESTS, '--no-block-controller')
    assert blocks(model) == [] and row('2003')['analysis']['q3'] == 'Son kontrolün istediği amaç.'


def test_text_an_older_version_saved_unread_gets_a_full_audit(go, model, monkeypatch):  # noqa: F811
    go(*TESTS)
    p = os.path.join(agentic.RESULTS, DEMO, '2003.json')
    r = saved('2003')
    r['triggers'] = [{'source': 'final_control', 'at': '2026-12-01 10:00:00'}]
    json.dump(r, open(p, 'w', encoding='utf-8'), ensure_ascii=False)
    sure(model, monkeypatch)
    go(*TESTS)
    go(*TESTS)
    assert blocks(model) == ['tam', 'tam']
