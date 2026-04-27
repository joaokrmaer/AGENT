# Handoff: Agente de Lembretes WhatsApp + Webhook de Confirmação
**Data:** 25/04/2026  
**Status:** FUNCIONANDO ✅

---

## Objetivo
Sistema completo de lembretes automáticos para consultas médicas:
o agente lê o Google Sheets, envia mensagens via WhatsApp (Evolution API),
e um webhook no FastAPI recebe as respostas dos pacientes e atualiza o status
na planilha automaticamente.

---

## Contexto essencial

### Stack técnica
- **Docker Compose** com 6 serviços: `api`, `db`, `agent`, `redis`, `evolution`, `pgadmin`
- **FastAPI** (porta 8000) — webhook de recebimento de mensagens
- **Celery + Redis** — agendamento do agente (verificar agenda a cada hora)
- **Evolution API** (porta 8080, imagem `atendai/evolution-api:latest`) — envio/recebimento WhatsApp
- **Google Sheets API** — fonte de dados da agenda (OAuth2 com token salvo)
- **Python 3.12**

### Diretório do projeto
```
C:\Users\KRAMER\Desktop\ISG\
```

### Variáveis críticas (.env)
```env
GOOGLE_SHEETS_ID=1lf4Zu00lGpTTciPNzqbRik8aoM-36stbRTMFdjtcVyk
EVOLUTION_API_URL=http://evolution:8080
EVOLUTION_API_KEY=613B2C697718-4B68-A761-1158C813FC13
AUTHENTICATION_API_KEY=613B2C697718-4B68-A761-1158C813FC13
EVOLUTION_INSTANCE=ISG
HOURS_BEFORE=24
CELERY_BROKER_URL=redis://redis:6379/1
TIMEZONE=America/Sao_Paulo
GOOGLE_CREDENTIALS_PATH=/app/credentials/token.json
GOOGLE_CLIENT_SECRETS_PATH=/app/credentials/client_secrets.json
```

### Estrutura da planilha (Google Sheets)
| A (Nome) | B (Telefone) | C (Data) | D (Hora) | E (Status) |
|----------|-------------|----------|----------|------------|
| Hector | 42984114874 | 25/04/2026 | 19:12:01 | CONFIRMADO |

**Valores de status válidos:** `PENDENTE`, `ENVIADO`, `CONFIRMADO`, `CANCELADO`, `ERRO_NUMERO`, `ERRO_ENVIO`

### Conta conectada na Evolution API
- Número: `554291126086` (Luiz/Kramer — conta pessoal)
- **IMPORTANTE:** Não colocar esse número na planilha como paciente

### Credenciais salvas
- `agent/credentials/client_secrets.json` — OAuth2 client secrets do Google
- `agent/credentials/token.json` — token OAuth2 gerado (válido, não recriar)

---

## O que foi feito ✅

1. **Docker Compose completo** — todos os 6 serviços configurados
2. **Evolution API** — migrada de `homolog` para `latest`, instância ISG recriada
3. **WhatsApp conectado** — instância ISG pareada, webhook configurado
4. **Agente Celery** — lê planilha, filtra consultas nas próximas 24h, envia mensagem
5. **Webhook FastAPI** — recebe respostas, busca paciente na planilha, atualiza status
6. **Normalização de telefone** — compara pelos últimos 8 dígitos (ignora DDI 55 e nono dígito)
7. **Mapeamento LID→phone via Redis** — para contas WhatsApp novas que usam @lid
8. **Fluxo completo testado e funcionando** — Hector recebeu SIM, planilha atualizou para CONFIRMADO

---

## Arquitetura do webhook (`app/webhook.py`)

### Fluxo LID mapping
Contas WhatsApp novas usam `@lid` em vez de `@s.whatsapp.net`:

1. `messages.update` DELIVERY_ACK com `@s.whatsapp.net` → salva `lid_msg:{msg_id} = phone` no Redis (TTL 7 dias)
2. `messages.update` READ com `@lid` → correlaciona pelo `msg_id`, salva `lid_phone:{lid} = phone` (TTL 30 dias)
3. `messages.upsert` com `@lid` → busca `lid_phone:{lid}` no Redis → processa normalmente

### Normalização de telefone
Compara apenas os últimos 8 dígitos — funciona independente do formato:
- `42984114874`, `554284114874`, `5542984114874` → todos resultam em `84114874`

---

## Comandos úteis

```bash
# Subir tudo
docker compose up -d

# Disparar verificação manualmente
docker exec isg-agent-1 celery -A main call verificar_agenda

# Resetar status para PENDENTE e atualizar data (para testes)
docker exec isg-agent-1 python -c "
from sheets import get_client
import os
from dotenv import load_dotenv
from datetime import datetime, timedelta
load_dotenv()
client = get_client()
sheet = client.open_by_key(os.getenv('GOOGLE_SHEETS_ID')).sheet1
nova_data = (datetime.now() + timedelta(hours=1)).strftime('%d/%m/%Y')
nova_hora = (datetime.now() + timedelta(hours=1)).strftime('%H:%M:%S')
sheet.update_cell(2, 3, nova_data)
sheet.update_cell(2, 4, nova_hora)
sheet.update_cell(2, 5, 'PENDENTE')
"

# Ver logs do agente
docker logs isg-agent-1 -f

# Ver logs do webhook
docker logs isg-api-1 -f

# Rebuild após mudança de código
docker compose up -d --build api
docker compose up -d --build agent

# Gerar novo QR Code (se desconectar)
curl -s http://localhost:8080/instance/connect/ISG -H "apikey: 613B2C697718-4B68-A761-1158C813FC13" > qr_response.json
# Depois decodificar o base64 para PNG e escanear
```

---

## Se a Evolution API bugar (UI vazia, instância sumindo)

```bash
# 1. Parar e recriar container + volume
docker compose stop evolution
docker compose rm -f evolution
docker volume rm isg_evolution_instances
docker compose up -d evolution

# 2. Deletar instância antiga do banco
curl -X DELETE http://localhost:8080/instance/delete/ISG -H "apikey: 613B2C697718-4B68-A761-1158C813FC13"

# 3. Recriar instância e escanear QR
curl -X POST http://localhost:8080/instance/create \
  -H "apikey: 613B2C697718-4B68-A761-1158C813FC13" \
  -H "Content-Type: application/json" \
  -d '{"instanceName":"ISG","token":"613B2C697718-4B68-A761-1158C813FC13","qrcode":true,"integration":"WHATSAPP-BAILEYS"}'

# 4. Reconfigurar webhook
curl -X POST http://localhost:8080/webhook/set/ISG \
  -H "apikey: 613B2C697718-4B68-A761-1158C813FC13" \
  -H "Content-Type: application/json" \
  -d '{"webhook":{"url":"http://api:8000/webhook/whatsapp","enabled":true,"webhookByEvents":false,"webhookBase64":false,"events":["MESSAGES_UPSERT","MESSAGES_UPDATE","SEND_MESSAGE"]}}'
```

---

## Estrutura de arquivos
```
C:\Users\KRAMER\Desktop\ISG\
├── docker-compose.yml
├── .env
├── requirements.txt
├── Dockerfile
├── app/
│   ├── main.py
│   └── webhook.py       ← normalização + LID mapping + busca planilha
└── agent/
    ├── main.py
    ├── tasks.py
    ├── sheets.py
    ├── whatsapp.py
    ├── scheduler.py
    ├── setup_oauth.py
    └── credentials/
        ├── client_secrets.json
        └── token.json   ← NÃO deletar/recriar
```
