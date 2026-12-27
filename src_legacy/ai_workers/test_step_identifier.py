from .base import BaseWorker


class TestStepIdentifierWorker(BaseWorker):
    name = "test_step_identifier"
    max_tokens = 20000
    extra = {"chat_template_kwargs": {"enable_thinking": False}}

    def build_variables(self, ctx: dict, **kwargs) -> dict:
        return {
            "card": ctx["kart"],
            "group_id": ctx["test_grubu"],
            "group_headers": ctx.get("grup_baslik_adimlari", []),
            "window_steps": ctx.get("pencere_adimlari", []),
            "prerequisite_steps": ctx.get("on_kosul_adimlari", []),
            "active_components": ctx.get("aktif_komponentler", []),
            "power_nets": ctx.get("guc_netleri", []),
            "component_functions": ctx.get("komponent_fonksiyonlari", {}),
            "datasheets": ctx.get("datasheetler", {}),
            "power_tree": ctx.get("power_tree") or "yok",
            "context_tokens": ctx.get("tahmini_token", 0),
        }
