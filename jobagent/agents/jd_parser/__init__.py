"""JD Parser agent: rule-based job-description analysis and eligibility."""
from .agent import JDParserAgent
from .parser import JDParser

__all__ = ["JDParser", "JDParserAgent"]
