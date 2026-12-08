#!/usr/bin/env python3
"""
Migrações aditivas com trava (card S2.2).

Critérios do card, um bloco de testes cada:
- só ADD, nunca DROP ou RENAME; BEGIN IMMEDIATE e lockfile; backup antes-vN;
- código com versão menor que a do banco segue com aviso;
- se ensure_schema falhar, o watcher arquiva o JSONL mesmo assim;
- concorrência.

Tudo em tmp_path. O banco "antigo" é escrito à mão com um pedaço do schema de
antes das colunas novas (sem user_version), e os gabaritos (linhas, colunas,
versões, nomes de backup) são escritos à mão, não lidos do db.py.
"""
import json
import os
import sqlite3
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db  # noqa: E402
import watcher  # noqa: E402
from identity import PlayerIdentity  # noqa: E402

# matches como era antes do placar do ponto de vista do humano e da série, e
# rounds antes de human_side/counted/freeze_end_tick.
SCHEMA_ANTIGO = """
CREATE TABLE matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    demo_name TEXT UNIQUE NOT NULL,
    map TEXT,
    played_at TEXT,
    score_ct INTEGER,
    score_t INTEGER,
    duration_minutes INTEGER,
    demo_path TEXT,
    player_name TEXT
);
CREATE TABLE rounds (
    match_id INTEGER NOT NULL REFERENCES matches(id),
    round_num INTEGER,
    winner_side TEXT,
    reason TEXT,
    bomb_plant INTEGER,
    bomb_site TEXT,
    start_tick INTEGER,
    end_tick INTEGER
);
INSERT INTO matches (demo_name, map, score_ct, score_t) VALUES
    ('events_1_map1', 'de_mirage', 13, 7),
    ('events_2_map1', 'de_inferno', 9, 13),
    ('events_3_map1', 'de_nuke', 13, 11);
INSERT INTO rounds (match_id, round_num, winner_side) VALUES
    (1, 1, 't'), (1, 2, 'ct'), (2, 1, 'ct');
"""
PARTIDAS_ANTIGAS = [("events_1_map1", "de_mirage", 13, 7),
                    ("events_2_map1", "de_inferno", 9, 13),
                    ("events_3_map1", "de_nuke", 13, 11)]


def _banco_antigo(caminho):
    conn = sqlite3.connect(caminho)
    conn.executescript(SCHEMA_ANTIGO)
    conn.close()
    return caminho


def _versao(caminho):
    conn = sqlite3.connect(caminho)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _partidas(caminho):
    conn = sqlite3.connect(caminho)
    try:
        return conn.execute(
            "SELECT demo_name, map, score_ct, score_t FROM matches ORDER BY id").fetchall()
    finally:
        conn.close()


def _colunas(caminho, tabela):
    conn = sqlite3.connect(caminho)
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({tabela})")}
    finally:
        conn.close()


def _arquivos(pasta):
    return sorted(p.name for p in Path(pasta).iterdir())


# ----------------------------------------------------- versão e backup antes-vN

def test_banco_antigo_sem_user_version_vai_para_v2_sem_perder_linha(tmp_path):
    banco = _banco_antigo(tmp_path / "cs2.db")
    assert _versao(banco) == 0

    assert db.ensure_schema(str(banco)) == 2

    assert _versao(banco) == 2
    assert _partidas(banco) == PARTIDAS_ANTIGAS
    assert {"score_mine", "score_theirs", "outcome", "series_num_maps", "source"} <= _colunas(
        banco, "matches")
    assert {"human_side", "counted", "freeze_end_tick"} <= _colunas(banco, "rounds")
    conn = sqlite3.connect(banco)
    assert conn.execute("SELECT COUNT(*) FROM rounds").fetchone()[0] == 3
    # Os índices do schema de base também chegaram ao banco antigo.
    indices = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    conn.close()
    assert {"idx_rounds_match", "idx_matches_played"} <= indices


def test_backup_antes_v2_e_o_banco_de_antes_pela_api_de_backup(tmp_path):
    banco = _banco_antigo(tmp_path / "cs2.db")
    db.ensure_schema(str(banco))

    assert _arquivos(tmp_path) == ["cs2.antes-v2.db", "cs2.db"]
    copia = tmp_path / "cs2.antes-v2.db"
    assert _versao(copia) == 0
    assert _partidas(copia) == PARTIDAS_ANTIGAS
    assert "score_mine" not in _colunas(copia, "matches")


def test_backup_existente_nunca_e_sobrescrito(tmp_path):
    banco = _banco_antigo(tmp_path / "cs2.db")
    (tmp_path / "cs2.antes-v2.db").write_bytes(b"backup de outro dia")

    db.ensure_schema(str(banco))

    assert (tmp_path / "cs2.antes-v2.db").read_bytes() == b"backup de outro dia"
    assert _partidas(tmp_path / "cs2.antes-v2-2.db") == PARTIDAS_ANTIGAS


def test_banco_ja_migrado_nao_faz_backup_de_novo(tmp_path):
    banco = _banco_antigo(tmp_path / "cs2.db")
    db.ensure_schema(str(banco))
    db.init_db(str(banco)).close()
    db.ensure_schema(str(banco))

    assert _arquivos(tmp_path) == ["cs2.antes-v2.db", "cs2.db"]
    assert _versao(banco) == 2


def test_banco_novo_nasce_em_v2_sem_backup(tmp_path):
    banco = tmp_path / "novo.db"
    db.init_db(str(banco)).close()

    assert _versao(banco) == 2
    assert _arquivos(tmp_path) == ["novo.db"]
    assert "round_stats" in {r[0] for r in sqlite3.connect(banco).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


# ----------------------------------------------------- só ADD

def _migracao(versao, passo):
    return types.SimpleNamespace(VERSAO=versao, DESCRICAO="teste", aplicar=passo)


def _base_e(*extras):
    from migrations import m0001_base, m0002_colunas_novas
    return [m0001_base, m0002_colunas_novas, *extras]


@pytest.mark.parametrize("sql", [
    "DROP TABLE kills",
    "drop index idx_kills_match",
    "ALTER TABLE matches DROP COLUMN outcome",
    "ALTER TABLE matches RENAME COLUMN outcome TO resultado",
    "ALTER TABLE kills RENAME TO abates",
])
def test_executar_recusa_drop_e_rename(tmp_path, sql):
    banco = tmp_path / "cs2.db"
    db.init_db(str(banco)).close()
    v3 = _migracao(3, lambda conn, executar: executar(sql))

    with pytest.raises(db.MigracaoProibida):
        db.ensure_schema(str(banco), migracoes=_base_e(v3))

    assert _versao(banco) == 2
    assert "kills" in {r[0] for r in sqlite3.connect(banco).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "outcome" in _colunas(banco, "matches")


@pytest.mark.parametrize("sql", [
    "DROP TABLE kills",
    "ALTER TABLE kills RENAME TO abates",
    "ALTER TABLE matches ADD COLUMN por_fora INTEGER",
])
def test_autorizador_barra_drop_e_alter_fora_do_executar(tmp_path, sql):
    """A segunda rede: SQL direto na conexão, sem passar pelo executar."""
    banco = tmp_path / "cs2.db"
    db.init_db(str(banco)).close()
    v3 = _migracao(3, lambda conn, executar: conn.execute(sql))

    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        db.ensure_schema(str(banco), migracoes=_base_e(v3))

    assert _versao(banco) == 2
    assert "por_fora" not in _colunas(banco, "matches")


def test_migracao_que_falha_no_meio_desfaz_tudo(tmp_path):
    banco = tmp_path / "cs2.db"
    db.init_db(str(banco)).close()

    def passo(conn, executar):
        executar("ALTER TABLE matches ADD COLUMN bot_suite TEXT")
        raise RuntimeError("falhou no meio")

    with pytest.raises(RuntimeError, match="falhou no meio"):
        db.ensure_schema(str(banco), migracoes=_base_e(_migracao(3, passo)))

    assert _versao(banco) == 2
    assert "bot_suite" not in _colunas(banco, "matches")
    assert not (tmp_path / "cs2.db-migracao.lock").exists()


def test_migracao_aditiva_passa_e_grava_a_versao(tmp_path):
    banco = tmp_path / "cs2.db"
    db.init_db(str(banco)).close()
    v3 = _migracao(3, lambda conn, executar: executar(
        "ALTER TABLE matches ADD COLUMN bot_suite TEXT"))

    assert db.ensure_schema(str(banco), migracoes=_base_e(v3)) == 3

    assert "bot_suite" in _colunas(banco, "matches")
    # Banco de v2 com tabela ganha o backup antes-v3.
    assert _arquivos(tmp_path) == ["cs2.antes-v3.db", "cs2.db"]
    assert _versao(tmp_path / "cs2.antes-v3.db") == 2


def test_nenhuma_migracao_publicada_tem_drop_ou_rename():
    pasta = ROOT / "migrations"
    modulos = sorted(pasta.glob("m*.py"))
    assert [p.name for p in modulos] == ["m0001_base.py", "m0002_colunas_novas.py"]
    for modulo in modulos:
        assert not db._PROIBIDO.search(modulo.read_text(encoding="utf-8")), modulo.name


# ----------------------------------------------------- código mais velho que o banco

def test_codigo_com_versao_menor_que_a_do_banco_segue_com_aviso(tmp_path, capsys):
    banco = tmp_path / "cs2.db"
    db.init_db(str(banco)).close()
    conn = sqlite3.connect(banco)
    conn.execute("PRAGMA user_version = 7")
    conn.close()

    conn = db.init_db(str(banco))
    conn.execute("INSERT INTO matches (demo_name, map) VALUES ('events_9_map1', 'de_anubis')")
    conn.commit()
    conn.close()

    saida = capsys.readouterr().out
    assert "[MIGRACAO] [AVISO] banco em v7, este código conhece até v2" in saida
    assert _versao(banco) == 7
    assert _partidas(banco) == [("events_9_map1", "de_anubis", None, None)]
    assert _arquivos(tmp_path) == ["cs2.db"]


# ----------------------------------------------------- lockfile e BEGIN IMMEDIATE

def test_lockfile_de_outro_processo_faz_esperar_e_desistir_sem_tocar(tmp_path):
    banco = _banco_antigo(tmp_path / "cs2.db")
    trava = tmp_path / "cs2.db-migracao.lock"
    trava.write_text("4242\n")

    with pytest.raises(db.MigracaoTravada):
        db.ensure_schema(str(banco), espera_s=0.3)

    assert _versao(banco) == 0
    assert trava.read_text() == "4242\n"  # a trava dos outros não é dele
    assert _arquivos(tmp_path) == ["cs2.db", "cs2.db-migracao.lock"]


def test_lockfile_velho_e_removido_e_a_migracao_segue(tmp_path, capsys):
    banco = _banco_antigo(tmp_path / "cs2.db")
    trava = tmp_path / "cs2.db-migracao.lock"
    trava.write_text("4242\n")
    velho = time.time() - 3600
    os.utime(trava, (velho, velho))

    assert db.ensure_schema(str(banco), espera_s=0.3) == 2

    assert "processo morto no meio" in capsys.readouterr().out
    assert _arquivos(tmp_path) == ["cs2.antes-v2.db", "cs2.db"]


def test_begin_immediate_espera_quem_esta_escrevendo(tmp_path):
    """Outra conexão com transação de escrita aberta: a migração não entra
    (BEGIN IMMEDIATE dá 'database is locked'), não faz backup e solta a trava."""
    banco = _banco_antigo(tmp_path / "cs2.db")
    escritor = sqlite3.connect(banco, isolation_level=None)
    escritor.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            db.ensure_schema(str(banco), espera_s=0.3)
    finally:
        escritor.execute("ROLLBACK")
        escritor.close()

    assert _versao(banco) == 0
    assert _arquivos(tmp_path) == ["cs2.db"]


# ----------------------------------------------------- concorrência

def _em_paralelo(n, alvo):
    barreira = threading.Barrier(n)
    resultados, erros = [], []

    def rodar(i):
        try:
            barreira.wait()
            resultados.append(alvo(i))
        except Exception as exc:  # noqa: BLE001 - o teste confere a lista
            erros.append(exc)

    threads = [threading.Thread(target=rodar, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return resultados, erros


def test_oito_migradores_ao_mesmo_tempo_migram_uma_vez(tmp_path):
    banco = _banco_antigo(tmp_path / "cs2.db")

    resultados, erros = _em_paralelo(8, lambda i: db.ensure_schema(str(banco), espera_s=30))

    assert erros == []
    assert resultados == [2] * 8
    assert _versao(banco) == 2
    assert _partidas(banco) == PARTIDAS_ANTIGAS
    # Um backup só, e nenhum lockfile nem .parcial sobrando.
    assert _arquivos(tmp_path) == ["cs2.antes-v2.db", "cs2.db"]


def test_ingestoes_concorrentes_com_a_migracao_nao_perdem_partida(tmp_path):
    banco = _banco_antigo(tmp_path / "cs2.db")

    def abrir_e_gravar(i):
        conn = db.init_db(str(banco))
        conn.execute("PRAGMA busy_timeout = 30000")
        with conn:
            conn.execute("INSERT INTO matches (demo_name, map, score_ct, score_t) "
                         "VALUES (?, 'de_ancient', 13, ?)", (f"events_{100 + i}_map1", i))
        conn.close()
        return i

    resultados, erros = _em_paralelo(6, abrir_e_gravar)

    assert erros == []
    assert sorted(resultados) == [0, 1, 2, 3, 4, 5]
    nomes = [p[0] for p in _partidas(banco)]
    assert nomes[:3] == ["events_1_map1", "events_2_map1", "events_3_map1"]
    assert sorted(nomes[3:]) == [f"events_{100 + i}_map1" for i in range(6)]
    assert _versao(banco) == 2


# ----------------------------------------------------- watcher

HUMANO = "cobaia"
IDENT = PlayerIdentity(name=HUMANO, steamid="76561190000000001")
PARTIDA = [
    {"type": "round_start", "round_num": 1, "tick": 1000, "human_side": "t"},
    {"type": "round_end", "round_num": 1, "tick": 1900, "winner": "t", "reason": "ct_killed"},
    {"type": "round_officially_ended", "round_num": 1, "tick": 1950},
]


def _watcher(tmp_path, monkeypatch, banco):
    eventos = tmp_path / "events-live"
    eventos.mkdir()
    (eventos / "current.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in PARTIDA), encoding="utf-8")
    gerados = []
    monkeypatch.setattr(watcher, "generate_report", lambda *a, **k: gerados.append("report"))
    monkeypatch.setattr(watcher, "generate_home", lambda *a, **k: gerados.append("home"))
    w = watcher.MatchWatcher(
        demo_dir=tmp_path / "demos", identity=IDENT, db_path=str(banco),
        report_path=str(tmp_path / "report.html"), home_path=str(tmp_path / "home.html"),
        mode="matchzy", demos_live_dir=tmp_path / "demos-live",
        stats_live_dir=tmp_path / "stats-live", events_live_dir=eventos,
    )
    w._current_map = "de_mirage"
    return w, eventos, gerados


def test_watcher_arquiva_o_jsonl_quando_o_ensure_schema_falha(tmp_path, monkeypatch, capsys):
    """Falha de verdade: banco antigo (precisa migrar) e lockfile preso por
    outro processo, com a espera encolhida."""
    banco = _banco_antigo(tmp_path / "cs2.db")
    (tmp_path / "cs2.db-migracao.lock").write_text("4242\n")
    monkeypatch.setattr(db, "LOCK_ESPERA_S", 0.2)
    w, eventos, gerados = _watcher(tmp_path, monkeypatch, banco)

    w.on_matchzy_map_finished("77", 1, "team1")

    assert _arquivos(eventos) == ["events_77_map1.jsonl"]
    assert (eventos / "events_77_map1.jsonl").read_text(encoding="utf-8").count("\n") == 3
    assert _partidas(banco) == PARTIDAS_ANTIGAS
    assert _versao(banco) == 0
    assert gerados == []
    saida = capsys.readouterr().out
    assert "[PIPELINE] [ERRO] O schema do banco não ficou pronto" in saida
    assert "tools/reingest_events.py" in saida


def test_watcher_arquiva_mesmo_com_banco_ilegivel(tmp_path, monkeypatch):
    banco = tmp_path / "cs2.db"
    banco.write_bytes(b"isto nao e um banco sqlite" * 200)
    w, eventos, gerados = _watcher(tmp_path, monkeypatch, banco)

    w.on_matchzy_map_finished("78", 1, "team1")

    assert _arquivos(eventos) == ["events_78_map1.jsonl"]
    assert gerados == []


def test_watcher_com_schema_ok_migra_e_ingere(tmp_path, monkeypatch):
    banco = _banco_antigo(tmp_path / "cs2.db")
    w, eventos, gerados = _watcher(tmp_path, monkeypatch, banco)

    w.on_matchzy_map_finished("79", 1, "team1")

    assert _arquivos(eventos) == ["events_79_map1.jsonl"]
    assert _versao(banco) == 2
    assert [p[0] for p in _partidas(banco)] == [
        "events_1_map1", "events_2_map1", "events_3_map1", "events_79_map1"]
    assert gerados == ["report", "home"]
    assert (tmp_path / "cs2.antes-v2.db").exists()
