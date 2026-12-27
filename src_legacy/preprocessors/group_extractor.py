import re

DESC_NUM_RE = re.compile(r"^\s*(\d{3,5})[.)]")
HEADER_PAD_BEFORE = 2
HEADER_PAD_AFTER = 5


def detect_number(step: dict):
    sid = step.get("step_id")
    if sid is not None:
        s = str(sid).strip()
        if s.isdigit():
            return int(s)
    m = DESC_NUM_RE.match(step.get("description") or "")
    if m:
        return int(m.group(1))
    return None


def group_id_of(n: int) -> int:
    if n % 1000 == 0:
        return n
    return (n // 1000) * 1000


def extract_groups(testseq: dict):
    steps = sorted(testseq["steps"], key=lambda s: s.get("order", 0))
    by_order = {}
    for s in steps:
        by_order[s.get("order")] = s

    groups = {}
    for s in steps:
        n = detect_number(s)
        if n is None:
            continue
        g = group_id_of(n)
        grp = groups.setdefault(g, {
            "group_id": g,
            "headers": [],
            "substeps": [],
            "window_start": None,
            "window_end": None,
            "substep_count": 0,
        })
        if n % 1000 == 0:
            grp["headers"].append(s)
        else:
            grp["substeps"].append(s)
            grp["substep_count"] += 1

    for g in groups.values():
        sub_orders = [s.get("order") for s in g["substeps"] if s.get("order") is not None]
        if sub_orders:
            start = min(sub_orders) - HEADER_PAD_BEFORE
            end = max(sub_orders) + HEADER_PAD_AFTER
        elif g["headers"]:
            start = min(s.get("order", 0) for s in g["headers"])
            end = start + 20
        else:
            start, end = 0, 0
        g["window_start"] = max(0, start)
        g["window_end"] = end
        g["prerequisite_steps"] = [s for s in steps if s.get("order", 0) < g["window_start"]]
        g["window_steps"] = [
            by_order[o] for o in sorted(by_order)
            if g["window_start"] <= o <= g["window_end"]
        ]

    return sorted(groups.values(), key=lambda g: g["group_id"]), steps
