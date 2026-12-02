from ..base import CodeAgent


class NotifierAgent(CodeAgent):
    """ADK agent: input [job, score, resume, parsed, token] -> sends the approval email."""

    def __init__(self, impl, **kw):
        super().__init__(name="notifier", description="Sends the approval email.", impl=impl, method="notify", **kw)


class ReplyPollerAgent(CodeAgent):
    """ADK agent: input [] -> list of valid APPLY/SKIP replies."""

    def __init__(self, impl, **kw):
        super().__init__(name="reply_poller", description="Reads your APPLY/SKIP replies.",
                         impl=impl, method="poll_replies", **kw)


class AlertAgent(CodeAgent):
    """ADK agent: input [job, event] -> emails you about an interview or assessment."""

    def __init__(self, impl, **kw):
        super().__init__(name="alerter", description="Emails interview and assessment alerts.",
                         impl=impl, method="alert", **kw)
