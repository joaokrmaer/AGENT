"""
Integração com o Google Sheets via OAuth2.
Responsável por ler a agenda e atualizar o status de envio.
"""
import os
import logging
import gspread
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from dotenv import load_dotenv

load_dotenv()

GOOGLE_SHEETS_ID = os.getenv("GOOGLE_SHEETS_ID", "")
GOOGLE_CREDENTIALS_PATH = os.getenv(
    "GOOGLE_CREDENTIALS_PATH", "/app/credentials/token.json"
)
GOOGLE_CLIENT_SECRETS_PATH = os.getenv(
    "GOOGLE_CLIENT_SECRETS_PATH", "/app/credentials/client_secrets.json"
)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]

# Índices das colunas na planilha (baseado em 0)
COL_NOME = 0
COL_TELEFONE = 1
COL_DATA = 2
COL_HORA = 3
COL_STATUS = 4

# Valores de status válidos
STATUS_PENDENTE = "PENDENTE"
STATUS_ENVIADO = "ENVIADO"
STATUS_ERRO_NUMERO = "ERRO_NUMERO"
STATUS_ERRO_ENVIO = "ERRO_ENVIO"

logger = logging.getLogger(__name__)


def get_client() -> gspread.Client:
    """
    Autentica com o Google Sheets via OAuth2.
    Na primeira execução, exige interação do usuário (ver setup_oauth.py).
    Nas execuções seguintes, reutiliza o token salvo em GOOGLE_CREDENTIALS_PATH.
    """
    creds = None

    # Carrega token salvo, se existir
    if os.path.exists(GOOGLE_CREDENTIALS_PATH):
        creds = Credentials.from_authorized_user_file(GOOGLE_CREDENTIALS_PATH, SCOPES)

    # Renova token expirado automaticamente
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        with open(GOOGLE_CREDENTIALS_PATH, "w") as token_file:
            token_file.write(creds.to_json())

    if not creds or not creds.valid:
        raise RuntimeError(
            "Token OAuth2 não encontrado ou inválido. "
            "Execute 'python setup_oauth.py' localmente para gerar o token."
        )

    return gspread.authorize(creds)


def read_agenda() -> list[dict]:
    """
    Lê todas as linhas da planilha Google Sheets.
    Retorna lista de dicionários com os dados dos pacientes.
    Pula a primeira linha (cabeçalho).
    """
    client = get_client()
    sheet = client.open_by_key(GOOGLE_SHEETS_ID).sheet1
    rows = sheet.get_all_values()

    if not rows or len(rows) < 2:
        logger.info("Planilha vazia ou sem registros além do cabeçalho.")
        return []

    result = []
    # Começa do índice 2 (linha 1 = cabeçalho, linha 2 = primeiro dado no gspread)
    for i, row in enumerate(rows[1:], start=2):
        if len(row) < 5:
            logger.warning(f"Linha {i} ignorada: colunas insuficientes ({len(row)})")
            continue
        result.append({
            "row_index": i,
            "nome": row[COL_NOME].strip(),
            "telefone": row[COL_TELEFONE].strip(),
            "data": row[COL_DATA].strip(),
            "hora": row[COL_HORA].strip(),
            "status": row[COL_STATUS].strip().upper(),
        })

    logger.info(f"{len(result)} linhas lidas da planilha.")
    return result


def update_status(row_index: int, status: str) -> None:
    """
    Atualiza o campo Status de uma linha específica na planilha.
    row_index é 1-based (conforme gspread).
    """
    try:
        client = get_client()
        sheet = client.open_by_key(GOOGLE_SHEETS_ID).sheet1
        # COL_STATUS + 1 porque gspread usa índice 1-based para colunas
        sheet.update_cell(row_index, COL_STATUS + 1, status)
        logger.info(f"Linha {row_index}: status atualizado para '{status}'")
    except Exception as e:
        logger.error(f"Erro ao atualizar status da linha {row_index}: {e}")
        raise
