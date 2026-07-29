"""Configuração de testes.

O ambiente é fixado ANTES de qualquer import do `health_buddy`, porque as
settings são cacheadas na primeira leitura:

- `FORCE_MOCK_SERVICES` desliga todo provedor externo, então a suíte roda offline
  mesmo com um `.env` real presente (senão os testes chamariam o LLM de verdade);
- `DATABASE_URL` aponta para SQLite em memória, para os testes não escreverem no
  banco de desenvolvimento do repositório;
- `SEED_DEMO_PATIENTS=false` mantém a base determinística — cada teste cria os
  pacientes de que precisa.
"""

import os

os.environ["FORCE_MOCK_SERVICES"] = "true"
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
os.environ["SEED_DEMO_PATIENTS"] = "false"
os.environ["HB_ENV"] = "development"
os.environ.setdefault("DEMO_PASSWORD", "saude123")
