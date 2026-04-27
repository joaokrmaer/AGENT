"""
Entrypoint do agente de lembretes.
Configura o Celery com as tasks e o schedule do beat.

Para rodar (via Docker):
  celery -A main worker --loglevel=info &
  celery -A main beat --loglevel=info
"""
import logging
import os
from dotenv import load_dotenv

load_dotenv()

from tasks import app
from scheduler import BEAT_SCHEDULE

# Configura logging estruturado
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

# Aplica o schedule do Celery Beat
app.conf.beat_schedule = BEAT_SCHEDULE
app.conf.timezone = os.getenv("TIMEZONE", "America/Sao_Paulo")
app.conf.beat_schedule_filename = "/app/celerybeat-schedule"

if __name__ == "__main__":
    app.start()
