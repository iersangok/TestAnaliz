# -*- coding: utf-8 -*-
"""Son Kontrol (Katman F): tum testler bittikten sonra raporun butununu denetler.

1. Kural tabanli: eksik, guncel olmayan, denetimden gecmeyen testleri isaretler.
2. AI: yurutme sirasindaki testleri birlikte okur. Icerik celiskisi olan testi analiste geri
   gonderir (test basina en cok bir kez); dil hatasini duzeltir. Sayi, malzeme, ag veya
   olumsuzluk degistiren duzeltme uygulanmaz.
3. Cikti: agentic_<kart>.json ve .md. Test basina kayitlara dokunulmaz.
ai=False: hicbir model calismaz, kayitli sonuclarin su anki hali yazilir. Yarida kalan kosunun raporu boyle
uretilir; son kontrolun okumadigi testler `final_control.unread_tests` ve `note` alanlarinda durur.
"""
import copy
import hashlib
import json
import os
import re
import time
from collections import Counter

import agent_decide
import agentic
import block_controller
import card_info
import evidence
import limits
import live
import manual
import runner
from lanes import Lanes

CHUNK = 20
FIELDS = ('q1', 'q2', 'q3', 'q5', 'q6_prev', 'q6_next')
SOURCE = 'final_control'
_NEG = re.compile(r'\b(?:değil\w*|yok\w*|hiç\w*|asla|\w+m[ae]z(?:se|sa|lar|ler)?'
                  r'|\w+m[ae]m\w+|\w+m[ae]y\w+|\w+m[ae]d[ıi]\w*|\w+m[ae](?:sı|si)?)\b', re.I)


def _path(card):
    return os.path.join(agentic.CACHE, str(card), '_final_control.json')


def _sig(card, results):
    body = [(r.get('occurrence_key'), r.get('analysis')) for r in results]
    if card_info.text(card):
        body.append(card_info.signature(card))
    told = {k: card_info.signature(card, k) for k, _a in body[:len(results)] if k and card_info.text(card, k)}
    if told:
        body.append(told)
    forced = {str(r.get('occurrence_key')): r['forced_at'] for r in results if r.get('forced_at')}
    if forced:              # bastan analiz: metin ayni ciksa da yeniden okunur
        body.append({'forced': forced})
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True)
                          .encode('utf-8')).hexdigest()[:16]


def _tokens(card, text):
    t = str(text or '')
    nets = {n for n in evidence.card_obj(card).nets if len(n.strip('/')) > 1}
    return (Counter(limits.numbers(t)), Counter(re.findall(r'\b[A-Z]{1,4}\d+\w*\b', t)),
            Counter({n: t.count(n) for n in nets if n in t}), len(_NEG.findall(t)),
            Counter(w for w in re.findall(r'\w+', t) if limits.unit_info(w)))


def edit_problem(card, analysis, e):
    """Duzeltme guvenliyse '', degilse ret nedeni."""
    if e.get('field') not in FIELDS:
        return 'alan duzeltilemez'
    old, new = str(e.get('old') or ''), str(e.get('new') or '')
    value = analysis.get(e['field'])
    if not old or not new:
        return 'metin bos'
    hits = sum(str(x).count(old) for x in (value if isinstance(value, list) else [value]))
    if hits != 1:
        return 'eski metin alanda tek gecmiyor'
    if not 0.5 <= len(new) / len(old) <= 2:
        return 'duzeltme kapsami fazla genis'
    if _tokens(card, old) != _tokens(card, new):
        return 'sayi, birim, malzeme, ag veya olumsuzluk degisiyor'
    return ''


def _apply(analysis, e):
    v = analysis[e['field']]
    analysis[e['field']] = ([str(x).replace(e['old'], e['new']) for x in v] if isinstance(v, list)
                            else v.replace(e['old'], e['new']))


def _review_chunk(card, cfg, idx, results):
    rows = []
    for r in results:
        a, cc = r.get('analysis') or {}, r.get('condition_card') or {}
        rows.append({'key': r.get('occurrence_key'), 'test': r.get('test'),
                     'aciklama': (cc.get('execution_step') or {}).get('description'),
                     'program_adimi': (cc.get('execution_step') or {}).get('aciklama'),
                     'cihaz': cc.get('instrument'),
                     'limit': (cc.get('facts') or {}).get('limit_text'), 'mode': cc.get('mode'),
                     # metin ile sayisal alan celisiyorsa analizdeki ikinci sinir uydurma degildir
                     **({'limit_celiskisi': cc['facts'].get('limit_field')}
                        if (cc.get('facts') or {}).get('conflict') else {}),
                     'intent': cc.get('intent'), 'nets': cc.get('nets'),
                     'q4': [x.get('ref') for x in a.get('q4') or [] if isinstance(x, dict)],
                     **{k: a.get(k) for k in FIELDS}})
    room = runner.Room(agentic._out(cfg))       # obur ajanlarla ayni sinir; kesilirse artar
    with live.task('son', tests=[r['key'] for r in rows], thinking=True) as tk:
        content = runner.run_tool_loop(
            agent_decide.role_cfg(cfg, 'final'), agentic.system_prompt('final_control_system.md'),
            card_info.prompt(card, [r['key'] for r in rows]) + 'TESTLER:\n' + json.dumps(rows, ensure_ascii=False), [], {}, max_rounds=1,
            log_path=os.path.join(agentic.WORK, str(card), '_final_control_%02d.jsonl' % idx),
            max_tokens=room, thinking=True)
        out = runner.extract_json(content)
        tk.result = {'issues': len((out or {}).get('issues') or []) if isinstance(out, dict) else 0}
    if not isinstance(out, dict):
        raise ValueError(room.why or 'model geçerli JSON döndürmedi')
    return out


def _chunks(card, results):
    good = [r for r in results if not (r.get('analysis') or {}).get('error')]
    return good, [good[i:i + CHUNK] for i in range(0, len(good), CHUNK)]


def plan(card, results, coming):
    """Son kontrol baslamadan: onceki okumadan hangi bolumler gecerli? coming: metni bu kosuda yazilacak testler.
    Onceki okuma yoksa bos liste."""
    old, program = block_controller._load_json(_path(card)) or {}, evidence.execution_order_keys(card)
    done = set(old.get('chunk_sigs') or [])
    if not done and not old.get('sig'):
        return []
    rows = {str(r.get('occurrence_key')): r for r in results if str(r.get('occurrence_key')) in program}
    whole = not coming and old.get('sig') == _sig(card, list(rows.values()))
    rows.update({k: {'occurrence_key': k} for k in coming if k in program})
    chunks = _chunks(card, sorted(rows.values(), key=lambda r: program.index(str(r['occurrence_key']))))[1]
    out = []
    for c in chunks:
        keys = [str(r['occurrence_key']) for r in c]
        kept = whole or not set(keys) & set(coming) and _sig(card, c) in done
        out.append({'tests': keys, 'state': 'kayitli' if kept else 'yenilenir'})
    return out


def review(card, results, cfg, lanes=None, old=None, restarts=None):
    """AI denetimi; geri gonderilen testleri ve onerilen dil duzeltmelerini dondurur. old: onceki kayit;
    icindeki hicbir test degismemis bolum yeniden okunmaz. restarts: son kontrol yeniden baslatilirsa suren
    ve hata almis bolumler bastan okunur, okunmus bolumler korunur."""
    lanes = lanes or Lanes(4)
    good, chunks = _chunks(card, results)
    rec, done = {'issues': [], 'edits': [], 'errors': []}, set((old or {}).get('chunk_sigs') or [])
    same, chunks = [c for c in chunks if _sig(card, c) in done], [c for c in chunks if _sig(card, c) not in done]
    keys = {str(r.get('occurrence_key')) for c in same for r in c}
    kept = {k: [x for x in (old or {}).get(k) or [] if str(x.get('key')) in keys] for k in ('issues', 'edits')}
    live.emit('final_chunks', count=len(chunks))

    def one(i):
        while True:
            turn = restarts.finals if restarts else 0
            try:
                with live.restarted(restarts and restarts.hot_final), live.abortable('son'):
                    return _review_chunk(card, cfg, i, chunks[i])
            except live.Aborted:
                continue
            except Exception as e:
                return {'error': str(e)[:200] or type(e).__name__, 'turn': turn}
    outs, todo = {}, list(range(len(chunks)))
    while todo:
        outs.update(zip(todo, lanes.map(one, todo)))
        todo = []
        if restarts:
            restarts.final = False
            todo = [i for i, out in outs.items() if out.get('error') and out['turn'] < restarts.finals]
    if restarts and not restarts.final:
        restarts.hot_final = False
    failed = set()
    for i, out in outs.items():
        if out.get('error'):
            rec['errors'].append(out['error'])
            failed |= {str(r.get('occurrence_key')) for r in chunks[i]}
        for k in ('issues', 'edits'):
            rec[k] += [x for x in (out.get(k) or []) if isinstance(x, dict)]
    rec['unread'] = sorted(failed)
    by_key = {str(r.get('occurrence_key')): r for r in good}
    grouped = {}
    for x in rec['issues']:
        if str(x.get('key')) in by_key and x.get('issue'):
            grouped.setdefault(str(x['key']), []).append(x)
    rec['issues'] = [x for xs in grouped.values() for x in xs]

    sent = []

    def send(item):
        key, xs = item
        r = by_key[key]
        used = any(t.get('source') == SOURCE for t in r.get('triggers') or [])
        ok, note = False, 'daha once geri gonderildi'
        if agentic.user_text(r):
            note = 'metin kullanicinin; degistirilmedi'
        elif not used:
            sent.append(key)
            try:
                res = agentic.escalate_test(
                    card, str(r['test']), cfg, source=SOURCE, occurrence=key, key=key,
                    feedback='\n'.join('[son_kontrol] %s (duzeltme: %s)' % (
                        x['issue'], x.get('correction') or '') for x in xs))
                ok = bool(res) and not agentic.needs_repair(res.get('deterministic_issues'),
                                                            res.get('verifier'))
                note = '' if ok else 'onarimdan sonra denetimden gecmedi'
            except Exception as e:
                note = str(e)[:200]
        for x in xs:
            x.update(status='resolved' if ok else 'needs_review', note=note)
    lanes.map(send, grouped.items())
    # yeniden yazilan testin eski metnine ait duzeltmeler gecersizdir
    rec['edits'] = [e for e in rec['edits'] if str(e.get('key')) not in grouped]
    for k, xs in kept.items():
        rec[k] += xs
    rec['sent'] = sorted(sent)
    return rec


def _summary(card):
    return block_controller._load_json(os.path.join(
        block_controller.OUT, 'block_controller_summary_%s.json' % card)) or {}


def _unaudited(card, results):
    """Metni son blok denetiminden sonra yazilan testler: ozetteki bulgular eski metinlerine aittir."""
    at = _summary(card).get('at') or ''
    edited = lambda r: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['edited_at'])) if r.get('edited_at') else ''  # noqa: E731
    return {str(r['occurrence_key']) for r in results if at and max(str(r.get('at') or ''), edited(r)) > at}


def _block_reviews(card, skip=()):
    out = {}
    for fd in _summary(card).get('findings') or []:
        if str(fd.get('occurrence_key')) not in skip and fd.get('status') in ('deferred_max_rounds', 'user_text', 'failed', 'major_open'):
            out.setdefault(str(fd.get('occurrence_key')), []).append(fd.get('issue'))
    return out


def _only_approved(s, doc):
    """Blok ozetini acik tutan bulgularin hepsi kullanicinin onayladigi testlerde mi?"""
    ok = {t['key'] for t in doc.get('tests') or [] if t['status'] == 'onayli' and (t['manual'] or {}).get('approved')}
    left = {str(f.get('occurrence_key')) for f in s.get('findings') or []
            if f.get('status') in block_controller.OPEN_MAJOR}
    return bool(left) and left <= ok and not s.get('legacy_unverified_chunks') and bool(
        (s.get('trigger_reconciliation') or {}).get('match'))


def handoff(card, program, doc, unaudited=()):
    """Rapor Kart Hata Bulma Asistanina aktarilabilir mi? Engeller kullaniciya gosterilir."""
    n, fc, why = doc['counts'], doc['final_control'], []
    if n['missing']:
        why.append('%d test analiz edilmedi.' % n['missing'])
    if n['needs_review']:
        why.append('%d test incelenmeli.' % n['needs_review'])
    s = _summary(card)
    seen = {k for c in s.get('chunks') or [] for k in c.get('occurrence_keys') or []}
    if s.get('chunk_errors'):
        why.append('Blok kontrolcü %d bloğu denetleyemedi.' % s['chunk_errors'])
    elif unaudited or not set(program) - set(doc['missing_tests']) <= seen:
        why.append('Blok kontrolcü bütün testleri denetlemedi.')
    elif s.get('status') != 'complete' and not _only_approved(s, doc):
        why.append('Blok kontrolcünün açık bulgusu var.')
    if not fc['reviewed']:
        why.append('Son kontrol tamamlanmadı.')
    return {'ready': not why, 'reasons': why}


def finalize(card, cfg, load, syn=None, validation=None, expected=None, lanes=None, ai=True, restarts=None,
             blocks=None):
    """load(): guncel sonuc listesi. Donen: agentic JSON nesnesi (dosyalar da yazilir).
    blocks(keys): bu testlerin bloklarini yeniden denetler. Son kontrolun yeniden yazdirdigi metni blok kontrolcu
    de okur; o da degistirirse son kontrol o bolumu bir daha okur. Son kontrol bir testi en cok bir kez, blok
    kontrolcu en cok MAX_ESCALATIONS kez geri gonderir; tekrar bu yuzden biter."""
    program = evidence.execution_order_keys(card)
    current = lambda: [r for r in load() if str(r.get('occurrence_key')) in program]  # noqa: E731
    results = current()
    rec = block_controller._load_json(_path(card)) or {}
    if restarts:
        restarts.final = False      # asagida zaten okunacak
    if rec.get('sig') != _sig(card, results):
        old, rec = rec, {}
        while ai and results:
            rec = review(card, results, cfg, lanes, old, restarts)
            results = current()
            unread, sent = set(rec.pop('unread')), rec.pop('sent')
            rec['sig'] = _sig(card, results)
            rec['chunk_sigs'] = [_sig(card, c) for c in _chunks(card, results)[1]
                                 if not unread & {str(r.get('occurrence_key')) for r in c}]
            # hata varsa yalniz okunan bolumler saklanir (sig yok): sonraki denemede okunamayanlar okunur
            block_controller._save_json(_path(card), dict(rec, sig=None) if rec['errors'] else rec)
            if not sent or not blocks:
                break
            blocks(sent)
            results = current()
            if rec['sig'] == _sig(card, results):
                break
            old = rec
        if not ai:          # okunmus bolumlerin bulgulari ve dil duzeltmeleri gecerlidir
            done = set(old.get('chunk_sigs') or [])
            keys = {str(r['occurrence_key']) for c in _chunks(card, results)[1] if _sig(card, c) in done for r in c}
            rec = {k: [x for x in old.get(k) or [] if str(x.get('key')) in keys] for k in ('issues', 'edits')}
            rec['chunk_sigs'] = sorted(done)
    reviewed, done = bool(rec.get('sig')) and not rec.get('errors'), set(rec.get('chunk_sigs') or [])
    unread = [] if reviewed else [str(r['occurrence_key']) for c in _chunks(card, results)[1]
                                  if _sig(card, c) not in done for r in c]
    note = '' if reviewed else 'Son kontrol tamamlanmadı%s' % (
        ': %d testi henüz okumadı.' % len(unread) if unread else '.')
    unaudited = set() if ai else _unaudited(card, results)
    results = copy.deepcopy(results)
    by_key = {str(r['occurrence_key']): r for r in results}
    applied, rejected = [], []
    for e in rec.get('edits') or []:
        r = by_key.get(str(e.get('key')))
        why = ('test bulunamadi' if not r else 'metin elle duzenlenmis' if r.get('edit')
               else edit_problem(card, r['analysis'], e))
        if why:
            rejected.append(dict(e, why=why))
        else:
            _apply(r['analysis'], e)
            applied.append(e)
    blocks, tests = _block_reviews(card, unaudited), []
    for r in results:
        key, reasons = str(r['occurrence_key']), []
        cc = evidence.condition_card(card, str(r['test']), key)
        stale = agentic.load_cached(card, key, cc) is None
        if stale:
            reasons.append('Girdi değişmiş; analiz güncel değil.')
        if r.get('incomplete') and not ai:
            reasons.append('Analiz yarım kaldı; düzeltme turu bitmedi.')
        elif agentic.needs_repair(r.get('deterministic_issues'), r.get('verifier')):
            reasons.append('Denetim bulguları giderilemedi.')
        reasons += ['Blok Denetleyici: %s' % x for x in blocks.get(key, [])]
        reasons += ['Son kontrol: %s' % x['issue'] for x in rec.get('issues') or []
                    if str(x.get('key')) == key and x.get('status') != 'resolved']
        r['review_reasons'] = reasons
        # onay kontrollerin itirazini kapatir; girdisi degisen sonucu gecerli kilmaz
        open_ = bool(reasons) and (stale or not r.get('approved'))
        f = cc.get('facts') or {}
        tests.append({
            'key': key, 'test': r['test'], 'order': program.index(key),
            'description': (cc.get('execution_step') or {}).get('description'),
            'sequence': (cc.get('occurrence') or {}).get('sequence'),
            'is_group': (cc.get('occurrence') or {}).get('is_container'),
            'status': 'incele' if open_ else 'onayli', 'review_reasons': reasons,
            'manual': manual.marks(r), 'input_changed': stale, 'text_version': r.get('edited_at'),
            'mode': cc.get('mode'), 'intent': cc.get('intent'), 'nets': cc.get('nets'),
            'instrument': (cc.get('instrument') or {}).get('device'),
            'limit': {k: f.get(k) for k in ('limit_text', 'lo', 'hi', 'unit', 'unit_note',
                                            'conflict', 'symbolic')},
            'analysis': {k: v for k, v in r['analysis'].items() if k != '_meta'},
            'repair_rounds': r.get('repair_rounds'), 'analyzed_at': r.get('at')})
    tests.sort(key=lambda t: t['order'])
    missing = [k for k in (expected or program) if k not in by_key]
    doc = {
        'schema_version': '1.0', 'card': str(card), 'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'status': 'tamam' if not missing and all(t['status'] == 'onayli' for t in tests)
                  and rec.get('sig') else 'incele',
        'counts': {'tests': len(tests), 'needs_review': sum(t['status'] == 'incele' for t in tests),
                   'missing': len(missing)},
        'card_overview': {k: v for k, v in (syn or {}).items() if k != '_meta'},
        'tests': tests, 'missing_tests': missing,
        'final_control': {'reviewed': reviewed, 'unread_tests': unread, 'note': note,
                          'errors': rec.get('errors') or [], 'issues': rec.get('issues') or [],
                          'applied_edits': applied, 'rejected_edits': rejected}}
    doc['handoff'] = handoff(card, program, doc, unaudited)
    md = agentic.render(card, syn or {}, results, validation, note)
    path = os.path.join(os.path.dirname(md), 'agentic_%s.json' % card)
    block_controller._save_json(path, doc)
    doc['paths'] = [path, md]
    return doc
