# -*- coding: utf-8 -*-
"""Birbirinden farkli yapida sentetik kartlar. Hicbiri gercek bir karti temsil etmez."""


def comp(ref, typ, pins, role='', block='B01', category='passive', **kw):
    return dict(refdes=ref, type=typ, role=role, block_id=block, category=category,
                populated=True, pins=[{'pin': p, 'net': n} for p, n in pins.items()], **kw)


def step(order, sid, desc, seq, text='', limit=None, call=None, grup='Main', precond=None,
         file='DMM1.seq', tip='NumericLimitTest'):
    return {'order': order, 'step_id': sid, 'is_numbered': bool(sid), 'description': desc,
            'sekans_adi': seq, 'aciklama_metni': text, 'limit': limit, 'grup': grup,
            'tip': tip, 'uid': 'ID#:T%04d' % order, 'ayarlar': {},
            'module': {'sekans': call, 'dosya_yolu': file} if call else None,
            'ozellikler': {'PreCond': precond} if precond else {}}


def lim(lo, hi, unit, code='GELE'):
    return {'alt_sinir': lo, 'ust_sinir': hi, 'birim': unit, 'karsilastirma': code}


def nlt(expr, unit, call='MeasureDCVoltage', file='DMM1.seq'):
    return 'Numeric Limit Test, %s, %s, Call %s in %s' % (expr, unit, call, file)


def schematic(components, rails=(), hints=(), measurements=()):
    return {'schema_version': '1.0', 'components': components,
            'blocks': [{'block_id': 'B01', 'name': 'Besleme', 'kind': 'power', 'function': 'Güç',
                        'components': [c['refdes'] for c in components]}],
            'verified_rails': [{'net': n, 'nominal_voltage': v, 'ic_pins': p}
                               for n, v, p in rails],
            'test_knowledge': {'power_tree': [], 'fault_hints': list(hints),
                               'expected_measurements': list(measurements)}}


def power_card():
    """Bipolar besleme; koseli numaralar; 02 grubu 01'den ONCE kosar; kohm/mOhm limitleri."""
    sch = schematic([
        comp('J1', None, {'1': '+12V', '2': 'GND'}, category='connector'),
        comp('U1', 'LDO regülatör', {'1': '+12V', '2': 'GND', '3': '+5V'}, category='ic'),
        comp('U2', 'Şarj pompalı evirici', {'1': '+5V', '2': 'GND', '3': '-5V'}, category='ic'),
        comp('C1', 'Capacitor', {'1': '+5V', '2': 'GND'}),
        comp('R1', 'Resistor', {'1': '+5V', '2': 'N$7'}),
        comp('TP1', 'TestPoint', {'1': 'N$7'}, category='test_point')],
        rails=[('+5V', 5.0, ['U1.3', 'U2.1']), ('-5V', -5.0, ['U2.3'])],
        hints=[{'symptom': '+5V yok', 'possible_causes': ['U1'], 'check_order': ['+12V ölç'],
                'block_id': 'B01'}],
        measurements=[{'net': '+5V', 'expected': '5.0 V', 'condition': 'enerjili'}])
    a, b = '[0100000] ENERJILI TESTLER', '[0200000] KISA DEVRE TESTLERI'
    cur = 'Pass/Fail Test, Call %s in <Current File>'
    steps = [
        step(0, '0200000', 'KISA DEVRE TESTLERI', 'MainSequence', cur % b, call=b,
             file='<Current File>', tip='PassFailTest'),
        step(1, '0100000', 'ENERJILI TESTLER', 'MainSequence', cur % a, call=a,
             file='<Current File>', tip='PassFailTest', precond='ID#:T0000'),
        step(2, '0100100', '+5V Gerilim Testi', a, nlt('4.9 <= x <= 5.1', 'V'),
             lim(4.9, 5.1, 'V'), 'MeasureDCVoltage'),
        step(3, '0100200', '-5V Gerilim Testi', a, nlt('-5.1 <= x <= -4.9', 'V'),
             lim(-5.1, -4.9, 'V'), 'MeasureDCVoltage'),
        step(4, '0100300', '+12V Akım Testi', a, nlt('x < 0.25', 'A', 'Read Output', 'PS3.seq'),
             lim(0.25, None, 'A', 'LT'), 'Read Output', file='PS3.seq'),
        step(5, '0100400', 'TP1 Gerilim Testi', a, nlt('4.9 <= x <= 5.1', 'V'),
             lim(4.9, 5.1, 'V'), 'MeasureDCVoltage'),
        step(10, '0200100', '+5V-GND Kısa Devre Testi', b,
             nlt('1 <= x <= 100', 'kohm', 'MeasureResistance'), lim(1, 100, 'kohm'),
             'MeasureResistance'),
        step(11, '0200200', 'J1 Kısa Devre Hat Testi', b,
             nlt('0 <= x <= 50', 'mOhm', 'MeasureResistance'), lim(0, 50, 'mOhm'),
             'MeasureResistance')]
    return sch, {'steps': steps}


def digital_card():
    """Uc seviyeli sekans; ayni numara iki ayri testte; ondalik virgul, ustel, sembolik limit."""
    sch = schematic([
        comp('IC5', 'FPGA', {'A1': 'VCCINT', 'B2': 'GND', 'C3': 'CLK_25M'}, category='ic'),
        comp('X1', 'Oscillator', {'1': 'CLK_25M', '2': 'GND'}, category='ic'),
        comp('LD1', 'LED', {'1': 'DONE_LED', '2': 'GND'})],
        rails=[('VCCINT', 1.0, ['IC5.A1'])])
    s1, s2, s3 = 'Dijital Testler', 'Saat Testleri', 'LED Testleri'
    cur = 'Call %s in <Current File>'
    steps = [
        step(0, '7', 'Dijital Testler', 'MainSequence', cur % s1, call=s1, file='<Current File>'),
        step(1, None, 'FPGA Yazılım Yükleme', s1, 'Call LoadFpga in JTAG.seq'),
        step(2, '7.1', 'Saat Testleri', s1, cur % s2, call=s2, file='<Current File>'),
        step(3, '7.2', 'LED Testleri', s1, cur % s3, call=s3, file='<Current File>'),
        step(4, '71', 'CLK_25M Frekans Testi', s2,
             nlt('24,95 <= x <= 25,05', 'MHz', 'MeasureFrequency', 'OSC1.seq'),
             lim(24.95, 25.05, 'MHz'), 'MeasureFrequency', file='OSC1.seq'),
        step(5, '72', 'VCCINT Kaçak Akım Testi', s2,
             nlt('0 <= x <= 1e-05', 'A', 'MeasureCurrent'), lim(0, 1e-05, 'A'), 'MeasureCurrent'),
        step(6, '73', 'VCCINT Gerilim Testi', s2, nlt('Locals.Ref[0]*0.98 <= x', 'V'),
             None, 'MeasureDCVoltage'),
        step(7, '80', 'DONE_LED Kontrolü Yanıyor', s3, 'Message Popup', tip='MessagePopup'),
        step(8, '80', 'DONE_LED Kontrolü Sönük', s3, 'Message Popup', tip='MessagePopup')]
    return sch, {'steps': steps}


def large_card(blocks=12):
    """1500 malzeme, 312 test: girdi butcesini sinamak icin."""
    parts, rails, steps = [], [], []
    role = 'Bu bloktaki besleme hattının görevini ve bağlı yükleri açıklayan rol metni. ' * 3
    for b in range(blocks):
        blk, rail = 'B%02d' % b, '/PWR_%dV%d' % (b + 1, b)
        parts.append(comp('U%d' % (100 + b), 'Regulator', {'1': '/PWR_IN', '2': 'GND', '3': rail},
                          role, blk, 'ic'))
        for i in range(4):
            pins = {str(p): 'GND' if p % 5 == 0 else rail if p % 5 == 1 else
                    '/SIG_%d_%d' % (b, (i * 13 + p) % 50) for p in range(1, 65)}
            parts.append(comp('U%d' % (200 + b * 10 + i), 'IC', pins, role, blk, 'ic'))
        for i in range(50):
            pins = {'1': rail if i % 3 == 0 else '/SIG_%d_%d' % (b, (i + 7) % 50),
                    '2': '/SIG_%d_%d' % (b, i)}
            parts.append(comp('R%d' % (1000 + b * 100 + i), 'Resistor', pins, 'Seri direnç', blk))
        for i in range(70):
            parts.append(comp('C%d' % (1000 + b * 100 + i), 'Capacitor', {'1': rail, '2': 'GND'},
                              'Dekuplaj kondansatörü', blk))
        rails.append((rail, b + 1.0, ['U%d.3' % (100 + b)]))
    sch = schematic(parts, rails)
    sch['blocks'] = [{'block_id': 'B%02d' % b, 'name': 'Blok %d' % b, 'kind': 'power',
                      'function': 'Blok işlevini anlatan metin. ' * 25, 'summary': 'Özet. ' * 40,
                      'components': [c['refdes'] for c in parts if c['block_id'] == 'B%02d' % b]}
                     for b in range(blocks)]
    names = ['%d. Grup %d Testleri' % ((g + 1) * 1000, g) for g in range(blocks)]
    for g, seq in enumerate(names):
        steps.append(step(len(steps), str((g + 1) * 1000), 'Grup %d Testleri' % g, 'MainSequence',
                          'Call %s in <Current File>' % seq, call=seq, file='<Current File>'))
    for g, seq in enumerate(names):
        for i in range(25):
            steps.append(step(len(steps), None, 'PS%d Röle Ayarla %d' % (i % 3 + 1, i), seq,
                              'Call SetRelay in RLY.seq'))
            rail = 'PWR_%dV%d' % ((g + 1, g) if i % 2 else (1, 0))
            steps.append(step(len(steps), str((g + 1) * 1000 + i + 1),
                              '%s Gerilim Testi Nokta %d' % (rail, i), seq,
                              nlt('0.9 <= x <= 1.1', 'V'), lim(.9, 1.1, 'V'), 'MeasureDCVoltage'))
    return sch, {'steps': steps}


CARDS = {'PWR-A': power_card, 'DIG-B': digital_card}


def act(desc, call='', file='', tip='Action', precond=None, mode=None, **params):
    """Sirasi ve sekansi flow() ile verilen numarasiz adim."""
    s = step(0, None, desc, '', 'Call %s in %s' % (call, file) if call else '', call=call or None,
             file=file, tip=tip, precond=precond)
    if params:
        s['module']['parametreler'] = [{'ad': k, 'deger': v} for k, v in params.items()]
    if mode:
        s['ozellikler']['Mode'] = mode
    return s


def volt(sid, desc='+5V Gerilim Testi'):
    return step(0, sid, desc, '', nlt('4.9 <= x <= 5.1', 'V'), lim(4.9, 5.1, 'V'), 'MeasureDCVoltage')


def call(name, sid=None, desc=None):
    return step(0, sid, desc or name, '', 'Call %s in <Current File>' % name, call=name,
                file='<Current File>', tip='SequenceCall')


def flow(*main, **subs):
    """Ana sekans ve alt sekanslar (adlari anahtar sozcuk) -> test akisi."""
    rows = []
    for name, steps in [('MainSequence', main)] + list(subs.items()):
        for s in steps:
            rows.append(dict(s, order=len(rows), sekans_adi=name, uid='ID#:F%04d' % len(rows)))
    return {'steps': rows}


def bench_flow(groups=20, per_group=14):
    """Uzun duzenek akisi: kaynak, uretec, role, DIO, kod, elle anahtar; ayarlar cok geride kalir."""
    subs, main = {}, [act('PS1 5V 0.5A Ayarla', 'SetVoltage', 'PS1.seq'),
                      act('PS1 Çıkış Aç', 'SetOutput', 'PS1.seq', state='True'),
                      act('AWG1 1 kHz Sinüs Ayarla', 'Configure', 'AWG1.seq'),
                      act('AWG1 Çıkışını Aç', 'OutputOn', 'AWG1.seq'),
                      act('FPGA Yazılım Silme', 'EraseFpga', 'JTAG.seq')]
    for g in range(groups):
        name, rows = 'Grup%02d' % g, []
        for t in range(per_group):
            rows += [act('RLY%d ile AWG1 Bağla' % (t % 6 + 1), 'CloseRelay', 'RLY.seq'),
                     act('Fikstür Ayarı %d-%d' % (g, t), 'RunStep%d' % t, 'Station.seq', deger='%d' % (g * t)),
                     act("SW%d anahtarını ON konumuna alın" % (g * per_group + t), tip='MessagePopup'),
                     volt(str((g + 1) * 1000 + t + 1), '+5V Gerilim Testi Nokta %d' % t),
                     act('RLY%d Kapat' % (t % 6 + 1), 'OpenRelay', 'RLY.seq')]
        subs[name] = rows
        main.append(call(name, str((g + 1) * 1000)))
    return flow(*main, **subs)
