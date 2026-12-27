PASSIVE_PREFIXES = {"C", "R"}


def alpha_prefix(refdes: str) -> str:
    return "".join(ch for ch in refdes if ch.isalpha())


def is_active(comp: dict) -> bool:
    return alpha_prefix(comp.get("refdes", "")) not in PASSIVE_PREFIXES


def active_components(netlist: dict) -> list:
    return [c for c in netlist.get("components", []) if is_active(c)]


def passive_components(netlist: dict) -> list:
    return [c for c in netlist.get("components", []) if not is_active(c)]


def component_compact(comp: dict) -> dict:
    out = {
        "refdes": comp.get("refdes"),
        "manufacturer_pn": comp.get("manufacturer_pn"),
        "type": comp.get("type"),
        "description": comp.get("description"),
        "populated": comp.get("populated"),
    }
    pins = []
    for p in comp.get("pins", []):
        item = {"pin": p.get("pin"), "name": p.get("name"), "net": p.get("net")}
        if p.get("pintype"):
            item["pintype"] = p.get("pintype")
        pins.append(item)
    out["pins"] = pins
    return out


def power_nets(netlist: dict) -> list:
    out = []
    for n in netlist.get("nets", []):
        if n.get("class") == "power":
            conns = n.get("connections", [])
            out.append({
                "name": n.get("name"),
                "connection_count": len(conns),
                "components": sorted({c.get("refdes") for c in conns})[:40],
            })
    return out


def nets_compact(netlist: dict) -> list:
    return [
        {"name": n.get("name"), "class": n.get("class"),
         "components": sorted({c.get("refdes") for c in n.get("connections", [])})}
        for n in netlist.get("nets", [])
    ]


def datasheet_mpn_set(active_comps: list, datasheet_index: dict) -> list:
    mpns = []
    seen = set()
    for c in active_comps:
        mpn = c.get("manufacturer_pn")
        if mpn and mpn in datasheet_index and mpn not in seen:
            seen.add(mpn)
            mpns.append(mpn)
    return mpns
