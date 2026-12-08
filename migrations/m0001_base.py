"""
v1: o schema de base de antes da S2.

Tabelas com CREATE TABLE IF NOT EXISTS e índices com CREATE INDEX IF NOT
EXISTS. Num banco que o código de antes já abriu, nada disso muda o schema:
a migração só grava o user_version 1.

Até o S2.3 este passo também fazia os ALTER TABLE ADD COLUMN das colunas que
bancos antigos não tinham; eles saíram para a m0002, como previsto no S2.2.
Para quem sobe a cadeia inteira o resultado é o mesmo: nenhum índice abaixo
usa coluna da m0002, e a m0002 só acrescenta o que falta. O banco que já
está em v1 não roda este passo de novo.
"""

import db

VERSAO = 1
DESCRICAO = "schema de base: tabelas e índices de antes da S2"


def aplicar(conn, executar):
    executar(db.SCHEMA)
    executar(db.INDEXES)
