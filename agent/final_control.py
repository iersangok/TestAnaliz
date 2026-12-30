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
import glob
import hashlib
import json
import os
import re
import threading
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


def _written_at(r):
    """Sonucun metni en son ne zaman degisti (epoch)?"""
    try:
        at = time.mktime(time.strptime(str(r.get('at')), '%Y-%m-%d %H:%M:%S'))
    except ValueError:
        return float('inf')
    return max([at] + [r[k] for k in ('edited_at', 'restarted_at', 'forced_at') if isinstance(r.get(k), (int, float))])


def _last_reading(card):
    """Son kontrole gelmis en son kosunun okumalari: [{t, tests, end}]; rapor yazildiysa bos."""
    now = os.path.abspath(os.environ.get('TESTANALIZ_EVENTS') or '')
    paths = sorted(glob.glob(os.path.join(os.path.dirname(agentic.WORK), 'runs', '*', 'events.jsonl')), reverse=True)
    for path in [p for p in paths if os.path.abspath(p) != now][:20]:
        if (block_controller._load_json(os.path.join(os.path.dirname(path), 'meta.json')) or {}).get('demo'):
            continue
        mine, tasks = False, None
        with open(path, encoding='utf-8', errors='replace') as f:
            for raw in f:
                if not re.search(r'"type": "(?:run|final_chunks|task|task_end|report)"', raw[:80]):
                    continue        # dosyanin cogu modelin akan metnidir
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if e['type'] == 'run':
                    mine = str(e.get('card')) == str(card)
                elif e['type'] == 'final_chunks':
                    tasks = {}
                elif e['type'] == 'report':
                    tasks = {} if tasks is not None else None
                elif tasks is not None and e['type'] == 'task' and e.get('kind') == 'son':
                    tasks[e['id']] = {'t': e['t'], 'tests': [str(k) for k in e.get('tests') or []], 'end': None}
                elif tasks and e['type'] == 'task_end' and e.get('id') in tasks:
                    tasks[e['id']]['end'] = e
        if mine and tasks is not None:
            return list(tasks.values())
    return []


def _answer(card, idx, end):
    """Bolumun gunluge yazilmis son cevabi; olay kaydindaki sayilarla uyusmuyorsa None."""
    try:
        with open(os.path.join(agentic.WORK, str(card), '_final_control_%02d.jsonl' % idx), encoding='utf-8') as f:
            rows = [json.loads(x) for x in f if x.strip()][-max(1, end.get('calls') or 1):]
    except (OSError, ValueError):
        return None
    out = runner.extract_json(((rows[-1].get('message') or {}).get('content')) if rows else '')
    used = sum((x.get('usage') or {}).get('completion_tokens') or 0 for x in rows)
    ok = isinstance(out, dict) and used == end.get('tokens_out') and len(out.get('issues') or []) == end.get('issues')
    return out if ok else None


def _record(card, results, save=True):
    """Son kontrolun kaydi. Eski surum, kosu durdurulunca okunmus bolumleri kaydetmiyordu; bunlar model
    gunlugunden geri alinir. Yalniz testleri ayni olan ve okunduktan sonra metni degismeyen bolum alinir.
    save=False: dosyaya yazmaz (kosu surerken ayri surecte uretilen rapor motorun kaydini ezmesin)."""
    old = block_controller._load_json(_path(card)) or {}
    done, chunks = set(old.get('chunk_sigs') or []), _chunks(card, results)[1]
    if old.get('sig') == _sig(card, results) or all(_sig(card, c) in done for c in chunks):
        return old
    try:
        tasks, program = _last_reading(card), evidence.execution_order_keys(card)
        info = os.path.getmtime(card_info._path(card)) if os.path.exists(card_info._path(card)) else 0
        # bolumler sirayla baslatilir: gunluk numarasi, baslamis bolumler icindeki siradir
        first = sorted({t['tests'][0] for t in tasks if t['tests'] and t['tests'][0] in program}, key=program.index)
        found = {}
        for t in tasks:
            end = t['end'] or {'error': 'yarim'}
            c = next((c for c in chunks if [str(r.get('occurrence_key')) for r in c] == t['tests']), None)
            if not c or end.get('error') or end.get('aborted') or _sig(card, c) in done or \
                    max([info] + [_written_at(r) for r in c]) >= t['t']:
                continue
            out = _answer(card, first.index(t['tests'][0]), end)
            rows = {k: [x for x in (out or {}).get(k) or [] if isinstance(x, dict)] for k in ('issues', 'edits')}
            if out is not None and not {str(x.get('key')) for xs in rows.values() for x in xs} & set(program) - set(t['tests']):
                found[_sig(card, c)] = (set(t['tests']), rows)
    except Exception as e:          # geri alinamazsa bolumler yeniden okunur
        print('  son kontrol gunlugu okunamadi: %s' % str(e)[:200], flush=True)
        return old
    if not found:
        return old
    new = set().union(*(keys for keys, _rows in found.values()))
    rec = {k: [x for x in old.get(k) or [] if str(x.get('key')) not in new] + [
        x for _keys, rows in found.values() for x in rows[k]] for k in ('issues', 'edits')}
    rec.update(errors=[], sig=None, chunk_sigs=(old.get('chunk_sigs') or []) + list(found))
    if save:
        block_controller._save_json(_path(card), rec)
    print('  son kontrol: %d bolum onceki kosunun gunlugunden geri alindi' % len(found), flush=True)
    return rec


def _found(issues, tests):
    """Ekrana: bu testlerdeki bulgu sayisi ve henuz analiste gonderilmemis bulgular."""
    keys = {str(k) for k in tests}
    xs = [x for x in issues or [] if isinstance(x, dict) and str(x.get('key')) in keys and x.get('issue')]
    return {'found': len(xs), 'issues': [{k: x.get(k) for k in ('key', 'issue', 'correction')}
                                         for x in xs if not x.get('status')]}


def plan(card, results, coming):
    """Son kontrol baslamadan: onceki okumadan hangi bolumler gecerli? coming: metni bu kosuda yazilacak testler.
    Onceki okuma yoksa bos liste."""
    program = evidence.execution_order_keys(card)
    old = _record(card, [r for r in results if str(r.get('occurrence_key')) in program])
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
        out.append({'tests': keys, 'state': 'kayitli' if kept else 'yenilenir',
                    **_found(old.get('issues') if kept else [], keys)})
    return out


def review(card, results, cfg, lanes=None, old=None, restarts=None):
    """AI denetimi; geri gonderilen testleri ve onerilen dil duzeltmelerini dondurur. old: onceki kayit;
    icindeki hicbir test degismemis bolum yeniden okunmaz. restarts: son kontrol yeniden baslatilirsa suren
    ve hata almis bolumler bastan okunur, okunmus bolumler korunur.

    Bulgu, butun bolumler beklenmeden analiste gider: testi okuyan bolum bitmis olmali ve bos kanal kalmali. Bos kanal
    once okunmamis bolume verilir. Bolumler ortak test okumadigi icin erken duzelen metin baska bolumu etkilemez.
    Her bolum ve her geri gonderme bitince kayit yazilir (sig yok): durdurulan kosu kaldigi yerden surer.
    `status` alani olmayan bulgu henuz analiste gonderilmemistir."""
    lanes = lanes or Lanes(4)
    good, chunks = _chunks(card, results)
    parts = [([str(r.get('occurrence_key')) for r in c], _sig(card, c)) for c in chunks]
    done = set((old or {}).get('chunk_sigs') or [])
    same, chunks = [c for c in chunks if _sig(card, c) in done], [c for c in chunks if _sig(card, c) not in done]
    tests = [[str(r.get('occurrence_key')) for r in c] for c in chunks]
    keys = {str(r.get('occurrence_key')) for c in same for r in c}
    kept = {k: [x for x in (old or {}).get(k) or [] if str(x.get('key')) in keys] for k in ('issues', 'edits')}
    waiting = [x for x in kept['issues'] if not x.get('status')]        # okundu, kosu durdugu icin gonderilmedi
    kept['issues'] = [x for x in kept['issues'] if x.get('status')]
    live.emit('final_chunks', count=len(chunks), kept=len(same), chunks=[
        {'tests': ks, 'state': 'kayitli' if sig in done else 'yenilenir',
         **_found(old.get('issues') if sig in done else [], ks)} for ks, sig in parts])
    lock, texts = threading.Lock(), {str(r.get('occurrence_key')): r for r in good}
    todo, reading, read, failed = list(range(len(chunks))), set(), {}, {}      # bolum numaralari
    begun, seen, sent = set(), set(), []       # islenen testler, islenen bulgular (id), analiste gidenler
    if restarts and not chunks and not restarts.final:
        restarts.hot_final = False

    def rows(k):
        return [x for i in sorted(read) for x in read[i].get(k) or [] if isinstance(x, dict)]

    def found():
        """Bu okumanin bulgulari, test basina: {anahtar: [bulgu]}."""
        out = {}
        for x in waiting + rows('issues'):
            if str(x.get('key')) in texts and x.get('issue'):
                out.setdefault(str(x['key']), []).append(x)
        return out

    def record():
        """Kaydedilecek bulgular ve dil duzeltmeleri. Yeniden yazilan testin eski metnine ait duzeltme gecersizdir."""
        issues = found()
        return {'issues': [x for xs in issues.values() for x in xs] + kept['issues'],
                'edits': [e for e in rows('edits') + kept['edits'] if str(e.get('key')) not in issues]}

    def store():
        body = dict(record(), errors=[], sig=None, chunk_sigs=[
            _sig(card, [texts[str(r.get('occurrence_key'))] for r in c])
            for c in same + [c for i, c in enumerate(chunks) if i in read]])
        try:
            block_controller._save_json(_path(card), body)
        except OSError as e:        # ara kayit yazilamasa da son kontrol surer
            print('  son kontrol ara kaydi yazilamadi: %s' % str(e)[:200], flush=True)

    def one(i):
        while True:
            turn = restarts.finals if restarts else 0
            try:
                with live.restarted(restarts and restarts.hot_final), live.abortable('son'):
                    out = _review_chunk(card, cfg, i, chunks[i])
                with lock:
                    read[i] = out
                    store()
                live.emit('final_chunk', tests=tests[i], **_found(out.get('issues'), texts))
                return i, None, turn
            except live.Aborted:
                continue
            except Exception as e:
                return i, str(e)[:200] or type(e).__name__, turn

    def send(key, xs, again):
        r = texts[key]
        ok, note = False, 'daha once geri gonderildi'
        if agentic.user_text(r):
            note = 'metin kullanicinin; degistirilmedi'
        elif not again and not any(t.get('source') == SOURCE for t in r.get('triggers') or []):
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
                note = str(e)[:200] or type(e).__name__
        with lock:
            for x in xs:
                x.update(status='resolved' if ok else 'needs_review', note=note)
            if not again:           # ikinci kez gelen bulguda ilk duzeltme suruyor olabilir
                texts[key] = agentic._read_result(card, key) or r
            store()
        live.emit('final_done', key=key, ok=ok, note=note)      # gonderilmeyen testi de ekran bekletmesin

    def take():
        if todo:
            i = todo.pop(0)
            reading.add(i)
            return lambda: one(i)
        with lock:
            # kendi bolumu okunmamis testin baska bulgusu cikabilir: hepsi birlikte gitsin
            unread = {k for i in [*reading, *failed] for k in tests[i]} if reading else ()
            for key, xs in found().items():
                xs = [x for x in xs if id(x) not in seen]
                if xs and key not in unread:
                    again = key in begun
                    begun.add(key)
                    seen.update(map(id, xs))
                    return lambda: send(key, xs, again)

    def finished(out):
        if not out:                 # geri gonderme bitti
            return
        i, error, turn = out
        reading.discard(i)
        failed.pop(i, None)
        if error:
            failed[i] = (error, turn)
        if restarts and not todo and not reading:
            restarts.final = False
            todo.extend(i for i in sorted(failed) if failed[i][1] < restarts.finals)
            if not todo and not restarts.final:
                restarts.hot_final = False
    lanes.drain(take, finished)
    return dict(record(), errors=[failed[i][0] for i in sorted(failed)], sent=sorted(sent),
                unread=sorted({k for i in failed for k in tests[i]}))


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
    rec = _record(card, results, save=ai) or {}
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
