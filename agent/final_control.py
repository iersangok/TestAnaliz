# -*- coding: utf-8 -*-
"""Son Kontrol (Katman F): tum testler bittikten sonra raporun butununu denetler.

1. Kural tabanli: eksik, guncel olmayan, denetimden gecmeyen testleri isaretler.
2. AI: yurutme sirasindaki testleri birlikte okur, dil hatasini duzeltir. Icerik bulgusuna once testin blok
   kontrolcusu bakar (verdicts.py); yalniz onayladigi bulgu analiste gider (test basina en cok bir kez). Sayi, malzeme, ag veya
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
import verdicts
from lanes import Lanes

CHUNK = 20
NO_INFO = 'analiz_edilemedi'     # raporda, bilgisi eksik (hat veya malzeme) testin durumu
FIELDS = ('q1', 'q2', 'q3', 'q5', 'q6_prev', 'q6_next')
SOURCE = 'final_control'
ROUNDS = 2              # bir bulgu blok kontrolcuye en cok kac kez sorulur
OTHERS = 3              # bir bulguda karar istenecek baska test sayisi
CLOSED = ('resolved', 'withdrawn', 'closed')    # kapanan bulgu; withdrawn: son kontrol vazgecti, closed: obur test duzeltildi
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


def _review_chunk(card, cfg, idx, results, told=()):
    """told: metni degismemis testlerde daha once karara baglanan bulgular."""
    rows = []
    for r in results:
        if (r.get('verifier') or {}).get('info_missing'):       # okunacak analiz yok; yeri bolumde kalir ki obur bolumler kaymasin
            continue
        a, cc = r.get('analysis') or {}, r.get('condition_card') or {}
        rows.append({'key': r.get('occurrence_key'), 'test': r.get('test'),
                     'aciklama': (cc.get('execution_step') or {}).get('description'),
                     'program_adimi': (cc.get('execution_step') or {}).get('aciklama'),
                     'cihaz': cc.get('instrument'),
                     'limit': agentic.limit_of(r), **agentic.limit_basis(r), 'mode': cc.get('mode'),
                     # metin ile sayisal alan celisiyorsa analizdeki ikinci sinir uydurma degildir
                     **({'limit_celiskisi': cc['facts'].get('limit_field')}
                        if (cc.get('facts') or {}).get('conflict') else {}),
                     'intent': cc.get('intent'), 'nets': agentic.nets_of(r),
                     'q4': [x.get('ref') for x in a.get('q4') or [] if isinstance(x, dict)],
                     **{k: a.get(k) for k in FIELDS}})
    if not rows:
        return {'issues': [], 'edits': []}
    room = runner.Room(agentic._out(cfg))       # obur ajanlarla ayni sinir; kesilirse artar
    with live.task('son', tests=[r['key'] for r in rows], thinking=True) as tk:
        user = card_info.prompt(card, [r['key'] for r in rows]) + 'TESTLER:\n' + json.dumps(rows, ensure_ascii=False) + (
            '\nKARARA_BAGLANANLAR:\n' + json.dumps(told, ensure_ascii=False) if told else '')
        more = ''
        for _ in range(2):          # bulgu listesi olmayan cevap "bulgu yok" sayilmaz, bir kez daha sorulur
            out = runner.extract_json(runner.run_tool_loop(
                agent_decide.role_cfg(cfg, 'final'), agentic.system_prompt('final_control_system.md'),
                user + more, [], {}, max_rounds=1,
                log_path=os.path.join(agentic.WORK, str(card), '_final_control_%02d.jsonl' % idx),
                max_tokens=room, thinking=True))
            why = runner.list_problem(out, 'issues')
            if not why or not isinstance(out, dict):
                break
            more = runner.ask_again(why, 'issues')
        tk.result = {'issues': 0 if why else len(out['issues'])}
    if why:
        raise ValueError(room.why or ('model bulgu listesi döndürmedi' if isinstance(out, dict) else
                                      'model geçerli JSON döndürmedi'))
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
                elif tasks is not None and e['type'] == 'task' and e.get('kind') == 'son' and not e.get('reply'):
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
    ok = not runner.list_problem(out, 'issues') and used == end.get('tokens_out') and len(out['issues']) == end.get('issues')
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


def _shown(x):
    return dict({k: x.get(k) for k in ('key', 'issue', 'correction')}, **(
        {'id': x['id'], 'tests': x['tests'], 'st': _stage(x)} if x.get('tests') else {}))


def _text_sig(r):
    return hashlib.sha256(json.dumps([r.get(k) for k in ('analysis', 'edited_at', 'restarted_at', 'forced_at')],
                                     ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def _involve(x, texts, by_no):
    """Bulgunun ilgilendirdigi testler; ilki bulgunun yazildigi testtir. Model `other` yazmadiysa metindeki numaralar."""
    key, given = str(x['key']), x.get('other')
    given = [str(k) for k in (given if isinstance(given, list) else [given] if given else [])]
    others = [k for k in (k if k in texts else by_no.get(k) for k in given) if k] or [
        k for no, k in by_no.items() if k and re.search(r'(?<![\w.])%s(?!\w|\.\d)' % re.escape(no), str(x['issue']))]
    x['tests'] = [key] + [k for k in dict.fromkeys(others) if k != key][:OTHERS]
    x['id'] = hashlib.sha1(('%s|%s' % (key, x['issue'])).encode('utf-8')).hexdigest()[:10]


def _asked(x):
    return [t for t in x.get('talk') or [] if t['who'] == 'blok']


def _verdict(x, key=None):
    return ((_asked(x) or [{}])[-1].get('verdicts') or {}).get(key or str(x['key'])) or {}


def _stage(x):
    """Acik bulgunun sirasi: 'ask' blok karari, 'reply' son kontrolun cevabi, 'fix' analist."""
    last = (x.get('talk') or [None])[-1]
    if not last or last['who'] == 'son' or not last.get('done'):
        return 'ask'
    return 'fix' if _verdict(x).get('verdict') == verdicts.WRONG else 'reply'


def source_of(x):
    """Kapanmayan son kontrol bulgusunun oykusu, tek satir."""
    start, talk = 'Son kontrol buldu, ', _asked(x)
    if x.get('stuck') == 'blok':
        return start + 'blok kontrol cevabı tamamlayamadı'
    if x.get('stuck') == 'son':
        return start + 'blok kontrol kabul etmedi, son kontrol cevabı tamamlayamadı'
    v = _verdict(x).get('verdict')
    if v == verdicts.WEAK:
        return start + 'blok kontrol kanıtı yetersiz gördü'
    if v == verdicts.RIGHT:
        twice = len(talk) > 1 and all(t['verdicts'].get(str(x['key']), {}).get('verdict') == v for t in talk)
        return start + ('blok kontrol iki kez reddetti' if twice else 'blok kontrol reddetti')
    why = {'metin kullanicinin; degistirilmedi': 'metin sizin olduğu için değiştirilmedi',
           'daha once geri gonderildi': 'düzeltme hakkı bitmişti',
           'onarimdan sonra denetimden gecmedi': 'düzeltme verifier\'dan geçemedi'}.get(x.get('note'), 'düzeltme yapılamadı')
    return start + ('blok kontrol onayladı, ' if v else '') + why


COUNTS = ('asked', 'accepted', 'rejected', 'weak', 'unanswered', 'withdrawn', 'disputed')


def _judged(issues):
    """{bulgu: [sayilacak alanlar]}: blok kontrolcunun karari ve bulgunun sonu. Kart bilgisi icermez."""
    out = {}
    for x in issues or []:
        if not _asked(x) or not x.get('status') or x.get('of'):     # of: ayni bulgunun obur teste yazilan kopyasi
            continue
        got = [v['verdict'] for v in _asked(x)[-1]['verdicts'].values()]
        said = ('accepted' if verdicts.WRONG in got else 'unanswered' if x.get('stuck') == 'blok' else
                'weak' if verdicts.WEAK in got else 'rejected')
        end = {'withdrawn': 'withdrawn'}.get(x['status'], None if said in ('accepted', 'unanswered') or x.get('stuck') else 'disputed')
        out[x['id']] = ['asked', said] + ([end] if end else [])
    return out


def verdict_counts(judged):
    names = [n for row in (judged or {}).values() for n in row]
    return {k: names.count(k) for k in COUNTS}


def _born(r):
    """Test bastan analiz edilince veya elle yazilinca degisir: eski bulgularin gecmisi artik ona ait degildir."""
    return [r.get(k) for k in ('input_fingerprint', 'restarted_at', 'forced_at', 'edited_at')]


def _why(x):
    """Isi biten bulgunun nedeni, ekran icin."""
    if x.get('status') == 'withdrawn':
        return 'Blok kontrol: %s' % _verdict(x)['reason'] if _verdict(x) else ''
    return source_of(x) + '.' if x.get('status') == 'needs_review' else ''


def _past(issues, by_key, old=None):
    """Isi biten bulgularin gecmisi, test basina: {anahtar: {end, issue, why, born}}. Bolum yeniden okunsa da ekranda
    kalsin diye bulgulardan ayri saklanir. Ayni testte duzelmeyen bulgu one gecer."""
    out = {k: v for k, v in (old or {}).items() if k in by_key and v.get('born') == _born(by_key[k])}
    now = {}
    for x in issues or []:
        key = str(x.get('key'))
        if key in by_key and x.get('status') and x.get('issue'):
            now.setdefault(key, []).append(x)
    rank = ('closed', 'withdrawn', 'resolved', 'needs_review')
    for key, xs in now.items():
        x = max(xs, key=lambda x: rank.index(x['status']) if x['status'] in rank else -1)
        out[key] = {'end': x['status'], 'issue': x['issue'], 'why': _why(x), 'born': _born(by_key[key])}
    return out


def _shown_past(past, tests, issues=()):
    """Ekrana: bu testlerin isi bitmis bulgulari; hala acik bulgusu olan test haric."""
    live_ = {str(x.get('key')) for x in issues or [] if not x.get('status')}
    return [dict({k: past[t][k] for k in ('end', 'issue', 'why')}, key=t) for t in tests if t in past and t not in live_]


def _found(issues, tests):
    """Ekrana: bu testlerdeki bulgu sayisi ve henuz analiste gonderilmemis bulgular."""
    keys = {str(k) for k in tests}
    xs = [x for x in issues or [] if isinstance(x, dict) and str(x.get('key')) in keys and x.get('issue')]
    return {'found': len([x for x in xs if x.get('status') != 'closed']), 'issues': [_shown(x) for x in xs if not x.get('status')]}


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
    past = _past(old.get('issues'), {k: r for k, r in rows.items() if k not in coming}, old.get('past'))
    out = []
    for c in chunks:
        keys = [str(r['occurrence_key']) for r in c]
        kept = whole or not set(keys) & set(coming) and _sig(card, c) in done
        out.append({'tests': keys, 'state': 'kayitli' if kept else 'yenilenir',
                    **_found(old.get('issues') if kept else [], keys),
                    'past': _shown_past(past, keys, old.get('issues') if kept else [])})
    return out


def _reopened(rec):
    """Onceki kosuda cevapsiz kalan bulgular (blok kontrolcu veya son kontrol hata almis) yeniden sorulur."""
    return dict(rec, issues=[_reopen(dict(x)) if x.get('stuck') else x for x in rec.get('issues') or []])


def _reopen(x):
    for k in ('stuck', 'status', 'note'):
        x.pop(k, None)
    return x


def review(card, results, cfg, lanes=None, old=None, restarts=None, judge=False):
    """AI denetimi; geri gonderilen testleri ve onerilen dil duzeltmelerini dondurur. old: onceki kayit;
    icindeki hicbir test degismemis bolum yeniden okunmaz. restarts: son kontrol yeniden baslatilirsa suren
    ve hata almis bolumler bastan okunur, okunmus bolumler korunur.

    judge: bulguya once testin blok kontrolcusu bakar (plan.md 8.7). Kabul ettigi test analiste gider; etmedigi
    gerekcesiyle son kontrole doner, o da vazgecer ya da bir kez daha sorar. Ikinci soruda da anlasilamazsa metin
    degismez, test 'incele' olur. judge=False: bulgu dogrudan analiste gider.

    Butun bolumler beklenmez: testi (judge ise blogunun testlerini) okuyan bolumler bitmis olmali ve bos kanal kalmali.
    Bos kanal once okunmamis bolume verilir. Bolumler ortak test okumadigi icin erken duzelen metin baska bolumu
    etkilemez. Her adim bitince kayit yazilir (sig yok): durdurulan kosu verilmis kararlarla kaldigi yerden surer.
    `status` alani olmayan bulgu aciktir."""
    lanes = lanes or Lanes(4)
    good, chunks = _chunks(card, results)
    parts = [([str(r.get('occurrence_key')) for r in c], _sig(card, c)) for c in chunks]
    done = set((old or {}).get('chunk_sigs') or [])
    judged = dict((old or {}).get('judged') or {}) if done & {sig for _k, sig in parts} or (old or {}).get('more') else {}
    same, chunks = [c for c in chunks if _sig(card, c) in done], [c for c in chunks if _sig(card, c) not in done]
    tests = [[str(r.get('occurrence_key')) for r in c] for c in chunks]
    keys = {str(r.get('occurrence_key')) for c in same for r in c}
    lock, texts = threading.Lock(), {str(r.get('occurrence_key')): r for r in good}
    by_no = {}
    for k in texts:             # numarasi birden cok kez gecen test numarayla bulunamaz
        by_no[k.split('__')[0]] = None if k.split('__')[0] in by_no else k

    def unchanged(x):
        return all(k in texts and _text_sig(texts[k]) == sig for k, sig in (x.get('texts') or {}).items())

    # bolumu yeniden okunsa da metni degismeyen testin karara baglanmis bulgusu gecerlidir
    kept = {k: [x for x in (old or {}).get(k) or [] if str(x.get('key')) in keys or
                k == 'issues' and x.get('talk') and x.get('status') and x.get('texts') and unchanged(x)] for k in ('issues', 'edits')}
    waiting = [x for x in kept['issues'] if not x.get('status')]        # okundu, kosu durdugu icin bitmedi
    kept['issues'] = [x for x in kept['issues'] if x.get('status')]
    for x in waiting if judge else ():
        if not unchanged(x):    # yazisma eski metne aitti
            x.pop('talk', None)
            x.pop('texts', None)
        if not x.get('tests') or not set(x['tests']) <= set(texts):
            _involve(x, texts, by_no)
    past = _past(kept['issues'], texts, (old or {}).get('past'))
    live.emit('final_chunks', count=len(chunks), kept=len(same), judge=judge, chunks=[
        {'tests': ks, 'state': 'kayitli' if sig in done else 'yenilenir',
         **_found(waiting + kept['issues'] if sig in done else [], ks),
         'past': _shown_past(past, ks, waiting)} for ks, sig in parts])
    todo, reading, read, failed = list(range(len(chunks))), set(), {}, {}      # bolum numaralari
    begun, seen, sent = set(), set(), []       # islenen testler, islenen bulgular (id), analiste gidenler
    blocks = verdicts.blocks(card) if judge else {}
    asking, answering, fixing, silent = set(), set(), set(), {}     # suren isler: (id, test), id, test; cevap alinamayan (id, test)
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

    def rewritten(x):
        return not judge or bool(x.get('talk')) and _verdict(x).get('verdict') == verdicts.WRONG

    def record():
        """Kaydedilecek bulgular ve dil duzeltmeleri. Yeniden yazilan testin eski metnine ait duzeltme gecersizdir."""
        issues = found()
        gone = {k for k, xs in issues.items() if any(rewritten(x) for x in xs)}
        judged.update(_judged(x for xs in issues.values() for x in xs))
        past.update(_past([x for xs in issues.values() for x in xs], texts))
        return {'issues': [x for xs in issues.values() for x in xs] + kept['issues'], 'judged': dict(judged), 'past': dict(past),
                'edits': [e for e in rows('edits') + kept['edits'] if str(e.get('key')) not in gone]}

    def store():
        body = dict(record(), errors=[], sig=None, chunk_sigs=[
            _sig(card, [texts[str(r.get('occurrence_key'))] for r in c])
            for c in same + [c for i, c in enumerate(chunks) if i in read]])
        try:
            block_controller._save_json(_path(card), body)
        except OSError as e:        # ara kayit yazilamasa da son kontrol surer
            print('  son kontrol ara kaydi yazilamadi: %s' % str(e)[:200], flush=True)

    def one(i):
        told = [x for x in kept['issues'] if x.get('talk') and set(x['tests']) & set(tests[i]) and unchanged(x)]
        while True:
            turn = restarts.finals if restarts else 0
            try:
                with live.restarted(restarts and restarts.hot_final), live.abortable('son'):
                    out = _review_chunk(card, cfg, i, chunks[i], [
                        {'key': x['key'], 'bulgu': x['issue'], 'sonuc': 'vazgeçildi' if x['status'] in CLOSED else 'kullanıcı inceleyecek'}
                        for x in told])
                with lock:
                    if judge:
                        old_ = {(str(x['key']), block_controller._norm_text(t)) for x in told
                                for t in [x['issue']] + [a.get('issue') for a in _asked(x)]}
                        out['issues'] = [x for x in out.get('issues') or [] if isinstance(x, dict) and str(x.get('key')) in texts and
                                         x.get('issue') and (str(x['key']), block_controller._norm_text(x['issue'])) not in old_]
                        for x in out['issues']:
                            for k in ('status', 'talk', 'texts', 'stuck', 'note'):      # modelin yazdigi fazladan alan durum sayilmaz
                                x.pop(k, None)
                            _involve(x, texts, by_no)
                    read[i] = out
                    store()
                live.emit('final_chunk', tests=tests[i], **_found(out.get('issues'), texts))
                return i, None, turn
            except live.Aborted:
                continue
            except Exception as e:
                return i, str(e)[:200] or type(e).__name__, turn

    def talked(fn, *args):
        """Modele sorar: (cevap, hata). Son kontrol ekrandan yeniden baslatilirsa bastan sorulur."""
        while True:
            try:
                with live.restarted(restarts and restarts.hot_final), live.abortable('son'):
                    return fn(card, *args, cfg), ''
            except live.Aborted:
                continue
            except Exception as e:
                return {}, str(e)[:200] or type(e).__name__

    def moved(x, new=False):
        live.emit('final_step', closed=x.get('status'), new=new or None, note=x.get('note'), why=_why(x), **_shown(x))

    def close(x, status, note, stuck=None):
        x.update(status=status, note=note, **({'stuck': stuck} if stuck else {}))

    def twin(x, key, **more):
        """Bulgunun obur teste yazilan kopyasi."""
        y = dict(copy.deepcopy(x), key=key, of=x['id'], id=x['id'] + '-' + key, **more)
        waiting.append(y)
        return y

    def settle(x):
        """Sorulan testlerin hepsi cevaplandi (veya cevap alinamadi). Donen: ekrana bildirilecek (bulgu, yeni mi)."""
        got, lost = _asked(x)[-1]['verdicts'], [k for k in x['tests'] if (id(x), k) in silent]
        wrong = [k for k in x['tests'] if got.get(k, {}).get('verdict') == verdicts.WRONG]
        if not wrong and lost:
            close(x, 'needs_review', silent[id(x), lost[0]], 'blok')
            return [(x, False)]
        _asked(x)[-1]['done'] = True
        key = str(x['key'])
        if wrong:
            out = [(twin(x, k), True) for k in wrong if k != key]
            if key not in wrong:
                close(x, 'closed', 'öbür test düzeltiliyor')
            return [(x, False)] + out
        if len(_asked(x)) < ROUNDS:
            return [(x, False)]
        hold = [k for k in x['tests'] if got[k]['verdict'] == verdicts.WEAK] or [key]
        out = [(twin(x, k, status='needs_review', note='anlaşılamadı'), True) for k in hold if k != key]
        close(x, 'needs_review' if key in hold else 'closed', 'anlaşılamadı')
        return [(x, False)] + out

    def ask(block, pairs):
        """pairs: [(bulgu, karar verilecek testler)]; hepsi bu blokta."""
        got, error = talked(verdicts.decide, block, [{'x': x, 'keys': ks} for x, ks in pairs])
        news, said = [], []
        with lock:
            for i, (x, ks) in enumerate(pairs, 1):
                x['texts'] = {k: _text_sig(texts[k]) for k in x['tests']}
                talk = x.setdefault('talk', [])
                if not talk or talk[-1]['who'] == 'son':
                    talk.append({'who': 'blok', 'issue': x['issue'], 'verdicts': {}})
                for k in ks:
                    asking.discard((id(x), k))
                    v = got.get((i, k))
                    if v:
                        talk[-1]['verdicts'][k] = v
                        said.append(dict(key=k, of=x['key'], round=len(_asked(x)), verdict=v['verdict'], reason=v['reason']))
                    else:
                        silent[id(x), k] = error or 'blok kontrol geçerli karar yazmadı'
                if not missing(x) and not any(a == id(x) for a, _k in asking):
                    news += settle(x)
            store()
        for row in said:
            live.emit('final_verdict', **row)
        for x, new in news:
            moved(x, new)

    def reply(xs):
        got, error = talked(verdicts.answer, xs)
        with lock:
            for i, x in enumerate(xs, 1):
                answering.discard(id(x))
                a = got.get(i)
                if not a:
                    close(x, 'needs_review', error or 'son kontrol geçerli cevap yazmadı', 'son')
                    continue
                x['talk'].append(dict(a, who='son'))
                if a['again']:
                    x.update({k: a[k] for k in ('issue', 'correction') if a[k]})
                else:
                    close(x, 'withdrawn', a['reason'])
            store()
        for x in xs:
            moved(x)

    def missing(x):
        """Blok kontrolcunun bu turda henuz karar vermedigi testler."""
        last = (x.get('talk') or [{}])[-1]
        have = last.get('verdicts') or {} if last.get('who') == 'blok' else {}
        return [k for k in x['tests'] if k not in have and (id(x), k) not in silent]

    def feedback(x):
        v = _verdict(x) if judge else {}
        return '[son_kontrol] %s%s (duzeltme: %s)' % (
            x['issue'], ' Blok kontrol: ' + v['reason'] if v else '', v.get('correction') or x.get('correction') or '')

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
                    feedback='\n'.join(feedback(x) for x in xs), **({'confirmed': True} if judge else {}))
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
            fixing.discard(key)
            store()
        live.emit('final_done', key=key, ok=ok, note=note, why='' if ok else _why(xs[0]))      # gonderilmeyen testi de ekran bekletmesin

    def take():
        if todo:
            i = todo.pop(0)
            reading.add(i)
            return lambda: one(i)
        with lock:
            # kendi bolumu okunmamis testin baska bulgusu cikabilir: hepsi birlikte gitsin
            unread = {k for i in [*reading, *failed] for k in tests[i]} if reading else set()
            issues = found()
            unsettled = set()           # hakkinda acik karar bulunan testler
            if judge:
                live_ = [x for xs in issues.values() for x in xs if not x.get('status') and _stage(x) != 'fix']
                unsettled = {k for x in live_ for k in x['tests']}
                back = [x for x in live_ if _stage(x) == 'reply' and id(x) not in answering]
                if back:
                    answering.update(map(id, back))
                    return lambda: reply(back)
                job = question([x for x in live_ if _stage(x) == 'ask'], unread)
                if job:
                    return job
            for key, xs in issues.items():
                xs = [x for x in xs if id(x) not in seen and not x.get('status')]
                if xs and key not in unread and key not in unsettled:
                    again = key in begun
                    begun.add(key)
                    seen.update(map(id, xs))
                    if not again:
                        fixing.add(key)
                    return lambda: send(key, xs, again)

    def question(xs, unread):
        """Bir blogun hazir bulgulari tek istekte sorulur. Metni su an degisen test beklenir."""
        ready, busy = {}, {k for _x, k in asking}
        for x in xs:
            if set(x['tests']) & fixing or str(x['key']) in unread:
                continue
            for k in missing(x):
                if (id(x), k) not in asking:
                    block = blocks.get(k) or verdicts.alone(card, k)
                    ready.setdefault(tuple(block['tests']), (block, {}))[1].setdefault(id(x), (x, []))[1].append(k)
        for keys_, (block, pairs) in ready.items():
            if set(keys_) & (unread | busy):
                continue
            pairs = list(pairs.values())
            asking.update((id(x), k) for x, ks in pairs for k in ks)
            return lambda: ask(block, pairs)

    def finished(out):
        if out:                     # bolum okundu; geri kalan isler bir sey dondurmez
            i, error, turn = out
            reading.discard(i)
            failed.pop(i, None)
            if error:
                failed[i] = (error, turn)
        elif not judge:
            return
        if restarts and not todo and not reading:
            if judge and restarts.final:
                with lock:
                    for x in [x for xs in found().values() for x in xs if x.get('stuck')]:
                        for k in x['tests']:
                            silent.pop((id(x), k), None)
                        moved(_reopen(x))
            restarts.final = False
            todo.extend(i for i in sorted(failed) if failed[i][1] < restarts.finals)
            if not todo and not restarts.final and not asking and not answering:
                restarts.hot_final = False
    lanes.drain(take, finished)
    out = record()
    stuck = [x for x in out['issues'] if x.get('stuck')]
    return dict(out, errors=[failed[i][0] for i in sorted(failed)] + (
        ['%d bulgu karara bağlanamadı: %s' % (len(stuck), stuck[0]['note'])] if stuck else []), sent=sorted(sent),
        unread=sorted({k for i in failed for k in tests[i]}))


def _summary(card):
    return block_controller._summary_of(card)


def _unaudited(card, results):
    """Metni son blok denetiminden sonra yazilan testler: ozetteki bulgular eski metinlerine aittir."""
    at = _summary(card).get('at') or ''
    edited = lambda r: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['edited_at'])) if r.get('edited_at') else ''  # noqa: E731
    return {str(r['occurrence_key']) for r in results if at and max(str(r.get('at') or ''), edited(r)) > at}


def _block_reviews(card, skip=()):
    out = {}
    for fd in _summary(card).get('findings') or []:
        if str(fd.get('occurrence_key')) not in skip and fd.get('status') in ('deferred_max_rounds', 'user_text', 'failed', 'major_open'):
            out.setdefault(str(fd.get('occurrence_key')), []).append(fd)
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
    if n.get('no_info'):
        why.append('%d testte bilgi eksik; teste özel bilgi girin.' % n['no_info'])
    if n['needs_review']:
        why.append('%d test incelenmeli.' % n['needs_review'])
    s = _summary(card)
    seen = {k for c in s.get('chunks') or [] for k in c.get('occurrence_keys') or []}
    if s.get('chunk_errors'):
        why.append('Blok kontrol %d bloğu denetleyemedi.' % s['chunk_errors'])
    elif unaudited or not set(program) - set(doc['missing_tests']) <= seen:
        why.append('Blok kontrol bütün testleri denetlemedi.')
    elif s.get('status') != 'complete' and not _only_approved(s, doc):
        why.append('Blok kontrolün açık bulgusu var.')
    if not fc['reviewed']:
        why.append('Son kontrol tamamlanmadı.')
    return {'ready': not why, 'reasons': why}


def _origin(r, block, final, stale):
    """'incele' olan testte bulgunun kaynagi ve acik kalan son sorun: (kaynak, sorun). Metin su an denetimden
    gecmiyorsa son sorun odur; degilse blok kontrolcunun, sonra son kontrolun acik bulgusu."""
    det, ver = r.get('deterministic_issues'), r.get('verifier') or {}
    if ver.get('info_missing'):
        return 'Analist %s bulamadı' % ('malzemeyi' if ver['info_missing'].get('kind') == 'malzeme' else 'ölçülen hattı'), ver['issues'][0]['message']
    if agentic.needs_repair(det, ver):
        bad = [i.get('message') for i in (ver.get('issues') or []) + (det or [])
               if isinstance(i, dict) and str(i.get('severity') or '').lower() in ('critical', 'major')]
        last = (bad or ['Denetim bulguları giderilemedi.'])[0]
        if r.get('edit'):
            return 'Verifier, elle yazdığınız metne itiraz etti', last
        t = ([t for t in r.get('triggers') or [] if isinstance(t, dict)] or [{}])[-1]
        who = {'block_controller': 'Blok kontrol buldu, ', SOURCE: 'Son kontrol buldu, ' + (
            'blok kontrol onayladı, ' if t.get('confirmed') else '')}.get(t.get('source'), 'Verifier buldu, ')
        return who + 'düzeltme verifier\'dan geçemedi', last
    if block:
        return 'Blok kontrol buldu, ' + {'deferred_max_rounds': 'düzeltme hakkı bitti', 'user_text': 'metin sizin olduğu için değiştirilmedi'
                                           }.get(block[-1].get('status'), 'düzeltilemedi'), block[-1].get('issue')
    if final:
        return source_of(final[-1]), final[-1]['issue']
    return ('Testin girdisi analizden sonra değişti' if stale else 'Analiz yarım kaldı'), ''


def _talk(x):
    """Bulgunun yazismasi, ekran icin."""
    return {'issue': _asked(x)[0]['issue'], 'status': x.get('status'), 'steps': [
        {'who': 'blok', 'verdict': _v['verdict'], 'test': k, 'text': _v['reason']} if t['who'] == 'blok' else
        {'who': 'son', 'text': ' '.join(y for y in (t.get('reason'), t.get('evidence')) if y), 'again': t.get('again')}
        for t in x['talk'] for k, _v in (t['verdicts'].items() if t['who'] == 'blok' else [('', {})])]}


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
        old, rec = _reopened(rec), {}
        while ai and results:
            rec = review(card, results, cfg, lanes, old, restarts, bool(blocks) and evidence.OPTIONS['final_via_block'])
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
            old = dict(rec, more=True)      # sayilar bu kosunun butun okumalarini kapsar
        if not ai:          # okunmus bolumlerin bulgulari ve dil duzeltmeleri gecerlidir
            done = set(old.get('chunk_sigs') or [])
            keys = {str(r['occurrence_key']) for c in _chunks(card, results)[1] if _sig(card, c) in done for r in c}
            rec = {k: [x for x in old.get(k) or [] if str(x.get('key')) in keys] for k in ('issues', 'edits')}
            rec['chunk_sigs'], rec['judged'] = sorted(done), old.get('judged')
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
        gone = (r.get('verifier') or {}).get('info_missing')
        if stale:
            reasons.append('Girdi değişmiş; analiz güncel değil.')
        if r.get('incomplete') and not ai:
            reasons.append('Analiz yarım kaldı; düzeltme turu bitmedi.')
        elif gone:
            reasons.append(r['verifier']['issues'][0]['message'])
        elif agentic.needs_repair(r.get('deterministic_issues'), r.get('verifier')):
            reasons.append('Denetim bulguları giderilemedi.')
        reasons += ['Blok kontrol: %s' % x.get('issue') for x in blocks.get(key, [])]
        mine = [x for x in rec.get('issues') or [] if str(x.get('key')) == key]
        left = [x for x in mine if x.get('status') not in CLOSED]
        reasons += ['Son kontrol: %s' % x['issue'] for x in left]
        r['review_reasons'] = reasons
        r['review_source'], last = _origin(r, blocks.get(key), left, stale) if reasons else ('', '')
        # onay kontrollerin itirazini kapatir; girdisi degisen sonucu gecerli kilmaz
        open_ = bool(reasons) and (stale or not r.get('approved'))
        f = cc.get('facts') or {}
        tests.append({
            'key': key, 'test': r['test'], 'order': program.index(key),
            'description': (cc.get('execution_step') or {}).get('description'),
            'sequence': (cc.get('occurrence') or {}).get('sequence'),
            'is_group': (cc.get('occurrence') or {}).get('is_container'),
            'status': NO_INFO if gone else 'incele' if open_ else 'onayli', 'review_reasons': reasons,
            **({'info_missing': dict(gone, candidates=agentic.candidates(cc))} if gone else {}),
            'review_source': r['review_source'], 'review_issue': last,
            'final_talk': [_talk(x) for x in mine if x.get('talk')],
            'manual': manual.marks(r), 'input_changed': stale, 'text_version': r.get('edited_at'),
            'mode': cc.get('mode'), 'intent': cc.get('intent'), 'nets': agentic.nets_of(r), 'questions': agentic.questions(r),
            'instrument': (cc.get('instrument') or {}).get('device'),
            'limit': {k: f.get(k) or agentic.limit_of(r) if k == 'limit_text' else f.get(k) for k in ('limit_text', 'lo', 'hi', 'unit', 'unit_note',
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
                   'no_info': sum(t['status'] == NO_INFO for t in tests), 'missing': len(missing)},
        'card_overview': {k: v for k, v in (syn or {}).items() if k != '_meta'},
        'tests': tests, 'missing_tests': missing,
        'final_control': {'reviewed': reviewed, 'unread_tests': unread, 'note': note,
                          'errors': rec.get('errors') or [], 'issues': rec.get('issues') or [],
                          'verdicts': verdict_counts(rec.get('judged')),
                          'applied_edits': applied, 'rejected_edits': rejected}}
    doc['handoff'] = handoff(card, program, doc, unaudited)
    md = agentic.render(card, syn or {}, results, validation, note)
    path = os.path.join(os.path.dirname(md), 'agentic_%s.json' % card)
    block_controller._save_json(path, doc)
    doc['paths'] = [path, md]
    return doc
