# -*- coding: utf-8 -*-
"""
Kalite dogrulama (deterministik):
  python src_legacy/verify.py --card 90000001 [--report output\\xxx.md]
Kontrol listesi:
  F1  W1 substep id'leri full.json kaynak adimlarinda var mi
  F2  W1 'gates' sayilari kaynak adim (text/limit/aciklama) sayilariyla kesisiyor mu
  X1  Ciktilarda BOM'da olmayan refdes (hallucination tarasi)
  X2  Metindeki "REF pinN" iddialari netlist'te var mi
  X3  Net iddialari (/NAME) netlist'te var mi
  X4  W3 step_id'leri (birlesik dahil) W1 substep id'lerinin alt kumesi mi
  X5  W4 raporu tum gruplari goruyor mu
  X6  W2 substep step_id'leri W1 ile tutarli mi
  X7  W2 tested_pins "N (net)" iddialari netlist pin/net icin dogru mu
"""
import argparse, io, json, os, re, sys
import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Test standi (jig) aygitlari — kart BOM'unda YOKTUR, ciktilarda gormeleri normaldir.
EQUIP_WHITELIST = {
    "PS1", "PS2", "PS3", "PS4", "GENOUT", "GEN1", "GEN2", "OSC1", "OSC2",
    "DMM", "DMM_MUX1", "KTT", "RFMUX", "MULT", "SOURCER", "SMU", "PWR", "SEQ",
    "CH1", "CH2", "CH3", "CH4", "DC", "AC", "VDC", "DCOFF", "PULSE", "SPT", "HCS",
    "NI", "DAQ", "AQ", "AI", "DI", "DO", "AO0", "AO1", "AI0", "AI1",
    "PS2_1", "PS2_2", "PS2_3", "PS2_4", "PS1_1", "PS1_2",
    # jig releleri / aygitlari
    "RLY1", "RLY2", "RLY3", "DIO1", "AWG1", "DAQ1", "OW1", "I2CSPI1", "I2C1",
}

REFDES_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,4}\d{1,5}[A-Z]?)\b")
PIN_CLAIM_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,4}\d{1,5})\s+pin\s*(\d+)\b", re.I)
NET_CLAIM_RE = re.compile(r"(?<![A-Za-z0-9_.$#])(/[A-Za-z][A-Za-z0-9_$]{1,31})\b")
TESTED_PIN_RE = re.compile(r"^(\d{1,3})\s*\((.*)\)$")

SKIP_TOKENS = {"REV", "LOT", "SN", "PN", "MPN", "PCB", "FPC", "TBD", "TBD1"}


def load_index(card):
    bom_path = os.path.join(ROOT, "data", "boms", "%s_bom.xlsx" % card)
    nl_path = os.path.join(ROOT, "data", "netlists", "netlist_%s.json" % card)
    ws = openpyxl.load_workbook(bom_path, read_only=True).active
    refs, mfr, desc = set(), {}, {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[2]:
            r = str(row[2]).strip()
            refs.add(r)
            if row[6]:
                mfr[r] = str(row[6]).strip()
            if row[1]:
                desc[r] = str(row[1]).strip()
    nl = json.load(io.open(nl_path, encoding="utf-8"))
    pins_of, nets, comp_by_ref = {}, set(), {}
    for c in nl["components"]:
        pins_of[c["refdes"]] = {p["pin"]: p for p in c.get("pins", [])}
        comp_by_ref[c["refdes"]] = c
    for n in nl["nets"]:
        nets.add(n["name"])
    all_pns = sorted(set(mfr.values()))
    return refs, mfr, desc, pins_of, nets, comp_by_ref, all_pns


def extract_steps(card):
    full = json.load(io.open(os.path.join(ROOT, "data", "testseqs", "%s_full.json" % card), encoding="utf-8"))
    if isinstance(full, list):
        return full
    for key in ("steps", "adimlar", "items"):
        if isinstance(full.get(key), list):
            return full[key]
    return []


def step_map_of(steps):
    out = {}
    for s in steps:
        if not isinstance(s, dict):
            continue
        sid = s.get("step_id")
        d = str(s.get("description") or "")
        if sid:
            out[str(sid)] = s
        else:
            m = re.match(r"\s*(\d{3,5})\s*[.)]", d)
            if m:
                out[m.group(1)] = s
    return out


def source_text_of(s):
    """Kaynak adimda sayisal dogrulamak icin birlestirilmis metin."""
    parts = [str(s.get("text") or ""), str(s.get("aciklama_metni") or ""), str(s.get("description") or "")]
    lim = s.get("limit")
    if isinstance(lim, dict):
        parts.append(json.dumps(lim))
    ay = s.get("ayarlar") or {}
    if isinstance(ay, dict):
        parts.append(str(ay.get("veri_kaynagi") or ""))
    return " ".join(parts)


def walk_strings(obj, path="$"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            for p, s in walk_strings(v, path + "." + str(k)):
                yield p, s
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            for p, s in walk_strings(v, "%s[%d]" % (path, i)):
                yield p, s
    elif isinstance(obj, str):
        yield path, obj


def is_mpn_path(path):
    seg = path.rsplit(".", 1)[-1]
    return "manufacturer_pn" in seg


def split_ids(v):
    if isinstance(v, (list, tuple)):
        out = []
        for x in v:
            out.extend(split_ids(x))
        return out
    return [x for x in re.split(r"[,\s]+", str(v)) if x]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--card", required=True)
    ap.add_argument("--workdir", default=os.path.join(ROOT, "output", "work"))
    ap.add_argument("--report", default=None)
    args = ap.parse_args()

    card = args.card
    refs, mfr, desc, pins_of, nets, comp_by_ref, all_pns = load_index(card)
    steps = extract_steps(card)
    smap = step_map_of(steps)

    errors, warnings, info = [], [], []
    seen_x3 = set()

    group_files = {}
    for f in sorted(os.listdir(args.workdir)):
        m = re.match(r"%s_(\d{3,5})_w([123])\.json$" % re.escape(card), f)
        if m:
            group_files.setdefault(m.group(1), {})[int(m.group(2))] = os.path.join(args.workdir, f)

    print("=" * 70)
    print("KART %s DOGRULAMA  (gruplar: %s)" % (card, sorted(group_files)))
    print("=" * 70)

    def flag_x1(gid, tag, tok, path):
        errors.append("X1 %s/%s: BOM'da olmayan refdes: %s  [%s]" % (gid, tag, tok, path[:70]))

    def check_refdes(gid, tag, s, path):
        for m in REFDES_RE.finditer(s):
            tok = m.group(1)
            if tok in refs or tok in EQUIP_WHITELIST or tok in SKIP_TOKENS:
                continue
            # parca ailesi adi (DEMO123 = DEMO123ABC...) — metinde kullanilabilir
            if any(tok in pn for pn in all_pns):
                continue
            # net/block adi (VREF = /VREF_2V5... netinin on eki) — metinde kullanilabilir
            if any(tok in n.lstrip("/") for n in nets):
                continue
            # jig/fixture ismi (RLY1 CH0, BNC1, COM1...) — kart refdes'i degil
            if re.fullmatch(r"(BNC|COM|CN|J|TP|CH|CHN)\d{1,2}", tok):
                continue
            # paket/kilif kodi (SC70, SMD0402, SOT23...) — refdes degil
            if re.fullmatch(r"(SMD|SOT|SOIC|SOP|SIP|QFP|QFN|DIP|DIL|SC|TSSOP|MSOP|0402|0603|0805|1206|1210|2010|2512)\d{0,5}", tok):
                continue
            if re.fullmatch(r"(V|K|M|G|T|P|N|U)\d+", tok):
                continue
            # part-no parcalari (DG449DS, ARTZ, REEL7...) — X1 sahte pozitif filtresi
            if re.search(r"(REEL|_T1|T1E3|E3$|PBF|RL$)", tok):
                continue
            flag_x1(gid, tag, tok, path)

    for gid in sorted(group_files):
        files = group_files[gid]
        w1 = w2 = w3 = None
        if 1 in files:
            w1 = json.load(io.open(files[1], encoding="utf-8"))
        if 2 in files:
            w2 = json.load(io.open(files[2], encoding="utf-8"))
        if 3 in files:
            w3 = json.load(io.open(files[3], encoding="utf-8"))

        # ---- F1/F2: W1 substeps vs source
        w1_ids = set()
        if w1:
            for ss in w1.get("substeps", []):
                sid = str(ss.get("step_id"))
                w1_ids.add(sid)
                w1_ids.update(split_ids(sid))
                src = smap.get(sid) or smap.get(sid.split(",")[0])
                if src is None:
                    errors.append("F1 %s/W1: substep %s full.json'da YOK (hallucinated step)" % (gid, sid))
                    continue
                gate = str(ss.get("gates") or "")
                if gate and gate != source_text_of(src):
                    nums_src = set(re.findall(r"-?\d+\.?\d*", source_text_of(src)))
                    nums_gate = set(re.findall(r"-?\d+\.?\d*", gate))
                    nums_gate.discard("1000")  # mV cevrimi carpani; kaynakta genellik yok
                    if nums_gate and not (nums_gate & nums_src):
                        warnings.append("F2 %s/W1 %s: gates sayilari kaynakla kesisimi yok: %s" % (gid, sid, sorted(nums_gate)[:6]))
            info.append("F1 %s/W1: %d substep cikti (%d kaynak adim tarandi)" % (gid, len(w1_ids), len(smap)))

        # ---- X4: W3 step id subset (birlesik id'ler parcalanir)
        if w3 and w1:
            w3_ids = set()
            for x in w3.get("if_fails_by_substep", []):
                w3_ids.update(split_ids(x.get("step_id", "")))
            missing = {i for i in w3_ids if i and i not in w1_ids}
            if missing:
                errors.append("X4 %s/W3: W1'de olmayan step id'ler: %s" % (gid, sorted(missing)))
            if w1_ids:
                hit = len([u for u in w1_ids if u in w3_ids])
                info.append("X4 %s/W3: substep kapsami %d/%d (%.0f%%)" % (gid, hit, len(w1_ids), hit * 100.0 / len(w1_ids)))

        # ---- X6: W2 step id alignment (substeps shemasi)
        if w2 and w1:
            w2_ids = set()
            for sub in w2.get("substeps", []):
                w2_ids.update(split_ids(sub.get("step_id", "")))
            bad = {i for i in w2_ids if i and i not in w1_ids}
            if bad:
                errors.append("X6 %s/W2: W1 substep olmayan step id'ler: %s" % (gid, sorted(bad)))
            unc = {i for i in w1_ids if i not in w2_ids}
            if unc:
                warnings.append("X6 %s/W2: W2'ye girmemis W1 substep'leri: %s" % (gid, sorted(unc)[:8]))

        # ---- X7: W2 tested_pins dogrulama
        if w2:
            bad_pins = 0
            for sub in w2.get("substeps", []):
                for c in sub.get("tested_components", []):
                    refd = c.get("refdes", "")
                    if not isinstance(refd, str):
                        refd = json.dumps(refd, ensure_ascii=False)
                    rd_set = [t for t in re.split(r"[,\s]+", refd) if t]
                    for p_claim in c.get("tested_pins", []):
                        pm = TESTED_PIN_RE.match(str(p_claim).strip())
                        if not pm:
                            continue
                        pin, label = pm.group(1), pm.group(2)
                        for rd in rd_set:
                            if rd not in pins_of:
                                continue
                            if pin in pins_of[rd]:
                                actual_net = pins_of[rd][pin].get("net", "")
                                label_nets = set(re.findall(r"/-?[A-Za-z][A-Za-z0-9_$]*|GROUND", label))
                                if actual_net and label_nets and actual_net not in label_nets:
                                    bad_pins += 1
                                    if bad_pins <= 15:
                                        errors.append("X7 %s/W2: %s pin%s neti '%s' ama cikti derdi '%s'" % (gid, rd, pin, actual_net, label[:40]))
                            else:
                                bad_pins += 1
                                if bad_pins <= 15:
                                    errors.append("X7 %s/W2: %s pin%s netlist'te yok (sayi: %s)" % (gid, rd, pin, len(pins_of[rd])))
            if bad_pins > 15:
                errors.append("X7 %s/W2: ... ve %d ek hatali pin iddiasi" % (gid, bad_pins - 15))

        # ---- X1/X2/X3: refdes / pin / net tarama (uc worker)
        for tag, obj in (("W1", w1), ("W2", w2), ("W3", w3)):
            if not obj:
                continue
            for path, s in walk_strings(obj):
                if is_mpn_path(path) or "manufacturer_pn" in path.split(".")[-1]:
                    continue
                for m in REFDES_RE.finditer(s):
                    check_refdes(gid, tag, m.group(1), path)
                for m in PIN_CLAIM_RE.finditer(s):
                    refd, pin = m.group(1), m.group(2)
                    if refd not in pins_of:
                        continue
                    if pin not in pins_of[refd]:
                        errors.append("X2 %s/%s: %s pin%s netlist'te YOK (mevcut sayi: %d)  [%s]" % (
                            gid, tag, refd, pin, len(pins_of[refd]), path[:60]))
                for m in NET_CLAIM_RE.finditer(s):
                    net = m.group(1)
                    if net in nets or net.startswith("/N$"):
                        continue
                    # suzgec: yalnizca buyuk harf/rakam iceren net adi adaylar (Turkce sozler duser)
                    if not re.search(r"[A-Z0-9]", net):
                        continue
                    key = (gid, tag, net)
                    if key in seen_x3:
                        continue
                    seen_x3.add(key)
                    warnings.append("X3 %s/%s: netlist'te olmayan net: %s" % (gid, tag, net))

    # ---- X5: report coverage
    if args.report and os.path.exists(args.report):
        rep = io.open(args.report, encoding="utf-8").read()
        for gid in group_files:
            if ("Grup " + gid) not in rep and ("GRUP " + gid) not in rep and ("Group " + gid) not in rep and ("Test " + gid) not in rep:
                errors.append("X5 rapor: grup %s gormuyor" % gid)
        info.append("X5 rapor boyu: %d karakter" % len(rep))
    else:
        warnings.append("X5 rapor dosyasi yok (%s)" % args.report)

    print("\n-- HATALAR (%d) --" % len(errors))
    for e in errors[:80]:
        print("  [E]", e)
    print("\n-- UYARILAR (%d) --" % len(warnings))
    for w in warnings[:80]:
        print("  [W]", w)
    print("\n-- BILGI --")
    for i in info:
        print("  [i]", i)
    print("\nSONUC: %s" % ("TEMIZ" if not errors else "%d HATA" % len(errors)))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
