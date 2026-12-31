# -*- coding: utf-8 -*-
"""Full AI API worker agentic orkestrasyonu.

Katman A: controller/kanit (evidence) + card synthesis
Katman B: analist worker (tool-calling)
Katman C: akilli verifier + repair
Katman D: deterministik guardrail
"""
import contextlib
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'agent'))
import budget  # noqa: E402
import card_info  # noqa: E402
import device_state  # noqa: E402
import evidence  # noqa: E402
import limits  # noqa: E402
import live  # noqa: E402
import restarts  # noqa: E402
import runner  # noqa: E402

# TESTANALIZ_OUTPUT: demo kosusu gercek sonuclara karismasin diye ayri klasore yazar
OUTPUT = os.environ.get('TESTANALIZ_OUTPUT') or os.path.join(ROOT, 'output', 'agent')
WORK = os.path.join(OUTPUT, 'work')
CACHE = os.path.join(OUTPUT, 'cache')
RESULTS = os.path.join(OUTPUT, 'results')
DOCS = (os.path.join(OUTPUT, 'docs') if os.environ.get('TESTANALIZ_OUTPUT')
        else os.path.join(ROOT, 'docs', 'analysis'))


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def system_prompt(name):
    """Ajanin promptu; rol, okuyucu ve dil bolumu (_ortak.md) hepsinde aynidir."""
    folder = os.path.join(ROOT, 'agent', 'prompts')
    head, sep, rest = _read(os.path.join(folder, name)).partition('\n## ')
    return head.rstrip() + '\n\n' + _read(os.path.join(folder, '_ortak.md')).rstrip() + '\n' + sep + rest


def _norm(s):
    t = (s or '').lower().replace(',', '.')
    t = t.replace('–', '-').replace('—', '-').replace('≤', '<=').replace('≥', '>=')
    return re.sub(r'\s+', ' ', t).strip()


def _nums(s):
    return set(re.findall(r'-?\d+(?:\.\d+)?', _norm(s)))


def _floats(s):
    return limits.numbers(s)


def _refs(s):
    return set(re.findall(r'(?<![A-Za-z0-9_.])([A-Z]{1,4}\d{1,5})(?![A-Za-z0-9])', s or ''))


_CHAN_SEQ_RE = re.compile(r'\bKANAL[ _-]?([A-D])\b', re.I)
_CHAN_ROLE_RES = (
    re.compile(r'\b([A-D])\s*\(', re.I),
    re.compile(r'\b([A-D])\s*kanal', re.I),
    re.compile(r'kanal[ıi]?\s*([A-D])\b', re.I),
)
_CHAN_NET_RE = re.compile(r'_(?:CH|IN|OUT|SENSE)_([A-D])(?:_|$)')


def _test_channel(cc):
    """Testin ait oldugu kanal (A-D): once sekans adi, sonra aciklama."""
    seq = str(((cc.get('flow') or {}).get('sequence')) or '')
    for s in (seq, str(cc.get('test') or '')):
        m = _CHAN_SEQ_RE.search(s)
        if m:
            return m.group(1).upper()
    return None


def _chan_letters(comp):
    """Bilesen role/pin netlerinden cikarilan kanal harfleri."""
    out = set()
    role = str((comp or {}).get('role') or '')
    for rx in _CHAN_ROLE_RES:
        for m in rx.finditer(role):
            out.add(m.group(1).upper())
    for net in ((comp or {}).get('pins') or {}).values():
        m = _CHAN_NET_RE.search(str(net))
        if m:
            out.add(m.group(1).upper())
    return out


def _compact_tool(name, res):
    if not isinstance(res, dict):
        return res
    if name == 'get_net':
        if res.get('component'):
            comp = res['component']
            return {'input': res.get('input'), 'resolved_as': 'component',
                    'ref': comp.get('ref'), 'type': comp.get('type'),
                    'block_id': comp.get('block_id'), 'nets': comp.get('nets'),
                    'pins': comp.get('pins'), 'normal_gerilim': comp.get('normal_gerilim')}
        ctx = res.get('context') or {}
        return {'input': res.get('input'), 'net': res.get('net'),
                'count': ctx.get('count'), 'normal_gerilim': res.get('normal_gerilim'),
                'members': [(m.get('ref'), m.get('pin'))
                            for m in (ctx.get('members') or [])][:20],
                'related_rails': (res.get('related_rails') or [])[:10],
                'candidates': (res.get('candidates') or [])[:10],
                'error': res.get('error')}
    if name in ('get_component', 'resolve_ref'):
        return {k: res.get(k) for k in (
            'ref', 'type', 'value', 'block_id', 'block_name', 'nets', 'pins',
            'normal_gerilim', 'test_point', 'error', 'candidates')}
    if name == 'get_block':
        return {'block_id': res.get('block_id'), 'name': res.get('name'),
                'kind': res.get('kind'),
                'function': (res.get('function') or '')[:300],
                'component_count': len(res.get('components') or []),
                'components': (res.get('components') or [])[:30],
                'supply_rails': res.get('supply_rails')}
    if name == 'get_power':
        return [{'rail': p.get('rail'),
                 'source': (p.get('power_tree') or {}).get('source'),
                 'expected': (p.get('power_tree') or {}).get('expected_voltage')}
                for p in (res or [])][:10]
    if name == 'get_prior':
        return {'prior_tests': [(p.get('test'), p.get('description'), p.get('nets'),
                                 p.get('limit_text'))
                                for p in (res.get('prior_tests') or [])][:12],
                'mode': res.get('mode')}
    return res


def _tools(card):
    c = evidence.card_obj(card)

    def get_net(net):
        raw = str(net or '').strip()
        if raw in (c.comp or {}):
            comp = evidence.component_context(card, raw)
            return {'input': raw, 'resolved_as': 'component', 'component': comp}
        resolved, cands = evidence.resolve_net_name(card, raw)
        if not resolved:
            return {'input': raw, 'error': 'net bulunamadi', 'candidates': cands}
        return {'input': raw, 'net': resolved,
                'normal_gerilim': evidence.expected_dc(card, resolved),
                'context': evidence.net_context(card, resolved),
                'related': evidence.related_context(card, resolved),
                'related_rails': sorted(evidence.related_nets(card, [resolved]))}

    def find_net(text):
        return evidence.find_net(card, text)

    def find_steps(text):
        return evidence.find_steps(card, text)

    def flow_around(test, occurrence=None):
        return evidence.flow_around(card, test, occurrence or None)

    def get_component(ref):
        return evidence.component_context(card, ref)

    def resolve_ref(ref):
        cc = evidence.component_context(card, ref)
        if cc.get('error'):
            return cc
        return {'ref': cc.get('ref'), 'type': cc.get('type'), 'value': cc.get('value'),
                'block_id': cc.get('block_id'), 'block_name': cc.get('block_name'),
                'nets': cc.get('nets'), 'pins': cc.get('pins'),
                'normal_gerilim': cc.get('normal_gerilim'),
                'test_point': cc.get('test_point'), 'neighbor_refs': cc.get('neighbor_refs')}

    def get_block(block_id):
        b = (c.blocks or {}).get(block_id)
        return b or {'error': 'blok yok'}

    def get_power(rail):
        resolved, cands = evidence.resolve_net_name(card, rail)
        if not resolved:
            return {'error': 'ray bulunamadi', 'input': rail, 'candidates': cands}
        return evidence.power_context(card, [resolved])

    def get_prior(test, occurrence=None):
        cc = evidence.condition_card(card, test,
                                     occurrence if occurrence else None)
        if cc.get('error'):
            return {'error': cc.get('error')}
        return {'prior_tests': cc.get('prior_tests'), 'flow': cc.get('flow'),
                'facts': cc.get('facts'), 'mode': cc.get('mode'),
                'device_state': cc.get('device_state'),
                'state_actions': cc.get('state_actions'),
                'occurrence': cc.get('occurrence'),
                'context_pack': cc.get('context_pack')}

    def submit_analysis(analysis):
        return {'ok': True, 'note': 'analiz alindi'}

    defs = [
        runner.tool('get_net', 'Bir agin uyeleri/rolleri ve iliskili raylar; '
                               'ref verilirse malzemenin netlerini dondurur.',
                    {'net': {'type': 'string'}}, ['net']),
        runner.tool('find_net', 'Hat adi tam bilinmiyorsa arama: metni hat adlarinda, malzeme adlarinda ve gorev '
                                'aciklamalarinda arar, butun adaylari dondurur.',
                    {'text': {'type': 'string'}}, ['text']),
        runner.tool('find_steps', 'TestStand programinda arama: sekans adi, adim adi, ifade veya parametre ver; uyan '
                                  'adimlari limit, ifade ve cagrilariyla dondurur. Kanittaki eksik limiti ve olcum ayrintisini '
                                  'bulmak icindir; baska numarali testin limiti bu testin limiti degildir.',
                    {'text': {'type': 'string'}}, ['text']),
        runner.tool('flow_around', 'Testin butun ust basliklari, hemen onceki numarasiz adimlari (limit, ifade ve bu teste '
                                   'ait olma dayanagiyla), kendi alt adimlari ve sonraki testleri. Hat, malzeme, limit veya baska '
                                   'bir ayrinti belirsizse kullan. Ayni numara birden cok yerdeyse occurrence anahtarini ver.',
                    {'test': {'type': 'string'}, 'occurrence': {'type': 'string'}}, ['test']),
        runner.tool('get_component',
                    'Bir malzemenin tip/deger/rol/blok/pin-net/komsu bilgisi.',
                    {'ref': {'type': 'string'}}, ['ref']),
        runner.tool('resolve_ref',
                    'Ref -> pin netleri + blok + komsu ref listesi.',
                    {'ref': {'type': 'string'}}, ['ref']),
        runner.tool('get_block', 'Bir blogun adi/islevi/komponent listesi.',
                    {'block_id': {'type': 'string'}}, ['block_id']),
        runner.tool('get_power', 'Bir rayin guc agaci/iliskili elemanlari.',
                    {'rail': {'type': 'string'}}, ['rail']),
        runner.tool('get_prior', 'Bir testin onceki test baglami; occurrence '
                                  'anahtari verilirse o occurrence baglami.',
                    {'test': {'type': 'string'},
                     'occurrence': {'type': 'string'}}, ['test']),
        runner.tool('submit_analysis', 'Q1-Q6 analiz JSONunu teslim et.',
                    {'analysis': {'type': 'object'}}, ['analysis']),
    ]
    impls = {'get_net': get_net, 'find_net': find_net, 'find_steps': find_steps,
             'flow_around': flow_around, 'get_component': get_component,
             'resolve_ref': resolve_ref, 'get_block': get_block,
             'get_power': get_power, 'get_prior': get_prior,
             'submit_analysis': submit_analysis}
    ledger = []
    wrapped = {}
    for name, fn in impls.items():
        def _make(n, f):
            def _call(**kw):
                res = f(**kw)
                try:
                    ledger.append({'tool': n, 'args': kw,
                                   'result': _compact_tool(n, res)})
                    if len(ledger) > 80:
                        del ledger[:20]
                except Exception:
                    ledger.append({'tool': n, 'args': kw,
                                   'result': {'error': 'compact edilemedi'}})
                return res
            return _call
        wrapped[name] = _make(name, fn)
    return defs, wrapped, ledger


def _split_context(card):
    """Kanit ile yalniz baglam olan bilgiyi ayirir: (condition_card, baglam metni)"""
    c = dict(card)
    ctx = {k: c.pop(k) for k in ('device_state', 'context_nets') if c.get(k)}
    if not ctx:
        return c, ''
    return c, ('YALNIZ_BAGLAM (olculen agi, limiti ve kontrol edilecek malzemeleri BELIRLEMEZ. device_state: '
               'olcumden hemen onceki cihaz durumu; buradaki role, kaynak ve anahtarlar test duzenegine aittir, '
               'kart malzemesi degildir. context_nets: komsu testlerin adinda gecen aglar, bu testte olculmez):\n'
               + budget.dumps(ctx))


def _user_analyst(cc, feedback=None, previous=None, limit=None):
    parts = [
        'CARD=%s TEST=%s MODE=%s' % (cc.get('card'), cc.get('test'), cc.get('mode')),
        'Asagidaki condition_card kanittir. Q1-Q6 analizini sistem promptundaki '
        'JSON semasina gore yaz. Olgulari (limit/birim/mod/kaynak) degistirme.',
        'ZORUNLU (kural 3c): Analizde adi gececek her malzeme refi icin '
        'get_component(ref), her net icin get_net(<net>) cagir; get_block listesi '
        'tek basina kanit degildir. condition_cardda hazir verilen alanlar '
        '(named_components, test_points, facts_key_refs, nets, facts_probe_points) '
        'dogrulanmis sayilir.',
        'BAGLAM KURALI: Onceki testlerde gercekten ne yapildigini context_pack '
        '(prior_tests, sequence_prior, preconditions, setup_cleanup, state_actions) '
        've flow alanlarindan oku. Test adi veya step_id tek basina yorum nedeni '
        'degildir; ayni step_id farkli sequence/description baglaminda AYRI bir test '
        'olabilir (occurrence.all bu occurrencelari listeler). state_actions '
        'relation=before/after kayitlari durum degistiren adimlari verir (or. onceki '
        'FPGA Yazilim Silme, sonraki FPGA Yazilim Yukleme, Configure, LED, guc/role). '
        'LED/yazilim/configure gibi baglama duyarli testlerde yorumunu bu duruma gore '
        'kur; gerekli durum adimi contextte hic yoksa open_questions alanina zorunlu '
        'not yaz.',
        'CIHAZ DURUMU: device_state, bu testin olcumu baslamadan hemen onceki son bilinen durumdur; '
        'ayar ne kadar eski olursa olsun degisene kadar gecerlidir ve onceki testlerin gectigi akis '
        'varsayilir. Yorumu bu duruma gore kur; "belirsiz" olani kesin gibi yazma.',
        'YORUM DILI: Uretilen metinlerde Q1, Q2, Q3, Q4, Q5, Q6 veya "Q4 listesi" '
        'gibi ic kisaltmalar kullanma; uzun adlari kullan: "testte fiziksel olarak '
        'ne yapildigi", "olculen blok veya ag", "testin amaci ve ozeti", "kontrol '
        'edilecek malzemeler listesi", "ariza kontrol sirasi", "onceki ve sonraki '
        'testlerin etkisi". uid degerinden, ic occurrence anahtarindan (step_id__hash) '
        've ic surec adlarindan soz etme.',
    ]
    info = card_info.prompt(cc.get('card'), [card_info.key_of(cc)])
    if info:
        parts.append(info)
    if no_net(cc):
        parts.append('OLCULEN HAT ADDAN BULUNAMADI (zorunlu, kural 3h): Bu, analizin yapilamayacagi anlamina gelmez. '
                     'Muhendis gibi akil yurut: teste ozel bilgi, net_search, test adi, ust basliklar, onceki ayar adimlari, sekans, cihaz ve kanal, limit, komsu '
                     'testler, malzeme gorevleri ve find_net. En iyi dayanagi olan hatti measured_net alanina varsayiminla '
                     'yaz ve tam analizi yap. info_missing son caredir: yalniz hicbir dayanak yoksa.')
    if cc.get('part_search'):
        parts.append('SEMATIK ANALIZDE OLMAYAN MALZEME (zorunlu, kural 3i): %s. Ne olabilecegini cikar, assumed_parts '
                     'alanina yaz ve analizi yap.' % ', '.join(cc['part_search']['bulunmayan']))
    if cc.get('limit_search'):
        parts.append('LIMIT TESTIN KENDI ADIMINDA YOK (zorunlu, kural 3j): limit_search adaylarina ve onceki_adimlar listesine bak, gerekirse '
                     'flow_around ve find_steps ile test programini tara; limiti bulup facts.value_text ve facts.limit_source alanlarina yaz.')
    if cc.get('led_expected_off'):
        parts.append('TEST-SPESIFIK NOT (zorunlu): ' + cc.get('test_note'))
    card, context = _split_context(budget.prompt_card(cc, limit))
    parts += ['CONDITION_CARD (%s):' % budget.NOTATION, budget.dumps(card)] + ([context] if context else [])
    if previous:
        parts.append('ONCEKI ANALIZ:')
        parts.append(json.dumps(previous, ensure_ascii=False))
    if feedback:
        parts.append('DUZELTME TALIMATI (zorunlu):')
        parts.append(feedback)
    return '\n'.join(parts)


_TERM_RULES = [
    (re.compile(r'\bkısa\s+dalı\b', re.I), 'kısa devre dalı'),
    (re.compile(r'\bkısa\s+dal\b', re.I), 'kısa devre dalı'),
    (re.compile(r'\bkısa\s+kol\b', re.I), 'kısa devre yolu'),
    (re.compile(r'\baçık\s+yol\b', re.I), 'açık devre'),
    (re.compile(r'\bshort\s+branch\b', re.I), 'kısa devre dalı'),
]


def _term_fix(s):
    if not isinstance(s, str):
        return s
    for pat, rep in _TERM_RULES:
        s = pat.sub(rep, s)
    return s


def normalize_analysis(a, card=None):
    """Turkce teknik terim + operator dili normalizasyonu (uydurma metin uretmez)."""
    if not isinstance(a, dict):
        return a
    op = _op_for(card)
    for k in ('q1', 'q2', 'q3', 'q6', 'q6_prev', 'q6_next'):
        if isinstance(a.get(k), str):
            a[k] = op(_term_fix(a[k]))
    if isinstance(a.get('q5'), list):
        a['q5'] = [op(_term_fix(x)) for x in a['q5']]
    if isinstance(a.get('q4'), list):
        for r in a['q4']:
            if isinstance(r, dict):
                for k in ('reason', 'pin', 'role', 'note'):
                    if isinstance(r.get(k), str):
                        r[k] = op(_term_fix(r[k]))
            elif isinstance(r, str):
                pass
        a['q4'] = [op(x) if isinstance(x, str) else x for x in a['q4']]
    for k in ('open_questions', 'flags'):
        if isinstance(a.get(k), list):
            a[k] = [op(x) if isinstance(x, str) else x for x in a[k]]
    if isinstance(a.get('conditional'), list):
        for c in a['conditional']:
            if isinstance(c, dict) and isinstance(c.get('then'), str):
                c['then'] = op(c['then'])
    if isinstance(a.get('claims'), list):
        for c in a['claims']:
            if isinstance(c, dict) and isinstance(c.get('text'), str):
                c['text'] = op(c['text'])
    f = a.get('facts')
    if isinstance(f, dict):
        for k in ('source', 'value_text', 'measurement'):
            if isinstance(f.get(k), str):
                f[k] = op(_term_fix(f[k]))
        if isinstance(f.get('probe_points'), list):
            f['probe_points'] = [op(x) if isinstance(x, str) else x
                                 for x in f['probe_points']]
    if not a.get('q6') and (a.get('q6_prev') or a.get('q6_next')):
        a['q6'] = ' '.join(x for x in (a.get('q6_prev'), a.get('q6_next')) if x).strip()
    return a


CARD_CONTEXT_TOKENS = 2000
SYNTHESIS_TOKENS = 64000


def _out(cfg):
    return int((cfg or {}).get('output_tokens', 100000))


def _card_limit(cfg, system, extra=0):
    """Girdi siniri aciksa kanit paketine kalan pay (beste ikisi arac sonuclarina ayrilir)."""
    total = int((cfg or {}).get('input_tokens') or 0)
    if not total:
        return None
    return max(6000, int(total * 0.6) - budget.tokens(system) - extra)


def _clip(text, n):
    t = re.sub(r'\n{2,}', '\n', str(text or '')).strip()
    return t if len(t) <= n else t[:n].rsplit(' ', 1)[0] + ' …'


def card_context(card, cfg):
    """On analizcinin kisa kart ozeti. Tum testlerde ayni metin: sistem promptunun
    sonunda durur ki sunucunun onek onbellegi calissin. ANALYST_CARD_CONTEXT_TOKENS=0 kapatir."""
    limit = int((cfg or {}).get('card_context', CARD_CONTEXT_TOKENS) * budget.CHARS_PER_TOKEN)
    if limit <= 0:
        return ''
    syn = load_synthesis(card) or {}
    parts = [('Çalışma mantığı', 'working_logic_md'), ('Güç', 'power_md'),
             ('Test akışı', 'test_flow_md'), ('Sinyal zinciri', 'signal_md')]
    # kisa bolumlerin kullanmadigi pay uzun bolumlere kalir
    sizes = sorted(len(str(syn.get(k))) for _t, k in parts if syn.get(k))
    share, left = limit, limit
    for i, n in enumerate(sizes):
        share = left // (len(sizes) - i)
        if n > share:
            break
        left -= n
        share = limit
    body = '\n'.join('%s: %s' % (t, _clip(syn.get(k), share)) for t, k in parts if syn.get(k))
    if not body:
        return ''
    return ('\n\n## Kart özeti (yalnız bağlam)\n\nBu özet kanıt değildir; condition_card veya '
            'araç sonucuyla çelişirse onları esas al ve özetten limit/ref/net aktarma.\n' + body)


def _draft_path(card, key):
    return os.path.join(WORK, str(card), '%s_taslak.json' % key)


def _partial_path(card, key):
    """Yeniden baslatilan testin yarim turu: bitmis eski sonucun yerine yazilmaz, burada bekler."""
    return os.path.join(WORK, str(card), '%s_yarim.json' % key)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def drop_draft(card, key):
    _remove(_draft_path(card, key))
    _remove(_partial_path(card, key))


def analyst(card, test, occurrence, cfg, feedback=None, previous=None, thinking=False):
    """Biten metin, verifier'dan once taslak olarak saklanir (_save_result siler). Verifier hata alir veya kosu
    durursa ayni istek modele yeniden sorulmaz."""
    cc = evidence.condition_card(card, test, occurrence)
    if cc.get('error'):
        return {'error': cc['error']}, cc, []
    system, user = _analyst_prompt(card, cc, cfg, feedback, previous)
    path = _draft_path(card, live.current_key() or occurrence or test)
    sig = hashlib.sha256(json.dumps([system, user, bool(thinking), (cfg or {}).get('model')],
                                    ensure_ascii=False).encode('utf-8')).hexdigest()
    try:
        with open(path, encoding='utf-8') as f:
            draft = json.load(f)
        if draft['sig'] == sig:
            live.note('draft')
            return draft['analysis'], cc, draft['ledger']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with live.task('analist', thinking=thinking):
        analysis, ledger = _analyst(card, test, cc, cfg, system, user, thinking)
    if not analysis.get('error'):
        _write_json(path, {'sig': sig, 'analysis': analysis, 'ledger': ledger})
    return analysis, cc, ledger


def replace(tmp, path):
    """Windows, arayuz dosyayi o anda okuyorsa degistirmeye izin vermez: kisa sure yeniden denenir."""
    for _ in range(40):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            time.sleep(.05)
    os.replace(tmp, path)


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    replace(tmp, path)


def _analyst_prompt(card, cc, cfg, feedback, previous):
    system = system_prompt('analyst_system.md') + card_context(card, cfg)
    limit = _card_limit(cfg, system, budget.tokens([previous or '', feedback or '']) +
                        budget.tokens(card_info.prompt(card, [card_info.key_of(cc)])))
    return system, _user_analyst(cc, feedback, previous, limit)


def _analyst(card, test, cc, cfg, system, user, thinking):
    defs, impls, ledger = _tools(card)
    logp = os.path.join(WORK, str(card), '%s.jsonl' % test)
    room = runner.Room(_out(cfg))
    content = runner.run_tool_loop(
        cfg, system, user,
        defs, impls, max_rounds=8, log_path=logp, max_tokens=room,
        thinking=thinking)
    analysis = runner.extract_json(content)
    if analysis is None:
        # tek retry: yalniz JSON
        content2 = runner.run_tool_loop(
            cfg, system,
            user + '\nYALNIZ JSON dondur; aciklama yazma. Onceki cevabin gecerli JSON degildi (%s); '
            'parantez ve tirnaklari kontrol et.' % runner.json_error(content),
            defs, impls, max_rounds=3, log_path=logp, max_tokens=room,
            thinking=thinking)
        analysis = runner.extract_json(content2)
    if analysis is None:
        analysis = {'error': room.why or 'JSON alinamadi', 'raw': (content or '')[:2000]}
    if not isinstance(analysis, dict):
        analysis = {'error': 'JSON obje degil', 'raw': str(analysis)[:2000]}
    analysis = normalize_analysis(analysis, card)
    analysis['_meta'] = {'card': str(card), 'test': str(test),
                         'occurrence': cc.get('occurrence'), 'at': time.strftime('%Y-%m-%d %H:%M:%S'),
                         # ekran, sonucun eski modelle veya eski bilgiyle yazildigini buradan anlar
                         'model': (cfg or {}).get('model'),
                         'test_info': card_info.mark(card_info.text(card, card_info.key_of(cc)))}
    return analysis, ledger


def _told(cc):
    """Muhendisin kart ve bu test icin yazdiklarinda gecen adlar."""
    return card_info.facts(cc['card'], card_info.key_of(cc))


def _joined(cc, nets):
    """Muhendisin bilgisi olculen agin baglantisina deginiyorsa o bilgideki butun aglar."""
    told = _told(cc)['nets']
    return told if told & set(nets) else set()


_PIN_RE = re.compile(r'\b([A-Z]{1,4}\d+)(?:\.(\w+))?\b|\b[Pp]in\s+(\w+)')
# Ayni agdaki malzemelerden birini tek tek olcerek secen adim.
_PICKS = re.compile(r'(?:dusuk|farkli)(?: \w+)? (?:veren|gosteren|okunan|cikan) \w+|tek tek|ayri ayri'
                    r'|her birin|hangisi|en dusuk (?:okuma|deger)')
_PICKS_OK = re.compile(r'ayrilamaz|ayirt edilemez|tek dugum|ayni (?:dugum|ag|net|hat)|mili.?ohm|dort (?:uclu|telli)')
_DIFFERS = re.compile(r'farkli|\bdegil\b|iki (?:deger|okuma) ayni|yalniz(?:ca)?\b(?=.*\bpin\b)')
# Ayni dugum oldugunu soyleyen veya hat/lehim kopuklugu arayan adim gecerlidir.
_SAME_NODE_OK = re.compile(r'ayrilamaz|ayirt edilemez|ayni (?:dugum|ag|net|hat)|kopuk|acik devre'
                           r'|lehim(?! pad)|sureklilik|iletim|temas|prob|mili.?ohm|dort (?:uclu|telli)')


def same_node_issues(card, steps, told=()):
    """Ayni aga bagli iki malzeme pininde farkli okuma bekleyen ariza adimlari.

    told: muhendisin baglantisini anlattigi aglar (or. kesik yol); bunlarda aranmaz."""
    comp = evidence.card_obj(card).comp if card else {}
    out = []
    for step in steps if isinstance(steps, list) else []:
        step = str(step)
        flat = evidence._ascii_up(step).lower()
        picks = 'olc' in flat and not _PICKS_OK.search(flat)
        if _SAME_NODE_OK.search(flat) and not picks:
            continue
        parts = re.split(r'(?<=[.;])\s+', step)
        for i, part in enumerate(parts):
            low = evidence._ascii_up(part).lower()
            if not ((_DIFFERS.search(low) and not _SAME_NODE_OK.search(flat))
                    or (_PICKS.search(low) and picks)):
                continue
            nets, refs, pinned = {}, [], False
            for m in _PIN_RE.finditer(' '.join(parts[max(0, i - 1):i + 1])):
                if m.group(1):       # "C1, C2 ve C3 icin pin 1": pin butun listeye aittir
                    refs, pinned = ([] if pinned or m.group(2) else refs) + [m.group(1)], False
                pin = m.group(2) or m.group(3)
                pinned = pinned or bool(pin)
                for ref in refs if pin else []:
                    net = ((comp.get(ref) or {}).get('pins') or {}).get(pin)
                    if net and not evidence._is_ground_net(net) and net not in told:
                        nets.setdefault(net, {})[ref] = pin
            hit = next(((n, r) for n, r in nets.items() if len(r) > 1), None)
            if hit:
                names = ' ve '.join('%s pin %s' % x for x in sorted(hit[1].items()))
                out.append({'severity': 'major', 'area': 'topology',
                            'message': 'ariza kontrol adimi, ayni %s agindaki %s icin farkli okuma '
                                       'bekliyor: "%s"' % (hit[0], names, part[:160]),
                            'correction': 'Bu pinler tek dugumdur; farkli okumaya gore malzeme secme. '
                                          'Ayrimi ayri aglar uzerinden kur ya da bu olcumle '
                                          'ayrilamayacagini yaz.'})
                break
    return out


def probe_issues(cc, analysis):
    """Gecme karari olculen agdan degil, seri elemanin obur ucundan mi veriliyor?"""
    card = cc['card']
    own = [n for n in cc.get('nets') or [] if not evidence._is_ground_net(n)]
    pins = evidence.card_obj(card).comp
    seen = {}
    for point in (analysis.get('facts') or {}).get('probe_points') or []:
        ref, _, pin = str(point).partition('.')
        net = ((pins.get(ref) or {}).get('pins') or {}).get(pin)
        if net and not evidence._is_ground_net(net):
            seen[point] = net
    same = set(own) | _joined(cc, own)
    for net in own:                         # bobin, ferrit ve sigortanin iki ucu DC'de ayni okutur
        other = [evidence._series(c, net) for c in pins.values() if net in (c.get('pins') or {}).values()]
        same |= {s[0] for s in other if s and s[1] == 'dc_kisa'}
    if not own or not seen or set(seen.values()) & same:
        return []
    return [{'severity': 'major', 'area': 'topology',
             'message': 'ana olcum olculen agda degil: %s' % ', '.join('%s (%s)' % x for x in seen.items()),
             'correction': 'Gecme kararini %s aginin kendi pininden aldir; araya diyot, direnc veya '
                           'anahtar giren nokta ayni degeri okutmaz.' % ', '.join(own)}]


def letter_issues(analysis):
    """Turkce harf hic kullanilmadan yazilmis uzun metinler."""
    bad = []
    for key, name in (('q1', 'testte fiziksel olarak ne yapildigi'), ('q2', 'olculen blok veya ag'),
                      ('q3', 'testin amaci ve ozeti'), ('q5', 'ariza kontrol sirasi'),
                      ('q6_prev', 'onceki testlerin etkisi'), ('q6_next', 'sonraki testlerin etkisi')):
        value = analysis.get(key)
        text = ' '.join(map(str, value)) if isinstance(value, list) else str(value or '')
        if sum(c.isalpha() for c in text) >= 100 and not re.search('[çğıöşüÇĞİÖŞÜ]', text):
            bad.append(name)
    return [{'severity': 'major', 'area': 'style',
             'message': 'Turkce harf kullanilmamis: ' + ', '.join(bad),
             'correction': 'Icerigi degistirmeden metinleri ç, ğ, ı, ö, ş, ü harfleriyle yeniden yaz.'}] if bad else []


def path_issues(cc, q4refs):
    """Akimin gectigi zincirden kontrol edilecek malzemelere alinmayanlari bildirir."""
    told = _told(cc)['refs']      # muhendisin degistirdigi malzeme aranmaz
    need = [r for r in (cc.get('load_path') or {}).get('zincir') or [] if r not in told]
    missing = [r for r in need if r not in q4refs]
    if not missing:
        return []
    return [{'severity': 'major', 'area': 'topology',
             'message': 'akim yolundaki %s kontrol edilecek malzemelerde yok' % ', '.join(missing),
             'correction': 'Akim sirayla %s uzerinden akar; eksik olanlari gerekceleriyle ekle.'
                           % ', '.join(need)}]


def _foreign_context(cc, analysis, q4refs):
    """Baglamdan gelen bilgi testin kendi kaniti yerine gecmis mi?"""
    issues, card = [], cc['card']
    own = list(cc.get('nets') or [])
    text = (' %s %s ' % (analysis.get('q2') or '', (analysis.get('facts') or {}).get('source') or '')).upper()

    def named(net):
        bare = net.strip('/').upper()
        return bool(bare) and any(evidence._net_re(a).search(text) for a in evidence._net_aliases(bare))
    if own and not any(named(n) for n in own):
        flow, other = cc.get('flow') or {}, list(cc.get('context_nets') or [])
        for r in (flow.get('numbered_before') or []) + (flow.get('numbered_after') or []):
            other += evidence.infer_nets(card, {'order': r.get('order'), 'description': r.get('description')}, '')
        allowed = set(own) | evidence.related_nets(card, own) | _joined(cc, own)
        wrong = [n for n in dict.fromkeys(other) if n not in allowed and named(n)]
        if wrong:
            issues.append({'severity': 'major', 'area': 'q2',
                           'message': 'olculen ag yerine komsu testin agi yazilmis: %s' % ', '.join(wrong[:3]),
                           'correction': 'Bu testin olculen agini yaz: %s.' % ', '.join(own)})
    station = set()
    for d in (cc.get('device_state') or {}).get('cihazlar') or []:
        station |= {str(d.get('cihaz')).split(' ')[0]} | set(d.get('bagladigi') or [])
    for ref in sorted(q4refs & station - set(cc.get('facts_key_refs') or [])):
        issues.append({'severity': 'major', 'area': 'q4',
                       'message': 'test duzenegi cihazi kart malzemesi gibi yazilmis: %s' % ref,
                       'correction': '%s satirini kaldir; duzenek cihazini ariza kontrol sirasinda an.' % ref})
    return issues


def deterministic_issues(cc, analysis):
    issues, found, guessed = [], with_net(cc, analysis), assumed_parts(cc, analysis)
    if no_net(cc) and found is cc and not any(p['ok'] for p in guessed) and not analysis.get('error'):
        issues.append({'severity': 'major', 'area': 'q2', 'locked': True,
                       'message': 'olculen hat yazilmamis veya yazilan hat kartta yok',
                       'correction': 'En iyi dayanagi olan hattin karttaki adini measured_net.net alanina, dayanagini assumption '
                                     'alanina yaz. Hicbir dayanak yoksa analiz yazma, info_missing alanini doldur.'})
    for p in guessed:
        if not p['ok']:
            issues.append({'severity': 'major', 'area': 'q4', 'locked': True,
                           'message': '%s yerine yazilan malzeme kartta yok: %s' % (p['name'], p['means']),
                           'correction': 'assumed_parts.means alanina karttaki malzemenin numarasini yaz.'})
    cc = found
    if analysis.get('error'):
        issues.append({'severity': 'critical', 'area': 'analysis',
                       'message': analysis['error'], 'correction': 'Gecerli JSON analiz dondur.'})
        return issues
    facts = cc.get('facts') or {}
    exp = facts.get('limit_text') or ''
    af = analysis.get('facts') or {}
    val = af.get('value_text') or ''
    unit = af.get('unit') or ''
    # limit / birim
    if exp:
        if not val:
            issues.append({'severity': 'critical', 'area': 'limit',
                           'message': 'facts.value_text bos; beklenen %s' % exp,
                           'correction': 'facts.value_text ve unit alanlarini kanittan doldur.'})
        else:
            en, an = _floats(exp), _floats(val)
            if en and not all(any(limits.same_number(e, a) for a in an) for e in en):
                issues.append({'severity': 'critical', 'area': 'limit',
                               'message': 'limit degeri uyusmuyor: beklenen %s, yazilan %s' % (exp, val),
                               'correction': 'Limit degerini condition_card.facts.limit_text ile aynen kullan.'})
        if facts.get('unit') and unit and limits.normalize_unit(unit) != facts.get('unit'):
            issues.append({'severity': 'critical', 'area': 'unit',
                           'message': 'birim uyusmuyor: beklenen %s, yazilan %s' % (facts.get('unit'), unit),
                           'correction': 'Birimi condition_card.facts.unit ile aynen kullan.'})
        if facts.get('unit') and not unit and _norm(facts.get('unit')) not in _norm(val):
            issues.append({'severity': 'major', 'area': 'unit',
                           'message': 'birim yazilmamis; beklenen %s' % facts.get('unit'),
                           'correction': 'Birimi belirt.'})
    if af.get('mode') and cc.get('mode') and af.get('mode') != cc.get('mode'):
        _pair = {str(af.get('mode')), str(cc.get('mode'))}
        if _pair not in ({'other', 'none'},):
            issues.append({'severity': 'major', 'area': 'mode',
                           'message': 'mod uyusmuyor: beklenen %s, yazilan %s' % (cc.get('mode'), af.get('mode')),
                           'correction': 'facts.mode alanini condition_card.mode ile aynen kullan.'})
    # butunluk: olculebilir bir testte zorunlu bolumler bos olamaz.
    container = bool((cc.get('occurrence') or {}).get('is_container'))
    need = [('q1', 'testte fiziksel olarak ne yapildigi'), ('q3', 'testin amaci ve ozeti')]
    if not container and (cc.get('nets') or exp or cc.get('net_search')):
        need += [('q2', 'olculen blok veya ag'), ('q5', 'ariza kontrol sirasi')]
        if cc.get('nets') or (cc.get('net_search') or {}).get('malzemeler') or any(p['ok'] for p in guessed):
            need.append(('q4', 'kontrol edilecek malzemeler listesi'))
    for k, name in need:
        if not analysis.get(k):
            issues.append({'severity': 'major', 'area': k, 'locked': True,
                           'message': 'zorunlu bolum bos: %s' % name,
                           'correction': '%s bolumunu kanita dayanarak yaz.' % name})
    # muhendisin yazdigi malzeme ve baglanti, sematige dayanan kurallarda hata sayilmaz
    told = _told(cc)
    known = set(cc.get('card_known_refs') or [])
    for r in (analysis.get('q4') or []):
        ref = str(r.get('ref') or '') if isinstance(r, dict) else ''
        if known and ref and not ref.startswith('/') and ref not in known and \
                ref.upper() not in told['named']:
            issues.append({'severity': 'critical', 'area': 'q4', 'locked': True,
                           'message': 'malzeme kartta yok: %s' % ref,
                           'correction': '%s satirini kaldir; yalniz karttaki malzemeleri yaz.' % ref})
    # yasaklar: oneriler Q5'te yasar; negasyon-farkinda, yalniz Q5 taranir.
    blob = ' '.join([str(analysis.get(k) or '') for k in ('q1', 'q2', 'q3', 'q6')] +
                    [str(x) for x in (analysis.get('q5') or [])])
    q5join = ' '.join(str(x) for x in (analysis.get('q5') or []))
    for f in evidence.forbidden_hits(q5join, cc.get('forbidden') or []):
        issues.append({'severity': 'critical', 'area': 'relevance',
                       'message': 'yasak kontrol gecmis: %s' % f,
                       'correction': 'Bu test moduna uygun olmayan bu kontrolu kaldir.'})
    # Q5 disi malzeme: yalniz kanit-erisimli ref'ler serbest.
    q4refs = set()
    for r in (analysis.get('q4') or []):
        if isinstance(r, dict) and r.get('ref'):
            q4refs.add(str(r['ref']))
    # test noktasi olcumu: olculen dugum test_points[].net olmali; Q4 bu zincirle kesismeli.
    tps = cc.get('test_points') or []
    if tps:
        tp_nets = [t.get('net') for t in tps if t.get('net')]
        mblob = ' '.join([
            str(analysis.get('q2') or ''),
            str((analysis.get('facts') or {}).get('source') or ''),
            ' '.join(str(x) for x in ((analysis.get('facts') or {}).get('probe_points') or [])),
        ])
        joined = _joined(cc, tp_nets)
        if tp_nets and not any(n in mblob for n in set(tp_nets) | joined):
            issues.append({'severity': 'major', 'area': 'q2',
                           'message': 'olculen test noktasi neti analizde yok: %s' % ', '.join(tp_nets),
                           'correction': 'Q2 ve facts.source icinde olculen dugumu test_points[].net '
                                         'olarak aynen yaz: %s.' % ', '.join(tp_nets)})
        cobj = evidence.card_obj(cc['card'])
        scope = set(told['refs']) if joined else set()
        for net in set(tp_nets) | joined:
            for ref, _pin in (cobj.nets.get(net) or []):
                scope.add(str(ref))
            for ref, _pin in (cobj.nets.get(net) or []):
                for n2 in ((cobj.comp.get(ref) or {}).get('pins') or {}).values():
                    if not n2:
                        continue
                    for r2, _p2 in (cobj.nets.get(n2) or [])[:80]:
                        scope.add(str(r2))
        if q4refs and scope and not (q4refs & scope):
            issues.append({'severity': 'major', 'area': 'q4',
                           'message': 'Q4 olculen test noktasi zinciriyle kesismiyor: %s' % ', '.join(tp_nets),
                           'correction': 'Q4e olculen dugumun kendisini, seri/pull-up elemanini ve '
                                         'ust-kaynak aktif elemanini ekle.'})
    # Q4 alan tipi: ref alanina net adi yazilamaz; ayni ref/pin tekrarlanmaz.
    seen_q4 = set()
    for row in (analysis.get('q4') or []):
        if not isinstance(row, dict):
            continue
        ref = str(row.get('ref') or '')
        pin = str(row.get('pin') or '')
        if ref.startswith('/'):
            issues.append({'severity': 'major', 'area': 'q4',
                           'message': 'Q4 ref alaninda net adi var: %s' % ref,
                           'correction': 'Q4 ref alanina malzeme refi yaz; net adini reason icinde an.'})
        key = (ref, pin)
        if key in seen_q4:
            issues.append({'severity': 'minor', 'area': 'q4',
                           'message': 'Q4 satiri tekrar ediyor: %s %s' % (ref, pin),
                           'correction': 'Ayni ref/pin satirini tekrarlama.'})
        seen_q4.add(key)
    issues += _foreign_context(cc, analysis, q4refs)
    # kanal testi: Q4'e yalniz testin kanalinin elemanlari girer.
    comps = evidence.card_obj(cc['card']).comp or {}
    chan = _test_channel(cc)
    if chan:
        for ref in sorted(q4refs - told['refs']):
            letters = _chan_letters(comps.get(ref))
            letters.discard(chan)
            if letters:
                issues.append({
                    'severity': 'major', 'area': 'q4',
                    'message': 'test KANAL_%s iken Q4te %s kanalina ait ref var: %s'
                               % (chan, ','.join(sorted(letters)), ref),
                    'correction': 'Q4te yalniz KANAL_%s elemanlarini kullan; %s baska '
                                  'kanala aittir.' % (chan, ref)})
                break
    # direnc topolojisi: pull-up/pull-down seri eleman gibi anlatilamaz.
    for row in (analysis.get('q4') or []):
        if not isinstance(row, dict):
            continue
        ref = str(row.get('ref') or '')
        comp = comps.get(ref) or {}
        if ref in told['refs'] or str(comp.get('type') or '').lower() != 'resistor':
            continue
        role = _norm(comp.get('role') or '')
        reason = _norm(row.get('reason') or '')
        if any(k in role for k in ('pull-up', 'pull up', 'pullup',
                                   'pull-down', 'pull down', 'pulldown')):
            m = re.search(r'seri\s+(?:diren[cç]|eleman)', reason)
            if m:
                tail = reason[m.start():m.start() + 80]
                if 'değil' not in tail and 'degil' not in tail:
                    issues.append({
                        'severity': 'major', 'area': 'q5',
                        'message': '%s role bilgisine gore pull-up/pull-down; analizde '
                                   'seri eleman olarak anlatilmis' % ref,
                        'correction': '%s kanit role bilgisine gore pull-up/pull-down; '
                                      'bunu seri direnc gibi anlatma.' % ref})
    # isimdas entegreler (ray adini tasiyan IC'ler) Q4'te olmali (voltage/hv).
    if cc.get('mode') in ('voltage', 'hv'):
        missing = [r for r in (cc.get('namesake_refs') or []) if r not in q4refs | told['refs']]
        for ref in missing:
            issues.append({'severity': 'major', 'area': 'q4',
                           'message': 'olculen rayin isimdas entegresi Q4te yok: %s' % ref,
                           'correction': 'Olculen rayi besleyen/tasiyan tum isimdas IC '
                                         've regülatörleri Q4e ekle: %s.' % ', '.join(missing)})
            break
    nets = set(cc.get('nets') or [])
    related = evidence.related_nets(cc['card'], nets) if nets else set()
    reach = set()
    for net in (nets | related):
        for row in evidence.net_context(cc['card'], net, limit=90)['members']:
            reach.add(str(row.get('ref')))
    allowed = q4refs | set(cc.get('facts_key_refs') or []) | reach
    # bir hop komsuluk: Q4/ana ref'lerle ayni neti paylasan ref'ler de kanit kapsaminda.
    card_comps = evidence.card_obj(cc['card']).comp or {}
    netmap = {}
    for net, members in (evidence.card_obj(cc['card']).nets or {}).items():
        for ref, _pin in members:
            netmap.setdefault(str(ref), set()).add(net)
    seeds = q4refs | set(cc.get('facts_key_refs') or [])
    # onceki test adlarinda gecen ref'ler (or. '30070 (LA01 ...)') baglam referansidir.
    prior_desc_refs = set()
    for p in (cc.get('prior_tests') or []):
        prior_desc_refs |= _refs(p.get('description') or '')
    allowed |= prior_desc_refs
    for ref in seeds:
        for net in netmap.get(ref, ()):
            for row in evidence.net_context(cc['card'], net, limit=90)['members']:
                allowed.add(str(row.get('ref')))
    # Q5 ref uydurma denetimi verifier'a birakildi (card_known_refs gorur); burada
    # deterministik ref kontrolu yok, boylece PS1/DIO1 gibi enstruman/bank adlari
    # ve kartta olan TP/parcalar yanlis pozitif uretmez.
    q5text = ' '.join(str(x) for x in (analysis.get('q5') or []))
    _ = q4refs  # scope bilgisi (verifier icin condition_card'da mevcut)
    # ezber
    if 'oncelik: en ucuz' in _norm(q5text) or 'öncelik: en ucuz' in (q5text or '').lower():
        issues.append({'severity': 'major', 'area': 'style',
                       'message': 'ezber "Oncelik: en ucuz..." cumlesi',
                       'correction': 'Test-spesifik, gerekceli bir oncelik sirasi yaz.'})
    issues += same_node_issues(cc.get('card'), analysis.get('q5'), told['nets'])
    issues += path_issues(cc, q4refs)
    issues += letter_issues(analysis)
    issues += probe_issues(cc, analysis)
    return issues


def _user_verifier(cc, analysis, ledger=None, det=None, limit=None):
    head = card_info.prompt(cc.get('card'), [card_info.key_of(cc)])
    card, context = _split_context(budget.prompt_card(cc, limit))
    parts = [head + 'Asagidaki kanit ve analizi denetle. Gerekirse tool kullan; '
             'sonunda yalniz JSON verdict dondur.\n'
             'BAGLAM KURALI: Onceki testlerin ne yaptigini context_pack '
             '(prior_tests, sequence_prior, preconditions, setup_cleanup, '
             'state_actions before/after) ve flow alanlarindan dogrula; yalniz test '
             'adi veya step_id yetmez. Ayni step_id farkli sequence/description '
             'baglaminda ayri test olabilir (occurrence.all). LED/yazilim/configure '
             'testlerinde durum adimlari (yazilim yukleme/silme, configure, LED) '
             'contextte yoksa veya analiz bunlari yok saymissa major issue yaz; '
             'analiz open_questions durum notu tasimiyorsa bunu da issue yap. '
             'device_state, olcumden hemen onceki son bilinen cihaz/role/yazilim durumudur; '
             'analiz bununla celisiyorsa major issue yaz. '
             'Uretilen issue/correction metinlerinde Q1-Q6 veya "Q4 listesi" gibi ic '
             'kisaltmalar kullanma; uzun adlari kullan. uid ve ic occurrence '
             'anahtarindan soz etme.\n'
             'CONDITION_CARD (%s):\n' % budget.NOTATION +
             budget.dumps(card) + ('\n' + context if context else '') +
             '\nANALYSIS:\n' + json.dumps(analysis, ensure_ascii=False)]
    if ledger:
        parts.append('\nTOOL_EVIDENCE (analistin gercek tool cagrilari; kanit say):')
        parts.append(budget.dumps(budget.ledger(ledger, budget.LEDGER_TOKENS if limit else None)))
    basis = evidence.cited_steps(cc['card'], cited(cc, analysis), cc.get('occurrence')) if cc.get('card') else []
    if basis:
        parts.append('\nDAYANAK_ADIMLARI (analistin limit, hat veya malzeme icin adini yazdigi TestStand adimlari; kanit say):')
        parts.append(json.dumps(basis, ensure_ascii=False, default=str))
    if det:
        parts.append('\nDETERMINISTIK BULGULAR (analist metnine karsi otomatik kontroller; '
                     'her birini analiz metni ve kanitla karsilastir; gercek ihlal mi '
                     'false positive mi karar ver ve det_reviews listesinde isaretle):')
        parts.append(json.dumps(det, ensure_ascii=False))
    return '\n'.join(parts)


def _severity_pass(issues):
    """pass yalniz kritik/major issue yoksa true."""
    for i in issues or []:
        if str(i.get('severity') or '').lower() in ('critical', 'major'):
            return False
    return True


MINOR = ('minor', 'minör', 'low', 'info', 'düşük', 'küçük')


def _verifier_issues(rows):
    """Verifier bulgulari tek bicimde. Siddeti yazilmayan veya taninmayan bulgu major sayilir."""
    out = []
    for i in rows:
        if not i:
            continue
        i = dict(i) if isinstance(i, dict) else {'area': 'style', 'message': str(i), 'correction': ''}
        sev = str(i.get('severity') or '').strip().lower().replace('\u0307', '')
        i['severity'] = 'critical' if sev in ('critical', 'kritik') else 'minor' if sev in MINOR else 'major'
        i['message'] = i.get('message') or i.get('issue') or ''
        out.append(i)
    return out


def _verdict_problem(ver):
    """Verifier cevabi karar sayilamiyorsa nedeni, sayilabiliyorsa ''."""
    if not isinstance(ver, dict):
        return 'gecerli JSON verdict yok'
    if not isinstance(ver.get('issues'), list):
        return 'cevapta issues listesi yok'
    if str(ver.get('pass')).lower() == 'false' and not any(ver['issues']):
        return 'pass false ama issues bos'
    return ''


NO_INFO = 'Bilgi eksik olduğu için analiz yapılamadı'


def no_net(cc):
    """Kod olculen hatti bulamadi; analist arar (evidence.measured_nets)."""
    return ((cc or {}).get('net_search') or {}).get('durum') == 'bulunamadi'


def info_missing(cc, analysis):
    """Analist hatti veya malzemeyi cikaramadigini bildirdiyse {kind, reason, looked, needed}, degilse None.
    Hatti ve malzemesi belli testte bu cevap gecersizdir; dayanakli varsayim yazildiysa analiz var demektir."""
    m = (analysis or {}).get('info_missing')
    if not (no_net(cc) or (cc or {}).get('part_search')) or not isinstance(m, dict) or any(
            p['ok'] for p in assumed_parts(cc, analysis)) or not (m.get('reason') or m.get('needed')) or \
            ((analysis.get('measured_net') or {}) if isinstance(analysis.get('measured_net'), dict) else {}).get('net'):
        return None
    looked = m.get('looked')
    kind = 'malzeme' if not no_net(cc) or cc.get('part_search') and m.get('kind') == 'malzeme' else 'hat'
    return {'kind': kind, 'reason': str(m.get('reason') or '').strip(), 'needed': str(m.get('needed') or '').strip(),
            'looked': [str(x) for x in (looked if isinstance(looked, list) else [looked]) if x]}


def assumed_parts(cc, analysis):
    """Analistin, adi sematik analizde olmayan malzeme icin yaptigi varsayimlar: [{name, means, basis, ok}]."""
    rows, known = (analysis or {}).get('assumed_parts'), set((cc or {}).get('card_known_refs') or [])
    return [{'name': str(p.get('name') or '').strip(), 'means': str(p['means']).strip(), 'basis': str(p.get('basis') or '').strip(),
             'ok': str(p['means']).strip() in known} for p in (rows if isinstance(rows, list) else []) if isinstance(p, dict) and p.get('means')]


def questions(res):
    """Analizi yapilmis testte cevapsiz kalanlar: analistin acik sorulari ile kodun bildikleri. Test onayli kalir,
    yaninda kucuk soru isareti cikar. Kullanici onaylarsa isaret kalkar (flags), metin durur. Analiz yoksa bostur."""
    res = res or {}
    cc, a = res.get('condition_card') or {}, res.get('analysis') or {}
    if a.get('error') or (res.get('verifier') or {}).get('info_missing') or \
            (cc.get('occurrence') or {}).get('is_container'):
        return []
    rows = a.get('open_questions') or []
    out = [t for t in (str((x.get('text') or x.get('question') or '') if isinstance(x, dict) else x or '').strip()
                       for x in (rows if isinstance(rows, list) else [rows])) if t]
    said, guessed = ' '.join(out), {p['name']: p for p in assumed_parts(cc, a) if p['ok']}
    for ref in (cc.get('part_search') or {}).get('bulunmayan') or []:
        p = guessed.get(ref)
        if p:
            out.append('%s şematik analizde yok; %s olduğu varsayıldı%s' % (ref, p['means'], ': ' + p['basis'] if p['basis'] else '.'))
        elif not re.search(r'(?<!\w)%s(?!\w)' % ref, said):
            out.append('Test adında geçen %s şematik analizde yok.' % ref)
    if cc.get('limit_search') and not limit_of(res):
        out.append('Testin limiti test programında bulunamadı.')
    return out


def cited(cc, analysis):
    """Analistin bir varsayimi veya limiti dayandirdigi metinler; kanitta kesin olan testte bostur."""
    a = analysis if isinstance(analysis, dict) else {}
    f, m = a.get('facts'), a.get('measured_net')
    return ([f.get('limit_source')] if cc.get('limit_search') and isinstance(f, dict) else []) + (
        [m.get('assumption')] if no_net(cc) and isinstance(m, dict) else []) + [p['basis'] for p in assumed_parts(cc, a)]


def limit_basis(res):
    """Limit testin kendi adimindan gelmiyorsa hangi adimdan alindi? Blok ve son kontrol bunu hata saymasin."""
    cc, f = (res or {}).get('condition_card') or {}, ((res or {}).get('analysis') or {}).get('facts')
    if (cc.get('facts') or {}).get('limit_text') or not limit_of(res):
        return {}
    return {'limit_kaynagi': str(f.get('limit_source') or '').strip() or 'analist test programindan cikardi'}


def limit_of(res):
    """Testin limiti; kendi adiminda yoksa analistin test programindan cikardigi."""
    cc, f = (res or {}).get('condition_card') or {}, ((res or {}).get('analysis') or {}).get('facts') or {}
    own, found = (cc.get('facts') or {}).get('limit_text') or '', str(f.get('value_text') or '').strip() if isinstance(f, dict) else ''
    if own or not cc.get('limit_search') or not re.search(r'\d', found):
        return own
    unit = str(f.get('unit') or '').strip()
    return found if not unit or unit.lower() in found.lower() else '%s %s' % (found, unit)


def with_net(cc, analysis):
    """Analistin buldugu hat kartta varsa denetim o hatla yapilir."""
    m = (analysis or {}).get('measured_net')
    net = str(m.get('net') or '').strip() if isinstance(m, dict) else ''
    if not no_net(cc) or not net:
        return cc
    net = net if net in evidence.card_obj(cc['card']).nets else '/' + net.lstrip('/')
    return evidence.adopt_net(cc, net) if net in evidence.card_obj(cc['card']).nets else cc


def candidates(cc):
    """Eksik bilgi penceresinde gosterilen, dogrulanmamis hat ve malzeme adaylari."""
    return ((cc.get('net_search') or {}).get('adaylar') or []) + [
        {'net': r['ref'], 'kaynak': '%s icin aday, %s' % (r['aranan'], r['neden'])} for r in (cc.get('part_search') or {}).get('adaylar') or []]


def nets_of(res):
    """Ekran ve rapor icin olculen hatlar; analistin buldugu dahil."""
    cc = (res or {}).get('condition_card') or {}
    return with_net(cc, res.get('analysis')).get('nets') if cc.get('card') else cc.get('nets')


def _missing_verdict(m):
    """Hatti veya malzemesi anlasilamayan testte denetlenecek analiz yoktur: verifier cagrilmaz, tur acilmaz."""
    return {'pass': False, 'info_missing': m, 'corrections': [], 'det_reviews': [], 'issues': [{
        'severity': 'major', 'area': 'net', 'message': NO_INFO + (': ' + m['reason'] if m['reason'] else '.'),
        'correction': m['needed'] or 'Eksik bilgiyi teste özel bilgi olarak yazın.'}]}


def _confirm_det(det, ver):
    """Verifier'in det_reviews hakemligi: false positive isaretlenenleri ayirir.

    Eslestirme: mesaj metni (normalize) ortusmesi + alan uyumu. Eslesmeyen veya
    verdict'i false_positive olmayan bulgular TRUE POSITIVE kalir (guvenli taraf).
    """
    def _n(s):
        return re.sub(r'\s+', ' ', str(s or '')).strip().lower()

    reviews = (ver or {}).get('det_reviews') or []
    confirmed, fps = [], []
    for i in det or []:
        # Sayisal/yapisal olgular model karariyla elenemez.
        if i.get('locked') or i.get('area') in ('limit', 'unit', 'analysis'):
            confirmed.append(i)
            continue
        msg = _n(i.get('message'))
        area = str(i.get('area') or '').lower()
        fp = None
        for r in reviews:
            if not isinstance(r, dict):
                continue
            verdict = _n(r.get('verdict') or r.get('result'))
            if verdict not in ('false_positive', 'false positive', 'fp', 'false', 'yanlis'):
                continue
            rmsg = _n(r.get('message') or r.get('issue') or '')
            rarea = str(r.get('area') or '').lower()
            if rarea and area and rarea != area:
                continue
            same = bool(rmsg) and (
                rmsg == msg or
                (len(rmsg) >= 10 and rmsg in msg) or
                (len(msg) >= 10 and msg in rmsg) or
                (len(rmsg) >= 14 and len(msg) >= 14 and
                 (rmsg[:30] in msg or msg[:30] in rmsg)))
            if same:
                fp = r
                break
        if fp is not None:
            fps.append({'issue': i,
                        'verifier_reason': fp.get('reason') or fp.get('why') or ''})
        else:
            confirmed.append(i)
    return confirmed, fps


BLOCK_ASK = '''
BLOK KONTROLCUNUN ISTEGI (bilgi; analist metni bu bulgu icin degistirdi):
%s
- Bu degisikligi kanit paketiyle celismiyorsa geri aldirma ve yalniz metin degisti diye hata yazma.
- Kanitla celisiyorsa her zamanki gibi hata yaz ve dayanagini goster.
- Diger testlerin metnini gormuyorsun: testler arasi celiskinin giderilip giderilmedigine sen karar verme,
  bunun icin hata yazma. Ona blok kontrolcu yeniden bakar.
'''
BLOCK_KEEP = '''
BLOK KONTROLCUNUN ISTEGI (onceki turda verildi, hala gecerli; yukaridaki hatalari duzeltirken bunu geri alma.
Ikisi celisiyorsa kanita uy):
%s'''


def ai_verify(card, test, cc, analysis, cfg, ledger=None, thinking=False, det=None, asked=''):
    """Kullanici yalniz verifier'i yeniden baslatirsa ayni metin, ayni turda bastan denetlenir."""
    cc = with_net(cc, analysis)
    live.note('rules', issues=len(det or []),
              messages=[str(i.get('message'))[:160] for i in (det or [])[:3]])
    key, again = live.current_key(), False
    while True:
        try:
            with live.abortable(restarts.VERIFIER + key, key) if key else contextlib.nullcontext():
                return _verify_task(card, test, cc, analysis, cfg, ledger, thinking, det, asked, again)
        except live.Aborted:
            live.check()        # test bastan baslatildiysa buradan cikilir
            again = True


def _verify_task(card, test, cc, analysis, cfg, ledger, thinking, det, asked, again):
    with live.restarted(again), live.task('verifier', thinking=thinking, **({'again': True} if again else {})) as tk:
        ver = _ai_verify(card, test, cc, analysis, cfg, ledger, thinking, det, asked)
        bad = [i for i in ver.get('issues') or [] if isinstance(i, dict)
               and str(i.get('severity') or '').lower() in ('critical', 'major')]
        tk.result = {'ok': bool(ver.get('pass')), 'issues': len(bad),
                     'messages': [str(i.get('message'))[:160] for i in bad[:3]]}
        return ver


def _ai_verify(card, test, cc, analysis, cfg, ledger, thinking, det, asked=''):
    asked = BLOCK_ASK % asked if asked else ''
    logp = os.path.join(WORK, str(card), '%s_verify.jsonl' % test)
    defs, impls, _vledger = _tools(card)
    defs = [d for d in defs if (d.get('function') or {}).get('name') != 'submit_analysis']
    impls.pop('submit_analysis', None)
    limit = _card_limit(cfg, system_prompt('verifier_system.md'),
                        budget.tokens(analysis) + budget.tokens(asked) + budget.tokens(card_info.prompt(card, [card_info.key_of(cc)])) +
                        budget.tokens(budget.ledger(ledger, budget.LEDGER_TOKENS)))
    user = _user_verifier(cc, analysis, ledger, det=det, limit=limit) + asked
    room = runner.Room(_out(cfg))
    content = runner.run_tool_loop(cfg, system_prompt('verifier_system.md'),
                                   user, defs, impls,
                                   max_rounds=3, log_path=logp, max_tokens=room,
                                   thinking=thinking)
    ver = runner.extract_json(content)
    why = _verdict_problem(ver)
    if why:
        # Karar okunamazsa toolsuz son bir tur; thinking ayni sekilde korunur.
        content2 = runner.run_tool_loop(
            cfg, system_prompt('verifier_system.md'),
            user + '\nYALNIZ JSON verdict dondur; aciklama yazma.' + (
                runner.ask_again(why, 'issues') if isinstance(ver, dict) else ''),
            [], {}, max_rounds=1, log_path=logp, max_tokens=room,
            thinking=thinking)
        ver = runner.extract_json(content2)
        why = _verdict_problem(ver)
    if why:
        said = ver.get('corrections') if isinstance(ver, dict) else None
        return {'pass': False, 'issues': [{
                    'severity': 'major', 'area': 'style',
                    'message': 'verifier kullanilabilir verdict uretemedi: ' + (room.why or why),
                    'correction': 'Verifier tekrar calistirilmali; analiz denetlenmedi.'}],
                'corrections': ['Verifier gecerli JSON verdict donduremedi.'] + (
                    [str(c) for c in said if c] if isinstance(said, list) else []),
                'note': 'verifier JSON alinamadi'}
    ver['issues'] = _verifier_issues(ver['issues'])
    ver.setdefault('corrections', [])
    ver.setdefault('det_reviews', [])
    op = _op_for(card)
    # Operator metninde Q1..Q6/uid gibi ic kisaltmalar kalmasin (depolanan verdict dahil).
    for i in ver.get('issues') or []:
        if isinstance(i, dict):
            for k in ('message', 'correction'):
                if isinstance(i.get(k), str):
                    i[k] = op(i[k])
    ver['corrections'] = [op(c) if isinstance(c, str) else c
                          for c in (ver.get('corrections') or [])]
    # pass yalniz issue siddetinden hesaplanir (modelin celiskili pass beyani gecersiz).
    ver['model_pass'] = str(ver.get('pass')).lower() == 'true'
    ver['pass'] = _severity_pass(ver['issues'])
    return ver


def needs_repair(det, ver):
    """Yalniz kritik/major bulgu onarim turu baslatir; minor not olarak kalir."""
    return not _severity_pass(det) or not (ver or {}).get('pass')


def unfinished(det, ver):
    """Yeni bir tur ise yarar mi? Hatti bulunamayan test kullanicidan bilgi bekler, tur acilmaz."""
    return needs_repair(det, ver) and not (ver or {}).get('info_missing')


def user_text(res):
    """Metin kullanicinin mi? Elle duzenlenen veya onaylanan metni ajanlar degistirmez (manual.py)."""
    return bool((res or {}).get('edit') or (res or {}).get('approved'))


def accepted(res):
    """Denetimden gecti ya da kullanici itirazlari okuyup onayladi."""
    return bool(res.get('approved')) or not needs_repair(res.get('deterministic_issues'), res.get('verifier'))


def _repair_feedback(det, ver):
    lines = []
    for i in det or []:
        lines.append('[det:%s] %s (duzeltme: %s)' % (
            i.get('area'), i.get('message'), i.get('correction')))
    if ver and not ver.get('pass'):
        for i in (ver.get('issues') or []):
            sev = str(i.get('severity') or '').lower()
            if sev in ('critical', 'major'):
                lines.append('[%s:%s] %s (duzeltme: %s)' % (
                    sev, i.get('area'), i.get('message'), i.get('correction')))
        for c in (ver.get('corrections') or []):
            if c not in lines:
                lines.append('[ver] ' + str(c))
    return '\n'.join(lines)


def _read_result(card, key):
    try:
        with open(os.path.join(RESULTS, str(card), '%s.json' % key), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def saved_at(card, key):
    """Kaydin yazilma ani (dosya), yoksa None."""
    try:
        return os.stat(os.path.join(RESULTS, str(card), '%s.json' % key)).st_mtime_ns
    except OSError:
        return None


def _save_result(card, test, result, key=None, restart=0, forced=0):
    """restart: test yeniden baslatildi (baslama ani). Yarim turu, bitmis eski sonucun yerine yazilmaz.
    forced: "Bastan analiz et" (--force) ile yazildi (baslama ani). Iki an da kayitta kalir ki blok ve son
    kontrol yeni analizi gorsun (block_controller._result_sig, final_control._sig)."""
    rk = str(key or test)
    old = _read_result(card, rk) or {}
    if restart or old.get('restarted_at'):
        result['restarted_at'] = restart or old['restarted_at']
    if forced or old.get('forced_at'):
        result['forced_at'] = forced or old['forced_at']
    if not restart and old.get('edited_at'):
        result.setdefault('edited_at', old['edited_at'])
    keep = restart and old and not old.get('incomplete') and result.get('incomplete')
    for path in () if keep else (
            os.path.join(CACHE, str(card), '%s.json' % rk),
            os.path.join(RESULTS, str(card), '%s.json' % rk)):
        _write_json(path, result)
    drop_draft(card, rk)
    if keep:
        _write_json(_partial_path(card, rk), result)
    live.emit('test', key=rk, rounds=result.get('repair_rounds') or 0,
              incomplete=bool(result.get('incomplete')),
              ok=accepted(result), **flags(result))


def flags(res):
    """Olaylara eklenen isaretler: elle duzenleme, onay, eksik bilgi ve acik soru sayisi."""
    out = {name: True for name, k in (('edited', 'edit'), ('approved', 'approved')) if (res or {}).get(k)}
    if ((res or {}).get('verifier') or {}).get('info_missing'):
        out['no_info'] = True
    n = 0 if out.get('approved') else len(questions(res))
    return dict(out, questions=n) if n else out


def _result_obj(card, test, cc, analysis, det, ver, rounds, ledger,
                incomplete=False, triggers=None, det_fp=None, key=None):
    r = {'card': str(card), 'test': str(test), 'condition_card': cc,
         'analysis': analysis, 'deterministic_issues': det,
         'det_false_positives': det_fp or [],
         'verifier': ver, 'repair_rounds': rounds, 'tool_evidence': ledger,
         'incomplete': bool(incomplete),
         'occurrence_key': str(key or test),
         'input_fingerprint': evidence.input_fingerprint(cc),
         'at': time.strftime('%Y-%m-%d %H:%M:%S')}
    if triggers is not None:
        r['triggers'] = triggers
    return r


def _repair_loop(card, test, occurrence, cfg, analysis, cc, ledger,
                 det, ver, rounds, max_repairs, first_feedback='', on_round=None,
                 det_fp=None, asked=''):
    """Onarim/eskalasyon turu: analist + verifier thinking ACIK. asked: blok kontrolcunun bulgusu; verifier'a
    bilgi olarak gider, verifier itiraz ederse analist sonraki turda da gorur."""
    fb = first_feedback
    while rounds < max_repairs:
        if not fb and needs_repair(det, ver):
            fb = _repair_feedback(det, ver)
        if not fb:
            break
        with live.context(round=rounds + 2):
            analysis2, cc2, ledger2 = analyst(card, test, occurrence, cfg,
                                              feedback=fb, previous=analysis,
                                              thinking=True)
        fb = ''
        if analysis2.get('error'):
            break
        analysis, cc = analysis2, cc2
        gone = info_missing(cc, analysis)
        if gone:            # verifier varsayimi kabul etmedi, analist baska hat bulamadi
            ledger, det, det_fp, ver, rounds = (ledger or []) + (ledger2 or []), [], [], _missing_verdict(gone), rounds + 1
            break
        if ledger2:
            ledger = (ledger or []) + ledger2
        rounds += 1
        det_raw = deterministic_issues(cc, analysis)
        with live.context(round=rounds + 1):
            ver = ai_verify(card, test, cc, analysis, cfg, ledger=ledger,
                            thinking=True, det=det_raw, asked=asked)
        det, det_fp = _confirm_det(det_raw, ver)
        if on_round is not None:
            on_round(analysis, cc, ledger, det, ver, rounds, det_fp)
        if needs_repair(det, ver):
            fb = _repair_feedback(det, ver) + (BLOCK_KEEP % asked if asked else '')
    return analysis, cc, ledger, det, ver, rounds, det_fp


def _legacy_same(old, new):
    """Parmak izi olmayan eski kayit: anlami belirleyen alanlar ayni mi?"""
    def key(c):
        f = c.get('facts') or {}
        return json.dumps([f.get('limit_text'), f.get('unit'), f.get('conflict'), c.get('mode'),
                           c.get('intent'), sorted(c.get('nets') or []),
                           (c.get('execution_step') or {}).get('description'),
                           [(str(p.get('test')), p.get('limit_text'))
                            for p in c.get('prior_tests') or []],
                           c.get('device_state') or None], ensure_ascii=False)
    return key(old or {}) == key(new or {})


def load_cached(card, key, cc):
    """Guncel girdiyle uretilmis kaydi dondurur; girdi degistiyse None (yeniden analiz)."""
    path = os.path.join(CACHE, str(card), '%s.json' % key)
    try:
        with open(path, encoding='utf-8') as f:
            res = json.load(f)
    except (OSError, ValueError):
        return None
    fp = res.get('input_fingerprint')
    if fp:
        return res if fp == evidence.input_fingerprint(cc) else None
    told = card_info.text(card) or card_info.text(card, card_info.key_of(cc))
    return res if not told and _legacy_same(res.get('condition_card'), cc) else None


def run_test(card, test, occurrence, cfg, force=False, max_repairs=2,
             result_key=None):
    old = None if force else _read_result(card, str(result_key or test))
    if old and old.get('edit'):         # elle duzenlenen metin, girdi degisse de sorulmadan silinmez
        return verify_edit(card, str(result_key or test), cfg)
    with live.context(key=str(result_key or test), round=1):
        return _run_test(card, test, occurrence, cfg, force, max_repairs, result_key)


def verify_edit(card, key, cfg):
    """Elle duzenlenen metni denetler; metne dokunmaz, bulgular kayitta itiraz olarak durur."""
    res = _read_result(card, key)
    if not (res.get('verifier') or {}).get('pending'):
        return res
    cc, analysis = res['condition_card'], res['analysis']
    with live.context(key=key, round=1, manual=True):
        det = deterministic_issues(cc, analysis)
        ver = ai_verify(card, res['test'], cc, analysis, cfg, ledger=res.get('tool_evidence'), thinking=True, det=det)
        res['deterministic_issues'], res['det_false_positives'] = _confirm_det(det, ver)
        res['verifier'] = ver
        _save_result(card, res['test'], res, key=key)
    return res


def restart_test(card, key, cfg, retry=False):
    """Testi, teste ozel bilginin son haliyle bastan analiz eder. Yarida kalirsa eski sonuc durur.
    retry: API hatasindan sonraki ikinci sans; hatadan once biten analist metni kullanilir."""
    card_info.refresh(card, key)
    if not retry:
        drop_draft(card, key)
    with live.restarted(), live.context(key=key, round=1):
        res = _run_test(card, key.split('__')[0], key, cfg, True, 2, key, restart=time.time(), resume=retry)
    if res.get('incomplete'):
        raise ValueError('yeni analiz tamamlanamadı: %s' % (
            (res.get('analysis') or {}).get('error') or 'düzeltme turu cevap üretmedi'))
    return res


LOOK_AGAIN = ('Hatti veya malzemeyi cikaramadigini yazdin. Bir kez de dusunerek ara: test adini, ust basliklari, onceki ayar adimlarini, sekansi, program adimini '
              '(find_steps), cihaz ve kanali, limiti, onceki ve sonraki testleri, malzeme gorevlerini oku; find_net ile adin '
              'parcalarini ve benzer yazilislarini dene. Adaylari karsilastir ve elemeye calis. Biri otekilerden daha iyi '
              'uyuyorsa, kesin olmasa da onunla tam analizi yaz: dayanagini ve varsayimini belirt, oteki adayi acik soru olarak '
              'ekle. info_missing alanini yalniz hicbir dayanak yoksa ya da adaylar gercekten ayirt edilemiyorsa doldur.')


def _run_test(card, test, occurrence, cfg, force, max_repairs, result_key, restart=0, resume=False):
    key, forced = str(result_key or test), time.time() if force and not restart else 0
    fresh = evidence.condition_card(card, test, occurrence)
    if fresh.get('error'):
        raise ValueError('%s: %s' % (fresh['error'], test))
    cached = None if force else load_cached(card, key, fresh)
    if resume:
        try:
            with open(_partial_path(card, key), encoding='utf-8') as f:
                cached = json.load(f)
            if cached.get('input_fingerprint') != evidence.input_fingerprint(fresh):
                cached = None
        except (OSError, ValueError):
            pass
    if cached is not None and not cached.get('incomplete'):
        return cached
    triggers = None
    det_fp = []
    if cached is not None:
        # Yarim kalan tur: son kaydedilen tur durumundan devam (tur 1 tekrar edilmez).
        cc = cached.get('condition_card') or {}
        analysis = cached.get('analysis') or {}
        ledger = cached.get('tool_evidence') or []
        det = cached.get('deterministic_issues') or []
        det_fp = cached.get('det_false_positives') or []
        ver = cached.get('verifier') or {}
        rounds = int(cached.get('repair_rounds') or 0)
        triggers = cached.get('triggers')
    else:
        # Tur 1 (hizli): analist ve verifier thinking KAPALI.
        analysis, cc, ledger = analyst(card, test, occurrence, cfg, thinking=False)
        gone, again = info_missing(cc, analysis), False
        if gone:            # ilk turda dusunme kapalidir; hat bir kez de dusunerek aranir
            again = True
            with live.context(round=2):
                second, cc2, ledger2 = analyst(card, test, occurrence, cfg, previous=analysis, thinking=True,
                                               feedback=LOOK_AGAIN)
            if not second.get('error'):
                analysis, cc, ledger = second, cc2, (ledger or []) + (ledger2 or [])
                gone = info_missing(cc, analysis)
        if gone:
            det, det_fp, ver = [], [], _missing_verdict(gone)
        else:
            det_raw = deterministic_issues(cc, analysis)
            with live.context(round=1 + again):
                ver = ai_verify(card, test, cc, analysis, cfg, ledger=ledger,
                                thinking=again, det=det_raw)
            det, det_fp = _confirm_det(det_raw, ver)
        rounds = int(again)
        need = unfinished(det, ver)
        _save_result(card, test, _result_obj(card, test, cc, analysis, det, ver,
                                             rounds, ledger, incomplete=need,
                                             det_fp=det_fp, key=key), key=key, restart=restart, forced=forced)

    def _on_round(a_, cc_, led_, det_, ver_, r_, fp_):
        need_more = unfinished(det_, ver_) and r_ < max_repairs
        _save_result(card, test, _result_obj(
            card, test, cc_, a_, det_, ver_, r_, led_,
            incomplete=need_more, triggers=triggers, det_fp=fp_, key=key), key=key, restart=restart, forced=forced)

    # Major/det varsa tur 2 ve gerekirse tur 3 thinking ACIK.
    if unfinished(det, ver):
        analysis, cc, ledger, det, ver, rounds, det_fp = _repair_loop(
            card, test, occurrence, cfg, analysis, cc, ledger, det, ver,
            rounds, max_repairs, on_round=_on_round, det_fp=det_fp)
    final_incomplete = unfinished(det, ver) and rounds < max_repairs
    result = _result_obj(card, test, cc, analysis, det, ver, rounds, ledger,
                         incomplete=final_incomplete, triggers=triggers,
                         det_fp=det_fp, key=key)
    _save_result(card, test, result, key=key, restart=restart, forced=forced)
    return result


MAX_ESCALATIONS = 2
FEEDBACK_CHARS = 4000       # ekranda gosterilen geri gonderme nedeni


def escalate_test(card, test, cfg, feedback='', source='block_controller',
                  max_repairs=2, occurrence=None, key=None, eid=None,
                  finding_ids=None, confirmed=False):
    """Blok Denetleyici veya dis tetikleyici: var olan sonucu thinking ACIK turla ilerlet.

    Tur 1 sonrasi cagrilirsa: tur 2 (thinking acik) -> verifier hata bulursa
    tur 3 (thinking acik) -> sonra mevcut davranisla durur (max 2 onarim).
    Blok Denetleyici'nin kendi hakki vardir: onarim turlari harcanmis olsa bile bir tur
    acilir. Ayni test en cok MAX_ESCALATIONS kez geri gonderilir; sonrasi ertelenir.
    confirmed: son kontrolun bulgusunu blok kontrolcu onayladi; verifier da gorur.
    """
    rk = str(key or test)
    rp = os.path.join(RESULTS, str(card), '%s.json' % rk)
    if not os.path.exists(rp):
        return None
    with open(rp, encoding='utf-8') as f:
        res = json.load(f)
    if user_text(res) or (res.get('verifier') or {}).get('info_missing'):
        return res
    cc = res.get('condition_card') or evidence.condition_card(card, test, occurrence)
    analysis = res.get('analysis') or {}
    ledger = res.get('tool_evidence') or []
    det = res.get('deterministic_issues') or []
    det_fp = res.get('det_false_positives') or []
    ver = res.get('verifier') or {}
    rounds = int(res.get('repair_rounds') or 0)
    trig = list(res.get('triggers') or [])
    fb = _repair_feedback(det, ver)
    if feedback:
        fb = (fb + '\n' if fb else '') + feedback
    used = len([t for t in trig if isinstance(t, dict) and t.get('source') == source])
    if used < MAX_ESCALATIONS:
        max_repairs = max(max_repairs, rounds + 1)
    if rounds >= max_repairs or not fb:
        deferred = list(res.get('deferred_escalations') or [])
        deferred.append({'source': source, 'at': time.strftime('%Y-%m-%d %H:%M:%S'),
                         'feedback': (feedback or '')[:500],
                         'reason': 'max_rounds' if rounds >= max_repairs else 'no_feedback'})
        res['deferred_escalations'] = deferred[-20:]
        _save_result(card, test, res, key=rk)
        return res
    same_eid = bool(eid) and any(
        isinstance(t, dict) and t.get('eid') == str(eid) and
        t.get('source') == source for t in trig)
    if not same_eid:
        trec = {'source': source, 'at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'feedback': (feedback or '')[:FEEDBACK_CHARS]}
        if eid:
            trec['eid'] = str(eid)
        if confirmed:
            trec['confirmed'] = True
        if finding_ids:
            trec['finding_ids'] = [str(x) for x in finding_ids]
        trig.append(trec)

    def _on_round(a_, cc_, led_, det_, ver_, r_, fp_):
        need_more = unfinished(det_, ver_) and r_ < max_repairs
        _save_result(card, test, _result_obj(
            card, test, cc_, a_, det_, ver_, r_, led_,
            incomplete=need_more, triggers=trig, det_fp=fp_, key=rk), key=rk)

    with live.context(key=rk, source=source):
        live.note('sent_back', feedback=(feedback or '')[:FEEDBACK_CHARS])
        analysis, cc, ledger, det, ver, rounds, det_fp = _repair_loop(
            card, test, occurrence, cfg, analysis, cc, ledger, det, ver,
            rounds, max_repairs, first_feedback=fb, on_round=_on_round,
            det_fp=det_fp, asked=feedback if source == 'block_controller' or confirmed else '')
    final_incomplete = unfinished(det, ver) and rounds < max_repairs
    out = _result_obj(card, test, cc, analysis, det, ver, rounds, ledger,
                      incomplete=final_incomplete, triggers=trig, det_fp=det_fp,
                      key=rk)
    _save_result(card, test, out, key=rk)
    return out


def _synth_path(card):
    return os.path.join(CACHE, str(card), '_card_synthesis.json')


def load_synthesis(card):
    """Kayitli kart ozeti; kart veya test akisi degistiyse None."""
    try:
        with open(_synth_path(card), encoding='utf-8') as f:
            syn = json.load(f)
    except (OSError, ValueError):
        return None
    fp = (syn.get('_meta') or {}).get('input_fingerprint')
    if fp and fp != evidence.input_fingerprint(evidence.card_summary(card)):
        return None
    return syn


def synthesize(card, cfg, force=False):
    cachep = _synth_path(card)
    syn = None if force else load_synthesis(card)
    if syn is not None:
        return syn
    cs = evidence.card_summary(card)
    user = (card_info.prompt(card) +
            'Asagidaki kart kanit ozetinden 03 on bloklarini uret. Yalniz JSON dondur.\n'
            'CARD_SUMMARY:\n' + json.dumps(cs, ensure_ascii=False))
    logp = os.path.join(WORK, str(card), '_card_synthesis.jsonl')
    ask, syn = user, None
    room = runner.Room(int((cfg or {}).get('synthesis_tokens', SYNTHESIS_TOKENS)))
    for _ in range(2):       # ozet butun testlere gider; bozuk JSON icin bir kez daha sorulur
        with live.task('on_analiz'):
            content = runner.run_tool_loop(
                cfg, system_prompt('card_synthesis_system.md'), ask, [], {}, max_rounds=1,
                log_path=logp, max_tokens=room)
        syn = runner.extract_json(content)
        if isinstance(syn, dict) and syn.get('working_logic_md'):
            break
        ask = user + '\nOnceki cevabin kullanilamadi (%s). Yalniz istenen JSON alanlarini dondur.' % (
            runner.json_error(content) or 'working_logic_md yok')
    if not isinstance(syn, dict) or not syn.get('working_logic_md'):
        print('  UYARI: kart ozeti uretilemedi%s; kaydedilmedi, sonraki kosuda denenecek' % (room.why and ' (%s)' % room.why))
        return {}
    syn['_meta'] = {'card': str(card), 'input_fingerprint': evidence.input_fingerprint(cs),
                    'at': time.strftime('%Y-%m-%d %H:%M:%S')}
    os.makedirs(os.path.dirname(cachep), exist_ok=True)
    with open(cachep, 'w', encoding='utf-8') as f:
        json.dump(syn, f, ensure_ascii=False, indent=1)
    return syn


STATE_BATCH = 40      # cagri basina adim: cevap kisa kalir, sinirda kesilmez
STATE_RULES = 2       # yorum kurallari degisince artar; eski kuralla yapilan yorum yeniden sorulur
STATE_OPS = {'on', 'off', 'connect', 'cut', 'load', 'erase', 'reset', 'set'}


def _states_path(card):
    return os.path.join(CACHE, str(card), '_state_steps.json')


def load_states(card):
    """Kayitli on analizci yorumlari: {adim imzasi: {changes, unclear, kural}}"""
    try:
        with open(_states_path(card), encoding='utf-8') as f:
            return {k: v for k, v in json.load(f).items() if v.get('kural') == STATE_RULES}
    except (OSError, ValueError):
        return {}


device_state.notes_loader = load_states


def _checked_state(row, text):
    """Yorumu adimin metniyle denetler; dayanagi olmayan degisiklik 'okunamadi' sayilir."""
    body = device_state.low(' '.join(text.values()))
    changes, unclear = [], bool(row.get('unclear'))
    for c in row.get('changes') or []:
        c = c if isinstance(c, dict) else {}
        quote, target = device_state.low(c.get('evidence')), str(c.get('target') or '').strip()
        sets = c.get('settings') if isinstance(c.get('settings'), dict) else {}
        sets = {str(k): str(v) for k, v in sets.items() if v not in (None, '')}
        if not target or c.get('op') not in STATE_OPS or len(quote) < 3 or quote not in body or \
                not _nums(' '.join(sets.values())) <= _nums(body):
            unclear = True
            continue
        links = c.get('links') if isinstance(c.get('links'), list) else []
        changes.append({'target': target, 'kind': str(c.get('kind') or 'diğer'), 'op': c['op'],
                        'settings': sets, 'evidence': str(c['evidence']),
                        'links': [str(x) for x in links if x and device_state.low(x) in body]})
    return {'changes': changes, 'unclear': unclear, 'kural': STATE_RULES}


def _ask_states(card, cfg, rows, names):
    """rows: [(no, imza, girdi)]. Cevapta olmayan adimlar daha kucuk parcalarla yeniden sorulur."""
    user = ('Asagidaki adimlari yorumla. Yalniz JSON dondur.\nBILINEN_ADLAR: %s\nADIMLAR:\n%s' % (
        json.dumps(names, ensure_ascii=False),
        '\n'.join(json.dumps(dict({'id': n}, **r), ensure_ascii=False) for n, _s, r in rows)))
    # kesilen cevap once daha az adimla sorulur; sinir ancak tek adim da sigmazsa artar
    room = runner.Room(int((cfg or {}).get('synthesis_tokens', SYNTHESIS_TOKENS)), grow=len(rows) == 1)
    with live.task('on_analiz', thinking=True):
        content = runner.run_tool_loop(
            cfg, system_prompt('state_steps_system.md'), user, [], {}, max_rounds=1,
            log_path=os.path.join(WORK, str(card), '_state_steps.jsonl'),
            max_tokens=room, thinking=True)
    got = (runner.extract_json(content) or {})
    got = {str(r.get('id')): r for r in (got.get('steps') if isinstance(got, dict) else None) or []
           if isinstance(r, dict)}
    out = {s: _checked_state(got[str(n)], r['adim']) for n, s, r in rows if str(n) in got}
    left = [r for r in rows if r[1] not in out]
    if left and len(rows) > 1:
        half = (len(left) + 1) // 2
        for part in (left[:half], left[half:]):
            if part:
                out.update(_ask_states(card, cfg, part, names))
    return out


def interpret_states(card, cfg, force=False):
    """Kurallarin okuyamadigi durum adimlarini kart basina bir kez yorumlatir.

    Yalniz yeni veya metni degismis adimlar sorulur. Yanitsiz kalan adim listede 'okunamadi' diye kalir."""
    saved = load_states(card)
    if not evidence.OPTIONS['device_state']:
        return saved
    steps = device_state.unread_steps(card)
    flow = sorted(evidence.full_steps(card), key=lambda s: evidence.run_rank(card, s))
    place = {id(s): i for i, s in enumerate(flow)}
    rows = []
    for sig, s in steps:
        if sig in saved and not saved[sig].get('yanitsiz') and not force:
            continue
        i = place[id(s)]
        rows.append((len(rows) + 1, sig, {
            'adim': device_state.step_text(s), 'tip': s.get('tip'), 'sekans': s.get('sekans_adi'),
            'onceki': [x.get('description') for x in flow[max(0, i - 2):i]],
            'sonraki': [x.get('description') for x in flow[i + 1:i + 3]]}))
    if not rows:
        return saved
    names = device_state.device_names(card)
    parts = [rows[i:i + STATE_BATCH] for i in range(0, len(rows), STATE_BATCH)]
    new, errors = {}, []

    def ask(part):
        try:
            return _ask_states(card, cfg, part, names)
        except Exception as e:
            errors.append(str(e)[:200])
            return {}
    with ThreadPoolExecutor(max_workers=max(1, int((cfg or {}).get('test_workers') or 6))) as ex:
        for got in ex.map(ask, parts):
            new.update(got)
    # yanitsiz adim her testte uyari olarak gorunur ve sonraki kosuda yeniden sorulur
    lost = {sig: {'changes': [], 'unclear': True, 'yanitsiz': True, 'kural': STATE_RULES} for _n, sig, _r in rows if sig not in new}
    out = {**saved, **new, **lost}
    path = _states_path(card)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)
    device_state.forget(card)
    print('  durum adimlari: %d yorumlandi, %d belirsiz, %d yanitsiz%s' % (
        len(new), sum(r['unclear'] for r in new.values()), len(rows) - len(new),
        '; HATA %s' % errors[0] if errors else ''))
    if lost:
        live.emit('error', where='on_analiz', error='%d durum adımı yorumlanamadı; testlerde "okunamadı" '
                  'uyarısıyla görünür' % len(lost))
    return out


_OP_LONG = {
    '1': 'testte fiziksel olarak ne yapıldığı',
    '2': 'ölçülen blok veya ağ',
    '3': 'testin amacı ve özeti',
    '4': 'kontrol edilecek malzemeler listesi',
    '5': 'arıza kontrol sırası',
    '6': 'önceki ve sonraki testlerin etkisi',
}
_OP_TERMS = [
    (', relation=after', ', bu testten sonra'), (', relation=before', ', bu testten önce'),
    ('relation=after', 'bu testten sonra'), ('relation=before', 'bu testten önce'),
    (' (test_points)', ''), (' (prior_tests)', ''), ('test_points', 'test noktası'),
    ('open_questions alanında', 'açık sorular bölümünde'),
    ("open_questions'a", 'açık sorular bölümüne'), ('open_questions', 'açık sorular'),
    ("condition_card'da", 'kart kaydında'), ('condition_card', 'kart kaydı'),
    ('TOOL_EVIDENCE', 'araç sonuçları'),
    ('Q1–Q6', 'test analizi'), ('Q1-Q6', 'test analizi'),
    ('Q1–Q5', 'test analizi'), ('Q1-Q5', 'test analizi'),
    ('Q4 listesindeki', 'kontrol edilecek malzemeler listesindeki'),
    ('Q4 listesine', 'kontrol edilecek malzemeler listesine'),
    ('Q4 listesini', 'kontrol edilecek malzemeler listesini'),
    ('Q4 listesi', 'kontrol edilecek malzemeler listesi'),
    ('Q4 listesinde', 'kontrol edilecek malzemeler listesinde'),
    ('Q4 satırı', 'kontrol edilecek malzeme satırı'),
    ('Q4 satırları', 'kontrol edilecek malzeme satırları'),
    ('Q5 adımları', 'arıza kontrol sırası adımları'),
    ('Q5 adımı', 'arıza kontrol sırası adımı'),
]
_OP_AREAS = {'q1': 'fiziksel test', 'q2': 'ölçülen blok/ağ',
             'q3': 'test amacı', 'q4': 'kontrol edilecek malzemeler',
             'q5': 'arıza kontrol sırası', 'q6': 'önceki/sonraki test etkisi'}


def _q_phrase(n, suf=''):
    """Q kısaltması + Türkçe ekini operatör dilindeki uzun ada çevir."""
    suf = (suf or '').lower()
    if n == '4':
        table = {
            '': 'kontrol edilecek malzemeler listesi',
            'te': 'kontrol edilecek malzemeler listesinde',
            'ta': 'kontrol edilecek malzemeler listesinde',
            'de': 'kontrol edilecek malzemeler listesinde',
            'da': 'kontrol edilecek malzemeler listesinde',
            'teki': 'kontrol edilecek malzemeler listesindeki',
            'deki': 'kontrol edilecek malzemeler listesindeki',
            'taki': 'kontrol edilecek malzemeler listesindeki',
            'daki': 'kontrol edilecek malzemeler listesindeki',
            'e': 'kontrol edilecek malzemeler listesine',
            'a': 'kontrol edilecek malzemeler listesine',
            'i': 'kontrol edilecek malzemeler listesini',
            'ı': 'kontrol edilecek malzemeler listesini',
            'u': 'kontrol edilecek malzemeler listesini',
            'ü': 'kontrol edilecek malzemeler listesini',
            'in': 'kontrol edilecek malzemeler listesinin',
            'ın': 'kontrol edilecek malzemeler listesinin',
            'nin': 'kontrol edilecek malzemeler listesinin',
            'nın': 'kontrol edilecek malzemeler listesinin',
        }
        return table.get(suf, table[''])
    if n == '5':
        table = {
            '': 'arıza kontrol sırası',
            'te': 'arıza kontrol sırasında',
            'ta': 'arıza kontrol sırasında',
            'de': 'arıza kontrol sırasında',
            'da': 'arıza kontrol sırasında',
            'teki': 'arıza kontrol sırasındaki',
            'deki': 'arıza kontrol sırasındaki',
            'e': 'arıza kontrol sırasına',
            'a': 'arıza kontrol sırasına',
            'i': 'arıza kontrol sırasını',
            'ı': 'arıza kontrol sırasını',
            'u': 'arıza kontrol sırasını',
            'ü': 'arıza kontrol sırasını',
            'in': 'arıza kontrol sırasının',
            'ın': 'arıza kontrol sırasının',
            'nin': 'arıza kontrol sırasının',
            'nın': 'arıza kontrol sırasının',
        }
        return table.get(suf, table[''])
    long = _OP_LONG[n]
    if not suf:
        return long
    if n == '6':
        t = {'te': 'etkisinde', 'ta': 'etkisinde', 'de': 'etkisinde',
             'da': 'etkisinde', 'teki': 'etkisindeki', 'deki': 'etkisindeki'}
        if suf in t:
            return 'önceki ve sonraki testlerin ' + t[suf]
        return long
    if suf in ('te', 'de', 'ta', 'da', 'teki', 'deki'):
        return long + ' bölümünde'
    if suf in ('e', 'a', 'i', 'ı', 'in', 'ın'):
        return long + ' bölümü'
    return long


def _op_for(card):
    """Kartin kendi malzemesi olan Q1..Q6 (transistor) adlarini koruyan metin temizleyici."""
    comp = evidence.card_obj(card).comp if card else {}
    refs = tuple(n for n in '123456' if 'Q' + n in comp)
    return lambda s: _op_text(s, refs)


def _op_text(s, refs=()):
    """Operatör metninden Q1..Q6 / uid / ic occurrence anahtari sizintisini temizler.

    refs: kartta ayni adla malzeme bulunan numaralar; bunlar oldugu gibi kalir."""
    t = str(s or '')
    if not t:
        return t
    for a, b in _OP_TERMS:
        t = t.replace(a, b)
    t = re.sub(r'\bQ([1-6])\s*[-–—/]\s*Q([1-6])\b',
               lambda m: m.group(0) if m.group(1) in refs and m.group(2) in refs else 'test analizi', t)
    t = re.sub(r"\bQ([1-6])(?:['’]([A-Za-zÇĞİÖŞÜçğıöşü]+))?",
               lambda m: m.group(0) if m.group(1) in refs else _q_phrase(m.group(1), (m.group(2) or '')), t)
    # ic occurrence anahtari (step_id__hash) gorunurse yalniz step_id'yi birak
    t = re.sub(r'\b(\d{3,9})__[0-9a-f]{6,12}\b', r'\1', t)
    # uid ic terimi operatore/ajana yorum metninde gosterilmez
    t = re.sub(r'(?i)\buid\b\s*', '', t)
    return t


def _op_area(a):
    k = str(a or '').lower()
    return _OP_AREAS.get(k, str(a or ''))


def render(card, syn, results, validation=None, note=''):
    op = _op_for(card)
    lines = ['# %s — Agentic Test Analizi (AI API worker)' % card, '']
    lines.append('**Kaynaklar:** analyzedschems + test programı (full.json); '
                 'test analizi AI API worker tarafından, kanıt paketi + akıllı verifier ile üretildi.')
    if note:
        lines += ['', '**%s**' % note]
    lines.append('')
    lines.append('## 1. Temel Kavramlar — Kartın Çalışma Mantığı')
    lines.append(op(syn.get('working_logic_md')) or '_uretilmedi_')
    lines.append('')
    lines.append('## 2. Güç')
    lines.append(op(syn.get('power_md')) or '_uretilmedi_')
    lines.append('')
    lines.append('## 3. Sinyal Zinciri')
    lines.append(op(syn.get('signal_md')) or '_uretilmedi_')
    lines.append('')
    lines.append('## 4. Test Akışının Genel Resmi')
    lines.append(op(syn.get('test_flow_md')) or '_uretilmedi_')
    lines.append('')
    if syn.get('power_rails'):
        lines.append('### Güç Rayları')
        for r in syn['power_rails']:
            lines.append(op('- **%s** (%s): kaynak %s; giriş %s; kontrol %s; beslenen malzemeler %s; sıra %s' % (
                r.get('rail'), r.get('kind'), r.get('source'), r.get('input'),
                r.get('control'), ', '.join(r.get('loads') or []), r.get('sequence'))))
        lines.append('')
    lines.append('## 5. Test Analizleri')
    lines.append('')
    id_counts = {}
    for res in results:
        id_counts[str(res.get('test'))] = id_counts.get(str(res.get('test')), 0) + 1
    for res in results:
        a = res.get('analysis') or {}
        cc = res.get('condition_card') or {}
        lines.append('### Test %s — %s' % (res.get('test'), (cc.get('execution_step') or {}).get('description', '')))
        occ = cc.get('occurrence') or {}
        if id_counts.get(str(res.get('test')), 0) > 1 or res.get('occurrence_key') not in (None, str(res.get('test'))):
            if occ.get('sequence'):
                lines.append('_Sekans: %s (sıra %s)_' % (op(occ.get('sequence')), occ.get('order')))
        for k, name in (('edit', 'düzenlendi'), ('approved', 'onaylandı')):
            if res.get(k):
                lines.append('**Elle %s:** %s' % (name, res[k].get('at')))
        if res.get('review_source'):
            lines.append('**Bulgunun kaynağı:** %s.' % res['review_source'])
        for why in res.get('review_reasons') or []:
            lines.append('**%s:** %s' % ('Onaya rağmen duran itiraz' if res.get('approved') else 'İnceleme gerekli', op(why)))
        lines.append('')
        gone = (res.get('verifier') or {}).get('info_missing')
        if gone:
            lines.append('_%s._' % NO_INFO)
            lines += ['%s: %s' % (t, op(v)) for t, v in (
                ('Neden', gone.get('reason')), ('Bakılan yerler', '; '.join(gone.get('looked') or [])),
                ('Gereken bilgi', gone.get('needed'))) if v]
            lines.append('')
            continue
        if a.get('error'):
            lines.append('_Analiz alınamadı: %s_' % a['error'])
            continue
        lines.append('**Testte fiziksel olarak ne yapılır**')
        lines.append(op(a.get('q1') or ''))
        lines.append('')
        lines.append('**Şemanın hangi bloğu / ağı ölçülür**')
        lines.append(op(a.get('q2') or ''))
        lines.append('')
        lines.append('**Testin amacı ve özeti**')
        lines.append(op(a.get('q3') or ''))
        lines.append('')
        lines.append('**Kontrol edilecek malzemeler**')
        for r in (a.get('q4') or []):
            if isinstance(r, dict):
                lines.append('- %s%s: %s' % (r.get('ref'), (' ' + str(r.get('pin'))) if r.get('pin') else '',
                                             op(r.get('reason') or '')))
            else:
                lines.append('- %s' % op(r))
        lines.append('')
        lines.append('**Test kalırsa hangi malzeme hangi sırada kontrol edilmeli**')
        for i, step in enumerate(a.get('q5') or [], 1):
            lines.append('%d. %s' % (i, op(step)))
        lines.append('')
        lines.append('**Önceki ve sonraki testlerin etkisi**')
        prev = a.get('q6_prev') or a.get('q6') or ''
        nxt = a.get('q6_next') or ''
        lines.append('**Önceki testler ile bağlam:**')
        lines.append(op(prev) if prev else 'Önceki bağımsız kanıt yok.')
        lines.append('')
        lines.append('**Sonraki testler ile bağlam:**')
        lines.append(op(nxt) if nxt else 'Sonraki testlerle doğrudan bağlam yok.')
        lines.append('')
        f = a.get('facts') or {}
        lines.append('_Olgular: limit %s; birim %s; mod %s; kaynak %s._' % (
            f.get('value_text'), f.get('unit'), f.get('mode'), f.get('source')))
        if questions(res):
            lines += ['', '**Açık sorular**'] + ['- %s' % op(x) for x in questions(res)] + ['']
        det = res.get('deterministic_issues') or []
        det_fp = res.get('det_false_positives') or []
        ver = res.get('verifier') or {}
        lines.append('_Denetim: deterministik %d sorun; verifier %s%s._' % (
            len(det), 'PASS' if ver.get('pass') else 'FAIL',
            (' (%d det false-positive verifier tarafından elendi)' % len(det_fp))
            if det_fp else ''))
        issues = ver.get('issues') or []
        hard = [i for i in issues if str(i.get('severity') or '').lower()
                in ('critical', 'major')]
        minors = [i for i in issues if str(i.get('severity') or '').lower() == 'minor']
        if hard or det or not ver.get('pass'):
            lines.append('')
            lines.append('**Denetçi bulguları (major/kritik):**')
            for i in list(det) + hard:
                lines.append('- [%s:%s] %s%s' % (
                    i.get('severity'), _op_area(i.get('area')), op(i.get('message')),
                    (' (öneri: %s)' % op(i.get('correction'))) if i.get('correction') else ''))
        if det_fp:
            lines.append('')
            lines.append('**Verifier tarafından elenen det bulguları (false positive):**')
            for x in det_fp:
                i = x.get('issue') or {}
                lines.append('- [%s:%s] %s (gerekçe: %s)' % (
                    i.get('severity'), _op_area(i.get('area')), op(i.get('message')),
                    op(x.get('verifier_reason') or '')))
        if minors:
            lines.append('')
            lines.append('**Denetçi notları (minor):**')
            for i in minors:
                lines.append('- [%s] %s%s' % (
                    _op_area(i.get('area')), op(i.get('message')),
                    (' (öneri: %s)' % op(i.get('correction'))) if i.get('correction') else ''))
        lines.append('')
    if validation:
        lines.append('## 6. Doğrulama Özeti')
        lines.append('Doğruluk: **%.1f%%** (%d test).' % (
            validation.get('accuracy', 0) * 100, validation.get('count', 0)))
        for d in validation.get('details', []):
            lines.append('- %s: %.0f%% %s' % (d['test'], d['score'] * 100,
                                              'PASS' if d['score'] >= 0.95 else 'FAIL'))
        lines.append('')
    outdir = os.path.join(DOCS, str(card))
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, 'agentic_%s.md' % card)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines))
    return path
