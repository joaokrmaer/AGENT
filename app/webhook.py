"""
Webhook para receber eventos da Evolution API.

Fluxo:
  1. Evolution API envia POST /webhook/whatsapp com evento de mensagem recebida
  2. Extrai telefone e texto da mensagem
  3. Busca o paciente na planilha pelo telefone
  4. Detecta palavra-chave (confirmar / cancelar)
  5. Atualiza status na planilha
  6. Envia resposta automática via Evolution API

LID mapping (contas WhatsApp novas usam @lid em vez de @s.whatsapp.net):
  - messages.update DELIVERY_ACK com @s.whatsapp.net → salva {msg_id: phone} no Redis
  - messages.update READ com @lid → correlaciona pelo msg_id, salva {lid: phone} no Redis
  - messages.upsert com @lid → busca phone no Redis pelo lid
"""
import os
import re
import logging
import httpx
import gspread
import redis as redis_lib
from fastapi import APIRouter, Request, HTTPException
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleRequest
from dotenv import load_dotenv
from gemini_ai import ask_gemini

load_dotenv()

logger = logging.getLogger(__name__)

router = APIRouter()

# ── Configurações ──────────────────────────────────────────────
GOOGLE_SHEETS_ID = os.getenv("GOOGLE_SHEETS_ID", "")
GOOGLE_CREDENTIALS_PATH = os.getenv("GOOGLE_CREDENTIALS_PATH", "/app/credentials/token.json")
GOOGLE_CLIENT_SECRETS_PATH = os.getenv("GOOGLE_CLIENT_SECRETS_PATH", "/app/credentials/client_secrets.json")

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://evolution:8080")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_INSTANCE = os.getenv("EVOLUTION_INSTANCE", "ISg")

REDIS_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/1")

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]

# Índices das colunas
COL_NOME = 0
COL_TELEFONE = 1
COL_STATUS = 4

# Status possíveis
STATUS_CONFIRMADO = "CONFIRMADO"
STATUS_CANCELADO = "CANCELADO"

# Palavras-chave que indicam confirmação ou cancelamento
PALAVRAS_CONFIRMAR = {"sim", "confirmo", "confirmado", "ok", "s", "1"}
PALAVRAS_CANCELAR = {"nao", "não", "cancelo", "cancelar", "cancelado", "n", "2"}

# TTLs Redis
TTL_MSG_ID = 7 * 24 * 3600   # 7 dias — mapeia msg_id → phone (DELIVERY_ACK)
TTL_LID = 30 * 24 * 3600     # 30 dias — mapeia lid → phone (após correlação READ)


# ── Redis ──────────────────────────────────────────────────────
def get_redis() -> redis_lib.Redis:
    return redis_lib.from_url(REDIS_URL, decode_responses=True)


# ── Google Sheets ──────────────────────────────────────────────
def get_sheet():
    """Retorna a primeira aba da planilha autenticada."""
    creds = None
    if os.path.exists(GOOGLE_CREDENTIALS_PATH):
        creds = Credentials.from_authorized_user_file(GOOGLE_CREDENTIALS_PATH, SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(GoogleRequest())
        with open(GOOGLE_CREDENTIALS_PATH, "w") as f:
            f.write(creds.to_json())
    if not creds or not creds.valid:
        raise RuntimeError("Token OAuth2 inválido. Execute setup_oauth.py.")
    client = gspread.authorize(creds)
    return client.open_by_key(GOOGLE_SHEETS_ID).sheet1


def normalizar_telefone(numero: str) -> str:
    """
    Normaliza número para comparação usando apenas os últimos 8 dígitos.
    Independente de formato: com ou sem DDI 55, com ou sem o 9 extra.
    Ex: '42984114874', '554284114874', '5542984114874' → '84114874'
    """
    digits = re.sub(r"\D", "", str(numero))
    return digits[-8:] if len(digits) >= 8 else digits


def buscar_paciente_por_telefone(sheet, telefone_recebido: str):
    """
    Busca a linha do paciente na planilha pelo telefone.
    Retorna (row_index, nome) ou (None, None) se não encontrar.
    """
    telefone_normalizado = normalizar_telefone(telefone_recebido)
    rows = sheet.get_all_values()

    for i, row in enumerate(rows[1:], start=2):  # pula cabeçalho
        if len(row) <= COL_TELEFONE:
            continue
        telefone_planilha = normalizar_telefone(row[COL_TELEFONE])
        if telefone_planilha == telefone_normalizado:
            nome = row[COL_NOME].strip() if len(row) > COL_NOME else "Paciente"
            return i, nome

    return None, None


# ── Evolution API ──────────────────────────────────────────────
def enviar_resposta(telefone: str, mensagem: str):
    """Envia mensagem de resposta automática via Evolution API."""
    url = f"{EVOLUTION_API_URL}/message/sendText/{EVOLUTION_INSTANCE}"
    headers = {"apikey": EVOLUTION_API_KEY, "Content-Type": "application/json"}
    payload = {"number": telefone, "text": mensagem}

    try:
        with httpx.Client(timeout=10) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code not in (200, 201):
                logger.warning(f"Falha ao enviar resposta para {telefone}: {resp.text}")
    except Exception as e:
        logger.error(f"Erro ao enviar resposta automática: {e}")


# ── LID mapping helpers ────────────────────────────────────────
def _lid_numero(jid: str) -> str:
    """Extrai a parte numérica de um JID @lid. Ex: '127024328872150@lid' → '127024328872150'"""
    return jid.split("@")[0]


def _salvar_msgid_phone(msg_id: str, phone: str):
    """Salva mapeamento msg_id → phone no Redis (TTL 7 dias)."""
    try:
        r = get_redis()
        r.setex(f"lid_msg:{msg_id}", TTL_MSG_ID, phone)
        logger.info(f"[LID] Salvo msg_id={msg_id} → phone={phone}")
    except Exception as e:
        logger.warning(f"[LID] Falha ao salvar msg_id no Redis: {e}")


def _salvar_lid_phone(lid: str, phone: str):
    """Salva mapeamento lid → phone no Redis (TTL 30 dias)."""
    try:
        r = get_redis()
        r.setex(f"lid_phone:{lid}", TTL_LID, phone)
        logger.info(f"[LID] Salvo lid={lid} → phone={phone}")
    except Exception as e:
        logger.warning(f"[LID] Falha ao salvar lid no Redis: {e}")


def _resolver_lid(lid: str) -> str | None:
    """Retorna o phone correspondente ao LID, ou None se não mapeado."""
    try:
        r = get_redis()
        return r.get(f"lid_phone:{lid}")
    except Exception as e:
        logger.warning(f"[LID] Falha ao resolver lid no Redis: {e}")
        return None


# ── Webhook endpoint ───────────────────────────────────────────
@router.post("/webhook/whatsapp")
async def whatsapp_webhook(request: Request):
    """
    Recebe eventos da Evolution API.
    Processa mensagens recebidas e status updates para mapeamento LID→phone.
    """
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Payload inválido")

    event = payload.get("event", "")
    logger.info(f"Webhook recebido: event={event}")

    # ── messages.update: captura mapeamento LID↔phone ──────────
    if event in ("messages.update", "MESSAGES_UPDATE"):
        logger.info(f"[UPDATE] data={payload.get('data')}")
        updates = payload.get("data", [])
        if isinstance(updates, dict):
            updates = [updates]
        for upd in updates:
            key = upd.get("key", {})
            msg_id = key.get("id", "")
            remote_jid = key.get("remoteJid", "")
            from_me = key.get("fromMe", False)
            status = upd.get("update", {}).get("status", "")

            if not from_me or not msg_id:
                continue

            if "@s.whatsapp.net" in remote_jid and status in ("DELIVERY_ACK", "DELIVERED"):
                # Mensagem entregue → salva msg_id → phone para correlação futura
                phone = remote_jid.replace("@s.whatsapp.net", "")
                _salvar_msgid_phone(msg_id, phone)

            elif "@lid" in remote_jid and status in ("READ", "PLAYED"):
                # Paciente leu a mensagem com @lid → busca phone pelo msg_id
                lid = _lid_numero(remote_jid)
                try:
                    r = get_redis()
                    phone = r.get(f"lid_msg:{msg_id}")
                except Exception:
                    phone = None

                if phone:
                    _salvar_lid_phone(lid, phone)
                else:
                    logger.warning(f"[LID] READ event: msg_id={msg_id} não encontrado no Redis para lid={lid}")

        return {"status": "ok", "event": event}

    # ── messages.upsert: processa resposta do paciente ─────────
    if event not in ("messages.upsert", "MESSAGES_UPSERT"):
        return {"status": "ignored", "event": event}

    data = payload.get("data", {})

    # Ignora mensagens enviadas pelo próprio sistema
    key = data.get("key", {})
    if key.get("fromMe", False):
        return {"status": "ignored", "reason": "fromMe"}

    remote_jid = key.get("remoteJid", "")

    # Ignora mensagens de grupos
    if "@g.us" in remote_jid:
        return {"status": "ignored", "reason": "group_message"}

    # Determina o telefone do remetente
    if "@s.whatsapp.net" in remote_jid:
        telefone = remote_jid.replace("@s.whatsapp.net", "")

    elif "@lid" in remote_jid:
        lid = _lid_numero(remote_jid)
        telefone = _resolver_lid(lid)
        if not telefone:
            logger.info(f"[LID] Mensagem de lid={lid} sem mapeamento no Redis — ignorada.")
            return {"status": "ignored", "reason": "lid_not_mapped"}
        logger.info(f"[LID] lid={lid} resolvido para phone={telefone}")

    else:
        logger.info(f"Formato de remoteJid desconhecido: {remote_jid}")
        return {"status": "ignored", "reason": "unknown_jid_format"}

    # Extrai texto da mensagem
    message = data.get("message", {})
    texto = (
        message.get("conversation")
        or message.get("extendedTextMessage", {}).get("text")
        or ""
    ).strip().lower()

    if not texto:
        return {"status": "ignored", "reason": "no_text"}

    logger.info(f"Mensagem de {telefone}: '{texto}'")

    # Busca paciente na planilha
    try:
        sheet = get_sheet()
        row_index, nome = buscar_paciente_por_telefone(sheet, telefone)
    except Exception as e:
        logger.error(f"Erro ao acessar planilha: {e}")
        row_index, nome = None, None

    # ── Paciente encontrado na agenda ──────────────────────────
    if row_index:
        if texto in PALAVRAS_CONFIRMAR:
            novo_status = STATUS_CONFIRMADO
            resposta = f"Perfeito, {nome}! Sua consulta está confirmada. Até lá! 😊"
            try:
                sheet.update_cell(row_index, COL_STATUS + 1, novo_status)
                logger.info(f"Paciente {nome} (linha {row_index}): status → {novo_status}")
            except Exception as e:
                logger.error(f"Erro ao atualizar planilha: {e}")
            enviar_resposta(telefone, resposta)
            return {"status": "ok", "novo_status": novo_status}

        elif texto in PALAVRAS_CANCELAR:
            novo_status = STATUS_CANCELADO
            resposta = f"Entendido, {nome}. Sua consulta foi cancelada. Entre em contato para remarcar."
            try:
                sheet.update_cell(row_index, COL_STATUS + 1, novo_status)
                logger.info(f"Paciente {nome} (linha {row_index}): status → {novo_status}")
            except Exception as e:
                logger.error(f"Erro ao atualizar planilha: {e}")
            enviar_resposta(telefone, resposta)
            return {"status": "ok", "novo_status": novo_status}

        else:
            # Texto livre de paciente da agenda → Gemini com contexto da consulta
            try:
                rows = sheet.get_all_values()
                linha_paciente = rows[row_index - 1] if len(rows) >= row_index else []
                data_consulta = linha_paciente[2] if len(linha_paciente) > 2 else "não informada"
                hora_consulta = linha_paciente[3] if len(linha_paciente) > 3 else "não informada"
                status_atual  = linha_paciente[4] if len(linha_paciente) > 4 else "PENDENTE"
            except Exception:
                data_consulta, hora_consulta, status_atual = "não informada", "não informada", "PENDENTE"

            contexto = (
                f"O cliente se chama {nome} e possui consulta agendada para {data_consulta} às {hora_consulta}. "
                f"Status atual: {status_atual}. "
                "Para confirmar, o cliente deve responder SIM. Para cancelar, deve responder NÃO."
            )
            resposta = ask_gemini(telefone, texto, context=contexto)
            enviar_resposta(telefone, resposta)
            return {"status": "gemini_agenda", "text": texto}

    # ── Contato fora da agenda → Gemini como atendente geral ──
    logger.info(f"Telefone {telefone} não está na planilha — encaminhando ao Gemini.")
    resposta = ask_gemini(telefone, texto)
    enviar_resposta(telefone, resposta)
    return {"status": "gemini_geral", "text": texto}
