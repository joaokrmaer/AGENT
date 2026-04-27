"""
Script de configuração OAuth2 para o Google Sheets.
Execute este script UMA VEZ na sua máquina local (fora do Docker)
para gerar o token de autenticação.

Pré-requisitos:
  1. Crie um projeto no Google Cloud Console
  2. Ative a Google Sheets API e Google Drive API
  3. Crie credenciais OAuth2 do tipo "Desktop App"
  4. Baixe o arquivo JSON e salve como: agent/credentials/client_secrets.json
  5. Execute: python setup_oauth.py

O token será salvo em agent/credentials/token.json
e será montado automaticamente no container Docker.
"""
import os
from google_auth_oauthlib.flow import InstalledAppFlow
from dotenv import load_dotenv

load_dotenv()

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]

CLIENT_SECRETS = os.getenv(
    "GOOGLE_CLIENT_SECRETS_PATH",
    os.path.join(os.path.dirname(__file__), "credentials", "client_secrets.json"),
)
TOKEN_PATH = os.getenv(
    "GOOGLE_CREDENTIALS_PATH",
    os.path.join(os.path.dirname(__file__), "credentials", "token.json"),
)


def main():
    if not os.path.exists(CLIENT_SECRETS):
        print(f"[ERRO] Arquivo de credenciais não encontrado: {CLIENT_SECRETS}")
        print("Siga as instruções no topo deste arquivo para obtê-lo.")
        return

    print("Iniciando fluxo de autenticação OAuth2...")
    print("Uma janela do browser será aberta para você autorizar o acesso.")

    flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRETS, SCOPES)
    # Porta fixa 8090 para funcionar com Docker port-forwarding
    creds = flow.run_local_server(host="localhost", bind_addr="0.0.0.0", port=8090, open_browser=False)

    os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
    with open(TOKEN_PATH, "w") as token_file:
        token_file.write(creds.to_json())

    print(f"\n[OK] Token salvo em: {TOKEN_PATH}")
    print("Agora você pode subir o Docker com: docker compose up -d agent")


if __name__ == "__main__":
    main()
