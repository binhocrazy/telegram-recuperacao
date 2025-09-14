# main.py
# Telegram recuperação automática (áudio) para quem sai do grupo
import os, sqlite3, time
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, Request
import httpx

BOT_TOKEN = os.getenv("BOT_TOKEN")                   # obrigatorio (crie no BotFather)
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "")       # opcional: recebe logs/erros
GROUP_ID = os.getenv("GROUP_ID", "")                 # opcional: restringe eventos a um grupo específico (ex: -1001234567890)

API = f"https://api.telegram.org/bot{BOT_TOKEN}"

DB = Path("recuperacao.db")
AUDIO_DIR = Path("audio")  # recA.ogg / recB.ogg

# janela de follow-up (segundos) — 24 horas por padrão
FOLLOWUP_DELAY = int(os.getenv("FOLLOWUP_DELAY", str(24*60*60)))

app = FastAPI()


def open_db():
    conn = sqlite3.connect(DB)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS leads (
      user_id INTEGER PRIMARY KEY,
      username TEXT,
      first_name TEXT,
      private_chat_id INTEGER,
      opt_in INTEGER DEFAULT 0,
      created_at INTEGER,
      updated_at INTEGER
    )""")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS followups (
      user_id INTEGER,
      due_at INTEGER,
      sent INTEGER DEFAULT 0,
      PRIMARY KEY (user_id)
    )""")
    return conn


async def tg(method: str, payload=None, files=None):
    async with httpx.AsyncClient(timeout=30) as client:
        if files:
            r = await client.post(f"{API}/{method}", data=payload, files=files)
        else:
            r = await client.post(f"{API}/{method}", json=payload or {})
        return r.json()


async def notify_admin(text: str):
    if not ADMIN_CHAT_ID:
        return
    try:
        await tg("sendMessage", {"chat_id": ADMIN_CHAT_ID, "text": text})
    except Exception:
        pass


async def send_voice(chat_id: int, file_path: Path, caption: str = ""):
    if not file_path.exists():
        # fallback para texto se o áudio não existir
        return await tg("sendMessage", {"chat_id": chat_id, "text": caption or "Oi! 💬"})
    files = {"voice": (file_path.name, file_path.open("rb"), "audio/ogg")}
    payload = {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"}
    return await tg("sendVoice", payload, files)


def upsert_lead(user_id: int, username: Optional[str], first_name: Optional[str],
                private_chat_id: Optional[int] = None, opt_in: Optional[bool] = None):
    conn = open_db()
    cur = conn.cursor()
    now = int(time.time())
    cur.execute("SELECT user_id FROM leads WHERE user_id=?", (user_id,))
    exists = cur.fetchone()
    if exists:
        if private_chat_id is not None:
            cur.execute("UPDATE leads SET private_chat_id=?, updated_at=? WHERE user_id=?",
                        (private_chat_id, now, user_id))
        if opt_in is not None:
            cur.execute("UPDATE leads SET opt_in=?, updated_at=? WHERE user_id=?",
                        (1 if opt_in else 0, now, user_id))
        if (username is not None) or (first_name is not None):
            cur.execute("UPDATE leads SET username=?, first_name=?, updated_at=? WHERE user_id=?",
                        (username, first_name, now, user_id))
    else:
        cur.execute("""INSERT INTO leads(user_id, username, first_name, private_chat_id, opt_in, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, username, first_name, private_chat_id or None, 1 if opt_in else 0, now, now))
    conn.commit()
    conn.close()


def get_lead(user_id: int):
    conn = open_db()
    cur = conn.cursor()
    cur.execute("SELECT user_id, username, first_name, private_chat_id, opt_in FROM leads WHERE user_id=?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return row


def set_opt_in(user_id: int, value: bool):
    conn = open_db()
    cur = conn.cursor()
    cur.execute("UPDATE leads SET opt_in=?, updated_at=? WHERE user_id=?", (1 if value else 0, int(time.time()), user_id))
    conn.commit(); conn.close()


def queue_followup(user_id: int):
    due = int(time.time()) + FOLLOWUP_DELAY
    conn = open_db()
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO followups(user_id, due_at, sent) VALUES (?, ?, COALESCE((SELECT sent FROM followups WHERE user_id=?), 0))",
                (user_id, due, user_id))
    conn.commit(); conn.close()


@app.get("/")
def health():
    return {"ok": True, "service": "telegram-recuperacao"}


@app.post("/webhook/{token}")
async def webhook(token: str, req: Request):
    if token != BOT_TOKEN:
        return {"ok": False, "err": "token mismatch"}

    update = await req.json()

    # 1) captura opt-in no privado + comandos
    if "message" in update:
        msg = update["message"]
        chat = msg.get("chat", {})
        user = msg.get("from", {})
        text = (msg.get("text") or "").strip()

        if chat.get("type") == "private":
            # garante cadastro/opt-in quando a pessoa fala no privado
            upsert_lead(
                user_id=user["id"],
                username=user.get("username"),
                first_name=user.get("first_name"),
                private_chat_id=chat["id"],
                opt_in=True
            )

            if text.lower().startswith("/stop"):
                set_opt_in(user["id"], False)
                return await tg("sendMessage", {"chat_id": chat["id"], "text": "Você foi removido das notificações. Para voltar, envie /start ou /menu."})

            if text.lower().startswith("/menu"):
                return await tg("sendMessage", {"chat_id": chat["id"], "text": "Notificações ativas ✅\nVocê continuará recebendo avisos e oportunidades. Para parar, envie /stop."})

            # padrão: resposta de boas-vindas
            await tg("sendMessage", {
                "chat_id": chat["id"],
                "text": "Ativado ✅\nPosso te avisar por aqui quando tiver novidades e oportunidades. Para sair, envie /stop."
            })

    # 2) evento de entrada/saída do grupo
    cm = update.get("chat_member") or update.get("my_chat_member")
    if cm:
        chat = cm.get("chat", {})
        if GROUP_ID and str(chat.get("id")) != str(GROUP_ID):
            # ignorar outros grupos
            return {"ok": True}

        old = cm.get("old_chat_member", {})
        new = cm.get("new_chat_member", {})
        target = (new.get("user") or old.get("user") or {})

        status_old = old.get("status")
        status_new = new.get("status")
        left_now = (status_old in ["member", "restricted"]) and (status_new in ["left", "kicked"])
        if left_now and target:
            uid = target["id"]
            lead = get_lead(uid)
            # só dispara se a pessoa deu opt-in e temos o chat privado
            if lead and lead[3] and lead[4] == 1:
                first_name = target.get("first_name") or (lead[2] or "")
                audio = (AUDIO_DIR / "recA.ogg") if (uid % 2 == 0) else (AUDIO_DIR / "recB.ogg")
                caption = f"Oi {first_name}! Vi que você saiu do grupo.\nPosso te mandar um resumo + cupom? Responda: QUERO"
                try:
                    await send_voice(lead[3], audio, caption)
                    queue_followup(uid)  # agenda follow-up em 24h
                except Exception as e:
                    await notify_admin(f"Falha ao enviar áudio para {uid}: {e}")
                    await tg("sendMessage", {"chat_id": lead[3], "text": f"Oi {first_name}! Posso te enviar um resumo por texto?"})

    return {"ok": True}


@app.get("/cron")
async def cron():
    """Roda follow-ups pendentes. Agende via serviço de CRON externo (cron-job.org, UptimeRobot etc)."""
    now = int(time.time())
    conn = open_db(); cur = conn.cursor()
    cur.execute("SELECT f.user_id, l.private_chat_id, l.first_name FROM followups f JOIN leads l ON l.user_id=f.user_id WHERE f.sent=0 AND f.due_at<=?", (now,))
    rows = cur.fetchall()
    sent_count = 0
    for uid, chat_id, first_name in rows:
        try:
            await tg("sendMessage", {
                "chat_id": chat_id,
                "text": f"Oi {first_name or ''}! Passando só pra te entregar o resumo do dia + 1 cupom de retorno. Quer receber?"
            })
            cur.execute("UPDATE followups SET sent=1 WHERE user_id=?", (uid,))
            sent_count += 1
        except Exception as e:
            await notify_admin(f"Erro followup {uid}: {e}")
    conn.commit(); conn.close()
    return {"ok": True, "sent": sent_count}
