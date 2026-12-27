import json

from .component_filter import datasheet_mpn_set, power_nets, nets_compact

STEP_KEEP = ("order", "grup", "step_id", "description", "aciklama_metni", "tip", "module", "ayarlar", "is_numbered")
DS_SECTIONS_FULL = ("1. TEMEL BİLGİLER", "2. NE İŞE YARAR?", "3. TEKNİK ÖZELLİKLER", "4. PINLER VE PIN FONKSİYONLARI")
DS_SECTIONS_SHORT = ("1. TEMEL BİLGİLER", "3. TEKNİK ÖZELLİKLER")


def est_tokens(obj) -> int:
    if obj is None:
        return 0
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return max(1, len(s) // 4)


def slim_step(s: dict) -> dict:
    out = {}
    for k in STEP_KEEP:
        v = s.get(k)
        if v in (None, "", [], {}):
            continue
        if k == "module" and isinstance(v, dict):
            v = {kk: v[kk] for kk in ("dosya_yolu", "sekans") if v.get(kk)}
            if not v:
                continue
        if k == "ayarlar" and isinstance(v, dict):
            v = {kk: vv for kk, vv in v.items() if vv not in (None, "", [], {})}
            if not v:
                continue
        out[k] = v
    return out


def datasheet_compact(ds: dict, sections=tuple(DS_SECTIONS_SHORT)) -> dict:
    out = {}
    for sec in sections:
        if sec in ds:
            out[sec] = ds[sec]
    return out


def truncate_str(v, limit=400):
    if isinstance(v, str) and len(v) > limit:
        return v[:limit] + "..."
    return v


def datasheet_compact_small(ds: dict) -> dict:
    out = {}
    for sec in DS_SECTIONS_SHORT:
        if sec not in ds:
            continue
        v = ds[sec]
        if isinstance(v, dict):
            out[sec] = {k: truncate_str(val, 250) for k, val in v.items()}
    return out


class ContextBuilder:
    def __init__(self, loader, config):
        self.loader = loader
        self.config = config

    def build_worker1_context(self, card: str, group: dict, netlist: dict,
                              draft: dict, active_comps: list, datasheet_index: dict) -> dict:
        ctx = {
            "kart": card,
            "test_grubu": group["group_id"],
            "grup_baslik_adimlari": [slim_step(s) for s in group["headers"]],
            "pencere_adimlari": [slim_step(s) for s in group["window_steps"]],
            "on_kosul_adimlari": [slim_step(s) for s in group["prerequisite_steps"]],
            "aktif_komponentler": [component_compact_lite(c) for c in active_comps],
            "guc_netleri": power_nets(netlist),
            "komponent_fonksiyonlari": {
                c["refdes"]: {"function": c.get("function"), "intended_use": c.get("intended_use")}
                for c in draft["components"]
                if any(ac["refdes"] == c["refdes"] for ac in active_comps)
            },
            "datasheetler": {},
        }
        mpns = datasheet_mpn_set(active_comps, datasheet_index)
        for mpn in mpns:
            ds = self.loader.load_datasheet(datasheet_index[mpn])
            ctx["datasheetler"][mpn] = datasheet_compact(ds, DS_SECTIONS_SHORT)

        total = est_tokens(ctx)
        if total > self.config.context_budget:
            for mpn in list(ctx["datasheetler"].keys()):
                ds = self.loader.load_datasheet(datasheet_index[mpn])
                ctx["datasheetler"][mpn] = datasheet_compact_small(ds)
            total = est_tokens(ctx)
        if total > self.config.context_budget:
            ctx["komponent_fonksiyonlari"] = {}
            total = est_tokens(ctx)
        if total > self.config.context_budget:
            ctx["on_kosul_adimlari"] = [s for s in ctx["on_kosul_adimlari"] if s.get("tip") != "Label"]
            total = est_tokens(ctx)
        ctx["tahmini_token"] = total
        return ctx

    def build_worker2_context(self, card: str, group: dict, w1: dict,
                              netlist: dict, draft: dict, datasheet_index: dict) -> dict:
        tested = set()
        for sub in w1.get("substeps", []) if isinstance(w1, dict) else []:
            for c in sub.get("tested_components", []) if isinstance(sub, dict) else []:
                if isinstance(c, dict) and c.get("refdes"):
                    tested.add(c["refdes"])
        active = active_from_netlist(netlist)
        from .component_filter import passive_components as _passives
        draft_fns = {}
        for c in draft["components"]:
            entry = {k: c[k] for k in ("part_number", "value", "role", "function", "intended_use") if c.get(k)}
            if entry:
                draft_fns[c["refdes"]] = entry
        substeps = w1.get("substeps", []) if isinstance(w1, dict) else []
        distinct = len({str(s.get("description") or s.get("step_id")) for s in substeps if isinstance(s, dict)})
        ctx = {
            "kart": card,
            "test_grubu": group["group_id"],
            "worker1_ciktisi": w1,
            "pencere_adimlari": [slim_step(s) for s in group["window_steps"]],
            "aktif_komponentler": [component_compact(c) for c in active],
            "pasif_komponentler": [component_compact(c) for c in _passives(netlist)],
            "tumu_netler": nets_compact(netlist),
            "komponent_fonksiyonlari": draft_fns,
            "datasheetler": {},
            "birlesik_alt_adim_tahmini": distinct,
        }
        for mpn in datasheet_mpn_set(active, datasheet_index):
            if len(ctx["datasheetler"]) < 60:
                ds = self.loader.load_datasheet(datasheet_index[mpn])
                ctx["datasheetler"][mpn] = datasheet_compact(ds, DS_SECTIONS_FULL)
        ctx["tahmini_token"] = est_tokens(ctx)
        return ctx

    def build_worker3_context(self, card: str, group: dict, w1: dict, w2: dict,
                              all_group_ids: list) -> dict:
        slim_window = [
            slim_step(s) for s in group["window_steps"]
            if s.get("tip") in ("NumericLimitTest", "PassFailTest", "NI_Flow_If", "NI_Flow_End")
            or detect_number_lite(s)
        ]
        idx = all_group_ids.index(group["group_id"]) if group["group_id"] in all_group_ids else -1
        ctx = {
            "kart": card,
            "test_grubu": group["group_id"],
            "worker1_ciktisi": w1,
            "worker2_ciktisi": w2,
            "grup_sirasi": {
                "onceki_grup": all_group_ids[idx - 1] if idx > 0 else None,
                "sonraki_grup": all_group_ids[idx + 1] if 0 <= idx < len(all_group_ids) - 1 else None,
            },
            "olcum_adimlari": slim_window,
        }
        ctx["tahmini_token"] = est_tokens(ctx)
        return ctx


def component_compact_lite(comp: dict) -> dict:
    out = {
        "refdes": comp.get("refdes"),
        "manufacturer_pn": comp.get("manufacturer_pn"),
        "type": comp.get("type"),
        "description": comp.get("description"),
    }
    pins = []
    for p in comp.get("pins", []):
        pins.append({"pin": p.get("pin"), "name": p.get("name"), "net": p.get("net")})
    out["pins"] = pins
    return out


def power_nets_lite(netlist: dict) -> list:
    out = []
    for n in netlist.get("nets", []):
        if n.get("class") == "power":
            conns = n.get("connections", [])
            out.append({
                "name": n.get("name"),
                "connection_count": len(conns),
                "components": sorted({c.get("refdes") for c in conns})[:25],
            })
    return out


def nets_compact_lite(netlist: dict) -> list:
    return [
        {"name": n.get("name"), "class": n.get("class"),
         "components": sorted({c.get("refdes") for c in n.get("connections", [])})[:30]}
        for n in netlist.get("nets", [])
    ]


def active_from_netlist(netlist: dict) -> list:
    from .component_filter import active_components
    return active_components(netlist)


def detect_number_lite(s: dict):
    from .group_extractor import detect_number
    return detect_number(s)


def component_compact(comp: dict) -> dict:
    from .component_filter import component_compact as cc
    return cc(comp)
