import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.config import load_config
from src.pipeline import Pipeline


def main():
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser(description="Test Analiz Pipeline (Phase 2)")
    parser.add_argument("--card", required=True, help="Kart numarasi")
    parser.add_argument("--groups", default=None, help="Virusel gruplar (virgul ile), ornek: 1000,2000. Yoksa tume.")
    parser.add_argument("--workers", type=int, default=None, help="Paralel worker sayisi (default: .env'deki QWEN_MAX_WORKERS)")
    parser.add_argument("--list-groups", action="store_true", help="Gruplari listele, API cagrisi yok")
    parser.add_argument("--dry-run", action="store_true", help="Context olustur, token tahmini yaz, API cagrisi yok")
    args = parser.parse_args()

    cfg = load_config(project_root)
    pipe = Pipeline(cfg, project_root)

    if args.list_groups:
        pipe.list_groups(args.card)
        return

    groups = None
    if args.groups:
        groups = [int(g.strip()) for g in args.groups.split(",") if g.strip()]

    if args.dry_run:
        testseq, netlist, draft, ds_index = pipe.load_card_data(args.card)
        from src.preprocessors.group_extractor import extract_groups
        from src.preprocessors.component_filter import active_components
        from src.preprocessors.context_builder import est_tokens
        groups_all, steps = extract_groups(testseq)
        active = active_components(netlist)
        want = [g for g in groups_all if groups is None or g["group_id"] in groups]
        for g in want:
            ctx = pipe.builder.build_worker1_context(args.card, g, netlist, draft, active, ds_index)
            print(f"Grup {g['group_id']}: W1 ~{ctx['tahmini_token']} token | pencere [{g['window_start']}-{g['window_end']}] | {g['substep_count']} alt adim")
        return

    if groups is None:
        testseq, netlist, draft, ds_index = pipe.load_card_data(args.card)
        from src.preprocessors.group_extractor import extract_groups
        groups_all, _ = extract_groups(testseq)
        groups = [g["group_id"] for g in groups_all]

    parallel = args.workers or cfg.max_workers
    pipe.run(args.card, groups, parallel=parallel)


if __name__ == "__main__":
    main()
