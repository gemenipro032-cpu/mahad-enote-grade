import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, quote, urlparse

import requests
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ==================== LOGGING & CONFIG ====================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("MahadENoteBot")

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "0").strip() or "0")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "6920989751").strip() or "6920989751")
WEBAPP_URL = (
    os.environ.get("WEBAPP_URL", "").strip()
    or os.environ.get("RENDER_EXTERNAL_URL", "").strip()
).rstrip("/")
PORT = int(os.environ.get("PORT", "10000"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_HTML_PATH = os.path.join(BASE_DIR, "index.html")

SUBJECTS = [
    "Tarbiyo", "Somali", "Arabic", "English",
    "Mathematics", "Physics", "Chemistry", "Biology",
    "History", "Geography", "Business", "Technology",
]

CLASSES = ["Form 1", "Form 2", "Form 3", "Form 4"]

EXAMS = {
    "shahriga1": {"label": "Shahriga 1aad (20%)", "per_sub": 20, "total_max": 240, "pass": 120, "yellow_max": 160},
    "nisfi":     {"label": "Nisfi (30%)",         "per_sub": 30, "total_max": 360, "pass": 180, "yellow_max": 240},
    "shahriga2": {"label": "Shahriga 2aad (20%)", "per_sub": 20, "total_max": 240, "pass": 120, "yellow_max": 160},
    "final":     {"label": "Final Exam (30%)",    "per_sub": 30, "total_max": 360, "pass": 180, "yellow_max": 240},
}

MODES = {
    "balanced": "🧠 Faham + Jawaab",
    "notebook": "📓 Buug Ku-qor",
    "somali":   "🇸🇴 Sharaxaad Soomaali",
}

# Runtime memory states
ACTIVE_USERS = set()
USER_HISTORY = {}        # user_id -> list of {"role": "user"|"model", "text": "..."}
SAVE_CACHE = {}          # token -> {"user_id", "subject", "title", "content"}
USER_FLOW = {}           # user_id -> {"type": "addpdf"|"submit", ...}
GEMINI_MODELS_CACHE = {"models": [], "ts": 0.0}


# ==================== SUPABASE CLIENT ====================
def sb_headers(extra=None):
    headers = {
        "apikey": SUPABASE_KEY,
        "Content-Type": "application/json",
    }
    if SUPABASE_KEY and not SUPABASE_KEY.startswith("sb_"):
        headers["Authorization"] = f"Bearer {SUPABASE_KEY}"
    if extra:
        headers.update(extra)
    return headers


def sb_request(method, table, query="", payload=None, prefer=None):
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError("Supabase lama dejin (SUPABASE_URL / SUPABASE_KEY).")
    url = f"{SUPABASE_URL}/rest/v1/{table}"
    if query:
        url = f"{url}?{query}"
    extra = {"Prefer": prefer} if prefer else None
    resp = requests.request(
        method=method,
        url=url,
        headers=sb_headers(extra),
        json=payload,
        timeout=20,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Supabase error {resp.status_code}: {resp.text[:240]}")
    if not resp.text.strip():
        return []
    return resp.json()


def get_or_create_settings(user_id):
    rows = sb_request("GET", "user_settings", f"user_id=eq.{user_id}&select=*")
    if rows:
        return rows[0]
    created = sb_request(
        "POST",
        "user_settings",
        "on_conflict=user_id",
        payload={"user_id": user_id},
        prefer="resolution=merge-duplicates,return=representation",
    )
    return created[0] if created else {
        "user_id": user_id,
        "mode": "balanced",
        "theme": "dark",
        "goal_score": 600,
        "exam_name": "Imtixaanka Xiga",
        "exam_date": None,
    }


def update_user_settings(user_id, fields):
    allowed = {"mode", "theme", "goal_score", "exam_name", "exam_date"}
    payload = {"user_id": user_id}
    for k, v in fields.items():
        if k in allowed:
            payload[k] = v
    rows = sb_request(
        "POST",
        "user_settings",
        "on_conflict=user_id",
        payload=payload,
        prefer="resolution=merge-duplicates,return=representation",
    )
    return rows[0] if rows else payload


# ==================== GEMINI AI (AUTO-MODEL DISCOVERY) ====================
def discover_gemini_models():
    now = time.time()
    if GEMINI_MODELS_CACHE["models"] and (now - GEMINI_MODELS_CACHE["ts"]) < 3600:
        return GEMINI_MODELS_CACHE["models"]

    fallback = [
        "models/gemini-2.5-flash",
        "models/gemini-2.0-flash",
        "models/gemini-2.5-flash-lite",
        "models/gemini-flash-latest",
    ]
    try:
        resp = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": GEMINI_API_KEY},
            timeout=15,
        )
        if resp.status_code != 200:
            return fallback
        data = resp.json()
        valid = []
        skip_words = ("embedding", "aqa", "imagen", "veo", "tts", "audio", "robotics", "computer-use")
        for m in data.get("models", []):
            name = m.get("name", "")
            methods = m.get("supportedGenerationMethods", [])
            low = name.lower()
            if "generateContent" in methods and "gemini" in low and not any(w in low for w in skip_words):
                valid.append(name)

        priority = [
            "models/gemini-2.5-flash",
            "models/gemini-2.0-flash",
            "models/gemini-2.5-flash-lite",
            "models/gemini-2.0-flash-lite",
            "models/gemini-flash-latest",
            "models/gemini-1.5-flash",
        ]
        ordered = [m for m in priority if m in valid]
        for m in valid:
            if m not in ordered and "flash" in m.lower():
                ordered.append(m)
        for m in valid:
            if m not in ordered:
                ordered.append(m)

        if ordered:
            GEMINI_MODELS_CACHE["models"] = ordered[:6]
            GEMINI_MODELS_CACHE["ts"] = now
            return GEMINI_MODELS_CACHE["models"]
    except Exception as e:
        logger.warning("Model discovery failed: %s", e)
    return fallback


def build_system_prompt(mode):
    subjects_str = ", ".join(SUBJECTS)
    base = (
        f"You are Mahad AI E-Note & Grade, an expert high-school tutor covering 12 subjects: {subjects_str}.\n"
        "RULES:\n"
        "1. First line MUST always be: Subject: <one of the 12 subjects or Guud>\n"
        "2. If an image is provided and is too blurry, dark, or unreadable, politely ask in Somali for a clearer photo and stop.\n"
        "3. Read ALL visible questions accurately and strictly follow the exact numbering from the book/page.\n"
        "4. For Mathematics, Physics, and Chemistry calculations, show clear step-by-step work: Given -> Formula -> Steps -> Final Answer.\n"
        "5. Use clean plain Unicode math symbols (×, ÷, ², ³, √, π, →, ≤, ≥, °) instead of LaTeX ($ or \\frac). Do NOT use markdown asterisks (**).\n"
    )
    if mode == "notebook":
        base += (
            "6. MODE = NOTEBOOK (Buug Ku-qor): Give clean, concise, copy-ready answers with zero filler.\n"
            "   For Mathematics, Physics, and Chemistry, write ONLY English text and formulas (NO Somali translations).\n"
            "   For Somali, Arabic, or Tarbiyo, answer in the subject's own language.\n"
        )
    elif mode == "somali":
        base += (
            "6. MODE = SOMALI (Sharaxaad Soomaali): Explain everything clearly and simply in Somali, keeping standard scientific/math formulas intact.\n"
        )
    else:
        base += (
            "6. MODE = BALANCED (Faham + Jawaab): Give the exact clear answer in the question's language, followed by a brief, easy-to-understand explanation in Somali.\n"
        )
    return base


def call_gemini(user_id, prompt_text, image_bytes=None, mime_type="image/jpeg", mode="balanced"):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY lama dejin.")

    models = discover_gemini_models()
    history = USER_HISTORY.get(user_id, [])[-6:]
    contents = []
    for item in history:
        contents.append({"role": item["role"], "parts": [{"text": item["text"]}]})

    user_parts = []
    if image_bytes:
        user_parts.append({
            "inline_data": {
                "mime_type": mime_type,
                "data": base64.b64encode(image_bytes).decode("ascii"),
            }
        })
    user_parts.append({"text": prompt_text or "Fadlan akhri sawirkan oo ka jawaab dhammaan su'aalaha ku qoran."})
    contents.append({"role": "user", "parts": user_parts})

    body = {
        "system_instruction": {"parts": [{"text": build_system_prompt(mode)}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 2048},
    }

    last_err = "Unknown Gemini error"
    for model_name in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/{model_name}:generateContent"
        try:
            resp = requests.post(
                url,
                headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                json=body,
                timeout=45,
            )
            if resp.status_code == 200:
                data = resp.json()
                cands = data.get("candidates", [])
                if not cands:
                    last_err = "Jawaab madhan ayaa ka timid AI."
                    continue
                parts = cands[0].get("content", {}).get("parts", [])
                text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                if text:
                    hist = USER_HISTORY.setdefault(user_id, [])
                    hist.append({"role": "user", "text": (prompt_text or "[Sawir cashar]")[:500]})
                    hist.append({"role": "model", "text": text[:1200]})
                    if len(hist) > 10:
                        USER_HISTORY[user_id] = hist[-10:]
                    return text
            elif resp.status_code in (404, 429, 503):
                last_err = f"{model_name} -> HTTP {resp.status_code}"
                logger.warning("Gemini fallback triggered: %s", last_err)
                continue
            else:
                last_err = f"HTTP {resp.status_code}: {resp.text[:180]}"
        except Exception as e:
            last_err = str(e)
            continue

    raise RuntimeError(f"AI hadda wuu mashquulsan yahay ({last_err}). Fadlan daqiiqad kadib mar kale isku day.")


def extract_subject_from_answer(answer_text):
    first_line = answer_text.splitlines()[0] if answer_text else ""
    m = re.match(r"^\s*Subject\s*:\s*(.+)$", first_line, re.IGNORECASE)
    if m:
        raw = m.group(1).strip()
        for s in SUBJECTS:
            if s.lower() in raw.lower():
                return s
    for s in SUBJECTS:
        if re.search(rf"\b{re.escape(s)}\b", answer_text[:250], re.IGNORECASE):
            return s
    return "Guud"


def cache_answer_for_save(user_id, subject, title, content):
    token = uuid.uuid4().hex[:10]
    SAVE_CACHE[token] = {
        "user_id": user_id,
        "subject": subject,
        "title": title[:80],
        "content": content,
    }
    if len(SAVE_CACHE) > 250:
        oldest = next(iter(SAVE_CACHE))
        SAVE_CACHE.pop(oldest, None)
    return token


# ==================== TELEGRAM HTTP HELPERS (FOR MINI APP API) ====================
def tg_api_post(method, payload=None, files=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    if files:
        resp = requests.post(url, data=payload or {}, files=files, timeout=30)
    else:
        resp = requests.post(url, json=payload or {}, timeout=30)
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("description", "Telegram API error"))
    return data["result"]


def send_pdf_to_chat_sync(chat_id, pdf_row):
    caption = f"📚 {pdf_row['class_name']} • {pdf_row['subject']}\n📄 {pdf_row['title']}"
    try:
        if CHANNEL_ID and pdf_row.get("channel_msg_id"):
            tg_api_post("copyMessage", {
                "chat_id": chat_id,
                "from_chat_id": CHANNEL_ID,
                "message_id": int(pdf_row["channel_msg_id"]),
                "caption": caption,
            })
            return
    except Exception as e:
        logger.warning("copyMessage failed, trying file_id fallback: %s", e)

    if pdf_row.get("file_id"):
        tg_api_post("sendDocument", {
            "chat_id": chat_id,
            "document": pdf_row["file_id"],
            "caption": caption,
        })
        return
    raise RuntimeError("PDF-ka lama soo diri karin. Hubi in bot-ku Admin ka yahay Channel-ka.")


# ==================== TELEGRAM WEBAPP AUTH ====================
def verify_telegram_init_data(init_data):
    if not init_data or not TELEGRAM_TOKEN:
        return None
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True)
        params = dict(pairs)
        received_hash = params.pop("hash", None)
        if not received_hash:
            return None
        check_string = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
        secret_key = hmac.new(b"WebAppData", TELEGRAM_TOKEN.encode("utf-8"), hashlib.sha256).digest()
        calc_hash = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc_hash, received_hash):
            return None
        user_json = params.get("user")
        if not user_json:
            return None
        return json.loads(user_json)
    except Exception:
        return None


# ==================== MINI APP + HEALTH HTTP SERVER ====================
class WebHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return  # Keep Render logs clean

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 8 * 1024 * 1024))
        return json.loads(raw.decode("utf-8"))

    def require_user(self):
        init_data = self.headers.get("X-Telegram-Init-Data", "")
        user = verify_telegram_init_data(init_data)
        if not user or not user.get("id"):
            self.send_json(401, {"error": "Fadlan App-ka ka fur gudaha Telegram (@MahadAiEnote_bot)."})
            return None
        return user

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/health":
            return self.send_json(200, {"status": "ok"})

        if path in ("/", "/index.html"):
            if not os.path.exists(INDEX_HTML_PATH):
                return self.send_json(404, {"error": "index.html lama helin."})
            with open(INDEX_HTML_PATH, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/bootstrap":
            user = self.require_user()
            if not user:
                return
            uid = int(user["id"])
            try:
                settings = get_or_create_settings(uid)
                notes = sb_request("GET", "saved_notes", f"user_id=eq.{uid}&order=created_at.desc&limit=200")
                grades = sb_request("GET", "exam_grades", f"user_id=eq.{uid}&select=*")
                pdfs = sb_request("GET", "pdf_library", "order=created_at.desc&limit=300")
                return self.send_json(200, {
                    "user": {
                        "id": uid,
                        "first_name": user.get("first_name", "Arday"),
                        "is_admin": uid == ADMIN_ID,
                    },
                    "settings": settings,
                    "notes": notes,
                    "grades": grades,
                    "pdfs": pdfs,
                })
            except Exception as e:
                return self.send_json(500, {"error": str(e)})

        self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        user = self.require_user()
        if not user:
            return
        uid = int(user["id"])

        try:
            body = self.read_json_body()

            if path == "/api/settings":
                updated = update_user_settings(uid, body)
                return self.send_json(200, {"ok": True, "settings": updated})

            if path == "/api/grades":
                exam_type = body.get("exam_type")
                scores = body.get("scores", {})
                if exam_type not in EXAMS:
                    return self.send_json(400, {"error": "Imtixaan aan sax ahayn."})
                max_val = EXAMS[exam_type]["per_sub"]
                rows = []
                for sub, val in scores.items():
                    if sub not in SUBJECTS:
                        continue
                    num = max(0.0, min(float(max_val), float(val)))
                    rows.append({
                        "user_id": uid,
                        "exam_type": exam_type,
                        "subject": sub,
                        "score": num,
                    })
                if rows:
                    sb_request(
                        "POST",
                        "exam_grades",
                        "on_conflict=user_id,exam_type,subject",
                        payload=rows,
                        prefer="resolution=merge-duplicates,return=minimal",
                    )
                return self.send_json(200, {"ok": True})

            if path == "/api/notes":
                title = str(body.get("title", "")).strip()[:160]
                content = str(body.get("content", "")).strip()
                subject = str(body.get("subject", "Guud")).strip() or "Guud"
                tags = str(body.get("tags", "")).strip()[:120]
                if not title or not content:
                    return self.send_json(400, {"error": "Cinwaanka iyo qoraalka waa qasab."})
                created = sb_request(
                    "POST",
                    "saved_notes",
                    payload={
                        "user_id": uid,
                        "subject": subject,
                        "title": title,
                        "content": content,
                        "tags": tags,
                    },
                    prefer="return=representation",
                )
                return self.send_json(200, {"note": created[0]})

            if path == "/api/send_pdf":
                pdf_id = int(body.get("pdf_id", 0))
                rows = sb_request("GET", "pdf_library", f"id=eq.{pdf_id}&limit=1")
                if not rows:
                    return self.send_json(404, {"error": "PDF-ka lama helin."})
                send_pdf_to_chat_sync(uid, rows[0])
                return self.send_json(200, {"ok": True})

            if path == "/api/send_report_card":
                b64 = body.get("image_base64", "")
                caption = str(body.get("caption", "🪪 Warqadda Natiijada"))[:900]
                if not b64:
                    return self.send_json(400, {"error": "Sawirka warqadda ma jiro."})
                png_bytes = base64.b64decode(b64)
                tg_api_post(
                    "sendPhoto",
                    payload={"chat_id": uid, "caption": caption},
                    files={"photo": ("Mahad_Report_Card.png", png_bytes, "image/png")},
                )
                return self.send_json(200, {"ok": True})

            return self.send_json(404, {"error": "Not found"})
        except Exception as e:
            logger.error("API POST error on %s: %s", path, e)
            return self.send_json(500, {"error": str(e)})

    def do_PATCH(self):
        path = urlparse(self.path).path
        user = self.require_user()
        if not user:
            return
        uid = int(user["id"])

        m = re.match(r"^/api/notes/(\d+)$", path)
        if not m:
            return self.send_json(404, {"error": "Not found"})
        note_id = int(m.group(1))
        try:
            body = self.read_json_body()
            payload = {
                "subject": str(body.get("subject", "Guud")).strip() or "Guud",
                "title": str(body.get("title", "")).strip()[:160],
                "content": str(body.get("content", "")).strip(),
                "tags": str(body.get("tags", "")).strip()[:120],
            }
            updated = sb_request(
                "PATCH",
                "saved_notes",
                f"id=eq.{note_id}&user_id=eq.{uid}",
                payload=payload,
                prefer="return=representation",
            )
            if not updated:
                return self.send_json(404, {"error": "Qoraalka lama helin."})
            return self.send_json(200, {"note": updated[0]})
        except Exception as e:
            return self.send_json(500, {"error": str(e)})

    def do_DELETE(self):
        path = urlparse(self.path).path
        user = self.require_user()
        if not user:
            return
        uid = int(user["id"])

        m = re.match(r"^/api/notes/(\d+)$", path)
        if not m:
            return self.send_json(404, {"error": "Not found"})
        note_id = int(m.group(1))
        try:
            sb_request("DELETE", "saved_notes", f"id=eq.{note_id}&user_id=eq.{uid}")
            return self.send_json(200, {"ok": True})
        except Exception as e:
            return self.send_json(500, {"error": str(e)})


def start_web_server():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), WebHandler)
    logger.info("HTTP + Mini App server running on port %s", PORT)
    server.serve_forever()


# ==================== BOT COMMANDS & UI ====================
def main_menu_keyboard():
    rows = []
    if WEBAPP_URL:
        rows.append([InlineKeyboardButton("📱 Fur E-Note & Grade App", web_app=WebAppInfo(url=WEBAPP_URL))])
    rows.append([
        InlineKeyboardButton("📚 PDF Library", callback_data="open_lib"),
        InlineKeyboardButton("📊 Dhibcahayga", callback_data="open_scores"),
    ])
    rows.append([
        InlineKeyboardButton("⚙️ Qaabka Jawaabta", callback_data="open_mode"),
        InlineKeyboardButton("📤 Soo dir PDF", callback_data="open_submit"),
    ])
    return InlineKeyboardMarkup(rows)


async def send_long_text(message, text, reply_markup=None):
    max_len = 3900
    chunks = []
    while len(text) > max_len:
        split_at = text.rfind("\n", 0, max_len)
        if split_at == -1:
            split_at = max_len
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip()
    chunks.append(text)

    for i, chunk in enumerate(chunks):
        rm = reply_markup if i == len(chunks) - 1 else None
        await message.reply_text(chunk, reply_markup=rm)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    first = html.escape(update.effective_user.first_name or "Arday")
    try:
        settings = await asyncio.to_thread(get_or_create_settings, uid)
        mode_label = MODES.get(settings.get("mode", "balanced"), MODES["balanced"])
    except Exception:
        mode_label = MODES["balanced"]

    text = (
        f"👋 <b>Ku soo dhowow {first}!</b>\n"
        f"Waxaad ku jirtaa <b>Mahad AI E-Note &amp; Grade</b> (12-ka Maado).\n\n"
        f"📸 <b>Sawir soo dir</b> ama <b>su'aal qor</b> si AI-gu tallaabo-tallaabo kuugu xalliyo.\n"
        f"💾 Jawaab kasta waxaad ku kaydin kartaa <b>E-Notes</b>.\n"
        f"📊 <b>Mini App-ka</b> waxaad ka heli doontaa: Dhibcaha 4-ta imtixaan, qiimaynta 3-da midab, Garaafka, Countdown, Study Timer, iyo Warqadda Natiijada.\n\n"
        f"⚙️ Qaabka hadda: <b>{mode_label}</b>\n\n"
        f"<b>Amarrada degdegga ah:</b>\n"
        f"• /library — Buugaagta PDF &amp; Imtixaanno hore\n"
        f"• /scores — Warbixinta dhibcahaaga\n"
        f"• /mode — Beddel qaabka jawaabta AI\n"
        f"• /submit — Soo dir buug ama imtixaan cusub\n"
        f"• /clear — Nadiifi xusuusta sheekada AI"
    )
    if uid == ADMIN_ID:
        text += "\n\n👑 <b>Admin:</b> /addpdf • /delpdf • /stats"
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=main_menu_keyboard())


async def cmd_mode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🧠 Faham + Jawaab (Default)", callback_data="set_mode:balanced")],
        [InlineKeyboardButton("📓 Buug Ku-qor (English/Formulas kaliya)", callback_data="set_mode:notebook")],
        [InlineKeyboardButton("🇸🇴 Sharaxaad Af-Soomaali", callback_data="set_mode:somali")],
    ])
    msg = update.message or update.callback_query.message
    await msg.reply_text("⚙️ <b>Dooro qaabka jawaabaha AI:</b>", parse_mode="HTML", reply_markup=kb)


async def cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    USER_HISTORY.pop(uid, None)
    USER_FLOW.pop(uid, None)
    await update.message.reply_text("🧹 Xusuustii sheekada AI waa la nadiifiyay. Su'aal ama sawir cusub soo dir!")


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    USER_FLOW.pop(update.effective_user.id, None)
    await update.message.reply_text("❌ Hawshii socotay waa la joojiyay.")


async def build_scores_report(uid):
    settings = await asyncio.to_thread(get_or_create_settings, uid)
    grades = await asyncio.to_thread(sb_request, "GET", "exam_grades", f"user_id=eq.{uid}&select=*")
    by_exam = {k: {} for k in EXAMS}
    for g in grades:
        if g["exam_type"] in by_exam:
            by_exam[g["exam_type"]][g["subject"]] = float(g["score"])

    overall = 0.0
    lines = ["📊 <b>Warbixinta Dhibcahaaga (12 Maado)</b>\n"]
    for k, ex in EXAMS.items():
        s = sum(by_exam[k].values())
        overall += s
        emoji = "🔴😱" if s < ex["pass"] else ("🟡💪" if s <= ex["yellow_max"] else "🟢🏆")
        lines.append(f"{emoji} <b>{ex['label']}:</b> {s:.1f} / {ex['total_max']}")

    st_emoji = "🔴😱 Khatar" if overall < 600 else ("🟡💪 Dhexdhexaad" if overall <= 800 else "🟢🏆 Guul Weyn")
    goal = int(settings.get("goal_score") or 600)
    pass_rem = max(0.0, 600.0 - overall)
    goal_rem = max(0.0, goal - overall)

    # Best, worst, weak subjects
    sub_stats = []
    for sub in SUBJECTS:
        tot, mx = 0.0, 0
        for k, ex in EXAMS.items():
            if sub in by_exam[k]:
                tot += by_exam[k][sub]
                mx += ex["per_sub"]
        if mx > 0:
            sub_stats.append((sub, tot, mx, (tot / mx) * 100))

    lines.append(f"\n📌 <b>Iskudar Guud:</b> {overall:.1f} / 1200 ({(overall / 1200) * 100:.1f}%)")
    lines.append(f"🚦 <b>Heerka:</b> {st_emoji}")
    lines.append(f"🎯 <b>Baasid (600):</b> {'✅ Waad dhaaftay!' if pass_rem == 0 else f'{pass_rem:.1f} dhibcood dhiman'}")
    lines.append(f"🚀 <b>Hadafkaaga ({goal}):</b> {'🎉 Waad gaartay!' if goal_rem == 0 else f'{goal_rem:.1f} dhibcood dhiman'}")

    if sub_stats:
        best = max(sub_stats, key=lambda x: x[3])
        worst = min(sub_stats, key=lambda x: x[3])
        weak = [x for x in sub_stats if x[3] < 50]
        lines.append(f"\n🏆 <b>Ugu Sarraysa:</b> {best[0]} ({best[1]:.1f}/{best[2]})")
        lines.append(f"📉 <b>Ugu Hoosaysa:</b> {worst[0]} ({worst[1]:.1f}/{worst[2]})")
        if weak:
            w_names = ", ".join(f"{w[0]} ({w[3]:.0f}%)" for w in weak)
            lines.append(f"⚠️ <b>Ku liidato (&lt;50%):</b> {w_names}")
        else:
            lines.append("✅ Ma jirto maado ka hoosaysa 50%!")
    else:
        lines.append("\nℹ️ Fur Mini App-ka (📊 Dhibco) si aad u geliso dhibcahaaga.")

    return "\n".join(lines)


async def cmd_scores(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.message or update.callback_query.message
    try:
        report = await build_scores_report(uid)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📱 Fur Dhibcaha (App)", web_app=WebAppInfo(url=WEBAPP_URL))]]) if WEBAPP_URL else None
        await msg.reply_text(report, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await msg.reply_text(f"❌ Qalad: {e}")


# ==================== PDF LIBRARY FLOW ====================
async def show_library_classes(msg):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(c, callback_data=f"lib_cls:{c}") for c in CLASSES[:2]],
        [InlineKeyboardButton(c, callback_data=f"lib_cls:{c}") for c in CLASSES[2:]],
    ])
    await msg.reply_text("📚 <b>PDF Library</b>\nDooro fasalkaaga:", parse_mode="HTML", reply_markup=kb)


async def cmd_library(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_library_classes(update.message)


# ==================== STUDENT SUBMISSION FLOW (/submit) ====================
async def cmd_submit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    USER_FLOW[uid] = {"type": "submit"}
    msg = update.message or update.callback_query.message
    await msg.reply_text(
        "📤 <b>Soo dirista Buug / Imtixaan</b>\n\n"
        "Hadda ii soo dir <b>PDF-ka</b> ama <b>Sawirka</b>.\n"
        "Hoostiisa (Caption) waxaad ku qori kartaa:\n"
        "<code>Form 3 | Somali | Buugga Somali</code>\n\n"
        "<i>(Si aad u joojiso dir /cancel)</i>",
        parse_mode="HTML",
    )


# ==================== ADMIN COMMANDS (/addpdf, /delpdf, /stats) ====================
async def cmd_addpdf(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid != ADMIN_ID:
        return await update.message.reply_text("⛔ Amarkan maamulaha (Admin) oo keliya ayuu u furan yahay.")

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(c, callback_data=f"add_cls:{c}") for c in CLASSES[:2]],
        [InlineKeyboardButton(c, callback_data=f"add_cls:{c}") for c in CLASSES[2:]],
    ])
    await update.message.reply_text("👑 <b>Ku dar PDF Cusub</b>\n1) Dooro Fasalka:", parse_mode="HTML", reply_markup=kb)


async def cmd_delpdf(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid != ADMIN_ID:
        return await update.message.reply_text("⛔ Amarkan Admin oo keliya ayuu u furan yahay.")

    try:
        if context.args and context.args[0].isdigit():
            pid = int(context.args[0])
            await asyncio.to_thread(sb_request, "DELETE", "pdf_library", f"id=eq.{pid}")
            return await update.message.reply_text(f"🗑️ PDF #{pid} waa la tirtiray.")

        rows = await asyncio.to_thread(sb_request, "GET", "pdf_library", "order=id.desc&limit=15")
        if not rows:
            return await update.message.reply_text("📚 Library-gu hadda wuu madhan yahay.")
        btns = [
            [InlineKeyboardButton(f"🗑️ {r['class_name']} • {r['subject']} — {r['title'][:26]}", callback_data=f"del_pdf:{r['id']}")]
            for r in rows
        ]
        await update.message.reply_text("🗑️ <b>Dooro PDF-ka aad tirtirayso:</b>", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(btns))
    except Exception as e:
        await update.message.reply_text(f"❌ Qalad: {e}")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid != ADMIN_ID:
        return await update.message.reply_text("⛔ Amarkan Admin oo keliya ayuu u furan yahay.")

    try:
        users = await asyncio.to_thread(sb_request, "GET", "user_settings", "select=user_id")
        notes = await asyncio.to_thread(sb_request, "GET", "saved_notes", "select=id")
        grades = await asyncio.to_thread(sb_request, "GET", "exam_grades", "select=id")
        pdfs = await asyncio.to_thread(sb_request, "GET", "pdf_library", "select=id")
        subs = await asyncio.to_thread(sb_request, "GET", "pdf_submissions", "status=eq.pending&select=id")

        text = (
            "📈 <b>Tirakoobka Bot-ka (Admin)</b>\n\n"
            f"👤 Ardayda diiwaangashan: <b>{len(users)}</b>\n"
            f"📓 E-Notes la kaydiyay: <b>{len(notes)}</b>\n"
            f"📊 Dhibco la geliyay: <b>{len(grades)}</b>\n"
            f"📚 PDF-yada Library-ga: <b>{len(pdfs)}</b>\n"
            f"📥 Codsiyo sugaya Approve: <b>{len(subs)}</b>"
        )
        await update.message.reply_text(text, parse_mode="HTML")
    except Exception as e:
        await update.message.reply_text(f"❌ Qalad: {e}")


# ==================== CALLBACK HANDLER ====================
async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    uid = query.from_user.id

    if data == "open_lib":
        return await show_library_classes(query.message)
    if data == "open_scores":
        return await cmd_scores(update, context)
    if data == "open_mode":
        return await cmd_mode(update, context)
    if data == "open_submit":
        return await cmd_submit(update, context)

    # Set AI Mode
    if data.startswith("set_mode:"):
        mode = data.split(":", 1)[1]
        if mode in MODES:
            await asyncio.to_thread(update_user_settings, uid, {"mode": mode})
            await query.edit_message_text(f"✅ Qaabka jawaabta waxaa loo beddelay: <b>{MODES[mode]}</b>", parse_mode="HTML")
        return

    # Save AI Answer to E-Notes
    if data.startswith("save_ans:"):
        token = data.split(":", 1)[1]
        item = SAVE_CACHE.get(token)
        if not item:
            return await query.message.reply_text("⚠️ Jawaabtan muddo ayaa ka soo wareegtay. Fadlan ku kaydi Mini App-ka gudihiisa.")
        try:
            await asyncio.to_thread(
                sb_request,
                "POST",
                "saved_notes",
                payload={
                    "user_id": uid,
                    "subject": item["subject"],
                    "title": item["title"],
                    "content": item["content"],
                    "tags": "#AI",
                },
            )
            await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Waa la kaydiyay (E-Notes)", callback_data="noop")]])
            )
        except Exception as e:
            await query.message.reply_text(f"❌ Kaydinta way fashilantay: {e}")
        return

    # Library browsing
    if data.startswith("lib_cls:"):
        cls = data.split(":", 1)[1]
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📖 Buugaagta (PDF)", callback_data=f"lib_cat:{cls}:book")],
            [InlineKeyboardButton("📝 Imtixaanno Hore", callback_data=f"lib_cat:{cls}:past_exam")],
        ])
        return await query.edit_message_text(f"📚 <b>{cls}</b> — Dooro qaybta:", parse_mode="HTML", reply_markup=kb)

    if data.startswith("lib_cat:"):
        _, cls, cat = data.split(":", 2)
        rows = []
        for i in range(0, len(SUBJECTS), 2):
            pair = SUBJECTS[i:i + 2]
            rows.append([InlineKeyboardButton(s, callback_data=f"lib_sub:{cls}:{cat}:{s}") for s in pair])
        cat_label = "Buugaagta" if cat == "book" else "Imtixaanno Hore"
        return await query.edit_message_text(f"📚 <b>{cls} • {cat_label}</b>\nDooro maadada:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows))

    if data.startswith("lib_sub:"):
        _, cls, cat, sub = data.split(":", 3)
        q = f"class_name=eq.{quote(cls)}&category=eq.{quote(cat)}&subject=eq.{quote(sub)}&order=created_at.desc"
        items = await asyncio.to_thread(sb_request, "GET", "pdf_library", q)
        if not items:
            return await query.edit_message_text(
                f"📭 Weli fayl kuma jiro <b>{cls} • {sub}</b>.\nHaddii aad adigu hayso, isticmaal <b>/submit</b>.",
                parse_mode="HTML",
            )
        btns = [[InlineKeyboardButton(f"📥 {p['title'][:40]}", callback_data=f"lib_get:{p['id']}")] for p in items]
        return await query.edit_message_text(
            f"📚 <b>{cls} • {sub}</b>\nTaabo faylka si laguu soo diro:",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(btns),
        )

    if data.startswith("lib_get:"):
        pid = int(data.split(":", 1)[1])
        rows = await asyncio.to_thread(sb_request, "GET", "pdf_library", f"id=eq.{pid}&limit=1")
        if not rows:
            return await query.message.reply_text("❌ PDF-ka lama helin.")
        try:
            await asyncio.to_thread(send_pdf_to_chat_sync, uid, rows[0])
        except Exception as e:
            await query.message.reply_text(f"❌ Dirista PDF-ka way fashilantay: {e}")
        return

    # Admin /addpdf interactive picker
    if data.startswith("add_cls:") and uid == ADMIN_ID:
        cls = data.split(":", 1)[1]
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📖 Buug Rasmi ah (PDF)", callback_data=f"add_cat:{cls}:book")],
            [InlineKeyboardButton("📝 Imtixaan Hore", callback_data=f"add_cat:{cls}:past_exam")],
        ])
        return await query.edit_message_text(f"👑 <b>{cls}</b> — 2) Dooro nooca:", parse_mode="HTML", reply_markup=kb)

    if data.startswith("add_cat:") and uid == ADMIN_ID:
        _, cls, cat = data.split(":", 2)
        rows = []
        for i in range(0, len(SUBJECTS), 2):
            pair = SUBJECTS[i:i + 2]
            rows.append([InlineKeyboardButton(s, callback_data=f"add_sub:{cls}:{cat}:{s}") for s in pair])
        return await query.edit_message_text(f"👑 <b>{cls}</b> — 3) Dooro Maadada:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows))

    if data.startswith("add_sub:") and uid == ADMIN_ID:
        _, cls, cat, sub = data.split(":", 3)
        USER_FLOW[uid] = {"type": "addpdf", "class_name": cls, "category": cat, "subject": sub}
        return await query.edit_message_text(
            f"✅ Waxaad dooratay: <b>{cls} • {sub}</b> ({'Buug' if cat == 'book' else 'Imtixaan'}).\n\n"
            f"📎 <b>Hadda ii soo dir faylka PDF-ka</b> (cinwaan gaar ah waxaad ku qori kartaa Caption-ka, ama magaca faylka ayaan qaadanayaa).\n"
            f"<i>(Si aad u joojiso dir /cancel)</i>",
            parse_mode="HTML",
        )

    # Admin delete PDF
    if data.startswith("del_pdf:") and uid == ADMIN_ID:
        pid = int(data.split(":", 1)[1])
        await asyncio.to_thread(sb_request, "DELETE", "pdf_library", f"id=eq.{pid}")
        return await query.edit_message_text(f"🗑️ PDF #{pid} waa laga tirtiray Library-ga.")

    # Admin approve / reject student submission
    if data.startswith(("sub_ok_book:", "sub_ok_exam:", "sub_no:")) and uid == ADMIN_ID:
        action, sid_str = data.split(":", 1)
        sid = int(sid_str)
        rows = await asyncio.to_thread(sb_request, "GET", "pdf_submissions", f"id=eq.{sid}&limit=1")
        if not rows:
            return await query.edit_message_text("⚠️ Codsigan lama helin.")
        sub = rows[0]

        if action == "sub_no":
            await asyncio.to_thread(sb_request, "PATCH", "pdf_submissions", f"id=eq.{sid}", payload={"status": "rejected"})
            await query.edit_message_text(f"❌ Codsiga #{sid} waa la diiday.")
            try:
                await context.bot.send_message(sub["user_id"], f"❌ Maamuluhu ma ansixin faylkii aad soo dirtay ({sub['title']}).")
            except Exception:
                pass
            return

        category = "book" if action == "sub_ok_book" else "past_exam"
        try:
            cap = f"📚 {sub['class_name']} • {sub['subject']} | {sub['title']}"
            if sub["file_type"] == "photo":
                sent = await context.bot.send_photo(chat_id=CHANNEL_ID, photo=sub["file_id"], caption=cap)
            else:
                sent = await context.bot.send_document(chat_id=CHANNEL_ID, document=sub["file_id"], caption=cap)

            await asyncio.to_thread(
                sb_request,
                "POST",
                "pdf_library",
                payload={
                    "class_name": sub["class_name"],
                    "subject": sub["subject"],
                    "category": category,
                    "title": sub["title"],
                    "channel_msg_id": sent.message_id,
                    "file_id": sub["file_id"],
                    "uploaded_by": sub["user_id"],
                },
            )
            await asyncio.to_thread(sb_request, "PATCH", "pdf_submissions", f"id=eq.{sid}", payload={"status": "approved"})
            await query.edit_message_text(f"✅ Codsiga #{sid} waa la ansixiyay waxaana lagu daray Library-ga!")
            try:
                await context.bot.send_message(sub["user_id"], f"🎉 Mahadsanid! Faylkii aad soo dirtay ({sub['title']}) waa la ansixiyay waxaana lagu daray PDF Library-ga.")
            except Exception:
                pass
        except Exception as e:
            await query.message.reply_text(f"❌ Qalad ansixinta ah: {e}")


# ==================== SUBMISSION & UPLOAD HELPERS ====================
def parse_submission_caption(caption, default_title):
    cls, sub, title = "Form 3", "Guud", default_title
    if caption:
        parts = [p.strip() for p in caption.split("|") if p.strip()]
        if len(parts) >= 3:
            cls, sub, title = parts[0], parts[1], parts[2]
        elif len(parts) == 2:
            sub, title = parts[0], parts[1]
        elif len(parts) == 1:
            title = parts[0]
    for c in CLASSES:
        if c.lower() in cls.lower():
            cls = c
            break
    else:
        cls = "Form 3"
    for s in SUBJECTS:
        if s.lower() in sub.lower() or s.lower() in title.lower():
            sub = s
            break
    return cls, sub, title[:120]


async def process_student_submission(update: Update, context: ContextTypes.DEFAULT_TYPE, file_id, file_type, default_title):
    uid = update.effective_user.id
    username = update.effective_user.username or update.effective_user.first_name or str(uid)
    cls, sub, title = parse_submission_caption(update.message.caption or "", default_title)
    USER_FLOW.pop(uid, None)

    created = await asyncio.to_thread(
        sb_request,
        "POST",
        "pdf_submissions",
        payload={
            "user_id": uid,
            "username": username,
            "class_name": cls,
            "subject": sub,
            "category": "book",
            "title": title,
            "file_id": file_id,
            "file_type": file_type,
            "status": "pending",
        },
        prefer="return=representation",
    )
    sid = created[0]["id"]
    await update.message.reply_text("✅ Mahadsanid! Faylkaaga waxaa loo gudbiyay maamulaha si uu u ansixiyo.")

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Approve (Buug)", callback_data=f"sub_ok_book:{sid}"),
            InlineKeyboardButton("📝 Approve (Imtixaan)", callback_data=f"sub_ok_exam:{sid}"),
        ],
        [InlineKeyboardButton("❌ Reject", callback_data=f"sub_no:{sid}")],
    ])
    cap = f"📥 <b>Codsi PDF Cusub (#{sid})</b>\n👤 Arday: {html.escape(username)} ({uid})\n🏫 {cls} • {sub}\n📄 {html.escape(title)}"
    try:
        if file_type == "photo":
            await context.bot.send_photo(chat_id=ADMIN_ID, photo=file_id, caption=cap, parse_mode="HTML", reply_markup=kb)
        else:
            await context.bot.send_document(chat_id=ADMIN_ID, document=file_id, caption=cap, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        logger.error("Failed notifying admin: %s", e)


# ==================== DOCUMENT, PHOTO & TEXT HANDLERS ====================
async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    doc = update.message.document
    flow = USER_FLOW.get(uid)

    # Admin adding PDF to Library
    if uid == ADMIN_ID and flow and flow.get("type") == "addpdf":
        if not CHANNEL_ID:
            return await update.message.reply_text("❌ CHANNEL_ID lama dejin Render-ka.")
        cls = flow["class_name"]
        cat = flow["category"]
        sub = flow["subject"]
        title = (update.message.caption or "").strip() or (doc.file_name or f"{sub} {cls}").rsplit(".", 1)[0]

        try:
            copied = await context.bot.copy_message(
                chat_id=CHANNEL_ID,
                from_chat_id=update.effective_chat.id,
                message_id=update.message.message_id,
                caption=f"📚 {cls} • {sub} | {title}",
            )
            await asyncio.to_thread(
                sb_request,
                "POST",
                "pdf_library",
                payload={
                    "class_name": cls,
                    "subject": sub,
                    "category": cat,
                    "title": title[:140],
                    "channel_msg_id": copied.message_id,
                    "file_id": doc.file_id,
                    "uploaded_by": uid,
                },
            )
            USER_FLOW.pop(uid, None)
            await update.message.reply_text(
                f"✅ <b>PDF-kii waa lagu daray Library-ga!</b>\n"
                f"🏫 {cls} • {sub}\n📄 {html.escape(title)}\n\n"
                f"Haddii aad mid kale ku darayso dir <b>/addpdf</b>.",
                parse_mode="HTML",
            )
        except Exception as e:
            await update.message.reply_text(f"❌ Qalad gelinta Channel-ka ah: {e}\nHubi in bot-ku Admin ka yahay Channel-ka.")
        return

    # Student submission
    if flow and flow.get("type") == "submit":
        return await process_student_submission(update, context, doc.file_id, "document", doc.file_name or "Buug PDF")

    if uid == ADMIN_ID:
        await update.message.reply_text("👑 Si aad PDF-kan Library-ga ugu darto, horta dir <b>/addpdf</b>.", parse_mode="HTML")
    else:
        await update.message.reply_text("📤 Haddii aad rabto inaad buug/imtixaan soo gudbiso, horta dir <b>/submit</b>.", parse_mode="HTML")


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    photo = update.message.photo[-1]
    flow = USER_FLOW.get(uid)

    if flow and flow.get("type") == "submit":
        return await process_student_submission(update, context, photo.file_id, "photo", "Sawir Cashar/Imtixaan")

    if uid in ACTIVE_USERS:
        return await update.message.reply_text("⏳ Fadlan sug inta jawaabtii hore dhammaanayso!")

    ACTIVE_USERS.add(uid)
    wait_msg = await update.message.reply_text("🔎 Sawirka ayaan akhrinayaa oo xallinayaa...")
    try:
        settings = await asyncio.to_thread(get_or_create_settings, uid)
        mode = settings.get("mode", "balanced")
        tg_file = await context.bot.get_file(photo.file_id)
        img_bytes = bytes(await tg_file.download_as_bytearray())
        caption = (update.message.caption or "").strip()

        answer = await asyncio.to_thread(call_gemini, uid, caption, img_bytes, "image/jpeg", mode)
        subject = extract_subject_from_answer(answer)
        title = caption[:70] if caption else f"{subject} — Jawaab Sawir"
        token = cache_answer_for_save(uid, subject, title, answer)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("💾 Kaydi Jawaabta (E-Notes)", callback_data=f"save_ans:{token}")]])

        await wait_msg.delete()
        await send_long_text(update.message, answer, reply_markup=kb)
    except Exception as e:
        await wait_msg.edit_text(f"❌ Qalad: {e}")
    finally:
        ACTIVE_USERS.discard(uid)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    text = (update.message.text or "").strip()
    if not text:
        return

    # Quick PDF request shortcut (e.g. "ii soo dir pdf biology")
    low = text.lower()
    if any(w in low for w in ("pdf", "buug", "book", "imtixaan")):
        matched_sub = next((s for s in SUBJECTS if s.lower() in low), None)
        if matched_sub:
            items = await asyncio.to_thread(
                sb_request, "GET", "pdf_library", f"subject=eq.{quote(matched_sub)}&order=created_at.desc&limit=10"
            )
            if items:
                btns = [
                    [InlineKeyboardButton(f"📥 {p['class_name']} • {p['title'][:34]}", callback_data=f"lib_get:{p['id']}")]
                    for p in items
                ]
                return await update.message.reply_text(
                    f"📚 <b>PDF-yada {matched_sub} ee la helay:</b>",
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(btns),
                )

    if uid in ACTIVE_USERS:
        return await update.message.reply_text("⏳ Fadlan sug inta jawaabtii hore dhammaanayso!")

    ACTIVE_USERS.add(uid)
    wait_msg = await update.message.reply_text("🧠 Waan ka fikirayaa...")
    try:
        settings = await asyncio.to_thread(get_or_create_settings, uid)
        mode = settings.get("mode", "balanced")
        answer = await asyncio.to_thread(call_gemini, uid, text, None, "image/jpeg", mode)
        subject = extract_subject_from_answer(answer)
        token = cache_answer_for_save(uid, subject, text[:70], answer)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("💾 Kaydi Jawaabta (E-Notes)", callback_data=f"save_ans:{token}")]])

        await wait_msg.delete()
        await send_long_text(update.message, answer, reply_markup=kb)
    except Exception as e:
        await wait_msg.edit_text(f"❌ Qalad: {e}")
    finally:
        ACTIVE_USERS.discard(uid)


# ==================== MAIN ENTRYPOINT ====================
def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN ma jiro!")

    threading.Thread(target=start_web_server, daemon=True).start()

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("mode", cmd_mode))
    app.add_handler(CommandHandler("clear", cmd_clear))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("scores", cmd_scores))
    app.add_handler(CommandHandler("library", cmd_library))
    app.add_handler(CommandHandler("submit", cmd_submit))
    app.add_handler(CommandHandler("addpdf", cmd_addpdf))
    app.add_handler(CommandHandler("delpdf", cmd_delpdf))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Mahad AI E-Note & Grade bot started!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
