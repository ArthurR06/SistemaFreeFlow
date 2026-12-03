"""Carga inicial dos cadastros demonstrativos no PostgreSQL."""

import os

from app.config import BASE_DIR  # noqa: F401 - carrega as variáveis do .env
from app.crud import inicializar_usuarios_concessionarias
from app.database import SessionLocal


def registros_iniciais() -> list[dict]:
    return [
        {
            "codigo": "A",
            "nome": "ConectaVia",
            "sigla": "CV",
            "logo_url": "/static/logos/conectavia-simbolo.png",
            "valor_padrao": float(os.getenv("VALOR_PASSAGEM_A", "5.00")),
            "usuario": os.getenv("CONCESSIONARIA_A_USER", "conectavia"),
            "senha": os.getenv("CONCESSIONARIA_A_PASSWORD", ""),
            "pontos_captura": [
                {"codigo": "A-FAIXA-1-rfid_faixa_1", "faixa": 1, "sensor_id": "rfid_faixa_1"}
            ],
        },
        {
            "codigo": "B",
            "nome": "RotaLink",
            "sigla": "RL",
            "logo_url": "/static/logos/rotalink-simbolo.png",
            "valor_padrao": float(os.getenv("VALOR_PASSAGEM_B", "7.50")),
            "usuario": os.getenv("CONCESSIONARIA_B_USER", "rotalink"),
            "senha": os.getenv("CONCESSIONARIA_B_PASSWORD", ""),
            "pontos_captura": [
                {"codigo": "B-FAIXA-2-rfid_faixa_2", "faixa": 2, "sensor_id": "rfid_faixa_2"}
            ],
        },
    ]


def main() -> None:
    with SessionLocal() as db:
        total = inicializar_usuarios_concessionarias(db, registros_iniciais())
    print(f"Usuários administrativos processados: {total}")


if __name__ == "__main__":
    main()
