# -*- coding: utf-8 -*-
"""Son kontrolun geri gonderdigi testlerde bulgular ne turden, blok kontrolcu ayni yere bakmis miydi?

takilma_teshis.py calisinca kendiliginden calisir; tek basina: python -X utf8 app/son_kontrol_teshis.py
- Kayitlari yalniz okur; analizi, ayarlari ve sonuclari degistirmez, internete baglanmaz. Analiz surerken de calisir.
- son_kontrol_ozeti.txt: paylasilabilir. Yalniz sabit sozler ve sayilar; test numarasi, ad ve bulgu metni yazmaz.
- son_kontrol_bulgulari.txt: dogru mu yanlis mi diye okunacak bulgular. KART BILGISI ICERIR, sizde kalsin.
Bulgunun dogru olup olmadigina karar vermez; onu bulgulari okuyan muhendis soyler."""
import glob
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FINAL, BLOCK = 'final_control', 'block_controller'
NAMES = ('son_kontrol_ozeti.txt', 'son_kontrol_bulgulari.txt')
SAMPLE = 10             # okunacak bulgu
CAP = 3                 # blok istemindeki en cok onemli bulgu
MAJOR = ('major', 'critical', 'kritik')
TOPICS = {
    'limit veya birim': r'limit|bant|band|sınır|birim|aralı[kğ]',
    'arıza kontrol sırası': r'arıza|kontrol sırası|adım',
    'önceki/sonraki test': r'önceki|sonraki',
    'cihaz durumu': r'röle|yazılım|kaynak ayar|güç kaynağı|çıkışı? (?:açık|kapalı)|enerji',
    'malzeme, pin veya hat': r'malzeme|\bpin|\bağ[ıi]?\b|\bhat|\bnet\b|konnektör',
}
TOPICS = {k: re.compile(v, re.I) for k, v in TOPICS.items()}


def load(path):
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def split_feedback(text):
    """Analiste giden talimat -> [(bulgu, istenen duzeltme)]"""
    out = []
    for part in re.split(r'^\[(?:son_kontrol|block_controller)[^\]]*\]\s*', str(text or ''), flags=re.M):
        if part.strip():
            issue, _, fix = part.strip().rpartition(' (duzeltme: ')
            out.append((issue.strip(), re.sub(r'\)$', '', fix).strip()) if issue else (part.strip(), ''))
    return out


def sent_back(out, results):
    """Analiste donen bulgular, tekrarsiz: {kaynak: {(kart, test anahtari, bulgu): duzeltme}}. Test bastan
    analiz edilince sonuc kaydindaki gecmis silinir; kosu olaylari onu da tasir."""
    rows = {FINAL: {}, BLOCK: {}}

    def add(source, card, key, text):
        for issue, fix in split_feedback(text) if source in rows and card and key else ():
            rows[source].setdefault((str(card), str(key), re.sub(r'\s+', ' ', issue)), fix)
    for path in sorted(glob.glob(os.path.join(out, 'runs', '*', 'events.jsonl'))):
        card = None
        with open(path, encoding='utf-8', errors='replace') as f:
            for raw in f:
                if '"run"' not in raw and '"sent_back"' not in raw:     # dosyanin cogu modelin akan metnidir
                    continue
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if e.get('type') == 'run':
                    card = e.get('card')
                elif e.get('type') == 'sent_back':
                    add(e.get('source'), card, e.get('key'), e.get('feedback'))
    for (card, key), r in results.items():
        for t in r.get('triggers') or []:
            if isinstance(t, dict):
                add(t.get('source'), card, key, t.get('feedback'))
    return rows


def condition(r):
    """(olcum turu, {cihaz: durum}, {kaynak ve yazilim: durum}, olculen hatlar)"""
    cc = r.get('condition_card') or {}
    dev = [d for d in (cc.get('device_state') or {}).get('cihazlar') or [] if isinstance(d, dict)]
    states = {str(d.get('cihaz')): str(d.get('durum')) for d in dev}
    main = {str(d.get('cihaz')): str(d.get('durum')) for d in dev if d.get('tur') in ('güç kaynağı', 'yazılım')}
    return cc.get('mode'), states, main, set(cc.get('nets') or [])


def compare(a, b):
    """Iki test ayni kosulda mi olcuyor?"""
    (ma, sa, pa, _), (mb, sb, pb, _) = condition(a), condition(b)
    if ma != mb:
        return 'ölçüm türü farklı'
    if pa != pb:
        return 'besleme ayarı veya yazılım farklı'
    return 'yalnız başka cihaz durumu farklı' if sa != sb else 'aynı koşul'


def cited(issue, key, ids):
    """Bulguda numarasi gecen baska testlerin anahtarlari."""
    own = key.split('__')[0]
    return [k for n, k in ids.items() if n != own and re.search(r'(?<![\w.])%s(?![\w]|\.\d)' % re.escape(n), issue)]


def outcome(r):
    if not r:
        return 'sonucu yok'
    if r.get('edit') or r.get('approved'):
        return 'elle düzenlendi veya onaylandı'
    bad = any(str(i.get('severity') or '').lower() in MAJOR for i in r.get('deterministic_issues') or [])
    return 'denetimden geçmedi' if bad or not (r.get('verifier') or {}).get('pass') else 'denetimden geçti'


def study(out):
    results = {}
    for path in glob.glob(os.path.join(out, 'results', '*', '*.json')):
        r = load(path)
        if r.get('analysis'):
            results[os.path.basename(os.path.dirname(path)), os.path.basename(path)[:-5]] = r
    rows, chunks, where = sent_back(out, results), [], {}
    for path in glob.glob(os.path.join(out, 'block_controller', 'block_controller_*.json')):
        c = load(path)
        card = os.path.basename(path)[len('block_controller_'):].split('_')[0]
        if card == 'summary' or not c.get('tests'):
            continue
        chunks.append(c)
        where.update({(card, str(k)): os.path.basename(path) for k in c['tests'] if not c.get('error')})
    ids = {}
    for card, key in sorted(results):
        ids.setdefault(card, {}).setdefault(key.split('__')[0], key)
    finds = []
    for (card, key, issue), fix in rows[FINAL].items():
        r = results.get((card, key)) or {}
        others = [(k, results[card, k]) for k in cited(issue, key, ids.get(card) or {})]
        f = {'card': card, 'key': key, 'issue': issue, 'fix': fix, 'r': r, 'others': others, 'end': outcome(r),
             'topics': [t for t, rx in TOPICS.items() if rx.search(issue)] or ['başka']}
        if others:
            here = where.get((card, key))
            near = [k for k, _ in others if here and where.get((card, k)) == here]
            f['place'] = 'aynı blokta' if len(near) == len(others) else 'başka blokta'
            f['same'] = Counter(compare(r, o) for _, o in others) if r else Counter()
            f['net'] = any(condition(r)[3] & condition(o)[3] for _, o in others)
        finds.append(f)
    finds.sort(key=lambda f: (f['card'], f['key'], f['issue']))
    left, judged = [], Counter()
    for path in glob.glob(os.path.join(out, 'cache', '*', '_final_control.json')):
        rec = load(path)
        left += [x for x in rec.get('issues') or [] if isinstance(x, dict) and x.get('status') not in ('resolved', 'withdrawn', 'closed')]
        judged.update(n for row in (rec.get('judged') or {}).values() for n in row)
    return {'results': results, 'rows': rows, 'chunks': chunks, 'finds': finds, 'left': left, 'judged': judged}


def pick(finds):
    """Listeye esit aralikla yayilan ornek; ayni kayitlarda hep ayni bulgular."""
    n = min(SAMPLE, len(finds))
    return [finds[i * len(finds) // n] for i in range(n)]


def code(f):
    """Paylasilan ozette bulgunun turu."""
    return ', '.join([f['place'] + ' başka test', *f['same']] if f['others'] else ['tek test']) + ' | ' + \
        ', '.join(f['topics']) + ' | ' + f['end']


def summary(d, say):
    finds, rows, chunks = d['finds'], d['rows'], d['chunks']
    tests = lambda s: len({k[:2] for k in rows[s]})  # noqa: E731
    say('SON KONTROL BULGULARI (yalnız sayı; kart bilgisi içermez)')
    say('sonucu olan test: %d, kart: %d' % (len(d['results']), len({c for c, _ in d['results']})))
    say('\nanaliste dönen    bulgu  test')
    say('son kontrol      %6d %5d' % (len(finds), tests(FINAL)))
    say('blok kontrolcü   %6d %5d' % (len(rows[BLOCK]), tests(BLOCK)))
    both = {k[:2] for k in rows[FINAL]} & {k[:2] for k in rows[BLOCK]}
    say('ikisinin de döndürdüğü test: %d' % len(both))
    major = [sum(str(x.get('severity') or '').lower() in MAJOR for x in c.get('findings') or [] if isinstance(x, dict))
             for c in chunks]
    say('kayıtlı blok denetimi: %d (hatalı %d); en az %d önemli bulgu yazan: %d; hiç yazmayan: %d' % (
        len(chunks), sum(bool(c.get('error')) for c in chunks), CAP, sum(n >= CAP for n in major),
        sum(not n and not c.get('error') for n, c in zip(major, chunks))))
    if d['left']:
        say('son denetimde kapanmayan son kontrol bulgusu: %d' % len(d['left']))
    if d['judged']:
        say('\nblok kontrolcünün son kontrol bulgularına kararı (her bulgu bir kez, son kararıyla)')
        for k, name in (('asked', 'sorulan'), ('accepted', 'kabul'), ('rejected', 'ret'), ('weak', 'kanıt yetersiz'), ('unanswered', 'cevapsız'),
                        ('withdrawn', 'son kontrolün vazgeçtiği'), ('disputed', 'anlaşılamayıp incele olan')):
            say('  %4d  %s' % (d['judged'][k], name))
    if not finds:
        say('\nSon kontrolün analiste döndürdüğü bulgu yok.')
        return

    def table(title, rows_):
        say('\n' + title)
        for name, n in Counter(rows_).most_common():
            say('  %4d  %s' % (n, name))
    pair = [f for f in finds if f['others']]
    say('\nbaşka bir testin numarasını anan: %d, anmayan: %d' % (len(pair), len(finds) - len(pair)))
    if pair:
        table('anılan test nerede', [f['place'] for f in pair])
        table('anılan testle koşul farkı (her test ayrı sayılır)', [x for f in pair for x in f['same'].elements()])
        say('  aynı hattı ölçen test anan bulgu: %d' % sum(f['net'] for f in pair))
    table('bulguda geçen konular (biri birden çok konuya girebilir)', [t for f in finds for t in f['topics']])
    table('dönen testin bugünkü durumu', [f['end'] for f in finds])
    say('\nokunacak %d bulgu (%s dosyasındaki sırayla; başına doğru/yanlış diyeceksiniz)' % (len(pick(finds)), NAMES[1]))
    for i, f in enumerate(pick(finds), 1):
        say('%3d. %s' % (i, code(f)))


def show(key, r):
    cc = r.get('condition_card') or {}
    mode, states, _, nets = condition(r)
    step, facts = cc.get('execution_step') or {}, cc.get('facts') or {}
    return 'Test %s %s\n  limit: %s | ölçüm türü: %s | hat: %s\n  cihaz durumu: %s' % (
        key.split('__')[0], step.get('description') or '', facts.get('limit_text') or '-', mode or '-',
        ', '.join(sorted(nets)) or '-', '; '.join('%s: %s' % x for x in states.items()) or '-')


def samples(d, tell):
    tell('KART BİLGİSİ İÇERİR, PAYLAŞMAYIN')
    tell('Her bulgu için yalnız şuna karar verin: son kontrolün söylediği doğru mu? Sıra numarasıyla yazmanız yeter: 1 doğru, 2 yanlış...')
    tell('Metin bulgudan sonra yeniden yazıldığı için eski hâli burada yoktur; bulguyu limit ve cihaz durumuyla karşılaştırın.')
    for i, f in enumerate(pick(d['finds']), 1):
        tell('\n===== %d =====\n%s' % (i, show(f['key'], f['r'])))
        tell('SON KONTROLÜN BULGUSU: %s\nİSTEDİĞİ DÜZELTME: %s' % (f['issue'], f['fix'] or '-'))
        for k, o in f['others']:
            tell('Bulguda anılan %s\n  koşul: %s' % (show(k, o), compare(f['r'], o) if f['r'] else '-'))


def run(root):
    """Iki dosyayi yazar; ozetin yolunu dondurur. Kayit yoksa bos."""
    out = os.path.join(root, 'output', 'agent')
    d = study(out)
    if not d['results'] and not d['finds']:
        return ''
    for name, write in zip(NAMES, (summary, samples)):
        text = []
        write(d, text.append)
        with open(os.path.join(out, name), 'w', encoding='utf-8-sig') as f:
            f.write('\n'.join(text) + '\n')
        if write is summary:
            print('\n' + '\n'.join(text))
    return os.path.join(out, NAMES[0])


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    print('\nYazıldı: %s' % (run(os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else HERE) or 'kayıt bulunamadı'))
