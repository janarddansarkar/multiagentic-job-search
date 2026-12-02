from ..base import CodeAgent


class JDParserAgent(CodeAgent):
    """ADK agent: input [job row] -> parsed JD dict (eligibility, skills, flags)."""

    def __init__(self, impl, **kw):
        super().__init__(name="jd_parser", description="Rule-based job description analysis.",
                         impl=impl, method="parse", **kw)
