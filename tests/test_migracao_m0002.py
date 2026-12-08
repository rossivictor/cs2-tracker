#!/usr/bin/env python3
"""
ALTERs viram migrações (card S2.3): a m0002 absorve os ALTER TABLE ADD COLUMN
que o `init_db` fazia, com `series_num_maps`.

Critério: "0002+ com series_num_maps; sem diferença de dados". Três bancos
chegam à v2 e têm de ficar com o mesmo schema:
- banco novo (vazio);
- banco v1 do código de antes do S2.3, que já tem as colunas (o do Victor);
- banco v1 antigo, sem elas.

Os gabaritos (colunas, tipos, defaults e linhas) são escritos à mão, não lidos
da m0002. Tudo em tmp_path.
"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db  # noqa: E402

# Colunas que a m0002 garante, com (tipo, default), escritas à mão a partir
# dos `_NEW_*_COLUMNS` de antes do S2.3.
COLUNAS_M0002 = {
    "matches": {
        "source": ("TEXT", "'demo'"), "agg_kills": ("INTEGER", None),
        "agg_deaths": ("INTEGER", None), "agg_assists": ("INTEGER", None),
        "agg_damage": ("INTEGER", None), "agg_hs_kills": ("INTEGER", None),
        "agg_shots_fired": ("INTEGER", None), "agg_shots_hit": ("INTEGER", None),
        "score_mine": ("INTEGER", None), "score_theirs": ("INTEGER", None),
        "score_source": ("TEXT", None), "outcome": ("TEXT", None),
        "series_num_maps": ("INTEGER", None),
    },
    "rounds": {"human_side": ("TEXT", None), "counted": ("INTEGER", "1"),
               "freeze_end_tick": ("INTEGER", None)},
    "kills": {"post_mortem": ("INTEGER", "0")},
    "damages": {"post_mortem": ("INTEGER", "0"), "dmg_health_raw": ("INTEGER", None)},
    "player_positions": {
        "flash_duration": ("REAL", None), "equip_value": ("INTEGER", None),
        "armor": ("INTEGER", None), "has_helmet": ("INTEGER", None),
        "has_defuser": ("INTEGER", None), "player_name": ("TEXT", None),
        "is_human": ("INTEGER", None),
    },
}

# As cinco tabelas como eram antes de qualquer coluna da m0002 (à mão).
TABELAS_SEM_COLUNAS = """
CREATE TABLE matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, demo_name TEXT UNIQUE NOT NULL,
    map TEXT, played_at TEXT, score_ct INTEGER, score_t INTEGER,
    duration_minutes INTEGER, demo_path TEXT, player_name TEXT);
CREATE TABLE rounds (
    match_id INTEGER NOT NULL REFERENCES matches(id), round_num INTEGER,
    winner_side TEXT, reason TEXT, bomb_plant INTEGER, bomb_site TEXT,
    start_tick INTEGER, end_tick INTEGER);
CREATE TABLE kills (
    match_id INTEGER NOT NULL REFERENCES matches(id), round_num INTEGER,
    tick INTEGER, attacker_name TEXT, attacker_steamid TEXT, attacker_side TEXT,
    victim_name TEXT, victim_steamid TEXT, victim_side TEXT, weapon TEXT,
    headshot INTEGER, distance REAL, attacker_is_human INTEGER,
    victim_is_human INTEGER);
CREATE TABLE damages (
    match_id INTEGER NOT NULL REFERENCES matches(id), round_num INTEGER,
    tick INTEGER, attacker_name TEXT, attacker_steamid TEXT, victim_name TEXT,
    victim_steamid TEXT, weapon TEXT, hitgroup TEXT, dmg_health INTEGER,
    dmg_armor INTEGER, attacker_is_human INTEGER, victim_is_human INTEGER);
CREATE TABLE player_positions (
    match_id INTEGER NOT NULL REFERENCES matches(id), round_num INTEGER,
    tick INTEGER, x REAL, y REAL, z REAL, side TEXT, place TEXT, health INTEGER);
"""

LINHAS_BASE = """
INSERT INTO matches (demo_name, map, played_at, score_ct, score_t, player_name)
    VALUES ('events_1_map1', 'de_mirage', '2026-12-01T20:00:00', 13, 7, 'cobaia');
INSERT INTO rounds (match_id, round_num, winner_side) VALUES (1, 1, 't'), (1, 2, 'ct');
INSERT INTO kills (match_id, round_num, tick, attacker_name, victim_name, weapon, headshot)
    VALUES (1, 1, 1500, 'cobaia', 'bot_a', 'ak47', 1);
INSERT INTO damages (match_id, round_num, tick, attacker_name, victim_name, dmg_health)
    VALUES (1, 1, 1490, 'cobaia', 'bot_a', 100);
INSERT INTO player_positions (match_id, round_num, tick, x, y, z, health)
    VALUES (1, 1, 1400, 1.5, -2.0, 0.0, 100);
"""


def _abrir(caminho):
    return sqlite3.connect(caminho)


def _banco_v1_com_colunas(caminho):
    """Como o `init_db` de antes do S2.3 deixava o banco: o schema de base
    (que já trazia quase todas as colunas novas), o ALTER do series_num_maps,
    os índices e o user_version 1. Com uma partida de dados em todas as
    colunas da m0002."""
    conn = _abrir(caminho)
    conn.executescript(db.SCHEMA)
    conn.executescript("ALTER TABLE matches ADD COLUMN series_num_maps INTEGER;")
    conn.executescript(db.INDEXES)
    conn.executescript(LINHAS_BASE + """
        UPDATE matches SET source = 'events', agg_kills = 21, score_mine = 13,
            score_theirs = 7, score_source = 'events', outcome = 'win',
            series_num_maps = 3;
        UPDATE rounds SET human_side = 't', counted = 0, freeze_end_tick = 1100
            WHERE round_num = 2;
        UPDATE kills SET post_mortem = 1;
        UPDATE damages SET post_mortem = 1, dmg_health_raw = 140;
        UPDATE player_positions SET armor = 100, player_name = 'cobaia', is_human = 1;
        PRAGMA user_version = 1;
    """)
    conn.close()
    return caminho


def _banco_v1_sem_colunas(caminho):
    """Banco em v1 cujas tabelas nunca ganharam as colunas novas."""
    conn = _abrir(caminho)
    conn.executescript(TABELAS_SEM_COLUNAS)
    conn.executescript(db.SCHEMA)  # IF NOT EXISTS: só cria player_blinds e round_stats
    conn.executescript(db.INDEXES)
    conn.executescript(LINHAS_BASE + "PRAGMA user_version = 1;")
    conn.close()
    return caminho


def _schema(caminho):
    """Por tabela, o conjunto (nome, tipo, notnull, default, pk) e os índices.
    Conjunto e não lista: ADD COLUMN põe a coluna no fim, e a ordem num banco
    antigo difere da de um banco novo (ver a docstring da m0002)."""
    conn = _abrir(caminho)
    try:
        tabelas = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        colunas = {t: {tuple(r[1:6]) for r in conn.execute(f"PRAGMA table_info({t})")}
                   for t in tabelas}
        indices = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
        return colunas, indices
    finally:
        conn.close()


def _sql_mestre(caminho):
    conn = _abrir(caminho)
    try:
        return conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    finally:
        conn.close()


def _linhas(caminho):
    conn = _abrir(caminho)
    try:
        tabelas = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
                for t in tabelas}
    finally:
        conn.close()


def _consulta(caminho, sql):
    conn = _abrir(caminho)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _versao(caminho):
    return _consulta(caminho, "PRAGMA user_version")[0][0]


def _tem_colunas_m0002(caminho):
    colunas, _ = _schema(caminho)
    for tabela, esperadas in COLUNAS_M0002.items():
        por_nome = {c[0]: (c[1], c[3]) for c in colunas[tabela]}
        for nome, tipo_default in esperadas.items():
            assert por_nome.get(nome) == tipo_default, (tabela, nome, por_nome.get(nome))


# ----------------------------------------------------- banco novo

def test_banco_novo_nasce_em_v2_com_series_num_maps(tmp_path):
    banco = tmp_path / "novo.db"
    db.init_db(str(banco)).close()

    assert _versao(banco) == 2
    _tem_colunas_m0002(banco)
    assert ("series_num_maps", "INTEGER", 0, None, 0) in _schema(banco)[0]["matches"]


# ----------------------------------------------------- banco v1 que já tem as colunas

def test_banco_v1_com_as_colunas_so_ganha_a_versao_sem_diferenca(tmp_path):
    banco = _banco_v1_com_colunas(tmp_path / "cs2.db")
    mestre_antes, linhas_antes = _sql_mestre(banco), _linhas(banco)

    assert db.ensure_schema(str(banco)) == 2

    assert _versao(banco) == 2
    # Nenhum ALTER: o SQL de cada tabela no sqlite_master é o mesmo de antes.
    assert _sql_mestre(banco) == mestre_antes
    assert _linhas(banco) == linhas_antes
    assert _consulta(banco, "SELECT demo_name, source, agg_kills, score_mine, score_theirs, "
                            "outcome, series_num_maps FROM matches") == [
        ("events_1_map1", "events", 21, 13, 7, "win", 3)]
    assert _consulta(banco, "SELECT round_num, human_side, counted, freeze_end_tick "
                            "FROM rounds ORDER BY round_num") == [
        (1, None, 1, None), (2, "t", 0, 1100)]
    assert _consulta(banco, "SELECT post_mortem, dmg_health_raw FROM damages") == [(1, 140)]
    # O backup antes-v2 é o banco de antes, ainda em v1.
    copia = tmp_path / "cs2.antes-v2.db"
    assert _versao(copia) == 1
    assert _linhas(copia) == linhas_antes


# ----------------------------------------------------- banco v1 antigo, sem as colunas

def test_banco_v1_sem_as_colunas_ganha_as_que_faltam_com_o_default(tmp_path):
    banco = _banco_v1_sem_colunas(tmp_path / "cs2.db")

    assert db.ensure_schema(str(banco)) == 2

    _tem_colunas_m0002(banco)
    # As colunas de antes seguem com o mesmo valor; as novas, com o default.
    assert _consulta(banco, "SELECT * FROM matches") == [
        (1, "events_1_map1", "de_mirage", "2026-12-01T20:00:00", 13, 7, None, None, "cobaia",
         "demo", None, None, None, None, None, None, None, None, None, None, None, None)]
    assert _consulta(banco, "SELECT * FROM rounds ORDER BY round_num") == [
        (1, 1, "t", None, None, None, None, None, None, 1, None),
        (1, 2, "ct", None, None, None, None, None, None, 1, None)]
    assert _consulta(banco, "SELECT weapon, headshot, post_mortem FROM kills") == [
        ("ak47", 1, 0)]
    assert _consulta(banco, "SELECT dmg_health, post_mortem, dmg_health_raw FROM damages") == [
        (100, 0, None)]
    assert _consulta(banco, "SELECT x, y, health, armor, player_name, is_human "
                            "FROM player_positions") == [(1.5, -2.0, 100, None, None, None)]


# ----------------------------------------------------- os três chegam ao mesmo schema

def test_banco_novo_e_os_dois_v1_chegam_ao_mesmo_schema(tmp_path):
    novo = tmp_path / "novo.db"
    db.init_db(str(novo)).close()
    com = _banco_v1_com_colunas(tmp_path / "com.db")
    sem = _banco_v1_sem_colunas(tmp_path / "sem.db")
    db.ensure_schema(str(com))
    db.ensure_schema(str(sem))

    assert _schema(com) == _schema(novo)
    assert _schema(sem) == _schema(novo)
    assert _versao(novo) == _versao(com) == _versao(sem) == 2


def test_m0002_aplicada_duas_vezes_nao_muda_nada(tmp_path):
    from migrations import m0002_colunas_novas

    banco = tmp_path / "novo.db"
    db.init_db(str(banco)).close()
    antes = _sql_mestre(banco)
    conn = sqlite3.connect(banco)
    executados = []
    m0002_colunas_novas.aplicar(conn, executados.append)
    conn.close()

    assert executados == []
    assert _sql_mestre(banco) == antes
