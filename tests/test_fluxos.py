import csv
import os
import socket
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import requests
import uvicorn


TEMP_DIR = tempfile.TemporaryDirectory()
DATABASE_PATH = Path(TEMP_DIR.name) / "freeflow-test.db"
os.environ["APP_ENV"] = "local"
os.environ["DATABASE_URL"] = "sqlite:///" + DATABASE_PATH.as_posix()
os.environ["SESSION_SECRET"] = "segredo-de-teste-com-tamanho-adequado"
os.environ["ESP32_API_KEY"] = "chave-de-teste"
os.environ["VALOR_PASSAGEM_A"] = "5.0"
os.environ["VALOR_PASSAGEM_B"] = "7.5"
os.environ["TEMPO_DUPLICIDADE"] = "30"

from app import models  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import (  # noqa: E402
    FUSO_HORARIO_BRASIL,
    app,
    formatar_tempo,
    obter_ou_criar_veiculo_demo,
    segundos_desde_evento,
)
from app.security import gerar_hash_senha  # noqa: E402


class FluxosFreeFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            concessionaria_a = models.Concessionaria(
                codigo="A",
                nome="ConectaVia",
                sigla="CV",
                logo_url="/static/logos/conectavia-simbolo.png",
                valor_padrao=5.00,
                ativa=True,
            )
            concessionaria_b = models.Concessionaria(
                codigo="B",
                nome="RotaLink",
                sigla="RL",
                logo_url="/static/logos/rotalink-simbolo.png",
                valor_padrao=7.50,
                ativa=True,
            )
            db.add_all([concessionaria_a, concessionaria_b])
            db.flush()
            cls.conectavia_id = concessionaria_a.id
            cls.rotalink_id = concessionaria_b.id

            ponto_conectavia = models.PontoCaptura(
                codigo="CV-FAIXA-1",
                faixa=1,
                sensor_id="rfid_faixa_1",
                concessionaria_id=concessionaria_a.id,
                ativo=True,
            )
            ponto_rotalink = models.PontoCaptura(
                codigo="RL-FAIXA-2",
                faixa=2,
                sensor_id="rfid_faixa_2",
                concessionaria_id=concessionaria_b.id,
                ativo=True,
            )
            db.add_all([ponto_conectavia, ponto_rotalink])
            db.flush()
            cls.ponto_conectavia_id = ponto_conectavia.id
            cls.ponto_rotalink_id = ponto_rotalink.id

            proprietario = models.Proprietario(
                nome="Cliente Teste",
                cpf="12345678901",
            )
            db.add(proprietario)
            db.flush()
            veiculo = models.Veiculo(
                placa="ABC1D23",
                uid_rfid="ABC1D23",
                proprietario_id=proprietario.id,
            )
            db.add(veiculo)
            db.flush()

            proprietario_sem_debito = models.Proprietario(
                nome="Cliente Sem Débito",
                cpf="98765432100",
            )
            db.add(proprietario_sem_debito)
            db.flush()
            db.add(
                models.Veiculo(
                    placa="SEM0D00",
                    uid_rfid="SEM0D00",
                    proprietario_id=proprietario_sem_debito.id,
                )
            )

            for faixa, valor in ((1, 5.0), (2, 7.5)):
                evento = models.EventoPassagem(
                    id_veiculo=veiculo.placa,
                    faixa=faixa,
                    timestamp_evento=datetime.now(timezone.utc),
                    ponto_captura_id=(
                        cls.ponto_conectavia_id if faixa == 1
                        else cls.ponto_rotalink_id
                    ),
                    valor=valor,
                    processado=1,
                )
                db.add(evento)
                db.flush()
                db.add(
                    models.Cobranca(
                        evento_id=evento.id,
                        veiculo_id=veiculo.id,
                        valor=valor,
                        status="pendente",
                    )
                )
            evento_bloqueado = models.EventoPassagem(
                id_veiculo=veiculo.placa,
                faixa=1,
                timestamp_evento=datetime.now(timezone.utc),
                ponto_captura_id=cls.ponto_conectavia_id,
                valor=5.0,
                processado=1,
                anomalia="duplicidade",
            )
            db.add(evento_bloqueado)
            db.flush()
            cobranca_bloqueada = models.Cobranca(
                evento_id=evento_bloqueado.id,
                veiculo_id=veiculo.id,
                valor=5.0,
                status="pendente",
            )
            db.add(cobranca_bloqueada)
            db.flush()
            cls.cobranca_bloqueada_id = cobranca_bloqueada.id
            db.add(
                models.UsuarioConcessionaria(
                    usuario="conectavia",
                    senha_hash=gerar_hash_senha("senha-teste-conectavia"),
                    concessionaria_ref_id=concessionaria_a.id,
                    ativo=1,
                )
            )
            db.add(
                models.UsuarioConcessionaria(
                    usuario="rotalink",
                    senha_hash=gerar_hash_senha("senha-teste-rotalink"),
                    concessionaria_ref_id=concessionaria_b.id,
                    ativo=1,
                )
            )
            db.commit()

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=cls.port,
                log_level="warning",
            )
        )
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(50):
            try:
                if requests.get(f"{cls.base_url}/health", timeout=1).ok:
                    break
            except requests.RequestException:
                time.sleep(0.1)
        else:
            raise RuntimeError("Servidor de teste não iniciou.")

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=5)
        engine.dispose()
        TEMP_DIR.cleanup()

    def test_duracao_completa(self):
        self.assertEqual(formatar_tempo(159010), "1 dia, 20h, 10min e 10s")

    def test_tempo_desde_evento_respeita_horario_de_brasilia(self):
        agora = datetime(
            2026,
            9,
            29,
            16,
            44,
            58,
            tzinfo=FUSO_HORARIO_BRASIL,
        )

        self.assertEqual(
            segundos_desde_evento(
                "2026-09-29T16:44:48",
                agora=agora,
            ),
            10,
        )
        self.assertEqual(
            segundos_desde_evento(
                "2026-09-29T19:44:48+00:00",
                agora=agora,
            ),
            10,
        )

    def test_geracao_proprietarios_demo_segue_ordem_de_chegada(self):
        esperados = [
            ("Arthur Rodrigues", "10000000001"),
            ("Camila Eiko", "10000000002"),
            ("Joice Jardim", "10000000003"),
            ("Leticia Moura", "10000000004"),
            ("Bruno Almeida", "10000000005"),
            ("Fernanda Souza", "10000000006"),
            ("Gabriel Santos", "10000000007"),
            ("Mariana Oliveira", "10000000008"),
            ("Rafael Lima", "10000000009"),
            ("Renata Costa", "10000000010"),
        ]

        with SessionLocal() as db:
            associados = []
            for ordem in range(1, 11):
                veiculo = obter_ou_criar_veiculo_demo(
                    db,
                    f"DEMOSEQ{ordem:02d}",
                )
                proprietario = db.get(
                    models.Proprietario,
                    veiculo.proprietario_id,
                )
                associados.append((proprietario.nome, proprietario.cpf))

            decimo_primeiro = obter_ou_criar_veiculo_demo(
                db,
                "DEMOSEQ11",
            )
            proprietario_extra = db.get(
                models.Proprietario,
                decimo_primeiro.proprietario_id,
            )

        self.assertEqual(associados, esperados)
        self.assertEqual(proprietario_extra.nome, "Cliente Demo 11")
        self.assertEqual(proprietario_extra.cpf, "10000000011")

    def test_analitico_e_csv_ordenam_pela_captura_e_distinguem_eventos_em_analise(self):
        pendente = "CAPTURA-EM-ANALISE"
        normal = "CAPTURA-NORMAL"
        duplicada = "CAPTURA-DUPLICADA"
        atrasada = "CAPTURA-ANTERIOR"
        dados = [
            (pendente, 50, 0, None),
            (normal, 45, 1, None),
            (duplicada, 45, 1, "duplicidade"),
            (atrasada, 40, 1, None),
        ]
        with SessionLocal() as db:
            eventos = [
                models.EventoPassagem(
                    id_veiculo=identificador,
                    faixa=1,
                    ponto_captura_id=self.ponto_conectavia_id,
                    timestamp_evento=datetime(2026, 7, 9, 16, 0, segundo, tzinfo=timezone.utc),
                    valor=5.0,
                    processado=processado,
                    anomalia=anomalia,
                )
                for identificador, segundo, processado, anomalia in dados
            ]
            db.add_all(eventos)
            db.commit()
            ids_eventos = [evento.id for evento in eventos]
        filtros = {"data_inicial": "2026-07-09", "data_final": "2026-07-09"}
        try:
            with requests.Session() as sessao:
                login = sessao.post(
                    f"{self.base_url}/admin/login",
                    data={"usuario": "ConectaVia", "senha": "senha-teste-conectavia"},
                    allow_redirects=False,
                    timeout=5,
                )
                self.assertEqual(login.status_code, 303)

                painel = sessao.get(f"{self.base_url}/dashboard-data", params=filtros, timeout=5)
                self.assertEqual(painel.status_code, 200)
                resumo = painel.json()
                ordem_esperada = [pendente, duplicada, normal, atrasada]
                self.assertEqual([item["id_veiculo"] for item in resumo["eventos"]], ordem_esperada)
                self.assertEqual([item["processado"] for item in resumo["eventos"]], [0, 1, 1, 1])
                self.assertEqual(resumo["ultima_passagem"]["id_veiculo"], pendente)
                self.assertEqual(resumo["ultima_passagem"]["processado"], 0)
                self.assertEqual(resumo["valor_a_receber_corrigido"], 10.0)
                self.assertEqual(resumo["total_duplicidades"], 1)

                todos = sessao.get(f"{self.base_url}/exportar-csv", params=filtros, timeout=5)
                self.assertEqual(todos.status_code, 200)
                linhas = list(csv.DictReader(todos.text.splitlines()))
                self.assertEqual([linha["Veículo"] for linha in linhas], ordem_esperada)
                self.assertEqual([linha["Status"] for linha in linhas], ["Processando", "Duplicidade", "OK", "OK"])

                somente_ok = sessao.get(
                    f"{self.base_url}/exportar-csv", params={**filtros, "anomalia": "ok"}, timeout=5
                )
                self.assertEqual(somente_ok.status_code, 200)
                linhas_ok = list(csv.DictReader(somente_ok.text.splitlines()))
                self.assertEqual([linha["Veículo"] for linha in linhas_ok], [normal, atrasada])
        finally:
            with SessionLocal() as db:
                db.query(models.EventoPassagem).filter(
                    models.EventoPassagem.id.in_(ids_eventos)
                ).delete(synchronize_session=False)
                db.commit()

    def test_ia_classifica_duplicidade_e_bloqueia_cobranca(self):
        with SessionLocal() as db:
            proprietario = models.Proprietario(
                nome="Cliente IA Duplicidade",
                cpf="11111111111",
            )
            db.add(proprietario)
            db.flush()
            db.add(
                models.Veiculo(
                    placa="IA30DUP",
                    uid_rfid="IA30DUP",
                    proprietario_id=proprietario.id,
                )
            )
            db.commit()

        cabecalhos = {"X-API-Key": "chave-de-teste"}
        primeira = requests.post(
            f"{self.base_url}/evento",
            headers=cabecalhos,
            json={
                "id_veiculo": "IA30DUP",
                "faixa": 1,
                "timestamp_evento": "2026-09-23T14:00:00",
                "sensor_id": "rfid_faixa_1",
                "origem": "teste-automatizado",
            },
            timeout=5,
        )
        self.assertEqual(primeira.status_code, 200)
        self.assertIsNone(primeira.json()["anomalia"])

        repeticao = requests.post(
            f"{self.base_url}/evento",
            headers=cabecalhos,
            json={
                "id_veiculo": "IA30DUP",
                "faixa": 1,
                "timestamp_evento": "2026-09-23T14:00:29",
                "sensor_id": "rfid_faixa_1",
                "origem": "teste-automatizado",
            },
            timeout=5,
        )
        self.assertEqual(repeticao.status_code, 200)
        self.assertEqual(repeticao.json()["anomalia"], "duplicidade")

        limite = requests.post(
            f"{self.base_url}/evento",
            headers=cabecalhos,
            json={
                "id_veiculo": "IA30DUP",
                "faixa": 1,
                "timestamp_evento": "2026-09-23T14:00:59",
                "sensor_id": "rfid_faixa_1",
                "origem": "teste-automatizado",
            },
            timeout=5,
        )
        self.assertEqual(limite.status_code, 200)
        self.assertIsNone(limite.json()["anomalia"])

        with SessionLocal() as db:
            cobrancas = (
                db.query(models.Cobranca)
                .join(models.EventoPassagem)
                .filter(models.EventoPassagem.id_veiculo == "IA30DUP")
                .count()
            )
            self.assertEqual(cobrancas, 2)

    def test_evento_de_madrugada_fora_da_janela_e_cobrado(self):
        with SessionLocal() as db:
            proprietario = models.Proprietario(
                nome="Cliente IA Anomalia",
                cpf="22222222222",
            )
            db.add(proprietario)
            db.flush()
            db.add(
                models.Veiculo(
                    placa="IAANOM1",
                    uid_rfid="IAANOM1",
                    proprietario_id=proprietario.id,
                )
            )
            db.commit()

        cabecalhos = {"X-API-Key": "chave-de-teste"}
        primeira = requests.post(
            f"{self.base_url}/evento",
            headers=cabecalhos,
            json={
                "id_veiculo": "IAANOM1",
                "faixa": 2,
                "timestamp_evento": "2026-09-23T01:58:00",
                "sensor_id": "rfid_faixa_2",
                "origem": "teste-automatizado",
            },
            timeout=5,
        )
        self.assertEqual(primeira.status_code, 200)
        self.assertIsNone(primeira.json()["anomalia"])

        evento_noturno = requests.post(
            f"{self.base_url}/evento",
            headers=cabecalhos,
            json={
                "id_veiculo": "IAANOM1",
                "faixa": 2,
                "timestamp_evento": "2026-09-23T02:00:00",
                "sensor_id": "rfid_faixa_2",
                "origem": "teste-automatizado",
            },
            timeout=5,
        )
        self.assertEqual(evento_noturno.status_code, 200)
        self.assertIsNone(evento_noturno.json()["anomalia"])

        with SessionLocal() as db:
            cobrancas = (
                db.query(models.Cobranca)
                .join(models.EventoPassagem)
                .filter(models.EventoPassagem.id_veiculo == "IAANOM1")
                .count()
            )
            self.assertEqual(cobrancas, 2)

    def test_consulta_portal_avisa_sem_debitos_e_dados_incorretos(self):
        sem_debitos = requests.post(
            f"{self.base_url}/portal/consultar",
            json={
                "cpf": "98765432100",
                "placa": "SEM0D00",
                "registrar_acesso": True,
            },
            timeout=5,
        )
        self.assertEqual(sem_debitos.status_code, 200)
        self.assertEqual(sem_debitos.json()["total_pendentes"], 0)
        self.assertFalse(sem_debitos.json()["possui_debitos"])

        dados_incorretos = requests.post(
            f"{self.base_url}/portal/consultar",
            json={
                "cpf": "00000000000",
                "placa": "ERR0D00",
                "registrar_acesso": True,
            },
            timeout=5,
        )
        self.assertEqual(dados_incorretos.status_code, 404)
        self.assertEqual(
            dados_incorretos.json()["detail"],
            (
                "CPF ou veículo informados estão incorretos. "
                "Confira os dados e tente novamente."
            ),
        )

        pagina = requests.get(f"{self.base_url}/portal", timeout=5)
        self.assertIn('id="modalAviso"', pagina.text)
        self.assertIn("Nenhum débito encontrado", pagina.text)

        with SessionLocal() as db:
            logs_cliente = (
                db.query(models.LogAcesso)
                .filter(models.LogAcesso.tipo_usuario == "cliente")
                .all()
            )
            self.assertTrue(any(log.sucesso for log in logs_cliente))
            self.assertTrue(any(not log.sucesso for log in logs_cliente))
            self.assertTrue(
                any(
                    log.proprietario_id is not None
                    and log.veiculo_id is not None
                    for log in logs_cliente
                    if log.sucesso
                )
            )

    def test_portal_pagamento_qrcode_e_codigo_barras(self):
        sem_sessao = requests.get(
            f"{self.base_url}/cobrancas",
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(sem_sessao.status_code, 303)
        self.assertEqual(sem_sessao.headers["location"], "/portal")

        sessao_cliente = requests.Session()
        consulta = sessao_cliente.post(
            f"{self.base_url}/portal/consultar",
            json={
                "cpf": "12345678901",
                "placa": "ABC1D23",
                "registrar_acesso": True,
            },
            timeout=5,
        )
        self.assertEqual(consulta.status_code, 200)
        self.assertEqual(
            {item["concessionaria"] for item in consulta.json()["cobrancas"]},
            {"ConectaVia", "RotaLink"},
        )
        self.assertTrue(
            all(item["concessionaria_logo"] for item in consulta.json()["cobrancas"])
        )
        pendentes = [
            item["id"]
            for item in consulta.json()["cobrancas"]
            if item["status"] == "pendente"
        ]
        self.assertEqual(len(pendentes), 2)

        pagina_limpa = sessao_cliente.get(
            f"{self.base_url}/cobrancas",
            timeout=5,
        )
        self.assertEqual(pagina_limpa.url, f"{self.base_url}/cobrancas")
        self.assertEqual(pagina_limpa.headers["cache-control"], "no-store")
        self.assertNotIn("cpf=", pagina_limpa.url)
        self.assertNotIn("placa=", pagina_limpa.url)
        self.assertIn(
            "Number(1) * 1000",
            pagina_limpa.text,
        )
        self.assertIn("const gruposAbertos = new Set();", pagina_limpa.text)
        self.assertIn("carregamentoCobrancasEmAndamento", pagina_limpa.text)
        self.assertIn("const idsCobrancasSelecionadas = new Set();", pagina_limpa.text)
        self.assertIn("atualizarSelecaoPersistente(this)", pagina_limpa.text)
        self.assertIn("idsCobrancasSelecionadas.forEach", pagina_limpa.text)
        self.assertNotIn("const idsSelecionados =", pagina_limpa.text)
        self.assertNotIn('<div class="seta">', pagina_limpa.text)

        link_antigo = sessao_cliente.get(
            f"{self.base_url}/cobrancas",
            params={"cpf": "12345678901", "placa": "ABC1D23"},
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(link_antigo.status_code, 303)
        self.assertEqual(link_antigo.headers["location"], "/cobrancas")

        for rota, contexto in (
            ("pix", "Pagamento via PIX"),
            ("boleto", "Boleto bancário"),
        ):
            pagina_pagamento = sessao_cliente.get(
                f"{self.base_url}/{rota}",
                params={"cobrancas": pendentes[0]},
                timeout=5,
            )
            self.assertEqual(pagina_pagamento.status_code, 200)
            self.assertIn(contexto, pagina_pagamento.text)
            self.assertIn("max-width:1400px; min-height:95px", pagina_pagamento.text)
            self.assertIn("padding:18px 30px", pagina_pagamento.text)
            self.assertIn("font-size:30px; font-weight:800", pagina_pagamento.text)
            self.assertIn(
                "font-size:19px;font-weight:600",
                pagina_pagamento.text,
            )

        tentativa_bloqueada = sessao_cliente.post(
            f"{self.base_url}/portal/pagamento/iniciar",
            json={
                "cobrancas": [self.cobranca_bloqueada_id],
                "metodo": "pix",
            },
            timeout=5,
        )
        self.assertEqual(tentativa_bloqueada.status_code, 409)

        inicio = sessao_cliente.post(
            f"{self.base_url}/portal/pagamento/iniciar",
            json={
                "cobrancas": [pendentes[0]],
                "metodo": "pix",
            },
            timeout=5,
        )
        self.assertEqual(inicio.status_code, 200)
        pagamento = inicio.json()
        self.assertNotIn("12345678901", str(pagamento))
        self.assertNotIn("ABC1D23", str(pagamento))
        self.assertTrue(requests.get(pagamento["confirmacao_url"], timeout=5).ok)
        qr = requests.get(pagamento["qrcode_url"], timeout=5)
        self.assertEqual(qr.headers["content-type"], "image/png")
        barras = requests.get(pagamento["codigo_barras_url"], timeout=5)
        self.assertEqual(barras.headers["content-type"], "image/svg+xml")

        status_pendente = requests.get(
            f"{self.base_url}/portal/pagamento/status",
            params={"token": pagamento["token"]},
            timeout=5,
        )
        self.assertFalse(status_pendente.json()["confirmado"])

        confirmacao = requests.post(
            f"{self.base_url}/portal/pagamento/confirmar",
            json={"token": pagamento["token"]},
            timeout=5,
        )
        self.assertEqual(confirmacao.status_code, 200)
        self.assertEqual(confirmacao.json()["atualizadas"], 1)
        self.assertTrue(
            confirmacao.json()["success_url"].startswith(
                "/pagamento/confirmado?token="
            )
        )

        status_confirmado = requests.get(
            f"{self.base_url}/portal/pagamento/status",
            params={"token": pagamento["token"]},
            timeout=5,
        )
        self.assertTrue(status_confirmado.json()["confirmado"])
        pagina_sucesso = sessao_cliente.get(
            f"{self.base_url}{confirmacao.json()['success_url']}",
            timeout=5,
        )
        self.assertIn("Pagamento confirmado", pagina_sucesso.text)
        self.assertIn("Negociar outros débitos", pagina_sucesso.text)
        self.assertIn('href="/cobrancas"', pagina_sucesso.text)
        self.assertNotIn("cpf=", pagina_sucesso.text)
        self.assertNotIn("placa=", pagina_sucesso.text)

        segundo_pagamento = sessao_cliente.post(
            f"{self.base_url}/portal/pagamento/iniciar",
            json={
                "cobrancas": [pendentes[1]],
                "metodo": "boleto",
            },
            timeout=5,
        ).json()
        segunda_confirmacao = requests.post(
            f"{self.base_url}/portal/pagamento/confirmar",
            json={"token": segundo_pagamento["token"]},
            timeout=5,
        )
        self.assertEqual(segunda_confirmacao.status_code, 200)
        pagina_final = sessao_cliente.get(
            f"{self.base_url}{segunda_confirmacao.json()['success_url']}",
            timeout=5,
        )
        self.assertNotIn("Negociar outros débitos", pagina_final.text)
        self.assertIn(">Encerrar<", pagina_final.text)

        atualizada = sessao_cliente.post(
            f"{self.base_url}/portal/consultar",
            json={"cpf": "", "placa": ""},
            timeout=5,
        ).json()
        self.assertTrue(all(item["status"] == "pago" for item in atualizada["cobrancas"]))

    def test_raiz_separa_portal_cliente_e_gestao(self):
        resposta_cliente = requests.get(
            f"{self.base_url}/",
            headers={"Host": "portal-free-flow.vercel.app"},
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(resposta_cliente.status_code, 307)
        self.assertEqual(resposta_cliente.headers["location"], "/portal")

        resposta_gestao = requests.get(
            f"{self.base_url}/",
            headers={"Host": "gestao-free-flow.vercel.app"},
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(resposta_gestao.status_code, 307)
        self.assertEqual(resposta_gestao.headers["location"], "/admin/login")

    def test_portal_gestao_unificado(self):
        pagina_login = requests.get(
            f"{self.base_url}/admin/login",
            timeout=5,
        )
        self.assertEqual(pagina_login.status_code, 200)
        self.assertIn('type="password"', pagina_login.text)
        self.assertIn('id="alternarSenha"', pagina_login.text)
        self.assertIn('aria-controls="senha"', pagina_login.text)
        self.assertIn('aria-label="Mostrar senha"', pagina_login.text)
        self.assertIn('campoSenha.type =', pagina_login.text)

        sessao = requests.Session()
        login = sessao.post(
            f"{self.base_url}/admin/login",
            data={"usuario": "ConectaVia", "senha": "senha-teste-conectavia"},
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(login.status_code, 303)

        # As rotas administrativas exigem autenticação.
        sem_sessao = requests.get(
            f"{self.base_url}/admin/api/pontos-captura",
            timeout=5,
        )
        self.assertEqual(sem_sessao.status_code, 401)

        eventos_sem_sessao = requests.get(
            f"{self.base_url}/eventos",
            timeout=5,
        )
        self.assertEqual(eventos_sem_sessao.status_code, 401)

        analisar_sem_sessao = requests.post(
            f"{self.base_url}/analisar",
            timeout=5,
        )
        self.assertEqual(analisar_sem_sessao.status_code, 401)

        concessionaria_api = sessao.get(
            f"{self.base_url}/admin/api/concessionaria",
            timeout=5,
        )
        self.assertEqual(concessionaria_api.status_code, 200)
        self.assertEqual(concessionaria_api.json()["codigo"], "A")

        pontos_api = sessao.get(
            f"{self.base_url}/admin/api/pontos-captura",
            timeout=5,
        )
        self.assertEqual(pontos_api.status_code, 200)
        self.assertEqual(
            {ponto["codigo"] for ponto in pontos_api.json()},
            {"CV-FAIXA-1"},
        )

        ponto_criado = sessao.post(
            f"{self.base_url}/admin/api/pontos-captura",
            json={
                "codigo": "CV-API-TESTE-01",
                "faixa": 1,
                "sensor_id": "sensor-api-teste-01",
                "concessionaria_id": self.conectavia_id,
                "ativo": True,
            },
            timeout=5,
        )
        self.assertEqual(ponto_criado.status_code, 201)
        self.assertEqual(ponto_criado.json()["concessionaria_id"], self.conectavia_id)

        ponto_outra_concessionaria = sessao.post(
            f"{self.base_url}/admin/api/pontos-captura",
            json={
                "codigo": "RL-API-TESTE-NEGADO",
                "faixa": 2,
                "sensor_id": "sensor-api-teste-02",
                "concessionaria_id": self.rotalink_id,
                "ativo": True,
            },
            timeout=5,
        )
        self.assertEqual(ponto_outra_concessionaria.status_code, 403)

        # A segunda concessionária também deve enxergar somente seus próprios pontos.
        sessao_rotalink = requests.Session()
        login_rotalink = sessao_rotalink.post(
            f"{self.base_url}/admin/login",
            data={"usuario": "rotalink", "senha": "senha-teste-rotalink"},
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(login_rotalink.status_code, 303)

        concessionaria_rotalink_api = sessao_rotalink.get(
            f"{self.base_url}/admin/api/concessionaria",
            timeout=5,
        )
        self.assertEqual(concessionaria_rotalink_api.status_code, 200)
        self.assertEqual(concessionaria_rotalink_api.json()["codigo"], "B")

        pontos_rotalink_api = sessao_rotalink.get(
            f"{self.base_url}/admin/api/pontos-captura",
            timeout=5,
        )
        self.assertEqual(pontos_rotalink_api.status_code, 200)
        self.assertEqual(
            {ponto["codigo"] for ponto in pontos_rotalink_api.json()},
            {"RL-FAIXA-2"},
        )

        # O dashboard e o CSV também devem respeitar o tenant autenticado.
        dashboard_conectavia = sessao.get(
            f"{self.base_url}/dashboard-data", timeout=5
        )
        self.assertEqual(dashboard_conectavia.status_code, 200)
        self.assertEqual(
            {evento["faixa"] for evento in dashboard_conectavia.json()["eventos"]},
            {1},
        )
        csv_conectavia = sessao.get(
            f"{self.base_url}/exportar-csv", timeout=5
        )
        self.assertEqual(csv_conectavia.status_code, 200)
        self.assertIn("ConectaVia", csv_conectavia.text)
        self.assertNotIn("RotaLink", csv_conectavia.text)

        dashboard_rotalink = sessao_rotalink.get(
            f"{self.base_url}/dashboard-data", timeout=5
        )
        self.assertEqual(dashboard_rotalink.status_code, 200)
        self.assertEqual(
            {evento["faixa"] for evento in dashboard_rotalink.json()["eventos"]},
            {2},
        )
        csv_rotalink = sessao_rotalink.get(
            f"{self.base_url}/exportar-csv", timeout=5
        )
        self.assertEqual(csv_rotalink.status_code, 200)
        self.assertIn("RotaLink", csv_rotalink.text)
        self.assertNotIn("ConectaVia", csv_rotalink.text)

        # A tela de recebíveis deve consolidar apenas os valores do tenant.
        recebiveis_conectavia = sessao.get(
            f"{self.base_url}/admin/cobrancas", timeout=5
        )
        self.assertEqual(recebiveis_conectavia.status_code, 200)
        self.assertIn("R$ 5,00", recebiveis_conectavia.text)
        self.assertNotIn("R$ 7,50", recebiveis_conectavia.text)

        recebiveis_rotalink = sessao_rotalink.get(
            f"{self.base_url}/admin/cobrancas", timeout=5
        )
        self.assertEqual(recebiveis_rotalink.status_code, 200)
        self.assertIn("R$ 7,50", recebiveis_rotalink.text)
        self.assertNotIn("R$ 5,00", recebiveis_rotalink.text)

        login_invalido = requests.post(
            f"{self.base_url}/admin/login",
            data={"usuario": "ConectaVia", "senha": "senha-incorreta"},
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(login_invalido.status_code, 401)

        with SessionLocal() as db:
            logs_admin = (
                db.query(models.LogAcesso)
                .filter(models.LogAcesso.tipo_usuario == "administrador")
                .all()
            )
            self.assertTrue(any(log.sucesso for log in logs_admin))
            self.assertTrue(any(not log.sucesso for log in logs_admin))

        passagens = sessao.get(f"{self.base_url}/dashboard", timeout=5)
        recebiveis = sessao.get(f"{self.base_url}/admin/cobrancas", timeout=5)
        self.assertIn("Monitoramento de passagens", passagens.text)
        self.assertIn("Monitoria de Recebíveis", passagens.text)
        self.assertIn("Monitoria de Recebíveis", recebiveis.text)
        self.assertIn("Portal de Gestão FreeFlow", recebiveis.text)
        self.assertIn('id="filtroDataInicial"', passagens.text)
        self.assertIn('id="filtroDataFinal"', passagens.text)
        self.assertIn('name="data_inicial" type="date"', recebiveis.text)
        self.assertIn('name="data_final" type="date"', recebiveis.text)
        self.assertIn("flex-wrap:nowrap", recebiveis.text)
        self.assertIn("flex:0 1 300px", recebiveis.text)
        self.assertEqual(recebiveis.headers["cache-control"], "no-store")
        self.assertIn(
            "intervaloAtualizacaoRecebiveis=Number(1)*1000",
            recebiveis.text,
        )
        self.assertIn("veiculosAbertosRecebiveis", recebiveis.text)
        self.assertIn("acompanharEstadoVeiculos", recebiveis.text)
        self.assertNotIn('class="chevron"', recebiveis.text)
        self.assertIn("ConectaVia", passagens.text)
        self.assertIn("/static/logos/conectavia-simbolo.png", passagens.text)
        logo = sessao.get(
            f"{self.base_url}/static/logos/conectavia-simbolo.png",
            timeout=5,
        )
        self.assertEqual(logo.status_code, 200)
        self.assertEqual(logo.headers["content-type"], "image/png")

        with SessionLocal() as db:
            for id_veiculo, timestamp_evento in (
                ("FORAANT", "2026-08-24T23:59:59-03:00"),
                ("INICIO", "2026-08-25T00:00:00-03:00"),
                ("FINAL", "2026-09-29T23:59:59-03:00"),
                ("FORAPOS", "2026-09-30T00:00:00-03:00"),
            ):
                db.add(
                    models.EventoPassagem(
                        id_veiculo=id_veiculo,
                        faixa=1,
                        timestamp_evento=datetime.fromisoformat(timestamp_evento).astimezone(
                            timezone.utc
                        ),
                        ponto_captura_id=self.ponto_conectavia_id,
                        valor=5.0,
                        processado=1,
                    )
                )
            db.commit()

        data_inicial = "2026-08-25"
        data_final = "2026-09-29"
        dashboard_filtrado = sessao.get(
            f"{self.base_url}/dashboard-data",
            params={
                "data_inicial": data_inicial,
                "data_final": data_final,
            },
            timeout=5,
        )
        self.assertEqual(dashboard_filtrado.status_code, 200)
        self.assertEqual(dashboard_filtrado.json()["refresh_segundos"], 1)
        ids_filtrados = {
            evento["id_veiculo"]
            for evento in dashboard_filtrado.json()["eventos"]
        }
        self.assertIn("INICIO", ids_filtrados)
        self.assertIn("FINAL", ids_filtrados)
        self.assertNotIn("FORAANT", ids_filtrados)
        self.assertNotIn("FORAPOS", ids_filtrados)

        dashboard_sem_resultado = sessao.get(
            f"{self.base_url}/dashboard-data",
            params={
                "data_inicial": "2100-01-01",
                "data_final": "2100-01-31",
            },
            timeout=5,
        )
        self.assertEqual(dashboard_sem_resultado.json()["total_passagens"], 0)

        recebiveis_filtrados = sessao.get(
            f"{self.base_url}/admin/cobrancas",
            params={
                "data_inicial": data_inicial,
                "data_final": data_final,
            },
            timeout=5,
        )
        self.assertIn(f'value="{data_inicial}"', recebiveis_filtrados.text)
        self.assertIn(f'value="{data_final}"', recebiveis_filtrados.text)

        csv_filtrado = sessao.get(
            f"{self.base_url}/exportar-csv",
            params={
                "data_inicial": data_inicial,
                "data_final": data_final,
                "anomalia": "todos",
            },
            timeout=5,
        )
        self.assertEqual(csv_filtrado.status_code, 200)
        # O filtro e os horários do CSV seguem o dia civil de Brasília.
        self.assertIn("25/08/2026 00:00:00", csv_filtrado.text)
        self.assertIn("29/09/2026 23:59:59", csv_filtrado.text)
        self.assertNotIn("24/08/2026 23:59:59", csv_filtrado.text)
        self.assertNotIn("30/09/2026 00:00:00", csv_filtrado.text)

        data_invalida = sessao.get(
            f"{self.base_url}/dashboard-data",
            params={"data_inicial": "23/09/2026"},
            timeout=5,
        )
        self.assertEqual(data_invalida.status_code, 400)

        periodo_invertido = sessao.get(
            f"{self.base_url}/dashboard-data",
            params={
                "data_inicial": "2026-09-29",
                "data_final": "2026-08-25",
            },
            timeout=5,
        )
        self.assertEqual(periodo_invertido.status_code, 400)

        sessao_b = requests.Session()
        login_b = sessao_b.post(
            f"{self.base_url}/admin/login",
            data={"usuario": "RotaLink", "senha": "senha-teste-rotalink"},
            allow_redirects=False,
            timeout=5,
        )
        self.assertEqual(login_b.status_code, 303)
        passagens_b = sessao_b.get(f"{self.base_url}/dashboard", timeout=5)
        self.assertIn("RotaLink", passagens_b.text)
        self.assertIn("/static/logos/rotalink-simbolo.png", passagens_b.text)

        # A listagem administrativa não pode expor eventos de outro tenant.
        eventos_conectavia = sessao.get(f"{self.base_url}/eventos", timeout=5)
        eventos_rotalink = sessao_b.get(f"{self.base_url}/eventos", timeout=5)
        self.assertEqual(eventos_conectavia.status_code, 200)
        self.assertEqual(eventos_rotalink.status_code, 200)
        self.assertTrue(all(item["faixa"] == 1 for item in eventos_conectavia.json()))
        self.assertTrue(all(item["faixa"] == 2 for item in eventos_rotalink.json()))

        # A análise manual deve processar somente os eventos do tenant autenticado.
        with SessionLocal() as db:
            pendente_a = models.EventoPassagem(
                id_veiculo="PENDENTE-A",
                faixa=1,
                timestamp_evento=datetime.now(timezone.utc),
                ponto_captura_id=self.ponto_conectavia_id,
                valor=5.0,
                processado=0,
            )
            pendente_b = models.EventoPassagem(
                id_veiculo="PENDENTE-B",
                faixa=2,
                timestamp_evento=datetime.now(timezone.utc),
                ponto_captura_id=self.ponto_rotalink_id,
                valor=7.5,
                processado=0,
            )
            db.add_all([pendente_a, pendente_b])
            db.commit()
            id_pendente_a, id_pendente_b = pendente_a.id, pendente_b.id

        analise_a = sessao.post(f"{self.base_url}/analisar", timeout=5)
        self.assertEqual(analise_a.status_code, 200)
        with SessionLocal() as db:
            estado_a = db.query(models.EventoPassagem).filter_by(id=id_pendente_a).one()
            estado_b = db.query(models.EventoPassagem).filter_by(id=id_pendente_b).one()
            self.assertEqual(estado_a.processado, 1)
            self.assertEqual(estado_b.processado, 0)

        analise_b = sessao_b.post(f"{self.base_url}/analisar", timeout=5)
        self.assertEqual(analise_b.status_code, 200)
        with SessionLocal() as db:
            estado_b = db.query(models.EventoPassagem).filter_by(id=id_pendente_b).one()
            self.assertEqual(estado_b.processado, 1)


if __name__ == "__main__":
    unittest.main()
