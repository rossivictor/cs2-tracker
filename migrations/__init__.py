"""
Migrações do schema do SQLite (card S2.2), em ordem de versão.

Cada módulo `mNNNN_<nome>.py` traz:
- `VERSAO`: o `PRAGMA user_version` que o banco ganha depois dele;
- `DESCRICAO`: uma linha;
- `aplicar(conn, executar)`: o passo. Todo SQL que escreve passa pelo
  `executar`, que só aceita schema que cresce (ver `db.ensure_schema`).

Migração publicada não muda: o passo seguinte é um módulo novo, com a versão
seguinte, registrado em MIGRACOES.
"""

from migrations import m0001_base, m0002_colunas_novas

MIGRACOES = [m0001_base, m0002_colunas_novas]
