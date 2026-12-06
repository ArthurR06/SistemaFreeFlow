from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Float, ForeignKey, Numeric
from sqlalchemy.orm import relationship, synonym

from app.database import Base


# ==========================================================
# CADASTRO DE CONCESSIONÁRIAS
# ==========================================================

class Concessionaria(Base):
    __tablename__ = "concessionarias"

    id = Column(Integer, primary_key=True, index=True)
    codigo = Column(String, nullable=False, unique=True, index=True)
    nome = Column(String, nullable=False)
    sigla = Column(String, nullable=False)
    logo_url = Column(String, nullable=True)
    valor_padrao = Column(Numeric(10, 2), nullable=False, default=5.00)
    ativa = Column(Boolean, nullable=False, default=True)
    criado_em = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    usuarios = relationship("UsuarioConcessionaria", back_populates="concessionaria")
    pontos_captura = relationship("PontoCaptura", back_populates="concessionaria")


# ==========================================================
# PONTOS DE CAPTURA
# ==========================================================

class PontoCaptura(Base):
    __tablename__ = "pontos_captura"

    id = Column(Integer, primary_key=True, index=True)
    codigo = Column(String, nullable=False, unique=True, index=True)
    faixa = Column(Integer, nullable=False)
    sensor_id = Column(String, nullable=True)
    concessionaria_id = Column(
        Integer,
        ForeignKey("concessionarias.id"),
        nullable=False,
        index=True,
    )
    ativo = Column(Boolean, nullable=False, default=True)
    criado_em = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    concessionaria = relationship("Concessionaria", back_populates="pontos_captura")
    eventos = relationship("EventoPassagem", back_populates="ponto_captura")


# ==========================================================
# USUÁRIOS DAS CONCESSIONÁRIAS
# ==========================================================

class UsuarioConcessionaria(Base):
    __tablename__ = "usuarios_concessionarias"

    id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    usuario = Column(
        String,
        nullable=False,
        unique=True,
        index=True
    )

    senha_hash = Column(
        String,
        nullable=False
    )

    concessionaria_ref_id = Column(
        Integer,
        ForeignKey("concessionarias.id"),
        nullable=False,
        index=True,
    )

    ativo = Column(
        Integer,
        nullable=False,
        default=1
    )

    criado_em = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    concessionaria = relationship("Concessionaria", back_populates="usuarios")
    logs_acesso = relationship("LogAcesso", back_populates="usuario_concessionaria")


# ==========================================================
# HISTÓRICO DE ACESSOS
# ==========================================================

class LogAcesso(Base):
    __tablename__ = "logs_acesso"

    id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    tipo_usuario = Column(
        String,
        nullable=False,
        index=True
    )

    identificador = Column(
        String,
        nullable=False
    )

    proprietario_id = Column(
        Integer,
        ForeignKey("proprietarios.id"),
        nullable=True,
        index=True
    )

    veiculo_id = Column(
        Integer,
        ForeignKey("veiculos.id"),
        nullable=True,
        index=True
    )

    usuario_concessionaria_id = Column(
        Integer,
        ForeignKey("usuarios_concessionarias.id"),
        nullable=True,
        index=True
    )

    sucesso = Column(
        Boolean,
        nullable=False
    )

    motivo = Column(
        String,
        nullable=True
    )

    criado_em = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    usuario_concessionaria = relationship("UsuarioConcessionaria", back_populates="logs_acesso")


# ==========================================================
# PROPRIETÁRIOS
# ==========================================================

class Proprietario(Base):
    __tablename__ = "proprietarios"

    id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    nome = Column(
        String,
        nullable=False
    )

    cpf = Column(
        String,
        nullable=False,
        unique=True,
        index=True
    )

    # Um proprietário pode possuir vários veículos
    veiculos = relationship(
        "Veiculo",
        back_populates="proprietario"
    )


# ==========================================================
# VEÍCULOS
# ==========================================================

class Veiculo(Base):
    __tablename__ = "veiculos"

    id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    placa = Column(
        String,
        nullable=False,
        unique=True,
        index=True
    )

    # Pode ficar vazio enquanto a tag ainda não foi associada
    uid_rfid = Column(
        String,
        nullable=True,
        unique=True,
        index=True
    )

    proprietario_id = Column(
        Integer,
        ForeignKey("proprietarios.id"),
        nullable=False
    )

    proprietario = relationship(
        "Proprietario",
        back_populates="veiculos"
    )

    cobrancas = relationship(
        "Cobranca",
        back_populates="veiculo"
    )

    eventos_passagem = relationship(
        "EventoPassagem",
        back_populates="veiculo"
    )


# ==========================================================
# EVENTOS DE PASSAGEM
# ==========================================================

class EventoPassagem(Base):
    __tablename__ = "eventos_passagem"

    id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    # UID RFID recebido do dispositivo, mantido para rastreabilidade.
    id_veiculo = Column(
        String,
        nullable=False,
        index=True,
    )

    # Vínculo opcional com o cadastro; leituras de tags ainda não cadastradas
    # continuam registradas sem perder o UID original.
    veiculo_id = Column(
        Integer,
        ForeignKey("veiculos.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    faixa = Column(
        Integer,
        nullable=False
    )

    # Horário real da passagem, armazenado com fuso (UTC no banco).
    timestamp_evento = Column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    # Nome semântico novo; timestamp_evento permanece como alias de compatibilidade.
    ocorrido_em = synonym("timestamp_evento")

    # Horários de recebimento e processamento não são inferidos para dados antigos.
    recebido_em = Column(
        DateTime(timezone=True),
        nullable=True,
        default=lambda: datetime.now(timezone.utc),
    )
    processado_em = Column(
        DateTime(timezone=True),
        nullable=True,
    )

    ponto_captura_id = Column(
        Integer,
        ForeignKey("pontos_captura.id"),
        nullable=True,
        index=True,
    )

    sensor_id = Column(
        String,
        nullable=True
    )

    origem = Column(
        String,
        nullable=True
    )

    valor = Column(
        Float,
        default=5.0
    )

    processado = Column(
        Integer,
        default=0
    )

    anomalia = Column(
        String,
        nullable=True
    )

    ponto_captura = relationship("PontoCaptura", back_populates="eventos")
    veiculo = relationship("Veiculo", back_populates="eventos_passagem")


# ==========================================================
# COBRANÇAS
# ==========================================================

class Cobranca(Base):
    __tablename__ = "cobrancas"

    id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    # Cada evento pode gerar no máximo uma cobrança
    evento_id = Column(
        Integer,
        ForeignKey("eventos_passagem.id"),
        nullable=False,
        unique=True
    )

    veiculo_id = Column(
        Integer,
        ForeignKey("veiculos.id"),
        nullable=False
    )

    valor = Column(
        Float,
        nullable=False,
        default=5.0
    )

    status = Column(
        String,
        nullable=False,
        default="pendente"
    )

    timestamp_criacao = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    veiculo = relationship(
        "Veiculo",
        back_populates="cobrancas"
    )

    evento = relationship(
        "EventoPassagem"
    )
