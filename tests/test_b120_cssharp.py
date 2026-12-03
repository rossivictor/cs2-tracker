#!/usr/bin/env python3
"""
Card B1.20: CSSharp v1.0.381 (s2sdk da CS2 v1.42.0.1, build 2000951), instalada
à mão no volume pelo papel servidor, em cima do candidato-30 (B1.19). Prende o
pin do compose (que veio do teste do B1.19), a tabela G5 do asset sem runtime,
a cópia do libserver.so da 2000951 antes das conferências, a ordem da janela
(vanilla on com smoke de changelevel antes, vanilla off só depois das
conferências) e a volta com o YAML no pin da 1.0.380 antes do volume. Só
leitura de arquivo versionado: nada de processo, rede ou Docker.
"""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
RUNBOOK = RAIZ / "docs" / "runbooks" / "b1.20-cssharp-1.0.381.md"
# Gabaritos escritos à mão a partir do digest do GitHub e do download de 03/12.
SHA_SEM_RUNTIME = "87c13df341639f733790913ff788582c70cd9172ae5bcd03740db1844b4f131f"
SHA_COM_RUNTIME = "3de07c58ebc152dc4121e45c6cd58622566df2146ae6ccf134f6b44aa339782a"
SHA_MEMBROS = "82e5af9f7b676c7600ebc3caedbed865905c6d31940b66752cf2f8edb247e5d3"
SHA_GAMEDATA = "6fb5586e3cf39d1b4945fe0a020e698f1e74a887264759e423ffe7cb3ea336f9"
URL = ("https://github.com/roflmuffin/CounterStrikeSharp/releases/download/v1.0.381/"
       "counterstrikesharp-linux-1.0.381.zip")


def _texto(caminho):
    return caminho.read_text(encoding="utf-8")


def _comandos(texto):
    return "".join(re.findall(r"```bash\n(.*?)```", texto, re.S))


def _secao(texto, titulo):
    achado = re.search(rf"^#+ {re.escape(titulo)}[^\n]*\n(.*?)(?=^#+ |\Z)", texto, re.M | re.S)
    assert achado, f"seção '{titulo}' sumiu"
    return achado.group(1)


def test_compose_pina_o_par_com_a_cssharp_1_0_381():
    compose = _texto(RAIZ / "docker-compose.yml")
    linhas = [x.strip() for x in compose.splitlines()
              if "FIXED_VERSION=" in x and not x.strip().startswith("#")]
    assert linhas == ["- MMSOURCE_FIXED_VERSION=2.0.0.1469",
                      "- CSSHARP_FIXED_VERSION=v1.0.381",
                      "- MATCHZY_FIXED_VERSION=0.8.15"]
    assert "1469 com 1.0.375 a 1.0.381" in compose
    assert "a 1.0.381 está no" in compose
    assert "[[ADR-0009]] e [[b1.20-cssharp-1.0.381]]" in compose


def test_runbook_traz_a_tabela_g5_e_baixa_so_o_sem_runtime():
    runbook = _texto(RUNBOOK)
    comandos = _comandos(runbook)
    assert f"SHA_ESPERADO={SHA_SEM_RUNTIME}" in comandos
    assert "TAMANHO=4142308" in comandos
    assert f"SHA_MEMBROS={SHA_MEMBROS}" in comandos
    assert f"SHA_GAMEDATA={SHA_GAMEDATA}" in comandos
    assert "ASSET=counterstrikesharp-linux-1.0.381.zip" in comandos and URL in runbook
    assert "ENTRADAS=82; ARQUIVOS=65" in comandos
    assert "ENTRADAS_INSTALAR=80; ARQUIVOS_INSTALAR=64" in comandos
    assert 'curl -L --fail --proto \'=https\' -o "$ZIPDIR/$ASSET" "$URL"' in comandos
    assert '[ "$SHA_OBTIDO" = "$SHA_ESPERADO" ]' in comandos
    assert runbook.count(SHA_COM_RUNTIME) == 1
    nao_aprovado = runbook.index("**Não aprovado:**")
    assert nao_aprovado < runbook.index(SHA_COM_RUNTIME) < nao_aprovado + 200
    assert "with-runtime" not in comandos
    assert "b1.3s*/download" not in comandos and "ANT=" not in comandos
    # O par do Metamod fica: as notas e o compare não pedem Metamod novo.
    assert "MMSOURCE_FIXED_VERSION" not in comandos
    assert "**Par do Metamod: não muda.**" in runbook


def test_volume_em_1_0_380_e_lido_antes_do_sed_e_1_0_378_e_pare():
    comandos = _comandos(_texto(RUNBOOK))
    leitura = comandos.index("VER_ANTES=$(docker run")
    exige = comandos.index('[ "$VER_ANTES" = v1.0.380 ]')
    troca = comandos.index('sed -i "s/^v1\\.0\\.380\\$/v1.0.381/"')
    assert leitura < exige < troca
    assert "DONO=$(docker run" in comandos and comandos.index("DONO=$(docker run") < troca
    assert '"$VER_ANTES" = v1.0.378' not in comandos
    assert "**`v1.0.378` é `PARE`**" in _texto(RUNBOOK)


def test_ff_aceita_pin_de_partida_380_ou_378_e_so_o_pin_muda():
    runbook = _texto(RUNBOOK)
    passo3 = _secao(runbook, "3. Ff do checkout")
    assert "-      - CSSHARP_FIXED_VERSION=v1.0.380" in passo3
    assert "`v1.0.378`" in passo3
    assert "+      - CSSHARP_FIXED_VERSION=v1.0.381" in passo3
    assert "grep -vE '^[-+][[:space:]]*#'" in passo3


def test_lib_da_2000951_e_copiada_e_medida_antes_das_conferencias():
    comandos = _comandos(_texto(RUNBOOK))
    copia = comandos.index('/d:ro "$IMG" $L > "$LIB_REF"')
    medida = comandos.index('SHA_LIB=$(sha256sum "$LIB_REF"')
    assert 'LIB_REF="$BK/libserver-2000951.so"' in comandos
    assert "L=/d/game/csgo/bin/linuxsteamrt64/libserver.so" in comandos
    assert copia < medida < comandos.index("conferir_botai_2000930.py")
    # A lib da 2000951 não se presume: nenhum SHA_LIB escrito no runbook.
    assert not re.search(r"SHA_LIB=[0-9a-f]{64}", comandos)
    assert "build-nova/libserver-2000943.so" not in comandos


def test_vanilla_off_so_depois_do_smoke_e_das_conferencias():
    runbook = _texto(RUNBOOK)
    comandos = _comandos(runbook)
    assert comandos.count("J vanilla off") == 1
    off = comandos.index("J vanilla off")
    assert comandos.index('rcon "changelevel de_inferno"') < off
    assert comandos.index("conferir_botai_2000930.py") < off
    assert comandos.index("tools/conferir_plugins_bot.py") < off
    assert '--gamedata "$BK/gamedata-1.0.381.json"' in comandos
    assert "GC Connection established for server version 2000951" in comandos
    assert "#1508" in _secao(runbook, "10. Smoke")
    # A contraprova do dev sobre a 2000943 fica registrada como informativa.
    conferencia = _secao(runbook, "Conferências: na janela")
    assert conferencia.count("**`RESULTADO: OK`**") == 2
    assert "não é o critério" in conferencia and "28/28" in conferencia


def test_rollback_volta_o_yaml_ao_pin_380_antes_do_volume():
    runbook = _texto(RUNBOOK)
    rollback = _secao(runbook, "Rollback")
    assert "não um jogo jogável" in rollback
    assert rollback.index("switch --detach candidato-30") < rollback.index("J restaurar --de")
    assert "J voltar --tag jogavel-" not in _comandos(rollback)
    assert "volume-addons-1133.tgz" in rollback and "1.0.378" in rollback
    assert "versoes-conhecidas.md" not in _comandos(runbook)


def test_indice_de_runbooks_lista_o_b1_20():
    assert "(b1.20-cssharp-1.0.381.md)" in _texto(RAIZ / "docs" / "runbooks" / "README.md")
