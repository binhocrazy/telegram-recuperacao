# Telegram Recuperação (Áudio) para leads que saem do grupo

Fluxo:
- Usuário entra no privado (/start ou link com start) => salva opt-in.
- Se o usuário sair do grupo => envia **áudio** no privado imediatamente.
- Após 24h => follow-up via endpoint `/cron` (agende num serviço externo).

## Estrutura
```
telegram-recuperacao/
├─ main.py
├─ requirements.txt
├─ Procfile
├─ .env.example
├─ audio/
│  ├─ recA.ogg
│  └─ recB.ogg
```
Coloque seus áudios `.ogg` (Opus) na pasta `audio/` com esses nomes.

## Executar local
```
pip install -r requirements.txt
uvicorn main:app --reload
```
Depois configure o webhook do bot para apontar para seu túnel/URL pública.

## Webhook Telegram
```
curl -X POST "https://api.telegram.org/bot$BOT_TOKEN/setWebhook"   -H "Content-Type: application/json"   -d "{"url":"https://SEU_DOMINIO/webhook/$BOT_TOKEN","allowed_updates":["message","chat_member","my_chat_member"]}"
```

## Railway
- Deploy do repositório (GitHub).
- Adicione as Variables: `BOT_TOKEN`, `ADMIN_CHAT_ID` (opcional), `GROUP_ID` (opcional), `FOLLOWUP_DELAY` (opcional).
- Após deploy, rode o `setWebhook` com a URL pública.

## CRON
Agende chamadas periódicas a:
```
GET https://SEU_DOMINIO/cron
```
