"""
v2: as colunas que o `init_db` de antes da S2 punha com ALTER TABLE.

Antes da S2.3 elas moravam em `db.py` (`_NEW_*_COLUMNS` + `_migrate_columns`)
e a m0001 as aplicava; agora o schema só evolui por migração, e o passo fica
congelado aqui. É idempotente: confere o `PRAGMA table_info` e só faz
ADD COLUMN do que falta. O banco que já passou pela m0001 de antes (o do
Victor, em v1) já tem todas elas e só ganha o user_version 2; banco novo e
banco antigo sem as colunas ganham as que faltam, com o default de cada uma
e nenhuma outra linha alterada.

ADD COLUMN põe a coluna no fim da tabela: num banco de antes destas colunas a
ordem delas difere da de um banco novo. Reordenar exigiria recriar a tabela,
que migração aqui não faz (só acrescenta); quem lê usa nome de coluna.
"""

VERSAO = 2
DESCRICAO = "colunas novas de matches, rounds, kills, damages e player_positions"

COLUNAS = {
    "matches": {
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
    },
    "rounds": {
        # Lado do humano NESTE round, vindo do round_start do plugin. É o que
        # permite converter winner_side em vitória/derrota do humano.
        "human_side": "TEXT",
        # 0 = round que não conta pro placar (round fantasma da janela de
        # rebalanceamento de bots, round abortado por restart).
        "counted": "INTEGER DEFAULT 1",
        # Fim do freeze time. É a âncora certa pra ler o equipamento do round:
        # antes disso a compra ainda está acontecendo, depois já entra arma
        # trocada/recolhida do chão. Só a ingestão de .dem preenche (o plugin
        # não manda esse tick) — NULL nas partidas de origem 'events'.
        "freeze_end_tick": "INTEGER",
    },
    "kills": {
        # 1 = evento ocorrido depois da primeira morte do humano no round, ou
        # seja, com ele controlando um bot (takeover). Não conta pro K/D dele.
        "post_mortem": "INTEGER DEFAULT 0",
    },
    "damages": {
        "post_mortem": "INTEGER DEFAULT 0",
        # O valor que a fonte reportou, antes do corte por vida restante — ver
        # clamp_damage_health. Guardado pra que o recálculo seja idempotente e
        # pra não destruir o dado bruto.
        "dmg_health_raw": "INTEGER",
    },
    "player_positions": {
        # Vindas de PLAYER_PROPS. NULL nas partidas ingeridas antes de
        # 21/09/2026, quando o parse era feito sem player_props — não dá pra
        # reconstruir sem reprocessar a demo.
        "flash_duration": "REAL",
        "equip_value": "INTEGER",
        "armor": "INTEGER",
        "has_helmet": "INTEGER",
        "has_defuser": "INTEGER",
        # Vindas da fonte 'events' (plugin v0.3.0), que grava os 10 jogadores
        # e não só o humano. NULL nas linhas antigas = humano.
        "player_name": "TEXT",
        "is_human": "INTEGER",
    },
}


def aplicar(conn, executar):
    for tabela, colunas in COLUNAS.items():
        existentes = {r[1] for r in conn.execute(f"PRAGMA table_info({tabela})")}
        for coluna, declaracao in colunas.items():
            if coluna not in existentes:
                executar(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {declaracao}")
