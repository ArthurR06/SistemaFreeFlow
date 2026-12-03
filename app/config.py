# configs do projeto
import os
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent

# O arquivo local tem precedência e nunca é versionado.
load_dotenv(BASE_DIR / ".env.local")
load_dotenv(BASE_DIR / ".env")

APP_ENV = os.getenv("APP_ENV", "local")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/freeflow.db")
TEMPO_DUPLICIDADE = int(os.getenv("TEMPO_DUPLICIDADE", "30"))
TEMPO_SEM_DADOS_ALERTA = int(os.getenv("TEMPO_SEM_DADOS_ALERTA", "120"))
REFRESH_SEGUNDOS = int(os.getenv("REFRESH_SEGUNDOS", "1"))
# Área administrativa
ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin")
ESP32_API_KEY = os.getenv("ESP32_API_KEY", "")

# Chave usada para manter o login do admin na sessão
SESSION_SECRET = os.getenv(
    "SESSION_SECRET",
    "freeflow-admin-secret"
)

COOKIE_SECURE = APP_ENV.lower() == "production"


def validar_configuracao() -> None:
    if APP_ENV.lower() != "production":
        return

    erros = []

    if DATABASE_URL.startswith("sqlite"):
        erros.append("DATABASE_URL deve apontar para o PostgreSQL")
    if SESSION_SECRET == "freeflow-admin-secret":
        erros.append("SESSION_SECRET ainda usa o valor padrão")
    if not ESP32_API_KEY:
        erros.append("ESP32_API_KEY não foi configurada")
    if erros:
        raise RuntimeError("Configuração de produção inválida: " + "; ".join(erros))


validar_configuracao()
