from ..base import CodeAgent


class JobSearchAgent(CodeAgent):
    """ADK agent: input [profile] -> output list of job dicts."""

    def __init__(self, impl, **kw):
        super().__init__(name="job_search", description="Finds and pre-filters jobs from the configured boards.",
                         impl=impl, method="search", **kw)
