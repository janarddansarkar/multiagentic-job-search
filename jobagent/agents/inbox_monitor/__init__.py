"""Inbox Monitor agent: classifies replies from companies you applied to."""
from .agent import InboxMonitorAgent
from .monitor import InboxMonitor, classify

__all__ = ["InboxMonitor", "InboxMonitorAgent", "classify"]
