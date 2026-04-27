"""
Tasks Celery do agente de lembretes.

Tasks disponíveis:
  - verificar_agenda: lê a planilha e enfileira envios para pacientes elegíveis
  - enviar_mensagem: envia mensagem via Evolution API com retry automático
"""
import os
import logging
from datetime import datetime, timedelta
from celery import Celery
from dotenv import load_dotenv

load_dotenv()

from sheets import (
    read_agenda,
    update_status,
    STATUS_PENDENTE,
    STATUS_ENVIADO,
    STATUS_ERRO_NUMERO,
    STATUS_ERRO_ENVIO,
)

# Status que bloqueiam o envio (já responderam ou número inválido)
STATUS_BLOQUEADOS = {"CONFIRMADO", "CANCELADO", STATUS_ERRO_NUMERO}
from whatsapp import normalize_phone, send_whatsapp_message

CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/1")
HOURS_BEFORE = int(os.getenv("HOURS_BEFORE", "24"))

logger = logging.getLogger(__name__)

# Inicializa o app Celery
app = Celery("agent", broker=CELERY_BROKER_URL, backend=CELERY_BROKER_URL)

# Template da mensagem enviada ao paciente
MESSAGE_TEMPLATE = (
    "Olá, {nome}! 👋\n\n"
    "Lembramos que você tem uma consulta marcada para *{data}* às *{hora}*.\n\n"
    "Por favor, confirme sua presença respondendo:\n"
    "✅ *SIM* — para confirmar\n"
    "❌ *NÃO* — para cancelar"
)


@app.task(name="verificar_agenda")
def verificar_agenda():
    """
    Task principal: lê a agenda e enfileira envios para pacientes elegíveis.

    Critérios de elegibilidade:
      - Status NÃO é CONFIRMADO, CANCELADO ou ERRO_NUMERO
      - Consulta dentro das próximas HOURS_BEFORE horas
      - Número de telefone válido
    """
    logger.info(f"Iniciando verificação da agenda (janela: {HOURS_BEFORE}h)...")

    try:
        pacientes = read_agenda()
    except Exception as e:
        logger.error(f"Falha ao ler planilha: {e}")
        return

    agora = datetime.now()
    limite = agora + timedelta(hours=HOURS_BEFORE)
    enfileirados = 0

    for paciente in pacientes:
        # Pula pacientes que já confirmaram, cancelaram ou têm número inválido
        if paciente["status"] in STATUS_BLOQUEADOS:
            continue

        # Tenta parsear data e hora da consulta (aceita HH:MM ou HH:MM:SS)
        consulta_dt = None
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
            try:
                consulta_dt = datetime.strptime(
                    f"{paciente['data']} {paciente['hora']}", fmt
                )
                break
            except ValueError:
                continue
        if consulta_dt is None:
            logger.warning(
                f"Formato inválido de data/hora na linha {paciente['row_index']}: "
                f"'{paciente['data']}' '{paciente['hora']}'"
            )
            continue

        # Verifica se a consulta está dentro da janela de envio
        if not (agora <= consulta_dt <= limite):
            continue

        # Valida e normaliza o número de telefone
        telefone_normalizado = normalize_phone(paciente["telefone"])
        if not telefone_normalizado:
            update_status(paciente["row_index"], STATUS_ERRO_NUMERO)
            logger.warning(
                f"Número inválido para {paciente['nome']} "
                f"(linha {paciente['row_index']}): '{paciente['telefone']}'"
            )
            continue

        # Enfileira a task de envio
        enviar_mensagem.delay(
            row_index=paciente["row_index"],
            nome=paciente["nome"],
            telefone=telefone_normalizado,
            data=paciente["data"],
            hora=paciente["hora"],
        )
        enfileirados += 1
        logger.info(f"Enfileirado envio para {paciente['nome']} (linha {paciente['row_index']})")

    logger.info(f"Verificação concluída. {enfileirados} mensagem(ns) enfileirada(s).")


@app.task(
    name="enviar_mensagem",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
)
def enviar_mensagem(
    self,
    row_index: int,
    nome: str,
    telefone: str,
    data: str,
    hora: str,
):
    """
    Task de envio: envia mensagem via Evolution API com retry automático.

    Retry:
      - Tentativa 1 falha → aguarda 60s
      - Tentativa 2 falha → aguarda 120s
      - Tentativa 3 falha → aguarda 180s
      - Após 3 falhas → marca ERRO_ENVIO na planilha
    """
    logger.info(f"Enviando mensagem para {nome} ({telefone})...")

    mensagem = MESSAGE_TEMPLATE.format(nome=nome, data=data, hora=hora)
    resultado = send_whatsapp_message(telefone, mensagem)

    if resultado["success"]:
        update_status(row_index, STATUS_ENVIADO)
        logger.info(f"Mensagem enviada e status atualizado para {nome}")
        return

    # Erro permanente (ex: número não registrado no WhatsApp)
    if not resultado.get("retryable", False):
        logger.error(
            f"Erro permanente para {nome} ({telefone}): {resultado['error']}"
        )
        update_status(row_index, STATUS_ERRO_ENVIO)
        return

    # Erro retryable — coloca de volta na fila com backoff linear
    try:
        countdown = 60 * (self.request.retries + 1)  # 60s, 120s, 180s
        logger.warning(
            f"Falha retryable para {nome}. "
            f"Tentativa {self.request.retries + 1}/3. "
            f"Próxima tentativa em {countdown}s."
        )
        raise self.retry(countdown=countdown)
    except self.MaxRetriesExceededError:
        logger.error(f"Máximo de tentativas atingido para {nome} ({telefone})")
        update_status(row_index, STATUS_ERRO_ENVIO)
