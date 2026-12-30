# -*- coding: utf-8 -*-
"""Son kontrol bulgusu uzerine blok kontrolcu ile son kontrolun yazismasi (plan.md 8.7).

decide(): blok kontrolcu, kendi blogundaki test icin karar verir: yanlis, dogru veya kanit yetersiz.
answer(): son kontrol, kabul edilmeyen bulgudan vazgecer ya da yeni kanitla bir kez daha sorar.
Ikisi de yalniz modele sorar ve cevabi denetler; sonucun ne olacagina final_control.review bakar.
"""
import json
import os
import re

import agent_decide
import agentic
import block_controller
import card_info
import evidence
import live
import runner

WRONG, RIGHT, WEAK = 'yanlis', 'dogru', 'kanit_yetersiz'
OPEN_STATE = re.compile(r'belirsiz|bilinmiyor', re.I)


def blocks(card):
    """{test anahtari: blok}; son blok denetimindeki bolunme gecerlidir."""
    out = {}
    for c in block_controller._summary_of(card).get('chunks') or []:
        keys = [str(k) for k in c.get('occurrence_keys') or []]
        for k in keys:
            out[k] = {'family': c.get('family'), 'tests': keys}
    return out


def alone(card, key):
    """Hicbir blokta olmayan testin kendi blogu."""
    sp = next((sp for sp in evidence.occurrence_specs(card, include_headers=True, include_info=True) if sp['key'] == key), {})
    return {'family': sp.get('sequence') or 'diger', 'tests': [key]}


def _flat(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip(' "\'“”.').lower()


def problem(row, d):
    """Karar kullanilamiyorsa nedeni, kullanilabiliyorsa ''. row: testin tam kaydi."""
    if d.get('verdict') not in (WRONG, RIGHT, WEAK):
        return 'verdict alani yanlis, dogru veya kanit_yetersiz olmali'
    if not str(d.get('reason') or '').strip():
        return 'reason bos'
    if d['verdict'] != WRONG:
        return ''
    quote, limit = _flat(d.get('quote')), _flat((row.get('limit') or {}).get('limit_text'))
    if not quote:
        return 'quote bos; yanlis olan cumle testin metninden kopyalanmali'
    if limit and len(re.findall(r'[^\W\d_]{2,}', quote.replace(limit, ' '))) < 2 and (limit in quote or quote in limit):
        return 'quote testin kendi limiti; limit yanlis sayilmaz'
    texts = []
    for f in block_controller.TEXT:
        v = row.get(f)
        for x in v if isinstance(v, list) else [v]:
            texts += [_flat(y) for y in x.values()] if isinstance(x, dict) else [_flat(x)]
    return '' if any(quote in t for t in texts) else 'quote testin metninde yok; birebir kopyalanmali'


def _doubtful(row, d):
    """'yanlis' karari bilinmeyen bir cihaz durumuna mi dayaniyor?"""
    if d.get('basis') != 'cihaz_durumu':
        return False
    states = {str(x.get('cihaz')): str(x.get('durum')) for x in (row.get('device_state') or {}).get('cihazlar') or []}
    name = str(d.get('device') or '').strip()
    return bool(OPEN_STATE.search(states[name])) if name in states else (
        not states or any(OPEN_STATE.search(v) for v in states.values()))


def _rows(card, keys):
    return {r['key']: r for r in block_controller._dossier(card, keys, full=True)}


def _ask(cfg, prompt, user, want, read, tools=((), {}), log=None):
    """Modele sorar; `want` icinden cevapsiz veya gecersiz kalanlar bir kez daha sorulur.
    read(cevap, kalan): (gecerli {istek: cevap}, {istek: neden}). Donen: gecerli cevaplar; hic cevap yoksa hata."""
    room, got, bad, error = runner.Room(agentic._out(cfg)), {}, {}, None
    for turn in range(2):
        left = [w for w in want if w not in got]
        if not left:
            break
        more = '\nYALNIZ su kayitlar icin cevap yaz, oncekiler alindi: %s' % json.dumps(
            [{'id': w[0], 'occurrence': w[1], 'neden': bad.get(w, 'cevap yazilmadi')} for w in left],
            ensure_ascii=False) if turn else ''
        try:
            out = runner.extract_json(runner.run_tool_loop(
                cfg, agentic.system_prompt(prompt), user + more, list(tools[0]), tools[1],
                max_rounds=4 if tools[0] else 1, log_path=log, max_tokens=room, thinking=True))
        except live.Aborted:
            raise
        except Exception as e:      # ilk sorudan gelen cevaplar korunur
            error = e
            break
        if not isinstance(out, dict):
            error = ValueError(room.why or 'model geçerli JSON döndürmedi')
            continue
        good, bad = read(out, left)
        got.update(good)
    if error and not got:
        raise error
    return got


def _log(card, name):
    return os.path.join(agentic.WORK, str(card), name)


def decide(card, block, items, cfg):
    """items: [{'x': bulgu, 'keys': karar verilecek testler}]. Donen: {(sira, test): karar}; cevapsiz kalan yoktur."""
    keys = list(dict.fromkeys(k for it in items for k in it['x']['tests']))
    rows, want = _rows(card, keys), [(i, k) for i, it in enumerate(items, 1) for k in it['keys']]
    ask = []
    for i, it in enumerate(items, 1):
        x = it['x']
        ask.append({'id': i, 'bulgu': x['issue'], 'istenen_duzeltme': x.get('correction') or '',
                    'yazildigi_test': x['key'], 'karar_verilecek': it['keys'],
                    'ilgili_testler': [k for k in x['tests'] if k not in it['keys']],
                    **({'onceki_yazisma': history(x)} if x.get('talk') else {})})
    defs, impls, _led = agentic._tools(card)
    defs = [d for d in defs if (d.get('function') or {}).get('name') != 'submit_analysis']
    impls.pop('submit_analysis', None)
    user = '%sBULGULAR:\n%s\nTEST_KAYITLARI:\n%s' % (card_info.prompt(card, keys), json.dumps(ask, ensure_ascii=False),
                                                   json.dumps(list(rows.values()), ensure_ascii=False))

    def read(out, left):
        good, bad = {}, {}
        for d in out.get('decisions') or []:
            if not isinstance(d, dict):
                continue
            at = next((w for w in left if str(w[0]) == str(d.get('id')) and w[1] == str(d.get('occurrence'))), None)
            if at is None:
                continue
            why = problem(rows.get(at[1]) or {}, d)
            if why:
                bad[at] = why
                continue
            weak = d['verdict'] == WRONG and _doubtful(rows[at[1]], d)
            good[at] = {'verdict': WEAK if weak else d['verdict'], 'quote': str(d.get('quote') or ''),
                        'reason': str(d['reason']).strip() + (' (Dayandığı cihaz durumu belirsiz.)' if weak else ''),
                        'correction': str(d.get('correction') or '').strip()}
        return good, bad
    bcfg = agent_decide.role_cfg(cfg, 'block')
    with live.task('blok', family=block['family'], tests=block['tests'], thinking=True, timeout=bcfg.get('timeout'),
                   decide=sorted({k for _i, k in want})) as tk:
        got = _ask(bcfg, 'block_verdict_system.md', user, want, read, (defs, impls),
                   _log(card, '_final_verdict_%s.jsonl' % re.sub(r'\W+', '_', block['tests'][0])))
        tk.result = {'issues': sum(v['verdict'] == WRONG for v in got.values())}
    return got


def answer(card, xs, cfg):
    """Kabul edilmeyen bulgular icin son kontrolun cevabi: {sira: {'again', 'reason', ...}}"""
    keys = list(dict.fromkeys(k for x in xs for k in x['tests']))
    ask = [{'id': i, 'bulgu': x['issue'], 'istenen_duzeltme': x.get('correction') or '', 'yazildigi_test': x['key'],
            'ilgili_testler': x['tests'], 'blok_kontrolcu': history(x)[-1]['kararlar']} for i, x in enumerate(xs, 1)]
    user = '%sBULGULAR:\n%s\nTEST_KAYITLARI:\n%s' % (
        card_info.prompt(card, keys), json.dumps(ask, ensure_ascii=False),
        json.dumps(list(_rows(card, keys).values()), ensure_ascii=False))

    def read(out, left):
        good, bad = {}, {}
        for a in out.get('answers') or []:
            at = next((w for w in left if isinstance(a, dict) and str(w[0]) == str(a.get('id'))), None)
            if at and a.get('decision') in ('vazgec', 'tekrar_sor'):
                good[at] = dict({k: str(a.get(k) or '').strip() for k in ('reason', 'evidence', 'issue', 'correction')},
                                again=a['decision'] == 'tekrar_sor')
            elif at:
                bad[at] = 'decision vazgec veya tekrar_sor olmali'
        return good, bad
    with live.task('son', tests=[x['key'] for x in xs], thinking=True, reply=True) as tk:
        got = _ask(agent_decide.role_cfg(cfg, 'final'), 'final_answer_system.md', user,
                   [(i, x['key']) for i, x in enumerate(xs, 1)], read, log=_log(card, '_final_answer.jsonl'))
        tk.result = {'issues': 0}
    return {i: a for (i, _k), a in got.items()}


def history(x):
    """Bulgunun yazismasi, modele verilecek bicimde."""
    out = []
    for t in x.get('talk') or []:
        if t['who'] == 'blok':
            out.append({'yazan': 'blok kontrolcü', 'bulgu': t.get('issue'), 'kararlar': [
                {'test': k, 'karar': v['verdict'], 'gerekce': v['reason']} for k, v in t['verdicts'].items()]})
        else:
            out.append({'yazan': 'son kontrol', 'cevap': t.get('reason'), 'yeni_kanit': t.get('evidence')})
    return out
