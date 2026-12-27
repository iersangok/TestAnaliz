# -*- coding: utf-8 -*-
import pytest

import limits


@pytest.mark.parametrize('tok,unit', [
    ('mOhm', 'mohm'), ('MOhm', 'Mohm'), ('Mohm', 'Mohm'), ('milliohm', 'mohm'),
    ('megaohm', 'Mohm'), ('kOhm', 'kohm'), ('KOHM', 'kohm'), ('kΩ', 'kohm'), ('Ω', 'ohm'),
    ('volt', 'V'), ('VDC', 'V'), ('mV', 'mV'), ('MV', 'mV'), ('milliampere', 'mA'), ('mA', 'mA'),
    ('µA', 'uA'), ('uA', 'uA'), ('mhz', 'MHz'), ('MHz', 'MHz'), ('kHz', 'kHz'), ('ms', 'ms'),
    ('°C', 'C'), ('percent', '%'), ('dBm', 'dBm'), ('rpm', 'rpm'), ('', '')])
def test_units(tok, unit):
    assert limits.normalize_unit(tok) == unit


def test_ambiguous_ohm_is_reported():
    assert limits.unit_info('mohm')['note'] and limits.unit_info('MOHM')['note']
    assert not limits.unit_info('mOhm')['note'] and not limits.unit_info('MOhm')['note']


@pytest.mark.parametrize('expr,mode,lo,hi,text', [
    ('4.5 <= x <= 4.785', 'band', 4.5, 4.785, '4.5 - 4.785 V'),
    ('4,5 <= x <= 4,785', 'band', 4.5, 4.785, '4.5 - 4.785 V'),
    ('-5.1 <= x <= -4.9', 'band', -5.1, -4.9, '-5.1 - -4.9 V'),
    ('5 >= x >= 4', 'band', 4, 5, '4 - 5 V'),
    ('0 < x < 3', 'band', 0, 3, '0 < x < 3 V'),
    ('0 <= x <= 1e-05', 'band', 0, 1e-05, '0 - 0.00001 V'),
    ('0 <= x <= 1E-09', 'band', 0, 1e-09, '0 - 1e-09 V'),
    ('x < 30', 'max', None, 30, '< 30 V'), ('x <= 30', 'max', None, 30, '<= 30 V'),
    ('x > 30', 'min', 30, None, '> 30 V'), ('30 <= x', 'min', 30, None, '>= 30 V'),
    ('x == 0x1F', 'eq', 31, 31, '= 31 V'), ('x != 5', 'ne', 5, 5, '!= 5 V'),
    ('x < 1 or x > 5', 'outside', 1, 5, 'x < 1 veya x > 5 V')])
def test_expressions(expr, mode, lo, hi, text):
    f = limits.parse_text('Numeric Limit Test, %s, V, Call M in D.seq' % expr)
    assert (f['mode'], f['lo'], f['hi'], f['symbolic']) == (mode, lo, hi, False)
    assert limits.limit_text(f) == text


@pytest.mark.parametrize('expr', ['PS_Ref[0]*0.98 <= x <= PS_Ref[0]*1.02', 'x <= Locals.Max',
                                  '3*0.98 <= x <= 3*1.02'])
def test_symbolic_is_not_turned_into_numbers(expr):
    f = limits.parse_text('Numeric Limit Test, %s, V, Call M in D.seq' % expr)
    assert f['symbolic'] and f['lo'] is None and f['hi'] is None and f['unit'] == 'V'


def test_thousands_separator_resolved_by_limit_field():
    f = limits.parse_text('Numeric Limit Test, 1,000 <= x <= 2,000, ohm', {'lo': 1000, 'hi': 2000})
    assert (f['lo'], f['hi']) == (1000, 2000)


@pytest.mark.parametrize('rec,mode,lo,hi', [
    ({'alt_sinir': 30, 'karsilastirma': 'LT'}, 'max', None, 30),
    ({'alt_sinir': 30, 'karsilastirma': 'GE'}, 'min', 30, None),
    ({'alt_sinir': 1, 'ust_sinir': 2}, 'band', 1, 2),
    ({'alt_sinir': 1, 'ust_sinir': 2, 'karsilastirma': 'LTGT'}, 'outside', 1, 2),
    ({'kosullar': [{'operator': '>=', 'value': 1}, {'operator': '<=', 'value': 2}]}, 'band', 1, 2)])
def test_structured_fields(rec, mode, lo, hi):
    f = limits.from_fields(rec)
    assert (f['mode'], f['lo'], f['hi']) == (mode, lo, hi)


def test_numbers_reads_ranges_and_exponents():
    assert limits.numbers('2.49–2.51 V') == [2.49, 2.51]
    assert limits.numbers('-5.1 - -4.9 V') == [-5.1, -4.9]
    assert limits.numbers('4,75 V ve 1e-05 A') == [4.75, 1e-05]
