"""Constrói/inspeciona o índice RAG de protocolos.

Sem [rag]/chave OpenAI, usa a recuperação por saco-de-palavras (offline). Com o
extra [rag], persiste em Chroma com embeddings.

Ex.: python scripts/build_rag_index.py --query "queda de spo2 e frequência respiratória"
"""

from __future__ import annotations

import argparse

from health_buddy.rag.store import KnowledgeBase


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--query", default="news2 resposta de emergência")
    ap.add_argument("--k", type=int, default=3)
    args = ap.parse_args()

    kb = KnowledgeBase().load_default()
    print(f"Fontes indexadas: {sorted(kb.sources())}\n")
    print(f'Busca: "{args.query}"')
    for d in kb.search(args.query, k=args.k):
        print(f"  [{d.source}] score={d.score} — {d.text[:90]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
