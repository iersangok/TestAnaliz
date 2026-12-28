# -*- coding: utf-8 -*-
import json
import re

import pytest

import agentic
import budget
import evidence
import runner
from cards import CARDS, large_card
from conftest import DEMO, good_analysis, reply


def test_ref_ranges():
    assert budget.compress_refs(['U1', 'C3', 'C1', 'C2', 'N1A', 'R05']) == \
        ['C1-C3', 'U1', 'N1A', 'R05']


def _expand_refs(refs):
    out = []
    for r in refs:
        m = re.fullmatch(r'([A-Za-z]+)(\d+)-\1(\d+)', r)
        out += ['%s%d' % (m[1], n) for n in range(int(m[2]), int(m[3]) + 1)] if m else [r]
    return out


def _expand(o):
    """Sikistirmanin tersi: 'refs' satirlarini tek tek malzemelere acar."""
    if isinstance(o, dict):
        return {k: _expand(v) for k, v in o.items() if k != 'gosterim'}
    if not isinstance(o, list):
        return o
    out = []
    for x in o:
        if isinstance(x, dict) and 'refs' in x:
            rest = {k: v for k, v in x.items() if k != 'refs'}
            out += [dict(rest, ref=r) for r in _expand_refs(x['refs'])]
        elif not (isinstance(x, dict) and set(x) == {'gosterim'}):
            out.append(_expand(x))
    return out


def _canon(o):
    """Bos alanlar ve malzeme satirlarinin sirasi disinda birebir karsilastirma."""
    if isinstance(o, dict):
        rows = {k: _canon(v) for k, v in o.items()}
        return {k: v for k, v in rows.items() if v not in (None, '', [], {})}
    if isinstance(o, list):
        rows = [_canon(x) for x in o]
        if rows and all(isinstance(x, dict) and 'ref' in x for x in rows):
            rows.sort(key=lambda x: json.dumps(x, sort_keys=True))
        return rows
    return o


def _without_cap_refs(power):
    for p in power or []:
        ctx = p['context']
        if set(ctx.get('cap_refs') or []) <= {m['ref'] for m in ctx['members']}:
            ctx.pop('cap_refs', None)


def _restore_pack(pack, top):
    flow = top.get('flow') or {}
    return dict({'prior_tests': top.get('prior_tests'), 'state_actions': top.get('state_actions'),
                 'setup_cleanup': top.get('setup_cleanup'),
                 'preconditions': flow.get('preconditions'),
                 'sequence_preconditions': flow.get('sequence_preconditions'),
                 'occurrence': {k: v for k, v in (top.get('occurrence') or {}).items() if k in
                                ('sequence', 'order', 'description', 'is_container')}},
                **{k: v for k, v in pack.items() if k != 'note'})


def _all_cards(data):
    data('BIG', *large_card())
    for card in list(CARDS) + [DEMO, 'BIG']:
        keys = evidence.execution_order_keys(card)
        for key in keys[::40] + keys[-1:] if card == 'BIG' else keys:
            yield card, key


def test_default_prompt_keeps_every_fact(data):
    saved = 0
    for card, key in _all_cards(data):
        cc = evidence.condition_card(card, key.split('__')[0], key)
        p = budget.prompt_card(cc)
        saved += budget.tokens(cc) - budget.tokens(p)
        back = _expand(json.loads(budget.dumps(p)))
        back['card_known_refs'] = sorted(_expand_refs(back['card_known_refs']))
        back['context_pack'] = _restore_pack(back['context_pack'], back)
        want = json.loads(json.dumps(cc))
        _without_cap_refs(want['power'])
        assert _canon(back) == _canon(want), (card, key)
    assert saved > 0


def test_default_tool_results_keep_every_fact(data):
    data('BIG', *large_card())
    _d, tools, _l = agentic._tools('BIG')
    for name, kw in (('get_net', {'net': 'GND'}), ('get_net', {'net': '/PWR_1V0'}),
                     ('get_power', {'rail': '/PWR_1V0'}), ('get_prior', {'test': '12025'}),
                     ('get_component', {'ref': 'U200'}), ('get_block', {'block_id': 'B00'})):
        want = json.loads(json.dumps(tools[name](**kw)))
        back = _expand(json.loads(budget.tool_result(name, want)))
        if name == 'get_prior':
            back['context_pack'] = _restore_pack(back['context_pack'], back)
        _without_cap_refs(want if name == 'get_power' else [want] if name == 'get_net' else [])
        assert _canon(back) == _canon(want), (name, kw)


def test_default_loop_never_cuts(data, monkeypatch):
    data('BIG', *large_card())
    seen = []

    def chat(cfg, messages, **kw):
        seen.append([m['content'] for m in messages if m['role'] == 'tool'])
        if len(seen) > 6:
            return reply(good_analysis('BIG', '12025'))
        return {'choices': [{'message': {'content': '', 'tool_calls': [
            {'id': '1', 'function': {'name': 'get_prior', 'arguments': '{"test": "12025"}'}}]}}]}
    monkeypatch.setattr(runner, 'chat', chat)
    _a, cc, ledger = agentic.analyst('BIG', '12025', None, {})
    assert len(seen) == 7 and budget.tokens(seen[-1]) > 60000
    assert all('kisaltildi' not in t for t in seen[-1])
    assert 'kisaltildi' not in agentic._user_verifier(cc, {}, ledger)


@pytest.mark.parametrize('test', ['6013', '12025'])
def test_large_card_fits_and_says_what_was_cut(data, test):
    data('BIG', *large_card())
    cc = evidence.condition_card('BIG', test)
    before = json.dumps(cc)
    assert budget.tokens(cc) > 30000
    p = budget.prompt_card(cc, 8000)
    assert budget.tokens(p) <= 8000 and p['kisaltildi']
    assert p['facts']['limit_text'] == '0.9 - 1.1 V' and json.dumps(cc) == before


def test_tool_results_stay_valid_json(data):
    data('BIG', *large_card())
    _d, tools, _l = agentic._tools('BIG')
    for name, kw in (('get_net', {'net': 'GND'}), ('get_prior', {'test': '12025'}),
                     ('get_power', {'rail': '/PWR_1V0'}), ('get_block', {'block_id': 'B00'})):
        text = budget.tool_result(name, tools[name](**kw), 8000)
        assert budget.tokens(text) <= 8000 and json.loads(text)


def test_loop_stops_before_input_budget(data, monkeypatch):
    data('BIG', *large_card())
    sizes = []

    def chat(cfg, messages, **kw):
        sizes.append(budget.tokens(messages))
        if not (kw.get('extra') or {}).get('tools'):
            return reply(good_analysis('BIG', '12025'))
        n = len(sizes)
        return {'choices': [{'message': {'content': '', 'tool_calls': [
            {'id': str(i), 'function': {'name': 'get_net', 'arguments': json.dumps(
                {'net': '/PWR_%dV%d' % (n + i + 1, n + i)})}} for i in range(2)]}}]}
    monkeypatch.setattr(runner, 'chat', chat)
    a, _cc, _l = agentic.analyst('BIG', '12025', None, {'input_tokens': 30000})
    assert a['q5'] and max(sizes) <= 30000


def test_ledger_names_calls_that_do_not_fit():
    rows = [{'tool': 'get_net', 'args': {'net': 'N%d' % i}, 'result': 'x' * 3000} for i in range(20)]
    out = budget.ledger(rows + rows[:1], 5000)
    assert budget.tokens(out[:-1]) <= 5000 and 'get_net(N5)' in out[-1]['calls']


def test_usage_is_reported_per_agent(model):
    runner.usage_report(reset=True)
    agentic.run_test(DEMO, '2003', '2003', {}, result_key='2003')
    u = runner.usage_report(reset=True)
    assert u['Analist Worker']['calls'] == 1 and u['Verifier Worker']['max_input'] > 1000


def test_synthesis_output_limit(monkeypatch, data):
    seen = []
    monkeypatch.setattr(runner, 'chat', lambda cfg, m, **kw: seen.append(kw['max_tokens']) or reply({'working_logic_md': 'x'}))
    agentic.synthesize(DEMO, {}, force=True)
    agentic.synthesize(DEMO, {'synthesis_tokens': 48000}, force=True)
    assert seen == [64000, 48000]
