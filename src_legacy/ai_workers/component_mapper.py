from .base import BaseWorker


class ComponentMapperWorker(BaseWorker):
    name = "component_mapper"
    max_tokens = 20000
    extra = {"chat_template_kwargs": {"enable_thinking": False}}

    def build_variables(self, ctx: dict, **kwargs) -> dict:
        est = int(ctx.get("birlesik_alt_adim_tahmini") or 0) or 1
        max_chars = max(12000, 1800 * est)
        return {
            "card": ctx["kart"],
            "group_id": ctx["test_grubu"],
            "worker1_output": ctx.get("worker1_ciktisi", {}),
            "window_steps": ctx.get("pencere_adimlari", []),
            "active_components": ctx.get("aktif_komponentler", []),
            "passive_components": ctx.get("pasif_komponentler", []),
            "all_nets": ctx.get("tumu_netler", []),
            "component_functions": ctx.get("komponent_fonksiyonlari", {}),
            "datasheets": ctx.get("datasheetler", {}),
            "max_output_chars": max_chars,
            "context_tokens": ctx.get("tahmini_token", 0),
        }
