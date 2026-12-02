from ..base import CodeAgent


class InboxMonitorAgent(CodeAgent):
    """ADK agent: input [applied job rows] -> list of mail events."""

    def __init__(self, impl, **kw):
        super().__init__(name="inbox_monitor", description="Watches replies from companies you applied to.",
                         impl=impl, method="monitor", **kw)
