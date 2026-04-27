"""
Configuração do Celery Beat (agendador de tasks).
O intervalo é definido via variável CELERY_BEAT_SCHEDULE no .env,
no formato cron padrão: "minuto hora dia_mes mes dia_semana".

Exemplos:
  "0 * * * *"   → a cada hora (no minuto 0)
  "0 8 * * *"   → todo dia às 8h
  "*/30 * * * *" → a cada 30 minutos
"""
import os
from celery.schedules import crontab
from dotenv import load_dotenv

load_dotenv()

CELERY_BEAT_SCHEDULE_CRON = os.getenv("CELERY_BEAT_SCHEDULE", "0 * * * *")


def parse_cron(cron_str: str) -> crontab:
    """Converte string no formato cron para objeto crontab do Celery."""
    parts = cron_str.strip().split()
    if len(parts) != 5:
        raise ValueError(
            f"Formato de cron inválido: '{cron_str}'. "
            "Esperado: 'minuto hora dia_mes mes dia_semana'"
        )
    return crontab(
        minute=parts[0],
        hour=parts[1],
        day_of_month=parts[2],
        month_of_year=parts[3],
        day_of_week=parts[4],
    )


BEAT_SCHEDULE = {
    "verificar-agenda-periodicamente": {
        "task": "verificar_agenda",
        "schedule": parse_cron(CELERY_BEAT_SCHEDULE_CRON),
    },
}
