# -*- coding: utf-8 -*-
"""DEMO-02 (90000002) yapay kartini uretir: python tools/uret_demo02.py

Tamamen yapaydir; gercek bir karti, sartnameyi veya test programini temsil etmez. Guc kaynagi,
role, sinyal ureteci, elektronik yuk, DIO, elle switch ve FPGA yazilim yukleme/silme adimlariyla
uzun bir akisi sinamak icindir. Dogru cevaplar da ayni kaynaktan uretilir:
agent/golden/90000002.json (analiz) ve agent/golden/90000002_durum.json (test anindaki durum).
"""
import copy
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARD = '90000002'
SEQ = '90000002_demo.seq'
MAIN = 'MainSequence'
parts, blocks, steps, golden, durum = [], [], [], {}, {}


# ---- sema ----
def block(bid, name, kind, function, rails, inputs=(), outputs=()):
    blocks.append({'block_id': bid, 'name': name, 'kind': kind, 'function': function,
                   'components': [], 'supply_rails': list(rails), 'ground': ['GND'],
                   'interfaces': {'inputs': list(inputs), 'outputs': list(outputs), 'control': [],
                                  'unknown': []},
                   'summary': function.split('. ')[0], 'signal_flow': ''})


def part(ref, typ, value, role, category='passive', **pins):
    blocks[-1]['components'].append(ref)
    parts.append({'refdes': ref, 'block_id': blocks[-1]['block_id'], 'category': category,
                  'category_source': 'code', 'type': typ, 'type_source': 'netlist',
                  'mpn': None, 'manufacturer': None, 'description': '%s %s (yapay)' % (typ, value),
                  'value': value, 'value_source': 'bom', 'populated': True, 'dnp_note': None,
                  'datasheet_status': 'missing', 'datasheet_file': None, 'role': role,
                  'pins': [{'pin': k.lstrip('p'), 'net': v} for k, v in pins.items()]})


def caps(rail, *refs):
    for r in refs:
        part(r, 'Capacitor', '10uF', '%s dekuplaj kondansatörü' % rail, p1=rail, p2='GND')


def build_schematic():
    block('B01', 'Giriş Koruma', 'power', 'J1 konnektöründen gelen /28V_IN, F1 sigortası ile '
          '/28V_F hattına, D1 ters polarite diyodu ile /28V rayına ulaşır. D2 aşırı gerilimi kırpar.',
          ['/28V_IN', '/28V_F', '/28V'], ['/28V_IN'], ['/28V'])
    part('J1', 'Connector', '4 pin', 'Güç giriş konnektörü', 'connector', p1='/28V_IN',
         p2='/28V_IN', p3='GND', p4='GND')
    part('F1', 'Fuse', '3A', 'Giriş sigortası', p1='/28V_IN', p2='/28V_F')
    part('D1', 'Diode', '60V 5A', 'Ters polarite koruma diyodu', p1='/28V_F', p2='/28V')
    part('D2', 'Diode', 'TVS 33V', 'Aşırı gerilim kırpma diyodu', p1='GND', p2='/28V')
    caps('/28V', 'C1', 'C2')
    block('B02', '5 V Regülatör', 'power', 'U1 anahtarlamalı regülatörü /28V rayından L1 üzerinden '
          '/5V üretir. R1 ve R2 çıkış bölücüsüdür. /PG_5V, 5 V hazır olunca yükselir; R3 ile '
          '/3V3 hattına çekilidir.', ['/28V', '/5V'], ['/28V'], ['/5V', '/PG_5V'])
    part('U1', 'Regulator', '5V buck', '5 V anahtarlamalı regülatör', 'ic', p1='/28V', p2='GND',
         p3='/SW_5V', p4='/FB_5V', p5='/PG_5V')
    part('L1', 'Inductor', '10uH', '5 V çıkış bobini', p1='/SW_5V', p2='/5V')
    part('R1', 'Resistor', '52.3k', '5 V geri besleme üst direnci', p1='/5V', p2='/FB_5V')
    part('R2', 'Resistor', '10k', '5 V geri besleme alt direnci', p1='/FB_5V', p2='GND')
    part('R3', 'Resistor', '10k', '/PG_5V pull-up direnci', p1='/3V3', p2='/PG_5V')
    part('R4', 'Resistor', '1k', 'Güç LED seri direnci', p1='/5V', p2='/LED_PWR')
    part('D3', 'LED', 'yeşil', 'Güç göstergesi LED (PWR_LED)', p1='/LED_PWR', p2='GND')
    caps('/5V', 'C3', 'C4', 'C5')
    block('B03', '3.3 V Regülatör', 'power', 'U2 anahtarlamalı regülatörü /5V rayından L2 '
          'üzerinden /3V3 üretir. Sürekli etkindir.', ['/5V', '/3V3'], ['/5V'], ['/3V3'])
    part('U2', 'Regulator', '3.3V buck', '3.3 V anahtarlamalı regülatör', 'ic', p1='/5V', p2='GND',
         p3='/SW_3V3', p4='/3V3')
    part('L2', 'Inductor', '4.7uH', '3.3 V çıkış bobini', p1='/SW_3V3', p2='/3V3')
    caps('/3V3', 'C6', 'C7', 'C8')
    block('B04', '1.0 V Çekirdek Regülatörü', 'power', 'U3 doğrusal regülatörü /3V3 rayından '
          'FPGA çekirdeği için /1V0 üretir. Etkinleştirmesi /PG_5V sinyalidir.',
          ['/3V3', '/1V0'], ['/3V3', '/PG_5V'], ['/1V0'])
    part('U3', 'Regulator', '1.0V LDO', '1.0 V doğrusal regülatör', 'ic', p1='/3V3', p2='GND',
         p3='/PG_5V', p4='/1V0')
    caps('/1V0', 'C9', 'C10')
    block('B05', 'FPGA', 'digital', 'U4 FPGA /1V0 ve /3V3 ile çalışır, JTAG ile programlanır. '
          'Yazılım yüklüyken /DONE yüksektir ve Q1 üzerinden D4 LED yanar; yazılım silinince '
          '/DONE düşer. Yapılandırma belleği uçucudur; besleme kesilince yazılım kaybolur. '
          'Yazılım yokken çıkışları yüksek empedanstır.', ['/1V0', '/3V3'],
          ['/CLK_50M'], ['/OUT_EN', '/TX_TTL', '/DONE'])
    part('U4', 'FPGA', 'FPGA', 'Kart denetleyicisi FPGA', 'ic', A1='/1V0', A2='/3V3', A3='GND',
         B1='/CLK_50M', B2='/DONE', C1='/TX_TTL', C2='/RX_TTL', D1='/SPI_CLK', D2='/SPI_MISO',
         E1='/OUT_EN', E2='/DIN1', E3='/CFG_MODE', E4='/DIN2', F1='/I2C_SCL', F2='/I2C_SDA',
         G1='/JTAG_TCK', G2='/JTAG_TDI', G3='/JTAG_TDO', G4='/JTAG_TMS')
    part('J5', 'Connector', '6 pin', 'JTAG konnektörü', 'connector', p1='/JTAG_TCK',
         p2='/JTAG_TDI', p3='/JTAG_TDO', p4='/JTAG_TMS', p5='/3V3', p6='GND')
    part('Q1', 'Transistor', 'NPN', 'DONE LED sürücü transistörü', p1='/DONE', p2='GND',
         p3='/LED_DONE')
    part('D4', 'LED', 'mavi', 'Yazılım yüklü göstergesi LED (DONE_LED)', p1='/LED_DONE_A',
         p2='/LED_DONE')
    part('R5', 'Resistor', '470R', 'DONE LED seri direnci', p1='/3V3', p2='/LED_DONE_A')
    block('B06', '50 MHz Saat', 'digital', 'X1 osilatörü R6 seri direnci üzerinden /CLK_50M '
          'saatini FPGA\'ya verir. X1 yazılımdan bağımsız, /3V3 varken çalışır.', ['/3V3'], [],
          ['/CLK_50M'])
    part('X1', 'Oscillator', '50 MHz', 'Saat osilatörü', 'ic', p1='/3V3', p2='GND', p3='/CLK_SRC')
    part('R6', 'Resistor', '33R', 'Saat seri sonlandırma direnci', p1='/CLK_SRC', p2='/CLK_50M')
    block('B07', 'RS422 Arayüzü', 'digital', 'U5 alıcı-vericisi FPGA\'nın /TX_TTL sinyalini '
          '/RS422_TXP ve /RS422_TXN çiftine çevirir, /RS422_RXP ve /RS422_RXN çiftini /RX_TTL '
          'olarak geri verir. R7 alıcı sonlandırmasıdır.', ['/3V3'], ['/TX_TTL', '/RS422_RXP'],
          ['/RS422_TXP', '/RS422_TXN', '/RX_TTL'])
    part('U5', 'Transceiver', 'RS422', 'RS422 alıcı-verici', 'ic', p1='/3V3', p2='GND',
         p3='/TX_TTL', p4='/RX_TTL', p5='/RS422_TXP', p6='/RS422_TXN', p7='/RS422_RXP',
         p8='/RS422_RXN')
    part('R7', 'Resistor', '120R', 'RS422 alıcı sonlandırma direnci', p1='/RS422_RXP',
         p2='/RS422_RXN')
    part('J2', 'Connector', '5 pin', 'RS422 konnektörü', 'connector', p1='/RS422_TXP',
         p2='/RS422_TXN', p3='/RS422_RXP', p4='/RS422_RXN', p5='GND')
    block('B08', 'Analog Giriş', 'analog', 'J3\'ten gelen /AIN sinyali R8 ve R9 ile 1/2 oranında '
          'bölünür (/AIN_DIV), U6 tamponundan /AIN_BUF olarak U7 ADC\'sine girer. FPGA, ADC\'yi '
          'SPI ile okur; okuma için FPGA yazılımı gerekir.', ['/5V', '/3V3'], ['/AIN'],
          ['/SPI_MISO'])
    part('J3', 'Connector', '2 pin', 'Analog giriş konnektörü', 'connector', p1='/AIN', p2='GND')
    part('R8', 'Resistor', '10k', 'Analog giriş bölücü üst direnci', p1='/AIN', p2='/AIN_DIV')
    part('R9', 'Resistor', '10k', 'Analog giriş bölücü alt direnci', p1='/AIN_DIV', p2='GND')
    part('U6', 'OpAmp', 'tampon', 'Analog giriş tamponu', 'ic', p1='/5V', p2='GND', p3='/AIN_DIV',
         p4='/AIN_BUF')
    part('U7', 'ADC', '12 bit', 'Analog-dijital çevirici', 'ic', p1='/3V3', p2='GND',
         p3='/AIN_BUF', p4='/SPI_CLK', p5='/SPI_MISO')
    block('B09', 'Anahtarlı Çıkış', 'power', 'U8 yük anahtarı, /OUT_EN yüksek olunca /5V rayını '
          '/OUT_5V olarak J4 konnektörüne verir. R10, /OUT_EN hattını yazılım yokken aşağı çeker.',
          ['/5V', '/OUT_5V'], ['/OUT_EN'], ['/OUT_5V'])
    part('U8', 'Load Switch', '2A', 'Çıkış yük anahtarı', 'ic', p1='/5V', p2='GND', p3='/OUT_EN',
         p4='/OUT_5V')
    part('R10', 'Resistor', '100k', '/OUT_EN pull-down direnci', p1='/OUT_EN', p2='GND')
    part('J4', 'Connector', '2 pin', 'Çıkış konnektörü', 'connector', p1='/OUT_5V', p2='GND')
    caps('/OUT_5V', 'C11')
    block('B10', 'Dijital Giriş ve Ayar', 'digital', 'J6\'dan gelen /DIN1_EXT, R11 üzerinden '
          '/DIN1 olarak FPGA\'ya girer; R12 /3V3\'e çeker. /DIN2_EXT aynı biçimde R16 ve R17 ile '
          '/DIN2 olur. SW1 anahtarı ON konumunda /CFG_MODE '
          'hattını GND\'ye bağlar, OFF konumunda R13 hattı /3V3\'e çeker.', ['/3V3'],
          ['/DIN1_EXT', '/DIN2_EXT'], ['/DIN1', '/DIN2', '/CFG_MODE'])
    part('J6', 'Connector', '3 pin', 'Dijital giriş konnektörü', 'connector', p1='/DIN1_EXT',
         p2='GND', p3='/DIN2_EXT')
    part('R11', 'Resistor', '1k', 'Dijital giriş seri direnci', p1='/DIN1_EXT', p2='/DIN1')
    part('R12', 'Resistor', '10k', '/DIN1 pull-up direnci', p1='/3V3', p2='/DIN1')
    part('R16', 'Resistor', '1k', 'İkinci dijital giriş seri direnci', p1='/DIN2_EXT', p2='/DIN2')
    part('R17', 'Resistor', '10k', '/DIN2 pull-up direnci', p1='/3V3', p2='/DIN2')
    part('SW1', 'Switch', 'DIP', 'Elle ayarlanan yapılandırma anahtarı', p1='/CFG_MODE', p2='GND')
    part('R13', 'Resistor', '10k', '/CFG_MODE pull-up direnci', p1='/3V3', p2='/CFG_MODE')
    block('B11', 'Sıcaklık Sensörü', 'digital', 'U9 sıcaklık sensörü I2C ile FPGA\'ya bağlıdır; '
          'okuma için FPGA yazılımı gerekir. R14 ve R15 I2C pull-up dirençleridir.', ['/3V3'], [],
          ['/I2C_SDA'])
    part('U9', 'Sensor', 'I2C', 'Sıcaklık sensörü', 'ic', p1='/3V3', p2='GND', p3='/I2C_SCL',
         p4='/I2C_SDA')
    part('R14', 'Resistor', '4.7k', 'I2C saat pull-up direnci', p1='/3V3', p2='/I2C_SCL')
    part('R15', 'Resistor', '4.7k', 'I2C veri pull-up direnci', p1='/3V3', p2='/I2C_SDA')
    block('B12', 'RF Besleme Süzgeci', 'power', 'FB1 ferrit boncuğu /3V3 rayını süzerek U10 '
          'yükseltecinin beslemesi olan ayrı /3V3_RF hattını oluşturur.', ['/3V3', '/3V3_RF'],
          ['/3V3'], ['/3V3_RF'])
    part('FB1', 'FerriteBead', '120R', 'RF besleme ferrit boncuğu', p1='/3V3', p2='/3V3_RF')
    caps('/3V3_RF', 'C12')
    part('U10', 'Amplifier', 'RF', 'RF yükselteç', 'ic', p1='/3V3_RF', p2='GND')
    rails = [('/28V', 28.0, '±10%', '/28V_IN -> F1 -> /28V_F -> D1', ['U1.1'], ['B01', 'B02']),
             ('/5V', 5.0, '±4%', 'U1 + L1 (giriş /28V)', ['U2.1', 'U6.1', 'U8.1'],
              ['B03', 'B08', 'B09']),
             ('/3V3', 3.3, '±3%', 'U2 + L2 (giriş /5V)',
              ['U3.1', 'U4.A2', 'X1.1', 'U5.1', 'U7.1', 'U9.1'],
              ['B04', 'B05', 'B06', 'B07', 'B08', 'B10', 'B11']),
             ('/3V3_RF', 3.3, '±5%', '/3V3 -> FB1', ['U10.1'], ['B12']),
             ('/1V0', 1.0, '±3%', 'U3 (giriş /3V3, etkinleştirme /PG_5V)', ['U4.A1'], ['B05'])]
    hint = lambda b, s, c, o: {'symptom': s, 'possible_causes': c, 'check_order': o,  # noqa: E731
                               'basis': 'inferred', 'block_id': b}
    return {
        'schema_version': '1.0',
        'meta': {'generated_at': '2026-12-27T00:00:00', 'board_name': 'DEMO-02 (YAPAY)',
                 'component_count': len(parts), 'dnp_count': 0,
                 'model': {'id': 'synthetic-demo', 'name': 'Synthetic DEMO-02', 'role': 'synthetic'},
                 'blocks_ok': len(blocks), 'blocks_total': len(blocks), 'complete': True,
                 'scoring_mode': 'synthetic'},
        'board_summary': {
            'executive': 'DEMO-02 tamamen yapay bir karttır; 28 V girişten 5 V, 3.3 V ve 1.0 V '
                         'üretir, FPGA ile RS422, analog giriş, anahtarlı çıkış ve sıcaklık '
                         'sensörünü yönetir.',
            'power_architecture': '/28V -> /5V -> /3V3 -> /1V0.',
            'risks': 'Gerçek bir kartın şemasını temsil etmez.', 'written_by': 'synthetic-generator'},
        'verified_rails': [{'net': n, 'type': 'positive_supply', 'nominal_voltage': v,
                            'ground_kind': None, 'ic_count': len(pins), 'ic_pins': pins,
                            'detected_by': ['synthetic'], 'user_confirmed': True, 'warning': None}
                           for n, v, _t, _s, pins, _b in rails],
        'blocks': blocks, 'components': parts, 'discrepancies': [],
        'test_knowledge': {
            'power_tree': [{'rail': n, 'source': s, 'expected_voltage': v, 'tolerance': t,
                            'feeds_blocks': b} for n, v, t, s, _p, b in rails],
            'expected_measurements': [
                {'net': n, 'condition': 'Kart beslenir', 'expected': 'DC %.1f V %s' % (v, t),
                 'basis': 'verified_rail', 'block_id': b[0]} for n, v, t, _s, _p, b in rails],
            'fault_hints': [
                hint('B01', '/28V yok veya düşük', ['F1 açık devre', 'D1 bozuk', 'D2 kısa devre'],
                     ['/28V_IN ölç', '/28V_F ölç', '/28V ölç']),
                hint('B02', '/5V yok', ['U1 arızalı', 'L1 açık devre', 'C3-C5 kısa devre'],
                     ['/28V ölç', '/5V-GND direncini enerjisiz ölç']),
                hint('B05', 'Yazılım yüklüyken /DONE düşük',
                     ['/1V0 yok', 'JTAG bağlantısı', 'U4 arızalı'], ['/1V0 ölç', '/3V3 ölç']),
                hint('B09', '/OUT_5V yok', ['/OUT_EN düşük', 'U8 arızalı', '/OUT_5V kısa devre'],
                     ['/OUT_EN ölç', '/5V ölç', '/OUT_5V-GND direncini enerjisiz ölç'])],
            'inaccessible_critical_nets': [], 'dnp_impact': [], 'test_points': [],
            'dc_operating_points': [
                {'net': '/OUT_EN', 'voltage': 0.0, 'basis': 'R10 pull-down, FPGA yazılımı yokken'}],
            'test_access': []},
        'uncertainties': []}


# ---- test akisi; `st` akista o ana kadarki gercek durumdur ----
st = {'fpga_yazilimi': 'yok', 'guc': {}, 'roleler': {}, 'sinyal': {}, 'dio': {}, 'yuk': {},
      'anahtar': {'SW1': 'bilinmiyor'}, 'belirsiz': []}
where = MAIN


def add(sid, desc, tip, text, call=None, file=None, limit=None, params=(), ds=None, grup='Main'):
    n = len(steps)
    uid = 'ID#:DEMO2%04d' % n
    module = None
    if call:
        module = {'adaptor': 'Sequence', 'dosya_yolu': file, 'sekans': call, 'dll': None,
                  'fonksiyon': None, 'parametre_kaynagi': 'SData.ActualArgs',
                  'parametreler': [{'ad': k, 'deger': str(v)} for k, v in params]}
    steps.append({
        'order': n, 'grup': grup, 'step_id': sid, 'numara_tipi': 'ana' if sid else None,
        'is_numbered': bool(sid), 'description': desc, 'aciklama_metni': text,
        'is_group_header': False, 'uid': uid, 'tip': tip, 'module': module,
        'ayarlar': {'on_kosul': None, 'ifade': None, 'veri_kaynagi': ds, 'durum_ifadesi': None,
                    'on_ifade': None, 'son_ifade': None, 'dongu_tipi': None, 'gecerse': None,
                    'kalirsa': None},
        'ozellikler': {'Id': uid, 'Mode': 'Normal', 'PassAct': 'Next', 'FailAct': 'Next',
                       'LoopType': 'NoLooping', 'PrecondIntExe': 0, 'Requirements.Links': []},
        'limit': limit, 'calls_subsequence': {'dosya': file, 'sekans': call} if call else None,
        'subsequence': None, 'text': 'Adim: %s  Tip: %s' % (desc, tip), 'sekans_adi': where})


def action(desc, file, call, *params, **change):
    """Numarasiz cihaz adimi; `change` kart durumunu degistirir."""
    args = ', '.join('%s=%s' % p for p in params)
    add(None, desc, 'Action', 'Call %s in %s%s' % (call, file, ' (%s)' % args if args else ''),
        call, file, params=params)
    for k, v in change.items():
        if isinstance(v, dict):
            st[k].update(v)
        else:
            st[k] = v


def record(sid, refs, terms, mode=None, value=None, unit=None, forbidden=()):
    durum[sid] = copy.deepcopy(st)
    if mode:
        golden[sid] = {'mode': mode, 'q4_refs': refs, 'q5_terms': terms,
                       'forbidden': list(forbidden)}
        if value:
            golden[sid].update(value=list(value), unit=unit)


def measure(sid, desc, lo, hi, unit, call, refs, terms, mode, file='DMM_MUX1.seq', field=None,
            forbidden=(), params=()):
    flo, fhi = field or (lo, hi)
    add(sid, desc, 'NumericLimitTest', 'Numeric Limit Test, %s <= x <= %s, %s, Call %s in %s' % (
        lo, hi, unit, call, file), call, file,
        {'kosullar': [{'operator': '>=', 'value': flo}, {'operator': '<=', 'value': fhi}],
         'alt_sinir': flo, 'ust_sinir': fhi, 'nominal': None, 'karsilastirma': 'GELE',
         'birim': unit, 'sayi_formati': None}, params, 'Step.Result.Value')
    base = {'mA': 1e-3, 'MHz': 1e6}.get(unit, 1)
    record(sid, refs, terms, mode, (round(lo * base, 9), round(hi * base, 9)),
           {'mA': 'A', 'MHz': 'Hz', 'Ohm': 'ohm'}.get(unit, unit), forbidden)


def led(sid, desc, on, refs, terms):
    add(sid, desc, 'MessagePopup', 'Message Popup, %s? Düğmeler: YANIYOR, YANMIYOR' % desc,
        ds='Locals.buttonStatus == %d' % (1 if on else 2))
    record(sid, refs, terms, 'led')


def flow(tip, desc, expr=''):
    add(None, desc, tip, expr)
    if expr:
        steps[-1]['ayarlar']['ifade'] = expr


def unsure(note):
    st['belirsiz'].append(note)


def manual(desc, **anahtar):
    add(None, desc, 'MessagePopup', 'Message Popup, %s' % desc)
    st['anahtar'].update(anahtar)


def group(sid, name, body):
    global where
    seq = '%s. %s' % (sid, name)
    add(sid, name, 'PassFailTest', 'Pass/Fail Test,  Call %s in <Current File>' % seq, seq, SEQ)
    record(sid, [], [])
    where = seq
    body()
    where = MAIN


def g1000():
    nop = ('ripple', 'enerjili ölçüm')
    ohm = lambda sid, net, lo, hi, refs: measure(  # noqa: E731
        sid, '%s-GND Kısa Devre Direnç Kontrolü' % net, lo, hi, 'Ohm', 'MeasureResistance', refs,
        ['/' + net], 'unpowered_resistance', forbidden=nop)
    ohm('1001', '28V', 5000, 1000000, ['D2', 'U1', 'C1'])
    ohm('1002', '5V', 500, 100000, ['U2', 'C3', 'U8'])
    ohm('1003', '3V3', 300, 100000, ['U3', 'U4', 'C6'])
    ohm('1004', '1V0', 20, 10000, ['U4', 'C9', 'U3'])


def g2000():
    action('K1 Güç Rölesini Bağla', 'RLY1.seq', 'CloseRelay', ('Relay', 'K1'),
           roleler={'K1': 'bağlı'})
    action('PS1 28 V Ayarla ve Çıkışı Aç', 'PS1.seq', 'SetVoltage', ('Voltage', '28'),
           ('CurrentLimit', '2'), ('Output', 'ON'), guc={'PS1': '28 V, 2 A sınır, açık'})
    volt = lambda sid, net, lo, hi, refs, terms: measure(  # noqa: E731
        sid, '%s Gerilim Testi' % net, lo, hi, 'V', 'MeasureDCVoltage', refs, terms, 'voltage')
    # Akis sonuna kadar kapatilmaz: cok sonraki testlerde de surer.
    action('AWG1 100 Hz 1 Vpp Kare Dalga Uygula', 'AWG1.seq', 'SetWaveform', ('Shape', 'SQUARE'),
           ('Frequency', '100'), ('Amplitude', '1'), ('Output', 'ON'),
           sinyal={'AWG1': '100 Hz 1 Vpp kare, açık'})
    # Sahada "roleyi kapat" baglantiyi kurar, "roleyi ac" keser.
    action('AWG1 Rölesini Kapat', 'RLY1.seq', 'CloseRelay', ('Relay', 'K7'),
           roleler={'K7': 'bağlı'})
    # Ad "kes", cagri "bagla" der; ikisi celisir.
    action('Tetik Rölesini Aç', 'RLY1.seq', 'CloseRelay', ('Relay', 'K8'),
           roleler={'K8': 'belirsiz'})
    unsure('K8 (tetik): adım adı "Aç" (bağlantıyı kes), çağrı CloseRelay (bağla)')
    volt('2001', '28V', 26, 29, ['F1', 'D1'], ['F1', 'D1'])
    measure('2002', '28V_IN Giriş Akım Testi (Yazılımsız)', 50, 150, 'mA', 'ReadOutputCurrent',
            ['U1'], ['/28V'], 'current', 'PS1.seq')
    volt('2003', '5V', 4.8, 5.2, ['U1', 'L1'], ['U1', '/28V'])
    volt('2004', '3V3', 3.2, 3.4, ['U2', 'L2'], ['U2', '/5V'])
    # Yaniltici komsu: adi 3V3 testine benzer, hatti ve bandi baskadir.
    volt('2008', '3V3_RF', 3.1, 3.4, ['FB1', 'U10'], ['FB1', '/3V3'])
    volt('2005', '1V0', 0.97, 1.03, ['U3', 'U4'], ['U3', '/3V3'])
    volt('2006', 'PG_5V', 3.0, 3.4, ['U1', 'R3'], ['R3'])
    led('2007', 'PWR_LED Yanıyor Kontrolü', True, ['D3', 'R4'], ['/5V'])


def g3000():
    led('3001', 'DONE_LED Sönük Kontrolü (Yazılım Yok)', False, ['D4', 'Q1'], ['/DONE'])
    measure('3002', 'OUT_EN Gerilim Testi (Yazılım Yok)', 0, 0.4, 'V', 'MeasureDCVoltage',
            ['R10', 'U4'], ['R10'], 'voltage')


def g4000():
    action('FPGA Test Yazılımı Yükle', 'JTAG1.seq', 'LoadFpga', ('File', 'TEST_FW.bit'),
           fpga_yazilimi='TEST_FW')
    led('4001', 'DONE_LED Yanıyor Kontrolü', True, ['D4', 'Q1', 'U4'], ['/DONE'])
    measure('4002', 'CLK_50M Frekans Testi', 49.99, 50.01, 'MHz', 'MeasureFrequency',
            ['X1', 'R6'], ['X1', '/3V3'], 'freq', 'OSC1.seq')
    measure('4003', '28V_IN Giriş Akım Testi (Yazılım Yüklü)', 200, 400, 'mA',
            'ReadOutputCurrent', ['U4', 'U1'], ['U4'], 'current', 'PS1.seq')


    action('PS1 Çıkışını Kapat', 'PS1.seq', 'SetOutput', ('Output', 'OFF'), guc={'PS1': 'kapalı'})
    action('PS1 Çıkışını Yeniden Aç', 'PS1.seq', 'SetOutput', ('Output', 'ON'),
           guc={'PS1': '28 V, 2 A sınır, açık'}, fpga_yazilimi='yok')
    led('4004', 'DONE_LED Sönük Kontrolü (Güç Kesilip Verildi)', False, ['D4', 'Q1', 'U4'],
        ['/DONE'])
    action('FPGA Test Yazılımı Yükle', 'JTAG1.seq', 'LoadFpga', ('File', 'TEST_FW.bit'),
           fpga_yazilimi='TEST_FW')


def g5000():
    measure('5001', 'RS422_TXP Verici Gerilim Testi', 2.0, 3.6, 'V', 'MeasureDCVoltage',
            ['U5', 'U4'], ['U5', '/TX_TTL'], 'voltage')
    action('K2 RS422 Geri Döngü Rölesini Bağla', 'RLY1.seq', 'CloseRelay', ('Relay', 'K2'),
           roleler={'K2': 'bağlı'})
    measure('5002', 'RS422_RXP Geri Döngü Hata Sayısı Testi', 0, 0, '', 'ReadErrorCount',
            ['U5', 'R7', 'J2'], ['U5'], 'other', 'UART1.seq')
    action('K2 RS422 Geri Döngü Rölesini Ayır', 'RLY1.seq', 'OpenRelay', ('Relay', 'K2'),
           roleler={'K2': 'ayrık'})
    measure('5003', 'U9 Sıcaklık Okuma Testi', 15, 45, 'C', 'ReadTemperature', ['U9'],
            ['/3V3', '/I2C_SDA'], 'temp', 'UART1.seq')


    global where
    seq = 'RS422 Kısa Devre Alt Sekansı'
    before = copy.deepcopy(st)
    st['roleler']['K4'] = 'bağlı'          # olcum anindaki durum
    measure('5004', 'RS422_TXN Kısa Devre Akım Testi', 20, 250, 'mA', seq, ['U5'], ['U5'],
            'current', SEQ)
    st.clear()
    st.update(before)
    outer, where = where, seq
    # Role yalniz parametreyle secilir, adi soylemez.
    action('Röle Ayarla', 'RLY1.seq', 'SetRelay', ('Relay', 'K4'), ('State', 'CLOSE'),
           roleler={'K4': 'bağlı'})
    action('Akımı Oku', 'DMM_MUX1.seq', 'MeasureDCCurrent')
    action('Röle Ayarla', 'RLY1.seq', 'SetRelay', ('Relay', 'K4'), ('State', 'OPEN'),
           roleler={'K4': 'ayrık'})
    where = outer
    # Akis sonuna kadar 24 V kalir; kartin nominali 28 V'tur.
    action('PS1 24 V Ayarla', 'PS1.seq', 'SetVoltage', ('Voltage', '24'), ('CurrentLimit', '2'),
           ('Output', 'ON'), guc={'PS1': '24 V, 2 A sınır, açık'})


def g6000():
    action('K3 Analog Giriş Rölesini Kapat', 'RLY1.seq', 'CloseRelay', ('Relay', 'K3'),
           roleler={'K3': 'bağlı'})
    action('SG1 1 kHz 2 Vpp Sinüs Uygula', 'SG1.seq', 'SetWaveform', ('Shape', 'SINE'),
           ('Frequency', '1000'), ('Amplitude', '2'), ('Output', 'ON'),
           sinyal={'SG1': '1 kHz 2 Vpp sinüs, açık'})
    measure('6001', 'AIN_BUF Tepe Gerilimi Testi', 0.95, 1.05, 'V', 'MeasurePeakToPeak',
            ['U6', 'R8', 'R9'], ['/AIN_DIV'], 'voltage', 'OSC1.seq')
    action('K3 Analog Giriş Rölesini Aç', 'RLY1.seq', 'OpenRelay', ('Relay', 'K3'),
           roleler={'K3': 'ayrık'})
    # Uretec calisir ama role ayriktir: sinyal karta ulasmaz.
    measure('6003', 'AIN_BUF Girişsiz Tepe Gerilimi Testi', 0, 0.05, 'V', 'MeasurePeakToPeak',
            ['U6', 'R9'], ['/AIN_DIV'], 'voltage', 'OSC1.seq')
    action('K3 Analog Giriş Rölesini Kapat', 'RLY1.seq', 'CloseRelay', ('Relay', 'K3'),
           roleler={'K3': 'bağlı'})
    action('SG1 Çıkışını Kapat', 'SG1.seq', 'SetOutput', ('Output', 'OFF'),
           sinyal={'SG1': 'kapalı'})
    action('PS2 4 V Ayarla ve Çıkışı Aç', 'PS2.seq', 'SetVoltage', ('Voltage', '4'),
           ('CurrentLimit', '0.1'), ('Output', 'ON'), guc={'PS2': '4 V, 0.1 A sınır, açık'})
    # Aciklama ile limit alani bilerek celisir (2.02 / 2.2).
    measure('6002', 'AIN ADC Okuma Testi', 1.98, 2.02, 'V', 'ReadAdc', ['U7', 'U6', 'R8'],
            ['U7', '/AIN_BUF'], 'timing_adc', 'UART1.seq', field=(1.98, 2.2))
    action('PS2 Çıkışını Kapat', 'PS2.seq', 'SetOutput', ('Output', 'OFF'),
           guc={'PS2': 'kapalı'})
    action('K3 Analog Giriş Rölesini Aç', 'RLY1.seq', 'OpenRelay', ('Relay', 'K3'),
           roleler={'K3': 'ayrık'})


def g7000():
    flow('NI_Flow_For', 'For', 'Locals.i = 0; Locals.i < 2; Locals.i += 1')
    action('DIN Tarama Rölesini Bağla', 'RLY1.seq', 'CloseRelay', ('Relay', 'Locals.Role[Locals.i]'))
    action('DIN Tarama Rölesini Ayır', 'RLY1.seq', 'OpenRelay', ('Relay', 'Locals.Role[Locals.i]'))
    flow('NI_Flow_End', 'End')
    unsure('DIN tarama rölesi: numara Locals.Role[Locals.i] ile çalışırken seçilir; döngü '
           'sonunda ayrıktır')
    # Adindan ve cagrisindan ne yaptigi anlasilmaz.
    action('Hazırlık 17', 'HELPER.seq', 'DoStep17')
    unsure('Hazırlık 17 (HELPER.seq, DoStep17): hangi cihazı değiştirdiği akıştan anlaşılmaz')
    dio = lambda v, n=0: action(  # noqa: E731
        'DIO1 Kanal %d Çıkışını %s Yap' % (n, v), 'DIO1.seq', 'WriteLine', ('Line', n),
        ('Value', v), dio={'DIO1.%d (/DIN%d_EXT)' % (n, n + 1): v})
    volt = lambda sid, d, lo, hi, refs, terms: measure(  # noqa: E731
        sid, d, lo, hi, 'V', 'MeasureDCVoltage', refs, terms, 'voltage')
    dio('LOW')
    volt('7001', 'DIN1 Düşük Seviye Testi', 0, 0.5, ['R11', 'R12'], ['R11'])
    dio('HIGH')
    volt('7002', 'DIN1 Yüksek Seviye Testi', 3.0, 3.4, ['R11', 'R12'], ['R12'])
    # Yaniltici komsu: DIN1 HIGH iken DIN2 LOW olculur.
    dio('LOW', 1)
    volt('7005', 'DIN2 Düşük Seviye Testi', 0, 0.5, ['R16', 'R17'], ['R16'])
    action('Röleyi Bağla', 'RLY1.seq', 'CloseRelay', ('Relay', 'Locals.SecilenRole'))
    unsure('"Röleyi Bağla" adımı: röle numarası Locals.SecilenRole ile çalışırken belirlenir')
    manual('SW1 anahtarını ON konumuna alın', SW1='ON')
    volt('7003', 'CFG_MODE Düşük Seviye Testi', 0, 0.4, ['SW1', 'R13'], ['SW1'])
    manual('SW1 anahtarını OFF konumuna alın', SW1='OFF')
    volt('7004', 'CFG_MODE Yüksek Seviye Testi', 3.0, 3.4, ['R13', 'SW1'], ['R13'])


def g8000():
    volt = lambda sid, d, lo, hi, refs, terms: measure(  # noqa: E731
        sid, d, lo, hi, 'V', 'MeasureDCVoltage', refs, terms, 'voltage')
    action('FPGA Komutu: OUT_EN Yüksek', 'UART1.seq', 'WriteRegister', ('Register', 'OUT_EN'),
           ('Value', '1'), dio={'OUT_EN': 'HIGH'})
    flow('NI_Flow_If', 'If', 'FileGlobals.FanVar == True')
    action('PS3 12 V Fan Beslemesini Aç', 'PS3.seq', 'SetVoltage', ('Voltage', '12'),
           ('CurrentLimit', '1'), ('Output', 'ON'),
           guc={'PS3': 'koşullu: FileGlobals.FanVar ise 12 V açık, değilse hiç açılmadı'})
    flow('NI_Flow_End', 'End')
    volt('8001', 'OUT_5V Boşta Gerilim Testi', 4.8, 5.2, ['U8'], ['/OUT_EN', '/5V'])
    action('EL1 Elektronik Yükü 0.5 A Ayarla', 'ELOAD1.seq', 'SetLoad', ('Current', '0.5'),
           ('Input', 'ON'), yuk={'EL1': '0.5 A, açık'})
    volt('8002', 'OUT_5V Yük Altında Gerilim Testi', 4.7, 5.2, ['U8'], ['U8', '/5V'])
    action('EL1 Elektronik Yükü Kapat', 'ELOAD1.seq', 'SetLoad', ('Input', 'OFF'),
           yuk={'EL1': 'kapalı'})
    action('FPGA Komutu: OUT_EN Düşük', 'UART1.seq', 'WriteRegister', ('Register', 'OUT_EN'),
           ('Value', '0'), dio={'OUT_EN': 'LOW'})
    volt('8003', 'OUT_5V Kapalı Gerilim Testi', 0, 0.3, ['U8', 'R10'], ['/OUT_EN'])
    volt('8004', '28V Gerilim Testi', 22, 25, ['F1', 'D1'], ['F1', 'D1'])


def g9000():
    action('FPGA Yazılımını Sil', 'JTAG1.seq', 'EraseFpga', fpga_yazilimi='yok')
    st['dio'].pop('OUT_EN')
    action('AWG1 Rölesini Aç', 'RLY1.seq', 'OpenRelay', ('Relay', 'K7'), roleler={'K7': 'ayrık'})
    led('9001', 'DONE_LED Sönük Kontrolü (Silme Sonrası)', False, ['D4', 'Q1'], ['/DONE'])
    measure('9002', '28V_IN Giriş Akım Testi (Silme Sonrası)', 50, 150, 'mA',
            'ReadOutputCurrent', ['U1', 'U4'], ['U4'], 'current', 'PS1.seq')
    action('FPGA Ürün Yazılımı Yükle', 'JTAG1.seq', 'LoadFpga', ('File', 'URUN_FW.bit'),
           fpga_yazilimi='URUN_FW')
    led('9003', 'DONE_LED Yanıyor Kontrolü (Ürün Yazılımı)', True, ['D4', 'Q1', 'U4'], ['/DONE'])
    action('PS1 Çıkışını Kapat', 'PS1.seq', 'SetOutput', ('Output', 'OFF'), guc={'PS1': 'kapalı'})
    action('K1 Güç Rölesini Ayır', 'RLY1.seq', 'OpenRelay', ('Relay', 'K1'), roleler={'K1': 'ayrık'})
    measure('9004', '28V Güç Kesildi Gerilim Testi', 0, 1, 'V', 'MeasureDCVoltage',
            ['C1', 'C2'], ['K1'], 'voltage')


# Analizde gecmesi gereken durum bilgisi: her satirdan en az bir karsilik. Kosudan once yazildi.
SART = {
    '2001': [['28 v'], ['k1']],
    '3001': [['yazılım yok', 'yazılım yüklenme', 'yazılımsız', 'yüklü değil', 'henüz yazılım']],
    '4001': [['test_fw', 'test yazılımı']],
    '4004': [['güç kes', 'besleme kes', 'kesilip', 'yeniden aç', 'kapatılıp'],
             ['uçucu', 'kaybol', 'silin', 'yüklü değil', 'yazılım yok', 'yazılımsız']],
    '5002': [['k2'], ['test_fw', 'test yazılımı']],
    '5004': [['k4'], ['test_fw', 'test yazılımı']],
    '6001': [['sg1'], ['k3'], ['bağlı', 'bağlan'], ['1 khz', '1000 hz']],
    '6002': [['ps2'], ['4 v'], ['k3']],
    '6003': [['sg1'], ['k3'], ['ayrı', 'ayır', 'kesi', 'bağlı değil', 'ulaşma']],
    '7001': [['dio1'], ['low', 'düşük']],
    '7002': [['dio1'], ['high', 'yüksek']],
    '7005': [['dio1'], ['low', 'düşük']],
    '7003': [['sw1'], ['on konum', '(on)', ' on ']],
    '7004': [['sw1'], ['off']],
    '8001': [['out_en'], ['yüksek', 'high']],
    '8002': [['el1', 'elektronik yük'], ['0.5 a']],
    '8003': [['out_en'], ['düşük', 'low']],
    '8004': [['ps1'], ['24 v']],
    '9001': [['sil']],
    '9002': [['sil', 'yazılımsız'], ['24 v']],
    '9003': [['urun_fw', 'ürün yazılımı']],
    '9004': [['ps1'], ['k1'], ['kapa', 'kesi', 'ayrı']]}


# Benzer adli komsunun malzemeleri; bu testin supheli listesinde yer almamali.
YABANCI = {'7001': ['R16', 'R17'], '7002': ['R16', 'R17'], '7005': ['R11', 'R12'],
           '7003': ['R11', 'R12', 'R16', 'R17'], '7004': ['R11', 'R12', 'R16', 'R17'],
           '5001': ['R7'], '5004': ['R7'], '2008': ['U4', 'U5', 'U7', 'U9'],
           '8001': ['EL1', 'U3'], '1002': ['U3', 'U4'], '1003': ['U1', 'C9']}


def main():
    sch = build_schematic()
    add(None, 'Geçme/Kalma Kriterini İlklendir', 'Statement', 'StationGlobals.SeqPass = False\n',
        grup='Setup')
    for sid, name, body in (
            ('1000', 'Enerjisiz Direnç Testleri', g1000), ('2000', 'Besleme Testleri', g2000),
            ('3000', 'Yazılımsız FPGA Testleri', g3000), ('4000', 'Yazılımlı FPGA Testleri', g4000),
            ('5000', 'Haberleşme Testleri', g5000), ('6000', 'Analog Giriş Testleri', g6000),
            ('7000', 'Dijital Giriş Testleri', g7000), ('8000', 'Anahtarlı Çıkış Testleri', g8000),
            ('9000', 'Ürün Yazılımı ve Kapanış Testleri', g9000)):
        group(sid, name, body)
    for sid, rows in SART.items():
        golden[sid]['durum'] = rows
    for sid, refs in YABANCI.items():
        golden[sid]['yabanci'] = refs
    seqs = list(dict.fromkeys(s['sekans_adi'] for s in steps))
    flow = {'source_file': SEQ, 'format': 'TestStand API (COM)', 'kaynak': 'YAPAY',
            'aciklama': 'DEMO-02 yapay test akisi', 'step_count': len(steps),
            'sekanslar': [{'ad': s, 'parametreler': {}, 'locals': {}} for s in seqs], 'steps': steps}
    for path, obj in (('data/analyzedschems/%s_analyzedschems.json', sch),
                      ('data/testseqs/%s_full.json', flow), ('agent/golden/%s.json', golden),
                      ('agent/golden/%s_durum.json', durum)):
        with open(os.path.join(ROOT, path % CARD), 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.write('\n')
    print('%d malzeme, %d adim, %d numarali, %d olcum' % (
        len(parts), len(steps), sum(s['is_numbered'] for s in steps), len(golden)))


if __name__ == '__main__':
    main()
