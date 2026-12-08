"""
CS2 Tracker — Banco
====================
Schema do SQLite e abertura do banco: cria as tabelas e os índices e leva o
banco à versão do código pelas migrações de `migrations/` (init_db).

Saiu do parser.py no card S2.1 por movimento puro (mesmo SQL, mesma ordem,
mesmos nomes); o parser reexporta tudo, então `from parser import init_db`
continua valendo. Este módulo não importa awpy nem polars: abrir o banco não
pode depender da pilha de parse de demo.

Migrações aditivas (card S2.2): o schema tem versão no `PRAGMA user_version`
e cada passo mora em `migrations/` (m0001_base é o schema de antes da S2).
`ensure_schema` aplica o que falta com lockfile, BEGIN IMMEDIATE e backup
antes-vN, e recusa DROP e RENAME; banco com versão maior que a do código
segue com aviso. O `init_db` passa por ele.

Desde o S2.3 o schema só evolui por migração: os ALTER TABLE ADD COLUMN que
moravam aqui (`_NEW_*_COLUMNS`, `_migrate_columns`) estão na m0002, e SCHEMA e
INDEXES abaixo são o schema de base da m0001, que não muda mais. Coluna ou
tabela nova é migração nova.
"""

import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


# Schema de base da v1 (m0001), congelado: não mude; coluna nova é migração.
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


# ------------------------------------------------------------ migrações (S2.2)

# Quanto um processo espera o lockfile de outro que está migrando, e a idade a
# partir da qual um lockfile é de um processo que morreu no meio (a migração
# de verdade leva segundos; 10 minutos é folga de sobra). Lidos na chamada,
# para o teste poder encolher.
LOCK_ESPERA_S = 120
LOCK_VELHO_S = 600

# Palavras que nenhuma migração pode ter fora de comentário: o schema só cresce.
_PROIBIDO = re.compile(r"\b(DROP|RENAME)\b", re.IGNORECASE)
_COMENTARIO = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)

# Segunda rede, no próprio SQLite: na conexão da migração, todo DROP é negado,
# e ALTER TABLE só passa quando vem pelo `executar` (que já recusou RENAME e
# DROP COLUMN pelo texto).
_ACOES_DROP = {
    sqlite3.SQLITE_DROP_INDEX, sqlite3.SQLITE_DROP_TABLE,
    sqlite3.SQLITE_DROP_TEMP_INDEX, sqlite3.SQLITE_DROP_TEMP_TABLE,
    sqlite3.SQLITE_DROP_TEMP_TRIGGER, sqlite3.SQLITE_DROP_TEMP_VIEW,
    sqlite3.SQLITE_DROP_TRIGGER, sqlite3.SQLITE_DROP_VIEW,
    sqlite3.SQLITE_DROP_VTABLE,
}


class MigracaoProibida(RuntimeError):
    """A migração tentou DROP ou RENAME."""


class MigracaoTravada(RuntimeError):
    """Outro processo segura o lockfile da migração além da espera."""


def _comandos(script):
    """Quebra um script SQL em comandos, um por vez. O executescript não serve
    aqui: ele faz COMMIT antes de rodar e quebraria a transação da migração."""
    comandos, atual = [], ""
    for linha in script.splitlines(keepends=True):
        atual += linha
        if sqlite3.complete_statement(atual):
            if _COMENTARIO.sub("", atual).strip().strip(";").strip():
                comandos.append(atual.strip())
            atual = ""
    if _COMENTARIO.sub("", atual).strip():
        comandos.append(atual.strip())
    return comandos


def _carregar_migracoes():
    from migrations import MIGRACOES
    return MIGRACOES


def _versao(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _caminho_lock(db_path):
    return Path(f"{db_path}-migracao.lock")


@contextmanager
def _trava(db_path, espera_s):
    """Lockfile ao lado do banco (O_EXCL): um migrador por vez, entre
    processos. Lockfile velho (processo morto no meio) é removido com aviso."""
    caminho = _caminho_lock(db_path)
    limite = time.monotonic() + espera_s
    while True:
        try:
            fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                idade = time.time() - caminho.stat().st_mtime
            except FileNotFoundError:
                continue
            if idade > LOCK_VELHO_S:
                print(f"[MIGRACAO] [AVISO] lockfile de {idade:.0f}s em {caminho.name}: "
                      f"processo morto no meio; removendo")
                caminho.unlink(missing_ok=True)
                continue
            if time.monotonic() > limite:
                raise MigracaoTravada(
                    f"{caminho} segue preso depois de {espera_s}s; outro processo migrando?")
            time.sleep(0.05)
            continue
        with os.fdopen(fd, "w") as f:
            f.write(f"{os.getpid()}\n")
        break
    try:
        yield
    finally:
        caminho.unlink(missing_ok=True)


def _nome_backup(db_path, versao):
    """`<nome>.antes-v<N><ext>` ao lado do banco; se já existe, `-2`, `-3`...
    Backup existente nunca é sobrescrito."""
    banco = Path(db_path)
    base = f"{banco.stem}.antes-v{versao}"
    destino = banco.with_name(base + banco.suffix)
    n = 2
    while destino.exists() or destino.with_name(destino.name + ".parcial").exists():
        destino = banco.with_name(f"{base}-{n}{banco.suffix}")
        n += 1
    return destino


def _backup(db_path, versao, espera_s):
    """Cópia pela API de backup do SQLite, por uma conexão só de leitura (a
    conexão da migração segura o RESERVED e não pode ser a origem). Grava em
    `.parcial` e só renomeia no fim: um backup pela metade nunca tem o nome
    final."""
    destino = _nome_backup(db_path, versao)
    parcial = destino.with_name(destino.name + ".parcial")
    origem = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro",
                             uri=True, timeout=espera_s)
    try:
        copia = sqlite3.connect(parcial)
        try:
            origem.backup(copia)
        finally:
            copia.close()
    finally:
        origem.close()
    os.rename(parcial, destino)
    return destino


class _Executor:
    """O único caminho de SQL de uma migração: recusa DROP e RENAME pelo
    texto e libera o ALTER TABLE no autorizador só durante o comando."""

    def __init__(self, conn):
        self.conn = conn
        self.alter_liberado = False

    def autorizador(self, acao, *_):
        if acao in _ACOES_DROP:
            return sqlite3.SQLITE_DENY
        if acao == sqlite3.SQLITE_ALTER_TABLE and not self.alter_liberado:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def __call__(self, script):
        for comando in _comandos(script):
            if _PROIBIDO.search(_COMENTARIO.sub("", comando)):
                raise MigracaoProibida(f"migração só adiciona; recusado: {comando[:80]}")
            self.alter_liberado = True
            try:
                self.conn.execute(comando)
            finally:
                self.alter_liberado = False


def ensure_schema(db_path, espera_s=None, migracoes=None):
    """Leva o banco à versão do código e devolve a versão em que ele ficou.

    - versão do banco igual à do código: só lê o user_version;
    - maior (banco migrado por código mais novo): segue com aviso, sem tocar;
    - menor: lockfile, BEGIN IMMEDIATE, backup antes-v<alvo> (se o banco tem
      tabela), migrações pendentes e o user_version novo, tudo numa transação.
      Falha em qualquer passo desfaz a transação e sobe a exceção.
    """
    espera_s = LOCK_ESPERA_S if espera_s is None else espera_s
    migracoes = sorted(migracoes if migracoes is not None else _carregar_migracoes(),
                       key=lambda m: m.VERSAO)
    alvo = migracoes[-1].VERSAO if migracoes else 0

    conn = sqlite3.connect(db_path, timeout=espera_s, isolation_level=None)
    try:
        atual = _versao(conn)
    finally:
        conn.close()
    if atual > alvo:
        print(f"[MIGRACAO] [AVISO] banco em v{atual}, este código conhece até v{alvo}: "
              f"segue sem migrar (as migrações só adicionam)")
        return atual
    if atual == alvo:
        return atual

    with _trava(db_path, espera_s):
        conn = sqlite3.connect(db_path, timeout=espera_s, isolation_level=None)
        executar = _Executor(conn)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                atual = _versao(conn)
                if atual >= alvo:  # outro processo migrou enquanto esperávamos
                    conn.execute("ROLLBACK")
                    return atual
                tem_tabela = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%' LIMIT 1").fetchone()
                if tem_tabela:
                    destino = _backup(db_path, alvo, espera_s)
                    print(f"[MIGRACAO] backup de v{atual} em {destino.name}")
                conn.set_authorizer(executar.autorizador)
                for migracao in migracoes:
                    if migracao.VERSAO > atual:
                        migracao.aplicar(conn, executar)
                conn.set_authorizer(None)
                conn.execute(f"PRAGMA user_version = {int(alvo)}")
                conn.execute("COMMIT")
            except BaseException:
                conn.set_authorizer(None)
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()
    print(f"[MIGRACAO] banco de v{atual} para v{alvo}")
    return alvo


def init_db(db_path):
    """Garante o schema (ensure_schema) e devolve uma conexão ao banco."""
    ensure_schema(db_path)
    return sqlite3.connect(db_path)
