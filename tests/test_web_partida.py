#!/usr/bin/env python3
"""
Testes da tela de partida da web (S6.3): o botão do Resumo dispara
wizard_core.launch numa thread, o log fica em memória e é servido por polling,
".ready" libera a thread, "Forçar início" chama wizard_core.force_start,
uma partida por vez (409) e erro/fim liberam um novo início.
Tudo com fakes de launch/force_start: nada de Docker, RCON ou .env real.
"""
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import web.app as webapp
import wizard_core as core


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(webapp, "PROFILE_PATH", tmp_path / "profile.json")
    monkeypatch.setattr(webapp, "load_env", lambda path=None: {"CS2_RCONPW": "senha-de-teste"})
    webapp._session = core.WizardSession()
    webapp._direct_selection.clear()
    webapp._lineup_slots["mine"] = []
    webapp._lineup_slots["enemy"] = []
    webapp._browsing = None
    webapp._partida.encerrar()
    webapp._partida.reset()
    yield
    webapp._partida.encerrar()  # solta qualquer thread presa no ".ready"
    _esperar(lambda: not webapp._partida.running)
    webapp._partida.reset()


@pytest.fixture
def client():
    return TestClient(webapp.app, follow_redirects=False)


def _esperar(condicao, tempo=5.0):
    limite = time.monotonic() + tempo
    while time.monotonic() < limite:
        if condicao():
            return True
        time.sleep(0.01)
    return False


def _ate_o_resumo(client):
    client.post("/setup", data={"player": "cobaia", "fmt": "bo1", "team_size": "5"})
    client.post("/lineups/select-competitive", data={"side": "mine"})
    client.post("/lineups/select-competitive", data={"side": "enemy"})
    client.post("/lineups/confirm")
    client.post("/maps/toggle", data={"map_name": core.DEFAULT_MAP_POOL[0]})
    client.post("/maps/confirm")
    client.post("/sides", data={"side": "ct"})
    assert webapp._session.step == core.STEP_SUMMARY


def _log_atual(client):
    return client.get("/partida/log").text


def test_resumo_tem_botao_iniciar_habilitado(client):
    _ate_o_resumo(client)
    html = client.get("/summary").text
    assert 'action="/partida/iniciar"' in html
    assert "disabled" not in html.split("Iniciar partida")[0].rsplit("<button", 1)[-1]


def test_caminho_feliz_chama_launch_com_o_setup_da_sessao(client, monkeypatch):
    _ate_o_resumo(client)
    chamadas = []

    def launch_falso(setup, **kw):
        chamadas.append((setup, kw))
        kw["log"]("linha do launch")
        kw["watcher_output"]("linha do watcher")

    monkeypatch.setattr(core, "launch", launch_falso)
    resp = client.post("/partida/iniciar")
    assert resp.status_code == 303 and resp.headers["location"] == "/partida"
    assert _esperar(lambda: not webapp._partida.running)

    (setup, kw), = chamadas
    assert setup.identity.name == "cobaia"
    assert [m.map_name for m in setup.maps] == [core.DEFAULT_MAP_POOL[0]]
    assert kw["rcon_password"] == "senha-de-teste"
    assert kw["rcon_lock"] is webapp._partida.rcon_lock
    assert kw["confirm_ready"] is not None

    pagina = client.get("/partida")
    assert pagina.status_code == 200
    assert "linha do launch" in pagina.text
    assert "[WATCHER] linha do watcher" in pagina.text
    assert "connect 127.0.0.1:27015" in pagina.text  # dica de como conectar


def test_log_preservado_ao_recarregar_a_aba(client, monkeypatch):
    _ate_o_resumo(client)
    solta = threading.Event()

    def launch_falso(setup, **kw):
        kw["log"]("primeira")
        kw["log"]("segunda")
        solta.wait(5)
        kw["log"]("terceira")

    monkeypatch.setattr(core, "launch", launch_falso)
    client.post("/partida/iniciar")
    assert _esperar(lambda: "segunda" in _log_atual(client))
    for _ in range(2):  # "recarregar" a aba: a página inteira traz o log todo
        pagina = client.get("/partida").text
        assert "primeira" in pagina and "segunda" in pagina
    assert 'hx-trigger="every 2s"' in pagina  # em curso: continua atualizando
    solta.set()
    assert _esperar(lambda: "terceira" in _log_atual(client))
    assert "primeira" in _log_atual(client)


def test_segundo_inicio_responde_409_e_nao_chama_launch(client, monkeypatch):
    _ate_o_resumo(client)
    solta = threading.Event()
    chamadas = []

    def launch_falso(setup, **kw):
        chamadas.append(1)
        solta.wait(5)

    monkeypatch.setattr(core, "launch", launch_falso)
    client.post("/partida/iniciar")
    assert _esperar(lambda: chamadas)
    assert client.post("/partida/iniciar").status_code == 409
    time.sleep(0.05)
    assert len(chamadas) == 1
    solta.set()


def test_com_partida_em_curso_as_rotas_do_wizard_levam_a_partida(client, monkeypatch):
    _ate_o_resumo(client)
    solta = threading.Event()
    monkeypatch.setattr(core, "launch", lambda setup, **kw: solta.wait(5))
    client.post("/partida/iniciar")
    assert _esperar(lambda: webapp._partida.running)
    for metodo, rota in [("get", "/summary"), ("get", "/setup"), ("get", "/maps"),
                         ("post", "/back"), ("post", "/reset"), ("post", "/sides")]:
        resp = getattr(client, metodo)(rota)
        assert resp.status_code == 303 and resp.headers["location"] == "/partida", rota
    assert webapp._session.step == core.STEP_SUMMARY  # /reset e /back não chegaram a rodar
    solta.set()


def test_confirmacao_mostra_botao_ready_e_libera_a_thread(client, monkeypatch):
    _ate_o_resumo(client)
    passou = threading.Event()

    def launch_falso(setup, **kw):
        kw["confirm_ready"]()
        kw["log"]("depois do ready")
        passou.set()

    monkeypatch.setattr(core, "launch", launch_falso)
    client.post("/partida/iniciar")
    assert _esperar(lambda: webapp._partida.awaiting_ready)
    assert "Já conectei e dei .ready" in _log_atual(client)
    assert not passou.is_set()

    resp = client.post("/partida/ready")
    assert resp.status_code == 200
    assert "Já conectei e dei .ready" not in resp.text
    assert passou.wait(5)
    assert _esperar(lambda: not webapp._partida.running)
    assert "depois do ready" in _log_atual(client)


def test_forcar_inicio_chama_force_start_com_o_mesmo_rcon_lock(client, monkeypatch):
    _ate_o_resumo(client)
    solta = threading.Event()
    monkeypatch.setattr(core, "launch", lambda setup, **kw: solta.wait(5))
    chamadas = []

    def force_falso(setup, **kw):
        chamadas.append((setup, kw))
        kw["log"]("rebalanceado")

    monkeypatch.setattr(core, "force_start", force_falso)
    client.post("/partida/iniciar")
    assert _esperar(lambda: webapp._partida.running)

    assert client.post("/partida/forcar-inicio").status_code == 200
    assert _esperar(lambda: chamadas and not webapp._partida.forcing)
    (setup, kw), = chamadas
    assert setup.identity.name == "cobaia"
    assert kw["rcon_lock"] is webapp._partida.rcon_lock
    assert kw["rcon_password"] == "senha-de-teste"
    log = _log_atual(client)
    assert "Início manual solicitado" in log and "rebalanceado" in log
    solta.set()


def test_forcar_inicio_sem_partida_iniciada_responde_409(client):
    assert client.post("/partida/forcar-inicio").status_code == 409


def test_erro_do_launch_aparece_no_log_e_libera_novo_inicio(client, monkeypatch):
    _ate_o_resumo(client)
    chamadas = []

    def launch_falso(setup, **kw):
        chamadas.append(1)
        if len(chamadas) == 1:
            raise RuntimeError("docker caiu")
        kw["log"]("segunda tentativa ok")

    monkeypatch.setattr(core, "launch", launch_falso)
    client.post("/partida/iniciar")
    assert _esperar(lambda: not webapp._partida.running)
    assert "[ERRO] docker caiu" in _log_atual(client)
    assert 'hx-trigger="every 2s"' not in _log_atual(client)  # parou de atualizar

    assert client.post("/partida/iniciar").status_code == 303
    assert _esperar(lambda: len(chamadas) == 2 and not webapp._partida.running)
    log = _log_atual(client)
    assert "segunda tentativa ok" in log and "docker caiu" not in log


def test_system_exit_do_launch_vira_erro_no_log_e_libera(client, monkeypatch):
    _ate_o_resumo(client)

    def launch_falso(setup, **kw):
        raise SystemExit("[ERRO] RCON recusou")

    monkeypatch.setattr(core, "launch", launch_falso)
    client.post("/partida/iniciar")
    assert _esperar(lambda: not webapp._partida.running)
    assert "RCON recusou" in _log_atual(client)


def test_fim_normal_libera_novo_inicio(client, monkeypatch):
    _ate_o_resumo(client)
    monkeypatch.setattr(core, "launch", lambda setup, **kw: kw["log"]("tudo certo"))
    client.post("/partida/iniciar")
    assert _esperar(lambda: not webapp._partida.running)
    assert "Partida encerrada" in _log_atual(client)
    assert client.post("/partida/iniciar").status_code == 303


def test_sem_senha_no_env_mostra_erro_e_nao_chama_launch(client, monkeypatch):
    _ate_o_resumo(client)
    chamadas = []
    monkeypatch.setattr(webapp, "load_env", lambda path=None: {"CS2_RCONPW": "CHANGE_ME_LOCAL_ONLY"})
    monkeypatch.setattr(core, "launch", lambda setup, **kw: chamadas.append(1))
    resp = client.post("/partida/iniciar")
    assert resp.status_code == 303
    assert not chamadas
    assert not webapp._partida.running
    assert "CS2_RCONPW não configurado" in client.get("/partida").text


def test_sem_partida_iniciada_a_tela_redireciona(client):
    resp = client.get("/partida")
    assert resp.status_code == 303


def test_iniciar_fora_do_resumo_nao_chama_launch(client, monkeypatch):
    chamadas = []
    monkeypatch.setattr(core, "launch", lambda setup, **kw: chamadas.append(1))
    resp = client.post("/partida/iniciar")
    assert resp.status_code == 303
    assert not chamadas and not webapp._partida.running


def test_shutdown_libera_o_ready_e_termina_o_watcher(client, monkeypatch):
    _ate_o_resumo(client)
    terminou = []

    class WatcherFalso:
        def poll(self):
            return None

        def terminate(self):
            terminou.append("terminate")

        def wait(self, timeout=None):
            terminou.append("wait")

    def launch_falso(setup, **kw):
        kw["on_watcher_started"](WatcherFalso())
        kw["confirm_ready"]()

    monkeypatch.setattr(core, "launch", launch_falso)
    with TestClient(webapp.app) as c:
        c.post("/partida/iniciar", follow_redirects=False)
        assert _esperar(lambda: webapp._partida.awaiting_ready and webapp._partida.watcher_proc)
    # saiu do `with`: lifespan de shutdown rodou
    assert terminou == ["terminate", "wait"]
    assert _esperar(lambda: not webapp._partida.running)
