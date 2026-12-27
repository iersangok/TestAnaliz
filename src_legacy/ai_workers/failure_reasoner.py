from .base import BaseWorker


class FailureReasonerWorker(BaseWorker):
    name = "failure_reasoner"
    max_tokens = 20000
    extra = {"chat_template_kwargs": {"enable_thinking": False}}

    def build_variables(self, ctx: dict, **kwargs) -> dict:
        return {
            "card": ctx["kart"],
            "group_id": ctx["test_grubu"],
            "worker1_output": ctx.get("worker1_ciktisi", {}),
            "worker2_output": ctx.get("worker2_ciktisi", {}),
            "group_sequence": ctx.get("grup_sirasi", {}),
            "measurement_steps": ctx.get("olcum_adimlari", []),
            "context_tokens": ctx.get("tahmini_token", 0),
        }
