import json
import os


class DataLoader:
    def __init__(self, data_dir: str):
        self.data_dir = data_dir

    def _path(self, *parts) -> str:
        return os.path.join(self.data_dir, *parts)

    def load_json(self, *parts) -> dict:
        with open(self._path(*parts), "r", encoding="utf-8") as f:
            return json.load(f)

    def load_full_testseq(self, card: str) -> dict:
        data = self.load_json("testseqs", f"{card}_full.json")
        data["steps"].sort(key=lambda s: s.get("order", 0))
        return data

    def load_netlist(self, card: str) -> dict:
        return self.load_json("netlists", f"netlist_{card}.json")

    def load_draft_schem_compact(self, card: str) -> dict:
        schem = self.load_json("draft_analyzedschems", f"board_{card}.json")
        components = []
        for c in schem.get("components", []):
            components.append({
                "refdes": c.get("refdes"),
                "manufacturer_pn": c.get("manufacturer_pn"),
                "type": c.get("type"),
                "function": c.get("function"),
                "intended_use": c.get("intended_use"),
            })
        power_tree = None
        pt = schem.get("power_tree")
        if isinstance(pt, dict):
            power_tree = {k: pt.get(k) for k in ("rails", "grounds", "sources") if pt.get(k)}
            if power_tree and len(json.dumps(power_tree, ensure_ascii=False)) > 8000:
                power_tree = None
        return {"components": components, "power_tree": power_tree}

    def datasheet_index(self) -> dict:
        d = os.path.join(self.data_dir, "datasheets")
        index = {}
        for fn in os.listdir(d):
            if fn.endswith(".json"):
                mpn = fn[:-5]
                index[mpn] = os.path.join(d, fn)
        return index

    def load_datasheet(self, path: str) -> dict:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
