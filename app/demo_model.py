# -*- coding: utf-8 -*-
"""Demo icin sahte model: gercek modele baglanmadan arayuzun calismasini gosterir.

Metinler kanit paketinden uretilen kalip cumlelerdir, analiz sayilmaz. OpenAI uyumlu akisli cevap
verir ki motorun ve arayuzun gercek yolu calissin. Hikaye: 2003'un ilk analizi denetimden doner,
blok kontrolcu 2002'yi analiste geri gonderir. Son kontrol 2001 ve 3001 icin bulgu yazar; blok kontrolcu 2001'i onaylar,
3001'i kabul etmez ve son kontrol vazgecer.
"""
import json
import os
import re
import threading
import time

SPEED = float(os.environ.get('TESTANALIZ_DEMO_SPEED') or 1)
KINDS = {'# A': 'analist', '# V': 'verifier', '# B': 'blok', '# C': 'kart', '# S': 'son', '# D': 'durum'}
_seen, _lock = {}, threading.Lock()


def reset():
    with _lock:
        _seen.clear()


def _times(key):
    with _lock:
        _seen[key] = _seen.get(key, 0) + 1
        return _seen[key]


def _analysis(cc):
    nets, f = ', '.join(cc.get('nets') or []) or 'ilgili ağ', cc.get('facts') or {}
    refs = list(dict.fromkeys((cc.get('facts_key_refs') or []) + (cc.get('namesake_refs') or []) +
                              ((cc.get('load_path') or {}).get('zincir') or [])))
    refs = refs or (cc.get('card_known_refs') or [])[:1]
    desc, limit = (cc.get('execution_step') or {}).get('description') or '', f.get('limit_text') or ''
    return {
        'q1': '(Demo metni) %s: %s üzerinde ölçüm alınır ve %s sınırıyla karşılaştırılır.' % (
            desc, nets, limit or 'tanımlı'),
        'q2': '(Demo metni) Ölçüm %s ağına karşılık gelir.' % nets,
        'q3': '(Demo metni) Hattın beklenen durumda olduğu doğrulanır.',
        'q4': [{'ref': r, 'pin': '', 'reason': 'Ölçülen hatta bağlı.'} for r in refs],
        'q5': ['Önce %s üzerindeki değeri yeniden ölçün.' % nets] +
              ['%s ve lehim noktalarını kontrol edin.' % r for r in refs],
        'q6_prev': '', 'q6_next': '',
        'facts': {'value_text': limit, 'unit': f.get('unit'), 'mode': cc.get('mode')},
        'claims': [], 'conditional': [], 'flags': [], 'open_questions': []}


def _think(kind, user):
    names = list(dict.fromkeys(re.findall(r'"(/[A-Z][A-Z0-9_]+|[A-Z]{1,2}\d+)"', user)))[:12] or ['kart']
    lines = {
        'analist': '%s bağlantısına bakıyorum. Limit kanıt paketindeki değerle aynı olmalı. ',
        'verifier': 'Analistin %s hakkında yazdığını araç kanıtıyla karşılaştırıyorum. ',
        'blok': 'Ailedeki testlerde %s için yazılanlar birbiriyle uyumlu mu, önceki testlere bakıyorum. ',
        'kart': '%s hangi blokta, hangi beslemeden geliyor, sıralıyorum. ',
        'son': 'Raporda %s geçen cümleleri yürütme sırasıyla okuyorum. '}[kind]
    return ''.join(lines % n for n in names)


def answer(body):
    """(kind, saniye, dusunme metni, cevap metni, arac cagrisi)"""
    import evidence
    msgs = body['messages']
    system, user = msgs[0]['content'], msgs[1]['content']
    kind = KINDS.get(system[:3])
    if not kind:
        return 'baglanti', 0.2, '', '391', None
    if kind == 'durum':
        ids = re.findall(r'^{"id": (\d+)', user, re.M)
        return kind, 3, '', json.dumps({'steps': [{'id': int(i), 'changes': [], 'unclear': True}
                                                  for i in ids]}), None
    think = _think(kind, user)
    if kind == 'kart':
        return kind, 9, think, json.dumps({
            'working_logic_md': '(Demo metni) Kart giriş beslemesini filtreler, 2,5 V referans üretir '
                                've sıcaklık sensörünü besler.',
            'power_md': '(Demo metni) /VIN, /VIN_FILT, /VREF_IN, /VREF_2V5 sırasıyla beslenir.',
            'signal_md': '', 'test_flow_md': '(Demo metni) Açık devre, besleme, sensör.',
            'power_rails': [], 'claims': [], 'open_questions': []}, ensure_ascii=False), None
    if kind == 'analist':
        test = re.search(r'TEST=(\S+)', user).group(1)
        cc = evidence.condition_card('90000001', test)
        if not any(m['role'] == 'tool' for m in msgs) and cc.get('nets'):
            return kind, 3, think, '', ('get_net', {'net': cc['nets'][0]})
        return kind, 7 + int(test[-1]) * 1.5, think, '', ('submit_analysis', {'analysis': _analysis(cc)})
    if kind == 'verifier':
        m = re.search(r'"test": "(\w+)"', user)
        bad = m and m.group(1) == '2003' and _times('2003') == 1
        issues = [{'severity': 'major', 'area': 'q5', 'message': 'Arıza sırasında referans '
                   'entegresinin girişi atlanmış.', 'correction': 'Önce /VREF_IN kontrol edilmeli.'}]
        return kind, 6, think, json.dumps({'pass': not bad, 'issues': issues if bad else [],
                                           'corrections': [], 'det_reviews': []}, ensure_ascii=False), None
    if system.startswith('# Blok Bulgu'):
        read = lambda name: json.JSONDecoder().raw_decode(user.split(name + ':\n', 1)[1])[0]  # noqa: E731
        text = {t['key']: (t.get('q5') or [''])[0] for t in read('TEST_KAYITLARI')}
        return kind, 12, think, json.dumps({'decisions': [{
            'id': x['id'], 'occurrence': k, 'verdict': 'yanlis' if k == '2001' else 'dogru', 'basis': 'metin',
            'quote': text.get(k) if k == '2001' else '', 'correction': 'Önce giriş hattı ölçülmeli.' if k == '2001' else '',
            'reason': '(Demo metni) Giriş hattı ilk adımda yok.' if k == '2001' else '(Demo metni) İki testin beslemesi farklı, metin doğru.'}
            for x in read('BULGULAR') for k in x['karar_verilecek']]}, ensure_ascii=False), None
    if system.startswith('# Son Kontrol Cevabı'):
        rows = json.JSONDecoder().raw_decode(user.split('BULGULAR:\n', 1)[1])[0]
        return kind, 6, think, json.dumps({'answers': [{'id': x['id'], 'decision': 'vazgec', 'reason': '(Demo metni) Koşullar farklıymış.'}
                                                       for x in rows]}, ensure_ascii=False), None
    if system.startswith('# Blok Düzeltme'):
        return kind, 6, think, json.dumps({'findings': []}), None
    if system.startswith('# Blok Değişiklik'):
        return kind, 7, think, json.dumps({'needs_full_audit': False, 'findings': []}), None
    if kind == 'blok':
        hit = '"2002"' in user and _times('blok2002') == 1
        return kind, 22, think * 3, json.dumps({'findings': [{
            'test': '2002', 'severity': 'major', 'area': 'q5',
            'issue': 'Akım testi ile aynı ailedeki gerilim testinin kontrol sırası uyuşmuyor.',
            'correction': 'Giriş hattı önce kontrol edilmeli.'}] if hit else [],
            'family_notes': []}, ensure_ascii=False), None
    issues = [{'key': k, 'issue': '(Demo metni) ' + t, 'correction': c} for k, t, c in (
        ('2001', 'Arıza kontrol sırası giriş hattından başlamıyor.', 'Sıra girişten başlasın.'),
        ('3001', 'Besleme değeri önceki testlerle uyuşmuyor.', 'Değer düzeltilsin.')) if '"key": "%s"' % k in user and _times('son' + k) == 1]
    return kind, 12, think, json.dumps({'issues': issues, 'edits': []}, ensure_ascii=False), None


def chunks(body):
    """SSE govdeleri (dict); aralarda bekleyerek."""
    kind, seconds, think, text, call = answer(body)
    if not (body.get('stream')):
        seconds = 0
    delay = seconds / SPEED
    parts = [('reasoning_content', p) for p in re.findall(r'\S+\s*', think)]
    if call:
        args = json.dumps(call[1], ensure_ascii=False)
        size = max(1, len(args) // 30 + 1)
        parts += [('args', args[i:i + size]) for i in range(0, len(args), size)]
    else:
        size = max(1, len(text) // 30 + 1)
        parts += [('content', text[i:i + size]) for i in range(0, len(text), size)]
    named = False
    for i, (field, p) in enumerate(parts):
        # hiz bilerek dalgali: gercek modellerin akisi da duzenli degildir
        time.sleep(delay / len(parts) * (1.7 if (i // 14) % 3 == 1 else 0.65))
        if field != 'args':
            yield {'choices': [{'delta': {field: p}}]}
            continue
        fn = {'arguments': p}
        tc = {'index': 0, 'function': fn}
        if not named:
            fn['name'], tc['id'], named = call[0], 'demo-1', True
        yield {'choices': [{'delta': {'tool_calls': [tc]}}]}
    yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if call else 'stop'}]}
    size = sum(len(m.get('content') or '') for m in body['messages'])
    yield {'choices': [], 'usage': {'prompt_tokens': size // 3,
                                    'completion_tokens': sum(len(p) for _f, p in parts) // 3}}
