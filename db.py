"""
CS2 Tracker — Banco
====================
Schema do SQLite e abertura do banco: cria as tabelas e os índices e adiciona
as colunas novas em bancos já existentes (init_db).

Saiu do parser.py no card S2.1 por movimento puro (mesmo SQL, mesma ordem,
mesmos nomes); o parser reexporta tudo, então `from parser import init_db`
continua valendo. Este módulo não importa awpy nem polars: abrir o banco não
pode depender da pilha de parse de demo. É a base das migrações aditivas da
S2 (S2.2).
"""

import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    demo_name TEXT UNIQUE NOT NULL,
    map TEXT,
    played_at TEXT,
    score_ct INTEGER,
    score_t INTEGER,
    score_mine INTEGER,
    score_theirs INTEGER,
    score_source TEXT,
    outcome TEXT,
    duration_minutes INTEGER,
    demo_path TEXT,
    player_name TEXT,
    source TEXT DEFAULT 'demo',
    agg_kills INTEGER,
    agg_deaths INTEGER,
    agg_assists INTEGER,
    agg_damage INTEGER,
    agg_hs_kills INTEGER,
    agg_shots_fired INTEGER,
    agg_shots_hit INTEGER
);

CREATE TABLE IF NOT EXISTS rounds (
    match_id INTEGER NOT NULL REFERENCES matches(id),
    round_num INTEGER,
    winner_side TEXT,
    reason TEXT,
    bomb_plant INTEGER,
    bomb_site TEXT,
    start_tick INTEGER,
    freeze_end_tick INTEGER,
    end_tick INTEGER,
    human_side TEXT,
    counted INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS kills (
    match_id INTEGER NOT NULL REFERENCES matches(id),
    round_num INTEGER,
    tick INTEGER,
    attacker_name TEXT,
    attacker_steamid TEXT,
    attacker_side TEXT,
    victim_name TEXT,
    victim_steamid TEXT,
    victim_side TEXT,
    weapon TEXT,
    headshot INTEGER,
    distance REAL,
    attacker_is_human INTEGER,
    victim_is_human INTEGER,
    post_mortem INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS damages (
    match_id INTEGER NOT NULL REFERENCES matches(id),
    round_num INTEGER,
    tick INTEGER,
    attacker_name TEXT,
    attacker_steamid TEXT,
    victim_name TEXT,
    victim_steamid TEXT,
    weapon TEXT,
    hitgroup TEXT,
    dmg_health INTEGER,
    dmg_armor INTEGER,
    attacker_is_human INTEGER,
    victim_is_human INTEGER,
    post_mortem INTEGER DEFAULT 0,
    -- Ver clamp_damage_health: dmg_health guarda a vida REMOVIDA e esta
    -- coluna o que a fonte reportou, que pode passar de 100.
    dmg_health_raw INTEGER
);

CREATE TABLE IF NOT EXISTS player_positions (
    match_id INTEGER NOT NULL REFERENCES matches(id),
    round_num INTEGER,
    tick INTEGER,
    x REAL,
    y REAL,
    z REAL,
    side TEXT,
    place TEXT,
    health INTEGER,
    flash_duration REAL,
    equip_value INTEGER,
    armor INTEGER,
    has_helmet INTEGER,
    has_defuser INTEGER,
    -- A tabela nasceu guardando só o humano (a demo só trazia ele). A fonte
    -- 'events' traz os 10 jogadores, então passou a precisar dizer quem é
    -- quem. Linhas antigas ficam com NULL, e NULL significa "é o humano" —
    -- por isso quem consulta usa COALESCE(is_human, 1).
    player_name TEXT,
    is_human INTEGER
);

-- Flash sofrida, uma linha por evento player_blind. Tabela própria porque a
-- duração aqui é exata e discreta; pra demo o mesmo dado só existe como
-- salto de flash_duration entre amostras, e as duas coisas não somam do
-- mesmo jeito (ver stats.match_loadout).
CREATE TABLE IF NOT EXISTS player_blinds (
    match_id INTEGER NOT NULL REFERENCES matches(id),
    round_num INTEGER,
    tick INTEGER,
    attacker_name TEXT,
    attacker_side TEXT,
    victim_name TEXT,
    victim_side TEXT,
    victim_is_human INTEGER,
    duration REAL
);

-- Contadores do próprio engine (CSMatchStats_t), um registro por round por
-- jogador. O plugin emite o ACUMULADO da partida a cada round e a ingestão
-- guarda aqui o DELTA do round — entry, clutch, multi-kill, precisão e
-- utility contados pelo jogo, não derivados por janela de tique em
-- stats.py. Só existe na fonte 'events'.
CREATE TABLE IF NOT EXISTS round_stats (
    match_id INTEGER NOT NULL REFERENCES matches(id),
    round_num INTEGER,
    player_name TEXT,
    is_human INTEGER,
    side TEXT,
    kills INTEGER,
    deaths INTEGER,
    assists INTEGER,
    damage INTEGER,
    headshot_kills INTEGER,
    objective INTEGER,
    live_time INTEGER,
    shots_fired INTEGER,
    shots_on_target INTEGER,
    entry_count INTEGER,
    entry_wins INTEGER,
    clutch_1v1_count INTEGER,
    clutch_1v1_wins INTEGER,
    clutch_1v2_count INTEGER,
    clutch_1v2_wins INTEGER,
    multi_2k INTEGER,
    multi_3k INTEGER,
    multi_4k INTEGER,
    multi_5k INTEGER,
    utility_count INTEGER,
    utility_successes INTEGER,
    utility_enemies INTEGER,
    utility_damage INTEGER,
    flash_count INTEGER,
    flash_successes INTEGER,
    enemies_flashed INTEGER,
    equipment_value INTEGER,
    money_saved INTEGER,
    cash_earned INTEGER,
    kill_reward INTEGER,
    -- Estes dois são estado no fim do round, não delta: dinheiro em caixa e
    -- quanto foi gasto no round, que o jogo já dá por round.
    money INTEGER,
    cash_spent_round INTEGER
);
"""

# Nenhuma tabela filha tinha índice: só existia o UNIQUE implícito de
# matches.demo_name. Toda consulta de stats.py filtra por match_id, e
# _clear_match_children (reingestão) apaga por match_id — sem índice isso é
# varredura completa. Com 165k linhas em player_positions o custo já era
# visível, e o radar da tela de partida faz lookup por (match_id, round_num,
# tick), daí a terceira coluna no índice de posições.
INDEXES = """
CREATE INDEX IF NOT EXISTS idx_rounds_match   ON rounds(match_id, round_num);
CREATE INDEX IF NOT EXISTS idx_kills_match    ON kills(match_id, round_num);
CREATE INDEX IF NOT EXISTS idx_kills_tick     ON kills(match_id, tick);
CREATE INDEX IF NOT EXISTS idx_damages_match  ON damages(match_id, round_num);
CREATE INDEX IF NOT EXISTS idx_pos_match      ON player_positions(match_id, round_num, tick);
CREATE INDEX IF NOT EXISTS idx_matches_played ON matches(played_at);
CREATE INDEX IF NOT EXISTS idx_blinds_match   ON player_blinds(match_id, round_num);
CREATE INDEX IF NOT EXISTS idx_rstats_match   ON round_stats(match_id, round_num);
"""


_NEW_MATCH_COLUMNS = {
    "source": "TEXT DEFAULT 'demo'",
    "agg_kills": "INTEGER",
    "agg_deaths": "INTEGER",
    "agg_assists": "INTEGER",
    "agg_damage": "INTEGER",
    "agg_hs_kills": "INTEGER",
    "agg_shots_fired": "INTEGER",
    "agg_shots_hit": "INTEGER",
    # Placar do ponto de vista do humano. score_ct/score_t continuam sendo
    # rounds por LADO, que num MR12 não são o placar de ninguém (os times
    # trocam de lado no intervalo) — ver docs/features/M0.5-placar.md.
    "score_mine": "INTEGER",
    "score_theirs": "INTEGER",
    "score_source": "TEXT",
    "outcome": "TEXT",
    # Tamanho da série (1/3/5 -> BO1/BO3/BO5), lido do match_config.json no
    # momento da ingestão (ver watcher.on_matchzy_map_finished). NULL em
    # partidas ingeridas antes desta coluna existir — não dá pra
    # reconstruir isso retroativamente.
    "series_num_maps": "INTEGER",
}

_NEW_EVENT_COLUMNS = {
    # 1 = evento ocorrido depois da primeira morte do humano no round, ou
    # seja, com ele controlando um bot (takeover). Não conta pro K/D dele.
    "post_mortem": "INTEGER DEFAULT 0",
}

# Só em damages. Fica fora de _NEW_EVENT_COLUMNS porque kills não tem dano.
_NEW_DAMAGE_COLUMNS = {
    # O valor que a fonte reportou, antes do corte por vida restante — ver
    # clamp_damage_health. Guardado pra que o recálculo seja idempotente e
    # pra não destruir o dado bruto.
    "dmg_health_raw": "INTEGER",
}


_NEW_ROUND_COLUMNS = {
    # Lado do humano NESTE round, vindo do round_start do plugin. É o que
    # permite converter winner_side em vitória/derrota do humano.
    "human_side": "TEXT",
    # 0 = round que não conta pro placar (round fantasma da janela de
    # rebalanceamento de bots, round abortado por restart).
    "counted": "INTEGER DEFAULT 1",
    # Fim do freeze time. É a âncora certa pra ler o equipamento do round:
    # antes disso a compra ainda está acontecendo, depois já entra arma
    # trocada/recolhida do chão. Só a ingestão de .dem preenche (o plugin não
    # manda esse tick) — NULL nas partidas de origem 'events'.
    "freeze_end_tick": "INTEGER",
}

_NEW_POSITION_COLUMNS = {
    # Vindas de PLAYER_PROPS. NULL nas partidas ingeridas antes de
    # 21/09/2026, quando o parse era feito sem player_props — não dá pra
    # reconstruir sem reprocessar a demo.
    "flash_duration": "REAL",
    "equip_value": "INTEGER",
    "armor": "INTEGER",
    "has_helmet": "INTEGER",
    "has_defuser": "INTEGER",
    # Vindas da fonte 'events' (plugin v0.3.0), que grava os 10 jogadores e
    # não só o humano. NULL nas linhas antigas = humano.
    "player_name": "TEXT",
    "is_human": "INTEGER",
}


def _migrate_columns(conn, table, new_columns):
    """Adiciona colunas novas em bancos já existentes — CREATE TABLE IF NOT
    EXISTS não altera uma tabela que já existe, então isso cobre esse caso."""
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for col, decl in new_columns.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def _migrate_matches_columns(conn):
    _migrate_columns(conn, "matches", _NEW_MATCH_COLUMNS)


def init_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    _migrate_columns(conn, "matches", _NEW_MATCH_COLUMNS)
    _migrate_columns(conn, "rounds", _NEW_ROUND_COLUMNS)
    _migrate_columns(conn, "kills", _NEW_EVENT_COLUMNS)
    _migrate_columns(conn, "damages", _NEW_EVENT_COLUMNS)
    _migrate_columns(conn, "damages", _NEW_DAMAGE_COLUMNS)
    _migrate_columns(conn, "player_positions", _NEW_POSITION_COLUMNS)
    # Depois das migrações de coluna: CREATE INDEX IF NOT EXISTS é idempotente,
    # então isso também cria os índices em bancos antigos na primeira abertura.
    conn.executescript(INDEXES)
    conn.commit()
    return conn
