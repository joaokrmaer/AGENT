"""
Integração com a Evolution API para envio de mensagens WhatsApp.
Inclui validação e normalização de números de telefone brasileiros.
"""
import re
import os
import logging
import httpx
from dotenv import load_dotenv

load_dotenv()

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://evolution:8080")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_INSTANCE = os.getenv("EVOLUTION_INSTANCE", "ISg")

logger = logging.getLogger(__name__)


def normalize_phone(phone: str) -> str | None:
    """
    Normaliza número de telefone para o formato internacional brasileiro.
    Exemplos de entrada aceitos:
      - "42991112233"       → "5542991112233"
      - "5542991112233"     → "5542991112233"
      - "(42) 99111-2233"  → "5542991112233"

    Retorna None se o número for inválido.
    """
    # Remove tudo que não é dígito
    digits = re.sub(r"\D", "", str(phone))

    # Adiciona DDI 55 se necessário
    if len(digits) in (10, 11):
        digits = "55" + digits
    elif len(digits) == 13 and digits.startswith("55"):
        pass  # já está no formato correto
    else:
        logger.warning(f"Número inválido (quantidade de dígitos inesperada): '{phone}' → '{digits}'")
        return None

    # Verifica se o DDD é válido (11 a 99)
    ddd = int(digits[2:4])
    if not (11 <= ddd <= 99):
        logger.warning(f"DDD inválido: {digits[2:4]} para número '{phone}'")
        return None

    # Número final deve ter exatamente 13 dígitos: 55 + DDD(2) + número(9)
    if len(digits) != 13:
        logger.warning(f"Número com tamanho inesperado após normalização: '{digits}'")
        return None

    return digits


def send_whatsapp_message(phone: str, message: str) -> dict:
    """
    Envia mensagem de texto via Evolution API.

    Retorna:
      {"success": True} em caso de sucesso
      {"success": False, "error": str, "retryable": bool} em caso de falha
    """
    url = f"{EVOLUTION_API_URL}/message/sendText/{EVOLUTION_INSTANCE}"
    headers = {
        "apikey": EVOLUTION_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {"number": phone, "text": message}

    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            logger.info(f"Mensagem enviada com sucesso para {phone}")
            return {"success": True}

    except httpx.TimeoutException:
        logger.error(f"Timeout ao enviar mensagem para {phone}")
        return {"success": False, "error": "timeout", "retryable": True}

    except httpx.ConnectError:
        logger.error(f"Evolution API inacessível ao tentar enviar para {phone}")
        return {"success": False, "error": "connection_refused", "retryable": True}

    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        logger.error(f"Erro HTTP {status_code} ao enviar para {phone}: {e.response.text}")
        # Erros 4xx geralmente indicam número inexistente — não adianta retentar
        retryable = status_code >= 500
        return {"success": False, "error": str(status_code), "retryable": retryable}

    except Exception as e:
        logger.error(f"Erro inesperado ao enviar para {phone}: {e}")
        return {"success": False, "error": str(e), "retryable": True}
