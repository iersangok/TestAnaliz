# -*- coding: utf-8 -*-
"""Blok Denetleyici (eski ad: Katman E / Layer E) — Aile Denetçisi.

Aynı test ailesinin (sekans) analiz özetlerini thinking AÇIK bir AI denetçiye
verir; aile içi tutarlılık/kaçmış hata bulgularını toplar. Major bulgu gelen
testler `agentic.escalate_test` ile thinking AÇIK ikinci tura (gerekirse üçüncü
tura) alınır; minor bulgular yalnız raporlanır.

Kimlik ve durum modeli:
- Sonuçlar occurrence-aware anahtarla (step_id / step_id__hash) tutulur.
- Her bulgu finding_id, occurrence_key, status, eid, attempts, last_error,
  verifier_pass, repair_rounds, resolved_at alanlarını taşır.
- esc_done türetilmiştir: yalnız tüm major bulgular terminal durumdaysa True.
- Legacy (eski layer_e) chunk'ları okuma uyumludur; esc_done eksikse bitmiş
  sayılmaz, major bulgular result trigger'larıyla eşleştirilerek taşınır.
"""
import argparse
import glob
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import agentic  # noqa: E402
import agent_decide  # noqa: E402
import card_info  # noqa: E402
import device_state  # noqa: E402
import evidence  # noqa: E402
import limits  # noqa: E402
import live  # noqa: E402
import runner  # noqa: E402
from lanes import Lanes, TestQueue  # noqa: E402

OUT = os.path.join(agentic.OUTPUT, 'block_controller')
LEGACY_OUT = os.path.join(agentic.OUTPUT, 'layer_e')
CHUNK = 15
STATE_VERSION = 2
AFTER_FIX = 'Düzeltmeden sonra: '      # kisa kontrolun bulgusu; ilk bulguyla ayni sayilmasin
QUICK_MAX = 3           # daha cok test degistiyse fark degil, butun parca okunur

TERMINAL_MAJOR = {'resolved', 'already_escalated', 'skipped_aggregate',
                  'deferred_max_rounds', 'user_text'}     # user_text: elle yazilan metin, yalniz uyarilir
OPEN_MAJOR = {'major_open', 'escalated', 'failed', 'deferred_max_rounds', 'user_text'}
NONTERMINAL_MAJOR = {'major_open', 'escalated', 'failed'}


def _short(s, n):
    return re.sub(r'\s+', ' ', str(s or '')).strip()[:n]


def _slug(s):
    t = re.sub(r'[^A-Za-z0-9]+', '_', str(s or '')).strip('_')
    return t[:40] or 'aile'


def _norm_text(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().lower()


def _save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with io.open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    agentic.replace(tmp, path)


def _load_json(path):
    try:
        with io.open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def _display_test(key):
    return str(key or '').split('__')[0]


def _result_path(card, key):
    return os.path.join(agentic.RESULTS, str(card), '%s.json' % str(key))


def _read_result(card, key):
    return _load_json(_result_path(card, key))


def _is_major(sev):
    return str(sev or '').lower() in ('major', 'critical', 'kritik')


def _safe_find_occurrence(card, key):
    try:
        return evidence.find_occurrence(card, key)
    except Exception:
        return None


def _safe_occurrence_keys_by_step(card, sid):
    try:
        return evidence.occurrence_keys_by_step(card, sid)
    except Exception:
        return []


def families(card):
    """sekans_adi -> benzersiz occurrence anahtarlari (akis sirasi)."""
    fam = {}
    for sp in evidence.occurrence_specs(card, include_headers=True, include_info=True):
        name = str(sp.get('sequence') or 'diger')
        fam.setdefault(name, [])
        if sp['key'] not in fam[name]:
            fam[name].append(sp['key'])
    return fam


def _summary_of(card):
    return _load_json(os.path.join(OUT, 'block_controller_summary_%s.json' % card)) or {}


def _is_aggregate(card, key):
    """Container/aggregate adim mi? Cagri hedefine bakan deterministik kural."""
    k = str(key or '')
    step = _safe_find_occurrence(card, k)
    if step is None:
        ks = _safe_occurrence_keys_by_step(card, k)
        if ks:
            step = _safe_find_occurrence(card, ks[0])
    if step is None:
        return False
    return bool(evidence.is_container_step(card, step))


def _finding_id(card, key, severity, issue):
    raw = '%s|%s|%s|%s' % (card, key, severity, _norm_text(issue))
    return '%s#%s' % (key, hashlib.sha1(raw.encode('utf-8')).hexdigest()[:10])


def _row_eid(key, issues):
    keytxt = '|'.join(sorted(str(x or '') for x in issues))
    return '%s:%s' % (key, hashlib.sha1(keytxt.encode('utf-8')).hexdigest()[:12])


def _resolve_finding_key(card, chunk_keys, fd):
    ck = set(chunk_keys)
    for f in ('occurrence', 'key', 'occurrence_key'):
        v = fd.get(f)
        if v and str(v) in ck:
            return str(v)
    tid = str(fd.get('test') or '')
    if tid in ck:
        return tid
    matches = [k for k in chunk_keys if _display_test(k) == tid]
    if len(matches) == 1:
        return matches[0]
    if matches:
        desc = _norm_text(fd.get('description') or '')
        if desc:
            for k in matches:
                st = _safe_find_occurrence(card, k)
                if st is not None and _norm_text(evidence._desc(st)) == desc:
                    return k
        return matches[0]
    if _safe_find_occurrence(card, tid) is not None:
        return tid
    return tid


def _new_finding(card, key, fd):
    sev = str(fd.get('severity') or '').lower()
    if sev in ('kritik',):
        sev = 'critical'
    if sev not in ('critical', 'major', 'minor'):
        sev = 'major'
    issue = str(fd.get('issue') or fd.get('message') or '').strip()
    correction = str(fd.get('correction') or '').strip()
    st = _safe_find_occurrence(card, key)
    display = str(st.get('step_id')) if st is not None else _display_test(key)
    return {
        'finding_id': _finding_id(card, key, sev, issue),
        'test': display,
        'occurrence_key': key,
        'severity': sev,
        'issue': issue,
        'correction': correction,
        'area': str(fd.get('area') or ''),
        'status': 'minor' if sev == 'minor' else 'major_open',
        'eid': None,
        'attempts': 0,
        'last_error': '',
        'verifier_pass': None,
        'repair_rounds': None,
        'resolved_at': None,
    }


def _triggers_of(res):
    return [t for t in ((res or {}).get('triggers') or []) if isinstance(t, dict)]


def _trigger_matches_finding(tr, fd):
    if not isinstance(tr, dict):
        return False
    if tr.get('eid') and fd.get('eid') and str(tr.get('eid')) == str(fd.get('eid')):
        return True
    fids = tr.get('finding_ids') or []
    if fd.get('finding_id') and fd['finding_id'] in fids:
        return True
    fb = _norm_text(tr.get('feedback'))
    issue = _norm_text(fd.get('issue'))
    if fb and issue and len(issue) >= 12 and issue in fb:
        return True
    return False


def _result_state(card, key):
    res = _read_result(card, key)
    if res is None:
        return {'exists': False, 'ok': False, 'triggers': [],
                'verifier_pass': False, 'repair_rounds': 0, 'incomplete': True}
    ver = res.get('verifier') or {}
    ok = not agentic.needs_repair(res.get('deterministic_issues'), ver) \
        and not res.get('incomplete')
    return {
        'exists': True, 'ok': ok, 'res': res,
        'triggers': _triggers_of(res),
        'verifier_pass': bool(ver.get('pass')),
        'repair_rounds': int(res.get('repair_rounds') or 0),
        'incomplete': bool(res.get('incomplete')),
        'det': len(res.get('deterministic_issues') or []),
    }


TEXT = ('q1', 'q2', 'q3', 'q4', 'q5', 'q6_prev', 'q6_next')


def _dossier(card, keys, full=False):
    """full: metin kisaltilmaz, testin kendi limiti de verilir."""
    items = []
    for key in keys:
        d = _read_result(card, key)
        if d is None or (d.get('verifier') or {}).get('info_missing'):      # denetlenecek analiz yok
            continue
        cc = d.get('condition_card') or {}
        a = d.get('analysis') or {}
        ex = cc.get('execution_step') or {}
        occ = cc.get('occurrence') or {}
        q4 = []
        for r in (a.get('q4') or [])[:6]:
            if isinstance(r, dict):
                q4.append('%s(%s): %s' % (
                    r.get('ref'), _short(r.get('pin'), 18), _short(r.get('reason'), 65)))
        minors = [_short(agentic._op_for(card)(i.get('message')), 90)
                  for i in (d.get('verifier') or {}).get('issues') or []
                  if str(i.get('severity') or '').lower() == 'minor'][:2]
        prior = []
        pts = list(cc.get('prior_tests') or [])
        pts.sort(key=lambda x: (0 if x.get('precondition') else
                                (1 if x.get('same_net') else 2), -(x.get('order') or 0)))
        for p in pts[:6]:
            prior.append({'test': p.get('test'), 'order': p.get('order'),
                          'description': _short(p.get('description'), 48),
                          'mode': p.get('mode'), 'same_net': p.get('same_net'),
                          'limit_text': _short(p.get('limit_text'), 40)})
        flow = cc.get('flow') or {}
        before = [{'order': x.get('order'), 'test': x.get('test'),
                   'description': _short(x.get('description'), 42)}
                  for x in (flow.get('numbered_before') or [])[-4:]]
        setup = [{'order': x.get('order'), 'group': x.get('group'),
                  'description': _short(x.get('description'), 45)}
                 for x in (cc.get('setup_cleanup') or [])[:4]]
        state_all = [sa for sa in (cc.get('state_actions') or [])
                     if sa.get('kind') != 'power_relay']
        # En yakin onceki/sonraki durum adimlarini sikistir (ozet baglam).
        st_before = [sa for sa in state_all if sa.get('relation') == 'before'][-4:]
        st_after = [sa for sa in state_all if sa.get('relation') == 'after'][:2]
        state = []
        for sa in st_before + st_after:
            state.append({'relation': sa.get('relation'), 'kind': sa.get('kind'),
                          'test': sa.get('step_id'), 'order': sa.get('order'),
                          'description': _short(sa.get('description'), 46)})
        items.append({
            'key': key,
            'test': str(d.get('test') or _display_test(key)),
            'aggregate': _is_aggregate(card, key),
            'desc': _short(ex.get('description') or occ.get('description'), 90),
            # baslikta malzeme ve ariza sirasi cogu kez yoktur; denetlenecek metin bunlardir
            **({k: _short(a.get(k), 400) for k in ('q1', 'q3')} if _is_aggregate(card, key) else {}),
            'sequence': occ.get('sequence'),
            'order': occ.get('order'),
            'mode': cc.get('mode'),
            'intent': cc.get('intent'),
            'measured_nets': cc.get('measured_nets'),
            **({'nets': agentic.nets_of(d)} if agentic.no_net(cc) else {}),
            'test_points': [(tp.get('ref'), tp.get('net'))
                            for tp in (cc.get('test_points') or [])],
            'q4': q4,
            'q5': [_short(x, 120) for x in (a.get('q5') or [])[:2]],
            'q6_prev': _short(a.get('q6_prev'), 150),
            'q6_next': _short(a.get('q6_next'), 150),
            'prior_tests': prior,
            'numbered_before': before,
            'setup_cleanup': setup,
            'state_actions': state,
            'device_state': cc.get('device_state'),
            'verifier_minor': minors,
            'verifier_pass': bool((d.get('verifier') or {}).get('pass')),
            'repair_rounds': d.get('repair_rounds'),
            'analysis_error': a.get('error'),
        })
        if full:
            f = cc.get('facts') or {}
            items[-1].update({k: a.get(k) for k in TEXT}, limit=_limit(d))
    return items


NEIGHBORS = 3


def _neighbors(card, keys):
    """Parcadan hemen once ve sonra kosan testlerin yalniz numarasi ve adi."""
    specs = {sp['key']: sp for sp in evidence.occurrence_specs(card)}
    order = [k for k in evidence.execution_order_keys(card) if k in specs or k in keys]
    at = [i for i, k in enumerate(order) if k in keys]
    if not at:
        return {}

    def names(ks):
        return ['%s %s' % (specs[k]['test'], specs[k]['description']) for k in ks]
    out = {'once': names([k for k in order[:at[0]] if k in specs][-NEIGHBORS:]),
           'sonra': names([k for k in order[at[-1] + 1:] if k in specs][:NEIGHBORS])}
    return {k: v for k, v in out.items() if v}


def _cites_neighbor(card, keys, key, fd):
    """Bulgu, yalniz adi verilen bir komsu teste mi dayaniyor? Testin kendi onceki kaniti sayilmaz."""
    cc = (_read_result(card, key) or {}).get('condition_card') or {}
    own = {str(p.get('test')) for p in cc.get('prior_tests') or []} | {_display_test(k) for k in keys}
    text = '%s %s' % (fd.get('issue') or '', fd.get('correction') or '')
    for name in sum(_neighbors(card, keys).values(), []):
        n = name.split(' ')[0]
        if n not in own and re.search(r'(?<![\w.])%s(?![\w.]*\d)' % re.escape(n), text):
            return n
    return ''


def _context_text(card, keys, dossier):
    """Komsu testler ve parcanin ortak cihaz durumu; ortak satirlar kayitlardan cikarilir."""
    same, rest = device_state.common([d.get('device_state') for d in dossier])
    for d, st in zip(dossier, rest):
        d.pop('device_state', None)
        if st:
            d['device_state'] = st
    text, near = '', _neighbors(card, keys) if evidence.OPTIONS['neighbors'] else {}
    if near:
        text += ('KOMSU_TESTLER (yalniz baglam; bu parcada degil, kanit degil, bulgu ve duzeltmede kullanma):\n%s\n' %
                 json.dumps(near, ensure_ascii=False))
    if same:
        text += ('ORTAK_CIHAZ_DURUMU (asagidaki testlerin hepsinde ayni; farkli olanlar kaydin '
                 'device_state alaninda):\n%s\n' % json.dumps(same, ensure_ascii=False))
    return text


FULL_NOTE = """
## Tam metinler

Kayıtlar bu denetimde kısaltılmamıştır; `limit` alanı testin kendi ölçüm limitidir. Metin alanları: `q1` açıklama, `q2` ölçülen
yer, `q3` amaç, `q4` kontrol edilecek malzemeler, `q5` arıza kontrol sırası, `q6_prev` / `q6_next` önceki ve sonraki testlerin
etkisi. Her testin metnini baştan sona bir kez oku; kendi limiti, cihaz durumu ve öbür testlerle uyuşmayan yeri yaz.
"""
SHORT_ONLY = ('; en fazla 3 major bulgu.', ' Aile özeti kısaltılmıştır;')


def _prompt(full):
    text = agentic.system_prompt('block_controller_system.md')
    if not full:
        return text
    for s in SHORT_ONLY:
        text = text.replace(s, s[-1] if s[-1] == '.' else '')
    return text.replace('\n## Sınırlar\n', FULL_NOTE + '\n## Sınırlar\n')


def audit_chunk(card, fam, keys, cfg, logp=None, changed=(), full=None):
    """changed: tam metni de verilecek testler (_changed_rows); ozet, metindeki her cumleyi tasimaz.
    full: tam metinle mi denetlensin; verilmezse ayardan (BLOCK_FULL_TEXT)."""
    full = evidence.OPTIONS['block_full_text'] if full is None else full
    dossier = _dossier(card, keys, full)
    if not dossier:         # blogun butun testleri hatti bulunamadigi icin analiz edilemediyse okunacak bir sey yoktur
        return {'family': fam, 'tests': list(keys), 'state_version': STATE_VERSION, 'findings': [], 'family_notes': [],
                'escalated': [], 'aggregate_skipped': [], 'esc_done': False} if any(_read_result(card, k) for k in keys) else None
    context = _context_text(card, keys, dossier)
    defs, impls, _led = agentic._tools(card)
    defs = [d for d in defs
            if (d.get('function') or {}).get('name') != 'submit_analysis']
    impls.pop('submit_analysis', None)
    user = ('Aile: %s\nAsagidaki ayni ailedeki test analizi %s aile-tutarlilik '
            've kacmis hata acisindan denetle. Her kaydin `key` alani ic occurrence '
            'anahtaridir; ayni step_id birden fazla kez gecerse finding.occurrence '
            'alanina ilgili kaydin `key` degerini kopyala. Supheli ref/net/pin icin '
            'tool kullan. Sonunda YALNIZ JSON dondur.\n' % (fam, 'kayitlarini' if full else 'ozetlerini') + context +
            ('AILE_KAYITLARI:\n' if full else 'AILE_OZETI:\n') +
            json.dumps(dossier, ensure_ascii=False))
    if changed:
        user += '\nDEGISEN_METINLER:\n' + json.dumps(changed, ensure_ascii=False)
    user = card_info.prompt(card, keys) + user
    room = runner.Room(agentic._out(cfg))
    bcfg = agent_decide.role_cfg(cfg, 'block')      # ayri model ve uzun zaman asimi
    with live.task('blok', family=fam, tests=list(keys), thinking=True,
                   timeout=bcfg.get('timeout')) as tk:
        more = ''
        for _ in range(2):          # bulgu listesi olmayan cevap "bulgu yok" sayilmaz, bir kez daha sorulur
            out = runner.extract_json(runner.run_tool_loop(
                bcfg, _prompt(full), user + more, defs, impls,
                max_rounds=4, log_path=logp, max_tokens=room, thinking=True))
            why = runner.list_problem(out, 'findings')
            if not why or not isinstance(out, dict):
                break
            more = runner.ask_again(why, 'findings')
        if why:
            out = {'error': room.why or ('model bulgu listesi döndürmedi' if isinstance(out, dict) else
                                         'model geçerli JSON döndürmedi'), 'findings': [], 'family_notes': []}
        tk.result = {'issues': len(out['findings'])}
    out['family'] = fam
    out['tests'] = list(keys)
    out['state_version'] = STATE_VERSION
    if not isinstance(out.get('family_notes'), list):
        out['family_notes'] = []
    out['findings'], notes = _checked_findings(card, keys, out['findings'])
    out['family_notes'] = list(out['family_notes']) + notes
    out['escalated'] = list(out.get('escalated') or [])
    out['aggregate_skipped'] = list(out.get('aggregate_skipped') or [])
    out['esc_done'] = False
    return out


def _checked_findings(card, keys, rows):
    """Modelin bulgularindan parcaya ait ve dayanagi olanlar: (bulgular, notlar)"""
    findings, notes = [], []
    for fd in rows:
        if not isinstance(fd, dict):
            continue
        key = _resolve_finding_key(card, keys, fd)
        if key not in set(keys):
            notes.append('kapsam disi bulgu yok sayildi: %s %s' % (
                fd.get('test'), _short(fd.get('issue'), 80)))
            continue
        if str(fd.get('area') or '').strip().lower() == 'eksik' and _is_aggregate(card, key):
            notes.append('grup basligi olcum yapmaz, eksik bulgusu yok sayildi: %s %s' % (
                fd.get('test'), _short(fd.get('issue'), 80)))
            continue
        alien = _cites_neighbor(card, keys, key, fd)
        if alien:
            notes.append('komsu teste dayanan bulgu yok sayildi: %s -> %s %s' % (
                fd.get('test'), alien, _short(fd.get('issue'), 80)))
            continue
        findings.append(_new_finding(card, key, fd))
    return findings, notes


# ---- hizli denetim: yalniz degisen testler ----

def _snapshot(card, keys):
    """Denetimi biten parcadaki testlerin hali; sonraki degisiklik bununla karsilastirilir."""
    out = {}
    for d in _dossier(card, keys):
        r = _read_result(card, d['key']) or {}
        a, f = r.get('analysis') or {}, (r.get('condition_card') or {}).get('facts') or {}
        out[d['key']] = {
            'sig': _result_sig(r), 'limit': [f.get('limit_text'), f.get('unit'), d['mode'], d['intent']],
            'nets': [d['measured_nets'], (r.get('condition_card') or {}).get('nets'), d['test_points']],
            'text': {k: a.get(k) for k in TEXT}}
    return json.loads(json.dumps(out, ensure_ascii=False))      # diskten okunanla ayni bicim


def _names(card, text):
    """Metindeki malzeme, ag ve sayilar."""
    t, c = json.dumps(text, ensure_ascii=False), evidence.card_obj(card)
    return ({x for x in re.findall(r'\w+', t) if x in c.comp}, {n for n in c.nets if len(n.strip('/')) > 1 and n in t},
            sorted(limits.numbers(t)))


def _same_facts(card, key, old, new):
    """Limit, hat ve malzeme ayni mi? Model her analizde metni bastan yazdigi icin onda malzeme listesine,
    elle duzenlemede ise metnin icindeki her ada ve sayiya bakilir."""
    refs = lambda x: sorted({str(r.get('ref')) for r in x['text'].get('q4') or [] if isinstance(r, dict)})  # noqa: E731
    if old['limit'] != new['limit'] or old['nets'] != new['nets'] or refs(old) != refs(new):
        return False
    return not (_read_result(card, key) or {}).get('edited_at') or _names(card, old['text']) == _names(card, new['text'])


def _limit(r):
    f = (r.get('condition_card') or {}).get('facts') or {}
    return {k: v for k, v in (('limit_text', agentic.limit_of(r)), ('unit', f.get('unit'))) if v} | agentic.limit_basis(r)


def _row(card, key, text):
    """Tam metniyle okunacak test: limiti ve bugunku metni."""
    r = _read_result(card, key) or {}
    f = (r.get('condition_card') or {}).get('facts') or {}
    return {'key': key, 'test': _display_test(key), 'aggregate': _is_aggregate(card, key),
            'yazan': 'kullanici' if r.get('edit') else 'analist',
            'limit': _limit(r), 'yeni': text}


def _confirmed(card, key, snap):
    """Onceki blok denetiminden sonra testi analiste gonderen son kontrol bulgusu; giderildi mi diye bakilir."""
    r = _read_result(card, key) or {}
    seen = (snap.get(key) or {}).get('sig') or []
    new = [t.get('feedback') for t in _triggers_of(r) if t.get('source') == 'final_control' and 'son %s' % t.get('at') not in seen]
    return {'son_kontrol_bulgusu': new[-1]} if new and new[-1] else {}


def _changed_rows(card, keys, prev):
    """Tam denetimde butun metni okunacak testler: elle yazilanlar ve onceki denetimden beri degisen az sayida
    test. Cogu degistiyse blok zaten bastan yazilmistir; ozetler yeter."""
    snap, now = (prev or {}).get('snapshot') or {}, _snapshot(card, keys)
    changed = {k for k in now if k in snap and now[k]['sig'] != snap[k]['sig']}
    if len(changed) > QUICK_MAX:
        changed = set()
    rows = []
    for k in now:
        edit = (_read_result(card, k) or {}).get('edit')
        told = _confirmed(card, k, snap) if k in snap else {}
        if k not in changed and not edit and not told:
            continue
        first = ((edit or {}).get('original') or {}).get('analysis') or {}
        old = snap[k]['text'] if k in changed else {f: first.get(f) for f in now[k]['text']} if first else None
        rows.append(dict(_row(card, k, now[k]['text']), **({'eski': old} if old else {}), **told))
    return rows


def quick_audit(card, desc, prev, cfg, logp=None):
    """Onceki denetimden beri degisen testler gruptaki digerleriyle celisiyor mu? Tam denetim gerekiyorsa None."""
    keys, snap = desc['sub'], (prev or {}).get('snapshot') or {}
    if not snap or prev.get('error') or prev.get('check') or \
            list(prev.get('tests') or []) != list(keys) or set(snap) != set(keys) or prev.get('options') != _options():
        return None
    now = _snapshot(card, keys)
    changed = [k for k in keys if k in now and now[k]['sig'] != snap[k]['sig']]
    if not 0 < len(changed) <= QUICK_MAX or set(now) != set(keys) or not all(_same_facts(card, k, snap[k], now[k]) for k in changed):
        return None
    if any(_final_fixes(_read_result(card, k) or {}) and snap[k]['text'] == now[k]['text'] for k in changed):
        return None         # eski surum, son kontrolun yazdirdigi metni okumadan kaydetmis: karsilastirilacak hali yok
    forced = {k: (_read_result(card, k) or {}).get('forced_at') for k in changed}
    if any(at and at not in snap[k]['sig'] for k, at in forced.items()):
        return None         # bastan analiz istendi: onceki denetime dayanilmaz
    dossier = _dossier(card, keys)
    context = _context_text(card, keys, dossier)
    left = [fd for fd in prev.get('findings') or [] if fd.get('occurrence_key') not in changed]
    rows = [{**_row(card, k, now[k]['text']), 'eski': snap[k]['text'], **_confirmed(card, k, snap),
             'acik_bulgular': [fd.get('issue') for fd in prev.get('findings') or []
                               if fd.get('occurrence_key') == k and fd.get('status') in OPEN_MAJOR]} for k in changed]
    user = card_info.prompt(card, keys) + 'Aile: %s\n%sDEGISENLER:\n%s\nDIGER_TESTLER:\n%s' % (
        desc['fam'], context, json.dumps(rows, ensure_ascii=False),
        json.dumps([d for d in dossier if d['key'] not in changed], ensure_ascii=False))
    bcfg = agent_decide.role_cfg(cfg, 'block')
    with live.task('blok', family=desc['fam'], tests=list(keys), thinking=True, timeout=bcfg.get('timeout'),
                   changed=changed) as tk:
        out = runner.extract_json(runner.run_tool_loop(
            bcfg, agentic.system_prompt('block_change_system.md'), user, [], {}, max_rounds=1, log_path=logp,
            max_tokens=agentic._out(cfg), thinking=True))
        ok = isinstance(out, dict) and isinstance(out.get('findings'), list) and out.get('needs_full_audit') is False
        tk.result = {'issues': len(out['findings']) if ok else 0, 'full_audit': not ok}
    if not ok:
        return None
    found, notes = _checked_findings(card, changed, out['findings'])
    if len(found) < len(out['findings']):       # kapsam disina cikti: karari guvenilir degil
        return None
    res = {k: v for k, v in prev.items() if k not in ('snapshot', 'escalated', 'aggregate_skipped', 'check', 'check_error')}
    res.update(findings=left + found, family_notes=list(prev.get('family_notes') or []) + notes,
               quick={'tests': changed, 'at': time.strftime('%Y-%m-%d %H:%M:%S')}, esc_done=False)
    return res


def check_fixes(card, desc, res, cfg, logp=None):
    """Duzeltilen testlerde bloktaki bulgu gercekten giderildi mi, yeni celiski dogdu mu? Aracsiz tek cagri.
    res['check']: {test anahtari: duzeltmeden onceki metin}. Donen: suren veya yeni bulgular."""
    now = _snapshot(card, desc['sub'])
    keys = [k for k in desc['sub'] if k in res['check'] and k in now and
            not agentic.user_text(_read_result(card, k))]
    if not keys:
        return []
    dossier = _dossier(card, desc['sub'])
    context = _context_text(card, desc['sub'], dossier)
    rows = [{'key': k, 'test': _display_test(k), 'aggregate': _is_aggregate(card, k),
             'bulgular': [{'issue': fd.get('issue'), 'correction': fd.get('correction')}
                          for fd in res.get('findings') or [] if fd.get('occurrence_key') == k and
                          fd.get('status') in ('resolved', 'already_escalated')],
             'eski': res['check'][k], 'yeni': now[k]['text']} for k in keys]
    user = card_info.prompt(card, desc['sub']) + 'Aile: %s\n%sDUZELTILENLER:\n%s\nDIGER_TESTLER:\n%s' % (
        desc['fam'], context, json.dumps(rows, ensure_ascii=False),
        json.dumps([d for d in dossier if d['key'] not in keys], ensure_ascii=False))
    bcfg, room = agent_decide.role_cfg(cfg, 'block'), runner.Room(agentic._out(cfg))
    with live.task('blok', family=desc['fam'], tests=list(desc['sub']), thinking=True, timeout=bcfg.get('timeout'),
                   recheck=keys) as tk:
        out = runner.extract_json(runner.run_tool_loop(
            bcfg, agentic.system_prompt('block_fix_system.md'), user, [], {}, max_rounds=1, log_path=logp,
            max_tokens=room, thinking=True))
        if runner.list_problem(out, 'findings'):
            raise ValueError(room.why or 'model geçerli JSON döndürmedi')
        tk.result = {'issues': len(out['findings'])}
    found, notes = _checked_findings(card, keys, [
        dict(fd, issue=AFTER_FIX + str(fd.get('issue') or '').replace(AFTER_FIX, ''))
        for fd in out['findings'] if isinstance(fd, dict)])
    res['family_notes'] = list(res.get('family_notes') or []) + notes
    return found


def _ensure_findings(card, keys, res):
    """Earlier/raw audit_chunk ciktisini (veya test ciftlerini) bulgu modeline normalize et."""
    fs = [fd for fd in (res.get('findings') or []) if isinstance(fd, dict)]
    if all(('finding_id' in fd and 'status' in fd and 'occurrence_key' in fd)
           for fd in fs):
        res['findings'] = fs
        return False
    ck = set(keys)
    out = []
    for fd0 in fs:
        key = _resolve_finding_key(card, keys, fd0)
        if key not in ck:
            continue
        out.append(_new_finding(card, key, fd0))
    res['findings'] = out
    return True


def _derive_chunk_state(card, res):
    """Bulgu durumlarindan turetilen alanlar; esc_done turetilmistir."""
    findings = [fd for fd in (res.get('findings') or []) if isinstance(fd, dict)]
    for fd in findings:
        key = fd.get('occurrence_key') or str(fd.get('test') or '')
        fd.setdefault('occurrence_key', key)
        if str(fd.get('severity') or '').lower() == 'minor':
            fd['status'] = 'minor'
            continue
    majors = [fd for fd in findings if _is_major(fd.get('severity'))]
    res['esc_done'] = all(fd.get('status') in TERMINAL_MAJOR for fd in majors)
    res['aggregate_skipped'] = [
        {'test': fd.get('test'), 'occurrence_key': fd.get('occurrence_key'),
         'issue': fd.get('issue')}
        for fd in findings if fd.get('status') == 'skipped_aggregate']
    res['legacy_unverified'] = bool(res.get('legacy_missing_esc')) and not res['esc_done']
    return res


def _normalize_loaded(card, data):
    """Eski (legacy) chunk'i bulgu-bazli durum modeline tasir. (degisti: bool)."""
    if not isinstance(data, dict):
        return False
    if data.get('state_version') == STATE_VERSION:
        return False
    legacy_missing = ('esc_done' not in data) or (data.get('esc_done') is None)
    old_tests = list(data.get('tests') or [])
    new_keys = []
    for t in old_tests:
        tt = str(t)
        if _safe_find_occurrence(card, tt) is not None:
            k = tt
        else:
            ks = _safe_occurrence_keys_by_step(card, tt)
            k = ks[0] if ks else tt
        if k not in new_keys:
            new_keys.append(k)
    data['tests'] = new_keys
    old_rows = [r for r in (data.get('escalated') or []) if isinstance(r, dict)]
    old_agg = [str(x.get('issue')) for x in (data.get('aggregate_skipped') or [])
               if isinstance(x, dict)]
    new_findings = []
    for fd0 in data.get('findings') or []:
        if not isinstance(fd0, dict):
            continue
        key = _resolve_finding_key(card, new_keys, fd0)
        fd = _new_finding(card, key, fd0)
        if fd['severity'] == 'minor':
            fd['status'] = 'minor'
        elif _is_aggregate(card, key):
            fd['status'] = 'skipped_aggregate'
        else:
            st = _result_state(card, key)
            matched_trig = [tr for tr in st['triggers']
                            if _trigger_matches_finding(tr, fd)]
            row_match = None
            for r in old_rows:
                rt = str(r.get('test') or '')
                if rt not in (str(fd['test']), str(key)):
                    continue
                rissues = r.get('issues') or ([r.get('issue')] if r.get('issue') else [])
                if any(_norm_text(fd['issue']) == _norm_text(x) or
                       (_norm_text(fd['issue']) and _norm_text(fd['issue']) in _norm_text(x))
                       for x in rissues):
                    row_match = r
                    break
            if matched_trig:
                tr = matched_trig[0]
                if tr.get('eid'):
                    fd['eid'] = tr.get('eid')
                if st['ok']:
                    fd['status'] = 'already_escalated'
                    fd['verifier_pass'] = st['verifier_pass']
                    fd['repair_rounds'] = st['repair_rounds']
                else:
                    fd['status'] = 'failed'
                    fd['last_error'] = 'legacy trigger var, sonuc basarisiz'
                    fd['verifier_pass'] = st['verifier_pass']
                    fd['repair_rounds'] = st['repair_rounds']
            elif row_match is not None and row_match.get('ok'):
                fd['status'] = 'resolved'
                fd['verifier_pass'] = bool(row_match.get('verifier_pass', True))
                fd['repair_rounds'] = row_match.get('repair_rounds')
                fd['resolved_at'] = row_match.get('at') or time.strftime('%Y-%m-%d %H:%M:%S')
                fd['attempts'] = 1
                if row_match.get('eid'):
                    fd['eid'] = row_match.get('eid')
            else:
                fd['status'] = 'major_open'
                if str(fd['issue']) in old_agg and not _is_aggregate(card, key):
                    fd['status'] = 'major_open'
        new_findings.append(fd)
    data['findings'] = new_findings
    data['state_version'] = STATE_VERSION
    data['migrated_from_legacy'] = True
    data['legacy_missing_esc'] = bool(legacy_missing)
    data['escalated'] = old_rows  # legacy satirlar korunur; sonra normalize edilir
    _derive_chunk_state(card, data)
    return True


def _final_fixes(r):
    """Son kontrolun testi analiste geri gonderdigi anlar."""
    return ['son %s' % t.get('at') for t in _triggers_of(r) if t.get('source') == 'final_control']


def _result_sig(r):
    """Blogun yeniden denetlenmesini gerektiren her sey: girdi, yeniden baslatma, bastan analiz, elle duzenleme ve son kontrolun
    yazdirdigi yeni metin. Blogun kendi yazdirdigi metni kisa kontrol okur (check_fixes)."""
    return [r.get('input_fingerprint')] + [r[k] for k in ('restarted_at', 'forced_at', 'edited_at') if r.get(k)] + _final_fixes(r)


def _options():
    return ([] if evidence.OPTIONS['neighbors'] else ['komsu testler verilmedi']) + (
        ['tam metin'] if evidence.OPTIONS['block_full_text'] else [])


def _results_sig(card, keys, coming=None):
    """Denetlenen sonuclarin girdi ozeti; test girdisi degisirse denetim yenilenir. coming: bkz. plan."""
    fps = [[k] + _result_sig((coming or {}).get(k) or _read_result(card, k) or {}) for k in keys] + _options()
    return hashlib.sha256(json.dumps(fps).encode('utf-8')).hexdigest()[:16]


def _reusable(card, desc, res, coming=None):
    if list(res.get('tests') or []) != list(desc['sub']) or res.get('error'):
        return False
    if res.get('results_sig'):
        return res['results_sig'] == _results_sig(card, desc['sub'], coming)
    return not any((_read_result(card, k) or {}).get('input_fingerprint') for k in desc['sub'])


def split(keys, size):
    """En cok size testlik, en az sayida ve esit bloklar: 34 test 12, 11, 11 olur (15, 15, 4 degil)."""
    n = -(-len(keys) // size)
    small, more = divmod(len(keys), n) if n else (0, 0)
    ends = [i * small + min(i, more) for i in range(n + 1)]
    return [keys[a:b] for a, b in zip(ends, ends[1:])]


def _chunk_descs(card, chunk_size, family_filter, only_keys=None, coming=()):
    descs = []
    for fam, keys in families(card).items():
        if family_filter and family_filter.lower() not in fam.lower():
            continue
        if only_keys is not None and not set(keys) & set(only_keys):
            continue
        has = {k for k in keys if k in coming or os.path.exists(_result_path(card, k))}
        # kosudaki bir testin sonucu olmasa da yeri ayrilir: sonucu gelince veya gelmeyince obur bloklar kaymaz
        slots = [k for k in keys if k in has or only_keys is not None and k in only_keys]
        for i, part in enumerate(split(slots, chunk_size)):
            sub = [k for k in part if k in has]
            if not sub:
                continue
            fname = 'block_controller_%s_%s_%02d.json' % (card, _slug(fam), i)
            lname = 'layer_e_%s_%s_%02d.json' % (card, _slug(fam), i)
            descs.append({
                'idx': len(descs), 'fam': fam, 'sub': sub, 'fname': fname,
                'fpath': os.path.join(OUT, fname),
                'legacy_path': os.path.join(LEGACY_OUT, lname),
            })
    return descs


def plan(card, only_keys, coming, renew=None):
    """Blok asamasi baslamadan: hangi blogun kayitli denetimi kullanilacak? Hicbir sey yazmaz.
    coming: bu kosuda analiz edilecek testler {anahtar: beklenen kayit}; kayitta yalniz _result_sig alanlari bulunur.
    Ekran bloklari asama baslamadan da bu bilgiyle gosterir: found kayitli bulgu sayisi, left denetlenmeyecek blogun durumu."""
    out = []
    for d in _chunk_descs(card, CHUNK, None, only_keys, coming):
        olds = [r for r in (_load_json(d['fpath']), _load_json(d['legacy_path'])) if isinstance(r, dict)]
        for r in olds:
            _normalize_loaded(card, r)
        row, skipped = {'family': d['fam'], 'tests': d['sub']}, renew is not None and not set(d['sub']) & set(renew)
        good = next((r for r in olds if _reusable(card, d, r, coming)), None)
        if good:
            row.update(state='kayitli', found=len(good.get('findings') or []))
            if good.get('check') and skipped:       # onceki kosuda yapilamayan kisa kontrol; bkz. audit_card
                row['check_error'] = good.get('check_error') or 'analiz kapandığı için yapılmadı'
        elif skipped:
            error = olds[0].get('error') if olds and list(olds[0].get('tests') or []) == d['sub'] else None
            row.update(state='atlanir', left='hata' if error else 'eski' if olds else 'yok', error=error)
        else:
            row['state'] = 'yenilenir' if olds else 'yeni'
        out.append(row)
    return out


def _kept_rows(card, keys):
    """Onceki denetimlerin, etkisi test sonucunda hala duran duzeltme satirlari: blok yeniden
    denetlenince geri gonderme kaydi kaybolmaz."""
    eids = {k: {str(t.get('eid')) for t in _result_state(card, k)['triggers'] if t.get('eid')} for k in keys}
    rows = {}
    for p in sorted(glob.glob(os.path.join(OUT, 'block_controller_%s_*.json' % glob.escape(str(card))))):
        for row in (_load_json(p) or {}).get('escalated') or []:
            if isinstance(row, dict) and str(row.get('eid')) in eids.get(row.get('occurrence_key'), ()):
                rows[str(row['eid'])] = row
    return list(rows.values())


def _log_path(card, desc):
    return os.path.join(agentic.WORK, str(card), '_block_controller_chunks', desc['fname'][:-5] + '.jsonl')


def _audit_one(card, cfg, desc, force):
    fpath = desc['fpath']
    if os.path.exists(fpath) and not force:
        res = _load_json(fpath)
        if res is not None:
            changed = _normalize_loaded(card, res)
            if _reusable(card, desc, res):
                _derive_chunk_state(card, res)
                if changed:
                    _save_json(fpath, res)
                return desc, res, True
    if os.path.exists(desc.get('legacy_path') or '') and not force:
        res = _load_json(desc['legacy_path'])
        if res is not None:
            _normalize_loaded(card, res)
            if _reusable(card, desc, res):
                _derive_chunk_state(card, res)
                _save_json(fpath, res)
                return desc, res, True
    logp, prev = _log_path(card, desc), None if force else _load_json(fpath)
    try:
        with live.abortable(desc['fname']):
            res = None if force else quick_audit(card, desc, prev, cfg, logp=logp)
            if res is None:
                rows = _changed_rows(card, desc['sub'], prev)
                res = audit_chunk(card, desc['fam'], desc['sub'], cfg, logp=logp, **({'changed': rows} if rows else {}))
        if res is not None:
            res['escalated'] = _kept_rows(card, desc['sub'])
    except live.Aborted:            # icindeki test yeniden baslatildi; blok sonra bastan denetlenir
        raise
    except Exception as e:
        res = {'family': desc['fam'], 'tests': desc['sub'], 'error': str(e)[:200],
               'findings': [], 'family_notes': [], 'escalated': [],
               'aggregate_skipped': []}
        if (prev or {}).get('snapshot'):        # sonraki deneme neyin degistigini bilsin
            res['snapshot'] = prev['snapshot']
    if res is None:
        return desc, None, False
    res['tests'] = list(res.get('tests') or desc['sub'])
    res['results_sig'] = _results_sig(card, desc['sub'])
    _ensure_findings(card, res['tests'], res)
    res['state_version'] = STATE_VERSION
    _derive_chunk_state(card, res)
    _save_json(fpath, res)
    return desc, res, False


def _row_issues(row):
    iss = row.get('issues')
    if isinstance(iss, list) and iss:
        return iss
    if isinstance(iss, str) and iss.strip():
        return [iss.strip()]
    s = row.get('issue')
    if isinstance(s, str) and s.strip():
        return [x.strip() for x in s.split('|') if x.strip()]
    return []


def audit_card(card, cfg, chunk_size=CHUNK, escalate=True, family_filter=None,
               force=False, workers=None,
               only_keys=None, restarts=None, renew=None, asked=None, queue=None, lanes=None):
    """restarts: kosu surerken yeniden baslatilan testler (restarts.Restarts). renew: verilirse yalniz bu
    testlerin bloklari denetlenir, digerlerinin kayitli denetimi kullanilir. asked: kosu icindeki tekrar turu;
    hata almis blok yalniz bu testlerden birini iceriyorsa yeniden denetlenir.
    queue: bu kosuda analiz edilecek testler (lanes.TestQueue); blok, kendi testleri bitince denetlenir, oburlerini
    beklemez. lanes: butun islerin paylastigi kanallar (lanes.Lanes); verilmezse `workers` kanal acilir."""
    os.makedirs(OUT, exist_ok=True)
    lanes = lanes or Lanes(workers or (cfg or {}).get('test_workers') or 6)
    queue = queue or TestQueue([], [], None)
    descs = _chunk_descs(card, chunk_size, family_filter, only_keys, queue.left)
    results, left = {}, {}          # left: bu turda denetlenmeyecek, gecerli denetimi de olmayan bloklar
    for d in descs:
        old = _load_json(d['fpath']) or {}
        error = old.get('error') if list(old.get('tests') or []) == d['sub'] else None
        if not _reusable(card, d, old) and (
                renew is not None and not set(d['sub']) & set(renew) or
                asked is not None and error and not set(d['sub']) & set(asked)):
            left[d['idx']] = 'hata' if error else 'eski' if old else 'yok'
            if error:               # ozette "denetlenemedi" olarak kalir
                results[d['idx']] = old
    live.emit('blocks', chunks=[dict({'family': d['fam'], 'tests': d['sub']}, **(
        {'left': left[d['idx']], 'error': results.get(d['idx'], {}).get('error')} if d['idx'] in left else {}))
        for d in descs])
    save_lock = threading.Lock()

    def _save_chunk_idx(idx):
        res = results.get(idx)
        if res is None:
            return
        _derive_chunk_state(card, res)
        _save_json(descs[idx]['fpath'], res)

    def _collect(idx, first=0):
        """Biten parcanin duzeltilecek bulgulari: {test anahtari: [(parca, bulgu)]}. first: yalniz bu siradan sonrakiler."""
        tasks = {}
        res = results[idx]
        for fi, fd in enumerate(res.get('findings') or []):
            if fi < first or not isinstance(fd, dict):
                continue
            if not _is_major(fd.get('severity')):
                continue
            if fd.get('status') in TERMINAL_MAJOR:
                continue
            key = fd.get('occurrence_key') or str(fd.get('test') or '')
            st = _result_state(card, key)
            if not st['exists']:
                fd['status'] = 'failed'
                fd['last_error'] = 'sonuc dosyasi yok'
                continue
            if agentic.user_text(st['res']):
                fd['status'] = 'user_text'
                continue
            used = sum(1 for tr in st['triggers'] if tr.get('source') == 'block_controller')
            if used >= agentic.MAX_ESCALATIONS:
                fd['status'] = 'deferred_max_rounds'
                fd['repair_rounds'] = st['repair_rounds']
                live.emit('not_fixed', key=key)     # geri gonderme hakki bitti: ekranda duzeltiliyor gorunmesin
                continue
            matched = [tr for tr in st['triggers']
                       if _trigger_matches_finding(tr, fd)]
            good = [tr for tr in matched if st['ok']]
            if good:
                fd['status'] = 'already_escalated'
                if not fd.get('eid') and good[0].get('eid'):
                    fd['eid'] = good[0].get('eid')
                fd['verifier_pass'] = st['verifier_pass']
                fd['repair_rounds'] = st['repair_rounds']
                continue
            if len(matched) >= 1 and not st['ok']:
                fd['last_error'] = 'onceki trigger sonucu basarisiz'
            tasks.setdefault(key, []).append((idx, fi))
        return tasks

    def _run_esc_group(key, refs):
        entries = []
        seen_fid = set()
        all_idx_ids = sorted({idx for idx, _fi in refs})
        for idx, fi in refs:
            res = results.get(idx)
            if res is None:
                continue
            fds = res.get('findings') or []
            if fi >= len(fds):
                continue
            fd = fds[fi]
            fid = fd.get('finding_id')
            if fid in seen_fid:
                continue
            seen_fid.add(fid)
            entries.append((idx, fd))
        if not entries:
            return None
        uniq_issues = {}
        for _idx, fd in entries:
            uniq_issues.setdefault(_norm_text(fd.get('issue')), fd)
        issues_list = sorted(uniq_issues.values(), key=lambda x: x.get('issue') or '')
        issue_strs = [x.get('issue') for x in issues_list]
        entry_fids = {x.get('finding_id') for _i, x in entries
                      if x.get('finding_id')}
        finding_ids = sorted(entry_fids)
        eid = _row_eid(key, issue_strs)
        idx_ids = all_idx_ids
        before = _snapshot(card, [key]).get(key, {}).get('text')
        with save_lock:
            for idx in idx_ids:
                res = results.get(idx)
                if res is None:
                    continue
                for fd in res.get('findings') or []:
                    if fd.get('finding_id') in entry_fids:
                        fd['status'] = 'escalated'
                        fd['attempts'] = int(fd.get('attempts') or 0) + 1
                        fd['eid'] = eid
                        fd['last_error'] = ''
                res['check'] = dict(res.get('check') or {}, **{key: before})
                _save_chunk_idx(idx)
        parts = []
        for fd in issues_list:
            parts.append('[block_controller:%s] %s (duzeltme: %s)' % (
                fd.get('area') or 'aile', fd.get('issue'), fd.get('correction')))
        fb = '\n'.join(parts)
        display = _display_test(key)
        r = None
        err = ''
        try:
            r = agentic.escalate_test(
                card, display, cfg, feedback=fb, source='block_controller',
                occurrence=key, key=key, eid=eid, finding_ids=finding_ids)
            if r is None:
                err = 'eskalasyon sonucu yok (result dosyasi bulunamadi)'
        except Exception as e:
            err = str(e)[:200]
        st = _result_state(card, key)
        trigger_added = any(
            (tr.get('eid') and str(tr.get('eid')) == str(eid)) or
            (tr.get('finding_ids') and
             set(finding_ids) & set(tr.get('finding_ids') or []))
            for tr in st['triggers'])
        deferred = False
        if r is not None and not trigger_added:
            deferred = any(
                str(dd.get('source') or '') == 'block_controller' and
                dd.get('reason') == 'max_rounds'
                for dd in (r.get('deferred_escalations') or []) if isinstance(dd, dict))
        with save_lock:
            for idx in idx_ids:
                res = results.get(idx)
                if res is None:
                    continue
                for fd in res.get('findings') or []:
                    if fd.get('finding_id') not in entry_fids:
                        continue
                    if deferred:
                        fd['status'] = 'deferred_max_rounds'
                        fd['repair_rounds'] = st['repair_rounds']
                        continue
                    fd['verifier_pass'] = st['verifier_pass']
                    fd['repair_rounds'] = st['repair_rounds']
                    if err:
                        fd['status'] = 'failed'
                        fd['last_error'] = err
                    elif st['ok']:
                        fd['status'] = 'resolved'
                        fd['last_error'] = ''
                        fd['verifier_pass'] = True
                        fd['resolved_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
                    else:
                        fd['status'] = 'failed'
                        fd['last_error'] = 'verifier/det bulgusu kaldi'
                if err or deferred or not st['ok']:         # zaten incelenecek; kisa kontrol gerekmez
                    res['check'].pop(key, None)
                _save_chunk_idx(idx)
        if err or deferred:
            live.emit('not_fixed', key=key, error=err or None)
        if deferred:
            print('  [BC] ertelendi (max tur) %s / %s' % (card, display), flush=True)
            return None
        status = 'failed'
        if not err and st['ok']:
            status = 'resolved'
        row = {
            'test': display,
            'occurrence_key': key,
            'issue': ' | '.join(str(x) for x in issue_strs),
            'issues': issue_strs,
            'issue_count': len(issue_strs),
            'ok': bool(r is not None and not err and st['ok']),
            'status': status,
            'trigger_added': bool(trigger_added),
            'verifier_pass': bool(st['verifier_pass']),
            'repair_rounds': st['repair_rounds'],
            'chunks': idx_ids,
            'eid': eid,
            'finding_ids': finding_ids,
            'error': err,
            'at': time.strftime('%Y-%m-%d %H:%M:%S'),
        }
        with save_lock:
            for idx in idx_ids:
                res = results.get(idx)
                if res is None:
                    continue
                rows = [rr for rr in (res.get('escalated') or [])
                        if isinstance(rr, dict) and rr.get('eid') != eid]
                rows.append(row)
                res['escalated'] = rows
                _save_chunk_idx(idx)
        print('  [BC] eskalasyon %s / %s: %d bulgu, ver=%s, durum=%s' % (
            card, display, len(issue_strs), row['verifier_pass'], status),
            flush=True)
        return row

    def _cool(d):
        """Yeniden istenen is bitti; blogun sonraki denetimleri olagan sicaklikla sorulur."""
        if restarts:
            restarts.hot -= set(d['sub'])

    def _audited(d, fut):
        try:
            desc, res, existing = fut.result()
        except Exception as e:
            print('  [BC] HATA %s / %s: %s' % (card, _slug(d['fam']), str(e)[:160]), flush=True)
            return
        if res is None:
            return
        if existing and res.get('check'):       # onceki kosuda yapilamayan kisa kontrol
            if renew is not None and not set(desc['sub']) & set(renew) or (
                    asked is not None and res.get('check_error') and not set(desc['sub']) & set(asked)):
                res.setdefault('check_error', 'analiz kapandığı için yapılmadı')
            else:
                res.pop('check_error', None)
        live.emit('block', family=desc['fam'], tests=desc['sub'], cached=existing, check_error=res.get('check_error'),
                  error=res.get('error'), quick=(res.get('quick') or {}).get('tests'), findings=[
                      {k: fd.get(k) for k in ('occurrence_key', 'severity', 'issue', 'correction')}
                      for fd in res.get('findings') or [] if isinstance(fd, dict)])
        if not existing:
            print('  [BC] denetim %s / %s: %d bulgu, %d not' % (
                card, _slug(desc['fam']), len(res.get('findings') or []),
                len(res.get('family_notes') or [])), flush=True)
        if not existing and not res.get('error'):
            _cool(desc)
        with save_lock:
            results[desc['idx']] = res
            if escalate:
                for key, refs in _collect(desc['idx']).items():
                    waiting.setdefault(key, []).extend(refs)
            _save_chunk_idx(desc['idx'])

    # Bulgu, parcasi biter bitmez analiste doner; uzun suren baska parcayi beklemez.
    # Denetim ve duzeltme ayni havuzu paylasir: toplam is kanal sayisini asmaz. Bir test, icinde bulundugu parca denetlenirken degistirilmez ve ayni anda iki kez
    # duzeltilmez.
    # Bir parcanin butun duzeltmeleri bitince kendi bulgusunun giderildigine kisa bir cagriyla bakilir ('kontrol').
    # Suren veya yeni bulgu ayni yoldan analiste doner; test basina hak (MAX_ESCALATIONS) donguyu bitirir.
    # Testlerin analizi de bu dongudedir: blok, icindeki testlerin hepsi bitince siraya girer ve ilk bosalan kanala,
    # sirada bekleyen baska testlerden once girer.
    # Yeniden baslatilan test siradaki bos kanala girer; blogu denetleniyorsa o denetim kesilir ve
    # yeni sonuctan sonra bastan yapilir. Yeni sonuc yazilamadiysa eski denetim gecerli kalir.
    owner = {k: d['idx'] for d in descs for k in d['sub']}
    todo = [d for d in descs if d['idx'] not in left]
    unfinished = {d['idx'] for d in todo}
    waiting = {}
    running = {}            # is -> ('denetim' | 'kontrol', parca) | ('duzeltme' | 'analiz', test)
    PART = ('denetim', 'kontrol')

    def _unchecked():
        """Duzeltmeleri bitmis, kisa kontrolu bekleyen parcalar."""
        busy = {owner.get(v) if kind not in PART else v for kind, v in running.values()} | {
            owner.get(k) for k in set(waiting) | queue.left}
        return [i for i, res in results.items() if i not in unfinished and i not in busy and
                escalate and res.get('check') and not res.get('check_error')]

    def _hot(d):
        """Bu blogun denetimi ekrandan yeniden mi baslatildi?"""
        return bool(restarts and restarts.hot & set(d['sub']))

    def _audit(d):
        with live.restarted(_hot(d)):
            return _audit_one(card, cfg, d, force)

    def _check(d):
        with live.restarted(_hot(d)), live.abortable(d['fname']):
            return check_fixes(card, d, results[d['idx']], cfg, logp=_log_path(card, d))

    def _checked(d, fut):
        res, error, found = results[d['idx']], '', []
        try:
            found = fut.result()
        except Exception as e:
            error = str(e)[:200] or type(e).__name__
            print('  [BC] duzeltme kontrolu HATA %s / %s: %s' % (card, _slug(d['fam']), error), flush=True)
        live.emit('block_check', family=d['fam'], tests=d['sub'], error=error or None,
                  checked=[k for k in res['check'] if not agentic.user_text(_read_result(card, k))], findings=[
                      {k: fd.get(k) for k in ('occurrence_key', 'severity', 'issue', 'correction')} for fd in found])
        with save_lock:
            if error:
                res['check_error'] = error
            else:
                first = len(res.get('findings') or [])
                res.pop('check')
                _cool(d)
                res['findings'] = list(res.get('findings') or []) + found
                for key, refs in _collect(d['idx'], first).items():
                    waiting.setdefault(key, []).extend(refs)
            _save_chunk_idx(d['idx'])

    def _requeue(idx):
        for k in [k for k, refs in waiting.items() if refs[0][0] == idx]:
            del waiting[k]
        if idx not in unfinished:
            unfinished.add(idx)
            todo.insert(0, descs[idx])

    def _restart_audits():
        """Istenen bloklarin denetimi: suruyorsa kesilir, hata aldiysa siraya girer. Bu arada basariyla
        bitmisse yeniden yapilmaz."""
        auditing = {v for kind, v in running.values() if kind in PART}
        for key in reversed(restarts.take_blocks()):    # her biri basa eklenir: toplu istek sirasiyla islensin
            if renew is not None:
                renew.add(key)
            idx = owner.get(key)
            if idx in auditing:
                if not live.abort(descs[idx]['fname']):     # tam bitti veya baslamak uzere: sonraki turda bakilir
                    restarts.blocks.append(key)
            elif idx is not None and (idx not in results or results[idx].get('error')):
                _requeue(idx)
            elif idx not in unfinished and results[idx].pop('check_error', None):
                pass                    # yalniz kisa kontrol yinelenir
            elif idx not in unfinished:
                _cool(descs[idx])
                live.emit('restart_block', key=key, late=True)

    def _requests():
        for key in reversed(restarts.take()) if restarts else ():   # her biri basa eklenir: toplu istek sirasiyla islensin
            queue.restart(key)
            if key in owner:
                _requeue(owner[key])
                live.abort(descs[owner[key]]['fname'])
        if restarts:
            _restart_audits()

    def _room():
        return len(running) < lanes.size

    def _tests(busy, urgent=False):
        """Bosta kanal oldukca siradaki testleri baslatir. busy: su an dokunulmayacak testler."""
        while _room():
            job = queue.take(busy, urgent)
            if not job:
                break
            busy.add(job[0])
            running[ex.submit(lanes.on, job[1])] = ('analiz', job[0])

    def _drop_missing(d):
        """Analiz edilemeyen ve eski sonucu da olmayan test bloktan cikar; kalan testler yine denetlenir."""
        gone = [k for k in d['sub'] if not os.path.exists(_result_path(card, k))]
        if gone:
            d['sub'] = [k for k in d['sub'] if k not in gone]
            for k in gone:
                del owner[k]
            live.emit('block_left_out', keys=gone)
        return bool(d['sub'])

    with lanes.pool() as ex:
        while True:
            _requests()
            queue.check_empty()
            lanes.refresh()
            if not (todo or waiting or running or queue.left or
                    restarts and (restarts.waiting or restarts.blocks) or _unchecked()):
                break
            fixing = {v for kind, v in running.values() if kind not in PART}
            auditing = {v for kind, v in running.values() if kind in PART}
            for key in [k for k in waiting if k not in fixing and owner.get(k) not in unfinished]:
                if not _room():
                    break
                fixing.add(key)
                running[ex.submit(lanes.on, _run_esc_group, key, waiting.pop(key))] = ('duzeltme', key)
            busy = fixing | {k for i in auditing for k in descs[i]['sub']}
            _tests(busy, urgent=True)
            for idx in _unchecked():
                if not _room():
                    break
                running[ex.submit(lanes.on, _check, descs[idx])] = ('kontrol', idx)
            for d in [d for d in todo if d['idx'] not in auditing and not set(d['sub']) & (fixing | queue.left)]:
                if not _room():
                    break
                todo.remove(d)
                if _drop_missing(d):
                    running[ex.submit(lanes.on, _audit, d)] = ('denetim', d['idx'])
                else:
                    unfinished.discard(d['idx'])
            _tests(busy | {k for kind, v in running.values() if kind in PART for k in descs[v]['sub']})
            finished = wait(running, timeout=restarts and restarts.poll(), return_when=FIRST_COMPLETED).done
            _requests()                 # kesilen isin istegi, sonucundan once alinir
            for fut in finished:
                kind, what = running.pop(fut)
                if kind == 'denetim' and (isinstance(fut.exception(), live.Aborted) or
                                          set(descs[what]['sub']) & queue.left):
                    todo.insert(0, descs[what])
                elif kind == 'kontrol':     # kesildiyse: ya yeniden yapilir ya da blok bastan denetlenir
                    if what not in unfinished and not isinstance(fut.exception(), live.Aborted):
                        _checked(descs[what], fut)
                elif kind == 'analiz':
                    if queue.done(what, fut) and what not in owner and restarts:
                        restarts.unaudited.append(what)
                elif kind == 'denetim':
                    unfinished.discard(what)
                    _audited(descs[what], fut)
                elif fut.exception():
                    print('  [BC] eskalasyon gorevi hata: %s' % str(fut.exception())[:180],
                          flush=True)
    ordered = [d for d in descs if d['idx'] in results]

    for d in ordered:
        _derive_chunk_state(card, results[d['idx']])
        if not results[d['idx']].get('error') and _reusable(card, d, results[d['idx']]):
            results[d['idx']].update(snapshot=_snapshot(card, d['sub']), options=_options())
        _save_json(d['fpath'], results[d['idx']])

    # ---- summary + kapanis kapisi ----
    summary = {'card': str(card), 'at': time.strftime('%Y-%m-%d %H:%M:%S'),
               'state_version': STATE_VERSION,
               'chunks': [], 'escalations': [], 'findings': []}
    for d in ordered:
        res = results[d['idx']]
        fds = [fd for fd in (res.get('findings') or []) if isinstance(fd, dict)]
        summary['chunks'].append({
            'family': d['fam'],
            'tests': [_display_test(k) for k in (res.get('tests') or [])],
            'occurrence_keys': list(res.get('tests') or []),
            'file': d['fname'],
            'findings': len(fds),
            'notes': len(res.get('family_notes') or []),
            'error': res.get('error') or res.get('check_error'),
            'esc_done': bool(res.get('esc_done')),
            'legacy_unverified': bool(res.get('legacy_unverified')),
            'migrated_from_legacy': bool(res.get('migrated_from_legacy')),
        })
        for fd in fds:
            row = dict(fd)
            row['family'] = d['fam']
            summary['findings'].append(row)
    seen_eid = {}
    for d in ordered:
        res = results[d['idx']]
        for row in res.get('escalated') or []:
            if not isinstance(row, dict):
                continue
            row = dict(row)
            key = row.get('occurrence_key') or _display_test(row.get('test'))
            row.setdefault('occurrence_key', key)
            if not row.get('eid'):
                iss = []
                if row.get('issues'):
                    iss = row.get('issues')
                elif row.get('issue'):
                    iss = [row.get('issue')]
                row['eid'] = _row_eid(key, iss)
            eid = row['eid']
            prev = seen_eid.get(eid)
            if prev is None or (prev.get('status') != 'resolved' and
                                row.get('status') == 'resolved'):
                seen_eid[eid] = row
    summary['escalations'] = list(seen_eid.values())

    # result trigger uzlastirmasi
    result_eids = set()
    legacy_no_eid = 0
    all_keys = set()
    for d in ordered:
        all_keys.update(results[d['idx']].get('tests') or [])
    for key in sorted(all_keys):
        st = _result_state(card, key)
        for tr in st['triggers']:
            if str(tr.get('source') or '') not in ('block_controller', 'layer_e'):
                continue
            if tr.get('eid'):
                result_eids.add(str(tr['eid']))
            else:
                legacy_no_eid += 1
    for row in summary['escalations']:
        eid = str(row.get('eid') or '')
        if 'trigger_added' not in row or row.get('trigger_added') is None:
            row['trigger_added'] = eid in result_eids
        elif eid not in result_eids and row.get('status') in ('resolved', 'already_escalated'):
            row['trigger_added'] = False
    # Ozetin trigger iddiasi: basariyla tamamlanmis satirlar her zaman bir trigger
    # olayi iddia eder (result'ta eksikse uzlastirma FAIL). Basarisiz satirlar
    # yalniz trigger gercekten eklendiyse sayilir.
    summary_eids = {str(r.get('eid')) for r in summary['escalations']
                    if r.get('eid') and
                    (r.get('trigger_added') or
                     r.get('status') in ('resolved', 'already_escalated'))}
    reconciled = (summary_eids == result_eids) and (legacy_no_eid == 0)

    by_status = {}
    for fd in summary['findings']:
        stt = fd.get('status') or 'major_open'
        by_status[stt] = by_status.get(stt, 0) + 1
    major_statuses = ['major_open', 'escalated', 'failed', 'resolved',
                      'already_escalated', 'skipped_aggregate', 'deferred_max_rounds', 'user_text']
    major_by_status = {s: by_status.get(s, 0) for s in major_statuses}
    unprocessed = sum(major_by_status[s] for s in ('major_open', 'escalated', 'failed'))
    failed_count = major_by_status['failed']
    major_open_count = major_by_status['major_open']
    legacy_unverified_chunks = sum(
        1 for c in summary['chunks'] if c.get('legacy_unverified'))
    chunk_errors = sum(1 for c in summary['chunks'] if c.get('error'))
    needs_review = major_by_status['deferred_max_rounds'] + major_by_status['user_text']
    complete = bool(unprocessed == 0 and needs_review == 0 and failed_count == 0 and
                    major_open_count == 0 and reconciled and
                    legacy_unverified_chunks == 0 and chunk_errors == 0)
    summary['counts'] = {
        'findings': len(summary['findings']),
        'minor': by_status.get('minor', 0),
        'major_total': sum(major_by_status.values()),
        'major_by_status': major_by_status,
        'escalation_rows': len(summary['escalations']),
        'escalation_resolved': sum(1 for r in summary['escalations']
                                   if r.get('status') == 'resolved'),
        'escalation_failed': sum(1 for r in summary['escalations']
                                 if r.get('status') == 'failed'),
    }
    summary['unprocessed_major'] = unprocessed
    summary['failed'] = failed_count
    summary['major_open'] = major_open_count
    summary['legacy_unverified_chunks'] = legacy_unverified_chunks
    summary['chunk_errors'] = chunk_errors
    summary['trigger_reconciliation'] = {
        'summary_trigger_events': len(summary_eids),
        'result_trigger_events': len(result_eids),
        'summary_eids': sorted(summary_eids),
        'result_eids': sorted(result_eids),
        'legacy_result_triggers_without_eid': legacy_no_eid,
        'match': bool(reconciled),
    }
    summary['complete'] = complete
    summary['needs_review'] = needs_review
    only_review = needs_review and not (unprocessed or legacy_unverified_chunks or chunk_errors)
    summary['status'] = ('complete' if complete else
                         'needs_review' if only_review and reconciled else 'incomplete')
    rp = _write_summary(card, summary)
    print('  [BC] ozet: %s (chunk %d, bulgu %d, eskalasyon %d, durum %s, '
          'islenmemis major %d, failed %d)' % (
              rp, len(summary['chunks']), len(summary['findings']),
              len(summary['escalations']), summary['status'],
              unprocessed, failed_count), flush=True)
    if not complete:
        print('  [BC] UYARI: kapanis kapisi KAPALI: %s' % json.dumps({
            'unprocessed_major': unprocessed, 'failed': failed_count,
            'major_open': major_open_count,
            'legacy_unverified_chunks': legacy_unverified_chunks,
            'chunk_errors': chunk_errors,
            'trigger_reconciled': reconciled}), flush=True)
    return summary


def _write_summary(card, summary):
    rp = os.path.join(OUT, 'block_controller_summary_%s.json' % card)
    _save_json(rp, summary)
    return rp


def audit_legacy_chunks(card, cfg, escalate=True):
    """Legacy layer_e chunk dosyalarini (yeni family bolunmesinden bagimsiz) tara.

    24C icin: eski layer_e_<kart>_*.json dosyalarini bulgu durum modeline tasir,
    yeni OUT dizinine yazar ve acik major'lari eskalasyona alir.
    """
    os.makedirs(OUT, exist_ok=True)
    if not os.path.isdir(LEGACY_OUT):
        return {'card': str(card), 'legacy_files': 0}
    files = sorted(f for f in os.listdir(LEGACY_OUT)
                   if f.startswith('layer_e_%s_' % card) and f.endswith('.json'))
    migrated = 0
    for fn in files:
        src = os.path.join(LEGACY_OUT, fn)
        data = _load_json(src)
        if not isinstance(data, dict):
            continue
        dst = os.path.join(OUT, 'block_controller_' + fn[len('layer_e_'):])
        existing = _load_json(dst)
        if existing is not None:
            continue
        _normalize_loaded(card, data)
        _derive_chunk_state(card, data)
        _save_json(dst, data)
        migrated += 1
    return audit_card(card, cfg, escalate=escalate)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cards', required=True)
    ap.add_argument('--chunk', type=int, default=CHUNK)
    ap.add_argument('--no-escalate', action='store_true')
    ap.add_argument('--family', default=None,
                    help='yalniz adi bu metni iceren aileyi denetle (test icin)')
    ap.add_argument('--force', action='store_true',
                    help='mevcut chunk dosyalarini yok say, yeniden denetle')
    ap.add_argument('--workers', type=int, default=0,
                    help='ayni anda yuruyen denetim ve duzeltme sayisi (varsayilan: TEST_WORKERS veya 6)')
    ap.add_argument('--legacy-scan', action='store_true',
                    help='eski layer_e chunk dosyalarini tara/tasit')
    args = ap.parse_args()
    cfg = runner.load_cfg()
    evidence.set_options(cfg)
    for card in [c.strip() for c in args.cards.split(',') if c.strip()]:
        print('== BLOK DENETLEYICI %s ==' % card, flush=True)
        if args.legacy_scan:
            audit_legacy_chunks(card, cfg, escalate=not args.no_escalate)
        else:
            audit_card(card, cfg, chunk_size=args.chunk,
                       escalate=not args.no_escalate,
                       family_filter=args.family, force=args.force,
                       workers=args.workers)


if __name__ == '__main__':
    main()
