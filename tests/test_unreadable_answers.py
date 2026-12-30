# -*- coding: utf-8 -*-
"""Bicimi bozuk cevap "sorun yok" sayilmaz: bir kez daha sorulur, yine okunamazsa denetlenmemis kalir."""
import pytest

import agentic
import block_controller
import evidence
import final_control
from conftest import DEMO, reply
from test_loops import run

OK = {'pass': True, 'issues': []}
ROW = {'area': 'q5', 'message': 'hata', 'correction': 'düzelt'}


@pytest.fixture
def answers(model, monkeypatch):
    """Secilen ajanin cevaplari sirayla verilir, son cevap tekrarlanir; obur ajanlar sahte modelden cevap alir."""
    def use(kind, *objs):
        left, asked = list(objs), []

        def chat(cfg, messages, **kw):
            if not messages[0]['content'].startswith('# ' + kind):
                return model(cfg, messages, **kw)
            asked.append(messages[1]['content'])
            return reply(left.pop(0) if len(left) > 1 else left[0])
        monkeypatch.setattr(agentic.runner, 'chat', chat)
        return asked
    return use


def verify(cfg=None):
    cc = evidence.condition_card(DEMO, '2003')
    return agentic.ai_verify(DEMO, '2003', cc, {'q1': 'x'}, cfg or {})


@pytest.mark.parametrize('bad', [
    {}, {'pass': False}, {'pass': True}, {'pass': False, 'issues': []}, {'pass': 'false', 'issues': []},
    {'pass': False, 'corrections': ['Limiti düzelt']}, {'pass': True, 'sorunlar': [ROW]}, []])
def test_verdict_that_says_nothing_is_asked_once_more(answers, bad):
    asked = answers('V', bad, OK)
    assert verify()['pass'] and len(asked) == 2
    asked = answers('V', bad)
    v = verify()
    assert not v['pass'] and len(asked) == 2 and 'denetlenmedi' in v['issues'][0]['correction']
    assert agentic.needs_repair([], v)


def test_unusable_verdict_keeps_its_correction_for_the_analyst(answers):
    answers('V', {'pass': False, 'corrections': ['Limiti düzelt']})
    assert 'Limiti düzelt' in agentic._repair_feedback([], verify())


@pytest.mark.parametrize('issue, want', [
    (dict(ROW, severity='kritik'), 'critical'), (dict(ROW, severity='KRİTİK'), 'critical'),
    (dict(ROW, severity='high'), 'major'), (ROW, 'major'), (dict(ROW, severity='Major '), 'major'),
    ('limit yanlış', 'major'), (dict(ROW, severity='minor'), 'minor'), (dict(ROW, severity='MİNÖR'), 'minor')])
def test_unknown_severity_counts_as_major(answers, issue, want):
    asked = answers('V', {'pass': want == 'minor', 'issues': [issue]})
    v = verify()
    assert len(asked) == 1 and v['issues'][0]['severity'] == want and v['pass'] is (want == 'minor')
    if want != 'minor':
        assert v['issues'][0]['message'] in agentic._repair_feedback([], v)


def test_minor_issue_alone_still_passes(answers):
    asked = answers('V', {'pass': False, 'issues': [dict(ROW, severity='minor')]})
    assert verify()['pass'] and len(asked) == 1


UNREAD = [{}, {'bulgular': []}, {'findings': {'test': '2003'}, 'issues': {'key': '2003'}},
          {'findings': ['2003 çelişkili'], 'issues': ['2003 çelişkili']}]


@pytest.mark.parametrize('bad', UNREAD)
def test_block_answer_without_findings_is_not_a_clean_block(answers, bad):
    run()
    asked = answers('B', bad, {'findings': []})
    r = block_controller.audit_chunk(DEMO, 'x', ['2003'], {})
    assert 'error' not in r and len(asked) == 2 and 'findings' in asked[1][len(asked[0]):]
    asked = answers('B', bad)
    r = block_controller.audit_chunk(DEMO, 'x', ['2003'], {})
    assert r['error'] == 'model bulgu listesi döndürmedi' and len(asked) == 2 and r['findings'] == []


def test_unread_block_leaves_the_card_incomplete(answers):
    run()
    answers('B', {})
    s = block_controller.audit_card(DEMO, {})
    assert s['status'] == 'incomplete' and s['chunk_errors']


@pytest.mark.parametrize('bad', UNREAD)
def test_final_control_answer_without_issues_is_not_a_reading(answers, bad):
    r = run()
    asked = answers('S', bad, {'issues': []})
    assert final_control._review_chunk(DEMO, {}, 0, [r])['issues'] == [] and len(asked) == 2
    answers('S', bad)
    with pytest.raises(ValueError, match='bulgu listesi'):
        final_control._review_chunk(DEMO, {}, 0, [r])
