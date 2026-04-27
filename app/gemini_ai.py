"""
Módulo de integração com a API do Gemini para atendimento inteligente via WhatsApp.

Fluxo:
  1. Recebe a mensagem do cliente e o telefone
  2. Recupera o histórico de conversa do Redis (TTL 24h)
  3. Envia ao Gemini com system prompt da clínica
  4. Salva a resposta no histórico e retorna o texto
"""
import os
import json
import logging
import redis as redis_lib
from google import genai
from google.genai import types
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# ── Configurações ──────────────────────────────────────────────
GEMINI_API_KEY   = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL     = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
REDIS_URL        = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/1")
CLINIC_NAME      = os.getenv("CLINIC_NAME", "ISG")
CLINIC_PHONE     = os.getenv("CLINIC_PHONE", "")

TTL_CONVERSATION = int(os.getenv("GEMINI_CONV_TTL", str(24 * 3600)))
MAX_HISTORY      = int(os.getenv("GEMINI_MAX_HISTORY", "20"))

SYSTEM_PROMPT = f"""Você é um assistente virtual da clínica {CLINIC_NAME} no WhatsApp.
Seu papel é atender clientes de forma simpática, clara e profissional.

Diretrizes:
- Responda SEMPRE em português brasileiro, de modo conciso (máximo 3 parágrafos).
- Seja cordial, use o nome do cliente quando souber.
- Você pode ajudar com: dúvidas sobre consultas, horários, procedimentos, localização e informações gerais da clínica.
- Caso o cliente queira confirmar ou cancelar uma consulta, instrua-o a responder apenas *SIM* (confirmar) ou *NÃO* (cancelar).
- Jamais invente informações que não foram fornecidas a você. Se não souber, diga que irá verificar e peça para o cliente aguardar ou ligar para a recepção.
- Não discuta assuntos fora do contexto da clínica.
{"- Telefone da recepção para casos que exigem atendimento humano: " + CLINIC_PHONE if CLINIC_PHONE else ""}
"""


# ── Redis helpers ──────────────────────────────────────────────
def _get_redis() -> redis_lib.Redis:
    return redis_lib.from_url(REDIS_URL, decode_responses=True)


def _get_history(phone: str) -> list[dict]:
    """Recupera histórico de conversa do Redis para o número dado."""
    try:
        r = _get_redis()
        raw = r.get(f"gemini_conv:{phone}")
        if raw:
            return json.loads(raw)
    except Exception as e:
        logger.warning(f"[Gemini] Falha ao ler histórico de {phone}: {e}")
    return []


def _save_history(phone: str, history: list[dict]) -> None:
    """Persiste histórico de conversa no Redis com TTL configurável."""
    try:
        if len(history) > MAX_HISTORY:
            history = history[-MAX_HISTORY:]
        r = _get_redis()
        r.setex(f"gemini_conv:{phone}", TTL_CONVERSATION, json.dumps(history))
    except Exception as e:
        logger.warning(f"[Gemini] Falha ao salvar histórico de {phone}: {e}")


def _to_contents(history: list[dict]) -> list[types.Content]:
    """Converte histórico salvo em Redis para objetos Content do SDK."""
    contents = []
    for entry in history:
        role = entry.get("role", "user")
        text = entry.get("parts", [""])[0]
        contents.append(
            types.Content(role=role, parts=[types.Part(text=text)])
        )
    return contents


def clear_history(phone: str) -> None:
    """Apaga o histórico de conversa de um número."""
    try:
        r = _get_redis()
        r.delete(f"gemini_conv:{phone}")
        logger.info(f"[Gemini] Histórico apagado para {phone}")
    except Exception as e:
        logger.warning(f"[Gemini] Falha ao apagar histórico de {phone}: {e}")


# ── Função principal ───────────────────────────────────────────
def ask_gemini(phone: str, message: str, context: str | None = None) -> str:
    """
    Envia uma mensagem ao Gemini e retorna a resposta em texto.

    Args:
        phone:   Número do cliente (chave do histórico no Redis).
        message: Texto enviado pelo cliente.
        context: Contexto extra opcional (ex: dados da consulta do paciente).

    Returns:
        Texto da resposta gerada pelo Gemini.
    """
    if not GEMINI_API_KEY:
        logger.error("[Gemini] GEMINI_API_KEY não configurada.")
        return "Desculpe, o assistente virtual está temporariamente indisponível."

    history = _get_history(phone)

    user_message = message
    if context:
        user_message = f"[Contexto do sistema: {context}]\n\nCliente: {message}"

    try:
        client = genai.Client(api_key=GEMINI_API_KEY)

        chat = client.chats.create(
            model=GEMINI_MODEL,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
            ),
            history=_to_contents(history),
        )

        response = chat.send_message(user_message)
        reply = response.text.strip()

    except Exception as e:
        logger.error(f"[Gemini] Erro ao chamar API para {phone}: {e}")
        return "Desculpe, ocorreu um erro ao processar sua mensagem. Tente novamente em instantes."

    # Atualiza histórico
    history.append({"role": "user",  "parts": [user_message]})
    history.append({"role": "model", "parts": [reply]})
    _save_history(phone, history)

    logger.info(f"[Gemini] Resposta para {phone}: {reply[:80]}...")
    return reply
