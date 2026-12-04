#!/usr/bin/env python3
"""
O banco fora do parser (card S2.1): o `db.py` abre e migra o SQLite sem a
pilha de parse de demo, e o `parser` continua servindo os mesmos nomes.

Os gabaritos (tabelas, índices e colunas migradas) são escritos à mão a partir
do schema de antes do movimento, não lidos do próprio `db.SCHEMA`.
"""
import importlib
import sqlite3
import sys

import pytest

TABELAS = {
    "matches", "rounds", "kills", "damages", "player_positions",
    "player_blinds", "round_stats",
}
INDICES = {
    "idx_rounds_match", "idx_kills_match", "idx_kills_tick", "idx_damages_match",
    "idx_pos_match", "idx_matches_played", "idx_blinds_match", "idx_rstats_match",
}
NOMES_REEXPORTADOS = (
    "SCHEMA", "INDEXES", "_NEW_MATCH_COLUMNS", "_NEW_EVENT_COLUMNS",
    "_NEW_DAMAGE_COLUMNS", "_NEW_ROUND_COLUMNS", "_NEW_POSITION_COLUMNS",
    "_migrate_columns", "_migrate_matches_columns", "init_db",
)


@pytest.fixture
def db_sem_awpy(monkeypatch):
    """Importa o `db` do zero com awpy e polars barrados: `sys.modules[x] =
    None` faz qualquer `import x` levantar ImportError."""
    for nome in ("awpy", "polars", "parser"):
        monkeypatch.setitem(sys.modules, nome, None)
    monkeypatch.delitem(sys.modules, "db", raising=False)
    return importlib.import_module("db")


def test_db_importa_sem_awpy_nem_polars(db_sem_awpy):
    assert callable(db_sem_awpy.init_db)


def test_barreira_do_teste_pega_quem_importa_awpy(monkeypatch):
    """Controle: a mesma barreira derruba o import do parser, que importa
    awpy e polars. Sem isso, o teste acima passaria com qualquer barreira."""
    for nome in ("awpy", "polars"):
        monkeypatch.setitem(sys.modules, nome, None)
    monkeypatch.delitem(sys.modules, "parser", raising=False)
    with pytest.raises(ImportError):
        importlib.import_module("parser")


def test_init_db_sem_awpy_cria_schema_completo(db_sem_awpy, tmp_path):
    banco = tmp_path / "s21.db"
    conn = db_sem_awpy.init_db(str(banco))
    try:
        objetos = conn.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall()
        assert {n for t, n in objetos if t == "table"} == TABELAS
        assert {n for t, n in objetos if t == "index"} == INDICES
    finally:
        conn.close()


def test_init_db_migra_banco_antigo_sem_as_colunas_novas(db_sem_awpy, tmp_path):
    """Banco de antes das colunas novas: o init_db acrescenta as que faltam
    e preserva a linha que já existia."""
    banco = tmp_path / "antigo.db"
    velho = sqlite3.connect(banco)
    # Só as colunas de antes das migrações (played_at entra porque o índice
    # idx_matches_played depende dela).
    velho.execute("CREATE TABLE matches (id INTEGER PRIMARY KEY, demo_name TEXT UNIQUE, "
                  "map TEXT, played_at TEXT)")
    velho.execute("CREATE TABLE damages (match_id INTEGER, round_num INTEGER, "
                  "dmg_health INTEGER)")
    velho.execute("INSERT INTO matches (demo_name, map, played_at) "
                  "VALUES ('events_1_map0', 'de_mirage', '2026-12-01T20:00:00')")
    velho.commit()
    velho.close()

    conn = db_sem_awpy.init_db(str(banco))
    try:
        cols_matches = {r[1] for r in conn.execute("PRAGMA table_info(matches)")}
        cols_damages = {r[1] for r in conn.execute("PRAGMA table_info(damages)")}
        assert {"source", "score_mine", "score_theirs", "outcome",
                "series_num_maps"} <= cols_matches
        assert {"post_mortem", "dmg_health_raw"} <= cols_damages
        assert conn.execute("SELECT demo_name, source FROM matches").fetchall() == [
            ("events_1_map0", "demo"),
        ]
    finally:
        conn.close()


def test_parser_reexporta_os_mesmos_objetos_do_db():
    """Quem importa do parser (watcher, tools/reingest_*, testes) recebe o
    objeto do db.py, não uma cópia que poderia divergir."""
    import db
    import parser

    for nome in NOMES_REEXPORTADOS:
        assert getattr(parser, nome) is getattr(db, nome), nome
