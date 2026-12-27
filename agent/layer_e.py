# -*- coding: utf-8 -*-
"""Uyumluluk katmani: eski `layer_e` adi -> `block_controller` (KOŞUM-24/24B).

Yeni kod dogrudan `agent/block_controller.py` kullanmalidir. Bu dosya eski
importlar ve `--layer-e` aliskanligi icin ince bir yonlendirmedir.
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_AGENT = os.path.join(_ROOT, 'agent')
if _AGENT not in sys.path:
    sys.path.insert(0, _AGENT)

import block_controller as _bc  # noqa: E402
from block_controller import *  # noqa: E402,F401,F403

audit_card = _bc.audit_card
audit_chunk = _bc.audit_chunk
families = _bc.families
audit_legacy_chunks = _bc.audit_legacy_chunks
OUT = _bc.OUT
LEGACY_OUT = _bc.LEGACY_OUT


if __name__ == '__main__':
    _bc.main()
