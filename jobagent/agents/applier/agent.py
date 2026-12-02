from ..base import CodeAgent


class ApplierAgent(CodeAgent):
    """ADK agent: input [job, resume, dry_run] -> {outcome, ats, note}. Runs the sync browser in a thread."""

    def __init__(self, impl, **kw):
        super().__init__(name="applier", description="Fills ATS application forms; dry run by default.",
                         impl=impl, method="apply", **kw)
