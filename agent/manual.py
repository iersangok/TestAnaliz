# -*- coding: utf-8 -*-
"""Kullanicinin test sonucuna elle yaptiklari: duzenleme, ozgune donme, onay.

Duzenleme sonuc kaydinin `analysis` alanina yazilir; blok kontrolcu, son kontrol ve rapor bu metni okur.
Modelin ozgun metni ve denetimi `edit.original` icinde durur. `approved`, o anki metne verilen onaydir.
Ikisinden biri olan metni hicbir ajan degistirmez (agentic.user_text); yalniz itiraz yazarlar.
Yeniden analiz yeni bir kayit yazdigi icin duzenleme ve onay duser.
"""
import copy
import time

import agentic

TEXTS = ('q1', 'q2', 'q3', 'q6_prev', 'q6_next')
KEPT = ('analysis', 'deterministic_issues', 'det_false_positives', 'verifier')
MAX_CHARS = 20000
WAITING = 'Elle düzenlenen metin henüz denetlenmedi.'


def _text(v):
    if isinstance(v, dict):
        v = v.get('text') or v.get('message') or v.get('claim')
    return str(v or '').strip()


def _rows(q4):
    return [tuple(_text(r.get(k)) for k in ('ref', 'pin', 'reason')) if isinstance(r, dict) else (_text(r), '', '')
            for r in q4 or []]


def merge(analysis, fields):
    """Kullanicinin alanlariyla yeni analiz. Alan yapisi degismez; hatali veya bos istek ValueError verir."""
    if not isinstance(fields, dict):
        raise ValueError('Düzenleme okunamadı.')
    out, changed = copy.deepcopy(analysis), False
    for k in TEXTS:
        if k in fields and _text(fields[k]) != _text(analysis.get(k)):
            out[k], changed = _text(fields[k]), True
    for k in ('q4', 'q5'):
        if k in fields and not isinstance(fields[k], list):
            raise ValueError('Düzenleme okunamadı.')
    if 'q5' in fields:
        steps = [t for t in map(_text, fields['q5']) if t]
        if steps != [_text(x) for x in analysis.get('q5') or []]:
            out['q5'], changed = steps, True
    if 'q4' in fields:
        rows = [r for r in _rows(fields['q4']) if any(r)]
        if any(not r[0] for r in rows):
            raise ValueError('Kontrol edilen malzemelerde adı boş satır var.')
        if rows != _rows(analysis.get('q4')):
            old = {r[:2]: x for r, x in zip(_rows(analysis.get('q4')), analysis.get('q4') or []) if isinstance(x, dict)}
            out['q4'] = [dict(old.get(r[:2]) or {}, ref=r[0], pin=r[1], reason=r[2]) for r in rows]
            changed = True
    if not changed:
        raise ValueError('Metinde değişiklik yok.')
    if sum(len(_text(out.get(k))) for k in TEXTS) + sum(map(len, out.get('q5') or [])) + sum(
            len(''.join(r)) for r in _rows(out.get('q4'))) > MAX_CHARS:
        raise ValueError('Metin en çok %d karakter olabilir.' % MAX_CHARS)
    if out.get('q6'):
        out['q6'] = ' '.join(x for x in (_text(out.get('q6_prev')), _text(out.get('q6_next'))) if x)
    for k in ('claims', 'conditional'):         # modelin eski metinden cikardigi iddialar yeni metinle celisebilir
        if out.get(k):
            out[k] = []
    return out


def apply(card, key, action, fields=None):
    """edit | restore | check | approve | unapprove. Sonucu kaydeder ve dondurur."""
    res, now = agentic._read_result(card, key), time.strftime('%Y-%m-%d %H:%M:%S')
    if not res or (res.get('analysis') or {}).get('error'):
        raise ValueError('Bu testin sonucu yok.')
    if (res.get('verifier') or {}).get('net_missing') and action in ('edit', 'approve'):
        raise ValueError('Bu testin ölçülen hattı bulunamadı; önce “Bilgi ekle” ile yazıp yeniden başlatın.')
    if action == 'edit':
        new = merge(res['analysis'], fields)
        first = (res.get('edit') or {}).get('original') or {k: res.get(k) for k in KEPT}
        res.update(analysis=new, edit={'at': now, 'original': first}, deterministic_issues=[], det_false_positives=[],
                   verifier={'pass': False, 'pending': True, 'issues': [
                       {'severity': 'major', 'area': 'style', 'message': WAITING, 'correction': ''}]})
    elif action == 'restore':
        if not res.get('edit'):
            raise ValueError('Bu test elle düzenlenmemiş.')
        res.update(res.pop('edit')['original'])
    elif action == 'approve':
        res['approved'] = {'at': now}
    elif action == 'unapprove':
        res.pop('approved', None)
    elif action != 'check':
        raise ValueError('Bilinmeyen işlem: %s' % action)
    if action in ('edit', 'restore'):
        res.pop('approved', None)
        res['edited_at'], res['incomplete'] = time.time(), False
    if action != 'check':
        agentic._save_result(card, res.get('test'), res, key=key)
    return res


def marks(res):
    """Rapor ve ekrandaki isaret; elle bir sey yapilmadiysa None."""
    out = {name: (res.get(k) or {}).get('at') for name, k in (('edited', 'edit'), ('approved', 'approved')) if res.get(k)}
    return out or None
