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
from datetime import date, datetime, timedelta, timezone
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

# Free Tier Guard limits (stays safely in Gemini Free Tier)
AI_DAILY_USER_LIMIT = int(os.environ.get("AI_DAILY_USER_LIMIT", "25"))
AI_DAILY_GLOBAL_LIMIT = int(os.environ.get("AI_DAILY_GLOBAL_LIMIT", "750"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/logo.png": ("logo.png", "image/png"),
    "/logo.jpg": ("logo.jpg", "image/jpeg"),
}

DEFAULT_SUBJECTS = [
    "Tarbiyo", "Somali", "Arabic", "English",
    "Mathematics", "Physics", "Chemistry", "Biology",
    "History", "Geography", "Business", "Technology",
]
DEFAULT_CLASSES = ["Form 1", "Form 2", "Form 3", "Form 4"]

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

LANGUAGES = {
    "so": "🇸🇴 Af-Soomaali",
    "en": "🇬🇧 English",
    "ar": "🇸🇦 العربية",
}

DAILY_CHALLENGE_DEFS = [
    {"key": "ask_ai", "title": "Weydii AI 1 su'aal ama xalli sawir", "target": 1, "xp": 20},
    {"key": "study_25", "title": "Wax akhri ugu yaraan 25 daqiiqo", "target": 25, "xp": 30},
    {"key": "review_cards", "title": "Muraajacee 5 Flashcards", "target": 5, "xp": 25},
    {"key": "complete_quiz", "title": "Dhammaystir 1 Imtixaan AI ah", "target": 1, "xp": 35},
]

# Runtime states
ACTIVE_USERS = set()
USER_HISTORY = {}
SAVE_CACHE = {}
USER_FLOW = {}
GEMINI_MODELS_CACHE = {"models": [], "ts": 0.0}
AI_COOLDOWN_UNTIL = 0.0
CONFIG_CACHE = {"subjects": list(DEFAULT_SUBJECTS), "classes": list(DEFAULT_CLASSES), "ai_enabled": True, "ts": 0.0}


def today_str():
    return date.today().isoformat()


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


def sb_safe_get(table, query="", default=None):
    try:
        return sb_request("GET", table, query)
    except Exception as e:
        logger.warning("Safe GET failed for %s: %s", table, e)
        return [] if default is None else default


def get_app_config(force=False):
    now = time.time()
    if not force and (now - CONFIG_CACHE["ts"]) < 180:
        return CONFIG_CACHE
    rows = sb_safe_get("app_config", "select=*")
    cfg = {
        "subjects": list(DEFAULT_SUBJECTS),
        "classes": list(DEFAULT_CLASSES),
        "ai_enabled": True,
        "ts": now,
    }
    for r in rows:
        k = r.get("key")
        v = r.get("value")
        if k == "subjects" and isinstance(v, list) and v:
            cfg["subjects"] = [str(x).strip() for x in v if str(x).strip()]
        elif k == "classes" and isinstance(v, list) and v:
            cfg["classes"] = [str(x).strip() for x in v if str(x).strip()]
        elif k == "ai_enabled":
            cfg["ai_enabled"] = bool(v)
    CONFIG_CACHE.update(cfg)
    return CONFIG_CACHE


def set_app_config(key, value):
    sb_request(
        "POST",
        "app_config",
        "on_conflict=key",
        payload={"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()},
        prefer="resolution=merge-duplicates,return=representation",
    )
    get_app_config(force=True)


def get_subjects():
    return get_app_config()["subjects"]


def get_classes():
    return get_app_config()["classes"]


def get_or_create_settings(user_id, first_name=None):
    rows = sb_request("GET", "user_settings", f"user_id=eq.{user_id}&select=*")
    if rows:
        row = rows[0]
        if first_name and not row.get("full_name"):
            try:
                row = update_user_settings(user_id, {"full_name": first_name})
            except Exception:
                pass
        return row
    payload = {"user_id": user_id}
    if first_name:
        payload["full_name"] = first_name
    try:
        created = sb_request(
            "POST",
            "user_settings",
            "on_conflict=user_id",
            payload=payload,
            prefer="resolution=merge-duplicates,return=representation",
        )
        return created[0] if created else payload
    except Exception:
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
            "language": "so",
            "goal_score": 600,
            "exam_name": "Imtixaanka Xiga",
            "exam_date": None,
            "xp": 0,
            "level": 1,
            "streak_days": 0,
            "notify_enabled": True,
            "study_minutes_total": 0,
        }


def update_user_settings(user_id, fields):
    allowed = {
        "mode", "theme", "goal_score", "exam_name", "exam_date",
        "full_name", "grade_level", "language", "xp", "level",
        "streak_days", "last_study_date", "notify_enabled",
        "study_minutes_total", "last_daily_reminder", "last_weekly_report",
    }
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


# ==================== GAMIFICATION (XP, STREAK, CHALLENGES) ====================
def award_xp_and_streak(user_id, xp_gain=0, minutes_gain=0, touch_streak=True):
    try:
        s = get_or_create_settings(user_id)
        cur_xp = int(s.get("xp") or 0) + int(xp_gain)
        new_level = max(1, 1 + (cur_xp // 100))
        cur_mins = int(s.get("study_minutes_total") or 0) + int(minutes_gain)
        streak = int(s.get("streak_days") or 0)
        last_d = s.get("last_study_date")
        today = date.today()
        update_fields = {
            "xp": cur_xp,
            "level": new_level,
            "study_minutes_total": cur_mins,
        }
        if touch_streak:
            if not last_d:
                streak = 1
            else:
                try:
                    ld = date.fromisoformat(str(last_d)[:10])
                    diff = (today - ld).days
                    if diff == 1:
                        streak += 1
                    elif diff > 1:
                        streak = 1
                except Exception:
                    streak = max(1, streak)
            update_fields["streak_days"] = streak
            update_fields["last_study_date"] = today.isoformat()
        return update_user_settings(user_id, update_fields)
    except Exception as e:
        logger.warning("award_xp_and_streak error: %s", e)
        return None


def update_daily_challenge(user_id, challenge_key, delta=1):
    try:
        cdef = next((c for c in DAILY_CHALLENGE_DEFS if c["key"] == challenge_key), None)
        if not cdef:
            return
        t = today_str()
        rows = sb_safe_get(
            "daily_challenges",
            f"user_id=eq.{user_id}&challenge_date=eq.{t}&challenge_key=eq.{challenge_key}&limit=1",
        )
        if rows:
            row = rows[0]
            new_prog = min(cdef["target"], int(row.get("progress") or 0) + int(delta))
            sb_request(
                "PATCH",
                "daily_challenges",
                f"id=eq.{row['id']}",
                payload={"progress": new_prog},
            )
        else:
            new_prog = min(cdef["target"], int(delta))
            sb_request(
                "POST",
                "daily_challenges",
                "on_conflict=user_id,challenge_date,challenge_key",
                payload={
                    "user_id": user_id,
                    "challenge_date": t,
                    "challenge_key": challenge_key,
                    "progress": new_prog,
                    "target": cdef["target"],
                    "claimed": False,
                },
                prefer="resolution=merge-duplicates,return=minimal",
            )
    except Exception as e:
        logger.warning("update_daily_challenge error: %s", e)


def get_daily_challenges_for_user(user_id):
    t = today_str()
    rows = sb_safe_get("daily_challenges", f"user_id=eq.{user_id}&challenge_date=eq.{t}")
    by_key = {r["challenge_key"]: r for r in rows}
    result = []
    for c in DAILY_CHALLENGE_DEFS:
        r = by_key.get(c["key"], {})
        result.append({
            "key": c["key"],
            "title": c["title"],
            "target": c["target"],
            "xp": c["xp"],
            "progress": int(r.get("progress") or 0),
            "claimed": bool(r.get("claimed") or False),
        })
    return result


# ==================== AI FREE-TIER QUOTA GUARD ====================
class AIQuotaExceededError(RuntimeError):
    pass


def get_ai_usage_summary(user_id=None):
    t = today_str()
    today_rows = sb_safe_get("ai_usage_log", f"usage_date=eq.{t}")
    global_today = sum(int(r.get("requests_count") or 0) for r in today_rows)
    user_today = 0
    if user_id is not None:
        for r in today_rows:
            if int(r.get("user_id") or 0) == int(user_id):
                user_today = int(r.get("requests_count") or 0)
                break
    cfg = get_app_config()
    paused = (not cfg.get("ai_enabled", True)) or (time.time() < AI_COOLDOWN_UNTIL) or (global_today >= AI_DAILY_GLOBAL_LIMIT)
    return {
        "user_today": user_today,
        "user_limit": AI_DAILY_USER_LIMIT,
        "global_today": global_today,
        "global_limit": AI_DAILY_GLOBAL_LIMIT,
        "ai_enabled": bool(cfg.get("ai_enabled", True)),
        "paused": paused,
        "cooldown_seconds": max(0, int(AI_COOLDOWN_UNTIL - time.time())),
    }


def check_and_consume_ai_quota(user_id):
    global AI_COOLDOWN_UNTIL
    cfg = get_app_config()
    if not cfg.get("ai_enabled", True):
        raise AIQuotaExceededError(
            "⛔ Adeegga AI-ga hadda wuu hakisan yahay (Admin). Shaqooyinka kale (Dhibco, Notes, Flashcards, Timer, PDF Library) way sii shaqaynayaan!"
        )
    if time.time() < AI_COOLDOWN_UNTIL:
        mins = max(1, int((AI_COOLDOWN_UNTIL - time.time()) // 60) + 1)
        raise AIQuotaExceededError(
            f"⏳ Xadka bilaashka ah ee Gemini API Free Tier wuu buuxsamay. AI-gu wuxuu hakad galay {mins} daqiiqo si uusan lacag u jarin. Shaqooyinka kale ee bot-ku way sii shaqaynayaan!"
        )
    summary = get_ai_usage_summary(user_id)
    if summary["global_today"] >= AI_DAILY_GLOBAL_LIMIT:
        raise AIQuotaExceededError(
            "⛔ Xadka maalinlaha ah ee bilaashka ah (Gemini Free Tier) maanta wuu dhammaaday. Berri ayuu dib u furmayaa — Notes, Dhibco, Flashcards, iyo PDF Library way sii shaqaynayaan!"
        )
    if summary["user_today"] >= AI_DAILY_USER_LIMIT and int(user_id) != ADMIN_ID:
        raise AIQuotaExceededError(
            f"⛔ Waxaad maanta dhammaysay xadkaaga bilaashka ah ({AI_DAILY_USER_LIMIT} codsi/maalin). Berri ayuu dib u bilaabmayaa; shaqooyinka kale si caadi ah u isticmaal!"
        )
    try:
        t = today_str()
        sb_request(
            "POST",
            "ai_usage_log",
            "on_conflict=user_id,usage_date",
            payload={
                "user_id": int(user_id),
                "usage_date": t,
                "requests_count": summary["user_today"] + 1,
            },
            prefer="resolution=merge-duplicates,return=minimal",
        )
    except Exception as e:
        logger.warning("Failed updating ai_usage_log: %s", e)


# ==================== GEMINI AI (FREE TIER ONLY) ====================
def discover_gemini_models():
    now = time.time()
    if GEMINI_MODELS_CACHE["models"] and (now - GEMINI_MODELS_CACHE["ts"]) < 3600:
        return GEMINI_MODELS_CACHE["models"]

    fallback = [
        "models/gemini-2.5-flash",
        "models/gemini-2.5-flash-lite",
        "models/gemini-2.0-flash",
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
        skip_words = ("embedding", "aqa", "imagen", "veo", "tts", "robotics", "computer-use", "pro")
        for m in data.get("models", []):
            name = m.get("name", "")
            methods = m.get("supportedGenerationMethods", [])
            low = name.lower()
            if "generateContent" in methods and "gemini" in low and "flash" in low and not any(w in low for w in skip_words):
                valid.append(name)

        priority = [
            "models/gemini-2.5-flash",
            "models/gemini-2.5-flash-lite",
            "models/gemini-2.0-flash",
            "models/gemini-2.0-flash-lite",
            "models/gemini-flash-latest",
        ]
        ordered = [m for m in priority if m in valid]
        for m in valid:
            if m not in ordered:
                ordered.append(m)
        if ordered:
            GEMINI_MODELS_CACHE["models"] = ordered[:5]
            GEMINI_MODELS_CACHE["ts"] = now
            return GEMINI_MODELS_CACHE["models"]
    except Exception as e:
        logger.warning("Model discovery failed: %s", e)
    return fallback


def get_library_context_hint(prompt_text, preferred_subject=None):
    try:
        subjects = get_subjects()
        matched = preferred_subject if preferred_subject in subjects else None
        if not matched and prompt_text:
            low = prompt_text.lower()
            matched = next((s for s in subjects if s.lower() in low), None)
        query = f"subject=eq.{quote(matched)}&limit=8" if matched else "order=created_at.desc&limit=10"
        books = sb_safe_get("pdf_library", query)
        if not books:
            return ""
        items = "; ".join(f"{b['class_name']} {b['subject']}: {b['title']}" for b in books[:6])
        return f"\nAVAILABLE SCHOOL LIBRARY BOOKS (reference these if relevant to the student's question): {items}\n"
    except Exception:
        return ""


def build_system_prompt(mode, language="so", is_homework_photo=False, library_hint=""):
    subjects_str = ", ".join(get_subjects())
    lang_map = {
        "so": "Somali (Af-Soomaali)",
        "en": "English",
        "ar": "Arabic (العربية)",
    }
    lang_name = lang_map.get(language, "Somali (Af-Soomaali)")

    base = (
        f"You are Mahad AI E-Note & Grade, an expert high-school tutor covering: {subjects_str}.\n"
        f"PREFERRED LANGUAGE: {lang_name}.\n"
        f"{library_hint}"
        "RULES:\n"
        "1. First line MUST always be: Subject: <one of the subjects or Guud>\n"
        "2. If an image is blurry/unreadable, politely ask in the preferred language for a clearer photo and stop.\n"
        "3. Read ALL visible questions accurately and follow the exact numbering.\n"
        "4. Show clear step-by-step explanations. For Math/Physics/Chemistry: Given -> Formula -> Steps -> Final Answer.\n"
        "5. Use clean Unicode math symbols (×, ÷, ², ³, √, π, →, ≤, ≥, °) instead of LaTeX ($ or \\frac). Avoid raw markdown asterisks (**).\n"
    )
    if is_homework_photo:
        base += (
            "6. HOMEWORK PHOTO SOLVER: Identify the subject and exact question(s), explain step-by-step how to solve, give the final answer, "
            "AND at the end include a section '📝 Su'aalo Tababar ah (Practice Questions):' with 2 similar practice questions (with short answers at the bottom).\n"
        )
    if mode == "notebook":
        base += (
            "7. MODE = NOTEBOOK (Buug Ku-qor): Give clean, concise, copy-ready answers with zero filler. "
            "For Math/Physics/Chemistry keep formulas and steps crisp in English.\n"
        )
    elif mode == "somali":
        base += (
            "7. MODE = SOMALI (Sharaxaad Soomaali): Explain everything clearly and simply in Somali while keeping standard scientific/math formulas intact.\n"
        )
    else:
        base += (
            f"7. MODE = BALANCED: Give the exact answer clearly and explain step-by-step in {lang_name}.\n"
        )
    return base


def call_gemini_raw(contents, system_text, json_mode=False, max_tokens=2400):
    global AI_COOLDOWN_UNTIL
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY lama dejin.")

    models = discover_gemini_models()
    gen_cfg = {"temperature": 0.35, "maxOutputTokens": max_tokens}
    if json_mode:
        gen_cfg["responseMimeType"] = "application/json"

    body = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": contents,
        "generationConfig": gen_cfg,
    }

    last_err = "Unknown Gemini error"
    saw_429 = False
    for model_name in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/{model_name}:generateContent"
        try:
            resp = requests.post(
                url,
                headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                json=body,
                timeout=55,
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
                    return text
            elif resp.status_code == 429:
                saw_429 = True
                last_err = f"{model_name} -> HTTP 429 (Free Tier Limit)"
                continue
            elif resp.status_code in (404, 503):
                last_err = f"{model_name} -> HTTP {resp.status_code}"
                continue
            else:
                last_err = f"HTTP {resp.status_code}: {resp.text[:180]}"
        except Exception as e:
            last_err = str(e)
            continue

    if saw_429:
        AI_COOLDOWN_UNTIL = time.time() + 600
        raise AIQuotaExceededError(
            "⏳ Xadka bilaashka ah ee Gemini API Free Tier hadda wuu buuxsamay (429). AI-ga si ku-meel-gaar ah ayaa loo hakiyay; shaqooyinka kale si caadi ah ayay u shaqaynayaan!"
        )
    raise RuntimeError(f"AI hadda wuu mashquulsan yahay ({last_err}). Fadlan daqiiqad kadib mar kale isku day.")


def call_gemini(
    user_id,
    prompt_text,
    media_bytes=None,
    mime_type="image/jpeg",
    mode="balanced",
    language="so",
    is_homework_photo=False,
    preferred_subject=None,
    use_history=True,
):
    check_and_consume_ai_quota(user_id)
    lib_hint = get_library_context_hint(prompt_text, preferred_subject=preferred_subject)
    sys_prompt = build_system_prompt(mode, language=language, is_homework_photo=is_homework_photo, library_hint=lib_hint)

    contents = []
    if use_history:
        for item in USER_HISTORY.get(user_id, [])[-6:]:
            contents.append({"role": item["role"], "parts": [{"text": item["text"]}]})

    user_parts = []
    if media_bytes:
        user_parts.append({
            "inline_data": {
                "mime_type": mime_type,
                "data": base64.b64encode(media_bytes).decode("ascii"),
            }
        })
    default_msg = "Fadlan akhri oo sharax faylkan/sawirkan tallaabo tallaabo."
    if mime_type.startswith("audio/"):
        default_msg = "Fadlan dhegayso codkan ardayga, faham su'aasha, oo tallaabo tallaabo ugu jawaab."
    elif mime_type == "application/pdf":
        default_msg = (
            "Ka soo saar buuggan/PDF-kan casharro kooban oo Af-Soomaali ah: "
            "1) Dulmar kooban, 2) Qeexitaannada muhiimka ah (Definitions), "
            "3) Qaacidooyinka (Formulas) haddii ay jiraan, iyo 4) Tusaalooyin cad-cad."
        )
    user_parts.append({"text": prompt_text or default_msg})
    contents.append({"role": "user", "parts": user_parts})

    text = call_gemini_raw(contents, sys_prompt, json_mode=False, max_tokens=2600)
    if use_history:
        hist = USER_HISTORY.setdefault(user_id, [])
        hist.append({"role": "user", "text": (prompt_text or f"[{mime_type}]")[:500]})
        hist.append({"role": "model", "text": text[:1200]})
        if len(hist) > 10:
            USER_HISTORY[user_id] = hist[-10:]

    award_xp_and_streak(user_id, xp_gain=5, touch_streak=True)
    update_daily_challenge(user_id, "ask_ai", 1)
    return text


def parse_json_from_ai(text):
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
        if m:
            return json.loads(m.group(1))
        raise RuntimeError("AI-gu ma soo celin qaab sax ah. Fadlan mar kale isku day.")


def generate_ai_quiz(user_id, subject, topic, difficulty, count, language):
    check_and_consume_ai_quota(user_id)
    count = max(3, min(12, int(count or 5)))
    diff_label = {"easy": "Easy (Fudud)", "medium": "Medium (Dhexdhexaad)", "hard": "Hard (Adag)"}.get(difficulty, "Medium")
    lang_label = {"so": "Somali", "en": "English", "ar": "Arabic"}.get(language, "Somali")
    lib_hint = get_library_context_hint(f"{subject} {topic}", preferred_subject=subject)

    sys_prompt = (
        "You are an exam generator for high-school students. Return ONLY valid JSON.\n"
        f"{lib_hint}"
        "JSON schema:\n"
        "{\n"
        '  "title": "Quiz title",\n'
        '  "questions": [\n'
        "    {\n"
        '      "type": "mcq" | "tf" | "fill" | "short",\n'
        '      "question": "Question text",\n'
        '      "options": ["A", "B", "C", "D"],\n'
        '      "answer": "Exact correct option or short expected answer",\n'
        '      "keywords": ["key1", "key2"],\n'
        '      "explanation": "Clear explanation of why the answer is correct"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Include a mix of mcq (4 options), tf (2 options), fill (empty options []), and short (empty options [])."
    )
    prompt = (
        f"Create a {count}-question quiz for Subject: {subject}. "
        f"Topic: {topic or 'General key concepts for high school'}. "
        f"Difficulty: {diff_label}. Language: {lang_label}."
    )
    raw = call_gemini_raw([{"role": "user", "parts": [{"text": prompt}]}], sys_prompt, json_mode=True, max_tokens=2800)
    data = parse_json_from_ai(raw)
    qs = data.get("questions", [])
    if not qs:
        raise RuntimeError("Su'aalo lama soo saarin. Mar kale isku day.")
    return data


def generate_ai_flashcards(user_id, subject, topic, count, language):
    check_and_consume_ai_quota(user_id)
    count = max(3, min(10, int(count or 5)))
    lang_label = {"so": "Somali", "en": "English", "ar": "Arabic"}.get(language, "Somali")
    sys_prompt = (
        "You create concise high-school study flashcards. Return ONLY valid JSON:\n"
        '{"cards": [{"question": "...", "answer": "..."}]}'
    )
    prompt = f"Generate {count} high-yield flashcards for Subject: {subject}. Topic/Source: {topic or 'Core definitions and formulas'}. Language: {lang_label}."
    raw = call_gemini_raw([{"role": "user", "parts": [{"text": prompt}]}], sys_prompt, json_mode=True, max_tokens=2000)
    data = parse_json_from_ai(raw)
    cards = data.get("cards", [])
    if not cards:
        raise RuntimeError("Flashcards lama soo saarin.")
    return cards


def extract_subject_from_answer(answer_text):
    subjects = get_subjects()
    first_line = answer_text.splitlines()[0] if answer_text else ""
    m = re.match(r"^\s*Subject\s*:\s*(.+)$", first_line, re.IGNORECASE)
    if m:
        raw = m.group(1).strip()
        for s in subjects:
            if s.lower() in raw.lower():
                return s
    for s in subjects:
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


# ==================== TELEGRAM HTTP HELPERS ====================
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


def download_telegram_file_bytes(file_id, max_bytes=12 * 1024 * 1024):
    info = tg_api_post("getFile", {"file_id": file_id})
    file_size = int(info.get("file_size") or 0)
    if file_size > max_bytes:
        raise RuntimeError("Faylku wuu ka weyn yahay xadka bilaashka ah (12MB). Fadlan soo dir cutub yar ama bogag kooban.")
    file_path = info.get("file_path")
    if not file_path:
        raise RuntimeError("Faylka lama soo dejin karin.")
    dl_url = f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{file_path}"
    resp = requests.get(dl_url, timeout=45)
    resp.raise_for_status()
    return resp.content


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


def notify_users_new_book(pdf_row):
    def _worker():
        users = sb_safe_get("user_settings", "select=user_id,notify_enabled")
        msg = (
            f"📚 <b>Buug / Imtixaan Cusub ayaa lagu daray Library-ga!</b>\n\n"
            f"🏫 {html.escape(str(pdf_row.get('class_name', '')))} • {html.escape(str(pdf_row.get('subject', '')))}\n"
            f"📄 {html.escape(str(pdf_row.get('title', '')))}\n\n"
            f"Ka fur <b>/library</b> ama Mini App-ka!"
        )
        for u in users:
            if u.get("notify_enabled", True) is False:
                continue
            uid = u.get("user_id")
            if not uid or int(uid) == ADMIN_ID:
                continue
            try:
                tg_api_post("sendMessage", {"chat_id": int(uid), "text": msg, "parse_mode": "HTML"})
                time.sleep(0.08)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()


# ==================== FREE BACKGROUND NOTIFICATION SCHEDULER ====================
def notification_scheduler_loop():
    logger.info("Free notification scheduler started.")
    while True:
        try:
            time.sleep(1800)
            now_eat = datetime.now(timezone(timedelta(hours=3)))
            today_iso = now_eat.date().isoformat()
            users = sb_safe_get("user_settings", "select=*")

            for u in users:
                if u.get("notify_enabled", True) is False:
                    continue
                uid = u.get("user_id")
                if not uid:
                    continue

                if 18 <= now_eat.hour <= 20 and str(u.get("last_daily_reminder") or "") != today_iso:
                    parts = []
                    exam_date = u.get("exam_date")
                    if exam_date:
                        try:
                            diff = (date.fromisoformat(str(exam_date)[:10]) - now_eat.date()).days
                            if diff in (14, 7, 3, 2, 1, 0):
                                ename = html.escape(str(u.get("exam_name") or "Imtixaankaaga"))
                                if diff == 0:
                                    parts.append(f"🚨 <b>Maanta waa {ename}!</b> Nasiib wacan!")
                                else:
                                    parts.append(f"📅 <b>Xusuusin Imtixaan:</b> {ename} waxaa ka haray <b>{diff} maalmood</b>!")
                        except Exception:
                            pass

                    plans = sb_safe_get("study_plans", f"user_id=eq.{uid}&is_done=eq.false&limit=3")
                    if plans:
                        p_lines = "\n".join(f"• {html.escape(p['subject'])}: {html.escape(p['task_title'])}" for p in plans)
                        parts.append(f"⏰ <b>Waqtiga Waxbarashada:</b> Waxaa kuu harsan:\n{p_lines}")
                    elif not parts:
                        parts.append("⏱️ <b>Xusuusin Wax-akhris:</b> 25 daqiiqo oo wax-akhris ah maanta ku dhammaystir si Streak-gaagu u sii socdo!")

                    if parts:
                        parts.append("\n<i>(Si aad u damiso ogeysiisyada dir /notify)</i>")
                        try:
                            tg_api_post("sendMessage", {
                                "chat_id": int(uid),
                                "text": "\n\n".join(parts),
                                "parse_mode": "HTML",
                            })
                            update_user_settings(uid, {"last_daily_reminder": today_iso})
                        except Exception:
                            pass

                if now_eat.weekday() == 4 and 16 <= now_eat.hour <= 19 and str(u.get("last_weekly_report") or "") != today_iso:
                    grades = sb_safe_get("exam_grades", f"user_id=eq.{uid}&select=score")
                    if grades:
                        total = sum(float(g.get("score") or 0) for g in grades)
                        mins = int(u.get("study_minutes_total") or 0)
                        streak = int(u.get("streak_days") or 0)
                        msg = (
                            f"📊 <b>Warbixinta Toddobaadlaha ah</b>\n\n"
                            f"🎯 Wadarta dhibcahaaga: <b>{total:.1f} / 1200</b>\n"
                            f"🔥 Streak-gaaga: <b>{streak} maalmood</b>\n"
                            f"⏱️ Wadarta wax-akhriska: <b>{mins} daqiiqo</b>\n\n"
                            f"Sii wad dedaalkaaga! Fur Mini App-ka si aad u aragto faahfaahinta."
                        )
                        try:
                            tg_api_post("sendMessage", {"chat_id": int(uid), "text": msg, "parse_mode": "HTML"})
                            update_user_settings(uid, {"last_weekly_report": today_iso})
                        except Exception:
                            pass
        except Exception as e:
            logger.warning("Scheduler tick error: %s", e)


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
        return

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
        raw = self.rfile.read(min(length, 14 * 1024 * 1024))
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
            return self.send_json(200, {"status": "ok", "ai": get_ai_usage_summary()})

        if path in STATIC_FILES:
            fname, ctype = STATIC_FILES[path]
            fpath = os.path.join(BASE_DIR, fname)
            if not os.path.exists(fpath):
                return self.send_json(404, {"error": f"{fname} lama helin."})
            with open(fpath, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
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
            fname = user.get("first_name", "Arday")
            try:
                cfg = get_app_config()
                settings = get_or_create_settings(uid, first_name=fname)
                notes = sb_request("GET", "saved_notes", f"user_id=eq.{uid}&order=created_at.desc&limit=200")
                grades = sb_request("GET", "exam_grades", f"user_id=eq.{uid}&select=*")
                pdfs = sb_request("GET", "pdf_library", "order=created_at.desc&limit=300")
                favorites = [int(r["pdf_id"]) for r in sb_safe_get("favorite_pdfs", f"user_id=eq.{uid}&select=pdf_id")]
                flashcards = sb_safe_get("flashcards", f"user_id=eq.{uid}&order=created_at.desc&limit=200")
                quizzes = sb_safe_get("ai_quizzes", f"user_id=eq.{uid}&order=created_at.desc&limit=50")
                plans = sb_safe_get("study_plans", f"user_id=eq.{uid}&order=is_done.asc,created_at.desc&limit=150")
                challenges = get_daily_challenges_for_user(uid)
                ai_status = get_ai_usage_summary(uid)

                payload = {
                    "user": {
                        "id": uid,
                        "first_name": fname,
                        "username": user.get("username", ""),
                        "is_admin": uid == ADMIN_ID,
                    },
                    "config": {
                        "subjects": cfg["subjects"],
                        "classes": cfg["classes"],
                        "ai_enabled": cfg["ai_enabled"],
                    },
                    "settings": settings,
                    "notes": notes,
                    "grades": grades,
                    "pdfs": pdfs,
                    "favorites": favorites,
                    "flashcards": flashcards,
                    "quizzes": quizzes,
                    "plans": plans,
                    "challenges": challenges,
                    "ai_status": ai_status,
                }

                if uid == ADMIN_ID:
                    all_users = sb_safe_get("user_settings", "select=user_id")
                    all_notes = sb_safe_get("saved_notes", "select=id")
                    all_quizzes = sb_safe_get("ai_quizzes", "select=id")
                    pending_subs = sb_safe_get("pdf_submissions", "status=eq.pending&order=id.desc&limit=50")
                    ai_logs = sb_safe_get("ai_usage_log", "order=usage_date.desc&limit=50")
                    payload["admin"] = {
                        "users_count": len(all_users),
                        "notes_count": len(all_notes),
                        "pdfs_count": len(pdfs),
                        "quizzes_count": len(all_quizzes),
                        "pending_submissions": pending_subs,
                        "ai_today_total": ai_status["global_today"],
                        "ai_all_total": sum(int(x.get("requests_count") or 0) for x in ai_logs),
                    }

                return self.send_json(200, payload)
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
                valid_subjects = set(get_subjects())
                rows = []
                for sub, val in scores.items():
                    if sub not in valid_subjects:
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
                    award_xp_and_streak(uid, xp_gain=15, touch_streak=True)
                return self.send_json(200, {"ok": True, "settings": get_or_create_settings(uid)})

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
                settings = award_xp_and_streak(uid, xp_gain=10, touch_streak=True)
                return self.send_json(200, {"note": created[0], "settings": settings})

            if path == "/api/send_pdf":
                pdf_id = int(body.get("pdf_id", 0))
                rows = sb_request("GET", "pdf_library", f"id=eq.{pdf_id}&limit=1")
                if not rows:
                    return self.send_json(404, {"error": "PDF-ka lama helin."})
                send_pdf_to_chat_sync(uid, rows[0])
                return self.send_json(200, {"ok": True})

            if path == "/api/favorites":
                pdf_id = int(body.get("pdf_id", 0))
                existing = sb_safe_get("favorite_pdfs", f"user_id=eq.{uid}&pdf_id=eq.{pdf_id}")
                if existing:
                    sb_request("DELETE", "favorite_pdfs", f"user_id=eq.{uid}&pdf_id=eq.{pdf_id}")
                    return self.send_json(200, {"ok": True, "favorited": False})
                sb_request(
                    "POST",
                    "favorite_pdfs",
                    "on_conflict=user_id,pdf_id",
                    payload={"user_id": uid, "pdf_id": pdf_id},
                    prefer="resolution=merge-duplicates,return=minimal",
                )
                return self.send_json(200, {"ok": True, "favorited": True})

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

            if path == "/api/study_session":
                mins = max(1, min(240, int(body.get("minutes", 0))))
                xp = max(5, mins)
                settings = award_xp_and_streak(uid, xp_gain=xp, minutes_gain=mins, touch_streak=True)
                update_daily_challenge(uid, "study_25", mins)
                return self.send_json(200, {
                    "ok": True,
                    "settings": settings,
                    "challenges": get_daily_challenges_for_user(uid),
                })

            if path == "/api/challenges/claim":
                ckey = str(body.get("key", ""))
                cdef = next((c for c in DAILY_CHALLENGE_DEFS if c["key"] == ckey), None)
                if not cdef:
                    return self.send_json(400, {"error": "Tartan aan jirin."})
                t = today_str()
                rows = sb_safe_get("daily_challenges", f"user_id=eq.{uid}&challenge_date=eq.{t}&challenge_key=eq.{ckey}&limit=1")
                if not rows or int(rows[0].get("progress") or 0) < cdef["target"]:
                    return self.send_json(400, {"error": "Weli ma aadan dhammaystirin tartankan."})
                if rows[0].get("claimed"):
                    return self.send_json(400, {"error": "Abaalmarintan horay ayaad u qaadatay."})
                sb_request("PATCH", "daily_challenges", f"id=eq.{rows[0]['id']}", payload={"claimed": True})
                settings = award_xp_and_streak(uid, xp_gain=cdef["xp"], touch_streak=True)
                return self.send_json(200, {
                    "ok": True,
                    "xp_awarded": cdef["xp"],
                    "settings": settings,
                    "challenges": get_daily_challenges_for_user(uid),
                })

            if path == "/api/flashcards":
                subject = str(body.get("subject", "Guud")).strip() or "Guud"
                q = str(body.get("question", "")).strip()[:500]
                a = str(body.get("answer", "")).strip()[:1200]
                if not q or not a:
                    return self.send_json(400, {"error": "Su'aasha iyo jawaabta waa qasab."})
                created = sb_request(
                    "POST",
                    "flashcards",
                    payload={"user_id": uid, "subject": subject, "question": q, "answer": a, "status": "hard"},
                    prefer="return=representation",
                )
                return self.send_json(200, {"card": created[0]})

            if path == "/api/ai/flashcards":
                settings = get_or_create_settings(uid)
                subject = str(body.get("subject", "Guud")).strip() or "Guud"
                topic = str(body.get("topic", "")).strip()[:600]
                count = int(body.get("count", 5))
                lang = body.get("language") or settings.get("language") or "so"
                cards = generate_ai_flashcards(uid, subject, topic, count, lang)
                rows_to_insert = [
                    {
                        "user_id": uid,
                        "subject": subject,
                        "question": str(c.get("question", ""))[:500],
                        "answer": str(c.get("answer", ""))[:1200],
                        "status": "hard",
                    }
                    for c in cards if c.get("question") and c.get("answer")
                ]
                saved = sb_request("POST", "flashcards", payload=rows_to_insert, prefer="return=representation")
                return self.send_json(200, {"cards": saved, "ai_status": get_ai_usage_summary(uid)})

            if path == "/api/plans":
                subject = str(body.get("subject", "Guud")).strip() or "Guud"
                task_title = str(body.get("task_title", "")).strip()[:200]
                plan_type = body.get("plan_type", "daily")
                if plan_type not in ("daily", "weekly", "monthly"):
                    plan_type = "daily"
                due_date = body.get("due_date") or None
                priority = body.get("priority", "normal")
                if not task_title:
                    return self.send_json(400, {"error": "Qor hawsha waxbarashada."})
                created = sb_request(
                    "POST",
                    "study_plans",
                    payload={
                        "user_id": uid,
                        "subject": subject,
                        "task_title": task_title,
                        "plan_type": plan_type,
                        "due_date": due_date,
                        "priority": priority,
                        "is_done": False,
                    },
                    prefer="return=representation",
                )
                return self.send_json(200, {"plan": created[0]})

            if path == "/api/plans/auto":
                weak_subjects = body.get("weak_subjects") or []
                plan_type = body.get("plan_type", "daily")
                if not weak_subjects:
                    weak_subjects = get_subjects()[:3]
                today = date.today()
                rows = []
                for idx, sub in enumerate(weak_subjects[:4]):
                    d = (today + timedelta(days=idx if plan_type != "daily" else 0)).isoformat()
                    rows.append({
                        "user_id": uid,
                        "subject": str(sub),
                        "task_title": f"Muraajaco 30 daqiiqo + 5 su'aalood ({sub})",
                        "plan_type": plan_type,
                        "due_date": d,
                        "priority": "high",
                        "is_done": False,
                    })
                created = sb_request("POST", "study_plans", payload=rows, prefer="return=representation")
                return self.send_json(200, {"plans": created})

            if path == "/api/ai/ask":
                settings = get_or_create_settings(uid)
                prompt = str(body.get("prompt", "")).strip()
                subject = str(body.get("subject", "")).strip() or None
                lang = body.get("language") or settings.get("language") or "so"
                mode = body.get("mode") or settings.get("mode") or "balanced"
                media_b64 = body.get("media_base64")
                mime_type = body.get("mime_type") or "image/jpeg"
                is_hw = bool(body.get("is_homework_photo"))

                media_bytes = None
                if media_b64:
                    media_bytes = base64.b64decode(media_b64)
                    if len(media_bytes) > 10 * 1024 * 1024:
                        return self.send_json(400, {"error": "Faylku wuu ka weyn yahay 10MB."})

                if not prompt and not media_bytes:
                    return self.send_json(400, {"error": "Qor su'aal ama soo geli sawir/PDF."})

                full_prompt = f"[{subject}] {prompt}" if (subject and subject != "Guud") else prompt
                answer = call_gemini(
                    uid,
                    full_prompt,
                    media_bytes=media_bytes,
                    mime_type=mime_type,
                    mode=mode,
                    language=lang,
                    is_homework_photo=is_hw or (media_bytes is not None and mime_type.startswith("image/")),
                    preferred_subject=subject,
                )
                detected_sub = extract_subject_from_answer(answer)
                return self.send_json(200, {
                    "answer": answer,
                    "subject": detected_sub,
                    "ai_status": get_ai_usage_summary(uid),
                    "settings": get_or_create_settings(uid),
                    "challenges": get_daily_challenges_for_user(uid),
                })

            if path == "/api/ai/pdf_notes":
                pdf_id = int(body.get("pdf_id", 0))
                rows = sb_request("GET", "pdf_library", f"id=eq.{pdf_id}&limit=1")
                if not rows:
                    return self.send_json(404, {"error": "Buugga PDF lama helin."})
                pdf_row = rows[0]
                if not pdf_row.get("file_id"):
                    return self.send_json(400, {"error": "Buuggan file_id ma laha."})
                pdf_bytes = download_telegram_file_bytes(pdf_row["file_id"])
                prompt = (
                    f"Buuggan waa {pdf_row['class_name']} - {pdf_row['subject']} ({pdf_row['title']}). "
                    "Ka soo saar Notes Af-Soomaali ah oo kooban: "
                    "1) Casharro kooban, 2) Qeexitaannada muhiimka ah, 3) Formulas/Qaacidooyinka, 4) Tusaalooyin cad."
                )
                answer = call_gemini(
                    uid,
                    prompt,
                    media_bytes=pdf_bytes,
                    mime_type="application/pdf",
                    mode="somali",
                    language="so",
                    preferred_subject=pdf_row["subject"],
                    use_history=False,
                )
                created = sb_request(
                    "POST",
                    "saved_notes",
                    payload={
                        "user_id": uid,
                        "subject": pdf_row["subject"],
                        "title": f"AI Notes: {pdf_row['title']}"[:150],
                        "content": answer,
                        "tags": "#AI #PDF",
                    },
                    prefer="return=representation",
                )
                return self.send_json(200, {
                    "note": created[0],
                    "ai_status": get_ai_usage_summary(uid),
                })

            if path == "/api/ai/quiz":
                settings = get_or_create_settings(uid)
                subject = str(body.get("subject", "Mathematics")).strip()
                topic = str(body.get("topic", "")).strip()[:200]
                difficulty = body.get("difficulty", "medium")
                count = int(body.get("count", 5))
                lang = body.get("language") or settings.get("language") or "so"
                quiz = generate_ai_quiz(uid, subject, topic, difficulty, count, lang)
                return self.send_json(200, {"quiz": quiz, "ai_status": get_ai_usage_summary(uid)})

            if path == "/api/quizzes":
                subject = str(body.get("subject", "Guud")).strip()
                difficulty = str(body.get("difficulty", "medium")).strip()
                score = int(body.get("score", 0))
                total = max(1, int(body.get("total", 1)))
                questions_json = body.get("questions_json") or []
                created = sb_request(
                    "POST",
                    "ai_quizzes",
                    payload={
                        "user_id": uid,
                        "subject": subject,
                        "difficulty": difficulty,
                        "score": score,
                        "total": total,
                        "questions_json": questions_json,
                    },
                    prefer="return=representation",
                )
                xp = 15 + (score * 5)
                settings = award_xp_and_streak(uid, xp_gain=xp, touch_streak=True)
                update_daily_challenge(uid, "complete_quiz", 1)
                return self.send_json(200, {
                    "quiz": created[0],
                    "xp_awarded": xp,
                    "settings": settings,
                    "challenges": get_daily_challenges_for_user(uid),
                })

            if path == "/api/admin/action":
                if uid != ADMIN_ID:
                    return self.send_json(403, {"error": "⛔ Maamulaha oo keliya ayaa geli kara."})
                action = body.get("action")

                if action == "delete_pdf":
                    pid = int(body.get("pdf_id", 0))
                    sb_request("DELETE", "pdf_library", f"id=eq.{pid}")
                    return self.send_json(200, {"ok": True})

                if action in ("approve_book", "approve_exam", "reject_sub"):
                    sid = int(body.get("sub_id", 0))
                    rows = sb_request("GET", "pdf_submissions", f"id=eq.{sid}&limit=1")
                    if not rows:
                        return self.send_json(404, {"error": "Codsiga lama helin."})
                    sub = rows[0]
                    if action == "reject_sub":
                        sb_request("PATCH", "pdf_submissions", f"id=eq.{sid}", payload={"status": "rejected"})
                        try:
                            tg_api_post("sendMessage", {
                                "chat_id": int(sub["user_id"]),
                                "text": f"❌ Maamuluhu ma ansixin faylkii aad soo dirtay ({sub['title']}).",
                            })
                        except Exception:
                            pass
                        return self.send_json(200, {"ok": True})

                    cat = "book" if action == "approve_book" else "past_exam"
                    cap = f"📚 {sub['class_name']} • {sub['subject']} | {sub['title']}"
                    sent_msg_id = None
                    if CHANNEL_ID:
                        method = "sendPhoto" if sub.get("file_type") == "photo" else "sendDocument"
                        field = "photo" if sub.get("file_type") == "photo" else "document"
                        res = tg_api_post(method, {"chat_id": CHANNEL_ID, field: sub["file_id"], "caption": cap})
                        sent_msg_id = res.get("message_id")
                    new_pdf = sb_request(
                        "POST",
                        "pdf_library",
                        payload={
                            "class_name": sub["class_name"],
                            "subject": sub["subject"],
                            "category": cat,
                            "title": sub["title"],
                            "channel_msg_id": sent_msg_id,
                            "file_id": sub["file_id"],
                            "uploaded_by": sub["user_id"],
                        },
                        prefer="return=representation",
                    )
                    sb_request("PATCH", "pdf_submissions", f"id=eq.{sid}", payload={"status": "approved"})
                    try:
                        tg_api_post("sendMessage", {
                            "chat_id": int(sub["user_id"]),
                            "text": f"🎉 Mahadsanid! Faylkii aad soo dirtay ({sub['title']}) waa la ansixiyay waxaana lagu daray Library-ga.",
                        })
                    except Exception:
                        pass
                    if new_pdf:
                        notify_users_new_book(new_pdf[0])
                    return self.send_json(200, {"ok": True, "pdf": new_pdf[0] if new_pdf else None})

                if action == "toggle_ai":
                    enabled = bool(body.get("enabled", True))
                    set_app_config("ai_enabled", enabled)
                    return self.send_json(200, {"ok": True, "ai_enabled": enabled})

                if action == "save_config":
                    subs = [str(x).strip() for x in (body.get("subjects") or []) if str(x).strip()]
                    clss = [str(x).strip() for x in (body.get("classes") or []) if str(x).strip()]
                    if subs:
                        set_app_config("subjects", subs)
                    if clss:
                        set_app_config("classes", clss)
                    cfg = get_app_config(force=True)
                    return self.send_json(200, {"ok": True, "config": {"subjects": cfg["subjects"], "classes": cfg["classes"]}})

                return self.send_json(400, {"error": "Action aan la aqoon."})

            return self.send_json(404, {"error": "Not found"})
        except AIQuotaExceededError as e:
            return self.send_json(429, {"error": str(e), "quota_exceeded": True, "ai_status": get_ai_usage_summary(uid)})
        except Exception as e:
            logger.error("API POST error on %s: %s", path, e)
            return self.send_json(500, {"error": str(e)})

    def do_PATCH(self):
        path = urlparse(self.path).path
        user = self.require_user()
        if not user:
            return
        uid = int(user["id"])

        try:
            body = self.read_json_body()

            m = re.match(r"^/api/notes/(\d+)$", path)
            if m:
                note_id = int(m.group(1))
                payload = {
                    "subject": str(body.get("subject", "Guud")).strip() or "Guud",
                    "title": str(body.get("title", "")).strip()[:160],
                    "content": str(body.get("content", "")).strip(),
                    "tags": str(body.get("tags", "")).strip()[:120],
                }
                updated = sb_request("PATCH", "saved_notes", f"id=eq.{note_id}&user_id=eq.{uid}", payload=payload, prefer="return=representation")
                if not updated:
                    return self.send_json(404, {"error": "Qoraalka lama helin."})
                return self.send_json(200, {"note": updated[0]})

            m = re.match(r"^/api/flashcards/(\d+)$", path)
            if m:
                cid = int(m.group(1))
                status = "known" if body.get("status") == "known" else "hard"
                next_rev = (datetime.now(timezone.utc) + timedelta(days=3 if status == "known" else 0)).isoformat()
                updated = sb_request(
                    "PATCH",
                    "flashcards",
                    f"id=eq.{cid}&user_id=eq.{uid}",
                    payload={"status": status, "next_review": next_rev},
                    prefer="return=representation",
                )
                settings = award_xp_and_streak(uid, xp_gain=3, touch_streak=True)
                update_daily_challenge(uid, "review_cards", 1)
                return self.send_json(200, {
                    "card": updated[0] if updated else None,
                    "settings": settings,
                    "challenges": get_daily_challenges_for_user(uid),
                })

            m = re.match(r"^/api/plans/(\d+)$", path)
            if m:
                pid = int(m.group(1))
                is_done = bool(body.get("is_done", False))
                updated = sb_request(
                    "PATCH",
                    "study_plans",
                    f"id=eq.{pid}&user_id=eq.{uid}",
                    payload={"is_done": is_done},
                    prefer="return=representation",
                )
                settings = award_xp_and_streak(uid, xp_gain=10 if is_done else 0, touch_streak=is_done)
                return self.send_json(200, {"plan": updated[0] if updated else None, "settings": settings})

            return self.send_json(404, {"error": "Not found"})
        except Exception as e:
            return self.send_json(500, {"error": str(e)})

    def do_DELETE(self):
        path = urlparse(self.path).path
        user = self.require_user()
        if not user:
            return
        uid = int(user["id"])

        try:
            for pattern, table in (
                (r"^/api/notes/(\d+)$", "saved_notes"),
                (r"^/api/flashcards/(\d+)$", "flashcards"),
                (r"^/api/plans/(\d+)$", "study_plans"),
            ):
                m = re.match(pattern, path)
                if m:
                    rid = int(m.group(1))
                    sb_request("DELETE", table, f"id=eq.{rid}&user_id=eq.{uid}")
                    return self.send_json(200, {"ok": True})
            return self.send_json(404, {"error": "Not found"})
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
        rows.append([InlineKeyboardButton("🚀 Fur Mahad AI App (Casri)", web_app=WebAppInfo(url=WEBAPP_URL))])
    rows.append([
        InlineKeyboardButton("📚 PDF Library", callback_data="open_lib"),
        InlineKeyboardButton("📊 Dhibcahayga", callback_data="open_scores"),
    ])
    rows.append([
        InlineKeyboardButton("⚙️ Qaabka AI", callback_data="open_mode"),
        InlineKeyboardButton("🌐 Luuqadda", callback_data="open_lang"),
    ])
    rows.append([
        InlineKeyboardButton("🔔 Ogeysiisyada", callback_data="toggle_notify"),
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
        settings = await asyncio.to_thread(get_or_create_settings, uid, update.effective_user.first_name)
        mode_label = MODES.get(settings.get("mode", "balanced"), MODES["balanced"])
        lang_label = LANGUAGES.get(settings.get("language", "so"), LANGUAGES["so"])
        xp = int(settings.get("xp") or 0)
        lvl = int(settings.get("level") or 1)
    except Exception:
        mode_label, lang_label, xp, lvl = MODES["balanced"], LANGUAGES["so"], 0, 1

    text = (
        f"👋 <b>Ku soo dhowow {first}!</b>\n"
        f"Waxaad ku jirtaa <b>Mahad AI E-Note &amp; Grade</b> (Casri • Bilaash 100%).\n\n"
        f"🧠 <b>AI Macallin:</b> Soo dir <b>Qoraal, Sawir shaqo-guri, PDF, ama Cod (Voice)</b> si tallaabo-tallaabo laguu sharxo.\n"
        f"📱 <b>Mini App-ka:</b> Imtixaanno AI, Flashcards, Notes + Cod (Audio), Qorshe Waxbarasho, Study Timer, XP &amp; Badges, iyo PDF Library.\n\n"
        f"⚙️ Qaabka: <b>{mode_label}</b> • 🌐 <b>{lang_label}</b>\n"
        f"🏆 Level <b>{lvl}</b> ({xp} XP)\n\n"
        f"<b>Amarrada:</b>\n"
        f"• /library — Buugaagta PDF &amp; Imtixaanno\n"
        f"• /scores — Warbixinta dhibcahaaga\n"
        f"• /mode — Beddel qaabka AI\n"
        f"• /lang — Dooro Somali / English / Arabic\n"
        f"• /notify — Daar / Dami ogeysiisyada\n"
        f"• /submit — Soo dir buug ama imtixaan\n"
        f"• /clear — Nadiifi xusuusta AI"
    )
    if uid == ADMIN_ID:
        text += "\n\n👑 <b>Admin:</b> /addpdf • /delpdf • /stats (+ Admin Panel gudaha App-ka)"
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=main_menu_keyboard())


async def cmd_mode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🧠 Faham + Jawaab (Default)", callback_data="set_mode:balanced")],
        [InlineKeyboardButton("📓 Buug Ku-qor (English/Formulas kaliya)", callback_data="set_mode:notebook")],
        [InlineKeyboardButton("🇸🇴 Sharaxaad Af-Soomaali", callback_data="set_mode:somali")],
    ])
    msg = update.message or update.callback_query.message
    await msg.reply_text("⚙️ <b>Dooro qaabka jawaabaha AI:</b>", parse_mode="HTML", reply_markup=kb)


async def cmd_lang(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🇸🇴 Af-Soomaali", callback_data="set_lang:so")],
        [InlineKeyboardButton("🇬🇧 English", callback_data="set_lang:en")],
        [InlineKeyboardButton("🇸🇦 العربية (Arabic)", callback_data="set_lang:ar")],
    ])
    msg = update.message or update.callback_query.message
    await msg.reply_text("🌐 <b>Dooro luuqadda AI Macallinka:</b>", parse_mode="HTML", reply_markup=kb)


async def cmd_notify(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.message or update.callback_query.message
    try:
        s = await asyncio.to_thread(get_or_create_settings, uid)
        new_val = not bool(s.get("notify_enabled", True))
        await asyncio.to_thread(update_user_settings, uid, {"notify_enabled": new_val})
        state = "🔔 <b>SHIDAN (ON)</b>" if new_val else "🔕 <b>DAMISAN (OFF)</b>"
        await msg.reply_text(f"Ogeysiisyada Telegram hadda waa: {state}", parse_mode="HTML")
    except Exception as e:
        await msg.reply_text(f"❌ Qalad: {e}")


async def cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    USER_HISTORY.pop(uid, None)
    USER_FLOW.pop(uid, None)
    await update.message.reply_text("🧹 Xusuustii sheekada AI waa la nadiifiyay. Su'aal, cod, PDF, ama sawir cusub soo dir!")


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    USER_FLOW.pop(update.effective_user.id, None)
    await update.message.reply_text("❌ Hawshii socotay waa la joojiyay.")


async def build_scores_report(uid):
    settings = await asyncio.to_thread(get_or_create_settings, uid)
    grades = await asyncio.to_thread(sb_request, "GET", "exam_grades", f"user_id=eq.{uid}&select=*")
    subjects = get_subjects()
    by_exam = {k: {} for k in EXAMS}
    for g in grades:
        if g["exam_type"] in by_exam:
            by_exam[g["exam_type"]][g["subject"]] = float(g["score"])

    overall = 0.0
    lines = ["📊 <b>Warbixinta Dhibcahaaga</b>\n"]
    for k, ex in EXAMS.items():
        s = sum(by_exam[k].values())
        overall += s
        emoji = "🔴😱" if s < ex["pass"] else ("🟡💪" if s <= ex["yellow_max"] else "🟢🏆")
        lines.append(f"{emoji} <b>{ex['label']}:</b> {s:.1f} / {ex['total_max']}")

    st_emoji = "🔴😱 Khatar" if overall < 600 else ("🟡💪 Dhexdhexaad" if overall <= 800 else "🟢🏆 Guul Weyn")
    goal = int(settings.get("goal_score") or 600)
    pass_rem = max(0.0, 600.0 - overall)
    goal_rem = max(0.0, goal - overall)

    sub_stats = []
    for sub in subjects:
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
        lines.append("\nℹ️ Fur Mini App-ka (📊 Dhibco) si aad u geliso dhibcahaaga dhabta ah.")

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


async def show_library_classes(msg):
    classes = get_classes()
    rows = [
        [InlineKeyboardButton(c, callback_data=f"lib_cls:{c}") for c in classes[i:i + 2]]
        for i in range(0, len(classes), 2)
    ]
    await msg.reply_text("📚 <b>PDF Library</b>\nDooro fasalkaaga:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows))


async def cmd_library(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_library_classes(update.message)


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


async def cmd_addpdf(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid != ADMIN_ID:
        return await update.message.reply_text("⛔ Amarkan maamulaha (Admin) oo keliya ayuu u furan yahay.")
    classes = get_classes()
    rows = [
        [InlineKeyboardButton(c, callback_data=f"add_cls:{c}") for c in classes[i:i + 2]]
        for i in range(0, len(classes), 2)
    ]
    await update.message.reply_text("👑 <b>Ku dar PDF Cusub</b>\n1) Dooro Fasalka:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows))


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
        ai_sum = await asyncio.to_thread(get_ai_usage_summary)

        text = (
            "📈 <b>Tirakoobka Bot-ka (Admin)</b>\n\n"
            f"👤 Ardayda diiwaangashan: <b>{len(users)}</b>\n"
            f"📓 E-Notes la kaydiyay: <b>{len(notes)}</b>\n"
            f"📊 Dhibco la geliyay: <b>{len(grades)}</b>\n"
            f"📚 PDF-yada Library-ga: <b>{len(pdfs)}</b>\n"
            f"📥 Codsiyo sugaya Approve: <b>{len(subs)}</b>\n"
            f"🤖 Isticmaalka AI maanta: <b>{ai_sum['global_today']} / {ai_sum['global_limit']}</b>"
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
    if data == "open_lang":
        return await cmd_lang(update, context)
    if data == "toggle_notify":
        return await cmd_notify(update, context)
    if data == "open_submit":
        return await cmd_submit(update, context)

    if data.startswith("set_mode:"):
        mode = data.split(":", 1)[1]
        if mode in MODES:
            await asyncio.to_thread(update_user_settings, uid, {"mode": mode})
            await query.edit_message_text(f"✅ Qaabka jawaabta waxaa loo beddelay: <b>{MODES[mode]}</b>", parse_mode="HTML")
        return

    if data.startswith("set_lang:"):
        lang = data.split(":", 1)[1]
        if lang in LANGUAGES:
            await asyncio.to_thread(update_user_settings, uid, {"language": lang})
            await query.edit_message_text(f"✅ Luuqadda AI waxaa loo beddelay: <b>{LANGUAGES[lang]}</b>", parse_mode="HTML")
        return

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
            await asyncio.to_thread(award_xp_and_streak, uid, 10, 0, True)
            await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Waa la kaydiyay (E-Notes)", callback_data="noop")]])
            )
        except Exception as e:
            await query.message.reply_text(f"❌ Kaydinta way fashilantay: {e}")
        return

    if data.startswith("lib_cls:"):
        cls = data.split(":", 1)[1]
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📖 Buugaagta (PDF)", callback_data=f"lib_cat:{cls}:book")],
            [InlineKeyboardButton("📝 Imtixaanno Hore", callback_data=f"lib_cat:{cls}:past_exam")],
        ])
        return await query.edit_message_text(f"📚 <b>{cls}</b> — Dooro qaybta:", parse_mode="HTML", reply_markup=kb)

    if data.startswith("lib_cat:"):
        _, cls, cat = data.split(":", 2)
        subjects = get_subjects()
        rows = [
            [InlineKeyboardButton(s, callback_data=f"lib_sub:{cls}:{cat}:{s}") for s in subjects[i:i + 2]]
            for i in range(0, len(subjects), 2)
        ]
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

    if data.startswith("add_cls:") and uid == ADMIN_ID:
        cls = data.split(":", 1)[1]
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📖 Buug Rasmi ah (PDF)", callback_data=f"add_cat:{cls}:book")],
            [InlineKeyboardButton("📝 Imtixaan Hore", callback_data=f"add_cat:{cls}:past_exam")],
        ])
        return await query.edit_message_text(f"👑 <b>{cls}</b> — 2) Dooro nooca:", parse_mode="HTML", reply_markup=kb)

    if data.startswith("add_cat:") and uid == ADMIN_ID:
        _, cls, cat = data.split(":", 2)
        subjects = get_subjects()
        rows = [
            [InlineKeyboardButton(s, callback_data=f"add_sub:{cls}:{cat}:{s}") for s in subjects[i:i + 2]]
            for i in range(0, len(subjects), 2)
        ]
        return await query.edit_message_text(f"👑 <b>{cls}</b> — 3) Dooro Maadada:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows))

    if data.startswith("add_sub:") and uid == ADMIN_ID:
        _, cls, cat, sub = data.split(":", 3)
        USER_FLOW[uid] = {"type": "addpdf", "class_name": cls, "category": cat, "subject": sub}
        return await query.edit_message_text(
            f"✅ Waxaad dooratay: <b>{cls} • {sub}</b> ({'Buug' if cat == 'book' else 'Imtixaan'}).\n\n"
            f"📎 <b>Hadda ii soo dir faylka PDF-ka</b> (cinwaan gaar ah waxaad ku qori kartaa Caption-ka).\n"
            f"<i>(Si aad u joojiso dir /cancel)</i>",
            parse_mode="HTML",
        )

    if data.startswith("del_pdf:") and uid == ADMIN_ID:
        pid = int(data.split(":", 1)[1])
        await asyncio.to_thread(sb_request, "DELETE", "pdf_library", f"id=eq.{pid}")
        return await query.edit_message_text(f"🗑️ PDF #{pid} waa laga tirtiray Library-ga.")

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
            sent_id = None
            if CHANNEL_ID:
                if sub["file_type"] == "photo":
                    sent = await context.bot.send_photo(chat_id=CHANNEL_ID, photo=sub["file_id"], caption=cap)
                else:
                    sent = await context.bot.send_document(chat_id=CHANNEL_ID, document=sub["file_id"], caption=cap)
                sent_id = sent.message_id

            created_pdf = await asyncio.to_thread(
                sb_request,
                "POST",
                "pdf_library",
                payload={
                    "class_name": sub["class_name"],
                    "subject": sub["subject"],
                    "category": category,
                    "title": sub["title"],
                    "channel_msg_id": sent_id,
                    "file_id": sub["file_id"],
                    "uploaded_by": sub["user_id"],
                },
                prefer="return=representation",
            )
            await asyncio.to_thread(sb_request, "PATCH", "pdf_submissions", f"id=eq.{sid}", payload={"status": "approved"})
            await query.edit_message_text(f"✅ Codsiga #{sid} waa la ansixiyay waxaana lagu daray Library-ga!")
            if created_pdf:
                notify_users_new_book(created_pdf[0])
            try:
                await context.bot.send_message(sub["user_id"], f"🎉 Mahadsanid! Faylkii aad soo dirtay ({sub['title']}) waa la ansixiyay waxaana lagu daray PDF Library-ga.")
            except Exception:
                pass
        except Exception as e:
            await query.message.reply_text(f"❌ Qalad ansixinta ah: {e}")


# ==================== SUBMISSION & UPLOAD HELPERS ====================
def parse_submission_caption(caption, default_title):
    classes = get_classes()
    subjects = get_subjects()
    cls, sub, title = classes[-1] if classes else "Form 4", "Guud", default_title
    if caption:
        parts = [p.strip() for p in caption.split("|") if p.strip()]
        if len(parts) >= 3:
            cls, sub, title = parts[0], parts[1], parts[2]
        elif len(parts) == 2:
            sub, title = parts[0], parts[1]
        elif len(parts) == 1:
            title = parts[0]
    for c in classes:
        if c.lower() in cls.lower():
            cls = c
            break
    for s in subjects:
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


# ==================== DOCUMENT, PHOTO, VOICE & TEXT HANDLERS ====================
async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    doc = update.message.document
    flow = USER_FLOW.get(uid)

    if uid == ADMIN_ID and flow and flow.get("type") == "addpdf":
        if not CHANNEL_ID:
            return await update.message.reply_text("❌ CHANNEL_ID lama dejin Render-ka.")
        cls, cat, sub = flow["class_name"], flow["category"], flow["subject"]
        title = (update.message.caption or "").strip() or (doc.file_name or f"{sub} {cls}").rsplit(".", 1)[0]
        try:
            copied = await context.bot.copy_message(
                chat_id=CHANNEL_ID,
                from_chat_id=update.effective_chat.id,
                message_id=update.message.message_id,
                caption=f"📚 {cls} • {sub} | {title}",
            )
            created_pdf = await asyncio.to_thread(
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
                prefer="return=representation",
            )
            USER_FLOW.pop(uid, None)
            if created_pdf:
                notify_users_new_book(created_pdf[0])
            await update.message.reply_text(
                f"✅ <b>PDF-kii waa lagu daray Library-ga!</b>\n🏫 {cls} • {sub}\n📄 {html.escape(title)}\n\nMid kale? Dir <b>/addpdf</b>.",
                parse_mode="HTML",
            )
        except Exception as e:
            await update.message.reply_text(f"❌ Qalad gelinta Channel-ka ah: {e}")
        return

    if flow and flow.get("type") == "submit":
        return await process_student_submission(update, context, doc.file_id, "document", doc.file_name or "Buug PDF")

    if (doc.mime_type or "").lower() == "application/pdf":
        if doc.file_size and doc.file_size > 10 * 1024 * 1024:
            return await update.message.reply_text("⚠️ PDF-kan wuu ka weyn yahay 10MB. Soo dir qayb ka yar, ama isticmaal /submit si Library-ga loogu daro.")
        if uid in ACTIVE_USERS:
            return await update.message.reply_text("⏳ Fadlan sug inta hawshii hore dhammaanayso!")
        ACTIVE_USERS.add(uid)
        wait_msg = await update.message.reply_text("📄 PDF-ka ayaan akhrinayaa oo Notes Af-Soomaali ah ka soo saarayaa...")
        try:
            settings = await asyncio.to_thread(get_or_create_settings, uid)
            tg_file = await context.bot.get_file(doc.file_id)
            pdf_bytes = bytes(await tg_file.download_as_bytearray())
            caption = (update.message.caption or "").strip()
            answer = await asyncio.to_thread(
                call_gemini, uid, caption, pdf_bytes, "application/pdf",
                settings.get("mode", "somali"), settings.get("language", "so"),
            )
            subject = extract_subject_from_answer(answer)
            title = caption[:70] if caption else f"PDF Notes: {(doc.file_name or subject)[:55]}"
            token = cache_answer_for_save(uid, subject, title, answer)
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("💾 Kaydi Notes (E-Notes)", callback_data=f"save_ans:{token}")]])
            await wait_msg.delete()
            await send_long_text(update.message, answer, reply_markup=kb)
        except Exception as e:
            await wait_msg.edit_text(f"❌ {e}")
        finally:
            ACTIVE_USERS.discard(uid)
        return

    if uid == ADMIN_ID:
        await update.message.reply_text("👑 Si aad PDF Library-ga ugu darto, horta dir <b>/addpdf</b>.", parse_mode="HTML")
    else:
        await update.message.reply_text("📤 Si aad buug/imtixaan u soo gudbiso, horta dir <b>/submit</b>.", parse_mode="HTML")


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    photo = update.message.photo[-1]
    flow = USER_FLOW.get(uid)

    if flow and flow.get("type") == "submit":
        return await process_student_submission(update, context, photo.file_id, "photo", "Sawir Cashar/Imtixaan")

    if uid in ACTIVE_USERS:
        return await update.message.reply_text("⏳ Fadlan sug inta jawaabtii hore dhammaanayso!")

    ACTIVE_USERS.add(uid)
    wait_msg = await update.message.reply_text("🔎 Sawirka shaqada guriga ayaan akhrinayaa oo xallinayaa...")
    try:
        settings = await asyncio.to_thread(get_or_create_settings, uid)
        tg_file = await context.bot.get_file(photo.file_id)
        img_bytes = bytes(await tg_file.download_as_bytearray())
        caption = (update.message.caption or "").strip()

        answer = await asyncio.to_thread(
            call_gemini, uid, caption, img_bytes, "image/jpeg",
            settings.get("mode", "balanced"), settings.get("language", "so"), True,
        )
        subject = extract_subject_from_answer(answer)
        title = caption[:70] if caption else f"{subject} — Xallinta Sawirka"
        token = cache_answer_for_save(uid, subject, title, answer)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("💾 Kaydi Jawaabta (E-Notes)", callback_data=f"save_ans:{token}")]])

        await wait_msg.delete()
        await send_long_text(update.message, answer, reply_markup=kb)
    except Exception as e:
        await wait_msg.edit_text(f"❌ {e}")
    finally:
        ACTIVE_USERS.discard(uid)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid in ACTIVE_USERS:
        return await update.message.reply_text("⏳ Fadlan sug inta jawaabtii hore dhammaanayso!")

    voice = update.message.voice or update.message.audio
    if not voice:
        return
    ACTIVE_USERS.add(uid)
    wait_msg = await update.message.reply_text("🎙️ Codkaaga ayaan dhegaysanayaa oo ka jawaabayaa...")
    try:
        settings = await asyncio.to_thread(get_or_create_settings, uid)
        tg_file = await context.bot.get_file(voice.file_id)
        audio_bytes = bytes(await tg_file.download_as_bytearray())
        mime = getattr(voice, "mime_type", None) or "audio/ogg"
        answer = await asyncio.to_thread(
            call_gemini, uid, "", audio_bytes, mime,
            settings.get("mode", "balanced"), settings.get("language", "so"),
        )
        subject = extract_subject_from_answer(answer)
        token = cache_answer_for_save(uid, subject, f"{subject} — Su'aal Cod ah", answer)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("💾 Kaydi Jawaabta (E-Notes)", callback_data=f"save_ans:{token}")]])

        await wait_msg.delete()
        await send_long_text(update.message, answer, reply_markup=kb)
    except Exception as e:
        await wait_msg.edit_text(f"❌ {e}")
    finally:
        ACTIVE_USERS.discard(uid)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    text = (update.message.text or "").strip()
    if not text:
        return

    low = text.lower()
    if any(w in low for w in ("pdf", "buug", "book", "imtixaan")):
        matched_sub = next((s for s in get_subjects() if s.lower() in low), None)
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
        answer = await asyncio.to_thread(
            call_gemini, uid, text, None, "image/jpeg",
            settings.get("mode", "balanced"), settings.get("language", "so"),
        )
        subject = extract_subject_from_answer(answer)
        token = cache_answer_for_save(uid, subject, text[:70], answer)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("💾 Kaydi Jawaabta (E-Notes)", callback_data=f"save_ans:{token}")]])

        await wait_msg.delete()
        await send_long_text(update.message, answer, reply_markup=kb)
    except Exception as e:
        await wait_msg.edit_text(f"❌ {e}")
    finally:
        ACTIVE_USERS.discard(uid)


# ==================== MAIN ENTRYPOINT ====================
def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN ma jiro!")

    threading.Thread(target=start_web_server, daemon=True).start()
    threading.Thread(target=notification_scheduler_loop, daemon=True).start()

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("mode", cmd_mode))
    app.add_handler(CommandHandler("lang", cmd_lang))
    app.add_handler(CommandHandler("notify", cmd_notify))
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
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Mahad AI E-Note & Grade v2 started!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
