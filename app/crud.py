# operações banco
from sqlalchemy import func
from sqlalchemy.orm import Session
from datetime import datetime, timezone
from time import perf_counter

from app import models, schemas
from app.security import gerar_hash_senha, verificar_senha


def registrar_acesso(
    db: Session,
    *,
    tipo_usuario: str,
    identificador: str,
    sucesso: bool,
    motivo: str | None = None,
    proprietario_id: int | None = None,
    veiculo_id: int | None = None,
    usuario_concessionaria_id: int | None = None,
):
    """Registra uma tentativa de acesso sem bloquear o fluxo de autenticação."""
    try:
        log = models.LogAcesso(
            tipo_usuario=tipo_usuario,
            identificador=(identificador or "não informado").strip(),
            proprietario_id=proprietario_id,
            veiculo_id=veiculo_id,
            usuario_concessionaria_id=usuario_concessionaria_id,
            sucesso=sucesso,
            motivo=motivo,
            criado_em=datetime.now(timezone.utc),
        )
        db.add(log)
        db.commit()
        return log
    except Exception as erro:
        db.rollback()
        print(f"Não foi possível registrar o acesso: {erro}")
        return None


# ==========================================================
# USUÁRIOS DAS CONCESSIONÁRIAS
# ==========================================================

def buscar_usuario_concessionaria(
    db: Session,
    usuario: str
):
    if not usuario:
        return None

    return (
        db.query(models.UsuarioConcessionaria)
        .filter(
            func.lower(models.UsuarioConcessionaria.usuario)
            == usuario.strip().casefold()
        )
        .first()
    )


def autenticar_usuario_concessionaria(
    db: Session,
    usuario: str,
    senha: str
):
    usuario_db = buscar_usuario_concessionaria(
        db,
        usuario
    )

    if (
        not usuario_db
        or usuario_db.ativo != 1
        or not senha
        or not verificar_senha(
            senha,
            usuario_db.senha_hash
        )
    ):
        return None

    return usuario_db


def obter_faixas_usuario_concessionaria(
    usuario: models.UsuarioConcessionaria
):
    if not usuario.concessionaria:
        return []
    return sorted({
        ponto.faixa
        for ponto in usuario.concessionaria.pontos_captura
        if ponto.ativo
    })


def buscar_concessionaria_por_codigo(db: Session, codigo: str):
    if not codigo:
        return None
    return (
        db.query(models.Concessionaria)
        .filter(func.lower(models.Concessionaria.codigo) == codigo.strip().casefold())
        .first()
    )


def listar_concessionarias(db: Session, somente_ativas: bool = True):
    consulta = db.query(models.Concessionaria)
    if somente_ativas:
        consulta = consulta.filter(models.Concessionaria.ativa.is_(True))
    return consulta.order_by(models.Concessionaria.nome.asc()).all()


def listar_pontos_captura(
    db: Session,
    concessionaria_id: int | None = None,
    somente_ativos: bool = True,
):
    consulta = db.query(models.PontoCaptura)
    if concessionaria_id is not None:
        consulta = consulta.filter(models.PontoCaptura.concessionaria_id == concessionaria_id)
    if somente_ativos:
        consulta = consulta.filter(models.PontoCaptura.ativo.is_(True))
    return consulta.order_by(models.PontoCaptura.concessionaria_id, models.PontoCaptura.faixa).all()


def buscar_ponto_captura(db: Session, faixa: int, sensor_id: str | None):
    consulta = (
        db.query(models.PontoCaptura)
        .join(models.Concessionaria)
        .filter(
            models.PontoCaptura.faixa == faixa,
            models.PontoCaptura.ativo.is_(True),
            models.Concessionaria.ativa.is_(True),
        )
    )
    if sensor_id:
        consulta = consulta.filter(models.PontoCaptura.sensor_id == sensor_id)
    else:
        consulta = consulta.filter(models.PontoCaptura.sensor_id.is_(None))

    pontos = consulta.limit(2).all()
    # Nunca associa um dispositivo a uma concessionária arbitrariamente.
    return pontos[0] if len(pontos) == 1 else None


def obter_faixas_usuario_concessionaria(usuario: models.UsuarioConcessionaria):
    if not usuario.concessionaria:
        return []
    return sorted({
        ponto.faixa
        for ponto in usuario.concessionaria.pontos_captura
        if ponto.ativo
    })


def criar_concessionaria(
    db: Session,
    dados: schemas.ConcessionariaCreate,
):
    if buscar_concessionaria_por_codigo(db, dados.codigo):
        raise ValueError("Já existe uma concessionária com este código.")
    concessionaria = models.Concessionaria(
        codigo=dados.codigo.strip(),
        nome=dados.nome.strip(),
        sigla=dados.sigla.strip(),
        logo_url=dados.logo_url,
        valor_padrao=dados.valor_padrao,
        ativa=dados.ativa,
    )
    db.add(concessionaria)
    db.commit()
    db.refresh(concessionaria)
    return concessionaria


def criar_ponto_captura(
    db: Session,
    dados: schemas.PontoCapturaCreate,
):
    concessionaria = (
        db.query(models.Concessionaria)
        .filter(
            models.Concessionaria.id == dados.concessionaria_id,
            models.Concessionaria.ativa.is_(True),
        )
        .first()
    )
    if not concessionaria:
        raise ValueError("A concessionária informada não existe ou está inativa.")
    if db.query(models.PontoCaptura).filter(
        models.PontoCaptura.codigo == dados.codigo.strip()
    ).first():
        raise ValueError("Já existe um ponto de captura com este código.")
    ponto = models.PontoCaptura(
        codigo=dados.codigo.strip(),
        faixa=dados.faixa,
        sensor_id=dados.sensor_id,
        concessionaria_id=concessionaria.id,
        ativo=dados.ativo,
    )
    db.add(ponto)
    db.commit()
    db.refresh(ponto)
    return ponto


def inicializar_usuarios_concessionarias(db: Session, registros: list[dict]):
    """Cria/atualiza concessionárias, pontos e usuários de demonstração."""
    usuarios_processados = 0

    for dados in registros:
        codigo = str(dados["codigo"]).strip()
        concessionaria = buscar_concessionaria_por_codigo(db, codigo)
        if not concessionaria:
            concessionaria = models.Concessionaria(
                codigo=codigo,
                nome=dados["nome"].strip(),
                sigla=dados["sigla"].strip(),
                logo_url=dados.get("logo_url"),
                valor_padrao=dados["valor_padrao"],
                ativa=bool(dados.get("ativa", True)),
            )
            db.add(concessionaria)
            db.flush()
        else:
            concessionaria.nome = dados["nome"].strip()
            concessionaria.sigla = dados["sigla"].strip()
            concessionaria.logo_url = dados.get("logo_url")
            concessionaria.valor_padrao = dados["valor_padrao"]
            concessionaria.ativa = bool(dados.get("ativa", True))
            db.flush()

        for ponto_dados in dados.get("pontos_captura", []):
            ponto = (
                db.query(models.PontoCaptura)
                .filter(models.PontoCaptura.codigo == ponto_dados["codigo"])
                .first()
            )
            if not ponto:
                ponto = models.PontoCaptura(
                    codigo=ponto_dados["codigo"],
                    concessionaria_id=concessionaria.id,
                    faixa=int(ponto_dados["faixa"]),
                    sensor_id=ponto_dados.get("sensor_id"),
                )
                db.add(ponto)
            else:
                ponto.concessionaria_id = concessionaria.id
                ponto.faixa = int(ponto_dados["faixa"])
                ponto.sensor_id = ponto_dados.get("sensor_id")
                ponto.ativo = True

        nome_usuario = str(dados["usuario"]).strip().casefold()
        senha = str(dados.get("senha") or "")
        if not nome_usuario:
            raise ValueError("O usuário administrativo de demonstração é obrigatório.")

        # Usuário é identificado pelo próprio login; uma empresa pode ter
        # vários administradores sem sobrescrever contas existentes.
        existente = buscar_usuario_concessionaria(db, nome_usuario)

        if not existente and not senha:
            raise ValueError(f"Defina a senha do novo usuário administrativo {nome_usuario} no ambiente.")

        if existente:
            existente.usuario = nome_usuario
            existente.concessionaria_ref_id = concessionaria.id
            existente.ativo = 1
            if senha:
                existente.senha_hash = gerar_hash_senha(senha)
        else:
            db.add(models.UsuarioConcessionaria(
                usuario=nome_usuario,
                senha_hash=gerar_hash_senha(senha),
                concessionaria_ref_id=concessionaria.id,
                ativo=1,
                criado_em=datetime.now().isoformat(timespec="seconds"),
            ))
        usuarios_processados += 1

    db.commit()
    return usuarios_processados


# ==========================================================
# EVENTOS
# ==========================================================

# cria evento
def criar_evento(
    db: Session,
    evento: schemas.EventoCreate,
    recebido_em: datetime | None = None,
):
    inicio_criacao_evento = perf_counter()
    ponto = buscar_ponto_captura(db, faixa=evento.faixa, sensor_id=evento.sensor_id)
    if not ponto:
        raise LookupError(
            f"Nenhum ponto de captura ativo foi cadastrado para a faixa "
            f"{evento.faixa} e o sensor {evento.sensor_id or 'não informado'}."
        )
    timestamp_evento = evento.timestamp_evento
    if timestamp_evento is None:
        raise LookupError(
            "Horário da passagem não informado. O ESP32 deve sincronizar via NTP."
        )
    if timestamp_evento.tzinfo is None:
        # Compatibilidade com clientes antigos que enviavam horário local de Brasília.
        from zoneinfo import ZoneInfo
        timestamp_evento = timestamp_evento.replace(
            tzinfo=ZoneInfo("America/Sao_Paulo")
        )

    uid_veiculo = evento.id_veiculo.strip().upper()
    veiculo_cadastrado = (
        db.query(models.Veiculo)
        .filter(func.upper(models.Veiculo.uid_rfid) == uid_veiculo)
        .first()
    )

    db_evento = models.EventoPassagem(
        id_veiculo=uid_veiculo,
        veiculo_id=veiculo_cadastrado.id if veiculo_cadastrado else None,
        faixa=evento.faixa,
        timestamp_evento=timestamp_evento.astimezone(timezone.utc),
        recebido_em=recebido_em or datetime.now(timezone.utc),
        ponto_captura_id=ponto.id,
        sensor_id=evento.sensor_id,
        origem=evento.origem,
        valor=float(ponto.concessionaria.valor_padrao)
    )

    db.add(db_evento)
    db.commit()
    db.refresh(db_evento)

    tempo_criacao_ms = (perf_counter() - inicio_criacao_evento) * 1000
    print(
        "LATENCIA_DB_CRIAR_EVENTO "
        f"event_id={db_evento.id} "
        f"duracao_ms={tempo_criacao_ms:.3f}"
    )

    return db_evento


# últimos eventos
def listar_eventos(
    db: Session,
    limite: int = 20,
    ponto_captura_ids: list[int] | None = None,
):
    consulta = db.query(models.EventoPassagem)
    if ponto_captura_ids is not None:
        if not ponto_captura_ids:
            return []
        consulta = consulta.filter(
            models.EventoPassagem.ponto_captura_id.in_(ponto_captura_ids)
        )
    return (
        consulta
        .order_by(models.EventoPassagem.id.desc())
        .limit(limite)
        .all()
    )


# todos eventos
def listar_todos_eventos(db: Session):
    return (
        db.query(models.EventoPassagem)
        .order_by(models.EventoPassagem.id.desc())
        .all()
    )


# contagem
def contar_eventos(db: Session):
    return db.query(models.EventoPassagem).count()


# conta duplicidade
def contar_duplicidades(db: Session):
    return (
        db.query(models.EventoPassagem)
        .filter(
            models.EventoPassagem.anomalia == "duplicidade"
        )
        .count()
    )


# soma total
def total_gerado(db: Session):
    eventos = db.query(models.EventoPassagem).all()

    return sum(
        e.valor
        for e in eventos
        if e.anomalia is None
    )


# últimas duplicidades
def ultimas_duplicidades(db: Session, limite: int = 5):
    return (
        db.query(models.EventoPassagem)
        .filter(
            models.EventoPassagem.anomalia == "duplicidade"
        )
        .order_by(models.EventoPassagem.id.desc())
        .limit(limite)
        .all()
    )


# ==========================================================
# PROPRIETÁRIOS
# ==========================================================

def criar_proprietario(
    db: Session,
    proprietario: schemas.ProprietarioCreate
):
    db_proprietario = models.Proprietario(
        nome=proprietario.nome.strip(),
        cpf=proprietario.cpf.strip()
    )

    db.add(db_proprietario)
    db.commit()
    db.refresh(db_proprietario)

    return db_proprietario


def listar_proprietarios(db: Session):
    return (
        db.query(models.Proprietario)
        .order_by(models.Proprietario.nome.asc())
        .all()
    )


def buscar_proprietario_por_id(
    db: Session,
    proprietario_id: int
):
    return (
        db.query(models.Proprietario)
        .filter(
            models.Proprietario.id == proprietario_id
        )
        .first()
    )


def buscar_proprietario_por_cpf(
    db: Session,
    cpf: str
):
    return (
        db.query(models.Proprietario)
        .filter(
            models.Proprietario.cpf == cpf
        )
        .first()
    )


# ==========================================================
# VEÍCULOS
# ==========================================================

def criar_veiculo(
    db: Session,
    veiculo: schemas.VeiculoCreate
):
    uid = None

    if veiculo.uid_rfid:
        uid = veiculo.uid_rfid.strip().upper()

    db_veiculo = models.Veiculo(
        placa=veiculo.placa.strip().upper(),
        uid_rfid=uid,
        proprietario_id=veiculo.proprietario_id
    )

    db.add(db_veiculo)
    db.commit()
    db.refresh(db_veiculo)

    return db_veiculo


def listar_veiculos(db: Session):
    return (
        db.query(models.Veiculo)
        .order_by(models.Veiculo.placa.asc())
        .all()
    )


def buscar_veiculo_por_id(
    db: Session,
    veiculo_id: int
):
    return (
        db.query(models.Veiculo)
        .filter(
            models.Veiculo.id == veiculo_id
        )
        .first()
    )


def buscar_veiculo_por_placa(
    db: Session,
    placa: str
):
    return (
        db.query(models.Veiculo)
        .filter(
            models.Veiculo.placa == placa.strip().upper()
        )
        .first()
    )


def buscar_veiculo_por_uid(
    db: Session,
    uid_rfid: str
):
    return (
        db.query(models.Veiculo)
        .filter(
            models.Veiculo.uid_rfid
            == uid_rfid.strip().upper()
        )
        .first()
    )


# ==========================================================
# ASSOCIAR RFID AO VEÍCULO
# ==========================================================

def associar_rfid(
    db: Session,
    veiculo_id: int,
    uid_rfid: str
):
    veiculo = buscar_veiculo_por_id(
        db,
        veiculo_id
    )

    if not veiculo:
        return None

    veiculo.uid_rfid = (
        uid_rfid
        .strip()
        .upper()
    )

    db.commit()
    db.refresh(veiculo)

    return veiculo


# ==========================================================
# COBRANÇAS
# ==========================================================

def criar_cobranca(
    db: Session,
    evento: models.EventoPassagem,
    veiculo: models.Veiculo
):
    # Não permite cobrança duplicada
    existente = (
        db.query(models.Cobranca)
        .filter(
            models.Cobranca.evento_id == evento.id
        )
        .first()
    )

    if existente:
        return existente

    db_cobranca = models.Cobranca(
        evento_id=evento.id,
        veiculo_id=veiculo.id,
        valor=evento.valor,
        status="pendente",
        timestamp_criacao=datetime.now().isoformat(
            timespec="seconds"
        )
    )

    db.add(db_cobranca)
    db.commit()
    db.refresh(db_cobranca)

    return db_cobranca


def listar_cobrancas(db: Session):
    return (
        db.query(models.Cobranca)
        .order_by(models.Cobranca.id.desc())
        .all()
    )


def contar_cobrancas(db: Session):
    return db.query(
        models.Cobranca
    ).count()


def contar_cobrancas_pendentes(db: Session):
    return (
        db.query(models.Cobranca)
        .filter(
            models.Cobranca.status == "pendente"
        )
        .count()
    )


def contar_cobrancas_pagas(db: Session):
    return (
        db.query(models.Cobranca)
        .filter(
            models.Cobranca.status == "pago"
        )
        .count()
    )


def valor_total_cobrancas(db: Session):
    cobrancas = db.query(
        models.Cobranca
    ).all()

    return sum(
        cobranca.valor
        for cobranca in cobrancas
    )
