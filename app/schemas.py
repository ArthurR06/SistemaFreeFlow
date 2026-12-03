# valida dados da api
from datetime import datetime

from pydantic import BaseModel


# =========================
# USUÁRIOS DAS CONCESSIONÁRIAS
# =========================

class ConcessionariaCreate(BaseModel):
    codigo: str
    nome: str
    sigla: str
    logo_url: str | None = None
    valor_padrao: float = 5.0
    ativa: bool = True


class ConcessionariaResponse(BaseModel):
    id: int
    codigo: str
    nome: str
    sigla: str
    logo_url: str | None = None
    valor_padrao: float
    ativa: bool

    class Config:
        from_attributes = True


class PontoCapturaCreate(BaseModel):
    codigo: str
    faixa: int
    sensor_id: str | None = None
    concessionaria_id: int
    ativo: bool = True


class PontoCapturaResponse(BaseModel):
    id: int
    codigo: str
    faixa: int
    sensor_id: str | None = None
    concessionaria_id: int
    ativo: bool

    class Config:
        from_attributes = True


class UsuarioConcessionariaResponse(BaseModel):
    id: int
    usuario: str
    concessionaria_ref_id: int
    concessionaria_id: str
    concessionaria_nome: str
    faixas_permitidas: str
    ativo: int
    criado_em: str

    class Config:
        from_attributes = True


# entrada
class EventoCreate(BaseModel):
    id_veiculo: str
    faixa: int
    timestamp_evento: datetime
    sensor_id: str | None = None
    origem: str | None = None


# saída
class EventoResponse(BaseModel):
    id: int
    id_veiculo: str
    faixa: int
    timestamp_evento: datetime
    ocorrido_em: datetime | None = None
    recebido_em: datetime | None = None
    processado_em: datetime | None = None
    ponto_captura_id: int | None = None
    sensor_id: str | None = None
    origem: str | None = None
    valor: float
    processado: int
    anomalia: str | None = None

    class Config:
        from_attributes = True

# =========================
# PROPRIETÁRIOS
# =========================

class ProprietarioCreate(BaseModel):
    nome: str
    cpf: str


class ProprietarioResponse(BaseModel):
    id: int
    nome: str
    cpf: str

    class Config:
        from_attributes = True


# =========================
# VEÍCULOS
# =========================

class VeiculoCreate(BaseModel):
    placa: str
    proprietario_id: int
    uid_rfid: str | None = None


class VeiculoResponse(BaseModel):
    id: int
    placa: str
    uid_rfid: str | None = None
    proprietario_id: int

    class Config:
        from_attributes = True


# =========================
# ASSOCIAÇÃO DE RFID
# =========================

class AssociarRFID(BaseModel):
    uid_rfid: str


# =========================
# COBRANÇAS
# =========================

class CobrancaResponse(BaseModel):
    id: int
    evento_id: int
    veiculo_id: int
    valor: float
    status: str
    timestamp_criacao: str

    class Config:
        from_attributes = True

        # =========================
# PORTAL DO CLIENTE
# =========================

class PortalConsulta(BaseModel):
    cpf: str
    placa: str
    registrar_acesso: bool = False


class PortalPagamento(BaseModel):
    cpf: str = ""
    placa: str = ""


class PortalPagamentoIniciar(PortalPagamento):
    cobrancas: list[int]
    metodo: str


class PortalPagamentoConfirmar(BaseModel):
    token: str
