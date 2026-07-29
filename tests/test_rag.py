"""RAG: recuperação por similaridade e fontes verificáveis."""

from health_buddy.rag.store import KnowledgeBase


def test_search_returns_relevant_source():
    kb = KnowledgeBase().load_default()
    docs = kb.search("sepse qsofa lactato antibiótico", k=2)
    assert docs
    assert any(d.source == "SSC-Sepsis-2021" for d in docs)


def test_all_sources_are_known():
    kb = KnowledgeBase().load_default()
    docs = kb.search("news2 resposta de emergência", k=3)
    assert all(d.source in kb.sources() for d in docs)
