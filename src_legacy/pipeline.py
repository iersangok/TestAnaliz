import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .core.data_loader import DataLoader
from .preprocessors.group_extractor import extract_groups
from .preprocessors.component_filter import active_components, datasheet_mpn_set
from .preprocessors.context_builder import ContextBuilder
from .ai_workers.test_step_identifier import TestStepIdentifierWorker
from .ai_workers.component_mapper import ComponentMapperWorker
from .ai_workers.failure_reasoner import FailureReasonerWorker
from .ai_workers.report_synthesizer import ReportSynthesizerWorker


class Pipeline:
    def __init__(self, cfg, project_root: str):
        self.cfg = cfg
        self.root = project_root
        self.loader = DataLoader(os.path.join(project_root, "data"))
        self.builder = ContextBuilder(self.loader, cfg)
        self.output_dir = os.path.join(project_root, "output")
        self.work_dir = os.path.join(self.output_dir, "work")
        os.makedirs(self.work_dir, exist_ok=True)
        self.api = None
        self.calls_log = []
        self.log_path = None
        self.prompts_dir = os.path.join(project_root, "src", "prompts")

    def _log(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def _save_work(self, card, group_id, filename, obj):
        path = os.path.join(self.work_dir, f"{card}_{group_id}_{filename}")
        with open(path, "w", encoding="utf-8") as f:
            if isinstance(obj, str):
                f.write(obj)
            else:
                json.dump(obj, f, ensure_ascii=False, indent=1)
        return path

    def _load_work(self, card: str, group_id, filename):
        path = os.path.join(self.work_dir, f"{card}_{group_id}_{filename}")
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            if filename.endswith(".md"):
                return f.read()
            return json.load(f)

    def load_card_data(self, card: str):
        testseq = self.loader.load_full_testseq(card)
        netlist = self.loader.load_netlist(card)
        draft = self.loader.load_draft_schem_compact(card)
        ds_index = self.loader.datasheet_index()
        return testseq, netlist, draft, ds_index

    def list_groups(self, card: str):
        testseq, netlist, draft, ds_index = self.load_card_data(card)
        groups, steps = extract_groups(testseq)
        active = active_components(netlist)
        self._log(f"Kart {card}: {len(steps)} adim, {len(groups)} test grubu, {len(active)} aktif komponent")
        for g in groups:
            ctx = self.builder.build_worker1_context(card, g, netlist, draft, active, ds_index)
            self._log(
                f"  Grup {g['group_id']}: {g['substep_count']} alt adim, "
                f"pencere [{g['window_start']}-{g['window_end']}], "
                f"on_kosul {len(g['prerequisite_steps'])} adim, "
                f"W1 context ~{ctx['tahmini_token']} token"
            )
        return groups

    def _step(self, card, gid, wname, fname, worker_cls, ctx):
        data = self._load_work(card, gid, fname)
        if data is not None:
            meta = {"elapsed": 0, "finish_reason": "cached", "prompt_tokens": 0,
                    "completion_tokens": 0, "cached": True}
            self.calls_log.append({
                "worker": wname, "group": gid, "card": card, "cached": True,
                "elapsed": 0, "prompt_tokens_api": 0, "completion_tokens_api": 0,
                "finish_reason": "cached", "attempts": 0,
                "context_tokens_est": ctx.get("tahmini_token", 0),
            })
            self._log(f"[{card}/{gid}] {wname} CACHE'TEN (onceki kosumdan)")
            return data, meta
        self._log(f"[{card}/{gid}] {wname} context ~{ctx.get('tahmini_token', 'n/a')} token, API gidiyor...")
        w = worker_cls(self.api, self.prompts_dir).run(ctx)
        self.calls_log.append(self._call_entry(wname, card, gid, w, ctx.get("tahmini_token", 0)))
        self._log(f"[{card}/{gid}] {wname} done: {w.elapsed:.1f}s, {w.prompt_tokens}/{w.completion_tokens} token, finish={w.finish_reason}")
        self._save_work(card, gid, fname, w.data)
        meta = {"elapsed": w.elapsed, "finish_reason": w.finish_reason,
                "prompt_tokens": w.prompt_tokens, "completion_tokens": w.completion_tokens,
                "cached": False}
        return w.data, meta

    def run_group_chain(self, card, group, netlist, draft, active, ds_index, all_group_ids):
        t0 = time.time()
        gid = group["group_id"]
        ctx1 = self.builder.build_worker1_context(card, group, netlist, draft, active, ds_index)
        w1, m1 = self._step(card, gid, "W1", "w1.json", TestStepIdentifierWorker, ctx1)

        ctx2 = self.builder.build_worker2_context(card, group, w1, netlist, draft, ds_index)
        w2, m2 = self._step(card, gid, "W2", "w2.json", ComponentMapperWorker, ctx2)

        ctx3 = self.builder.build_worker3_context(card, group, w1, w2, all_group_ids)
        w3, m3 = self._step(card, gid, "W3", "w3.json", FailureReasonerWorker, ctx3)

        total = time.time() - t0
        self._log(f"[{card}/{gid}] GRUP TAMAM: {total:.1f}s")
        return {
            "group_id": gid,
            "worker1": {"data": w1, **m1},
            "worker2": {"data": w2, **m2},
            "worker3": {"data": w3, **m3},
            "elapsed_total": total,
        }

    def _call_entry(self, worker, card, gid, w, ctx_tokens):
        return {
            "worker": worker, "group": gid, "card": card,
            "elapsed": round(w.elapsed, 2),
            "prompt_tokens_api": w.prompt_tokens,
            "completion_tokens_api": w.completion_tokens,
            "finish_reason": w.finish_reason,
            "attempts": w.attempts,
            "context_tokens_est": ctx_tokens,
        }

    def run(self, card: str, group_ids: list, parallel: int = 1, prompts_dir: str = None):
        t_start = time.time()
        self.log_path = os.path.join(self.work_dir, f"run_{time.strftime('%Y%m%d_%H%M%S')}.log")
        self.prompts_dir = prompts_dir or os.path.join(self.root, "src", "prompts")
        from .core.api_client import QwenAPIClient
        self.api = QwenAPIClient(self.cfg)

        testseq, netlist, draft, ds_index = self.load_card_data(card)
        groups, steps = extract_groups(testseq)
        all_group_ids = [g["group_id"] for g in groups]
        wanted = [g for g in groups if g["group_id"] in group_ids]
        if not wanted:
            self._log(f"HICBIR GRUP BULUNMADI: {group_ids}. Mevcut: {all_group_ids}")
            return None
        active = active_components(netlist)
        self._log(f"Kart {card}: kosulacak gruplar {[g['group_id'] for g in wanted]}, paralel={parallel}")

        results = {}
        with ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
            futs = {
                ex.submit(self.run_group_chain, card, g, netlist, draft, active, ds_index, all_group_ids): g["group_id"]
                for g in wanted
            }
            for fut in as_completed(futs):
                gid = futs[fut]
                try:
                    results[gid] = fut.result()
                except Exception as e:
                    self._log(f"[{card}/{gid}] HATA: {e}")
                    results[gid] = {"group_id": gid, "error": str(e)}

        ok = [g for g, r in results.items() if "error" not in results.get(g, {})]
        self._log(f"Grup analizi bitti: {len(ok)}/{len(wanted)} basarili")

        if not ok:
            self._log("Rapor siniflandirilamadi: basarili grup yok")
            self._write_results(card, group_ids, results, None, time.time() - t_start)
            return results

        ctx4 = {
            "kart": card,
            "board_meta": {
                "kart": card,
                "toplam_adim": len(steps),
                "aktif_komponent": len(active),
                "net_sayisi": len(netlist.get("nets", [])),
                "analiz_edilen_gruplar": sorted(ok),
            },
            "grup_sirasi_tum": all_group_ids,
            "grup_analizleri": [
                {
                    "group_id": gid,
                    "worker1": results[gid]["worker1"]["data"],
                    "worker2": results[gid]["worker2"]["data"],
                    "worker3": results[gid]["worker3"]["data"],
                } for gid in sorted(ok)
            ],
        }
        from .preprocessors.context_builder import est_tokens
        self._log(f"W4 (report) context ~{est_tokens(ctx4)} token, API gidiyor...")
        t4 = time.time()
        w4 = ReportSynthesizerWorker(self.api, self.prompts_dir).run(ctx4)
        self.calls_log.append(self._call_entry("worker4", card, "REPORT", w4, len(str(ctx4)) // 4))
        self._log(f"W4 done: {w4.elapsed:.1f}s, finish={w4.finish_reason}")
        self._save_work(card, "report", "w4.md", w4.raw)

        total = time.time() - t_start
        self._log(f"PIPELINE TAMAM: {total:.1f}s ({total/60:.1f} dk) toplam")
        self._write_results(card, group_ids, results, w4, total)
        return results

    def _write_results(self, card, group_ids, results, w4, total_elapsed):
        suffix = "_".join(f"t{g}" for g in group_ids)
        analysis_path = os.path.join(self.output_dir, f"{card}_{suffix}_analysis_api.json")
        with open(analysis_path, "w", encoding="utf-8") as f:
            payload = {
                "kart": card,
                "analiz_tarihi": time.strftime("%Y-%m-%d %H:%M:%S"),
                "analiz_yontemi": "PIPELINE (Phase 2) - gercek API cagrilar",
                "model": self.cfg.model,
                "gruplar": {
                    gid: {
                        "worker1": r.get("worker1", {}).get("data"),
                        "worker2": r.get("worker2", {}).get("data"),
                        "worker3": r.get("worker3", {}).get("data"),
                        "error": r.get("error"),
                    } for gid, r in results.items()
                },
                "sureler": {
                    "toplam_saniye": round(total_elapsed, 1),
                    "call_log": self.calls_log,
                },
            }
            json.dump(payload, f, ensure_ascii=False, indent=1)
        self._log(f"Analysis JSON yazildi: {analysis_path}")
        if w4 is not None:
            report_path = os.path.join(self.output_dir, f"{card}_{suffix}_report_api.md")
            body = (w4.raw or "").strip()
            if not body.startswith("#"):
                body = "# KART %s\n\n" % card + body
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(body + "\n")
            self._log(f"Rapor yazildi: {report_path}")
        stats_path = os.path.join(self.output_dir, f"{card}_{suffix}_runstats.json")
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump({
                "kart": card,
                "gruplar": group_ids,
                "toplam_saniye": round(total_elapsed, 1),
                "toplam_dakika": round(total_elapsed / 60, 1),
                "api_cagrilar": len(self.calls_log),
                "toplam_prompt_token": sum(c["prompt_tokens_api"] for c in self.calls_log),
                "toplam_completion_token": sum(c["completion_tokens_api"] for c in self.calls_log),
                "call_log": self.calls_log,
            }, f, ensure_ascii=False, indent=1)
        self._log(f"Runstats yazildi: {stats_path}")
