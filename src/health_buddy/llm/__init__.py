"""Camada LLM: GPT como relator/triager aterrado (nunca detector)."""

from health_buddy.llm.interpreter import triage
from health_buddy.llm.report import build_report

__all__ = ["triage", "build_report"]
