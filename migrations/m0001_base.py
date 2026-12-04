"""
v1: o schema de antes da S2, como o `init_db` o deixava.

Tabelas com CREATE TABLE IF NOT EXISTS, as colunas que bancos antigos ainda
não têm com ALTER TABLE ADD COLUMN e os índices com CREATE INDEX IF NOT
EXISTS. Num banco que o código de antes já abriu, nada disso muda o schema:
a migração só grava o user_version 1. Os ALTERs saem daqui para migrações
próprias no S2.3.
"""

import db

VERSAO = 1
DESCRICAO = "schema de base: tabelas, colunas e índices de antes da S2"


def aplicar(conn, executar):
    executar(db.SCHEMA)
    for tabela, colunas in (
        ("matches", db._NEW_MATCH_COLUMNS),
        ("rounds", db._NEW_ROUND_COLUMNS),
        ("kills", db._NEW_EVENT_COLUMNS),
        ("damages", db._NEW_EVENT_COLUMNS),
        ("damages", db._NEW_DAMAGE_COLUMNS),
        ("player_positions", db._NEW_POSITION_COLUMNS),
    ):
        db._migrate_columns(conn, tabela, colunas, executar)
    # Depois das colunas: os índices usam colunas que bancos antigos não tinham.
    executar(db.INDEXES)
