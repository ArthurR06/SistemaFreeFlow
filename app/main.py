# ==========================================
# FREEFLOW - API PRINCIPAL
# ==========================================

from fastapi import FastAPI, Depends, Header, Request, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

import barcode
import csv
import io
import qrcode
import secrets

from datetime import datetime, timedelta, timezone
from time import perf_counter
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
from barcode.writer import SVGWriter
from starlette.middleware.sessions import SessionMiddleware
from app.database import get_db
from app import schemas, crud, anomaly, models

from app.config import (
    TEMPO_DUPLICIDADE,
    TEMPO_SEM_DADOS_ALERTA,
    REFRESH_SEGUNDOS,
    SESSION_SECRET,
    ESP32_API_KEY,
    COOKIE_SECURE,
    BASE_DIR,
)


# ==========================================
# APLICAÇÃO FASTAPI
# ==========================================

app = FastAPI(
    title="FreeFlow"
)


@app.middleware("http")
async def medir_latencia_requisicoes(request: Request, call_next):
    """Registra duração de requisições do fluxo de passagem e do dashboard."""
    monitorar = request.url.path in {"/evento", "/dashboard-data"}
    inicio = perf_counter() if monitorar else None
    response = await call_next(request)

    if monitorar and inicio is not None:
        duracao_ms = (perf_counter() - inicio) * 1000
        response.headers["Server-Timing"] = f"app;dur={duracao_ms:.3f}"
        # O POST ocorre por passagem; o GET do dashboard consulta periodicamente
        # e expõe seu tempo pelo cabeçalho sem gerar um log a cada segundo.
        if request.url.path == "/evento":
            print(
                "LATENCIA_HTTP "
                f"metodo={request.method} "
                f"rota={request.url.path} "
                f"status={response.status_code} "
                f"duracao_ms={duracao_ms:.3f}"
            )

    return response

app.mount(
    "/static",
    StaticFiles(directory=str(BASE_DIR / "app" / "static")),
    name="static",
)

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    same_site="lax",
    https_only=COOKIE_SECURE,
)


FUSO_HORARIO_BRASILIA = ZoneInfo("America/Sao_Paulo")


def formatar_data_hora_brasilia(valor: datetime | None) -> str:
    """Apresenta timestamps no horário de Brasília sem alterar o valor persistido."""
    if valor is None:
        return "-"

    if valor.tzinfo is None:
        # Os campos timestamptz retornam valores com fuso; este fallback evita
        # exibição inconsistente caso um valor legado sem tzinfo seja recebido.
        valor = valor.replace(tzinfo=timezone.utc)

    return valor.astimezone(FUSO_HORARIO_BRASILIA).strftime("%d/%m/%Y %H:%M:%S")


def exigir_admin(request: Request) -> None:
    if not request.session.get("admin_logado"):
        raise HTTPException(
            status_code=401,
            detail="Acesso não autorizado.",
        )


def salvar_sessao_cliente(
    request: Request,
    proprietario: models.Proprietario,
    veiculo: models.Veiculo,
) -> None:
    request.session["cliente_logado"] = True
    request.session["cliente_proprietario_id"] = proprietario.id
    request.session["cliente_veiculo_id"] = veiculo.id


def cliente_da_sessao(
    request: Request,
    db: Session,
) -> tuple[models.Proprietario, models.Veiculo]:
    proprietario_id = request.session.get("cliente_proprietario_id")
    veiculo_id = request.session.get("cliente_veiculo_id")

    if not request.session.get("cliente_logado") or not proprietario_id or not veiculo_id:
        raise HTTPException(
            status_code=401,
            detail="A sessão do cliente expirou. Entre novamente.",
        )

    veiculo = (
        db.query(models.Veiculo)
        .filter(
            models.Veiculo.id == veiculo_id,
            models.Veiculo.proprietario_id == proprietario_id,
        )
        .first()
    )
    proprietario = (
        db.query(models.Proprietario)
        .filter(models.Proprietario.id == proprietario_id)
        .first()
    )

    if not proprietario or not veiculo:
        for chave in (
            "cliente_logado",
            "cliente_proprietario_id",
            "cliente_veiculo_id",
        ):
            request.session.pop(chave, None)
        raise HTTPException(
            status_code=401,
            detail="A sessão do cliente expirou. Entre novamente.",
        )

    return proprietario, veiculo


def validar_chave_esp32(
    x_api_key: str | None = Header(
        default=None,
        alias="X-API-Key",
    ),
) -> None:
    if not ESP32_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Integração com ESP32 não configurada.",
        )

    if not x_api_key or not secrets.compare_digest(
        x_api_key,
        ESP32_API_KEY,
    ):
        raise HTTPException(
            status_code=401,
            detail="Chave do dispositivo inválida.",
        )

# ==========================================
# TEMPLATES HTML
# ==========================================

templates = Jinja2Templates(
    directory=str(BASE_DIR / "app" / "templates")
)

PAGAMENTO_MAX_AGE = 60 * 60 * 24
pagamento_serializer = URLSafeTimedSerializer(
    SESSION_SECRET,
    salt="freeflow-pagamento-simulado",
)


def identidade_concessionaria(request: Request, db: Session) -> dict:
    concessionaria_id = request.session.get("concessionaria_ref_id")
    if not concessionaria_id:
        codigo_legado = request.session.get("concessionaria_id")
        concessionaria_legada = (
            db.query(models.Concessionaria)
            .filter(models.Concessionaria.codigo == codigo_legado)
            .first()
            if codigo_legado
            else None
        )
        if concessionaria_legada:
            concessionaria_id = concessionaria_legada.id
            request.session["concessionaria_ref_id"] = concessionaria_id

    concessionaria = (
        db.query(models.Concessionaria)
        .filter(models.Concessionaria.id == concessionaria_id)
        .first()
        if concessionaria_id
        else None
    )
    if not concessionaria or not concessionaria.ativa:
        return {
            "concessionaria_ref_id": None,
            "concessionaria_id": "",
            "concessionaria_nome": "Concessionária",
            "concessionaria_sigla": "FF",
            "concessionaria_logo_url": "",
            "valor_padrao": 0.0,
        }
    return {
        "concessionaria_ref_id": concessionaria.id,
        "concessionaria_id": concessionaria.codigo,
        "concessionaria_nome": concessionaria.nome,
        "concessionaria_sigla": concessionaria.sigla,
        "concessionaria_logo_url": concessionaria.logo_url or "",
        "valor_padrao": float(concessionaria.valor_padrao),
    }


def pontos_captura_ids_concessionaria(
    db: Session,
    concessionaria_id: int | None,
) -> list[int]:
    if not concessionaria_id:
        return []
    # Inclui pontos inativos para preservar o vínculo do histórico do tenant.
    return [
        ponto.id
        for ponto in (
            db.query(models.PontoCaptura)
            .filter(models.PontoCaptura.concessionaria_id == concessionaria_id)
            .all()
        )
    ]


def pontos_captura_ids_sessao(request: Request, db: Session) -> list[int]:
    concessionaria_id = request.session.get("concessionaria_ref_id")
    if not concessionaria_id:
        codigo_legado = request.session.get("concessionaria_id")
        concessionaria_legada = (
            db.query(models.Concessionaria)
            .filter(models.Concessionaria.codigo == codigo_legado)
            .first()
            if codigo_legado
            else None
        )
        if concessionaria_legada:
            concessionaria_id = concessionaria_legada.id
            request.session["concessionaria_ref_id"] = concessionaria_id
    if not concessionaria_id:
        return []
    return [
        ponto.id
        for ponto in (
            db.query(models.PontoCaptura)
            .filter(
                models.PontoCaptura.concessionaria_id == concessionaria_id,
                models.PontoCaptura.ativo.is_(True),
            )
            .all()
        )
    ]


def carregar_token_pagamento(token: str) -> dict:
    try:
        dados = pagamento_serializer.loads(
            token,
            max_age=PAGAMENTO_MAX_AGE,
        )
    except SignatureExpired as exc:
        raise HTTPException(
            status_code=410,
            detail="Este pagamento expirou. Gere uma nova cobrança.",
        ) from exc
    except BadSignature as exc:
        raise HTTPException(
            status_code=400,
            detail="Pagamento inválido.",
        ) from exc

    if dados.get("v") != 1 or not dados.get("cobrancas"):
        raise HTTPException(status_code=400, detail="Pagamento inválido.")

    return dados


def validar_data_filtro(valor: str | None) -> str | None:
    if not valor:
        return None

    try:
        return datetime.strptime(valor, "%Y-%m-%d").date().isoformat()
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Data inválida. Use o formato AAAA-MM-DD.",
        ) from exc


def validar_periodo_filtro(
    data_inicial: str | None,
    data_final: str | None,
    data: str | None = None,
) -> tuple[str | None, str | None]:
    # Mantém compatibilidade com links antigos que filtravam um único dia.
    if data and not data_inicial and not data_final:
        data_inicial = data
        data_final = data

    inicio = validar_data_filtro(data_inicial)
    fim = validar_data_filtro(data_final)

    if inicio and fim and inicio > fim:
        raise HTTPException(
            status_code=400,
            detail="A data inicial não pode ser posterior à data final.",
        )

    return inicio, fim


def filtrar_consulta_por_periodo(
    consulta,
    coluna_timestamp,
    data_inicial: str | None,
    data_final: str | None,
):
    # A coluna é DateTime; comparar com strings ISO pode excluir registros
    # exatamente à meia-noite no SQLite (espaço vs. separador "T").
    if data_inicial:
        inicio = datetime.strptime(data_inicial, "%Y-%m-%d")
        consulta = consulta.filter(coluna_timestamp >= inicio)

    if data_final:
        dia_seguinte = (
            datetime.strptime(data_final, "%Y-%m-%d").date()
            + timedelta(days=1)
        )
        limite_exclusivo = datetime.combine(dia_seguinte, datetime.min.time())
        consulta = consulta.filter(coluna_timestamp < limite_exclusivo)

    return consulta


def url_sucesso_pagamento(token: str) -> str:
    return "/pagamento/confirmado?" + urlencode({"token": token})
# ==========================================

# ==========================================
# CLIENTES DEMONSTRATIVOS
# ==========================================

CLIENTES_DEMO = [
    {"nome": "Arthur Rodrigues", "cpf": "10000000001"},
    {"nome": "Camila Eiko", "cpf": "10000000002"},
    {"nome": "Joice Jardim", "cpf": "10000000003"},
    {"nome": "Leticia Moura", "cpf": "10000000004"},
    {"nome": "Bruno Almeida", "cpf": "10000000005"},
    {"nome": "Fernanda Souza", "cpf": "10000000006"},
    {"nome": "Gabriel Santos", "cpf": "10000000007"},
    {"nome": "Mariana Oliveira", "cpf": "10000000008"},
    {"nome": "Rafael Lima", "cpf": "10000000009"},
    {"nome": "Renata Costa", "cpf": "10000000010"},
]

CPF_DEMO_ANTIGO = "12345678900"
CPF_DEMO_BASE = 10000000000


def dados_cliente_demo(ordem: int) -> dict[str, str]:
    if ordem <= len(CLIENTES_DEMO):
        return CLIENTES_DEMO[ordem - 1]

    return {
        "nome": f"Cliente Demo {ordem:02d}",
        "cpf": f"{CPF_DEMO_BASE + ordem:011d}",
    }


def obter_proprietario_demo_disponivel(
    db: Session
):
    ordem = 1

    while CPF_DEMO_BASE + ordem <= 99999999999:
        dados = dados_cliente_demo(ordem)

        proprietario = (
            db.query(models.Proprietario)
            .filter(
                models.Proprietario.cpf == dados["cpf"]
            )
            .first()
        )

        # Cliente ainda não existe
        if not proprietario:
            proprietario = models.Proprietario(
                nome=dados["nome"],
                cpf=dados["cpf"]
            )

            db.add(proprietario)
            db.commit()
            db.refresh(proprietario)

            return proprietario

        # Mantém os nomes da sequência atualizados mesmo quando
        # o CPF demonstrativo já existia no banco.
        if proprietario.nome != dados["nome"]:
            proprietario.nome = dados["nome"]
            db.commit()
            db.refresh(proprietario)

        # Cliente existe, mas ainda não tem veículo
        veiculo_existente = (
            db.query(models.Veiculo)
            .filter(
                models.Veiculo.proprietario_id
                == proprietario.id
            )
            .first()
        )

        if not veiculo_existente:
            return proprietario

        ordem += 1

    return None


def obter_ou_criar_veiculo_demo(
    db: Session,
    uid: str
):
    uid = uid.strip().upper()

    # Procura a placa/UID
    veiculo = (
        db.query(models.Veiculo)
        .filter(
            models.Veiculo.uid_rfid == uid
        )
        .first()
    )

    # ======================================
    # VEÍCULO JÁ CADASTRADO
    # ======================================

    if veiculo:

        if veiculo.placa != uid:
            veiculo.placa = uid

        # Corrige os veículos antigos que
        # estavam todos no mesmo CPF demo
        if (
            veiculo.proprietario
            and veiculo.proprietario.cpf
            == CPF_DEMO_ANTIGO
        ):
            novo_proprietario = (
                obter_proprietario_demo_disponivel(db)
            )

            if novo_proprietario:
                veiculo.proprietario_id = (
                    novo_proprietario.id
                )

        db.commit()
        db.refresh(veiculo)

        return veiculo

    # ======================================
    # NOVA PLACA / UID
    # ======================================

    proprietario = (
        obter_proprietario_demo_disponivel(db)
    )

    if not proprietario:
        raise HTTPException(
            status_code=409,
            detail=(
                "Não há clientes demonstrativos "
                "disponíveis para vincular."
            )
        )

    veiculo = models.Veiculo(
        placa=uid,
        uid_rfid=uid,
        proprietario_id=proprietario.id
    )

    db.add(veiculo)
    db.commit()
    db.refresh(veiculo)

    print("")
    print("==============================")
    print("NOVO VEÍCULO CADASTRADO")
    print("==============================")
    print(f"Placa/UID: {uid}")
    print(f"Cliente: {proprietario.nome}")
    print(f"CPF: {proprietario.cpf}")
    print("==============================")

    return veiculo

# ==========================================
# FUNÇÃO AUXILIAR DE TEMPO
# ==========================================

FUSO_HORARIO_BRASIL = timezone(timedelta(hours=-3))


def segundos_desde_evento(
    timestamp_evento: datetime | str,
    agora: datetime | None = None,
) -> int:
    horario_evento = (
        timestamp_evento
        if isinstance(timestamp_evento, datetime)
        else datetime.fromisoformat(timestamp_evento)
    )

    # Clientes antigos podem enviar horário local sem offset; normalize para Brasília.
    # Novos dispositivos enviam UTC com sufixo Z.
    if horario_evento.tzinfo is None:
        fuso_evento = (
            timezone.utc
            if isinstance(timestamp_evento, datetime)
            else FUSO_HORARIO_BRASIL
        )
        horario_evento = horario_evento.replace(tzinfo=fuso_evento)
    horario_evento = horario_evento.astimezone(FUSO_HORARIO_BRASIL)

    instante_atual = agora or datetime.now(FUSO_HORARIO_BRASIL)

    if instante_atual.tzinfo is None:
        instante_atual = instante_atual.replace(
            tzinfo=FUSO_HORARIO_BRASIL,
        )
    else:
        instante_atual = instante_atual.astimezone(
            FUSO_HORARIO_BRASIL,
        )

    return max(
        0,
        int((instante_atual - horario_evento).total_seconds()),
    )


def formatar_tempo(
    segundos: int
) -> str:
    segundos = max(0, int(segundos))
    dias, restante = divmod(segundos, 86400)
    horas, restante = divmod(restante, 3600)
    minutos, segundos = divmod(restante, 60)
    partes = []

    if dias:
        partes.append(f"{dias} dia" + ("s" if dias != 1 else ""))
    if horas:
        partes.append(f"{horas}h")
    if minutos:
        partes.append(f"{minutos}min")
    if segundos or not partes:
        partes.append(f"{segundos}s")

    if len(partes) == 1:
        return partes[0]

    return ", ".join(partes[:-1]) + " e " + partes[-1]


# ==========================================
# ROTA PRINCIPAL
# ==========================================

@app.get("/", include_in_schema=False)
def raiz(request: Request):
    if request.url.hostname == "gestao-free-flow.vercel.app":
        return RedirectResponse(url="/admin/login", status_code=307)

    return RedirectResponse(url="/portal", status_code=307)


# ==========================================
# EVENTOS RFID
# ==========================================

@app.post(
    "/evento",
    response_model=schemas.EventoResponse
)
def criar_evento(
    evento: schemas.EventoCreate,
    _dispositivo: None = Depends(validar_chave_esp32),
    db: Session = Depends(get_db)
):
    inicio_backend = perf_counter()
    instante_recebimento_utc = datetime.now(timezone.utc)


    # ======================================
    # 1. SALVA A PASSAGEM
    # ======================================

    inicio_persistencia = perf_counter()
    try:
        novo_evento = crud.criar_evento(
            db,
            evento,
            recebido_em=instante_recebimento_utc,
        )
    except LookupError as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    tempo_persistencia_inicial_ms = (perf_counter() - inicio_persistencia) * 1000


    # ======================================
    # 2. ANALISA IMEDIATAMENTE
    # ======================================

    inicio_analise = perf_counter()
    ponto_evento = (
        db.query(models.PontoCaptura)
        .filter(models.PontoCaptura.id == novo_evento.ponto_captura_id)
        .first()
    )
    ids_pontos_tenant = pontos_captura_ids_concessionaria(
        db,
        ponto_evento.concessionaria_id if ponto_evento else None,
    )
    anomaly.analisar_eventos(
        db,
        ponto_captura_ids=ids_pontos_tenant,
    )
    tempo_analise_total_ms = (perf_counter() - inicio_analise) * 1000

    db.refresh(
        novo_evento
    )


    # ======================================
    # 3. SOMENTE PASSAGEM NORMAL PODE GERAR COBRANÇA
    # ======================================

    inicio_cobranca = perf_counter()
    cobranca_gerada = False

    if novo_evento.anomalia is None:

        uid = (
            novo_evento.id_veiculo
            .strip()
            .upper()
        )


        # Descobre ou cria o veículo
        veiculo = obter_ou_criar_veiculo_demo(
            db,
            uid
        )


        # Evita cobrança duplicada
        cobranca_existente = (
            db.query(models.Cobranca)
            .filter(
                models.Cobranca.evento_id
                == novo_evento.id
            )
            .first()
        )


        if not cobranca_existente:

            nova_cobranca = models.Cobranca(
                evento_id=novo_evento.id,
                veiculo_id=veiculo.id,
                valor=novo_evento.valor,
                status="pendente",
                timestamp_criacao=(
                    datetime.now()
                    .isoformat(
                        timespec="seconds"
                    )
                )
            )


            db.add(
                nova_cobranca
            )

            db.commit()
            cobranca_gerada = True


            print("")
            print("==============================")
            print("COBRANÇA GERADA")
            print("==============================")
            print(f"Placa: {veiculo.placa}")
            print(
                f"Valor: R$ {novo_evento.valor:.2f}"
            )
            print("Status: PENDENTE")
            print("==============================")


    else:

        print("")
        print("==============================")
        print("COBRANÇA NÃO GERADA")
        print("==============================")
        print(
            f"Motivo: {novo_evento.anomalia}"
        )
        print("==============================")


    tempo_cobranca_ms = (perf_counter() - inicio_cobranca) * 1000
    tempo_backend_ms = (perf_counter() - inicio_backend) * 1000
    print(
        "LATENCIA_EVENTO "
        f"event_id={novo_evento.id} "
        f"persistencia_inicial_ms={tempo_persistencia_inicial_ms:.3f} "
        f"analise_eventos_ms={tempo_analise_total_ms:.3f} "
        f"finalizacao_cobranca_ms={tempo_cobranca_ms:.3f} "
        f"backend_ate_resposta_ms={tempo_backend_ms:.3f} "
        f"anomalia={novo_evento.anomalia or 'normal'} "
        f"cobranca={'gerada' if cobranca_gerada else 'bloqueada_ou_nao_aplicavel'}"
    )

    return novo_evento


# ==========================================
# ANÁLISE MANUAL
# ==========================================

@app.post("/analisar")
def analisar(
    request: Request,
    _admin: None = Depends(exigir_admin),
    db: Session = Depends(get_db)
):
    identidade = identidade_concessionaria(request, db)
    ids_pontos_tenant = pontos_captura_ids_concessionaria(
        db,
        identidade["concessionaria_ref_id"],
    )
    anomaly.analisar_eventos(
        db,
        ponto_captura_ids=ids_pontos_tenant,
    )

    return {
        "mensagem":
            "Análise concluída"
    }


# ==========================================
# LISTA EVENTOS
# ==========================================

@app.get(
    "/eventos",
    response_model=list[
        schemas.EventoResponse
    ]
)
def listar_eventos(
    request: Request,
    _admin: None = Depends(exigir_admin),
    db: Session = Depends(get_db)
):
    identidade = identidade_concessionaria(request, db)
    ids_pontos_tenant = pontos_captura_ids_concessionaria(
        db,
        identidade["concessionaria_ref_id"],
    )
    return crud.listar_eventos(
        db,
        ponto_captura_ids=ids_pontos_tenant,
    )


# ==========================================
# PÁGINA DASHBOARD
# ==========================================

@app.get(
    "/dashboard",
    response_class=HTMLResponse
)
def dashboard(
    request: Request,
    db: Session = Depends(get_db),
):

    if not request.session.get(
        "admin_logado"
    ):
        return RedirectResponse(
            url="/admin/login",
            status_code=303
        )

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context=identidade_concessionaria(request, db),
    )

# ==========================================
# PÁGINA PORTAL DO CLIENTE
# ==========================================

@app.get(
    "/portal",
    response_class=HTMLResponse
)
def portal_cliente(
    request: Request
):

    return templates.TemplateResponse(
        request=request,
        name="portal.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/portal/logout")
def portal_cliente_logout(request: Request):
    for chave in (
        "cliente_logado",
        "cliente_proprietario_id",
        "cliente_veiculo_id",
    ):
        request.session.pop(chave, None)

    return RedirectResponse(
        url="/portal",
        status_code=303,
    )

# ==========================================
# ÁREA ADMINISTRATIVA - LOGIN
# ==========================================

@app.get(
    "/admin/login",
    response_class=HTMLResponse
)
def admin_login_page(
    request: Request
):
    return templates.TemplateResponse(
        request=request,
        name="admin_login.html",
        context={
            "erro": None
        }
    )


@app.post(
    "/admin/login"
)
async def admin_login(
    request: Request,
    db: Session = Depends(get_db)
):
    form = await request.form()

    usuario = form.get("usuario")
    senha = form.get("senha")

    credencial = crud.autenticar_usuario_concessionaria(
        db,
        usuario,
        senha
    )

    if credencial:
        crud.registrar_acesso(
            db,
            tipo_usuario="administrador",
            identificador=credencial.usuario,
            usuario_concessionaria_id=credencial.id,
            sucesso=True,
            motivo="autenticado",
        )

        concessionaria = credencial.concessionaria
        if not concessionaria or not concessionaria.ativa:
            raise HTTPException(
                status_code=403,
                detail="A concessionária vinculada ao usuário está inativa.",
            )

        request.session["admin_logado"] = True
        request.session["concessionaria_ref_id"] = concessionaria.id
        request.session["concessionaria_id"] = concessionaria.codigo

        return RedirectResponse(
            url="/dashboard",
            status_code=303
        )

    usuario_encontrado = crud.buscar_usuario_concessionaria(
        db,
        usuario,
    )
    crud.registrar_acesso(
        db,
        tipo_usuario="administrador",
        identificador=(usuario or "não informado"),
        usuario_concessionaria_id=(
            usuario_encontrado.id
            if usuario_encontrado
            else None
        ),
        sucesso=False,
        motivo="credenciais_invalidas",
    )

    return templates.TemplateResponse(
        request=request,
        name="admin_login.html",
        context={
            "erro": "Usuário ou senha inválidos."
        },
        status_code=401
    )

    # ==========================================
# LOGOUT ADMINISTRATIVO
# ==========================================

@app.get(
    "/admin/logout"
)
def admin_logout(
    request: Request
):

    request.session.clear()

    return RedirectResponse(
        url="/admin/login",
        status_code=303
    )

# ==========================================
# API ADMINISTRATIVA - CADASTROS DA CONCESSIONÁRIA
# ==========================================

def obter_concessionaria_admin(
    request: Request,
    db: Session,
) -> models.Concessionaria:
    concessionaria_id = request.session.get("concessionaria_ref_id")
    if not concessionaria_id:
        raise HTTPException(
            status_code=403,
            detail="A sessão não possui uma concessionária vinculada.",
        )

    concessionaria = (
        db.query(models.Concessionaria)
        .filter(
            models.Concessionaria.id == concessionaria_id,
            models.Concessionaria.ativa.is_(True),
        )
        .first()
    )
    if not concessionaria:
        raise HTTPException(
            status_code=403,
            detail="A concessionária da sessão não está disponível.",
        )
    return concessionaria


@app.get(
    "/admin/api/concessionaria",
    response_model=schemas.ConcessionariaResponse,
)
def api_obter_concessionaria(
    request: Request,
    _admin: None = Depends(exigir_admin),
    db: Session = Depends(get_db),
):
    return obter_concessionaria_admin(request, db)


@app.get(
    "/admin/api/pontos-captura",
    response_model=list[schemas.PontoCapturaResponse],
)
def api_listar_pontos_captura(
    request: Request,
    _admin: None = Depends(exigir_admin),
    db: Session = Depends(get_db),
):
    concessionaria = obter_concessionaria_admin(request, db)
    return crud.listar_pontos_captura(
        db,
        concessionaria_id=concessionaria.id,
        somente_ativos=False,
    )


@app.post(
    "/admin/api/pontos-captura",
    response_model=schemas.PontoCapturaResponse,
    status_code=201,
)
def api_criar_ponto_captura(
    dados: schemas.PontoCapturaCreate,
    request: Request,
    _admin: None = Depends(exigir_admin),
    db: Session = Depends(get_db),
):
    concessionaria = obter_concessionaria_admin(request, db)

    # O vínculo é validado contra a sessão; um administrador não pode
    # cadastrar pontos em nome de outra concessionária.
    if dados.concessionaria_id != concessionaria.id:
        raise HTTPException(
            status_code=403,
            detail="Não é permitido cadastrar pontos para outra concessionária.",
        )

    try:
        return crud.criar_ponto_captura(db, dados)
    except ValueError as erro:
        raise HTTPException(status_code=409, detail=str(erro)) from erro


# ==========================================
# PÁGINA DE COBRANÇAS
# ==========================================

@app.get(
    "/cobrancas",
    response_class=HTMLResponse
)
def portal_cobrancas(
    request: Request
):

    if request.query_params:
        return RedirectResponse(
            url="/cobrancas",
            status_code=303,
        )

    if not request.session.get("cliente_logado"):
        return RedirectResponse(
            url="/portal",
            status_code=303,
        )

    return templates.TemplateResponse(
        request=request,
        name="cobrancas.html",
        context={
            "refresh_segundos": REFRESH_SEGUNDOS,
        },
        headers={"Cache-Control": "no-store"},
    )

# ==========================================
# PÁGINA PIX
# ==========================================

@app.get(
    "/pix",
    response_class=HTMLResponse
)
def pagina_pix(
    request: Request
):

    if not request.session.get("cliente_logado"):
        return RedirectResponse(
            url="/portal",
            status_code=303,
        )

    return templates.TemplateResponse(
        request=request,
        name="pix.html",
        headers={"Cache-Control": "no-store"},
    )



# ==========================================
# PÁGINA BOLETO
# ==========================================

@app.get(
    "/boleto",
    response_class=HTMLResponse
)
def pagina_boleto(
    request: Request
):

    if not request.session.get("cliente_logado"):
        return RedirectResponse(
            url="/portal",
            status_code=303,
        )

    return templates.TemplateResponse(
        request=request,
        name="boleto.html",
        headers={"Cache-Control": "no-store"},
    )


def localizar_cobrancas_pagamento(
    db: Session,
    cpf: str,
    placa: str,
    cobranca_ids: list[int],
):
    cpf_normalizado = (
        cpf.replace(".", "").replace("-", "").strip()
    )
    placa_normalizada = placa.strip().upper()
    ids = sorted({int(item) for item in cobranca_ids if int(item) > 0})

    if not ids or len(ids) > 100:
        raise HTTPException(
            status_code=400,
            detail="Selecione entre 1 e 100 débitos.",
        )

    proprietario = crud.buscar_proprietario_por_cpf(db, cpf_normalizado)
    veiculo = crud.buscar_veiculo_por_placa(db, placa_normalizada)

    if (
        not proprietario
        or not veiculo
        or veiculo.proprietario_id != proprietario.id
    ):
        raise HTTPException(
            status_code=403,
            detail="CPF e veículo não correspondem ao mesmo cliente.",
        )

    cobrancas = (
        db.query(models.Cobranca)
        .join(
            models.EventoPassagem,
            models.Cobranca.evento_id == models.EventoPassagem.id,
        )
        .filter(
            models.Cobranca.id.in_(ids),
            models.Cobranca.veiculo_id == veiculo.id,
            models.Cobranca.status == "pendente",
            models.EventoPassagem.anomalia.is_(None),
        )
        .order_by(models.Cobranca.id.asc())
        .all()
    )

    if len(cobrancas) != len(ids):
        raise HTTPException(
            status_code=409,
            detail="Um ou mais débitos já foram pagos ou não pertencem ao veículo.",
        )

    return veiculo, cobrancas


@app.post("/portal/pagamento/iniciar")
def iniciar_pagamento(
    pagamento: schemas.PortalPagamentoIniciar,
    request: Request,
    db: Session = Depends(get_db),
):
    metodo = pagamento.metodo.strip().lower()
    if metodo not in {"pix", "boleto"}:
        raise HTTPException(status_code=400, detail="Forma de pagamento inválida.")

    proprietario, veiculo_sessao = cliente_da_sessao(request, db)
    veiculo, cobrancas = localizar_cobrancas_pagamento(
        db,
        proprietario.cpf,
        veiculo_sessao.placa,
        pagamento.cobrancas,
    )
    token = pagamento_serializer.dumps(
        {
            "v": 1,
            "veiculo_id": veiculo.id,
            "cobrancas": [cobranca.id for cobranca in cobrancas],
            "metodo": metodo,
        }
    )
    query = urlencode({"token": token})
    confirmacao_url = f"{request.url_for('confirmar_pagamento_page')}?{query}"

    return {
        "token": token,
        "confirmacao_url": confirmacao_url,
        "qrcode_url": f"{request.url_for('qrcode_pagamento')}?{query}",
        "codigo_barras_url": f"{request.url_for('codigo_barras_pagamento')}?{query}",
    }


@app.get("/pagamento/confirmar", response_class=HTMLResponse)
def confirmar_pagamento_page(
    request: Request,
    token: str,
    db: Session = Depends(get_db),
):
    dados = carregar_token_pagamento(token)
    cobrancas = (
        db.query(models.Cobranca)
        .join(
            models.EventoPassagem,
            models.Cobranca.evento_id == models.EventoPassagem.id,
        )
        .filter(
            models.Cobranca.id.in_(dados["cobrancas"]),
            models.Cobranca.veiculo_id == dados["veiculo_id"],
            models.EventoPassagem.anomalia.is_(None),
        )
        .order_by(models.Cobranca.id.asc())
        .all()
    )
    if len(cobrancas) != len(set(dados["cobrancas"])):
        raise HTTPException(status_code=404, detail="Débitos não encontrados.")

    veiculo = cobrancas[0].veiculo

    return templates.TemplateResponse(
        request=request,
        name="confirmar_pagamento.html",
        context={
            "token": token,
            "placa": veiculo.placa,
            "metodo": dados["metodo"],
            "cobrancas": cobrancas,
            "total": sum(float(cobranca.valor or 0) for cobranca in cobrancas),
            "ja_pago": all(cobranca.status == "pago" for cobranca in cobrancas),
            "success_url": url_sucesso_pagamento(token),
            "redirect_url": "/cobrancas",
        },
    )


@app.post("/portal/pagamento/confirmar")
def confirmar_pagamento(
    pagamento: schemas.PortalPagamentoConfirmar,
    db: Session = Depends(get_db),
):
    dados = carregar_token_pagamento(pagamento.token)
    ids = sorted(set(int(item) for item in dados["cobrancas"]))
    cobrancas = (
        db.query(models.Cobranca)
        .join(
            models.EventoPassagem,
            models.Cobranca.evento_id == models.EventoPassagem.id,
        )
        .filter(
            models.Cobranca.id.in_(ids),
            models.Cobranca.veiculo_id == dados["veiculo_id"],
            models.EventoPassagem.anomalia.is_(None),
        )
        .with_for_update()
        .all()
    )

    if len(cobrancas) != len(ids):
        raise HTTPException(status_code=404, detail="Débitos não encontrados.")

    veiculo = cobrancas[0].veiculo

    atualizadas = 0
    for cobranca in cobrancas:
        if cobranca.status == "pendente":
            cobranca.status = "pago"
            atualizadas += 1

    db.commit()
    return {
        "mensagem": "Pagamento confirmado com sucesso.",
        "atualizadas": atualizadas,
        "success_url": url_sucesso_pagamento(pagamento.token),
    }


@app.get("/portal/pagamento/status")
def status_pagamento(
    token: str,
    response: Response,
    db: Session = Depends(get_db),
):
    dados = carregar_token_pagamento(token)
    ids = sorted(set(int(item) for item in dados["cobrancas"]))
    cobrancas = (
        db.query(models.Cobranca)
        .join(
            models.EventoPassagem,
            models.Cobranca.evento_id == models.EventoPassagem.id,
        )
        .filter(
            models.Cobranca.id.in_(ids),
            models.Cobranca.veiculo_id == dados["veiculo_id"],
            models.EventoPassagem.anomalia.is_(None),
        )
        .all()
    )

    if len(cobrancas) != len(ids):
        raise HTTPException(status_code=404, detail="Débitos não encontrados.")

    confirmado = all(cobranca.status == "pago" for cobranca in cobrancas)
    response.headers["Cache-Control"] = "no-store"
    return {
        "confirmado": confirmado,
        "success_url": url_sucesso_pagamento(token),
    }


@app.get(
    "/pagamento/confirmado",
    response_class=HTMLResponse,
    name="pagamento_confirmado_page",
)
def pagamento_confirmado_page(
    request: Request,
    token: str | None = None,
    db: Session = Depends(get_db),
):
    retorno_debitos_url = None
    quantidade_outros_debitos = 0

    if token:
        dados = carregar_token_pagamento(token)
        veiculo = (
            db.query(models.Veiculo)
            .filter(models.Veiculo.id == dados["veiculo_id"])
            .first()
        )

        if veiculo and veiculo.proprietario:
            quantidade_outros_debitos = (
                db.query(models.Cobranca)
                .join(
                    models.EventoPassagem,
                    models.Cobranca.evento_id == models.EventoPassagem.id,
                )
                .filter(
                    models.Cobranca.veiculo_id == veiculo.id,
                    models.Cobranca.status == "pendente",
                    models.EventoPassagem.anomalia.is_(None),
                )
                .count()
            )

            if (
                quantidade_outros_debitos
                and request.session.get("cliente_logado")
                and request.session.get("cliente_veiculo_id") == veiculo.id
                and request.session.get("cliente_proprietario_id")
                == veiculo.proprietario_id
            ):
                retorno_debitos_url = "/cobrancas"

    return templates.TemplateResponse(
        request=request,
        name="pagamento_confirmado.html",
        context={
            "retorno_debitos_url": retorno_debitos_url,
            "quantidade_outros_debitos": quantidade_outros_debitos,
        },
    )


@app.get("/pagamento/qrcode", name="qrcode_pagamento")
def qrcode_pagamento(
    request: Request,
    token: str,
):
    carregar_token_pagamento(token)
    confirmacao_url = (
        f"{request.url_for('confirmar_pagamento_page')}?"
        + urlencode({"token": token})
    )
    imagem = qrcode.make(confirmacao_url)
    arquivo = io.BytesIO()
    imagem.save(arquivo, format="PNG")
    arquivo.seek(0)
    return StreamingResponse(
        arquivo,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/pagamento/codigo-barras", name="codigo_barras_pagamento")
def codigo_barras_pagamento(
    request: Request,
    token: str,
):
    carregar_token_pagamento(token)
    confirmacao_url = (
        f"{request.url_for('confirmar_pagamento_page')}?"
        + urlencode({"token": token})
    )
    arquivo = io.BytesIO()
    codigo = barcode.get("code128", confirmacao_url, writer=SVGWriter())
    codigo.write(
        arquivo,
        options={
            "write_text": False,
            "module_width": 0.22,
            "module_height": 18,
            "quiet_zone": 3,
        },
    )
    return Response(
        content=arquivo.getvalue(),
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )

# ==========================================
# CONSULTA PORTAL
# ==========================================

@app.post(
    "/portal/consultar"
)
def consultar_portal(
    consulta: schemas.PortalConsulta,
    request: Request,
    response: Response,
    db: Session = Depends(get_db)
):

    # Normaliza CPF
    cpf = (
        consulta.cpf
        .replace(".", "")
        .replace("-", "")
        .strip()
    )

    # Normaliza placa
    placa = (
        consulta.placa
        .strip()
        .upper()
    )

    usar_sessao = not cpf and not placa

    if bool(cpf) != bool(placa):
        raise HTTPException(
            status_code=400,
            detail="Informe CPF e veículo para entrar no portal.",
        )

    def registrar_acesso_cliente(
        *,
        sucesso: bool,
        motivo: str,
        proprietario_id: int | None = None,
        veiculo_id: int | None = None,
    ) -> None:
        if not consulta.registrar_acesso:
            return

        final_cpf = cpf[-4:] if cpf else "não informado"
        crud.registrar_acesso(
            db,
            tipo_usuario="cliente",
            identificador=(
                f"CPF final {final_cpf} / "
                f"Veículo {placa or 'não informado'}"
            ),
            proprietario_id=proprietario_id,
            veiculo_id=veiculo_id,
            sucesso=sucesso,
            motivo=motivo,
        )


    # ======================================
    # PROPRIETÁRIO
    # ======================================

    if usar_sessao:
        proprietario, veiculo = cliente_da_sessao(request, db)
        cpf = proprietario.cpf
        placa = veiculo.placa
    else:
        proprietario = (
            crud.buscar_proprietario_por_cpf(
                db,
                cpf
            )
        )


    if not proprietario:

        registrar_acesso_cliente(
            sucesso=False,
            motivo="cpf_nao_encontrado",
        )

        raise HTTPException(
            status_code=404,
            detail=(
                "CPF ou veículo informados estão incorretos. "
                "Confira os dados e tente novamente."
            )
        )


    # ======================================
    # VEÍCULO
    # ======================================

    if not usar_sessao:
        veiculo = (
            crud.buscar_veiculo_por_placa(
                db,
                placa
            )
        )


    if not veiculo:

        registrar_acesso_cliente(
            sucesso=False,
            motivo="veiculo_nao_encontrado",
            proprietario_id=proprietario.id,
        )

        raise HTTPException(
            status_code=404,
            detail=(
                "CPF ou veículo informados estão incorretos. "
                "Confira os dados e tente novamente."
            )
        )


    # Verifica se pertence ao CPF
    if (
        veiculo.proprietario_id
        != proprietario.id
    ):

        registrar_acesso_cliente(
            sucesso=False,
            motivo="veiculo_nao_pertence_ao_cpf",
            proprietario_id=proprietario.id,
            veiculo_id=veiculo.id,
        )

        raise HTTPException(
            status_code=403,
            detail=(
                "CPF ou veículo informados estão incorretos. "
                "Confira os dados e tente novamente."
            )
        )


    # ======================================
    # COBRANÇAS DO VEÍCULO
    # ======================================

    cobrancas = (
        db.query(models.Cobranca)
        .join(
            models.EventoPassagem,
            models.Cobranca.evento_id == models.EventoPassagem.id,
        )
        .filter(
            models.Cobranca.veiculo_id == veiculo.id,
            models.EventoPassagem.anomalia.is_(None),
        )
        .order_by(models.Cobranca.id.desc())
        .all()
    )


    total_pendentes = sum(

        1

        for cobranca
        in cobrancas

        if (
            cobranca.status
            == "pendente"
        )

    )


    total_pagas = sum(

        1

        for cobranca
        in cobrancas

        if (
            cobranca.status
            == "pago"
        )

    )


    valor_pendente = sum(

        cobranca.valor

        for cobranca
        in cobrancas

        if (
            cobranca.status
            == "pendente"
        )

    )


    # ======================================
    # CPF MASCARADO
    # ======================================

    cpf_mascarado = (

        f"***.***.***-{cpf[-2:]}"

        if len(cpf) == 11

        else "***"

    )

    registrar_acesso_cliente(
        sucesso=True,
        motivo="autenticado",
        proprietario_id=proprietario.id,
        veiculo_id=veiculo.id,
    )

    if not usar_sessao and total_pendentes > 0:
        salvar_sessao_cliente(
            request,
            proprietario,
            veiculo,
        )
    elif not usar_sessao:
        for chave in (
            "cliente_logado",
            "cliente_proprietario_id",
            "cliente_veiculo_id",
        ):
            request.session.pop(chave, None)


    # ======================================
    # RESPOSTA
    # ======================================

    response.headers["Cache-Control"] = "no-store"

    return {

        "proprietario": {

            "nome":
                proprietario.nome,

            "cpf":
                cpf_mascarado

        },


        "veiculo": {

            "placa":
                veiculo.placa

        },


        "valor_pendente":
            valor_pendente,


        "total_pendentes":
            total_pendentes,


        "possui_debitos":
            total_pendentes > 0,


        "total_pagas":
            total_pagas,


       "cobrancas": [
    {
        "id": cobranca.id,

        "timestamp_evento": (
            cobranca.evento.timestamp_evento
            if cobranca.evento
            else "-"
        ),

        "faixa": (
            cobranca.evento.faixa
            if cobranca.evento
            else "-"
        ),

        "concessionaria": (
            cobranca.evento.ponto_captura.concessionaria.nome
            if cobranca.evento and cobranca.evento.ponto_captura
            and cobranca.evento.ponto_captura.concessionaria
            else "Concessionária"
        ),

        "concessionaria_logo": (
            cobranca.evento.ponto_captura.concessionaria.logo_url or ""
            if cobranca.evento and cobranca.evento.ponto_captura
            and cobranca.evento.ponto_captura.concessionaria
            else ""
        ),

        "valor": cobranca.valor,

        "status": cobranca.status
    }

    for cobranca in cobrancas
]}

# ==========================================
# PAGAMENTO SIMULADO
# ==========================================

@app.post(
    "/portal/cobrancas/{cobranca_id}/pagar"
)
def pagar_cobranca(
    cobranca_id: int,
    _pagamento: schemas.PortalPagamento,
    request: Request,
    db: Session = Depends(get_db)
):
    _proprietario, veiculo = cliente_da_sessao(request, db)


    # ======================================
    # COBRANÇA
    # ======================================

    cobranca = (

        db.query(
            models.Cobranca
        )

        .filter(
            models.Cobranca.id
            == cobranca_id
        )

        .first()

    )


    if not cobranca:

        raise HTTPException(
            status_code=404,
            detail=(
                "Cobrança não encontrada."
            )
        )

    if cobranca.evento and cobranca.evento.anomalia is not None:
        raise HTTPException(
            status_code=409,
            detail="Uma passagem anômala não pode ser paga.",
        )


    # Impede pagar cobrança
    # de outro veículo
    if (
        cobranca.veiculo_id
        != veiculo.id
    ):

        raise HTTPException(
            status_code=403,
            detail=(
                "Esta cobrança não pertence "
                "ao veículo informado."
            )
        )


    # Já estava paga
    if (
        cobranca.status
        == "pago"
    ):

        return {

            "mensagem":
                "Cobrança já estava paga.",

            "cobranca_id":
                cobranca.id,

            "status":
                cobranca.status

        }


    # Marca como pago
    cobranca.status = "pago"


    db.commit()

    db.refresh(
        cobranca
    )


    return {

        "mensagem":
            "Pagamento realizado com sucesso.",

        "cobranca_id":
            cobranca.id,

        "status":
            cobranca.status

    }

# ==========================================
# COBRANÇAS DA CONCESSIONÁRIA
# ==========================================

@app.get(
    "/admin/cobrancas",
    response_class=HTMLResponse
)
def admin_cobrancas(
    request: Request,
    data_inicial: str | None = None,
    data_final: str | None = None,
    data: str | None = None,
    db: Session = Depends(get_db)
):

    # ======================================
    # PROTEÇÃO DA ÁREA ADMIN
    # ======================================

    if not request.session.get(
        "admin_logado"
    ):

        return RedirectResponse(
            url="/admin/login",
            status_code=303
        )


    # ======================================
    # DADOS DA CONCESSIONÁRIA LOGADA
    # ======================================

    identidade = identidade_concessionaria(request, db)
    concessionaria_nome = identidade["concessionaria_nome"]


    pontos_ids = pontos_captura_ids_sessao(request, db)

    data_inicial_filtrada, data_final_filtrada = validar_periodo_filtro(
        data_inicial,
        data_final,
        data,
    )


    # ======================================
    # COBRANÇAS SOMENTE DAS FAIXAS
    # DA CONCESSIONÁRIA LOGADA
    # ======================================

    consulta_cobrancas = (

        db.query(
            models.Cobranca
        )

        .join(
            models.EventoPassagem,
            models.Cobranca.evento_id
            ==
            models.EventoPassagem.id
        )

        .filter(
            models.EventoPassagem.ponto_captura_id.in_(pontos_ids or [-1]),
            models.EventoPassagem.anomalia.is_(None),
        )

    )

    consulta_cobrancas = filtrar_consulta_por_periodo(
        consulta_cobrancas,
        models.EventoPassagem.timestamp_evento,
        data_inicial_filtrada,
        data_final_filtrada,
    )

    cobrancas = (
        consulta_cobrancas
        .order_by(models.Cobranca.id.desc())
        .all()
    )


    # ======================================
    # AGRUPA POR VEÍCULO
    # ======================================

    veiculos_resumo = {}


    for cobranca in cobrancas:

        veiculo = cobranca.veiculo

        evento = cobranca.evento


        if not veiculo:
            continue


        proprietario = (
            veiculo.proprietario
        )


        veiculo_id = (
            veiculo.id
        )


        # ==================================
        # CRIA O VEÍCULO NO RESUMO
        # ==================================

        if (
            veiculo_id
            not in veiculos_resumo
        ):


            # CPF mascarado

            cpf_original = (
                proprietario.cpf
                if proprietario
                else ""
            )


            if (
                cpf_original
                and len(cpf_original) >= 2
            ):

                cpf_mascarado = (
                    "***.***.***-"
                    + cpf_original[-2:]
                )

            else:

                cpf_mascarado = "***"


            veiculos_resumo[
                veiculo_id
            ] = {

                "placa":
                    veiculo.placa,

                "nome_proprietario":
                    (
                        proprietario.nome
                        if proprietario
                        else "Não informado"
                    ),

                "cpf":
                    cpf_mascarado,

                "uid_rfid":
                    (
                        veiculo.uid_rfid
                        if veiculo.uid_rfid
                        else "-"
                    ),

                "quantidade_pendentes":
                    0,

                "valor_pendente":
                    0.0,

                "quantidade_pagas":
                    0,

                "valor_pago":
                    0.0,

                "total_gerado":
                    0.0,

                "historico":
                    []

            }


        resumo = (
            veiculos_resumo[
                veiculo_id
            ]
        )


        valor = float(
            cobranca.valor
            or 0
        )


        # ==================================
        # TOTAL GERADO
        # ==================================

        if cobranca.status in {"pendente", "pago"}:
            resumo[
                "total_gerado"
            ] += valor


        # ==================================
        # PENDENTE / PAGO
        # ==================================

        if (
            cobranca.status
            == "pago"
        ):

            resumo[
                "quantidade_pagas"
            ] += 1


            resumo[
                "valor_pago"
            ] += valor

        else:

            resumo[
                "quantidade_pendentes"
            ] += 1


            resumo[
                "valor_pendente"
            ] += valor


        # ==================================
        # HISTÓRICO
        # ==================================

        resumo[
            "historico"
        ].append(
            {

                "id":
                    cobranca.id,

                "timestamp_evento":
                    (
                        evento.timestamp_evento
                        if evento
                        else "-"
                    ),

                "data_hora_formatada":
                    formatar_data_hora_brasilia(
                        evento.timestamp_evento if evento else None
                    ),

                "faixa":
                    (
                        evento.faixa
                        if evento
                        else "-"
                    ),

                "valor":
                    valor,

                "status":
                    cobranca.status

            }
        )


    # ======================================
    # TRANSFORMA EM LISTA
    # ======================================

    resumo = list(
        veiculos_resumo.values()
    )


    # ======================================
    # TOTAIS DA CONCESSIONÁRIA
    # ======================================

    total_veiculos = len(
        resumo
    )


    total_gerado = sum(
        item[
            "total_gerado"
        ]
        for item
        in resumo
    )


    total_pendente = sum(
        item[
            "valor_pendente"
        ]
        for item
        in resumo
    )


    total_recebido = sum(
        item[
            "valor_pago"
        ]
        for item
        in resumo
    )


    # ======================================
    # TEMPLATE
    # ======================================

    return templates.TemplateResponse(

        request=request,

        name="admin_cobrancas.html",

        context={

            "concessionaria_nome":
                concessionaria_nome,

            "concessionaria_id":
                identidade["concessionaria_id"],

            "concessionaria_sigla":
                identidade["concessionaria_sigla"],

            "concessionaria_logo_url":
                identidade["concessionaria_logo_url"],

            "resumo":
                resumo,

            "total_veiculos":
                total_veiculos,

            "total_gerado":
                total_gerado,

            "total_pendente":
                total_pendente,

            "total_recebido":
                total_recebido,

            "data_inicial_filtro":
                data_inicial_filtrada or "",

            "data_final_filtro":
                data_final_filtrada or "",

            "refresh_segundos":
                REFRESH_SEGUNDOS,

        },

        headers={"Cache-Control": "no-store"},

    )

# ==========================================
# DADOS DO DASHBOARD
# ==========================================

@app.get(
    "/dashboard-data"
)
def dashboard_data(
    request: Request,
    data_inicial: str | None = None,
    data_final: str | None = None,
    data: str | None = None,
    db: Session = Depends(get_db)
):

    # Protege os dados do monitoramento
    if not request.session.get(
        "admin_logado"
    ):
        raise HTTPException(
            status_code=401,
            detail="Acesso não autorizado."
        )

    # Eventos vinculados aos pontos de captura da concessionária autenticada.
    pontos_ids = pontos_captura_ids_sessao(request, db)

    data_inicial_filtrada, data_final_filtrada = validar_periodo_filtro(
        data_inicial,
        data_final,
        data,
    )

    # Todos os eventos apenas das faixas permitidas
    consulta_eventos = (
        db.query(
            models.EventoPassagem
        )
        .filter(
            models.EventoPassagem.ponto_captura_id.in_(pontos_ids or [-1])
        )
    )

    consulta_eventos = filtrar_consulta_por_periodo(
        consulta_eventos,
        models.EventoPassagem.timestamp_evento,
        data_inicial_filtrada,
        data_final_filtrada,
    )

    eventos_todos = (
        consulta_eventos
        .order_by(
            models.EventoPassagem.id.desc()
        )
        .all()
    )

    # Últimos 20 eventos para a tabela
    eventos = eventos_todos[:20]

    # Quantidade de veículos diferentes
    total_veiculos = len(
        {
            evento.id_veiculo
            for evento in eventos_todos
        }
    )

    # Duplicidades somente desta concessionária
    total_duplicidades = sum(
        1
        for evento in eventos_todos
        if evento.anomalia == "duplicidade"
    )

    # Valor gerado somente por passagens normais
    total_gerado = sum(
        evento.valor
        for evento in eventos_todos
        if evento.anomalia is None
    )

    total_passagens = len(eventos_todos)

    # Últimas duplicidades desta concessionária
    duplicidades_recentes = [
        evento
        for evento in eventos_todos
        if evento.anomalia == "duplicidade"
    ][:5]

    # ======================================
    # ÚLTIMA PASSAGEM NORMAL
    # ======================================

    ultimo_evento_ok = next(

        (
            evento

            for evento
            in eventos

            if evento.anomalia
            is None
        ),

        None

    )


    ultimo_evento = (

        ultimo_evento_ok

        if ultimo_evento_ok

        else (
            eventos[0]
            if eventos
            else None
        )

    )


    # ======================================
    # MONITORAMENTO
    # ======================================

    status_operacao = (
        "Recebendo dados normalmente"
    )


    segundos_sem_evento = 0


    nivel_atualizacao = "ok"


    mensagem_atualizacao = (
        "✅ Última atualização "
        "há 0 segundo(s)"
    )


    if eventos:

        try:

            segundos_sem_evento = segundos_desde_evento(
                eventos[0].timestamp_evento
            )


            tempo_formatado = (
                formatar_tempo(
                    segundos_sem_evento
                )
            )


            if (
                segundos_sem_evento
                <= 30
            ):

                nivel_atualizacao = (
                    "ok"
                )


                mensagem_atualizacao = (

                    "✅ Última atualização há "
                    f"{tempo_formatado}"

                )


                status_operacao = (
                    "Recebendo dados normalmente"
                )


            elif (
                segundos_sem_evento
                <= TEMPO_SEM_DADOS_ALERTA
            ):

                nivel_atualizacao = (
                    "atencao"
                )


                mensagem_atualizacao = (

                    "⚠️ Atenção: "
                    "última atualização há "
                    f"{tempo_formatado}"

                )


                status_operacao = (
                    "Atenção: atraso na atualização"
                )


            else:

                nivel_atualizacao = (
                    "alerta"
                )


                mensagem_atualizacao = (

                    "🚨 Alerta: "
                    "última atualização há "
                    f"{tempo_formatado}"

                )


                status_operacao = (
                    "Alerta: sem dados recentes"
                )


        except ValueError:

            nivel_atualizacao = (
                "alerta"
            )


            mensagem_atualizacao = (
                "🚨 Alerta: horário inválido "
                "no último evento"
            )


            status_operacao = (
                "Alerta: horário inválido "
                "no último evento"
            )


    else:

        nivel_atualizacao = (
            "alerta"
        )


        mensagem_atualizacao = (
            "🚨 Alerta: nenhum evento recebido"
        )


        status_operacao = (
            "Alerta: nenhum evento recebido"
        )


    # ======================================
    # RETORNO DASHBOARD
    # ======================================

    return {

        "total_veiculos":
            total_veiculos,

        "total_passagens":
            total_passagens,


        "total_gerado":
            total_gerado,


        "valor_por_passagem": (
            float(
                db.query(models.Concessionaria.valor_padrao)
                .filter(
                    models.Concessionaria.id
                    == request.session.get("concessionaria_ref_id")
                )
                .scalar()
                or 0
            )
        ),

        "valor_a_receber_corrigido":
            total_gerado,


        "refresh_segundos":
            REFRESH_SEGUNDOS,


        "ultima_passagem": {

            "id_veiculo": (

                ultimo_evento.id_veiculo

                if ultimo_evento

                else "-"

            ),


            "faixa": (

                ultimo_evento.faixa

                if ultimo_evento

                else "-"

            ),


            "timestamp_evento": (

                ultimo_evento.timestamp_evento

                if ultimo_evento

                else "-"

            ),


            "valor": (

                ultimo_evento.valor

                if ultimo_evento

                else (
                    float(
                        db.query(models.Concessionaria.valor_padrao)
                        .filter(
                            models.Concessionaria.id
                            == request.session.get("concessionaria_ref_id")
                        )
                        .scalar()
                        or 0
                    )
                )

            ),


            "anomalia": (

                ultimo_evento.anomalia

                if ultimo_evento

                else None

            )

        },


        "eventos": [

            {

                "id":
                    evento.id,

                "id_veiculo":
                    evento.id_veiculo,

                "faixa":
                    evento.faixa,

                "timestamp_evento":
                    evento.timestamp_evento,

                "recebido_em":
                    evento.recebido_em,

                "processado_em":
                    evento.processado_em,

                "valor":
                    evento.valor,

                "anomalia":
                    evento.anomalia

            }

            for evento
            in eventos

        ],


        "total_duplicidades":
            total_duplicidades,


        "duplicidades_recentes": [

            {

                "id_veiculo":
                    evento.id_veiculo,

                "timestamp_evento":
                    evento.timestamp_evento

            }

            for evento
            in duplicidades_recentes

        ],


        "status_operacao":
            status_operacao,


        "segundos_sem_evento":
            segundos_sem_evento,

        "tempo_sem_evento_formatado":
            formatar_tempo(segundos_sem_evento),


        "nivel_atualizacao":
            nivel_atualizacao,


        "mensagem_atualizacao":
            mensagem_atualizacao

    }


# ==========================================
# EXPORTAÇÃO CSV
# ==========================================

@app.get(
    "/exportar-csv"
)
def exportar_csv(
    request: Request,
    anomalia: str = "todos",
    data_inicial: str | None = None,
    data_final: str | None = None,
    data: str | None = None,
    db: Session = Depends(get_db)
):

    # ======================================
    # PROTEÇÃO
    # ======================================

    if not request.session.get(
        "admin_logado"
    ):
        raise HTTPException(
            status_code=401,
            detail="Acesso não autorizado."
        )


    # ======================================
    # PONTOS DE CAPTURA DA CONCESSIONÁRIA
    # ======================================

    pontos_ids = pontos_captura_ids_sessao(request, db)

    data_inicial_filtrada, data_final_filtrada = validar_periodo_filtro(
        data_inicial,
        data_final,
        data,
    )

    consulta_eventos = (
        db.query(
            models.EventoPassagem
        )
        .filter(
            models.EventoPassagem.ponto_captura_id.in_(pontos_ids or [-1])
        )
    )

    consulta_eventos = filtrar_consulta_por_periodo(
        consulta_eventos,
        models.EventoPassagem.timestamp_evento,
        data_inicial_filtrada,
        data_final_filtrada,
    )

    eventos = (
        consulta_eventos
        .order_by(
            models.EventoPassagem.id.desc()
        )
        .all()
    )


    # ======================================
    # FILTROS
    # ======================================

    if anomalia == "duplicidade":

        eventos = [
            evento
            for evento in eventos
            if evento.anomalia
            == "duplicidade"
        ]


    elif anomalia == "ok":

        eventos = [
            evento
            for evento in eventos
            if evento.anomalia is None
        ]


    # ======================================
    # CSV
    # ======================================

    output = io.StringIO()

    writer = csv.writer(
        output
    )


    writer.writerow(
        [
            "Veículo",
            "Concessionária",
            "Data/Hora",
            "Valor",
            "Status"
        ]
    )


    for evento in eventos:

        status = (
            "OK"
            if evento.anomalia is None
            else evento.anomalia.replace("_", " ").title()
        )

        concessionaria = (
            evento.ponto_captura.concessionaria.nome
            if evento.ponto_captura and evento.ponto_captura.concessionaria
            else "Concessionária"
        )

        writer.writerow(
            [
                evento.id_veiculo,
                concessionaria,
                formatar_data_hora_brasilia(evento.timestamp_evento),
                evento.valor,
                status,
            ]
        )

    output.seek(0)


    concessionaria_id = (
        request.session.get(
            "concessionaria_id",
            "admin"
        )
    )


    periodo_arquivo = "todas-as-datas"
    if data_inicial_filtrada or data_final_filtrada:
        periodo_arquivo = (
            f"{data_inicial_filtrada or 'inicio'}_a_"
            f"{data_final_filtrada or 'fim'}"
        )

    nome_arquivo = (
        "relatorio_freeflow_"
        f"concessionaria_{concessionaria_id}_"
        f"{periodo_arquivo}_"
        f"{anomalia}.csv"
    )


    return StreamingResponse(
        iter(
            [
                output.getvalue()
            ]
        ),
        media_type="text/csv",
        headers={
            "Content-Disposition":
                (
                    "attachment; "
                    f"filename={nome_arquivo}"
                )
        }
    )


# ==========================================
# TESTE DO MODELO DE IA
# ==========================================

@app.get(
    "/ia/teste"
)
def testar_ia_api(
    _admin: None = Depends(exigir_admin),
):
    casos = {
        "normal": anomaly.classificar_com_ia(120),
        "duplicidade": anomaly.classificar_com_ia(29),
        "limite_30_segundos": anomaly.classificar_com_ia(TEMPO_DUPLICIDADE),
    }

    return {
        "modelo": "Isolation Forest temporal + salvaguarda de 30 segundos",
        "status": "carregado",
        "janela_duplicidade_segundos": TEMPO_DUPLICIDADE,
        "regra_janela": f"intervalo < {TEMPO_DUPLICIDADE}",
        "casos": casos,
    }


@app.get("/health")
def healthcheck(
    db: Session = Depends(get_db),
):
    db.execute(text("select 1"))
    return {
        "status": "ok",
        "database": "connected",
    }
