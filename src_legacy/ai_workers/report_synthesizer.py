from .base import BaseWorker


class ReportSynthesizerWorker(BaseWorker):
    name = "report_synthesizer"
    json_output = False
    max_tokens = 24000
    extra = {"chat_template_kwargs": {"enable_thinking": False}}

    def build_variables(self, ctx: dict, **kwargs) -> dict:
        return {
            "card": ctx["kart"],
            "board_meta": ctx.get("board_meta", {}),
            "group_order": ctx.get("grup_sirasi_tum", []),
            "group_analyses": ctx.get("grup_analizleri", []),
        }
