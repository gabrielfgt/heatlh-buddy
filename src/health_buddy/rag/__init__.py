"""RAG local: base de protocolos clínicos para aterrar as recomendações do GPT."""

from health_buddy.rag.store import Doc, KnowledgeBase

__all__ = ["KnowledgeBase", "Doc"]
