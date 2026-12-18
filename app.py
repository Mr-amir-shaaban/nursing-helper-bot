#!/usr/bin/env python3
# Webhook version for free hosting (Render). Index JSON is stored in a pinned
# message in a private Telegram channel so it survives restarts/spin-downs.
import json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import requests

TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0") or 0)
INDEX_CHAT_ID = os.environ.get("INDEX_CHAT_ID", "")
PORT = int(os.environ.get("PORT", "10000"))
API = f"https://api.telegram.org/bot{TOKEN}"

SUBJECTS = [
    ("fund_practical", "أساسيات عملي"), ("fund_theory", "أساسيات نظري"),
    ("ethics", "أخلاقيات"), ("english", "إنجليزي"),
    ("health_ed", "تثقيف صحي"), ("communication", "مهارات تواصل"),
    ("nutrition", "تغذية"), ("pharma", "فارما"),
]
SUBJECT_NAME = dict(SUBJECTS)
db = {"files": [], "next_id": 1}
index_message_id = None
lock = threading.Lock()
pending = {}

def call(method, **params):
    try:
        return requests.post(f"{API}/{method}", json=params, timeout=30).json()
    except Exception as e:
        print("api error", method, type(e).__name__, flush=True)
        return {}

def load_index():
    global db, index_message_id
    if not INDEX_CHAT_ID:
        return
    r = call("getChat", chat_id=INDEX_CHAT_ID)
    pinned = r.get("result", {}).get("pinned_message") or {}
    if pinned.get("text"):
        try:
            db = json.loads(pinned["text"])
            index_message_id = pinned["message_id"]
            print("index loaded", len(db["files"]), "files", flush=True)
        except Exception:
            print("index parse failed", flush=True)

def save_index():
    global index_message_id
    if not INDEX_CHAT_ID:
        return
    text = json.dumps(db, ensure_ascii=False)
    if index_message_id:
        call("editMessageText", chat_id=INDEX_CHAT_ID,
             message_id=index_message_id, text=text)
    else:
        r = call("sendMessage", chat_id=INDEX_CHAT_ID, text=text)
        index_message_id = r.get("result", {}).get("message_id")
        if index_message_id:
            call("pinChatMessage", chat_id=INDEX_CHAT_ID,
                 message_id=index_message_id, disable_notification=True)

def keyboard(rows):
    return {"inline_keyboard": rows}

def subjects_keyboard(prefix):
    rows = []
    for i in range(0, len(SUBJECTS), 2):
        rows.append([{"text": n, "callback_data": f"{prefix}:{c}"}
                     for c, n in SUBJECTS[i:i+2]])
    return keyboard(rows)

def send(chat_id, text, kb=None):
    p = {"chat_id": chat_id, "text": text}
    if kb: p["reply_markup"] = kb
    return call("sendMessage", **p)

SEND_METHOD = {"document": "sendDocument", "video": "sendVideo",
               "audio": "sendAudio", "voice": "sendVoice", "photo": "sendPhoto"}

def handle_start(chat_id, user):
    send(chat_id, f"أهلاً {user.get('first_name','')} 👋\nدي مكتبة مواد التمريض. اختار المادة:",
         subjects_keyboard("browse"))

def extract_file(msg):
    if "document" in msg:
        d = msg["document"]
        return "document", d["file_id"], d.get("file_name") or "ملف"
    if "video" in msg:
        return "video", msg["video"]["file_id"], msg.get("caption") or "فيديو"
    if "audio" in msg:
        a = msg["audio"]
        return "audio", a["file_id"], a.get("title") or a.get("file_name") or "صوتية"
    if "voice" in msg:
        return "voice", msg["voice"]["file_id"], msg.get("caption") or "رسالة صوتية"
    if "photo" in msg:
        return "photo", msg["photo"][-1]["file_id"], msg.get("caption") or "صورة"
    return None

def handle_message(msg):
    chat_id = msg["chat"]["id"]; user = msg.get("from", {})
    text = (msg.get("text") or "").strip()
    if text.startswith("/start") or text.startswith("/menu"):
        handle_start(chat_id, user); return
    if text.startswith("/myid"):
        send(chat_id, f"الآي دي بتاعك: {user.get('id')}"); return
    if text.startswith("/stats"):
        lines = [f"{n}: {sum(1 for f in db['files'] if f['subject']==c)}"
                 for c, n in SUBJECTS]
        send(chat_id, "عدد الملفات:\n" + "\n".join(lines)); return
    f = extract_file(msg)
    if f:
        if ADMIN_ID and user.get("id") != ADMIN_ID:
            send(chat_id, "الرفع للأدمن بس. اختار مادة وحمّل 👇",
                 subjects_keyboard("browse")); return
        pending[chat_id] = {"type": f[0], "file_id": f[1], "name": f[2][:60]}
        send(chat_id, f"وصل: {f[2][:60]}\nدي تبع أنهي مادة؟",
             subjects_keyboard("upload")); return
    handle_start(chat_id, user)

def handle_callback(cb):
    chat_id = cb["message"]["chat"]["id"]; data = cb.get("data", "")
    call("answerCallbackQuery", callback_query_id=cb["id"])
    if data == "home":
        handle_start(chat_id, cb.get("from", {}))
    elif data.startswith("browse:"):
        code = data.split(":", 1)[1]
        files = [f for f in db["files"] if f["subject"] == code]
        if not files:
            send(chat_id, f"لسه مفيش ملفات في {SUBJECT_NAME[code]}.",
                 subjects_keyboard("browse")); return
        rows = [[{"text": f"📄 {f['name']}", "callback_data": f"get:{f['id']}"}]
                for f in files]
        rows.append([{"text": "⬅️ رجوع للمواد", "callback_data": "home"}])
        send(chat_id, f"ملفات {SUBJECT_NAME[code]} ({len(files)}):", keyboard(rows))
    elif data.startswith("get:"):
        fid = int(data.split(":", 1)[1])
        item = next((f for f in db["files"] if f["id"] == fid), None)
        if item:
            call(SEND_METHOD[item["type"]], chat_id=chat_id,
                 **{item["type"]: item["file_id"],
                    "caption": f"{SUBJECT_NAME[item['subject']]} — {item['name']}"})
    elif data.startswith("upload:"):
        code = data.split(":", 1)[1]
        item = pending.pop(chat_id, None)
        if not item:
            send(chat_id, "مفيش ملف مستني. ابعت الملف تاني."); return
        with lock:
            item.update({"id": db["next_id"], "subject": code})
            db["next_id"] += 1
            db["files"].append(item)
            save_index()
        send(chat_id, f"✅ اتحفظ في {SUBJECT_NAME[code]}: {item['name']}",
             subjects_keyboard("browse"))

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(b"ok")
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.send_response(200); self.end_headers()
        try:
            u = json.loads(body)
            if "message" in u: handle_message(u["message"])
            elif "callback_query" in u: handle_callback(u["callback_query"])
        except Exception as e:
            print("handle error", type(e).__name__, flush=True)
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    load_index()
    print("listening on", PORT, flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
