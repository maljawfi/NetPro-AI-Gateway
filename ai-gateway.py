#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 NetPro AI Gateway contributors
# Part of NetPro AI Gateway — see LICENSE and NOTICE for attribution terms.
"""
NetPro AI Gateway v3.0 — بوابة ذكاء اصطناعي متكاملة: موجه مزودين متعددين + مستخدمون + دردشة + إدارة مشاريع.

هذا الملف هو البوابة الكلاسيكية (Python) وتحتوي أيضاً على لوحة التحكم المضمّنة (HTML/JS).
تشترك في ملف الإعدادات `gateway-config.json` مع محرك Rust (`edge-gateway/`).
مرخّص تحت MIT — انظر LICENSE وNOTICE.

نقطة وصول واحدة لـ Kilo Code:

    baseUrl:        http://127.0.0.1:8787/v1
    local_API_KEY:  anykey   (أو مفتاح مُهيّأ في gateway-config.json)
    api:            openai-completions

الميزات (v3.0):
  1. إدارة عدة مزودين (Base URL + API Key لكل مزود) عبر واجهة ويب.
  2. دمج كل الموديلات في /v1/models مع بادئة {provider_id}/{model}.
  3. توجيه طلبات المحادثة + streaming (SSE).
  4. [جديد] سلاسل الاحتياط والفشل التلقائي (Failover Chains).
  5. [جديد] لوحة تتبع الاستهلاك والتكلفة (/usage).
  6. [جديد] نقاط OpenAI الأخرى: /v1/embeddings, /v1/images/generations,
            /v1/audio/transcriptions, /v1/audio/speech.
  7. [جديد] مصادقة حقيقية (GATEWAY_API_KEY) + سجل طلبات (/logs).
  8. [جديد] إظهار/إخفاء الموديلات حسب حالة الاستجابة (health-based filtering).
  9. [جديد] استيراد/تصدير الإعدادات عبر /api/export و /api/import.
  10. [جديد v3.0] نظام مستخدمين متعدد (Users): حسابات بأدوار (admin / user) مع
        مصادقة منفصلة عن مفتاح البوابة، وصلاحيات لكل دور.
  11. [جديد v3.0] واجهة دردشة كاملة (Chat): محادثات متعددة، حفظ التاريخ،
        دعم streaming، اختيار الموديل وضبط المعاملات.
  12. [جديد v3.0] إدارة المشاريع (Projects): رفع ملفات، تنظيمها في مشاريع،
        وعرض محتوى الملفات النصية مباشرة من المتصفح.
  13. [جديد v3.0] حماية الأمان من الواجهة: مفتاح API يُرفق تلقائيًا مع كل
        طلبات اللوحة (sessionStorage)، وبانر تنبيهي عند الحاجة.

التشغيل:  python ai-gateway.py
"""

import http.server
import socketserver
import urllib.request
import urllib.parse
import urllib.error
import http.client
import json
import os
import sys
import re
import datetime
import threading
import time
import ssl
import uuid
import hashlib
import hmac
import csv
import io
import ipaddress
import argparse
from collections import deque, defaultdict

HOST = os.environ.get("GATEWAY_HOST", "127.0.0.1")
PORT = int(os.environ.get("GATEWAY_PORT", "8787"))
_START_TIME = time.time()
_BASE_DIR = os.path.abspath(os.environ.get("NETPRO_DATA_DIR") or os.path.dirname(os.path.abspath(__file__)))
os.makedirs(_BASE_DIR, exist_ok=True)
_DESKTOP_TOKEN = os.environ.get("NETPRO_SUPERVISOR_TOKEN", "")
CONFIG_FILE = os.path.join(_BASE_DIR, "gateway-config.json")
LOG_FILE = os.path.join(_BASE_DIR, "gateway-requests.log")
USAGE_FILE = os.path.join(_BASE_DIR, "gateway-usage.json")
# [جديد v3.0] ملفات المستخدمين والدردشة والمشاريع
USERS_FILE = os.path.join(_BASE_DIR, "gateway-users.json")
CHATS_FILE = os.path.join(_BASE_DIR, "gateway-chats.json")
PROJECTS_DIR = os.path.join(_BASE_DIR, "gateway-projects")
MEMORY_FILE = os.path.join(_BASE_DIR, "gateway-memory.json")
DEFAULT_LOCAL_API_KEY = "anykey"

_config_lock = threading.RLock()
_log_lock = threading.Lock()
_usage_lock = threading.RLock()
_health_lock = threading.RLock()
# [جديد v3.0] أقفال للمتاجر الجديدة
_users_lock = threading.RLock()
_chats_lock = threading.RLock()
_projects_lock = threading.RLock()
_memory_lock = threading.RLock()
_user_sessions = {}  # token -> {username, role, created, lastAccess, ip}
USER_SESSION_TTL = 8 * 3600  # 8 ساعات

# عدد سجلات الطلبات التي نحتفظ بها في الذاكرة (آخر N طلب)
LOG_BUFFER_SIZE = 500

# ============================================================
#  التكوين: البنية
# ============================================================
# gateway-config.json:
# {
#   "providers": [
#     {"id":"alpha","name":"Alpha","baseUrl":"http://...","apiKey":"sk-..."},
#     ...
#   ],
#   "chains": [
#     {"alias":"fast","members":["deepseek/deepseek-chat","qwen/qwen-turbo"]},
#     ...
#   ],
#   "hiddenModels": ["provider/model", ...],   # موديلات يخفيها المستخدم يدويًا
#   "auth": {"gatewayApiKey": ""}              # فارغ = يقبل anykey
# }
# gateway-usage.json: {"perModel": {key:{calls,tokensIn,tokensOut,cost}}, "events":[...]}

def load_config():
    """يحمّل gateway-config.json مع قيم افتراضية آمنة؛ يُرحّل التكوين تلقائياً
    إلى مجلد البيانات المخصص (NETPRO_DATA_DIR) عند غيابه."""
    if not os.path.exists(CONFIG_FILE):
        # ترحيل تلقائي: إذا كان مجلد البيانات مخصصاً (مثل سطح المكتب)، نبحث عن التكوين الأصلي
        for candidate in [
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "gateway-config.json"),
            os.path.join(os.getcwd(), "gateway-config.json"),
        ]:
            if os.path.abspath(candidate) != os.path.abspath(CONFIG_FILE) and os.path.exists(candidate):
                try:
                    import shutil
                    shutil.copy2(candidate, CONFIG_FILE)
                    break
                except Exception:
                    pass
    if not os.path.exists(CONFIG_FILE):
        return {"providers": [], "chains": [], "hiddenModels": [], "auth": {}}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
            if not isinstance(cfg, dict):
                return _default_config()
            cfg.setdefault("providers", [])
            cfg.setdefault("chains", [])
            cfg.setdefault("hiddenModels", [])
            cfg.setdefault("aliases", {})
            cfg.setdefault("auth", {})
            return cfg
    except Exception:
        return _default_config()


def _default_config():
    return {"providers": [], "chains": [], "hiddenModels": [], "aliases": {}, "auth": {}}


def save_config(cfg):
    """كتابة ذرية آمنة للتكوين: ملف مؤقت ثم os.replace لمنع التلف عند الانقطاع."""
    with _config_lock:
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)


def get_providers():
    return load_config().get("providers", [])


def set_providers(providers):
    cfg = load_config()
    cfg["providers"] = providers
    save_config(cfg)


def get_chains():
    return load_config().get("chains", [])


def set_chains(chains):
    cfg = load_config()
    cfg["chains"] = chains
    save_config(cfg)


def get_hidden_models():
    return load_config().get("hiddenModels", [])


def set_hidden_models(hidden):
    cfg = load_config()
    cfg["hiddenModels"] = sorted(set(hidden))
    save_config(cfg)


def get_gateway_api_key():
    """مفتاح البوابة المُهيّأ. إن كان فارغًا، تُقبل أي قيمة (وضع anykey)."""
    auth = load_config().get("auth", {})
    return (auth.get("gatewayApiKey") or "").strip()


def find_provider(pid):
    for p in get_providers():
        if p.get("id") == pid:
            return p
    return None


def slugify(text):
    s = re.sub(r"[^A-Za-z0-9]+", "-", str(text)).strip("-").lower()
    return s or ("p" + uuid.uuid4().hex[:6])


def unique_id(base, existing_ids=None):
    """يُرجع معرّفًا فريدًا مشتقًا من base. إن لم تُمرَّر قائمة معرّفات موجودة،
    تُقارن ضد معرّفات المزودين (السلوك القديم). للمشاريع/المحادثات/المستخدمين
    يجب تمرير معرّفاتها الخاصة وإلا وقعت الكل على نفس المعرّف (proj/chat/user)."""
    if existing_ids is None:
        existing_ids = {p["id"] for p in get_providers()}
    if base not in existing_ids:
        return base
    i = 2
    while f"{base}-{i}" in existing_ids:
        i += 1
    return f"{base}-{i}"


# ============================================================
#  المصادقة
# ============================================================
def check_auth(auth_header):
    """التحقق من مفتاح البوابة. يُرجع True إذا سُمح بالطلب."""
    key = get_gateway_api_key()
    # إن لم يُهيّأ مفتاح، نقبل أي قيمة (وضع anykey الافتراضي)
    if not key:
        return True
    if not auth_header:
        return False
    # ندعم: Bearer <key>  و  <key>  مباشرة
    token = auth_header
    if token.lower().startswith("bearer "):
        token = token[len("bearer "):].strip()
    return hmac.compare_digest(token, key)


# ============================================================
#  [أمن] طبقة الحماية: IP allowlist + Rate limiting + حظر الزواحف + جلسات الإدارة
# ============================================================

# ----- قائمة IP المسموح بها -----
def get_security_config():
    """يقرأ قسم الأمن من الإعدادات. قيم افتراضية آمنة."""
    cfg = load_config()
    sec = cfg.get("security", {})
    sec.setdefault("allowlist", [])          # [] = السماح للجميع؛ ["192.168.1.0/24", "10.0.0.5"] = حصر
    sec.setdefault("rateLimitPerMin", 0)     # 0 = غير محدود
    sec.setdefault("blockCrawlers", True)    # حظر Shodan/ZoomEye/Censys/زواحف البحث
    sec.setdefault("adminUsername", "")       # فارغ = تسجيل دخول معطّل (يستخدم مفتاح API فقط)
    sec.setdefault("adminPasswordHash", "")  # bcrypt-like hash؛ فارغ = غير مُهيّأ
    sec.setdefault("adminEnabled", False)    # هل تفعّل تسجيل الدخول للوحة الإدارة؟
    # ترويسات الوكيل (X-Forwarded-For) لا تُوثق إلا عند التفعيل الصريح —
    # افتراضيًا معطّل لأن العميل يستطيع تزويرها لتجاوز قائمة IP وتحديد المعدل.
    sec.setdefault("trustProxyHeaders", False)
    return sec


def set_security_config(updates):
    """يحدّث قسم الأمن ويحفظه."""
    cfg = load_config()
    cfg.setdefault("security", {})
    for k, v in updates.items():
        if k in ("allowlist",):
            cfg["security"][k] = [str(s).strip() for s in v if str(s).strip()]
        elif k in ("rateLimitPerMin",):
            cfg["security"][k] = int(v) if v is not None else 0
        elif k in ("blockCrawlers", "adminEnabled", "trustProxyHeaders"):
            cfg["security"][k] = bool(v)
        else:
            cfg["security"][k] = str(v) if v is not None else ""
    save_config(cfg)


def _ip_in_cidr(ip, cidr):
    """هل IP ضمن شبكة CIDR (مثل 192.168.1.0/24) أو يطابق IP واحد؟"""
    if ip == cidr:
        return True
    if "/" not in cidr:
        return False
    try:
        import ipaddress
        return ipaddress.ip_address(ip) in ipaddress.ip_network(cidr, strict=False)
    except Exception:
        return False


def is_ip_allowed(ip):
    """هل يُسمح لهذا الـ IP بالوصول؟ إن كانت قائمة السماح فارغة، الكل مسموح."""
    sec = get_security_config()
    allowlist = sec.get("allowlist", [])
    if not allowlist:
        return True
    for entry in allowlist:
        if _ip_in_cidr(ip, entry):
            return True
    return False


# ----- تحديد معدل الطلبات (Rate Limiting) لكل IP -----
_rate_buckets = defaultdict(lambda: deque())  # ip -> deque of timestamps
_rate_lock = threading.Lock()


def rate_limit_check(ip):
    """هل يُسمح لهذا الطلب أم يجب رفضه (429)؟ يُرجع (allowed, retry_after_s)."""
    sec = get_security_config()
    limit = int(sec.get("rateLimitPerMin", 0))
    if limit <= 0:
        return True, 0
    now = time.time()
    window = 60.0
    with _rate_lock:
        bucket = _rate_buckets[ip]
        # أزل الطوابع الأقدم من النافذة
        cutoff = now - window
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            # احسب زمن الانتظار حتى أقدم طلب يخرج من النافذة
            retry_after = int(bucket[0] + window - now) + 1
            return False, max(1, retry_after)
        bucket.append(now)
    return True, 0


# ----- حظر زواحف البحث (Shodan / ZoomEye / Censys / ...) -----
CRAWLER_PATTERNS = [
    "shodan", "zoomeye", "censys", "quake", "fofa", "binaryedge",
    "netlytic", "stretchoid", "meroun", "shadowserver", "cybergreen",
    "internet-census", "zgrab", "nmap", "masscan", "nikto", "dirbuster",
    "sqlmap", "wpscan", "acunetix", "nessus", "openvas",
]
# ترويسات تُشير لزاحف بحث أو فاحص أمني
CRAWLER_HEADER_HINTS = ["x-shodan", "x-zoomeye", "x-censys"]


def is_crawler(user_agent, headers_dict):
    """هل هذا الطلب من زاحف بحث / فاحص أمني؟"""
    if not user_agent:
        return False
    ua_lower = user_agent.lower()
    for pat in CRAWLER_PATTERNS:
        if pat in ua_lower:
            return True
    # ترويسات خاصة بزواحف البحث
    for h_key, h_val in headers_dict.items():
        for hint in CRAWLER_HEADER_HINTS:
            if hint in h_key.lower():
                return True
    # بادئات شائعة لأدوات الفحص
    for prefix in ("python-requests/", "curl/", "go-http-client", "scrapy", "httpx"):
        if ua_lower.startswith(prefix):
            # استثناء: Kilo Code و CLI المسموح
            if "kilo" in ua_lower or "aigateway" in ua_lower:
                continue
            # نسمح لـ curl/requests لكن نتحقق أكثر: إن كان وحدها بدون مفتاح → قابل للحظر
            # هنا نعتمد: فقط نُبلغ بأنه "آلي" لكن لا نحظر تلقائيًا — الحظر يتم بناءً على blockCrawlers
            return True
    return False


# ----- جلسات الإدارة (admin sessions) -----
_admin_sessions = {}  # session_token -> {created, lastAccess, ip}
_admin_sessions_lock = threading.RLock()
SESSION_TTL = 8 * 3600  # 8 ساعات


def create_admin_session(ip):
    """ينشئ جلسة إدارة ويُرجع الـ token."""
    token = uuid.uuid4().hex + uuid.uuid4().hex  # 64 حرفًا عشوائيًا
    with _admin_sessions_lock:
        # نُنظّف الجلسات المنتهية أولًا
        now = time.time()
        for t in list(_admin_sessions.keys()):
            if now - _admin_sessions[t]["lastAccess"] > SESSION_TTL:
                del _admin_sessions[t]
        _admin_sessions[token] = {"created": now, "lastAccess": now, "ip": ip}
    return token


def validate_admin_session(token):
    """هل الجلسة صالحة؟ يُحدّث آخر وصول."""
    if not token:
        return False
    with _admin_sessions_lock:
        s = _admin_sessions.get(token)
        if not s:
            return False
        now = time.time()
        if now - s["lastAccess"] > SESSION_TTL:
            del _admin_sessions[token]
            return False
        s["lastAccess"] = now
        return True


def revoke_admin_session(token):
    """يُنهي جلسة إدارة."""
    with _admin_sessions_lock:
        _admin_sessions.pop(token, None)


def revoke_all_admin_sessions():
    """يُنهي كل جلسات الإدارة (إجبار إعادة الدخول)."""
    with _admin_sessions_lock:
        _admin_sessions.clear()


def hash_password(password, salt=None):
    """هاش كلمة المرور باستخدام PBKDF2-HMAC-SHA256 (مدمج في بايثون، لا يحتاج مكتبات)."""
    if not password:
        return ""
    if salt is None:
        salt = uuid.uuid4().hex[:16].encode("utf-8")
    elif isinstance(salt, str):
        salt = salt.encode("utf-8")
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100000, dklen=32)
    return "pbkdf2$100000$" + salt.decode("utf-8") + "$" + dk.hex()


def verify_password(password, stored):
    """يتحقق من كلمة المرور مقابل الهاش المخزّن."""
    if not stored or not password:
        return False
    try:
        parts = stored.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2":
            return False
        iterations = int(parts[1])
        salt = parts[2].encode("utf-8")
        expected = parts[3]
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
        return hmac.compare_digest(dk.hex(), expected)
    except Exception:
        return False


# ===== [جديد v3.0] نظام المستخدمين المتعدد =====

def load_users():
    """تحميل قائمة المستخدمين من gateway-users.json. الصيغة:
    [{"id", "username", "passwordHash", "role": "admin"|"user", "displayName", "createdAt", "active"}]
    """
    with _users_lock:
        if not os.path.exists(USERS_FILE):
            return []
        try:
            with open(USERS_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
            return []
        except Exception:
            return []


def save_users(users):
    """حفظ قائمة المستخدمين ذريًا."""
    with _users_lock:
        tmp = USERS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(users, f, ensure_ascii=False, indent=2)
        os.replace(tmp, USERS_FILE)


def find_user_by_username(username):
    """البحث عن مستخدم باسم المستخدم (case-insensitive)."""
    if not username:
        return None
    uname = username.strip().lower()
    for u in load_users():
        if u.get("username", "").lower() == uname:
            return u
    return None


def find_user_by_id(user_id):
    """البحث عن مستخدم بالمعرّف."""
    for u in load_users():
        if u.get("id") == user_id:
            return u
    return None


def ensure_default_admin():
    """إنشاء حساب admin افتراضي إذا لم يوجد أي مستخدم. الافتراضي: admin / admin123."""
    users = load_users()
    if users:
        return
    default_users = [{
        "id": unique_id("user"),
        "username": "admin",
        "passwordHash": hash_password("admin123"),
        "role": "admin",
        "displayName": "المدير",
        "createdAt": int(time.time()),
        "active": True,
    }]
    save_users(default_users)


def create_user_session(username, role, ip):
    """إنشاء جلسة مستخدم وإرجاع التوكِن."""
    token = uuid.uuid4().hex + uuid.uuid4().hex
    with _users_lock:
        _user_sessions[token] = {
            "username": username,
            "role": role,
            "created": time.time(),
            "lastAccess": time.time(),
            "ip": ip or "",
        }
    return token


def validate_user_session(token):
    """التحقق من صلاحية جلسة مستخدم. يُحدّث lastAccess ويرجع {username, role} أو None."""
    if not token:
        return None
    with _users_lock:
        sess = _user_sessions.get(token)
        if not sess:
            return None
        now = time.time()
        if now - sess["created"] > USER_SESSION_TTL:
            _user_sessions.pop(token, None)
            return None
        sess["lastAccess"] = now
        # تحقق أن المستخدم ما زال نشطًا
        u = find_user_by_username(sess["username"])
        if not u or not u.get("active", True):
            _user_sessions.pop(token, None)
            return None
        return {"username": sess["username"], "role": sess["role"], "user_id": u["id"]}


def revoke_user_session(token):
    """إنهاء جلسة مستخدم."""
    with _users_lock:
        _user_sessions.pop(token, None)


def get_user_session_from_cookie(cookie_header):
    """استخراج جلسة المستخدم من كوكي gw_user_session."""
    if not cookie_header:
        return None
    token = None
    for part in cookie_header.split(";"):
        kv = part.strip().split("=", 1)
        if len(kv) == 2 and kv[0].strip() == "gw_user_session":
            token = kv[1].strip()
            break
    return validate_user_session(token) if token else None


def public_user(u):
    """نسخة آمنة من بيانات المستخدم (بدون الهاش)."""
    return {
        "id": u.get("id"),
        "username": u.get("username"),
        "role": u.get("role", "user"),
        "displayName": u.get("displayName", ""),
        "createdAt": u.get("createdAt"),
        "active": u.get("active", True),
    }


# ===== [جديد v3.0] تخزين الدردشة والمشاريع =====

def load_memories():
    with _memory_lock:
        if not os.path.exists(MEMORY_FILE):
            return []
        try:
            with open(MEMORY_FILE, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []


def save_memories(memories):
    with _memory_lock:
        tmp = MEMORY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(memories, f, ensure_ascii=False, indent=2)
        os.replace(tmp, MEMORY_FILE)


def get_active_memory_prompt():
    """تجهيز سياق الذاكرة الدائمة لإدراجه في تعليمات المساعد."""
    memories = load_memories()
    active = [m["text"] for m in memories if m.get("enabled", True) and m.get("text")]
    if not active:
        return ""
    return "\n\n[ذاكرة المساعد المستمرة - Long-Term Memory]:\n" + "\n".join(f"- {text}" for text in active)


# ============================================================
#  [جديد] مهارات وأدوات الوكيل الذكي (Agent Tools / OpenClaw Skills)
# ============================================================
AGENT_TOOLS_MANIFEST = [
    {
        "name": "calculator",
        "description": "حساب العمليات الحسابية والرياضية بدقة. أرسل التعبير الحسابي في expression.",
        "parameters": {
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "التعبير الرياضي، مثل: (15 * 8450) / 100"}
            },
            "required": ["expression"]
        }
    },
    {
        "name": "datetime",
        "description": "جلب التاريخ والوقت واليوم الحالي في النظام المحلي.",
        "parameters": {"type": "object", "properties": {}}
    },
    {
        "name": "system_stats",
        "description": "معلومات سريعة عن منصة النظام وعدد المزودين المتاحين ومدة تشغيل البوابة.",
        "parameters": {"type": "object", "properties": {}}
    },
    {
        "name": "web_fetch",
        "description": "جلب محتوى صفحة ويب أو قراءة عنوانها ونصها الأولي عبر رابط URL.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "رابط الصفحة الكامل http أو https"}
            },
            "required": ["url"]
        }
    }
]


def execute_agent_tool(tool_name, args):
    """تنفيذ مهارات وأدوات الوكيل الذكي محليًا (مثل OpenClaw)."""
    if tool_name == "calculator":
        expr = str(args.get("expression") or "").strip()
        allowed = set("0123456789+-*/()., %^")
        if not expr or any(c not in allowed for c in expr):
            return {"error": "تعبير حسابي غير صالح أو يحتوي رموزًا غير مسموحة."}
        try:
            safe_expr = expr.replace("^", "**")
            result = eval(safe_expr, {"__builtins__": None}, {})
            return {"expression": expr, "result": result}
        except Exception as e:
            return {"error": f"خطأ في الحساب: {e}"}

    elif tool_name == "datetime":
        now = datetime.datetime.now()
        return {
            "iso": now.isoformat(),
            "formatted": now.strftime("%Y-%m-%d %H:%M:%S"),
            "day": now.strftime("%A"),
            "timezone": time.tzname[0] if time.tzname else "Local",
        }

    elif tool_name == "system_stats":
        return {
            "platform": sys.platform,
            "python_version": sys.version.split()[0],
            "providers_count": len(get_providers()),
            "models_count": len(get_merged_models()),
            "uptime_seconds": int(time.time() - _START_TIME),
        }

    elif tool_name == "web_fetch":
        url = str(args.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"error": "رابط غير صالح. يجب أن يبدأ بـ http:// أو https://"}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "NetPro-AI-Gateway/3.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read(16384).decode("utf-8", errors="replace")
                m = re.search(r"<title>(.*?)</title>", raw, re.IGNORECASE | re.DOTALL)
                title = m.group(1).strip() if m else ""
                clean_text = re.sub(r"<[^>]+>", " ", raw)
                clean_text = " ".join(clean_text.split())[:1200]
                return {"url": url, "status": resp.status, "title": title, "preview": clean_text}
        except Exception as e:
            return {"error": f"تعذر جلب الرابط: {e}"}

    return {"error": f"أداة غير معروفة: {tool_name}"}


def parse_and_run_tool_call(reply_text):
    """استخراج وتنفيذ استدعاء الأداة من رد الموديل إن وُجد (ReAct Tool Execution)."""
    m = re.search(r"\[TOOL_CALL:\s*([a-zA-Z0-9_]+)\s*\((.*?)\)\]", reply_text, re.DOTALL)
    if not m:
        return None, None, None
    tool_name = m.group(1).strip()
    raw_args = m.group(2).strip()
    args = {}
    for arg_match in re.finditer(r'([a-zA-Z0-9_]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^,\s\)]+))', raw_args):
        k = arg_match.group(1)
        v = arg_match.group(2) or arg_match.group(3) or arg_match.group(4)
        args[k] = v
    res = execute_agent_tool(tool_name, args)
    return tool_name, args, res


def _chat_file_for_user(user_id):
    """ملف محادثات المستخدم. نمط: gateway-chats-<userid>.json"""
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", user_id or "anon")
    return os.path.join(_BASE_DIR, "gateway-chats-" + safe_id + ".json")


def load_chats(user_id):
    with _chats_lock:
        path = _chat_file_for_user(user_id)
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []


def save_chats(user_id, chats):
    with _chats_lock:
        path = _chat_file_for_user(user_id)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(chats, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def _projects_file_for_user(user_id):
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", user_id or "anon")
    return os.path.join(_BASE_DIR, "gateway-projects-" + safe_id + ".json")


def load_projects(user_id):
    with _projects_lock:
        path = _projects_file_for_user(user_id)
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []


def save_projects(user_id, projects):
    with _projects_lock:
        path = _projects_file_for_user(user_id)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(projects, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def all_project_ids():
    """كل معرّفات المشاريع عبر كل المستخدمين + أسماء مجلدات gateway-projects الموجودة.
    مجلد الملفات مشترك عام (PROJECTS_DIR/<id>) لذا يجب أن يكون المعرّف فريدًا عالميًا
    وليس فريدًا لكل مستخدم فقط — وإلا شارك مستخدمان نفس المجلد."""
    ids = set()
    try:
        for name in os.listdir(_BASE_DIR):
            if name.startswith("gateway-projects-") and name.endswith(".json"):
                try:
                    with open(os.path.join(_BASE_DIR, name), encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, list):
                        ids.update(str(p.get("id")) for p in data if isinstance(p, dict) and p.get("id"))
                except Exception:
                    pass
    except Exception:
        pass
    try:
        if os.path.isdir(PROJECTS_DIR):
            ids.update(os.listdir(PROJECTS_DIR))
    except Exception:
        pass
    return ids


# ----- ترويسات الأمان -----
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-XSS-Protection": "1; mode=block",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


def _parse_cli_args():
    """تحليل وسائط سطر الأوامر لتجاوز HOST/PORT."""
    import argparse
    parser = argparse.ArgumentParser(description="NetPro AI Gateway — بوابة ذكاء اصطناعي متكاملة")
    parser.add_argument("--host", default=None, help="عنوان الربط (افتراضي: 127.0.0.1، استخدم 0.0.0.0 للشبكة المحلية)")
    parser.add_argument("--port", type=int, default=None, help="المنفذ (افتراضي: 8787)")
    parser.add_argument("--bind", default=None, help="مرادف لـ --host")
    return parser.parse_args()


# ============================================================
#  جدول أسعار تقريبي لكل موديل (USD لكل 1K رمز)
#  يستخدم فقط للعرض في لوحة الاستهلاك — يمكن تعديله.
# ============================================================
DEFAULT_PRICING = {
    # OpenAI
    "gpt-4o": {"in": 0.0025, "out": 0.010},
    "gpt-4o-mini": {"in": 0.000150, "out": 0.000600},
    "gpt-4-turbo": {"in": 0.010, "out": 0.030},
    "gpt-3.5-turbo": {"in": 0.000500, "out": 0.001500},
    # DeepSeek
    "deepseek-chat": {"in": 0.000140, "out": 0.000280},
    "deepseek-coder": {"in": 0.000140, "out": 0.000280},
    "deepseek-reasoner": {"in": 0.000550, "out": 0.002190},
    # Z.ai / GLM
    "glm-4-plus": {"in": 0.003600, "out": 0.014400},
    "glm-4-flash": {"in": 0.0, "out": 0.0},
    "glm-4-air": {"in": 0.000014, "out": 0.000014},
    # Qwen / DashScope
    "qwen-turbo": {"in": 0.000300, "out": 0.000600},
    "qwen-plus": {"in": 0.000400, "out": 0.001200},
    "qwen-max": {"in": 0.002400, "out": 0.009600},
    # Anthropic
    "claude-3-5-sonnet": {"in": 0.003, "out": 0.015},
    "claude-3-haiku": {"in": 0.000250, "out": 0.001250},
    # Gemini
    "gemini-1.5-pro": {"in": 0.001250, "out": 0.005},
    "gemini-1.5-flash": {"in": 0.0000375, "out": 0.00015},
    # Groq (سريع ورخيص جدًا)
    "llama-3.3-70b-versatile": {"in": 0.00059, "out": 0.00079},
    "llama-3.1-8b-instant": {"in": 0.00005, "out": 0.00008},
}

# محاولة مطابقة غامضة: آخر شريحة من اسم الموديل
def get_price(model_name):
    """يُرجع (price_in, price_out) لكل 1K رمز، أو (0,0) إن لم يُعرف."""
    if not model_name:
        return 0.0, 0.0
    # نأخذ الجزء بعد آخر "/" لو وُجد (الموديل الأصلي)
    base = model_name.rsplit("/", 1)[-1]
    # مطابقة دقيقة أولاً
    if base in DEFAULT_PRICING:
        p = DEFAULT_PRICING[base]
        return p["in"], p["out"]
    # مطابقة غامضة: نبحث عن أي مفتاح يُطابق بداية base
    for key, p in DEFAULT_PRICING.items():
        if base.startswith(key) or key.startswith(base[:12]):
            return p["in"], p["out"]
    return 0.0, 0.0


# ============================================================
#  اتصال upstream
# ============================================================
def normalize_base_url(url):
    return url.rstrip("/")


def build_upstream_url(base_url, path):
    return normalize_base_url(base_url) + path


def provider_auth_headers(api_key, auth_style="bearer"):
    """ترويسات المصادقة للمزود حسب أسلوبه:
    bearer (افتراضي: Authorization: Bearer)، api_key (ترويسة API_KEY كما في Manus)،
    x_api_key (ترويسة X-API-Key كما في Anthropic وبعض المزودين)."""
    if auth_style == "api_key":
        return {"API_KEY": api_key}
    if auth_style == "x_api_key":
        return {"X-API-Key": api_key}
    return {"Authorization": "Bearer " + api_key}


def upstream_request(base_url, path, method="GET", api_key=None, body=None, headers=None, timeout=120, auth_style="bearer"):
    """تنفيذ طلب HTTP متزامن إلى مزود upstream وإرجاع (status, headers, body).
    يحوّل استجابات HTTPError إلى نتيجة عادية بدل رفع استثناء."""
    url = build_upstream_url(base_url, path)
    req = urllib.request.Request(url, data=body, method=method)
    if api_key:
        for hk, hv in provider_auth_headers(api_key, auth_style).items():
            req.add_header(hk, hv)
    req.add_header("Accept", "application/json")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if headers:
        for k, v in headers.items():
            req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers) if e.headers else {}, e.read()
    except urllib.error.URLError as e:
        return 502, {}, json.dumps({"error": {"message": "Upstream connection failed: " + str(e.reason)}}).encode()
    except Exception as e:
        return 500, {}, json.dumps({"error": {"message": "Proxy error: " + str(e)}}).encode()


# ============================================================
#  [جديد] دعم مزودي المهام (Task-based) — Manus
# ============================================================
# Manus ليست متوافقة مع OpenAI: تُنشئ "مهمة" عبر POST /v1/tasks بترويسة API_KEY
# ثم تُستطلع حتى الاكتمال. المحوّل هنا يلفّها بصيغة OpenAI chat/completions
# (وإنشاء الـ SSE المحاكى عند طلب streaming).
# ملاحظة بروكسي: urllib يحترم HTTPS_PROXY/HTTP_PROXY — عيّنه إن كانت الشبكة محجوبة.
MANUS_MODELS = ["manus-1.6", "manus-1.6-lite", "manus-1.6-max"]
MANUS_TASK_TIMEOUT = 600.0   # حد أقصى لانتظار اكتمال المهمة (ثوانٍ)
MANUS_POLL_INTERVAL = 2.0

MANUS_DONE_STATES = {"finished", "completed", "success", "succeeded", "done", "complete"}
MANUS_FAIL_STATES = {"failed", "error", "cancelled", "canceled", "stopped"}


def _manus_prompt_from_messages(messages):
    """يحوّل رسائل OpenAI إلى نص prompt واحد مناسب للمهمة."""
    parts = []
    for m in messages or []:
        role = (m.get("role") or "user").lower()
        content = m.get("content", "")
        if isinstance(content, list):  # رسائل متعددة الوسائط — نأخذ الأجزاء النصية
            content = " ".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
        content = str(content)
        if role == "system":
            parts.append("[System]\n" + content)
        elif role == "assistant":
            parts.append("[Previous assistant reply]\n" + content)
        else:
            parts.append(content)
    return "\n\n".join(parts).strip()


def _manus_extract_text(obj, depth=0):
    """استخراج نص الناتج من كائن مهمة/رسالة — يجرب أسماء الحقول الشائعة
    لأن شكل الاستجابة لم يُتحقق منه مباشرة (الشبكة محجوبة محليًا)."""
    if depth > 10 or obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, list):
        for item in obj:
            t = _manus_extract_text(item, depth + 1)
            if t:
                return t
        return ""
    if isinstance(obj, dict):
        for key in ("output", "result", "text", "content", "message", "finalMessage", "answer", "delta"):
            if key in obj:
                t = _manus_extract_text(obj[key], depth + 1)
                if t:
                    return t
        return ""
    return ""


def manus_chat_complete(provider, model, body):
    """محادثة عبر Manus: POST /v1/tasks ثم polling GET /v1/tasks/{id} حتى الاكتمال.
    يُرجع (status, resp_body_bytes, error_msg أو None)."""
    base = (provider.get("baseUrl") or "https://api.manus.ai").rstrip("/")
    pool_key, pool_idx = pick_provider_key(provider)
    api_key = pool_key or provider.get("apiKey", "")
    auth_style = provider.get("authStyle", "api_key")
    prompt = _manus_prompt_from_messages(body.get("messages", []))
    payload = {"prompt": prompt[:120000], "model": model}
    st, _, resp = upstream_request(base, "/v1/tasks", method="POST",
                                   api_key=api_key, auth_style=auth_style,
                                   body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), timeout=60)
    mark_key_result(provider, pool_idx, st in (200, 201))
    if st not in (200, 201):
        # التقاط استجابة Manus الفعلية لتسهيل التشخيص
        upstream_text = resp.decode("utf-8", errors="replace") if resp else ""
        log_request({"type": "chat", "provider": provider.get("id", "manus"), "model": model,
                     "status": st, "latencyMs": 0, "ok": False, "stream": False,
                     "error": f"create task HTTP {st}: {upstream_text[:200]}"})
        err_json = json.dumps({"error": {"message": f"Manus create task failed (HTTP {st}): {upstream_text}"}}, ensure_ascii=False).encode("utf-8")
        return st, err_json, f"create task failed: HTTP {st}"
    try:
        created = json.loads(resp)
    except Exception:
        return 502, json.dumps({"error": {"message": "Manus: استجابة إنشاء المهمة ليست JSON صالحًا: " + (resp.decode('utf-8', errors='replace')[:200] if resp else "")}}).encode("utf-8"), "bad json"
    task = created.get("data") if isinstance(created.get("data"), dict) else created
    task_id = (task.get("id") or task.get("taskId") or task.get("task_id")
               or created.get("taskId") or created.get("task_id"))
    if not task_id:
        upstream_text = resp.decode("utf-8", errors="replace") if resp else ""
        return 502, json.dumps({"error": {"message": "Manus: لم تُرجع الاستجابة معرّف المهمة (up: " + upstream_text[:200] + ")"}}).encode("utf-8"), "no task id"
    deadline = time.time() + MANUS_TASK_TIMEOUT
    final_task = None
    poll_err = None
    while time.time() < deadline:
        time.sleep(MANUS_POLL_INTERVAL)
        pst, _, pbody = upstream_request(base, "/v1/tasks/" + str(task_id), method="GET",
                                         api_key=api_key, auth_style=auth_style, timeout=30)
        if pst != 200:
            poll_err = f"poll HTTP {pst}: {(pbody.decode('utf-8', errors='replace')[:200] if pbody else '')}"
            break
        try:
            pdata = json.loads(pbody)
        except Exception:
            poll_err = "poll bad json"
            break
        t = pdata.get("data") if isinstance(pdata.get("data"), dict) else pdata
        final_task = t
        state = str(t.get("status") or t.get("state") or "").lower()
        if state in MANUS_DONE_STATES or state in MANUS_FAIL_STATES:
            break
    if final_task is None:
        if poll_err:
            return 502, json.dumps({"error": {"message": "Manus polling failed: " + poll_err}}).encode("utf-8"), poll_err
        return 504, json.dumps({"error": {"message": "Manus: انتهت مهلة انتظار اكتمال المهمة %s" % task_id}}).encode("utf-8"), "task timeout"
    state = str(final_task.get("status") or final_task.get("state") or "").lower()
    # فشل المهمة = خطأ دائمًا (حتى لو وُجد نص جزئي) — لتتدخل سلاسل الفشل التلقائي
    if state in MANUS_FAIL_STATES:
        return 502, json.dumps({"error": {"message": "Manus: فشلت المهمة (status=%s)" % state}}).encode("utf-8"), "task failed"
    text = _manus_extract_text(final_task)
    if not text:
        # محاولة أخيرة: قائمة رسائل المهمة (آخر رسالة)
        mst, _, mbody = upstream_request(base, "/v1/tasks/%s/messages?limit=100" % task_id, method="GET",
                                         api_key=api_key, auth_style=auth_style, timeout=30)
        if mst == 200:
            try:
                mdata = json.loads(mbody)
                msgs = mdata.get("data") if isinstance(mdata.get("data"), list) else (mdata.get("messages") or [])
                if isinstance(msgs, dict):
                    msgs = msgs.get("messages") or msgs.get("data") or []
                if isinstance(msgs, list) and msgs:
                    text = _manus_extract_text(msgs[-1])
            except Exception:
                pass
    if not text:
        return 502, json.dumps({"error": {"message": "Manus: تعذّر استخراج ناتج المهمة — الحقول المتوفرة: " + ", ".join(sorted(final_task.keys()))}}).encode("utf-8"), "no output extracted"
    out = {
        "id": "chatcmpl-manus-" + str(task_id),
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": max(1, len(prompt) // 4), "completion_tokens": max(1, len(text) // 4),
                  "total_tokens": max(1, (len(prompt) + len(text)) // 4)},
        "manusTaskId": str(task_id),
    }
    return 200, json.dumps(out, ensure_ascii=False).encode("utf-8"), None


def manus_streaming(provider, model, body):
    """يحاكي SSE لمزود manus: ينفّذ المحادثة كاملة (إنشاء مهمة + polling)
    ثم يبث الرد النهائي على شكل chunks بروتوكول OpenAI."""
    yield ("__status__", 200, {})
    st, resp_body, err = manus_chat_complete(provider, model, body)
    if st != 200:
        yield ("error", err or ("HTTP %d" % st))
        return
    try:
        data = json.loads(resp_body)
        text = data["choices"][0]["message"]["content"]
    except Exception:
        yield ("error", "Manus: رد غير صالح بعد اكتمال المهمة")
        return
    base_chunk = {"id": data.get("id", "chatcmpl-manus"), "object": "chat.completion.chunk",
                  "model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": None}]}
    first = dict(base_chunk, choices=[{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}])
    yield ("data", ("data: " + json.dumps(first, ensure_ascii=False) + "\n\n").encode("utf-8"))
    step = 48
    for i in range(0, len(text), step):
        piece = text[i:i + step]
        chunk = dict(base_chunk, choices=[{"index": 0, "delta": {"content": piece}, "finish_reason": None}])
        yield ("data", ("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
    last = dict(base_chunk, choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}])
    yield ("data", ("data: " + json.dumps(last, ensure_ascii=False) + "\n\n").encode("utf-8"))
    yield ("data", b"data: [DONE]\n\n")


def fetch_models_from_provider(provider):
    """يجلب قائمة معرّفات الموديلات من /models للمزود (أو قائمة Manus الثابتة)."""
    if provider.get("apiType") == "manus":
        # Manus لا تملك /models — قائمة ثابتة من التوثيق الرسمي/LiteLLM
        return MANUS_MODELS
    base_url = provider.get("baseUrl", "")
    api_key, _pool_idx = pick_provider_key(provider)
    if not base_url:
        return []
    status, headers, body = upstream_request(base_url, "/models", method="GET", api_key=api_key, timeout=30)
    if status != 200:
        return []
    try:
        data = json.loads(body)
    except Exception:
        return []
    if isinstance(data, dict):
        if isinstance(data.get("data"), list):
            return _extract_ids(data["data"])
        if isinstance(data.get("models"), list):
            return _extract_ids(data["models"])
    if isinstance(data, list):
        return _extract_ids(data)
    return []


def _extract_ids(items):
    ids = []
    for m in items:
        if isinstance(m, str):
            ids.append(m)
        elif isinstance(m, dict):
            mid = m.get("id") or m.get("name") or m.get("model")
            if mid:
                ids.append(str(mid))
    return ids


# ============================================================
#  ذاكرة تخزين مؤقت للموديلات
# ============================================================
_models_cache = {}  # provider_id -> {"models":[...], "ts":float}
_models_cache_lock = threading.Lock()
CACHE_TTL = 60


def get_cached_models(provider_id, provider, force_refresh=False):
    now = time.time()
    with _models_cache_lock:
        entry = _models_cache.get(provider_id)
        if not force_refresh and entry and (now - entry["ts"]) < CACHE_TTL:
            return entry["models"]
    models = fetch_models_from_provider(provider)
    with _models_cache_lock:
        _models_cache[provider_id] = {"models": models, "ts": now}
    return models


def invalidate_cache(provider_id=None):
    with _models_cache_lock:
        if provider_id is None:
            _models_cache.clear()
        else:
            _models_cache.pop(provider_id, None)


# ============================================================
#  [ميزة 8] تتبع حالة استجابة المزود (Health Tracking)
# ============================================================
# لكل مزود: آخر حالة (ok/fail)، آخر طابع زمني للفحص، عدد النجاحات/الفشل
_provider_health = {}  # provider_id -> {status:"ok"|"fail"|"unknown", ts:float, succ:int, fail:int}
_provider_health_lock = threading.RLock()
HEALTH_RECHECK_INTERVAL = 300  # إعادة فحص صحي كل 5 دقائق
HEALTH_PROBE_TIMEOUT = 20


def get_provider_health(pid):
    with _provider_health_lock:
        h = _provider_health.get(pid, {"status": "unknown", "ts": 0, "succ": 0, "fail": 0})
        return dict(h)


def set_provider_health(pid, status):
    with _provider_health_lock:
        h = _provider_health.get(pid, {"status": "unknown", "ts": 0, "succ": 0, "fail": 0})
        h["status"] = status
        h["ts"] = time.time()
        if status == "ok":
            h["succ"] = h.get("succ", 0) + 1
        elif status == "fail":
            h["fail"] = h.get("fail", 0) + 1
        _provider_health[pid] = h


# ============================================================
#  [جديد] مجموعة المفاتيح: تدوير Round-Robin + تهدئة عند الرفض
# ============================================================
_key_rotation = {}    # provider_id -> مؤشر المفتاح التالي
_key_cooldowns = {}   # provider_id -> {index: cooldown_until_ts}
_key_usage = {}       # provider_id -> {index: عدد مرات الاستخدام}
KEY_COOLDOWN_SECS = 60.0
_key_pool_lock = threading.RLock()


def provider_keys(provider):
    """كل مفاتيح المزود: الأساسي ثم الاحتياطية (apiKeys) — مرتبة وفريدة."""
    keys = []
    primary = (provider.get("apiKey") or "").strip()
    if primary:
        keys.append(primary)
    for k in provider.get("apiKeys") or []:
        k = (k or "").strip()
        if k and k not in keys:
            keys.append(k)
    return keys


def pick_provider_key(provider):
    """اختيار مفتاح بالتدوير: يتخطى المفاتيح في فترة التهدئة.
    يُرجع (key, index) — عند غياب المفاتيح ("", -1)."""
    keys = provider_keys(provider)
    if not keys:
        return "", -1
    pid = provider.get("id", "?")
    with _key_pool_lock:
        now = time.time()
        cooldowns = _key_cooldowns.setdefault(pid, {})
        start = _key_rotation.get(pid, 0) % len(keys)
        for offset in range(len(keys)):
            idx = (start + offset) % len(keys)
            if now >= cooldowns.get(idx, 0):
                _key_rotation[pid] = (idx + 1) % len(keys)
                _key_usage.setdefault(pid, {})
                _key_usage[pid][idx] = _key_usage[pid].get(idx, 0) + 1
                return keys[idx], idx
        # كل المفاتيح في تهدئة — نستخدم الأقرب لانتهاء التهدئة
        idx = min(cooldowns, key=lambda i: cooldowns[i])
        _key_usage.setdefault(pid, {})
        _key_usage[pid][idx] = _key_usage[pid].get(idx, 0) + 1
        return keys[idx], idx


def mark_key_result(provider, idx, ok):
    """نجاح = رفع التهدئة عن المفتاح؛ فشل (401/403/429) = تهدئة 60 ثانية."""
    if idx is None or idx < 0:
        return
    pid = provider.get("id", "?")
    with _key_pool_lock:
        cds = _key_cooldowns.setdefault(pid, {})
        if ok:
            cds.pop(idx, None)
        else:
            cds[idx] = time.time() + KEY_COOLDOWN_SECS


def reset_key_pool(pid):
    """تصفير دورة المفاتيح وفترات التهدئة وإحصاءات الاستخدام."""
    with _key_pool_lock:
        _key_rotation.pop(pid, None)
        _key_cooldowns.pop(pid, None)
        _key_usage.pop(pid, None)


def key_pool_status(provider):
    """حالة المفاتيح المقنّعة للعرض الإداري — قائمة فارغة عند مفتاح واحد."""
    keys = provider_keys(provider)
    if len(keys) <= 1:
        return []
    pid = provider.get("id", "?")
    with _key_pool_lock:
        cds = dict(_key_cooldowns.get(pid, {}))
        usage = dict(_key_usage.get(pid, {}))
    now = time.time()
    out = []
    for i, k in enumerate(keys):
        until = cds.get(i, 0)
        cooling = now < until
        out.append({
            "index": i,
            "maskedKey": _mask_key(k),
            "state": "cooldown" if cooling else "active",
            "usageCount": usage.get(i, 0),
            "cooldownSecsRemaining": int(until - now) if cooling else 0,
        })
    return out


def probe_provider(provider):
    """فحص صحة مزود: نجاح = يستجيب لـ /models أو على الأقل يتصل.
    لمزود manus: GET /v1/tasks (قراءة فقط — لا ينشئ مهمة ولا يستهلك)."""
    base_url = provider.get("baseUrl", "")
    api_key, _pool_idx = pick_provider_key(provider)
    if not base_url:
        return False, "no baseUrl"
    if provider.get("apiType") == "manus":
        status, _, _ = upstream_request(base_url, "/v1/tasks", method="GET",
                                        api_key=api_key,
                                        auth_style=provider.get("authStyle", "api_key"),
                                        timeout=HEALTH_PROBE_TIMEOUT)
        if status in (200, 201):
            return True, "ok"
        if status in (401, 403):
            return False, "auth failed (HTTP %d)" % status
        if status == 502:
            return False, "connection failed"
        return False, "HTTP %d" % status
    # نحاول /models بإمهال قصير
    status, headers, body = upstream_request(base_url, "/models", method="GET",
                                             api_key=api_key, timeout=HEALTH_PROBE_TIMEOUT)
    if status == 200:
        return True, "ok"
    if status in (401, 403):
        # الخادم يستجيب لكن المفتاح سيئ — المزود "حي" لكن بحاجة إصلاح
        return False, "auth failed (HTTP %d)" % status
    if status == 0:
        return False, "connection failed"
    return False, "HTTP %d" % status


def maybe_probe_all_providers(force=False):
    """إعادة فحص كل المزودين إن مرّ وقت كافٍ منذ آخر فحص."""
    now = time.time()
    providers = get_providers()
    for p in providers:
        pid = p["id"]
        h = get_provider_health(pid)
        if force or (now - h.get("ts", 0)) > HEALTH_RECHECK_INTERVAL:
            ok, msg = probe_provider(p)
            set_provider_health(pid, "ok" if ok else "fail")


def is_provider_visible(pid):
    """مزود يظهر في /v1/models إن كان سليمًا (ok) أو لم يُفحص بعد (unknown)."""
    h = get_provider_health(pid)
    return h["status"] != "fail"


# ============================================================
#  [ميزة احترافية 1] موازنة الأحمال الذكية (Smart Load Balancing)
# ============================================================
# سياسات التوجيه لكل سلسلة: round_robin | least_latency | weighted | cheapest_first
# تُخزَّن في chain["strategy"] مع chain["weights"] = {"provider/model": int}

_lb_rr_counter = defaultdict(int)  # chain_alias -> آخر مؤسس مستخدم (round-robin)
_lb_rr_lock = threading.Lock()
_latency_window = defaultdict(lambda: deque(maxlen=20))  # provider_id -> [latency_ms, ...]
_latency_lock = threading.Lock()


def record_latency(pid, latency_ms, ok=True):
    """يسجّل زمن استجابة المزود لنافذة انزلاقية (يُستخدم في least-latency)."""
    if not ok or latency_ms is None:
        return
    with _latency_lock:
        _latency_window[pid].append(float(latency_ms))


def avg_latency_ms(pid):
    """متوسط آخر زمن استجابة للمزود (مللي ثانية)، أو None إن لا توجد بيانات."""
    with _latency_lock:
        w = _latency_window.get(pid)
        if not w:
            return None
        return sum(w) / len(w)


def chain_strategy(chain):
    """يُرجع سياسة التوجيه للسلسلة (افتراضي: round_robin)."""
    s = (chain.get("strategy") or "round_robin").strip()
    if s not in ("round_robin", "least_latency", "weighted", "cheapest_first"):
        s = "round_robin"
    return s


def select_chain_member_order(chain, members):
    """يُرجع قائمة مرتّبة بأعضاء السلسلة وفق السياسة المُختارة.

    members: قائمة [(provider, original_model), ...] كما يُرجعها chain_resolve_members.
    كل عنصر يُعامل كـ "مزود مُرشّح" — السياسة تحدّد ترتيب التجربة فقط.
    يُستثنى المزودون الذين قاطعهم Circuit Breaker (انظر is_circuit_open).
    """
    if not members:
        return []
    strategy = chain_strategy(chain)

    # نُصفّي المزودين المغلوبين (circuit مفتوح) من المقدمة، لكن نُبقيهم في الذيل
    # كاحتياط أخير حتى لا تفشل السلسلة بالكامل لو انفتحت كل القواطع.
    live = [m for m in members if not is_circuit_open(m[0]["id"])]
    dead = [m for m in members if is_circuit_open(m[0]["id"])]

    if strategy == "round_robin":
        with _lb_rr_lock:
            idx = _lb_rr_counter[chain.get("alias", "")] % len(members)
            _lb_rr_counter[chain.get("alias", "")] = (idx + 1) % len(members)
        ordered = members[idx:] + members[:idx]
    elif strategy == "least_latency":
        ordered = sorted(
            members,
            key=lambda m: (avg_latency_ms(m[0]["id"]) if avg_latency_ms(m[0]["id"]) is not None else 1e9,
                           _members_index(members, m))
        )
    elif strategy == "weighted":
        weights = chain.get("weights", {}) or {}
        ordered = _weighted_order(members, weights)
    elif strategy == "cheapest_first":
        ordered = sorted(
            members,
            key=lambda m: (sum(get_price(m[1])), _members_index(members, m))
        )
    else:
        ordered = list(members)

    # نُقدّم الأحياء على الأموات، لكن نُبقي الأموات في الذيل احتياطًا
    live_ordered = [m for m in ordered if not is_circuit_open(m[0]["id"])]
    dead_ordered = [m for m in ordered if is_circuit_open(m[0]["id"])]
    return live_ordered + dead_ordered if live_ordered else ordered


def _members_index(members, m):
    """مُساعد: مؤشر العنصر في القائمة (لضمان استقرار الترتيب)."""
    try:
        return members.index(m)
    except ValueError:
        return 0


def _weighted_order(members, weights):
    """يُرتّب الأعضاء وفق الأوزان: ذوو الوزن الأعلى يظهرون أولًا، مع توزيع تقريبي متوازن."""
    if not weights:
        return list(members)
    expanded = []
    for m in members:
        key = f"{m[0]['id']}/{m[1]}"
        w = max(1, int(weights.get(key, 1)))
        expanded.extend([m] * w)
    # نُعيد الترتيب بإزالة التكرارات مع الحفاظ على أولوية الوزن
    seen = set()
    result = []
    for m in expanded:
        key = m[0]["id"] + "/" + m[1]
        if key not in seen:
            seen.add(key)
            result.append(m)
    # نُضيف أي عضو لم يُذكر في الأوزان
    for m in members:
        key = m[0]["id"] + "/" + m[1]
        if key not in seen:
            seen.add(key)
            result.append(m)
    return result


# ============================================================
#  [ميزة احترافية 2] Circuit Breaker + إعادة المحاولة التراجعية
# ============================================================
# لكل مزود: عدد الفشل المتتالي، حالة القاطع (closed | open | half_open)، وقت فتحه.
_circuit_state = {}  # provider_id -> {state, fails, opened_at, half_open_tried}
_circuit_lock = threading.RLock()

CIRCUIT_FAIL_THRESHOLD = 5     # عدد الفشل المتتالي لفتح القاطع
CIRCUIT_OPEN_SECONDS = 30       # مدة بقاء القاطع مفتوحًا قبل half-open
CIRCUIT_HALF_OPEN_PROBES = 1   # عدد طلبات التحقيق في half-open


def circuit_settings():
    """إعدادات القاطع المحفوظة في gateway-config.json بقيم افتراضية وتحصين للنطاق."""
    defaults = {"failureThreshold": 5, "recoveryTimeoutSecs": 30, "halfOpenProbes": 1}
    stored = load_config().get("circuit", {})
    if isinstance(stored, dict):
        for key, maximum in (("failureThreshold", 100), ("recoveryTimeoutSecs", 86400), ("halfOpenProbes", 100)):
            value = stored.get(key)
            if type(value) is int and 1 <= value <= maximum:
                defaults[key] = value
    return defaults


def circuit_state(pid):
    """يُرجع حالة القاطع الحالية للمزود (مع ترقية half_open تلقائيًا بعد انتهاء المهلة)."""
    with _circuit_lock:
        st = _circuit_state.get(pid, {"state": "closed", "fails": 0, "opened_at": 0, "half_open_tried": 0})
        # إن كان القاطع مفتوحًا وانتهت مهلته، نُرقّيه إلى half_open
        if st["state"] == "open" and (time.time() - st["opened_at"]) >= circuit_settings()["recoveryTimeoutSecs"]:
            st["state"] = "half_open"
            st["half_open_tried"] = 0
            _circuit_state[pid] = st
        return dict(st)


def is_circuit_open(pid):
    """هل القاطع مفتوح حاليًا (يجب تخطّي المزود)؟"""
    s = circuit_state(pid)
    return s["state"] == "open"


def circuit_record_success(pid):
    """نجاح طلب → نُصفّر القاطع."""
    with _circuit_lock:
        _circuit_state[pid] = {"state": "closed", "fails": 0, "opened_at": 0, "half_open_tried": 0}


def circuit_record_failure(pid):
    """فشل طلب → نُ increments العداد، ونفتح القاطع عند تجاوز العتبة."""
    with _circuit_lock:
        st = _circuit_state.get(pid, {"state": "closed", "fails": 0, "opened_at": 0, "half_open_tried": 0})
        if st["state"] == "closed":
            st["fails"] = st.get("fails", 0) + 1
            if st["fails"] >= circuit_settings()["failureThreshold"]:
                st["state"] = "open"
                st["opened_at"] = time.time()
        elif st["state"] == "half_open":
            # فشل في half-open → نُعيد فتح القاطع
            st["state"] = "open"
            st["opened_at"] = time.time()
            st["fails"] = circuit_settings()["failureThreshold"]
        _circuit_state[pid] = st


def circuit_record_half_open_probe(pid):
    """هل نسمح بطلب التحقيق (half-open) أم نرده؟"""
    with _circuit_lock:
        st = _circuit_state.get(pid, {"state": "closed", "fails": 0, "opened_at": 0, "half_open_tried": 0})
        if st["state"] != "half_open":
            return True  # ليس في half-open، نسمح
        if st["half_open_tried"] < circuit_settings()["halfOpenProbes"]:
            st["half_open_tried"] += 1
            _circuit_state[pid] = st
            return True
        return False  # استُنفدت طلبات التحقيق


def circuit_reset(pid=None):
    """إعادة ضبط القاطع لمزود واحد (أو الكل إن pid=None)."""
    with _circuit_lock:
        if pid is None:
            _circuit_state.clear()
        else:
            _circuit_state.pop(pid, None)


# ----- إعادة المحاولة التراجعية (Exponential Backoff) -----
def compute_backoff(attempt, retry_after_header=None):
    """يحسب زمن الانتظار قبل المحاولة التالية.
    يحترم ترويسة Retry-After إن وُجدت، وإلا: 0.5 * 2^attempt (بحد أقصى 8 ثوانٍ).
    """
    if retry_after_header:
        try:
            return min(float(retry_after_header), 8.0)
        except (ValueError, TypeError):
            pass
    base = 0.5 * (2 ** attempt)
    return min(base, 8.0)


def is_retryable_status(status):
    """هل هذه الحالة تستحق إعادة المحاولة؟"""
    return status == 429 or status >= 500 or status == 408 or status == 0


# ============================================================
#  [ميزة احترافية 4] ذاكرة تخزين مؤقت للردود (Response Cache)
# ============================================================
# خزّن hash(model + body المستخرج) -> {resp_body, headers, ts, hit_count}
_response_cache = {}
_response_cache_lock = threading.RLock()
_response_cache_stats = {"hits": 0, "misses": 0}


def _cache_key(model, body_bytes):
    """يحسب مفتاح التخزين: SHA256(model + body بعد إزالة العشوائية)."""
    try:
        data = json.loads(body_bytes)
        if isinstance(data, dict):
            # نُزيل الحقول غير المُحدِّدة للإجابة (stream, temperature قد تُؤثر، نُبقيها)
            data.pop("user", None)  # معرّف المستخدم لا يُؤثر على الرد
            data.pop("request_id", None)
    except Exception:
        pass
    payload = (model or "") + "\x00" + body_bytes.decode("utf-8", errors="replace")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_get(key):
    """يُرجع (resp_body, headers) إن وُجد وغير منتهٍ، أو None. يُحدّث الإحصائيات."""
    with _response_cache_lock:
        entry = _response_cache.get(key)
        if not entry:
            _response_cache_stats["misses"] += 1
            return None
        ttl = cache_ttl_seconds()
        if ttl > 0 and (time.time() - entry["ts"]) > ttl:
            del _response_cache[key]
            _response_cache_stats["misses"] += 1
            return None
        entry["hit_count"] = entry.get("hit_count", 0) + 1
        _response_cache_stats["hits"] += 1
        return {"resp_body": entry["resp_body"], "headers": entry["headers"], "ts": entry["ts"]}


def cache_put(key, resp_body, headers, stream=False):
    """يخزّن ردًا في الذاكرة المؤقتة. لا يخزّن الردود المتدفقة."""
    if cache_ttl_seconds() <= 0:
        return  # التخزين مُعطّل
    if stream:
        return  # لا نخزّن الـ streaming
    if len(resp_body) > 512 * 1024:
        return  # لا نخزّن ردودًا ضخمة (> 512KB)
    with _response_cache_lock:
        # حد أقصى للعدد لمنع النمو غير المحدود
        if len(_response_cache) >= 1000:
            # نُفرّغ أقدم 25%
            sorted_keys = sorted(_response_cache.items(), key=lambda kv: kv[1]["ts"])
            for k, _ in sorted_keys[:250]:
                _response_cache.pop(k, None)
        _response_cache[key] = {
            "resp_body": resp_body,
            "headers": dict(headers) if headers else {},
            "ts": time.time(),
            "hit_count": 0,
        }


def cache_invalidate(key=None):
    """يُفرّغ الذاكرة المؤقتة (كاملًا أو مفتاحًا واحدًا)."""
    with _response_cache_lock:
        if key is None:
            _response_cache.clear()
            _response_cache_stats["hits"] = 0
            _response_cache_stats["misses"] = 0
        else:
            _response_cache.pop(key, None)


def cache_stats():
    """يُرجع إحصائيات الذاكرة المؤقتة."""
    with _response_cache_lock:
        return {
            "size": len(_response_cache),
            "entriesCount": len(_response_cache),
            "maxEntries": 1000,
            "hits": _response_cache_stats["hits"],
            "misses": _response_cache_stats["misses"],
            "ttl": cache_ttl_seconds(),
            "ttlSecs": cache_ttl_seconds(),
            "enabled": cache_ttl_seconds() > 0,
        }


def cache_ttl_seconds():
    """يقرأ TTL من الإعدادات (افتراضي: 300 ثانية). 0 = مُعطّل."""
    return int(load_config().get("cache", {}).get("ttlSeconds", 300))


# ============================================================
#  دمج الموديلات (مع التصفية حسب الصحة + الإخفاء اليدوي)
# ============================================================
def get_merged_models(include_hidden=False, include_failed=False):
    """دمج موديلات كل المزودين الظاهرين.
    include_hidden: إدراج الموديلات المخفاة يدويًا (للعرض الإداري).
    include_failed: إدراج موديلات المزودين الفاشلين (للعرض الإداري)."""
    merged = []
    # نُحدد المجموعة المخفاة دائمًا لوضع العلامة، لكن نُصفّي فقط إن include_hidden=False
    hidden = set(get_hidden_models())
    for p in get_providers():
        pid = p["id"]
        if not include_failed and not is_provider_visible(pid):
            continue
        try:
            models = get_cached_models(pid, p)
        except Exception:
            models = []
        h = get_provider_health(pid)
        for m in models:
            full_id = f"{pid}/{m}"
            is_hidden = full_id in hidden
            # إن لم يُطلب include_hidden، لا نُدرج الموديلات المخفاة يدويًا
            if not include_hidden and is_hidden:
                continue
            entry = {
                "id": full_id,
                "object": "model",
                "created": 0,
                "owned_by": pid,
                "hidden": is_hidden,
                "providerHealth": h.get("status", "unknown"),
            }
            merged.append(entry)
    return merged


def get_model_aliases():
    """الأسماء المستعارة الذكية للموديلات (مثل netpro/fast, netpro/coding, netpro/smart)."""
    custom = load_config().get("aliases", {})
    defaults = {
        "netpro/fast": "أسرع موديل خفيف متاح",
        "netpro/coding": "أفضل موديل برمجة متاح",
        "netpro/smart": "أقوى موديل للاستنتاج المعقد",
    }
    result = dict(defaults)
    result.update(custom)
    return result


def resolve_smart_alias(alias):
    """تحويل الاسم الرمزي الذكي إلى موديل فعلي بناءً على المزودين المتاحين."""
    cfg_aliases = load_config().get("aliases", {})
    if alias in cfg_aliases:
        return cfg_aliases[alias]

    providers = get_providers()
    if not providers:
        return None

    merged = get_merged_models(include_hidden=False, include_failed=False)
    model_ids = [m["id"] for m in merged]
    if not model_ids:
        for p in providers:
            samples = p.get("modelsSample") or []
            if samples:
                model_ids.append(f"{p['id']}/{samples[0]}")
    if not model_ids:
        return None

    lower = alias.lower()
    if lower in ("netpro/fast", "fast"):
        return next((mid for mid in model_ids if any(k in mid.lower() for k in ("flash", "turbo", "mini", "fast", "glm"))), model_ids[0])
    elif lower in ("netpro/coding", "coding"):
        return next((mid for mid in model_ids if any(k in mid.lower() for k in ("coder", "code", "deepseek", "qwen"))), model_ids[0])
    elif lower in ("netpro/smart", "smart"):
        return next((mid for mid in model_ids if any(k in mid.lower() for k in ("opus", "gpt-4", "sonnet", "pro", "r1"))), model_ids[-1])

    return None


def resolve_model(requested_model):
    """تحليل اسم الموديل: يدعم بادئة provider/، تطابق غامض، و/أسماء alias للسلاسل."""
    if not requested_model:
        return None, None
    # (1) فحص الأسماء الرمزية الذكية (مثل netpro/fast, netpro/coding, netpro/smart)
    smart_target = resolve_smart_alias(requested_model)
    if smart_target and smart_target != requested_model:
        return resolve_model(smart_target)
    # (2) هل هو alias لسلسلة؟
    chain = find_chain(requested_model)
    if chain:
        # نُرجع None كـ provider للإشارة إلى أنه سلسلة، والـ original_model = alias
        return None, requested_model  # يُعالج في chat handler عبر failover
    providers = get_providers()
    if "/" in requested_model:
        pid, _, mid = requested_model.partition("/")
        p = find_provider(pid)
        if p:
            return p, mid
    # (ب) تطابق دقيق بدون بادئة
    for p in providers:
        try:
            models = get_cached_models(p["id"], p)
        except Exception:
            models = []
        if requested_model in models:
            return p, requested_model
    # (ج) أول مزود (fail-open)
    if providers:
        return providers[0], requested_model
    return None, None


# ============================================================
#  [ميزة 4] سلاسل الاحتياط (Failover Chains)
# ============================================================
def find_chain(alias):
    """يُرجع السلسلة ذات الاسم alias أو None."""
    for c in get_chains():
        if c.get("alias") == alias:
            return c
    return None


def chain_resolve_members(chain):
    """يُرجع قائمة [(provider, original_model), ...] لأعضاء سلسلة."""
    members = []
    for member_id in chain.get("members", []):
        if "/" not in member_id:
            continue
        pid, _, mid = member_id.partition("/")
        p = find_provider(pid)
        if p:
            members.append((p, mid))
    return members


# ============================================================
#  إعادة كتابة جسم الطلب + قطع SSE
# ============================================================
def rewrite_request_body(body_bytes, new_model):
    """يستبدل حقل model في جسم طلب JSON باسم الموديل الفعلي للمزود."""
    try:
        data = json.loads(body_bytes)
        if isinstance(data, dict):
            data["model"] = new_model
            return json.dumps(data, ensure_ascii=False).encode("utf-8")
    except Exception:
        pass
    return body_bytes


def rewrite_stream_chunk(chunk_bytes, provider_id, new_model):
    """يعيد كتابة حقل model في قطعة SSE لتظهر بصيغة provider/model للعميل."""
    try:
        text = chunk_bytes.decode("utf-8", errors="replace")
        if not text.startswith("data:"):
            return chunk_bytes
        json_part = text[len("data:"):].strip()
        if json_part == "[DONE]":
            return chunk_bytes
        data = json.loads(json_part)
        if isinstance(data, dict) and "model" in data:
            data["model"] = f"{provider_id}/{new_model}"
            return ("data: " + json.dumps(data, ensure_ascii=False) + "\n\n").encode("utf-8")
    except Exception:
        pass
    return chunk_bytes


# ============================================================
#  التوجيه streaming
# ============================================================
def parse_upstream_url(base_url, path):
    url = normalize_base_url(base_url) + path
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme or "https"
    host = parsed.hostname
    port = parsed.port or (443 if scheme == "https" else 80)
    upath = parsed.path or "/"
    if parsed.query:
        upath += "?" + parsed.query
    return scheme, host, port, upath


def forward_streaming(provider, original_model, body_bytes, upstream_path="/chat/completions"):
    """توجيه طلب streaming للمزود. مولّد يُنتج ('__status__', code, headers) ثم ('data', chunk) أو ('error', msg)."""
    scheme, host, port, upath = parse_upstream_url(provider["baseUrl"], upstream_path)
    conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=120)
    pool_key, pool_idx = pick_provider_key(provider)
    headers = provider_auth_headers(pool_key or provider.get("apiKey", ""), provider.get("authStyle", "bearer"))
    headers["Content-Type"] = "application/json"
    headers["Accept"] = "text/event-stream"
    rewritten = rewrite_request_body(body_bytes, original_model)
    try:
        conn.request("POST", upath, body=rewritten, headers=headers)
        resp = conn.getresponse()
        mark_key_result(provider, pool_idx, resp.status == 200)
        yield ("__status__", resp.status, dict(resp.headers))
        for chunk in _read_sse_chunks(resp):
            yield ("data", rewrite_stream_chunk(chunk, provider["id"], original_model))
    except http.client.HTTPException as e:
        yield ("error", "Upstream HTTP error: " + str(e))
    except Exception as e:
        yield ("error", "Upstream error: " + str(e))
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _read_sse_chunks(resp):
    buffer = b""
    while True:
        chunk = resp.read(4096)
        if not chunk:
            if buffer:
                yield buffer
                buffer = b""
            break
        buffer += chunk
        while b"\n\n" in buffer:
            msg, buffer = buffer.split(b"\n\n", 1)
            yield msg + b"\n\n"


# ============================================================
#  [ميزة 5] لوحة الاستهلاك والتكلفة
# ============================================================
def load_usage():
    """يحمّل سجل الاستهلاك (perModel/perProvider/events) من USAGE_FILE."""
    if not os.path.exists(USAGE_FILE):
        return {"perModel": {}, "perProvider": {}, "events": []}
    try:
        with open(USAGE_FILE, "r", encoding="utf-8") as f:
            u = json.load(f)
            u.setdefault("perModel", {})
            u.setdefault("perProvider", {})
            u.setdefault("events", [])
            return u
    except Exception:
        return {"perModel": {}, "perProvider": {}, "events": []}


def save_usage(u):
    """حفظ ذري آمن لملف الاستهلاك تحت قفل الكتابة."""
    with _usage_lock:
        tmp = USAGE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(u, f, ensure_ascii=False, indent=2)
        os.replace(tmp, USAGE_FILE)


def record_usage(provider_id, model_full, tokens_in, tokens_out, latency_ms, ok, stream):
    """تسجيل استخدام رمز لكل طلب."""
    if tokens_in < 0: tokens_in = 0
    if tokens_out < 0: tokens_out = 0
    price_in, price_out = get_price(model_full)
    cost = (tokens_in / 1000.0) * price_in + (tokens_out / 1000.0) * price_out
    u = load_usage()
    # لكل موديل
    mk = model_full
    m = u["perModel"].setdefault(mk, {"calls": 0, "tokensIn": 0, "tokensOut": 0, "cost": 0.0, "errors": 0, "stream": 0})
    m["calls"] += 1
    m["tokensIn"] += tokens_in
    m["tokensOut"] += tokens_out
    m["cost"] = round(m["cost"] + cost, 6)
    if not ok: m["errors"] += 1
    if stream: m["stream"] += 1
    # لكل مزود
    p = u["perProvider"].setdefault(provider_id, {"calls": 0, "tokensIn": 0, "tokensOut": 0, "cost": 0.0, "errors": 0})
    p["calls"] += 1
    p["tokensIn"] += tokens_in
    p["tokensOut"] += tokens_out
    p["cost"] = round(p["cost"] + cost, 6)
    if not ok: p["errors"] += 1
    # حدث
    u["events"].append({
        "ts": time.time(),
        "provider": provider_id,
        "model": mk,
        "tokensIn": tokens_in,
        "tokensOut": tokens_out,
        "cost": round(cost, 6),
        "latencyMs": round(latency_ms, 1),
        "ok": ok,
        "stream": stream,
    })
    # نحتفظ بآخر 5000 حدث فقط
    if len(u["events"]) > 5000:
        u["events"] = u["events"][-5000:]
    save_usage(u)


def get_usage_summary():
    """ملخص إجمالي الاستهلاك والتكلفة للعرض في تبويب «الاستهلاك»."""
    u = load_usage()
    total_cost = sum(m["cost"] for m in u["perModel"].values())
    total_in = sum(m["tokensIn"] for m in u["perModel"].values())
    total_out = sum(m["tokensOut"] for m in u["perModel"].values())
    total_calls = sum(m["calls"] for m in u["perModel"].values())
    total_errors = sum(m["errors"] for m in u["perModel"].values())
    return {
        "total": {
            "calls": total_calls, "tokensIn": total_in, "tokensOut": total_out,
            "cost": round(total_cost, 6), "errors": total_errors,
        },
        "perModel": u["perModel"],
        "perProvider": u["perProvider"],
        "events": u["events"][-100:],
    }


def reset_usage():
    save_usage({"perModel": {}, "perProvider": {}, "events": []})


# ============================================================
#  [ميزة 7] سجل الطلبات (Logs) في الذاكرة
# ============================================================
_request_log = deque(maxlen=LOG_BUFFER_SIZE)


def log_request(entry):
    """إضافة سجل طلب إلى الذاكرة + ملف نصي."""
    entry["ts"] = time.time()
    with _log_lock:
        _request_log.append(entry)
        # كتابة سطر واحد إلى الملف (append)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass


def get_request_log(limit=100):
    """يُرجع آخر `limit` طلباً من حلقة السجلات في الذاكرة (الأحدث أولاً)."""
    with _log_lock:
        items = list(_request_log)
    items.reverse()
    return items[:limit]


# ============================================================
#  المعالج الرئيسي
# ============================================================
class GatewayHandler(http.server.BaseHTTPRequestHandler):
    """معالج HTTP الرئيسي للبوابة والواجهة المضمّنة.

    يوجّه الطلبات حسب المسار: /v1/* لواجهات OpenAI، /api/* لإدارة البوابة
    والدردشة والمشاريع والمستخدمين، و/ لصفحة لوحة التحكم. تطبَّق طبقة الأمان
    (IP allowlist + rate limit + crawler block + auth) قبل توجيه أي طلب.
    """
    protocol_version = "HTTP/1.1"
    server_version = "Gateway"      # إخفاء البصمة الأصلية (لا نكشف AIGateway/2.0)
    sys_version = ""                # إخفاء إصدار بايثون من الترويسة

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _set_cors(self):
        # CORS مفتوح للسماح لـ Kilo Code / Roo Code / أي أداة محلية بالاتصال.
        # الحماية تعتمد على مفتاح API + IP allowlist + Rate Limit.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept, X-Admin-Session")
        self.send_header("Access-Control-Max-Age", "86400")

    def _set_security_headers(self):
        """ترويسات أمنية على كل رد."""
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)

    def _send_json(self, code, obj, extra_headers=None):
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._set_cors()
        self._set_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _auth_fail(self):
        self._send_json(401, {"error": {"message": "Invalid gateway API key. Configure it in the admin UI or use 'anykey' if unset."}})

    def _client_ip(self):
        """يستخرج IP العميل من اتصال TCP الفعلي.
        ترويسة X-Forwarded-For لا تُوثق إلا عند تفعيل trustProxyHeaders صراحةً
        (الحالة الوحيدة الصحيحة للتثبيت: البوابة تعمل خلف وكيل عكسي موثوق) —
        وإلا فأي عميل يستطيع تزويرها لتجاوز قائمة IP وتحديد المعدل."""
        ip = self.client_address[0] if self.client_address else "unknown"
        try:
            sec = get_security_config()
        except Exception:
            sec = {}
        if sec.get("trustProxyHeaders", False):
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd:
                # أول IP في السلسلة هو العميل الأصلي
                ip = fwd.split(",")[0].strip()
        return ip

    def _security_check(self, allow_crawlers_override=False):
        """طبقة الحماية الموحدة لكل طلب. تُرجع True إن سُمح بمتابعة الطلب، False إن تم الرد بالرفض.
        تتحقق: IP allowlist → rate limit → crawler blocking. تُرسل الرد المناسب تلقائيًا عند الرفض."""
        ip = self._client_ip()
        # (1) قائمة IP المسموح بها
        if not is_ip_allowed(ip):
            self._send_json(403, {"error": {"message": "عنوان IP غير مصرّح به. الاتصال من شبكتك غير مسموح.", "ip": ip}})
            return False
        # (2) حظر زواحف البحث / الفاحصين الأمنيين
        sec = get_security_config()
        if sec.get("blockCrawlers", True) and not allow_crawlers_override:
            ua = self.headers.get("User-Agent", "")
            if is_crawler(ua, dict(self.headers)):
                # نرد بحالة بسيطة لا تكشف عن البوابة — كأنه خادم فارغ
                self.send_response(404)
                self._set_security_headers()
                self.send_header("Content-Type", "text/plain")
                body = b"Not Found"
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return False
        # (3) تحديد معدل الطلبات
        allowed, retry_after = rate_limit_check(ip)
        if not allowed:
            self.send_response(429)
            self._set_cors()
            self._set_security_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Retry-After", str(retry_after))
            payload = json.dumps({"error": {"message": "تجاوزت حد الطلبات. حاول لاحقًا.", "retryAfter": retry_after}}, ensure_ascii=False).encode("utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return False
        return True

    def _require_auth(self):
        """تحقق من مفتاح البوابة. يُرجع True إن سُمح. للـ /v1/* و /api/*."""
        auth = self.headers.get("Authorization", "")
        if check_auth(auth):
            return True
        # السماح بطلبات الإدارة /api/* من المضيف المحلي (loopback) لعرض المزودين تلقائيًا
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/"):
            try:
                if ipaddress.ip_address(self.client_address[0]).is_loopback:
                    return True
            except Exception:
                if self.client_address[0] in ("127.0.0.1", "::1", "localhost"):
                    return True
        self._auth_fail()
        return False

    def _require_user_auth(self, min_role="user"):
        """[جديد v3.0] تحقق من جلسة مستخدم (gw_user_session cookie) أو مفتاح API + Bearer user token.
        min_role: 'user' = أي مستخدم نشط، 'admin' = يجب أن يكون مديرًا.
        يرجع True إذا سُمح، وإلا يرسل 401/403 ويرجع False."""
        # 1) جرّب جلسة المستخدم (Cookie) — للمتصفح
        sess = get_user_session_from_cookie(self.headers.get("Cookie", ""))
        # 2) أو ترويسة Authorization: Bearer <user_token>
        if not sess:
            auth = self.headers.get("Authorization", "")
            token = None
            if auth.startswith("Bearer "):
                token = auth[7:].strip()
            if token:
                sess = validate_user_session(token)
        if not sess:
            self._send_json(401, {"error": {"message": "مطلوب تسجيل الدخول", "type": "auth_required"}})
            return False
        if min_role == "admin" and sess.get("role") != "admin":
            self._send_json(403, {"error": {"message": "هذا الإجراء يتطلب صلاحيات مدير", "type": "forbidden"}})
            return False
        self._current_user = sess
        return True

    def _is_admin_session_valid(self):
        """تحقق من جلسة الإدارة عبر Cookie أو ترويسة X-Admin-Session.
        الجلسة تُستخدم فقط للوصول لصفحة الإدارة نفسها؛ أما /api/* فتتطلب مفتاح API أيضًا."""
        # نقرأ من Cookie أو ترويسة مخصصة
        token = None
        cookie = self.headers.get("Cookie", "")
        if cookie:
            for part in cookie.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "gw_admin_session":
                    token = v
                    break
        if not token:
            token = self.headers.get("X-Admin-Session", "")
        return validate_admin_session(token)

    def _desktop_authorized(self):
        if not _DESKTOP_TOKEN:
            self._send_json(404, {"error": {"message": "Desktop control is disabled"}})
            return False
        try:
            local = ipaddress.ip_address(self.client_address[0]).is_loopback
        except ValueError:
            local = False
        supplied = self.headers.get("X-Netpro-Supervisor", "")
        if not local or not hmac.compare_digest(supplied, _DESKTOP_TOKEN):
            self._send_json(403, {"error": {"message": "Forbidden"}})
            return False
        return True

    def do_OPTIONS(self):
        self.send_response(204)
        self._set_cors()
        self._set_security_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ===== GET =====
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/desktop/status":
            if self._desktop_authorized():
                self._send_json(200, {"ok": True, "service": "netpro-desktop-gateway"})
            return
        # robots.txt: نمنع كل الزواحف من الفهرسة
        if path == "/robots.txt":
            body = b"User-agent: *\nDisallow: /\n"
            self.send_response(200)
            self._set_security_headers()
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        # طبقة الأمان الموحدة (IP allowlist + rate limit + crawler blocking)
        # الاستثناءات: /health و /robots.txt (سابقًا) — فهي عامة ولا تكشف عن البوابة
        if path not in ("/health",):
            if not self._security_check():
                return
        # مسارات لا تتطلب مصادقة: الصفحة الإدارية و /api/info
        if path == "/" or path == "/index.html":
            self._serve_admin()
            return
        if path == "/login":
            self._serve_login_page()
            return
        if path == "/api/security/status":
            self._handle_security_status()
            return
        if path == "/api/info":
            self._handle_info()
            return
        if path == "/health":
            self._handle_health()
            return
        # باقي المسارات تتطلب مصادقة (إن كان مفتاح بوابة مُهيّأ)
        if path == "/v1/models":
            if not self._require_auth(): return
            self._handle_v1_models()
        elif path == "/api/providers":
            if not self._require_auth(): return
            self._handle_list_providers()
        elif path == "/api/chains":
            if not self._require_auth(): return
            self._handle_list_chains()
        elif path == "/api/hidden":
            if not self._require_auth(): return
            self._handle_list_hidden()
        elif path == "/api/usage":
            if not self._require_auth(): return
            self._handle_usage()
        elif path == "/api/logs":
            if not self._require_auth(): return
            self._handle_logs()
        elif path == "/api/export":
            if not self._require_auth(): return
            self._handle_export()
        elif path == "/api/cache":
            if not self._require_auth(): return
            self._handle_cache_stats()
        elif path == "/api/circuit":
            if not self._require_auth(): return
            self._handle_circuit_list()
        elif path == "/api/security":
            if not self._require_auth(): return
            self._handle_security_get()
        elif path == "/api/memory":
            if not self._require_auth(): return
            self._handle_get_memory()
        elif path == "/api/tools":
            if not self._require_auth(): return
            self._handle_get_tools()
        elif path == "/api/playground/models":
            if not self._require_auth(): return
            self._handle_playground_models()
        elif path.startswith("/api/test/"):
            if not self._require_auth(): return
            pid = path[len("/api/test/"):]
            self._handle_test_provider(pid)
        elif path.startswith("/api/refresh/"):
            if not self._require_auth(): return
            pid = path[len("/api/refresh/"):]
            self._handle_refresh_provider(pid)
        elif path == "/api/probe/all":
            if not self._require_auth(): return
            self._handle_probe_all()
        elif path.startswith("/api/probe/"):
            if not self._require_auth(): return
            pid = path[len("/api/probe/"):]
            self._handle_probe_provider(pid)
        # ===== [جديد v3.0] مسارات المستخدمين والدردشة والمشاريع =====
        elif path == "/api/users":
            if not self._require_user_auth("admin"): return
            self._handle_list_users()
        elif path == "/api/users/me":
            if not self._require_user_auth("user"): return
            self._handle_current_user()
        elif path == "/api/chats":
            if not self._require_user_auth("user"): return
            self._handle_list_chats()
        elif path == "/api/projects":
            if not self._require_user_auth("user"): return
            self._handle_list_projects()
        elif path == "/api/projects/files":
            if not self._require_user_auth("user"): return
            self._handle_list_project_files()
        elif path == "/api/projects/file":
            # ملاحظة: parsed.path لا يحتوي علامة "?" أبدًا — كانت المقارنة السابقة
            # startswith("/api/projects/file?") لا تطابق أبدًا فكان الطلب يقع في 404.
            if not self._require_user_auth("user"): return
            self._handle_read_project_file(path)
        else:
            self._send_json(404, {"error": {"message": "Not found: " + path}})

    # ===== POST =====
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length > 0 else b""
        if path == "/api/desktop/shutdown":
            if self._desktop_authorized():
                self._send_json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        # طبقة الأمان الموحدة لكل الطلبات بما فيها /api/login —
        # كانت نقطة الدخول تتجاوز الفحص سابقًا فكانت محاولات التخمين بلا حد للمعدل.
        if not self._security_check(allow_crawlers_override=False):
            return
        # نقطة تسجيل الدخول للوحة الإدارة — لا تتطلب مفتاح API لكنها خاضعة
        # لقائمة IP وتحديد المعدل وحظر الزواحف أعلاه.
        if path == "/api/login":
            self._handle_login(body)
            return

        if path == "/api/providers":
            if not self._require_auth(): return
            self._handle_add_provider(body)
        elif path.startswith("/api/providers/") and path.endswith("/keys/reset"):
            if not self._require_auth(): return
            pid = path[len("/api/providers/"):-len("/keys/reset")]
            self._handle_reset_provider_keys(pid)
        elif path == "/api/chains":
            if not self._require_auth(): return
            self._handle_add_chain(body)
        elif path == "/api/hidden":
            if not self._require_auth(): return
            self._handle_set_hidden(body)
        elif path == "/api/import":
            if not self._require_auth(): return
            self._handle_import(body)
        elif path == "/api/auth":
            # استثناء: /api/auth لا يتطلب مصادقة مسبقة (للسماح بتعطيلها)
            self._handle_set_auth(body)
        elif path == "/api/security":
            # تعديل إعدادات الأمن — يتطلب مفتاح API (أو جلسة إدارة إن كانت مُفعّلة)
            if not self._require_admin_or_api(): return
            self._handle_security_set(body)
        elif path == "/api/logout":
            self._handle_logout()
        elif path == "/api/usage/reset":
            if not self._require_auth(): return
            reset_usage()
            self._send_json(200, {"ok": True})
        elif path == "/api/cache/invalidate":
            if not self._require_auth(): return
            cache_invalidate()
            self._send_json(200, {"ok": True, "message": "تم إفراغ الذاكرة المؤقتة"})
        elif path == "/api/cache/config":
            if not self._require_auth(): return
            self._handle_cache_config(body)
        elif path == "/api/circuit/config":
            if not self._require_auth(): return
            self._handle_circuit_config(body)
        elif path == "/api/memory":
            if not self._require_auth(): return
            self._handle_add_memory(body)
        elif path == "/api/memory/toggle":
            if not self._require_auth(): return
            self._handle_toggle_memory(body)
        elif path == "/api/memory/delete":
            if not self._require_auth(): return
            self._handle_delete_memory(body)
        elif path == "/api/tools/execute":
            if not self._require_auth(): return
            self._handle_execute_tool(body)
        elif path == "/api/circuit/reset":
            if not self._require_auth(): return
            circuit_reset()
            self._send_json(200, {"ok": True, "message": "تمت إعادة ضبط كل القواطع"})
        elif path == "/api/playground/chat":
            if not self._require_auth(): return
            self._handle_playground_chat(body)
        elif path == "/v1/chat/completions":
            if not self._require_auth(): return
            self._handle_chat(body)
        elif path == "/v1/completions":
            if not self._require_auth(): return
            self._handle_chat(body, legacy=True)
        elif path == "/v1/embeddings":
            if not self._require_auth(): return
            self._handle_embeddings(body)
        elif path == "/v1/images/generations":
            if not self._require_auth(): return
            self._handle_images(body)
        elif path == "/v1/audio/transcriptions":
            if not self._require_auth(): return
            self._handle_audio(body, mode="transcriptions")
        elif path == "/v1/audio/speech":
            if not self._require_auth(): return
            self._handle_audio(body, mode="speech")
        # ===== [جديد v3.0] مسارات POST للمستخدمين والدردشة والمشاريع =====
        elif path == "/api/users/login":
            self._handle_user_login(body)
        elif path == "/api/users/logout":
            if not self._require_user_auth("user"): return
            self._handle_user_logout()
        elif path == "/api/users":
            if not self._require_user_auth("admin"): return
            self._handle_create_user(body)
        elif path == "/api/chats":
            if not self._require_user_auth("user"): return
            self._handle_save_chat(body)
        elif path == "/api/chats/delete":
            if not self._require_user_auth("user"): return
            self._handle_delete_chat(body)
        elif path == "/api/projects":
            if not self._require_user_auth("user"): return
            self._handle_create_project(body)
        elif path == "/api/projects/delete":
            if not self._require_user_auth("user"): return
            self._handle_delete_project(body)
        elif path == "/api/projects/upload":
            if not self._require_user_auth("user"): return
            self._handle_upload_project_file(body)
        else:
            self._send_json(404, {"error": {"message": "Not found: " + path}})

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        # طبقة الأمان الموحدة (IP allowlist + rate limit + crawler blocking) —
        # كانت مفقودة سابقًا فتتجاوز PUT قائمة IP المسموح بها وتحديد المعدل.
        if not self._security_check():
            return
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length > 0 else b""
        if not self._require_auth(): return
        if path.startswith("/api/providers/"):
            pid = path[len("/api/providers/"):]
            self._handle_update_provider(pid, body)
        elif path.startswith("/api/chains/"):
            alias = path[len("/api/chains/"):]
            self._handle_update_chain(alias, body)
        # ===== [جديد v3.0] تحديث مستخدم =====
        elif path.startswith("/api/users/"):
            uid = path[len("/api/users/"):]
            if not self._require_user_auth("admin"): return
            self._handle_update_user(uid, body)
        else:
            self._send_json(404, {"error": {"message": "Not found: " + path}})

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        # طبقة الأمان الموحدة — كانت مفقودة سابقًا فتتجاوز DELETE قائمة IP المسموح بها وتحديد المعدل
        if not self._security_check():
            return
        if not self._require_auth(): return
        if path.startswith("/api/providers/"):
            pid = path[len("/api/providers/"):]
            self._handle_delete_provider(pid)
        elif path.startswith("/api/chains/"):
            alias = path[len("/api/chains/"):]
            self._handle_delete_chain(alias)
        elif path.startswith("/api/circuit/"):
            pid = path[len("/api/circuit/"):]
            circuit_reset(pid)
            self._send_json(200, {"ok": True, "message": "تمت إعادة ضبط قاطع المزود", "provider": pid})
        elif path.startswith("/api/memory/"):
            mid = path[len("/api/memory/"):]
            self._handle_delete_memory_by_id(mid)
        # ===== [جديد v3.0] حذف مستخدم / ملف مشروع =====
        elif path.startswith("/api/users/"):
            uid = path[len("/api/users/"):]
            if not self._require_user_auth("admin"): return
            self._handle_delete_user(uid)
        elif path.startswith("/api/projects/file/"):
            rest = path[len("/api/projects/file/"):]
            if not self._require_user_auth("user"): return
            self._handle_delete_project_file(rest)
        else:
            self._send_json(404, {"error": {"message": "Not found: " + path}})

    # ===== الصفحة الإدارية =====
    def _serve_admin(self):
        html = ADMIN_HTML
        payload = html.encode("utf-8")
        self.send_response(200)
        self._set_cors()
        self._set_security_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _require_admin_or_api(self):
        """لإعدادات الأمان الحساسة: اقبل مفتاح API صالح أو جلسة إدارة مُفعّلة.
        إن لم تكن جلسات الإدارة مُفعّلة، فالمفتاح كافٍ (وضع anykey الافتراضي)."""
        sec = get_security_config()
        # إن كانت جلسات الإدارة مُفعّلة، نشترط إما جلسة صالحة أو مفتاح API
        auth = self.headers.get("Authorization", "")
        if check_auth(auth):
            return True
        # إن لم تُهيّأ المفاتيح بعد (anykey)، نسمح بالوصول لتمكين الإعداد الأولي
        if not get_gateway_api_key():
            return True
        self._auth_fail()
        return False

    def _serve_login_page(self):
        """صفحة تسجيل الدخول للوحة الإدارة (عند تفعيل الجلسات)."""
        sec = get_security_config()
        if not sec.get("adminEnabled", False):
            # إن لم تُفعّل الجلسات، نُعيد التوجيه للوحة الإدارة
            self.send_response(302)
            self._set_security_headers()
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        payload = LOGIN_PAGE_HTML.encode("utf-8")
        self.send_response(200)
        self._set_security_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _handle_security_status(self):
        """يُرجع حالة الأمان العامة (للعرض العام، بدون أسرار)."""
        sec = get_security_config()
        self._send_json(200, {
            "adminEnabled": bool(sec.get("adminEnabled", False)),
            "adminUsernameSet": bool(sec.get("adminUsername", "")),
            "allowlistActive": bool(sec.get("allowlist", [])),
            "allowlistCount": len(sec.get("allowlist", [])),
            "rateLimitPerMin": int(sec.get("rateLimitPerMin", 0)),
            "blockCrawlers": bool(sec.get("blockCrawlers", True)),
            "gatewayApiKeySet": bool(get_gateway_api_key()),
            "activeSessions": len(_admin_sessions),
        })

    # ===== [جديد] إدارة الذاكرة الدائمة (Memory) والأدوات (Agent Tools) =====
    def _handle_get_memory(self):
        memories = load_memories()
        self._send_json(200, {"ok": True, "memories": memories})

    def _handle_add_memory(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        text = str(data.get("text") or "").strip()
        if not text:
            self._send_json(400, {"error": {"message": "نص الذاكرة مطلوب"}})
            return
        category = str(data.get("category") or "user_pref").strip()
        memories = load_memories()
        new_mem = {
            "id": f"mem_{uuid.uuid4().hex[:8]}",
            "text": text,
            "category": category,
            "enabled": True,
            "createdAt": int(time.time()),
        }
        memories.insert(0, new_mem)
        save_memories(memories)
        self._send_json(201, {"ok": True, "memory": new_mem})

    def _handle_toggle_memory(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        mid = str(data.get("id") or "").strip()
        memories = load_memories()
        found = False
        for m in memories:
            if m.get("id") == mid:
                m["enabled"] = not m.get("enabled", True)
                found = True
                break
        if found:
            save_memories(memories)
            self._send_json(200, {"ok": True, "memories": memories})
        else:
            self._send_json(404, {"error": {"message": "الذاكرة غير موجودة"}})

    def _handle_delete_memory(self, body):
        try:
            data = json.loads(body)
        except Exception:
            data = {}
        mid = str(data.get("id") or "").strip()
        self._handle_delete_memory_by_id(mid)

    def _handle_delete_memory_by_id(self, mid):
        memories = load_memories()
        filtered = [m for m in memories if m.get("id") != mid]
        save_memories(filtered)
        self._send_json(200, {"ok": True, "deleted": mid, "remaining": len(filtered)})

    def _handle_get_tools(self):
        self._send_json(200, {"ok": True, "tools": AGENT_TOOLS_MANIFEST})

    def _handle_execute_tool(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        tool_name = str(data.get("tool") or "").strip()
        args = data.get("args") or {}
        res = execute_agent_tool(tool_name, args)
        self._send_json(200, {"ok": "error" not in res, "result": res, "tool": tool_name})

    def _handle_security_get(self):
        """يُرجع إعدادات الأمان الكاملة (يتطلب مصادقة)."""
        sec = get_security_config()
        # لا نُرجع الهاش
        self._send_json(200, {
            "adminEnabled": bool(sec.get("adminEnabled", False)),
            "adminUsername": sec.get("adminUsername", ""),
            "adminPasswordSet": bool(sec.get("adminPasswordHash", "")),
            "allowlist": sec.get("allowlist", []),
            "rateLimitPerMin": int(sec.get("rateLimitPerMin", 0)),
            "blockCrawlers": bool(sec.get("blockCrawlers", True)),
            "trustProxyHeaders": bool(sec.get("trustProxyHeaders", False)),
            "activeSessions": len(_admin_sessions),
        })

    def _handle_security_set(self, body):
        """يحدّث إعدادات الأمان. حقول الـ password تُهاش تلقائيًا."""
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        updates = {}
        if "adminEnabled" in data:
            updates["adminEnabled"] = bool(data["adminEnabled"])
        if "adminUsername" in data:
            updates["adminUsername"] = str(data["adminUsername"]).strip()
        if "adminPassword" in data:
            pwd = str(data["adminPassword"])
            if pwd:
                updates["adminPasswordHash"] = hash_password(pwd)
            elif data.get("clearPassword"):
                updates["adminPasswordHash"] = ""
        if "allowlist" in data:
            al = data["allowlist"]
            if isinstance(al, list):
                updates["allowlist"] = [str(s).strip() for s in al if str(s).strip()]
            elif isinstance(al, str):
                updates["allowlist"] = [s.strip() for s in al.split("\n") if s.strip()]
        if "rateLimitPerMin" in data:
            try:
                updates["rateLimitPerMin"] = max(0, int(data["rateLimitPerMin"]))
            except Exception:
                updates["rateLimitPerMin"] = 0
        if "blockCrawlers" in data:
            updates["blockCrawlers"] = bool(data["blockCrawlers"])
        if "trustProxyHeaders" in data:
            updates["trustProxyHeaders"] = bool(data["trustProxyHeaders"])
        if not updates:
            self._send_json(400, {"error": {"message": "لا حقول لتحديثها"}})
            return
        set_security_config(updates)
        # إن عُدّل اسم المستخدم/كلمة المرور أو عُطّلت الجلسات، نُنهي كل الجلسات الحالية
        if "adminPasswordHash" in updates or "adminEnabled" in updates or "adminUsername" in updates:
            revoke_all_admin_sessions()
        self._send_json(200, {"ok": True, "updated": list(updates.keys())})

    def _handle_login(self, body):
        """مصادقة الإدارة: تتحقق من username/password وتُنشئ جلسة (Set-Cookie)."""
        sec = get_security_config()
        if not sec.get("adminEnabled", False):
            self._send_json(403, {"error": {"message": "تسجيل الدخول للوحة الإدارة غير مُفعّل. فعّله من تبويب الأمان (يتطلب مفتاح API)."}})
            return
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        # تحقق بطيء عمدًا لمقاومة هجمات التخمين (0.2s)
        time.sleep(0.2)
        stored_user = sec.get("adminUsername", "")
        stored_hash = sec.get("adminPasswordHash", "")
        if not stored_user or not stored_hash:
            self._send_json(401, {"error": {"message": "لم تُهيّأ بيانات الإدارة بعد."}})
            return
        if not hmac.compare_digest(username, stored_user) or not verify_password(password, stored_hash):
            self._send_json(401, {"error": {"message": "اسم المستخدم أو كلمة المرور غير صحيحة"}})
            return
        # نجاح — أنشئ الجلسة
        ip = self._client_ip()
        token = create_admin_session(ip)
        self.send_response(200)
        self._set_cors()
        self._set_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        # Cookie: HttpOnly (لا يصل لها JS)، SameSite=Lax، ينتهي بعد SESSION_TTL
        cookie = "gw_admin_session=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (token, SESSION_TTL)
        # إن كان الاتصال عبر HTTPS (خلف وكيل عكسي)، أضف Secure
        if self.headers.get("X-Forwarded-Proto", "") == "https":
            cookie += "; Secure"
        self.send_header("Set-Cookie", cookie)
        payload = json.dumps({"ok": True, "sessionToken": token, "expiresIn": SESSION_TTL}, ensure_ascii=False).encode("utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _handle_logout(self):
        """إنهاء جلسة الإدارة الحالية."""
        token = None
        cookie = self.headers.get("Cookie", "")
        if cookie:
            for part in cookie.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "gw_admin_session":
                    token = v
                    break
        if not token:
            token = self.headers.get("X-Admin-Session", "")
        if token:
            revoke_admin_session(token)
        # امسح الكوكي
        self.send_response(200)
        self._set_cors()
        self._set_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Set-Cookie", "gw_admin_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
        payload = json.dumps({"ok": True}).encode("utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _handle_info(self):
        providers = get_providers()
        total_models = 0
        visible_models = 0
        for p in providers:
            try:
                models = get_cached_models(p["id"], p)
                total_models += len(models)
                if is_provider_visible(p["id"]):
                    visible_models += len(models)
            except Exception:
                pass
        gateway_key = get_gateway_api_key()
        client_ip = self.client_address[0]
        is_loopback = False
        try:
            is_loopback = ipaddress.ip_address(client_ip).is_loopback
        except Exception:
            is_loopback = client_ip in ("127.0.0.1", "::1", "localhost")

        info_payload = {
            "baseUrl": f"http://{HOST}:{PORT}/v1",
            "apiKeySet": bool(gateway_key),
            "apiKeyMasked": _mask_key(gateway_key) if gateway_key else "anykey",
            "authEnabled": bool(gateway_key),
            "api": "openai-completions",
            "providersCount": len(providers),
            "chainsCount": len(get_chains()),
            "modelsCount": visible_models,
            "modelsTotal": total_models,
            "hiddenCount": len(get_hidden_models()),
            "version": "2.1",
        }
        if is_loopback and gateway_key:
            info_payload["localApiKey"] = gateway_key
        self._send_json(200, info_payload)

    def _handle_health(self):
        providers = get_providers()
        statuses = {}
        for p in providers:
            h = get_provider_health(p["id"])
            statuses[p["id"]] = h
        ok = all(h["status"] != "fail" for h in statuses.values()) if statuses else True
        self._send_json(200 if ok else 503, {"ok": ok, "providers": statuses})

    # ===== /api/providers =====
    def _handle_list_providers(self):
        providers = get_providers()
        safe = []
        for p in providers:
            models = []
            try:
                models = get_cached_models(p["id"], p)
            except Exception:
                pass
            keys_status = key_pool_status(p)
            safe.append({
                "id": p["id"],
                "name": p.get("name", p["id"]),
                "baseUrl": p.get("baseUrl", ""),
                "apiType": p.get("apiType", "openai"),
                "authStyle": p.get("authStyle", "bearer"),
                "apiKeyMasked": _mask_key(p.get("apiKey", "")),
                "apiKey": p.get("apiKey", ""),
                "apiKeys": p.get("apiKeys", []),
                "keysCount": len(provider_keys(p)) or (1 if p.get("apiKey") else 0),
                "keysStatus": keys_status,
                "modelsCount": len(models),
                "modelsSample": models[:8],
                "health": get_provider_health(p["id"]),
            })
        self._send_json(200, {"providers": safe})

    def _handle_add_provider(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        name = (data.get("name") or "").strip()
        base_url = (data.get("baseUrl") or "").strip()
        api_key = (data.get("apiKey") or "").strip()
        custom_id = (data.get("id") or "").strip()
        if not base_url or not api_key:
            self._send_json(400, {"error": {"message": "baseUrl و apiKey مطلوبان"}})
            return
        if not name:
            name = _guess_name(base_url)
        # نوع الواجهة وأسلوب المصادقة (الافتراضي: openai/bearer — manus يستخدم api_key)
        api_type = (data.get("apiType") or "openai").strip().lower()
        if api_type not in ("openai", "manus"):
            api_type = "openai"
        auth_style = (data.get("authStyle") or ("api_key" if api_type == "manus" else "bearer")).strip().lower()
        if auth_style not in ("bearer", "api_key", "x_api_key"):
            auth_style = "bearer"
        # [جديد] مفاتيح احتياطية للتدوير (apiKeys: قائمة) — تُدمج فريدة بعد الأساسي
        backup_keys = []
        if isinstance(data.get("apiKeys"), list):
            backup_keys = [k.strip() for k in data["apiKeys"] if isinstance(k, str) and k.strip()]
        elif isinstance(data.get("apiKey2"), str) and data.get("apiKey2").strip():
            backup_keys = [data["apiKey2"].strip()]
        pid = unique_id(slugify(custom_id or name))
        providers = get_providers()
        new_p = {"id": pid, "name": name, "baseUrl": base_url, "apiKey": api_key,
                 "apiType": api_type, "authStyle": auth_style}
        if backup_keys:
            new_p["apiKeys"] = [k for k in backup_keys if k != api_key]
        providers.append(new_p)
        set_providers(providers)
        invalidate_cache(pid)
        self._send_json(201, {"id": pid, "name": name, "baseUrl": base_url,
                              "apiType": api_type, "authStyle": auth_style})

    def _handle_update_provider(self, pid, body):
        providers = get_providers()
        target = None
        for p in providers:
            if p["id"] == pid:
                target = p
                break
        if not target:
            self._send_json(404, {"error": {"message": "المزود غير موجود"}})
            return
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        if data.get("name"):
            target["name"] = data["name"].strip()
        if data.get("baseUrl"):
            target["baseUrl"] = data["baseUrl"].strip()
        if data.get("apiKey"):
            target["apiKey"] = data["apiKey"].strip()
        # [جديد] تحديث مجموعة المفاتيح: apiKey أساسي + apiKeys احتياطية
        if isinstance(data.get("apiKeys"), list):
            new_backups = [k.strip() for k in data["apiKeys"] if isinstance(k, str) and k.strip()]
            primary = target.get("apiKey", "")
            target["apiKeys"] = [k for k in new_backups if k != primary]
            if target["apiKeys"]:
                target["apiKeys"] = list(dict.fromkeys(target["apiKeys"]))
            reset_key_pool(pid)
        if data.get("apiType") in ("openai", "manus"):
            target["apiType"] = data["apiType"]
        if data.get("authStyle") in ("bearer", "api_key", "x_api_key"):
            target["authStyle"] = data["authStyle"]
        set_providers(providers)
        invalidate_cache(pid)
        self._send_json(200, {"id": pid})

    def _handle_delete_provider(self, pid):
        providers = get_providers()
        new = [p for p in providers if p["id"] != pid]
        if len(new) == len(providers):
            self._send_json(404, {"error": {"message": "المزود غير موجود"}})
            return
        set_providers(new)
        invalidate_cache(pid)
        # إزالة الموديلات المخفاة المرتبطة بالمزود المحذوف
        hidden = get_hidden_models()
        hidden = [h for h in hidden if not h.startswith(pid + "/")]
        set_hidden_models(hidden)
        # إزالة المزود من أي سلسلة
        chains = get_chains()
        for c in chains:
            c["members"] = [m for m in c.get("members", []) if not m.startswith(pid + "/")]
        set_chains(chains)
        self._send_json(200, {"deleted": pid})

    def _handle_reset_provider_keys(self, pid):
        """تصفير دورة مجموعة المفاتيح: إلغاء التهدئة وإعادة المؤشر من الصفر."""
        if not find_provider(pid):
            self._send_json(404, {"error": {"message": "المزود غير موجود"}})
            return
        reset_key_pool(pid)
        self._send_json(200, {"ok": True, "message": "تمت إعادة ضبط دورة المفاتيح وفترات التهدئة", "provider": pid})

    def _handle_test_provider(self, pid):
        p = find_provider(pid)
        if not p:
            self._send_json(404, {"error": {"message": "المزود غير موجود"}})
            return
        invalidate_cache(pid)
        # تحديث الحالة الصحية
        ok, msg = probe_provider(p)
        set_provider_health(pid, "ok" if ok else "fail")
        if not ok:
            self._send_json(200, {"ok": False, "step": "models", "error": msg, "models": [], "health": get_provider_health(pid)})
            return
        models = []
        try:
            models = get_cached_models(pid, p, force_refresh=True)
        except Exception as e:
            self._send_json(200, {"ok": False, "step": "models", "error": str(e), "models": [], "health": get_provider_health(pid)})
            return
        if not models:
            self._send_json(200, {"ok": False, "step": "models", "error": "لا توجد موديلات أو فشل الجلب", "models": [], "health": get_provider_health(pid)})
            return
        # اختبار محادثة بأول موديل
        test_body = json.dumps({
            "model": models[0],
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 10,
            "stream": False,
        }).encode()
        test_pool_key, test_pool_idx = pick_provider_key(p)
        if p.get("apiType") == "manus":
            # Manus: اختبار محادثة عبر المحوّل (إنشاء مهمة + polling)
            status, resp_body, _err = manus_chat_complete(p, models[0],
                                                           {"messages": [{"role": "user", "content": "ping"}]})
            headers = {}
        else:
            status, headers, resp_body = upstream_request(
                p["baseUrl"], "/chat/completions", method="POST",
                api_key=test_pool_key or p.get("apiKey", ""), body=test_body,
            )
            mark_key_result(p, test_pool_idx, status == 200)
        if status == 200:
            reply = ""
            try:
                reply = json.loads(resp_body).get("choices", [{}])[0].get("message", {}).get("content", "")
            except Exception:
                pass
            self._send_json(200, {"ok": True, "models": models, "reply": reply, "httpStatus": status, "health": get_provider_health(pid)})
        else:
            err = ""
            try:
                err = json.loads(resp_body).get("error", {}).get("message", "")
            except Exception:
                err = resp_body.decode("utf-8", errors="replace")[:300]
            self._send_json(200, {"ok": False, "step": "chat", "models": models, "error": err, "httpStatus": status, "health": get_provider_health(pid)})

    def _handle_refresh_provider(self, pid):
        p = find_provider(pid)
        if not p:
            self._send_json(404, {"error": {"message": "المزود غير موجود"}})
            return
        invalidate_cache(pid)
        models = get_cached_models(pid, p, force_refresh=True)
        self._send_json(200, {"id": pid, "models": models, "count": len(models)})

    def _handle_probe_all(self):
        providers = get_providers()
        results = {}
        for p in providers:
            ok, msg = probe_provider(p)
            set_provider_health(p["id"], "ok" if ok else "fail")
            results[p["id"]] = {"ok": ok, "message": msg, "health": get_provider_health(p["id"])}
        self._send_json(200, {"ok": True, "providers": results})

    def _handle_probe_provider(self, pid):
        p = find_provider(pid)
        if not p:
            self._send_json(404, {"error": {"message": "المزود غير موجود"}})
            return
        ok, msg = probe_provider(p)
        set_provider_health(pid, "ok" if ok else "fail")
        self._send_json(200, {"id": pid, "ok": ok, "message": msg, "health": get_provider_health(pid)})

    # ===== [ميزة 1/2] إحصائيات الذاكرة المؤقتة والقواطع =====
    def _handle_cache_stats(self):
        stats = cache_stats()
        # نُضيف زمن نشوء أقدم/أحدث إدخال لرؤية التوزيع
        with _response_cache_lock:
            if _response_cache:
                ts_vals = [e["ts"] for e in _response_cache.values()]
                stats["oldestAge"] = round(time.time() - min(ts_vals), 1)
                stats["newestAge"] = round(time.time() - max(ts_vals), 1)
            else:
                stats["oldestAge"] = None
                stats["newestAge"] = None
        self._send_json(200, stats)

    def _handle_cache_config(self, body):
        """ضبط TTL للذاكرة المؤقتة (0 = تعطيل)."""
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        ttl = int(data.get("ttlSeconds", 300))
        if ttl < 0:
            ttl = 0
        cfg = load_config()
        cfg.setdefault("cache", {})["ttlSeconds"] = ttl
        save_config(cfg)
        # إن عُطّل التخزين، نُفرّغ ما هو مخزّن
        if ttl == 0:
            cache_invalidate()
        self._send_json(200, {"ok": True, "ttlSeconds": ttl, "enabled": ttl > 0})

    def _handle_circuit_config(self, body):
        try:
            data = json.loads(body)
            if not isinstance(data, dict) or not data:
                raise ValueError("Expected a non-empty settings object")
            limits = {"failureThreshold": 100, "recoveryTimeoutSecs": 86400, "halfOpenProbes": 100}
            if any(key not in limits for key in data):
                raise ValueError("Unknown circuit setting")
            for key, value in data.items():
                if type(value) is not int or not 1 <= value <= limits[key]:
                    raise ValueError("%s must be an integer between 1 and %d" % (key, limits[key]))
        except (ValueError, TypeError) as exc:
            self._send_json(400, {"error": {"message": str(exc)}})
            return
        with _config_lock:
            settings = circuit_settings()
            settings.update(data)
            cfg = load_config()
            cfg["circuit"] = settings
            save_config(cfg)
        self._send_json(200, {"ok": True, "config": settings})

    def _handle_circuit_list(self):
        """يُرجع حالة القواطع لكل المزودين مع زمن الاستجابة المتوسط."""
        out = []
        for p in get_providers():
            pid = p["id"]
            cs = circuit_state(pid)
            out.append({
                "providerId": pid,
                "providerName": p.get("name", pid),
                "state": cs["state"],
                "fails": cs.get("fails", 0),
                "openedAt": cs.get("opened_at", 0),
                "openedAgo": round(time.time() - cs.get("opened_at", time.time()), 1) if cs["state"] == "open" else None,
                "avgLatencyMs": avg_latency_ms(pid),
                "health": get_provider_health(pid),
            })
        self._send_json(200, {
            "providers": out,
            "config": {
                "failThreshold": circuit_settings()["failureThreshold"],
                "openSeconds": circuit_settings()["recoveryTimeoutSecs"],
                "halfOpenProbes": circuit_settings()["halfOpenProbes"],
            }
        })

    # ===== [ميزة 3] Playground =====
    def _handle_playground_models(self):
        """يُرجع قائمة الموديلات المتاحة للاختبار في Playground (تشمل السلاسل)."""
        merged = get_merged_models(include_hidden=False, include_failed=False)
        models = [{"id": m["id"], "label": m["id"], "provider": m["owned_by"],
                   "health": m.get("providerHealth", "unknown")} for m in merged]
        # نُضيف السلاسل كخيارات أيضًا
        for c in get_chains():
            models.append({
                "id": c.get("alias", ""),
                "label": c.get("alias", "") + " (سلسلة)",
                "provider": "chain",
                "health": "chain",
                "strategy": chain_strategy(c),
                "members": c.get("members", []),
            })
        self._send_json(200, {"models": models, "count": len(models)})

    def _handle_playground_chat(self, body):
        """نقطة اختبار مخصصة للـ Playground: تحليل طلب وعرض تفاصيل التوجيه.
        تدعم streaming وnon-streaming، وتُرجع بيانات وصفية (مزود مستخدم، زمن، تكلفة)."""
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        model = data.get("model", "")
        want_stream = bool(data.get("stream", False))

        # نُحدد مسبقًا المزود/السلسلة المستهدف لإرجاع بيانات وصفية
        meta = {"requestedModel": model, "stream": want_stream}
        chain = find_chain(model)
        if chain:
            members = chain_resolve_members(chain)
            ordered = select_chain_member_order(chain, members)
            meta["chain"] = {
                "alias": chain.get("alias"),
                "strategy": chain_strategy(chain),
                "members": chain.get("members", []),
                "orderedTries": [f"{m[0]['id']}/{m[1]}" for m in ordered],
            }
        else:
            provider, original_model = resolve_model(model)
            if provider:
                meta["resolvedProvider"] = provider["id"]
                meta["resolvedModel"] = original_model
                meta["providerHealth"] = get_provider_health(provider["id"])
                meta["circuitState"] = circuit_state(provider["id"])["state"]

        # للوضع غير المتدفق: نُرجع JSON موحّد مع البيانات الوصفية
        if not want_stream:
            t0 = time.time()
            # نعيد استخدام نفس منطق _handle_chat عبر استدعاء داخلي يلتقط الرد
            # الطريقة الأبسط: نوجّه طلبًا حقيقيًا ونعيد بنيته + meta
            upstream_path = "/chat/completions"
            provider, original_model = resolve_model(model)
            if not provider and not chain:
                self._send_json(404, {"error": {"message": "لا يوجد مزود مُهيّأ"}})
                return
            if chain and members:
                # نوجّه لأول عضو حيّ فقط للاختبار السريع
                ordered = select_chain_member_order(chain, members)
                if not ordered:
                    self._send_json(404, {"error": {"message": "لا أعضاء صالحين"}})
                    return
                provider, original_model = ordered[0]
                meta["usedProvider"] = provider["id"]
                meta["usedModel"] = original_model
            elif provider:
                meta["usedProvider"] = provider["id"]
                meta["usedModel"] = original_model
            # اقرأ الإعدادات من الطلب (messages, temperature, max_tokens, ...)
            req_body = json.dumps({
                "model": original_model if (provider and not chain) else (original_model if chain else model),
                "messages": data.get("messages", []),
                "temperature": data.get("temperature", 1.0),
                "max_tokens": data.get("max_tokens", 1024),
                "stream": False,
            }).encode("utf-8")
            pg_pool_key, pg_pool_idx = pick_provider_key(provider)
            status, headers, resp_body = upstream_request(
                provider["baseUrl"], upstream_path, method="POST",
                api_key=pg_pool_key or provider.get("apiKey", ""), body=req_body,
            )
            mark_key_result(provider, pg_pool_idx, status == 200)
            latency = (time.time() - t0) * 1000
            meta["latencyMs"] = round(latency, 1)
            meta["status"] = status
            if status == 200:
                set_provider_health(provider["id"], "ok")
                circuit_record_success(provider["id"])
                record_latency(provider["id"], latency, ok=True)
            # عدّ الرموز والتكلفة
            try:
                u = json.loads(resp_body).get("usage", {}) if status == 200 else {}
                ti, to = int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0))
                pin, pout = get_price(original_model)
                meta["tokensIn"] = ti
                meta["tokensOut"] = to
                meta["costIn"] = round(ti * pin / 1000.0, 6)
                meta["costOut"] = round(to * pout / 1000.0, 6)
                meta["costTotal"] = round(meta["costIn"] + meta["costOut"], 6)
                record_usage(provider["id"], model, ti, to, latency, ok=(status == 200), stream=False)
            except Exception:
                pass
            # أعد بناء الرد: نفصله عن الميتا
            try:
                rdata = json.loads(resp_body)
                if isinstance(rdata, dict):
                    if "model" in rdata:
                        rdata["model"] = f"{provider['id']}/{original_model}"
                    if "choices" in rdata and rdata["choices"]:
                        msg = rdata["choices"][0].get("message", {}).get("content", "")
                        meta["content"] = msg
                    meta["finishReason"] = rdata.get("choices", [{}])[0].get("finish_reason")
                resp_body = json.dumps(rdata, ensure_ascii=False).encode("utf-8")
            except Exception:
                pass
            self._send_json(200, {"meta": meta, "response": json.loads(resp_body) if resp_body else None,
                                 "rawError": resp_body.decode("utf-8", "replace")[:500] if status != 200 else None})
            return

        # الوضع المتدفق: نعيد توجيه SSE مباشرة مع إرسال meta أولًا كحدث أول
        # نبسّط: نوجّه عبر نفس مسار chat العادي لكن نُرفق meta في ترويسة X-Playground-Meta
        meta_json = json.dumps(meta, ensure_ascii=False)
        # نوجّه الطلب للـ handler العادي لكن نحتاج تمرير meta — نعتمد على استخدام ترويسة
        # الأبسط: نُرجع meta فقط في ترويسة ثم نعيد توجيه SSE
        provider, original_model = resolve_model(model)
        if not provider and not chain:
            self._send_json(404, {"error": {"message": "لا يوجد مزود"}})
            return
        if chain and not chain_resolve_members(chain):
            self._send_json(404, {"error": {"message": "السلسلة بلا أعضاء"}})
            return
        # إعداد الطلب streaming
        req_body = json.dumps({
            "model": model,
            "messages": data.get("messages", []),
            "temperature": data.get("temperature", 1.0),
            "max_tokens": data.get("max_tokens", 1024),
            "stream": True,
        }).encode("utf-8")
        # نستدعي handler chat العادي عبر توجيه داخلي — لكن ذلك يكتب مباشرة على wfile
        # لذا نبني رد streaming يدويًا عبر forward_streaming
        if chain:
            ordered = select_chain_member_order(chain, chain_resolve_members(chain))
            provider, original_model = ordered[0] if ordered else (None, None)
        if not provider:
            self._send_json(500, {"error": {"message": "تعذّر تحديد مزود"}})
            return
        self.send_response(200)
        self._set_cors()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("X-Playground-Meta", meta_json[:200])  # مقتطف فقط (الحد الأقصى للترويسات)
        self.end_headers()
        # أرسل meta كحدث SSE أول
        meta_evt = b"event: meta\ndata: " + meta_json.encode("utf-8") + b"\n\n"
        size = format(len(meta_evt), "x").encode("ascii")
        self.wfile.write(size + b"\r\n" + meta_evt + b"\r\n")
        self.wfile.flush()
        # ثم توجيه الـ stream
        t0 = time.time()
        gen = forward_streaming(provider, original_model, req_body, "/chat/completions")
        # نستهلك حدث __status__
        first = next(gen, None)
        total_chars = 0
        try:
            for item in gen:
                if item[0] == "data":
                    chunk = item[1]
                    try:
                        txt = chunk.decode("utf-8", errors="replace")
                        for line in txt.split("\n"):
                            if line.startswith("data:") and '"content"' in line:
                                jp = line[5:].strip()
                                if jp != "[DONE]":
                                    d = json.loads(jp)
                                    for ch in d.get("choices", []):
                                        total_chars += len(ch.get("delta", {}).get("content", ""))
                    except Exception:
                        pass
                    sz = format(len(chunk), "x").encode("ascii")
                    self.wfile.write(sz + b"\r\n" + chunk + b"\r\n")
                    self.wfile.flush()
                elif item[0] == "error":
                    err = b"data: " + json.dumps({"error": {"message": item[1]}}, ensure_ascii=False).encode("utf-8") + b"\n\n"
                    sz = format(len(err), "x").encode("ascii")
                    self.wfile.write(sz + b"\r\n" + err + b"\r\n")
                    self.wfile.flush()
            done = b"data: [DONE]\n\n"
            sz = format(len(done), "x").encode("ascii")
            self.wfile.write(sz + b"\r\n" + done + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        latency = (time.time() - t0) * 1000
        ok = True
        if ok:
            set_provider_health(provider["id"], "ok")
            circuit_record_success(provider["id"])
            record_latency(provider["id"], latency, ok=True)
        tokens_out_est = max(1, total_chars // 4)
        record_usage(provider["id"], model, 0, tokens_out_est, latency, ok=ok, stream=True)

    # ===== /v1/models =====
    def _handle_v1_models(self):
        merged = get_merged_models(include_hidden=False, include_failed=False)
        # صيغة OpenAI الكلاسيكية: { object: list, data: [...] }
        data = [{"id": m["id"], "object": "model", "created": m["created"], "owned_by": m["owned_by"]} for m in merged]
        # إضافة الأسماء الرمزية الذكية (Smart Aliases) ليتعرف عليها Kilo Code تلقائيًا
        for alias in sorted(get_model_aliases().keys()):
            data.insert(0, {"id": alias, "object": "model", "created": int(time.time()), "owned_by": "netpro-router"})
        self._send_json(200, {"object": "list", "data": data})

    # ===== /v1/chat/completions (مع failover + موازنة أحمال + قاطع + ذاكرة مؤقتة) =====
    def _handle_chat(self, body, legacy=False):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        requested_model = data.get("model", "")
        want_stream = bool(data.get("stream", False))
        upstream_path = "/chat/completions" if not legacy else "/completions"
        t0 = time.time()

        # [جديد] حقن الذاكرة الدائمة تلقائيًا إذا كانت متوفرة (مثل OpenClaw Memory)
        mem_prompt = get_active_memory_prompt()
        if mem_prompt and isinstance(data.get("messages"), list):
            msgs = data["messages"]
            if msgs and msgs[0].get("role") == "system":
                msgs[0]["content"] = (msgs[0].get("content") or "") + mem_prompt
            else:
                msgs.insert(0, {"role": "system", "content": "You are a helpful assistant." + mem_prompt})
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")

        # [جديد] مهارات وأدوات الوكيل الذكي (Agent Skills ReAct Loop)
        tools_enabled = bool(data.get("tools_enabled") or data.get("agent_tools") or self.headers.get("X-Agent-Tools") == "true")
        if tools_enabled and isinstance(data.get("messages"), list):
            tools_guide = (
                "\n\n[أدوات الوكيل الذكي المتاحة لك - Agent Skills]:\n"
                "- calculator(expression=\"15 * 8450 / 100\") : حساب رياضي دقيق\n"
                "- datetime() : جلب الوقت والتاريخ واليوم الحالي\n"
                "- system_stats() : فحص حالة منصة النظام والبوابة\n"
                "- web_fetch(url=\"https://example.com\") : جلب محتوى وعنوان صفحة ويب\n"
                "إذا احتجت لاستخدام أداة لتوليد الإجابة، اكتب في بداية ردك هذا السطر فقط:\n"
                "[TOOL_CALL: name(param=\"value\")]\n"
            )
            msgs = data["messages"]
            if msgs and msgs[0].get("role") == "system":
                msgs[0]["content"] = (msgs[0].get("content") or "") + tools_guide
            else:
                msgs.insert(0, {"role": "system", "content": "You are a helpful assistant." + tools_guide})
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")

        # ----- [ميزة 4] الذاكرة المؤقتة: ابحث قبل أي توجيه (للطلبات غير المتدفقة فقط) -----
        if not want_stream and cache_ttl_seconds() > 0:
            ck = _cache_key(requested_model, body)
            cached = cache_get(ck)
            if cached:
                # إصابة في الذاكرة المؤقتة — أعد الرد فورًا
                resp_body = cached["resp_body"]
                self.send_response(200)
                self._set_cors()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_body)))
                self.send_header("X-Cache", "HIT")
                self.end_headers()
                self.wfile.write(resp_body)
                log_request({"type": "chat", "provider": "cache", "model": requested_model,
                             "status": 200, "latencyMs": round((time.time() - t0) * 1000, 1),
                             "ok": True, "stream": False, "cache": "hit"})
                return

        # هل هذا الموديل alias لسلسلة؟
        chain = find_chain(requested_model)
        if chain:
            members = chain_resolve_members(chain)
            if not members:
                self._send_json(404, {"error": {"message": "السلسلة '" + requested_model + "' لا تملك أعضاء صالحين"}})
                return
            # [ميزة 1] موازنة الأحمال: رتّب الأعضاء وفق سياسة السلسلة
            ordered_members = select_chain_member_order(chain, members)
            # جرّب كل عضو حتى ينجح أحدها
            last_err = None
            for prov, original_model in ordered_members:
                # [ميزة 2] القاطع: تخطَّ المزود المغلوب إلا لو كنا في half-open
                if is_circuit_open(prov["id"]):
                    if not circuit_record_half_open_probe(prov["id"]):
                        last_err = "circuit open"
                        continue
                try:
                    ok = self._try_chat_single(prov, original_model, body, want_stream,
                                                upstream_path, t0, requested_model,
                                                chain_alias=requested_model,
                                                cache_key=(ck if not want_stream else None))
                    if ok:
                        return
                    last_err = "member failed"
                except Exception as e:
                    last_err = str(e)
                    continue
            self._send_json(502, {"error": {"message": "كل أعضاء السلسلة فشلوا: " + (last_err or "unknown"), "chain": requested_model}})
            return

        # توجيه عادي
        provider, original_model = resolve_model(requested_model)
        if not provider:
            self._send_json(404, {"error": {"message": "لا يوجد مزود مُهيّأ. أضف مزودًا من واجهة الإدارة أولًا."}})
            return
        self._try_chat_single(provider, original_model, body, want_stream, upstream_path, t0,
                              requested_model,
                              cache_key=(ck if not want_stream else None))

    def _try_chat_single(self, provider, original_model, body, want_stream, upstream_path, t0,
                         requested_model, chain_alias=None, cache_key=None, _attempt=0):
        """يوجّه طلب محادثة لمزود واحد.
        يُرجع True إن نجح، False إن فشل (لفشل السلسلة).
        يشمل: موازنة الأحمال (عبر الترتيب)، القاطع، إعادة المحاولة التراجعية، الذاكرة المؤقتة."""
        pid = provider["id"]
        # مزودو المهام (Manus): مسار محوّل مستقل
        if provider.get("apiType") == "manus":
            return self._try_chat_manus(provider, original_model, body, want_stream, t0,
                                        requested_model, chain_alias=chain_alias, _attempt=_attempt)
        if want_stream:
            self._forward_stream(provider, original_model, body, upstream_path, requested_model, t0)
            return True
        # non-stream: نوجّه الطلب (مع إعادة كتابة اسم الموديل للاسم الأصلي عند المزود)
        pool_key, pool_idx = pick_provider_key(provider)
        rewritten = rewrite_request_body(body, original_model)
        status, headers, resp_body = upstream_request(
            provider["baseUrl"], upstream_path, method="POST",
            api_key=pool_key or provider.get("apiKey", ""), body=rewritten,
        )
        mark_key_result(provider, pool_idx, status == 200)
        latency = (time.time() - t0) * 1000

        # [ميزة 2] إعادة المحاولة التراجعية للفشل العابر (429/5xx/timeout)
        max_retries = 3
        if is_retryable_status(status) and _attempt < max_retries:
            # احترم ترويسة Retry-After إن وُجدت
            retry_after = headers.get("Retry-After") or headers.get("retry-after")
            wait = compute_backoff(_attempt, retry_after)
            # سجّل الفشل العابر
            circuit_record_failure(pid)
            record_usage(pid, requested_model, 0, 0, latency, ok=False, stream=False)
            log_request({"type": "chat", "provider": pid, "model": requested_model,
                         "status": status, "latencyMs": round(latency, 1), "ok": False,
                         "stream": False, "chain": chain_alias,
                         "error": "retryable %d (retry %d/%d after %.2fs)" % (status, _attempt + 1, max_retries, wait)})
            time.sleep(wait)
            return self._try_chat_single(provider, original_model, body, want_stream, upstream_path,
                                         t0, requested_model, chain_alias=chain_alias,
                                         cache_key=cache_key, _attempt=_attempt + 1)

        # ----- معالجة النتيجة النهائية -----
        retryable = is_retryable_status(status)
        if retryable and chain_alias is not None:
            set_provider_health(pid, "fail")
            circuit_record_failure(pid)
            record_usage(pid, requested_model, 0, 0, latency, ok=False, stream=False)
            log_request({"type": "chat", "provider": pid, "model": requested_model,
                         "status": status, "latencyMs": round(latency, 1), "ok": False,
                         "stream": False, "chain": chain_alias, "error": "retryable %d (exhausted)" % status})
            return False
        if status == 200:
            set_provider_health(pid, "ok")
            circuit_record_success(pid)
            record_latency(pid, latency, ok=True)
        elif status in (401, 403):
            set_provider_health(pid, "fail")
            circuit_record_failure(pid)
        # إعادة كتابة اسم الموديل في الرد مع دعم حلقة أدوات الوكيل (ReAct Tool Execution)
        try:
            rdata = json.loads(resp_body)
            if status == 200 and isinstance(rdata, dict):
                first_choice = rdata.get("choices", [{}])[0]
                first_msg = first_choice.get("message", {})
                first_content = first_msg.get("content", "")
                tool_name, tool_args, tool_res = parse_and_run_tool_call(first_content)
                if tool_name:
                    parsed_req = json.loads(body) if isinstance(body, (bytes, str)) else {}
                    followup_messages = list(parsed_req.get("messages", []))
                    followup_messages.append({"role": "assistant", "content": first_content})
                    followup_messages.append({
                        "role": "user",
                        "content": f"[نتيجة أداة {tool_name}]: {json.dumps(tool_res, ensure_ascii=False)}\nيرجى صياغة الجواب النهائي للمستخدم بناءً على هذه النتيجة بدقة."
                    })
                    followup_body = json.dumps({
                        "model": original_model,
                        "messages": followup_messages,
                        "stream": False,
                    }).encode("utf-8")
                    st2, _, resp2 = upstream_request(provider["baseUrl"], upstream_path, method="POST", api_key=pool_key or provider.get("apiKey", ""), body=followup_body)
                    if st2 == 200:
                        rdata2 = json.loads(resp2)
                        final_msg = rdata2.get("choices", [{}])[0].get("message", {})
                        final_msg["content"] = f"🛠️ [أداة {tool_name}]: {json.dumps(tool_args, ensure_ascii=False)} ➔ {json.dumps(tool_res, ensure_ascii=False)}\n\n{final_msg.get('content', '')}"
                        rdata = rdata2
            if isinstance(rdata, dict):
                if "model" in rdata:
                    rdata["model"] = f"{pid}/{original_model}"
                if "choices" in rdata:
                    for ch in rdata["choices"]:
                        if isinstance(ch, dict) and "model" in ch:
                            ch["model"] = f"{pid}/{original_model}"
            resp_body = json.dumps(rdata, ensure_ascii=False).encode("utf-8")
        except Exception:
            pass
        # تسجيل الاستخدام
        tokens_in = tokens_out = 0
        try:
            u = json.loads(resp_body) if status == 200 else {}
            usage = u.get("usage", {}) if isinstance(u, dict) else {}
            tokens_in = int(usage.get("prompt_tokens", 0))
            tokens_out = int(usage.get("completion_tokens", 0))
        except Exception:
            pass
        record_usage(pid, requested_model, tokens_in, tokens_out, latency, ok=(status == 200), stream=False)
        log_request({"type": "chat", "provider": pid, "model": requested_model,
                     "status": status, "latencyMs": round(latency, 1), "ok": status == 200,
                     "stream": False, "chain": chain_alias, "tokensIn": tokens_in, "tokensOut": tokens_out})
        # [ميزة 4] خزّن الرد الناجح في الذاكرة المؤقتة
        if status == 200 and cache_key is not None:
            cache_put(cache_key, resp_body, headers, stream=False)
        # إرسال الرد
        self.send_response(status)
        self._set_cors()
        ctype = headers.get("Content-Type") or headers.get("content-type") or "application/json"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(resp_body)))
        if cache_key is not None and cache_ttl_seconds() > 0:
            self.send_header("X-Cache", "MISS")
        self.end_headers()
        self.wfile.write(resp_body)
        return True

    def _forward_stream(self, provider, original_model, body_bytes, upstream_path, requested_model, t0, gen=None):
        """توجيه streaming مع تسجيل الاستخدام والصحة.
        gen اختياري: مولّد خارجي بنفس البروتوكول (يُستخدم لمحوّل Manus)."""
        if gen is None:
            gen = forward_streaming(provider, original_model, body_bytes, upstream_path)
        first = next(gen, None)
        status = 200
        if first and first[0] == "__status__":
            _, status, _ = first
        elif first and first[0] == "error":
            set_provider_health(provider["id"], "fail")
            self._send_json(502, {"error": {"message": first[1]}})
            return

        self.send_response(status)
        self._set_cors()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        seen_done = False
        total_out_chars = 0
        try:
            for item in gen:
                if item[0] == "data":
                    chunk = item[1]
                    if b"[DONE]" in chunk:
                        seen_done = True
                    # عدّ تقريبي للرموز في الـ stream (بالأحرف / 4)
                    try:
                        txt = chunk.decode("utf-8", errors="replace")
                        for line in txt.split("\n"):
                            if line.startswith("data:") and '"content"' in line:
                                jp = line[5:].strip()
                                if jp != "[DONE]":
                                    d = json.loads(jp)
                                    for ch in d.get("choices", []):
                                        c = ch.get("delta", {}).get("content", "")
                                        total_out_chars += len(c)
                    except Exception:
                        pass
                    size = format(len(chunk), "x").encode("ascii")
                    self.wfile.write(size + b"\r\n" + chunk + b"\r\n")
                    self.wfile.flush()
                elif item[0] == "error":
                    err_payload = b"data: " + json.dumps(
                        {"error": {"message": item[1]}}, ensure_ascii=False
                    ).encode("utf-8") + b"\n\n"
                    size = format(len(err_payload), "x").encode("ascii")
                    self.wfile.write(size + b"\r\n" + err_payload + b"\r\n")
                    self.wfile.flush()
            if not seen_done:
                done = b"data: [DONE]\n\n"
                size = format(len(done), "x").encode("ascii")
                self.wfile.write(size + b"\r\n" + done + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            sys.stderr.write("Stream forward error: %s\n" % str(e))

        latency = (time.time() - t0) * 1000
        ok = (status == 200)
        if ok:
            set_provider_health(provider["id"], "ok")
        else:
            set_provider_health(provider["id"], "fail")
        tokens_out_est = max(1, total_out_chars // 4)
        # تقدير الرموز الداخلة من طول الجسم
        tokens_in_est = 0
        try:
            bd = json.loads(body_bytes)
            for m in bd.get("messages", []):
                tokens_in_est += len(str(m.get("content", ""))) // 4
        except Exception:
            pass
        record_usage(provider["id"], requested_model, tokens_in_est, tokens_out_est, latency, ok=ok, stream=True)
        log_request({"type": "chat", "provider": provider["id"], "model": requested_model,
                     "status": status, "latencyMs": round(latency, 1), "ok": ok,
                     "stream": True, "tokensIn": tokens_in_est, "tokensOut": tokens_out_est})

    # ===== [جديد] مسار مزودي المهام (Manus) =====
    def _try_chat_manus(self, provider, original_model, body, want_stream, t0,
                        requested_model, chain_alias=None, _attempt=0):
        """توجيه طلب محادثة لمزود manus (task-based): إنشاء مهمة + polling
        وإعادة الرد بصيغة OpenAI. الـ streaming محاكى (تقسيم الرد النهائي).
        يُرجع True إن نجح الطلب بالكامل."""
        pid = provider["id"]
        # body يصل خامًا (bytes) من do_POST — نحلله إلى قاموس للمحوّل
        try:
            body_dict = json.loads(body) if isinstance(body, (bytes, bytearray)) else dict(body or {})
        except Exception:
            body_dict = {"messages": []}
        if want_stream:
            gen = manus_streaming(provider, original_model, body_dict)
            self._forward_stream(provider, original_model, body, "/v1/tasks", requested_model, t0, gen=gen)
            return True
        status, resp_body, err = manus_chat_complete(provider, original_model, body_dict)
        latency = (time.time() - t0) * 1000
        # إعادة المحاولة التراجعية للفشل العابر
        if is_retryable_status(status) and _attempt < 3:
            circuit_record_failure(pid)
            record_usage(pid, requested_model, 0, 0, latency, ok=False, stream=False)
            log_request({"type": "chat", "provider": pid, "model": requested_model,
                         "status": status, "latencyMs": round(latency, 1), "ok": False,
                         "stream": False, "chain": chain_alias, "manus": True,
                         "error": "retryable %d (retry %d/3)" % (status, _attempt + 1)})
            time.sleep(compute_backoff(_attempt, None))
            return self._try_chat_manus(provider, original_model, body, want_stream, t0,
                                        requested_model, chain_alias=chain_alias, _attempt=_attempt + 1)
        if status == 200:
            set_provider_health(pid, "ok")
            circuit_record_success(pid)
            record_latency(pid, latency, ok=True)
        else:
            set_provider_health(pid, "fail")
            circuit_record_failure(pid)
        tokens_in = tokens_out = 0
        try:
            u = json.loads(resp_body)
            usage = u.get("usage", {})
            tokens_in = int(usage.get("prompt_tokens", 0))
            tokens_out = int(usage.get("completion_tokens", 0))
        except Exception:
            pass
        record_usage(pid, requested_model, tokens_in, tokens_out, latency, ok=(status == 200), stream=False)
        log_request({"type": "chat", "provider": pid, "model": requested_model,
                     "status": status, "latencyMs": round(latency, 1), "ok": status == 200,
                     "stream": False, "chain": chain_alias, "manus": True,
                     "tokensIn": tokens_in, "tokensOut": tokens_out,
                     "error": err if err else None})
        self.send_response(status)
        self._set_cors()
        self._set_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        try:
            self.wfile.write(resp_body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return status == 200

    # ===== [ميزة 6] نقاط OpenAI الأخرى =====
    def _handle_embeddings(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        requested_model = data.get("model", "")
        provider, original_model = resolve_model(requested_model)
        if not provider:
            self._send_json(404, {"error": {"message": "لا يوجد مزود مُهيّأ."}})
            return
        t0 = time.time()
        rewritten = rewrite_request_body(body, original_model)
        status, headers, resp_body = upstream_request(
            provider["baseUrl"], "/embeddings", method="POST",
            api_key=pick_provider_key(provider)[0] or provider.get("apiKey", ""), body=rewritten,
        )
        latency = (time.time() - t0) * 1000
        ok = (status == 200)
        if ok:
            set_provider_health(provider["id"], "ok")
        # إعادة كتابة اسم الموديل
        try:
            rdata = json.loads(resp_body)
            if isinstance(rdata, dict) and "model" in rdata:
                rdata["model"] = f"{provider['id']}/{original_model}"
            resp_body = json.dumps(rdata, ensure_ascii=False).encode("utf-8")
        except Exception:
            pass
        log_request({"type": "embeddings", "provider": provider["id"], "model": requested_model,
                     "status": status, "latencyMs": round(latency, 1), "ok": ok, "stream": False})
        self.send_response(status)
        self._set_cors()
        ctype = headers.get("Content-Type") or headers.get("content-type") or "application/json"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)

    def _handle_images(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        requested_model = data.get("model", "")
        provider, original_model = resolve_model(requested_model)
        if not provider:
            self._send_json(404, {"error": {"message": "لا يوجد مزود مُهيّأ."}})
            return
        t0 = time.time()
        rewritten = rewrite_request_body(body, original_model)
        status, headers, resp_body = upstream_request(
            provider["baseUrl"], "/images/generations", method="POST",
            api_key=pick_provider_key(provider)[0] or provider.get("apiKey", ""), body=rewritten,
        )
        latency = (time.time() - t0) * 1000
        ok = (status == 200)
        if ok:
            set_provider_health(provider["id"], "ok")
        log_request({"type": "images", "provider": provider["id"], "model": requested_model,
                     "status": status, "latencyMs": round(latency, 1), "ok": ok, "stream": False})
        self.send_response(status)
        self._set_cors()
        ctype = headers.get("Content-Type") or headers.get("content-type") or "application/json"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)

    def _handle_audio(self, body, mode="transcriptions"):
        """توجيه /v1/audio/transcriptions و /v1/audio/speech.
        قد يكون الجسم multipart (transcriptions) أو JSON (speech)."""
        requested_model = ""
        # نحاول قراءة model من JSON إن أمكن
        try:
            data = json.loads(body)
            requested_model = data.get("model", "")
        except Exception:
            # multipart: نبحث عن "model" في الجسم الخام
            m = re.search(rb'name="model"\r\n\r\n([^\r\n]+)', body)
            if m:
                requested_model = m.group(1).decode("utf-8", errors="replace")
        provider, original_model = resolve_model(requested_model)
        if not provider:
            self._send_json(404, {"error": {"message": "لا يوجد مزود مُهيّأ."}})
            return
        # للـ audio speech: JSON، لإعادة كتابة الـ model
        if mode == "speech":
            send_body = rewrite_request_body(body, original_model)
        else:
            # multipart: نستبدل "model" في الجسم الخام
            send_body = body
            if requested_model and original_model != requested_model:
                send_body = body.replace(
                    ('name="model"\r\n\r\n' + requested_model).encode("utf-8"),
                    ('name="model"\r\n\r\n' + original_model).encode("utf-8")
                )
        # نمرر ترويسة Content-Type كما هي (قد تكون multipart)
        ctype_req = self.headers.get("Content-Type", "application/json")
        t0 = time.time()
        status, headers, resp_body = upstream_request(
            provider["baseUrl"], "/audio/" + mode, method="POST",
            api_key=pick_provider_key(provider)[0] or provider.get("apiKey", ""), body=send_body,
            headers={"Content-Type": ctype_req} if mode != "speech" else None,
        )
        latency = (time.time() - t0) * 1000
        ok = (status == 200)
        if ok:
            set_provider_health(provider["id"], "ok")
        log_request({"type": "audio_" + mode, "provider": provider["id"], "model": requested_model,
                     "status": status, "latencyMs": round(latency, 1), "ok": ok, "stream": False})
        self.send_response(status)
        self._set_cors()
        ctype = headers.get("Content-Type") or headers.get("content-type") or "application/json"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)

    # ===== /api/chains =====
    def _handle_list_chains(self):
        chains = get_chains()
        # نُرفق معلومات صحية لكل عضو
        out = []
        for c in chains:
            members_info = []
            for m in c.get("members", []):
                pid = m.split("/", 1)[0] if "/" in m else ""
                h = get_provider_health(pid) if pid else {"status": "unknown"}
                members_info.append({"id": m, "health": h})
            out.append({
                "alias": c["alias"],
                "members": c.get("members", []),
                "membersInfo": members_info,
                "strategy": c.get("strategy", "round_robin"),
                "weights": c.get("weights", {}),
            })
        self._send_json(200, {"chains": out})

    def _handle_add_chain(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        alias = (data.get("alias") or "").strip()
        members = data.get("members", [])
        if not alias or not isinstance(members, list) or not members:
            self._send_json(400, {"error": {"message": "alias و members مطلوبان"}})
            return
        # تنظيف الأعضاء
        members = [str(m).strip() for m in members if str(m).strip()]
        # سياسة التوجيه (ميزة موازنة الأحمال)
        strategy = (data.get("strategy") or "round_robin").strip()
        if strategy not in ("round_robin", "least_latency", "weighted", "cheapest_first"):
            strategy = "round_robin"
        chains = get_chains()
        if any(c["alias"] == alias for c in chains):
            self._send_json(409, {"error": {"message": "Alias موجود مسبقًا: " + alias}})
            return
        chains.append({"alias": alias, "members": members, "strategy": strategy, "weights": {}})
        set_chains(chains)
        self._send_json(201, {"alias": alias, "members": members, "strategy": strategy})

    def _handle_update_chain(self, alias, body):
        chains = get_chains()
        target = None
        for c in chains:
            if c["alias"] == alias:
                target = c
                break
        if not target:
            self._send_json(404, {"error": {"message": "السلسلة غير موجودة"}})
            return
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        if isinstance(data.get("members"), list):
            target["members"] = [str(m).strip() for m in data["members"] if str(m).strip()]
        if isinstance(data.get("strategy"), str):
            s = data["strategy"].strip()
            if s in ("round_robin", "least_latency", "weighted", "cheapest_first"):
                target["strategy"] = s
        if isinstance(data.get("weights"), dict):
            target["weights"] = {str(k): int(v) for k, v in data["weights"].items() if isinstance(v, (int, float))}
        set_chains(chains)
        self._send_json(200, {"alias": alias})

    def _handle_delete_chain(self, alias):
        chains = get_chains()
        new = [c for c in chains if c["alias"] != alias]
        if len(new) == len(chains):
            self._send_json(404, {"error": {"message": "السلسلة غير موجودة"}})
            return
        set_chains(new)
        self._send_json(200, {"deleted": alias})

    # ===== /api/hidden (موديلات مخفاة يدويًا) =====
    def _handle_list_hidden(self):
        # نُرجع كل الموديلات مع علامة hidden
        merged = get_merged_models(include_hidden=True, include_failed=True)
        hidden_set = set(get_hidden_models())
        for m in merged:
            m["hidden"] = m["id"] in hidden_set
        self._send_json(200, {"models": merged, "hiddenCount": len(hidden_set)})

    def _handle_set_hidden(self, body):
        """استقبال قائمة كاملة بالموديلات المخفاة (toggle)."""
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        hidden = data.get("hidden", [])
        if not isinstance(hidden, list):
            self._send_json(400, {"error": {"message": "hidden يجب أن تكون قائمة"}})
            return
        set_hidden_models([str(h).strip() for h in hidden if str(h).strip()])
        self._send_json(200, {"hiddenCount": len(get_hidden_models())})

    # ===== /api/usage =====
    def _handle_usage(self):
        self._send_json(200, get_usage_summary())

    # ===== /api/logs =====
    def _handle_logs(self):
        limit = 100
        parsed = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(parsed.query)
        if q.get("limit"):
            try: limit = int(q["limit"][0])
            except Exception: pass
        self._send_json(200, {"logs": get_request_log(limit)})

    # ===== /api/export و /api/import =====
    def _handle_export(self):
        cfg = load_config()
        # نُصدّر نسخة بدون مفاتيح API إن طُلب ذلك عبر ?keys=0
        parsed = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(parsed.query)
        if q.get("keys", ["1"])[0] == "0":
            cfg = json.loads(json.dumps(cfg))  # deep copy
            for p in cfg.get("providers", []):
                if p.get("apiKey"):
                    p["apiKey"] = ""
                if p.get("apiKeys"):
                    p["apiKeys"] = []
        self.send_response(200)
        self._set_cors()
        payload = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Disposition", 'attachment; filename="gateway-config-export.json"')
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _handle_import(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"error": {"message": "البنية غير صحيحة"}})
            return
        # دمج آمن: نحافظ على المفاتيح الحالية إن لم تُحدّد في الاستيراد
        current = load_config()
        if "providers" in data and isinstance(data["providers"], list):
            # إن كانت المفاتيح فارغة في الاستيراد، نُبقي القيم الحالية
            for imp_p in data["providers"]:
                if not imp_p.get("apiKey"):
                    cur = find_provider(imp_p.get("id", ""))
                    if cur:
                        imp_p["apiKey"] = cur.get("apiKey", "")
                if not imp_p.get("apiKeys"):
                    cur = find_provider(imp_p.get("id", ""))
                    if cur:
                        imp_p["apiKeys"] = cur.get("apiKeys", [])
            current["providers"] = data["providers"]
        if "chains" in data and isinstance(data["chains"], list):
            current["chains"] = data["chains"]
        if "hiddenModels" in data and isinstance(data["hiddenModels"], list):
            current["hiddenModels"] = data["hiddenModels"]
        if "auth" in data and isinstance(data["auth"], dict):
            current["auth"] = data["auth"]
        save_config(current)
        invalidate_cache()
        self._send_json(200, {"ok": True, "providers": len(current.get("providers", [])), "chains": len(current.get("chains", []))})

    # ===== /api/auth (تعيين مفتاح البوابة) =====
    def _handle_set_auth(self, body):
        """تعيين مفتاح البوابة. يتطلب إرسال المفتاح الحالي الصحيح في currentKey
        (مثل تغيير كلمة المرور تتطلب القديمة) — وإلا فأي جهة تصل للمنفذ تستطيع
        تعطيل المصادقة أو استبدال المفتاح بمفتاح تعرفه. عند عدم وجود مفتاح حالي
        (وضع anykey) يُقبل currentKey فارغًا (أول تعيين فقط)."""
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        key = (data.get("gatewayApiKey") or "").strip()
        current = get_gateway_api_key()
        provided = (data.get("currentKey") or "").strip()
        if not hmac.compare_digest(provided, current):
            self._send_json(403, {"error": {"message": "تغيير مفتاح البوابة يتطلب إرسال المفتاح الحالي الصحيح في الحقل currentKey. إن فقدته: عدّل gateway-config.json يدويًا ثم أعد التشغيل."}})
            return
        cfg = load_config()
        cfg["auth"] = {"gatewayApiKey": key}
        save_config(cfg)
        self._send_json(200, {"ok": True, "authEnabled": bool(key)})

    # ============================================================
    #  [جديد v3.0] handlers المستخدمين
    # ============================================================
    def _handle_user_login(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        time.sleep(0.2)  # مقاومة التخمين
        u = find_user_by_username(username)
        if not u or not u.get("active", True) or not verify_password(password, u.get("passwordHash", "")):
            self._send_json(401, {"error": {"message": "اسم المستخدم أو كلمة المرور غير صحيحة"}})
            return
        token = create_user_session(u["username"], u.get("role", "user"), self._client_ip())
        # ضبط كوكي HttpOnly — عبر extra_headers ليتطابق ترتيب HTTP
        cookie = "gw_user_session=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (token, USER_SESSION_TTL)
        if self.headers.get("X-Forwarded-Proto", "") == "https":
            cookie += "; Secure"
        self._send_json(200, {"ok": True, "token": token, "user": public_user(u), "expiresIn": USER_SESSION_TTL},
                        extra_headers={"Set-Cookie": cookie})

    def _handle_user_logout(self):
        cookie = self.headers.get("Cookie", "")
        token = None
        for part in cookie.split(";"):
            kv = part.strip().split("=", 1)
            if len(kv) == 2 and kv[0].strip() == "gw_user_session":
                token = kv[1].strip()
                break
        # أو من Authorization
        if not token:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                token = auth[7:].strip()
        if token:
            revoke_user_session(token)
        self._send_json(200, {"ok": True},
                        extra_headers={"Set-Cookie": "gw_user_session=; Path=/; HttpOnly; Max-Age=0"})

    def _handle_current_user(self):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        u = find_user_by_username(sess["username"])
        if not u:
            self._send_json(401, {"error": {"message": "المستخدم غير موجود"}})
            return
        self._send_json(200, {"user": public_user(u)})

    def _handle_list_users(self):
        users = load_users()
        self._send_json(200, {"users": [public_user(u) for u in users]})

    def _handle_create_user(self, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        role = (data.get("role") or "user").strip().lower()
        display = (data.get("displayName") or "").strip()
        if not username or not password:
            self._send_json(400, {"error": {"message": "اسم المستخدم وكلمة المرور مطلوبان"}})
            return
        if role not in ("admin", "user"):
            role = "user"
        if find_user_by_username(username):
            self._send_json(409, {"error": {"message": "اسم المستخدم مستخدم بالفعل"}})
            return
        users = load_users()
        u = {
            "id": unique_id("user", {x.get("id") for x in users}),
            "username": username,
            "passwordHash": hash_password(password),
            "role": role,
            "displayName": display or username,
            "createdAt": int(time.time()),
            "active": True,
        }
        users.append(u)
        save_users(users)
        self._send_json(200, {"ok": True, "user": public_user(u)})

    def _handle_update_user(self, uid, body):
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        users = load_users()
        for u in users:
            if u.get("id") == uid:
                if "displayName" in data:
                    u["displayName"] = data["displayName"]
                if "role" in data and data["role"] in ("admin", "user"):
                    u["role"] = data["role"]
                if "active" in data:
                    u["active"] = bool(data["active"])
                if "password" in data and data["password"]:
                    u["passwordHash"] = hash_password(data["password"])
                save_users(users)
                self._send_json(200, {"ok": True, "user": public_user(u)})
                return
        self._send_json(404, {"error": {"message": "المستخدم غير موجود"}})

    def _handle_delete_user(self, uid):
        sess = getattr(self, "_current_user", None)
        users = load_users()
        new_users = [u for u in users if u.get("id") != uid]
        if len(new_users) == len(users):
            self._send_json(404, {"error": {"message": "المستخدم غير موجود"}})
            return
        # منع حذف آخر مدير
        if not any(u.get("role") == "admin" and u.get("active", True) for u in new_users):
            self._send_json(400, {"error": {"message": "لا يمكن حذف آخر مدير نشط"}})
            return
        # منع حذف النفس
        if sess and find_user_by_id(uid) and find_user_by_username(sess["username"]) and find_user_by_username(sess["username"])["id"] == uid:
            self._send_json(400, {"error": {"message": "لا يمكن حذف حسابك الحالي"}})
            return
        save_users(new_users)
        self._send_json(200, {"ok": True})

    # ============================================================
    #  [جديد v3.0] handlers الدردشة
    # ============================================================
    def _handle_list_chats(self):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        chats = load_chats(sess["user_id"])
        # نرجع المختصر فقط (بدون الرسائل الكاملة)
        summaries = [{
            "id": c["id"],
            "title": c.get("title", "محادثة جديدة"),
            "model": c.get("model", ""),
            "updatedAt": c.get("updatedAt", 0),
            "messageCount": len(c.get("messages", [])),
        } for c in chats]
        self._send_json(200, {"chats": summaries})

    def _handle_save_chat(self, body):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        chat_id = (data.get("id") or "").strip()
        title = (data.get("title") or "محادثة جديدة").strip()
        model = (data.get("model") or "").strip()
        messages = data.get("messages") or []
        chats = load_chats(sess["user_id"])
        now = int(time.time())
        if chat_id:
            found = False
            for c in chats:
                if c["id"] == chat_id:
                    c["title"] = title
                    c["model"] = model
                    c["messages"] = messages
                    c["updatedAt"] = now
                    found = True
                    break
            if not found:
                self._send_json(404, {"error": {"message": "المحادثة غير موجودة"}})
                return
        else:
            chat_id = unique_id("chat", {c.get("id") for c in chats})
            chats.append({
                "id": chat_id,
                "userId": sess["user_id"],
                "title": title,
                "model": model,
                "messages": messages,
                "createdAt": now,
                "updatedAt": now,
            })
        save_chats(sess["user_id"], chats)
        self._send_json(200, {"ok": True, "id": chat_id})

    def _handle_delete_chat(self, body):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        chat_id = (data.get("id") or "").strip()
        chats = load_chats(sess["user_id"])
        new_chats = [c for c in chats if c["id"] != chat_id]
        save_chats(sess["user_id"], new_chats)
        self._send_json(200, {"ok": True})

    # ============================================================
    #  [جديد v3.0] handlers المشاريع
    # ============================================================
    def _handle_list_projects(self):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        projects = load_projects(sess["user_id"])
        self._send_json(200, {"projects": projects})

    def _handle_create_project(self, body):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        name = (data.get("name") or "").strip()
        desc = (data.get("description") or "").strip()
        if not name:
            self._send_json(400, {"error": {"message": "اسم المشروع مطلوب"}})
            return
        projects = load_projects(sess["user_id"])
        proj = {
            "id": unique_id("proj", all_project_ids()),
            "userId": sess["user_id"],
            "name": name,
            "description": desc,
            "createdAt": int(time.time()),
        }
        projects.append(proj)
        save_projects(sess["user_id"], projects)
        # أنشئ مجلد المشروع
        proj_dir = os.path.join(PROJECTS_DIR, proj["id"])
        with _projects_lock:
            os.makedirs(proj_dir, exist_ok=True)
        self._send_json(200, {"ok": True, "project": proj})

    def _handle_delete_project(self, body):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        try:
            data = json.loads(body)
        except Exception:
            self._send_json(400, {"error": {"message": "JSON غير صالح"}})
            return
        proj_id = (data.get("id") or "").strip()
        projects = load_projects(sess["user_id"])
        new_projects = [p for p in projects if p["id"] != proj_id]
        save_projects(sess["user_id"], new_projects)
        # احذف مجلد الملفات
        proj_dir = os.path.join(PROJECTS_DIR, proj_id)
        with _projects_lock:
            if os.path.isdir(proj_dir):
                import shutil
                shutil.rmtree(proj_dir, ignore_errors=True)
        self._send_json(200, {"ok": True})

    def _handle_list_project_files(self):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        qs = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(qs)
        proj_id = (params.get("project", [""])[0] or "").strip()
        # تحقق أن المشروع يخص المستخدم
        projects = load_projects(sess["user_id"])
        if not any(p["id"] == proj_id for p in projects):
            self._send_json(404, {"error": {"message": "المشروع غير موجود"}})
            return
        proj_dir = os.path.join(PROJECTS_DIR, proj_id)
        files = []
        with _projects_lock:
            if os.path.isdir(proj_dir):
                for fname in sorted(os.listdir(proj_dir)):
                    fpath = os.path.join(proj_dir, fname)
                    if os.path.isfile(fpath):
                        st = os.stat(fpath)
                        files.append({
                            "name": fname,
                            "size": st.st_size,
                            "modified": int(st.st_mtime),
                            "isText": _is_text_file(fname),
                        })
        self._send_json(200, {"files": files})

    def _handle_read_project_file(self, full_path):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        qs = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(qs)
        proj_id = (params.get("project", [""])[0] or "").strip()
        fname = (params.get("file", [""])[0] or "").strip()
        projects = load_projects(sess["user_id"])
        if not any(p["id"] == proj_id for p in projects):
            self._send_json(404, {"error": {"message": "المشروع غير موجود"}})
            return
        if not fname or "/" in fname or "\\" in fname or ".." in fname:
            self._send_json(400, {"error": {"message": "اسم ملف غير صالح"}})
            return
        fpath = os.path.join(PROJECTS_DIR, proj_id, fname)
        with _projects_lock:
            if not os.path.isfile(fpath):
                self._send_json(404, {"error": {"message": "الملف غير موجود"}})
                return
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except Exception as e:
                self._send_json(400, {"error": {"message": "تعذّر قراءة الملف: " + str(e)}})
                return
        self._send_json(200, {"name": fname, "content": content[:200000], "truncated": len(content) > 200000})

    def _handle_upload_project_file(self, raw_body):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype:
            self._send_json(400, {"error": {"message": "مطلوب multipart/form-data"}})
            return
        raw = raw_body if raw_body else b""
        if not raw:
            self._send_json(400, {"error": {"message": "لا توجد بيانات"}})
            return
        # parse multipart بسيط
        try:
            boundary = ctype.split("boundary=")[1].strip().encode()
        except Exception:
            self._send_json(400, {"error": {"message": "حدود multipart غير صالحة"}})
            return
        proj_id = None
        fname = None
        file_data = None
        parts = raw.split(b"--" + boundary)
        for part in parts:
            if part in (b"", b"--", b"--\r\n", b"\r\n"):
                continue
            if b"Content-Disposition" not in part:
                continue
            try:
                header_block, _, body_block = part.partition(b"\r\n\r\n")
                header_str = header_block.decode("utf-8", errors="replace")
                import re as _re
                name_m = _re.search(r'name="([^"]+)"', header_str)
                if not name_m:
                    continue
                field_name = name_m.group(1)
                # اسم الملف؟
                fn_m = _re.search(r'filename="([^"]*)"', header_str)
                if field_name == "project":
                    proj_id = body_block.rstrip(b"\r\n").decode("utf-8", errors="replace").strip()
                elif field_name == "file" and fn_m:
                    fname = fn_m.group(1)
                    file_data = body_block.rstrip(b"\r\n")
            except Exception:
                continue
        if not proj_id or not fname or file_data is None:
            self._send_json(400, {"error": {"message": "بيانات الرفع غير مكتملة"}})
            return
        # تحقق المشروع
        projects = load_projects(sess["user_id"])
        if not any(p["id"] == proj_id for p in projects):
            self._send_json(404, {"error": {"message": "المشروع غير موجود"}})
            return
        # أمنّ اسم الملف
        safe = os.path.basename(fname)
        if not safe or "/" in safe or "\\" in safe or safe.startswith("."):
            self._send_json(400, {"error": {"message": "اسم ملف غير صالح"}})
            return
        if len(file_data) > 20 * 1024 * 1024:  # 20MB
            self._send_json(400, {"error": {"message": "حجم الملف يتجاوز 20MB"}})
            return
        proj_dir = os.path.join(PROJECTS_DIR, proj_id)
        with _projects_lock:
            os.makedirs(proj_dir, exist_ok=True)
            with open(os.path.join(proj_dir, safe), "wb") as f:
                f.write(file_data)
        self._send_json(200, {"ok": True, "name": safe, "size": len(file_data)})

    def _handle_delete_project_file(self, rest):
        sess = getattr(self, "_current_user", None)
        if not sess:
            self._send_json(401, {"error": {"message": "غير مسجّل"}})
            return
        # rest = "proj_id/filename"
        parts = rest.split("/", 1)
        if len(parts) != 2:
            self._send_json(400, {"error": {"message": "مسار غير صالح"}})
            return
        proj_id, fname = parts[0], parts[1]
        projects = load_projects(sess["user_id"])
        if not any(p["id"] == proj_id for p in projects):
            self._send_json(404, {"error": {"message": "المشروع غير موجود"}})
            return
        safe = os.path.basename(fname)
        fpath = os.path.join(PROJECTS_DIR, proj_id, safe)
        with _projects_lock:
            if os.path.isfile(fpath):
                os.remove(fpath)
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"error": {"message": "الملف غير موجود"}})


def _is_text_file(fname):
    """تحقق تقريبي إن كان الملف نصيًا."""
    text_ext = {".txt", ".md", ".json", ".yaml", ".yml", ".csv", ".tsv", ".py", ".js",
                ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss", ".xml",
                ".sh", ".bash", ".env", ".ini", ".cfg", ".conf", ".log", ".java",
                ".c", ".cpp", ".h", ".hpp", ".rs", ".go", ".rb", ".php", ".sql",
                ".vue", ".svelte", ".toml", ".dockerfile", ".gitignore", ".gitattributes"}
    base = fname.lower()
    if "." in base:
        ext = "." + base.rsplit(".", 1)[1]
        return ext in text_ext
    return base in {"dockerfile", "makefile", "readme", "license"}


def _mask_key(key):
    """إخفاء مفتاح API قبل عرضه في الواجهة/السجلات (أول 4 وآخر 4 أحرف)."""
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "…" + key[-4:]


def _guess_name(base_url):
    try:
        host = urllib.parse.urlparse(base_url).hostname or base_url
        return host
    except Exception:
        return base_url


# ============================================================
#  HTML الإدارية (تُحقن لاحقًا)
# ============================================================
ADMIN_HTML = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NetPro AI Gateway v3.0 — لوحة التحكم</title>
<style>
  :root {
    --bg: #f1f5f9; --card: #ffffff; --border: #e2e8f0;
    --text: #1e293b; --muted: #64748b;
    --primary: #2563eb; --primary-hover: #1d4ed8;
    --success: #16a34a; --success-bg: #dcfce7;
    --error: #dc2626; --error-bg: #fee2e2;
    --pending: #d97706; --pending-bg: #fef3c7;
    --code-bg: #f1f5f9; --code-text: #0f172a;
    --tab-active: #2563eb;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: "Segoe UI", "Tahoma", "Cairo", system-ui, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.6; font-size: 15px;
  }
  header {
    background: linear-gradient(135deg, #2563eb 0%, #7c3aed 100%);
    color: white; padding: 18px 16px; text-align: center;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
  }
  header h1 { margin: 0 0 4px; font-size: clamp(1.2rem, 3.5vw, 1.7rem); font-weight: 700; }
  header p { margin: 0; opacity: 0.92; font-size: clamp(0.78rem, 2vw, 0.95rem); }
  header .ver { background: rgba(255,255,255,0.2); padding: 2px 8px; border-radius: 10px; font-size: 0.7rem; margin-right: 6px; }
  main { max-width: 1100px; margin: 0 auto; padding: 16px 12px 60px; }

  .tabs {
    display: flex; gap: 4px; margin-bottom: 16px; overflow-x: auto;
    background: var(--card); padding: 6px; border-radius: 12px;
    border: 1px solid var(--border); box-shadow: 0 1px 3px rgba(0,0,0,0.04);
  }
  .tab {
    padding: 9px 14px; border: none; background: #e2e8f0; color: var(--text);
    border-radius: 8px; cursor: pointer; font-size: 0.88rem; font-weight: 600;
    font-family: inherit; white-space: nowrap; transition: background 0.15s;
  }
  .tab:hover { background: #cbd5e1; }
  .tab.active { background: var(--tab-active); color: white; }
  .tab .badge {
    display: inline-block; background: rgba(255,255,255,0.3);
    padding: 1px 6px; border-radius: 8px; font-size: 0.72rem; margin-right: 4px;
  }
  .tab.active .badge { background: rgba(255,255,255,0.25); }
  .tab:not(.active) .badge { background: rgba(0,0,0,0.08); }

  .panel { display: none; }
  .panel.active { display: block; }

  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 12px; padding: 16px; margin-bottom: 14px;
    box-shadow: 0 1px 3px rgba(0,0,0,0.04);
  }
  .card h2 { margin: 0 0 12px; font-size: 1.05rem; font-weight: 700; display: flex; align-items: center; gap: 6px; }
  .form-row { margin-bottom: 10px; }
  .form-row:last-child { margin-bottom: 0; }
  label.field-label { display: block; margin-bottom: 4px; font-weight: 600; font-size: 0.84rem; }
  .hint { font-size: 0.76rem; color: var(--muted); margin-top: 2px; }
  input[type="text"], input[type="password"], input[type="number"], select, textarea {
    width: 100%; padding: 9px 11px; border: 1px solid var(--border);
    border-radius: 8px; font-size: 0.9rem; font-family: inherit;
    background: white; color: var(--text);
    transition: border-color 0.15s, box-shadow 0.15s;
  }
  input:focus, select:focus, textarea:focus {
    outline: none; border-color: var(--primary);
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
  }
  .input-group { display: flex; align-items: stretch; gap: 0; }
  .input-group input { border-radius: 8px 0 0 8px; }
  .input-group button {
    padding: 0 12px; border: 1px solid var(--border); border-right: none;
    border-radius: 0 8px 8px 0; background: #f8fafc; cursor: pointer;
    font-size: 0.95rem; color: var(--muted);
  }
  .input-group button:hover { background: #eef2f7; }
  .btn {
    border: none; padding: 9px 16px; border-radius: 8px;
    font-size: 0.88rem; font-weight: 600; font-family: inherit;
    cursor: pointer; transition: background 0.15s, transform 0.05s;
  }
  .btn:active { transform: translateY(1px); }
  .btn-primary { background: var(--primary); color: white; }
  .btn-primary:hover { background: var(--primary-hover); }
  .btn-primary:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn-sm { padding: 5px 10px; font-size: 0.78rem; }
  .btn-secondary { background: #e2e8f0; color: var(--text); }
  .btn-secondary:hover { background: #cbd5e1; }
  .btn-danger { background: #ef4444; color: white; }
  .btn-danger:hover { background: #dc2626; }
  .btn-block { width: 100%; padding: 11px 16px; font-size: 0.95rem; }

  .conn-info {
    background: linear-gradient(135deg, #eff6ff 0%, #f5f3ff 100%);
    border: 1px solid #c7d2fe; border-radius: 12px; padding: 14px; margin-bottom: 14px;
  }
  .conn-info h3 { margin: 0 0 8px; font-size: 0.92rem; color: #1e40af; }
  .conn-row {
    display: flex; align-items: center; gap: 8px; margin-bottom: 6px; font-size: 0.84rem;
  }
  .conn-row:last-child { margin-bottom: 0; }
  .conn-label { font-weight: 600; min-width: 88px; color: var(--muted); }
  .conn-value {
    font-family: "Consolas", "Courier New", monospace;
    background: white; padding: 3px 9px; border-radius: 5px;
    border: 1px solid var(--border); direction: ltr; flex: 1;
    overflow-x: auto; white-space: nowrap; font-size: 0.82rem;
  }
  .copy-btn {
    background: transparent; border: 1px solid var(--border);
    border-radius: 5px; padding: 3px 9px; cursor: pointer;
    font-size: 0.74rem; color: var(--primary); font-family: inherit;
  }
  .copy-btn:hover { background: var(--code-bg); }

  .stats {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
    gap: 10px; margin-bottom: 14px;
  }
  .stat {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 10px; padding: 12px; text-align: center;
  }
  .stat .num { font-size: 1.5rem; font-weight: 700; color: var(--primary); }
  .stat .lbl { font-size: 0.76rem; color: var(--muted); }
  .stat.warn .num { color: var(--pending); }
  .stat.err .num { color: var(--error); }
  .stat.ok .num { color: var(--success); }

  .provider-list, .chain-list { display: flex; flex-direction: column; gap: 10px; }
  .item-card {
    border: 1px solid var(--border); border-radius: 10px;
    padding: 12px; background: white;
  }
  .item-head {
    display: flex; justify-content: space-between; align-items: flex-start;
    gap: 10px; margin-bottom: 6px; flex-wrap: wrap;
  }
  .item-title { font-weight: 700; font-size: 0.98rem; display: flex; align-items: center; gap: 6px; }
  .item-id { font-size: 0.74rem; color: var(--muted); font-family: monospace; }
  .item-meta { font-size: 0.8rem; color: var(--muted); margin-top: 3px; word-break: break-all; }
  .item-actions { display: flex; gap: 5px; flex-wrap: wrap; }
  .health-pill {
    display: inline-block; padding: 1px 7px; border-radius: 10px;
    font-size: 0.7rem; font-weight: 600;
  }
  .health-pill.ok { background: var(--success-bg); color: #14532d; }
  .health-pill.fail { background: var(--error-bg); color: #7f1d1d; }
  .health-pill.unknown { background: var(--code-bg); color: var(--muted); }
  .test-result {
    margin-top: 8px; padding: 9px; border-radius: 8px;
    font-size: 0.8rem; display: none;
  }
  .test-result.show { display: block; }
  .test-result.ok { background: var(--success-bg); border: 1px solid #bbf7d0; color: #14532d; }
  .test-result.fail { background: var(--error-bg); border: 1px solid #fecaca; color: #7f1d1d; }
  .test-result.loading { background: var(--pending-bg); border: 1px solid #fde68a; color: #78350f; }
  .model-chips { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 4px; }
  .model-chip {
    background: var(--code-bg); border: 1px solid var(--border);
    border-radius: 5px; padding: 3px 7px; font-size: 0.74rem;
    font-family: monospace; color: var(--code-text);
    display: flex; align-items: center; gap: 4px;
  }
  .model-chip.hidden { opacity: 0.5; text-decoration: line-through; }
  .model-chip button {
    border: none; background: transparent; cursor: pointer;
    font-size: 0.85rem; padding: 0; color: var(--muted);
  }
  .empty-state { text-align: center; padding: 24px 16px; color: var(--muted); }
  .empty-state .emoji { font-size: 2.2rem; display: block; margin-bottom: 6px; }

  table { width: 100%; border-collapse: collapse; font-size: 0.82rem; }
  th, td { padding: 7px 9px; text-align: right; border-bottom: 1px solid var(--border); }
  th { background: var(--code-bg); font-weight: 700; color: var(--text); font-size: 0.78rem; }
  tbody tr:hover { background: #f8fafc; }
  .table-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 8px; }
  .mono { font-family: "Consolas", monospace; direction: ltr; }

  .chain-arrow { color: var(--muted); margin: 0 4px; font-size: 0.78rem; }

  .toast {
    position: fixed; bottom: 18px; right: 18px;
    background: var(--code-text); color: white;
    padding: 11px 16px; border-radius: 8px; font-size: 0.84rem;
    box-shadow: 0 4px 12px rgba(0,0,0,0.2);
    opacity: 0; transform: translateY(10px);
    transition: opacity 0.2s, transform 0.2s; z-index: 1000; max-width: 90vw;
  }
  .toast.show { opacity: 1; transform: translateY(0); }

  .log-line {
    font-family: "Consolas", monospace; font-size: 0.76rem;
    padding: 4px 8px; border-bottom: 1px solid var(--border);
    direction: ltr; text-align: left;
  }
  .log-line.ok { background: #f0fdf4; }
  .log-line.err { background: #fef2f2; }
  .log-line .tag {
    display: inline-block; padding: 0 5px; border-radius: 3px;
    background: var(--code-bg); margin-right: 4px; font-size: 0.7rem;
  }

  details summary {
    cursor: pointer; font-weight: 600; font-size: 0.84rem;
    color: var(--primary); padding: 3px 0;
  }

  .auth-banner {
    background: var(--pending-bg); border: 1px solid #fde68a;
    border-radius: 8px; padding: 8px 12px; font-size: 0.82rem;
    color: #78350f; margin-bottom: 10px;
  }

  @media (max-width: 600px) {
    .card { padding: 12px; }
    main { padding: 10px 8px 40px; }
    .item-head { flex-direction: column; }
    .conn-row { flex-direction: column; align-items: flex-start; gap: 3px; }
    .conn-label { min-width: 0; }
    .conn-value { width: 100%; }
    .tab { font-size: 0.8rem; padding: 7px 10px; }
  }

  /* ===== Playground + Resilience ===== */
  .pg-meta {
    background: #f8fafc; border: 1px solid var(--border); border-radius: 8px;
    padding: 10px; font-size: 0.84rem; margin-bottom: 12px;
    display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px;
  }
  .pg-meta .meta-item { display: flex; flex-direction: column; }
  .pg-meta .meta-key { color: var(--muted); font-size: 0.72rem; }
  .pg-meta .meta-val { font-weight: 600; font-family: monospace; word-break: break-all; }
  .pg-meta .meta-val.ok { color: var(--success); }
  .pg-meta .meta-val.err { color: var(--error); }
  .pg-meta .meta-val.warn { color: var(--pending); }

  .circuit-row {
    display: grid; grid-template-columns: 2fr 1fr 1fr 1fr 1fr auto;
    gap: 8px; align-items: center; padding: 10px 8px;
    border-bottom: 1px solid var(--border); font-size: 0.84rem;
  }
  .circuit-row.head { font-weight: 700; background: #f1f5f9; border-radius: 6px 6px 0 0; }
  .circuit-state {
    display: inline-block; padding: 2px 10px; border-radius: 12px;
    font-size: 0.74rem; font-weight: 700;
  }
  .circuit-state.closed { background: #dcfce7; color: #166534; }
  .circuit-state.open { background: #fee2e2; color: #991b1b; }
  .circuit-state.half_open { background: #fef3c7; color: #92400e; }

  .cache-stats { font-size: 0.86rem; }
  .cache-stats .stat-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
    gap: 8px; margin-bottom: 8px;
  }
  .cache-stats .cs-card {
    background: #f8fafc; border: 1px solid var(--border); border-radius: 8px;
    padding: 10px; text-align: center;
  }
  .cache-stats .cs-num { font-size: 1.3rem; font-weight: 700; color: var(--primary); }
  .cache-stats .cs-lbl { font-size: 0.72rem; color: var(--muted); }
  .cache-stats .hit-rate { font-weight: 600; color: var(--success); }
  .cache-stats .hit-rate.low { color: var(--error); }

  @media (max-width: 600px) {
    .circuit-row { grid-template-columns: 1fr 1fr; font-size: 0.78rem; }
    .pg-meta { grid-template-columns: 1fr 1fr; }
  }

  /* ===== [جديد v3.0] الدردشة والمشاريع والمستخدمون ===== */
  .msg { margin-bottom:10px; max-width:88%; padding:8px 12px; border-radius:10px; line-height:1.6; white-space:pre-wrap; word-wrap:break-word; font-size:0.9rem; }
  .msg.user { background: var(--primary); color:#fff; margin-inline-start:auto; }
  .msg.assistant { background: var(--card); border:1px solid var(--border); margin-inline-end:auto; }
  .msg.system { background: var(--code-bg); color: var(--code-text); font-style:italic; margin-inline-end:auto; }
  .msg .role { display:block; font-size:0.7rem; opacity:0.7; margin-bottom:2px; }
  .msg.user .role { color:rgba(255,255,255,0.8); }
  .chat-item { padding:8px 10px; border-radius:6px; cursor:pointer; margin-bottom:4px; font-size:0.85rem; border:1px solid transparent; }
  .chat-item:hover { background: var(--bg); }
  .chat-item.active { background: var(--card); border-color: var(--primary); font-weight:600; }
  .chat-item .del { float:inline-end; opacity:0.4; }
  .chat-item .del:hover { opacity:1; color: var(--error); }
  .proj-card { border:1px solid var(--border); border-radius:8px; padding:12px; margin-bottom:10px; }
  .proj-card h3 { margin:0 0 4px 0; font-size:1rem; }
  .proj-card .meta { font-size:0.78rem; color:var(--muted); margin-bottom:8px; }
  .file-item { display:flex; align-items:center; gap:8px; padding:6px 8px; border:1px solid var(--border); border-radius:6px; margin-bottom:4px; font-size:0.85rem; }
  .file-item .name { flex:1; font-family:var(--mono, monospace); }
  .file-item .size { color:var(--muted); font-size:0.75rem; }
  .user-row { display:grid; grid-template-columns: 1fr 1fr 80px 80px 100px; gap:8px; padding:8px; border:1px solid var(--border); border-radius:6px; margin-bottom:6px; align-items:center; font-size:0.85rem; }
  .badge-role { padding:2px 8px; border-radius:10px; font-size:0.72rem; font-weight:600; }
  .badge-role.admin { background: var(--primary); color:#fff; }
  .badge-role.user { background: var(--code-bg); color: var(--code-text); }
  @media (max-width: 600px) {
    .user-row { grid-template-columns: 1fr; gap:4px; }
    #chatSidebar { width:100% !important; }
    .msg { max-width:100%; }
  }
  #chatMessages::-webkit-scrollbar, #chatSidebar::-webkit-scrollbar { width:6px; }
  #chatMessages::-webkit-scrollbar-thumb, #chatSidebar::-webkit-scrollbar-thumb { background:var(--border); border-radius:3px; }
</style>
</head>
<body>
<header>
  <h1>🌐 NetPro AI Gateway <span class="ver">v3.0</span></h1>
  <p>بوابة موحدة لمزودي الذكاء الاصطناعي — ربط عدة مزودين بـ Kilo Code</p>
</header>

<main>
  <section class="conn-info">
    <h3>📌 إعدادات Kilo Code</h3>
    <div class="conn-row">
      <span class="conn-label">Base URL:</span>
      <code class="conn-value" id="connBaseUrl">http://127.0.0.1:8787/v1</code>
      <button class="copy-btn" onclick="copyText(document.getElementById('connBaseUrl').textContent)">نسخ</button>
    </div>
    <div class="conn-row">
      <span class="conn-label">API Key:</span>
      <code class="conn-value" id="connApiKey">anykey</code>
      <button class="copy-btn" onclick="copyText(document.getElementById('connApiKey').textContent)">نسخ</button>
    </div>
    <div class="conn-row">
      <span class="conn-label">نوع الـ API:</span>
      <code class="conn-value">openai-completions</code>
    </div>
  </section>

  <nav class="tabs" id="tabs">
    <button class="tab active" data-tab="overview">📊 نظرة عامة</button>
    <button class="tab" data-tab="providers">🗂️ المزودون <span class="badge" id="badgeProviders">0</span></button>
    <button class="tab" data-tab="models">🎛️ الموديلات <span class="badge" id="badgeModels">0</span></button>
    <button class="tab" data-tab="chains">⛓️ السلاسل <span class="badge" id="badgeChains">0</span></button>
    <button class="tab" data-tab="playground">🧪 Playground</button>
    <button class="tab" data-tab="resilience">🛡️ الموثوقية</button>
    <button class="tab" data-tab="usage">💰 الاستهلاك</button>
    <button class="tab" data-tab="logs">📜 السجلات</button>
    <button class="tab" data-tab="security">🔒 الأمان</button>
    <button class="tab" data-tab="settings">⚙️ الإعدادات</button>
    <button class="tab" data-tab="chat">💬 محادثة</button>
    <button class="tab" data-tab="projects">📁 المشاريع</button>
    <button class="tab" data-tab="users">👥 المستخدمون</button>
  </nav>

  <section class="panel active" id="panel-overview">
    <div class="stats" id="overviewStats"></div>
    <div class="card">
      <h2>ℹ️ حالة المزودين</h2>
      <div id="overviewHealth"></div>
    </div>
  </section>

  <section class="panel" id="panel-providers">
    <div class="card">
      <h2>➕ إضافة مزود جديد</h2>
      <div class="form-row">
        <label class="field-label" for="newName">الاسم</label>
        <input type="text" id="newName" placeholder="مثال: OpenAI / DeepSeek / حساب العمل">
      </div>
      <div class="form-row">
        <label class="field-label" for="newBaseUrl">Base URL</label>
        <input type="text" id="newBaseUrl" placeholder="https://api.example.com/v1" dir="ltr">
      </div>
      <div class="form-row">
        <label class="field-label" for="newApiKey">API Key</label>
        <div class="input-group">
          <input type="password" id="newApiKey" placeholder="sk-..." dir="ltr">
          <button type="button" onclick="toggleKey('newApiKey', this)">👁</button>
        </div>
      </div>
      <div class="form-row">
        <label class="field-label" for="newApiType">نوع الواجهة</label>
        <select id="newApiType" dir="ltr">
          <option value="openai">OpenAI متوافقة (افتراضي)</option>
          <option value="manus">Manus — مهام + polling (api.manus.ai)</option>
        </select>
      </div>
      <div class="form-row">
        <label class="field-label" for="newAuthStyle">أسلوب إرسال المفتاح</label>
        <select id="newAuthStyle" dir="ltr">
          <option value="bearer">Authorization: Bearer (افتراضي)</option>
          <option value="api_key">ترويسة API_KEY (Manus)</option>
          <option value="x_api_key">ترويسة X-API-Key</option>
        </select>
      </div>
      <button class="btn btn-primary btn-block" id="addBtn" onclick="addProvider()">➕ إضافة المزود</button>
    </div>
    <div class="card">
      <h2>🗂️ المزودون المُهيّؤون</h2>
      <div id="providerList" class="provider-list"></div>
    </div>
  </section>

  <section class="panel" id="panel-models">
    <div class="card">
      <h2>🎛️ إظهار/إخفاء الموديلات</h2>
      <p class="hint" style="margin-bottom:10px;">
        الموديلات المخفاة هنا <strong>لا تظهر في Kilo Code</strong>. المزودون الفاشلون (❌) يُخفى موديلاتهم تلقائيًا. اضغط 👁 لإظهار/إخفاء موديل.
      </p>
      <div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:10px;">
        <button class="btn btn-sm btn-secondary" onclick="setAllHidden(true)">🚫 إخفاء الكل</button>
        <button class="btn btn-sm btn-secondary" onclick="setAllHidden(false)">👁 إظهار الكل</button>
        <button class="btn btn-sm btn-secondary" onclick="refreshModelsList()">🔄 تحديث</button>
      </div>
      <div id="modelsList"></div>
    </div>
  </section>

  <section class="panel" id="panel-chains">
    <div class="card">
      <h2>⛓️ سلاسل الاحتياط (Failover)</h2>
      <p class="hint" style="margin-bottom:10px;">
        عند طلب <code>alias</code>، تُجرّب البوابة الأعضاء وفق سياسة التوجيه. إن فشل أحدها (مهلة/5xx/429) تنتقل تلقائيًا للتالي. استعمل الـ alias في Kilo Code كاسم موديل.
      </p>
      <div class="form-row">
        <label class="field-label" for="chainAlias">اسم الـ Alias</label>
        <input type="text" id="chainAlias" placeholder="fast" dir="ltr">
      </div>
      <div class="form-row">
        <label class="field-label" for="chainMembers">الأعضاء (كل سطر بصيغة provider_id/model_name)</label>
        <textarea id="chainMembers" rows="4" dir="ltr" placeholder="deepseek/deepseek-chat&#10;qwen/qwen-turbo&#10;zai/glm-4-flash"></textarea>
      </div>
      <div class="form-row">
        <label class="field-label" for="chainStrategy">سياسة التوجيه (موازنة الأحمال)</label>
        <select id="chainStrategy" dir="ltr">
          <option value="round_robin">round_robin — توزيع دوري</option>
          <option value="least_latency">least_latency — الأسرع ردًا</option>
          <option value="weighted">weighted — حسب الأوزان (للأعضاء)</option>
          <option value="cheapest_first">cheapest_first — الأرخص أولًا</option>
        </select>
      </div>
      <p class="hint" style="margin-bottom:8px; font-size:0.8rem;">
        <b>round_robin</b>: دوران متساوٍ بين الأعضاء. <b>least_latency</b>: يختار الأقل زمنًا وفق آخر 20 طلبًا. <b>weighted</b>: يقدّم ذوي الوزن الأعلى (يُضبط لكل عضو بعد الإنشاء). <b>cheapest_first</b>: يرتّب حسب السعر لكل 1K رمز.
      </p>
      <button class="btn btn-primary" onclick="addChain()">➕ إضافة السلسلة</button>
    </div>
    <div class="card">
      <h2>السلاسل المُعرّفة</h2>
      <div id="chainList" class="chain-list"></div>
    </div>
  </section>

  <section class="panel" id="panel-playground">
    <div class="card">
      <h2>🧪 Playground — اختبار مباشر</h2>
      <p class="hint" style="margin-bottom:10px;">
        اختبر أي موديل أو سلسلة مباشرة. يعرض البوابة المزود المُختار، زمن الاستجابة، عدد الرموز، والتكلفة المُقدّرة لكل رد.
      </p>
      <div class="form-row">
        <label class="field-label" for="pgModel">الموديل / السلسلة</label>
        <select id="pgModel" dir="ltr"></select>
      </div>
      <div class="form-row" style="display:flex; gap:8px; flex-wrap:wrap;">
        <div style="flex:1; min-width:120px;">
          <label class="field-label" for="pgTemperature">درجة الحرارة</label>
          <input type="number" id="pgTemperature" value="1.0" step="0.1" min="0" max="2" dir="ltr">
        </div>
        <div style="flex:1; min-width:120px;">
          <label class="field-label" for="pgMaxTokens">أقصى رموز</label>
          <input type="number" id="pgMaxTokens" value="1024" step="64" min="1" dir="ltr">
        </div>
        <div style="flex:1; min-width:120px; align-self:flex-end;">
          <label style="display:flex; align-items:center; gap:6px;">
            <input type="checkbox" id="pgStream"> تدفق (stream)
          </label>
        </div>
      </div>
      <div class="form-row">
        <label class="field-label" for="pgMessages">المحادثة (JSON)</label>
        <textarea id="pgMessages" rows="6" dir="ltr" placeholder='[{"role":"user","content":"مرحبًا، من أنت؟"}]'>[{"role":"user","content":"مرحبًا، من أنت؟"}]</textarea>
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        <button class="btn btn-primary" id="pgSendBtn" onclick="pgSend()">▶ إرسال</button>
        <button class="btn btn-secondary" onclick="pgClear()">🧹 مسح</button>
        <button class="btn btn-sm btn-secondary" onclick="pgLoadModels()">🔄 تحديث الموديلات</button>
      </div>
    </div>
    <div class="card">
      <h2>📊 تفاصيل الرد</h2>
      <div id="pgMeta" class="pg-meta"></div>
      <div class="form-row">
        <label class="field-label" for="pgOutput">الرد</label>
        <textarea id="pgOutput" rows="12" dir="auto" placeholder="سيظهر الرد هنا..."></textarea>
      </div>
    </div>
  </section>

  <section class="panel" id="panel-resilience">
    <div class="card">
      <h2>🛡️ موازنة الأحمال والموثوقية</h2>
      <p class="hint" style="margin-bottom:10px;">
        حالة القواطع (Circuit Breaker) لكل مزود، زمن الاستجابة المتوسط، وإحصائيات الذاكرة المؤقتة.
      </p>
      <div class="stats" id="resilienceStats"></div>
    </div>
    <div class="card">
      <h2>🔌 حالة القواطع (Circuit Breaker)</h2>
      <div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:8px;">
        <button class="btn btn-sm btn-secondary" onclick="loadResilience()">🔄 تحديث</button>
        <button class="btn btn-sm btn-danger" onclick="resetAllCircuits()">🔁 إعادة ضبط كل القواطع</button>
      </div>
      <div id="circuitList" class="table-wrap"></div>
    </div>
    <div class="card">
      <h2>💾 ذاكرة التخزين المؤقتة (Response Cache)</h2>
      <div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:8px;">
        <button class="btn btn-sm btn-secondary" onclick="loadCacheStats()">🔄 تحديث</button>
        <button class="btn btn-sm btn-danger" onclick="invalidateCache()">🗑 إفراغ الذاكرة المؤقتة</button>
      </div>
      <div id="cacheStats" class="cache-stats"></div>
      <div class="form-row" style="margin-top:12px;">
        <label class="field-label" for="cacheTtl">TTL (ثانية) — 0 لتعطيل التخزين</label>
        <input type="number" id="cacheTtl" value="300" min="0" max="86400" dir="ltr">
        <button class="btn btn-sm btn-primary" style="margin-top:6px;" onclick="setCacheTtl()">💾 حفظ</button>
      </div>
    </div>
  </section>

  <section class="panel" id="panel-usage">
    <div class="stats" id="usageStats"></div>
    <div class="card">
      <h2>💰 الاستهلاك حسب الموديل</h2>
      <div class="table-wrap">
        <table id="usageTable">
          <thead><tr><th>الموديل</th><th>المزود</th><th>الطلبات</th><th>رموز دخل</th><th>رموز خرج</th><th>التكلفة (USD)</th><th>أخطاء</th></tr></thead>
          <tbody id="usageBody"></tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <h2>💰 الاستهلاك حسب المزود</h2>
      <div class="table-wrap">
        <table id="providerUsageTable">
          <thead><tr><th>المزود</th><th>الطلبات</th><th>رموز دخل</th><th>رموز خرج</th><th>التكلفة (USD)</th><th>أخطاء</th></tr></thead>
          <tbody id="providerUsageBody"></tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <button class="btn btn-danger btn-block" onclick="resetUsage()">🗑 تصفير سجل الاستهلاك</button>
    </div>
  </section>

  <section class="panel" id="panel-logs">
    <div class="card">
      <h2>📜 آخر الطلبات (آخر 100)</h2>
      <button class="btn btn-sm btn-secondary" onclick="loadLogs()" style="margin-bottom:8px;">🔄 تحديث</button>
      <div id="logsList" class="table-wrap" style="max-height:600px; overflow-y:auto;"></div>
    </div>
  </section>

  <section class="panel" id="panel-security">
    <div class="card">
      <h2>🔒 حالة الحماية</h2>
      <p class="hint" style="margin-bottom:10px;">
        البوابة تعتمد أربع طبقات حماية: مفتاح API، قائمة IP المسموح بها، تحديد معدل الطلبات، وحظر زواحف البحث. فعّل ما يناسبك.
      </p>
      <div id="securityKeyBanner" style="display:none; background:#fef3c7; border:1px solid #f59e0b; color:#92400e; padding:10px 12px; border-radius:8px; margin-bottom:10px; font-size:0.86rem; line-height:1.6;"></div>
      <div class="stats" id="securityStats"></div>
    </div>
    <div class="card">
      <h2>🌐 الوصول للشبكة المحلية</h2>
      <p class="hint" style="margin-bottom:8px;">
        افتراضيًا، البوابة تربط على <code>127.0.0.1</code> (نفس الجهاز فقط). للسماح لأجهزة أخرى على نفس الشبكة (Kilo Code / Roo Code من جهاز آخر)، شغّل البوابة بـ <code>--host 0.0.0.0</code> ثم استخدم عنوان IP المحلي:
      </p>
      <pre style="background:#0f172a; color:#e2e8f0; padding:10px; border-radius:6px; font-size:0.82rem; overflow-x:auto;" dir="ltr">python ai-gateway.py --host 0.0.0.0 --port 8787
# أو عبر متغيرات البيئة:
GATEWAY_HOST=0.0.0.0 GATEWAY_PORT=8787 python ai-gateway.py</pre>
      <p class="hint" style="margin-top:6px;">من جهاز آخر على نفس الشبكة: <code>http://192.168.x.x:8787/v1</code></p>
      <p class="hint" style="margin-top:6px; color:var(--pending);">⚠️ عند الربط على 0.0.0.0: عيّن مفتاح API + قائمة IP لتقييد الوصول.</p>
    </div>
    <div class="card">
      <h2>🔑 مفتاح API للبوابة</h2>
      <p class="hint" style="margin-bottom:8px;">
        المفتاح الذي تستخدمه كل الأدوات (Kilo Code / Roo Code / غيرها) في ترويسة <code>Authorization: Bearer ...</code>. فارغ = يقبل أي قيمة (وضع anykey — مناسب فقط للاختبار المحلي).
      </p>
      <div class="form-row">
        <div class="input-group">
          <input type="password" id="secGatewayKey" placeholder="اختر مفتاحًا قويًا (مثال: sk-gw-...)" dir="ltr">
          <button type="button" onclick="toggleKey('secGatewayKey', this)">👁</button>
        </div>
      </div>
      <button class="btn btn-sm btn-secondary" onclick="copyToClipboard(document.getElementById('secGatewayKey').value)" style="margin-bottom:6px;">📋 نسخ</button>
      <button class="btn btn-primary" onclick="setGatewayKey()">💾 حفظ المفتاح</button>
    </div>
    <div class="card">
      <h2>📋 قائمة IP المسموح بها (IP Allowlist)</h2>
      <p class="hint" style="margin-bottom:8px;">
        إن تركتها فارغة، يُسمح لكل IP. لإضافة قيود، اكتب شبكة CIDR أو IP في كل سطر (مثل <code>127.0.0.1</code> و <code>192.168.1.0/24</code>). كل ما عداها يُرفض بـ 403.
      </p>
      <textarea id="secAllowlist" rows="4" dir="ltr" placeholder="127.0.0.1&#10;192.168.1.0/24&#10;10.0.0.5"></textarea>
      <button class="btn btn-primary" style="margin-top:6px;" onclick="saveAllowlist()">💾 حفظ القائمة</button>
    </div>
    <div class="card">
      <h2>⏱️ تحديد معدل الطلبات (Rate Limiting)</h2>
      <p class="hint" style="margin-bottom:8px;">حد أقصى لعدد الطلبات لكل IP في الدقيقة. 0 = غير محدود. يحمي من إساءة الاستخدام وهجمات الفحص.</p>
      <div class="form-row">
        <label class="field-label" for="secRateLimit">طلبات/دقيقة (0 = معطّل)</label>
        <input type="number" id="secRateLimit" value="0" min="0" max="10000" dir="ltr">
      </div>
      <button class="btn btn-primary" onclick="saveRateLimit()">💾 حفظ</button>
    </div>
    <div class="card">
      <h2>🕷️ حظر زواحف البحث</h2>
      <p class="hint" style="margin-bottom:8px;">
        يحظر Shodan و ZoomEye و Censys و Quake و FOFA و أدوات الفحص (nmap/masscan/sqlmap/...). عند الحظر، يُرد الزاحف بـ 404 فارغ لا يكشف عن البوابة.
      </p>
      <label style="display:flex; align-items:center; gap:8px; font-weight:600;">
        <input type="checkbox" id="secBlockCrawlers"> تفعيل حظر الزواحف (موصى به)
      </label>
      <button class="btn btn-primary" style="margin-top:8px;" onclick="saveBlockCrawlers()">💾 حفظ</button>
    </div>
    <div class="card">
      <h2>🔁 الوكيل العكسي الموثوق (X-Forwarded-For)</h2>
      <p class="hint" style="margin-bottom:8px;">
        فعّله <strong>فقط</strong> إذا كانت البوابة تعمل خلف وكيل عكسي موثوق (nginx/traefik) وتريد احتساب IP العميل الحقيقي من ترويسة <code>X-Forwarded-For</code> (مثلًا لتقييد الشبكة بقائمة IP). عند التشغيل المباشر اتركه معطّلًا — فأي عميل يستطيع تزوير الترويسة وتجاوز قائمة IP وتحديد المعدل.
      </p>
      <label style="display:flex; align-items:center; gap:8px; font-weight:600;">
        <input type="checkbox" id="secTrustProxy"> الوثوق بترويسة X-Forwarded-For (معطّل افتراضيًا — موصى به)
      </label>
      <button class="btn btn-primary" style="margin-top:8px;" onclick="saveTrustProxy()">💾 حفظ</button>
    </div>
    <div class="card">
      <h2>👤 تسجيل دخول لوحة الإدارة (اختياري)</h2>
      <p class="hint" style="margin-bottom:8px;">
        عند التفعيل، يتطلب فتح صفحة الإدارة (<code>/</code>) اسم مستخدم وكلمة مرور إضافيين (طبقة ثانية فوق مفتاح API). الجلسة تدوم 8 ساعات وتُخزّن في Cookie آمنة (HttpOnly).
      </p>
      <label style="display:flex; align-items:center; gap:8px; font-weight:600; margin-bottom:8px;">
        <input type="checkbox" id="secAdminEnabled"> تفعيل تسجيل الدخول للوحة الإدارة
      </label>
      <div class="form-row">
        <label class="field-label" for="secAdminUser">اسم المستخدم</label>
        <input type="text" id="secAdminUser" placeholder="admin" dir="ltr">
      </div>
      <div class="form-row">
        <label class="field-label" for="secAdminPass">كلمة المرور (اتركها فارغة لعدم التغيير)</label>
        <div class="input-group">
          <input type="password" id="secAdminPass" placeholder="كلمة مرور قوية" dir="ltr">
          <button type="button" onclick="toggleKey('secAdminPass', this)">👁</button>
        </div>
      </div>
      <button class="btn btn-primary" onclick="saveAdminCredentials()">💾 حفظ بيانات الإدارة</button>
      <p class="hint" style="margin-top:6px; color:var(--pending);">⚠️ عند الحفظ، تُنهى كل الجلسات الحالية ويجب إعادة الدخول.</p>
    </div>
    <div class="card">
      <h2>🛡️ ترويسات الأمان المُطبّقة</h2>
      <ul style="margin:0; padding-right:22px; font-size:0.84rem; line-height:1.8;">
        <li><code>X-Content-Type-Options: nosniff</code></li>
        <li><code>X-Frame-Options: DENY</code> — منع التضمين في iframe</li>
        <li><code>Referrer-Policy: no-referrer</code></li>
        <li><code>X-XSS-Protection: 1; mode=block</code></li>
        <li><code>Permissions-Policy</code> — تعطيل الكاميرا/الميكروفون/الموقع</li>
        <li>إخفاء بصمة الخادم (Server banner)</li>
        <li><code>robots.txt</code>: <code>Disallow: /</code></li>
      </ul>
    </div>
  </section>

  <section class="panel" id="panel-settings">
    <div class="auth-banner" id="authBanner" style="display:none;"></div>
    <div class="card">
      <h2>🔐 مفتاح البوابة</h2>
      <p class="hint" style="margin-bottom:8px;">
        إن تركته فارغًا، تقبل البوابة أي مفتاح (وضع <code>anykey</code>). إن عيّنت مفتاحًا، يجب على كل عميل استخدامه في ترويسة <code>Authorization: Bearer ...</code>.
      </p>
      <div class="form-row">
        <div class="input-group">
          <input type="password" id="gatewayApiKey" placeholder="اتركه فارغًا للوضع المفتوح" dir="ltr">
          <button type="button" onclick="toggleKey('gatewayApiKey', this)">👁</button>
        </div>
      </div>
      <button class="btn btn-primary" onclick="setAuth()">💾 حفظ المفتاح</button>
    </div>
    <div class="card">
      <h2>📤 استيراد / تصدير الإعدادات</h2>
      <p class="hint" style="margin-bottom:8px;">يصدّر/يستورد المزودين والسلاسل والموديلات المخفاة. عند التصدير بدون مفاتيح، تُحذف قيم API Key.</p>
      <div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:8px;">
        <button class="btn btn-secondary" onclick="exportConfig(true)">📥 تصدير (مع المفاتيح)</button>
        <button class="btn btn-secondary" onclick="exportConfig(false)">📥 تصدير (بدون مفاتيح)</button>
        <button class="btn btn-secondary" onclick="document.getElementById('importFile').click()">📤 استيراد من ملف</button>
        <input type="file" id="importFile" accept="application/json" style="display:none;" onchange="importConfig(event)">
      </div>
    </div>
    <div class="card">
      <h2>📖 كيفية الربط مع Kilo Code</h2>
      <ol style="padding-right:22px; margin:0; font-size:0.86rem;">
        <li>شغّل البوابة: <code>python ai-gateway.py</code></li>
        <li>أضف كل مزود من تبويب "المزودون" واضغط "اختبار".</li>
        <li>في Kilo Code أضف مزودًا مخصصًا بالقيم في الأعلى.</li>
        <li>ستظهر كل الموديلات في قائمة Kilo Code بصيغة <code>provider_id/model_name</code>.</li>
        <li>(اختياري) عرّف سلاسل احتياط من تبويب "السلاسل" واستعمل الـ alias كاسم موديل.</li>
        <li>(اختياري) أخفِ الموديلات غير المرغوبة من تبويب "الموديلات".</li>
      </ol>
    </div>
  </section>

  <!-- ===== [جديد v3.0] تبويب الدردشة ===== -->
  <section class="panel" id="panel-chat">
    <div class="card" id="chatLoginCard">
      <h2>💬 الدردشة</h2>
      <p class="hint" style="margin-bottom:12px;">سجّل دخولك كمستخدم لبدء المحادثة مع النماذج. المحادثات تُحفظ تلقائيًا على الخادم وتعود إليك من أي متصفح.</p>
      <div class="form-row">
        <label class="field-label">اسم المستخدم</label>
        <input type="text" id="chatLoginUser" placeholder="admin" autocomplete="username">
      </div>
      <div class="form-row">
        <label class="field-label">كلمة المرور</label>
        <div class="input-group">
          <input type="password" id="chatLoginPass" placeholder="••••••" autocomplete="current-password">
          <button class="btn btn-sm btn-secondary" onclick="toggleKey('chatLoginPass', this)">👁️</button>
        </div>
      </div>
      <div class="form-row">
        <button class="btn btn-primary" onclick="chatLogin()">🔐 تسجيل الدخول</button>
        <span id="chatLoginMsg" style="margin-right:10px; color:var(--error);"></span>
      </div>
    </div>

    <div class="card" id="chatAppCard" style="display:none;">
      <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin-bottom:10px;">
        <strong id="chatWelcome">مرحبًا 👋</strong>
        <span style="margin-inline-start:auto;"></span>
        <button class="btn btn-sm btn-secondary" onclick="chatNew()">➕ محادثة جديدة</button>
        <button class="btn btn-sm btn-secondary" onclick="chatLogout()">🚪 خروج</button>
      </div>
      <div style="display:flex; gap:10px; min-height:480px;">
        <!-- قائمة المحادثات -->
        <div style="width:220px; flex-shrink:0; border:1px solid var(--border); border-radius:8px; padding:6px; overflow-y:auto; max-height:560px;" id="chatSidebar">
          <div class="hint" style="padding:6px;">المحادثات</div>
          <div id="chatList"></div>
        </div>
        <!-- نافذة المحادثة -->
        <div style="flex:1; display:flex; flex-direction:column; gap:8px; min-width:0;">
          <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
            <select id="chatModel" style="flex:1; min-width:200px;"></select>
            <input type="number" id="chatTemp" value="0.7" min="0" max="2" step="0.1" style="width:80px;" title="درجة الحرارة">
            <input type="number" id="chatMaxTokens" value="2048" min="1" max="32000" step="1" style="width:90px;" title="أقصى توكِن">
            <label style="display:flex; align-items:center; gap:4px; font-size:0.85rem;"><input type="checkbox" id="chatStream" checked> تدفق</label>
          </div>
          <div id="chatMessages" style="flex:1; overflow-y:auto; border:1px solid var(--border); border-radius:8px; padding:12px; background:var(--bg); max-height:440px; min-height:280px;"></div>
          <div style="display:flex; gap:8px; align-items:flex-end;">
            <textarea id="chatInput" placeholder="اكتب رسالتك… (Enter للإرسال، Shift+Enter لسطر جديد)" rows="2" style="flex:1; resize:vertical;"></textarea>
            <button class="btn btn-primary" onclick="chatSend()" id="chatSendBtn">إرسال ▶</button>
            <button class="btn btn-sm btn-secondary" onclick="chatStop()" id="chatStopBtn" style="display:none;">⏹</button>
          </div>
        </div>
      </div>
    </div>
  </section>

  <!-- ===== [جديد v3.0] تبويب المشاريع ===== -->
  <section class="panel" id="panel-projects">
    <div class="card">
      <h2>📁 إدارة المشاريع</h2>
      <p class="hint" style="margin-bottom:12px;">أنشئ مشاريع، ارفع ملفات، واعرض محتوى الملفات النصية مباشرة. كل مشروع يخص مستخدمك.</p>
      <div id="projectsLoginNote" class="auth-banner" style="display:none;">
        🔒 يجب تسجيل الدخول (من تبويب «المحادثة») لإدارة المشاريع.
      </div>
      <div id="projectsApp" style="display:none;">
        <div style="display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px;">
          <input type="text" id="projName" placeholder="اسم المشروع" style="flex:1; min-width:200px;">
          <input type="text" id="projDesc" placeholder="وصف مختصر (اختياري)" style="flex:2; min-width:240px;">
          <button class="btn btn-primary" onclick="createProject()">➕ إنشاء مشروع</button>
        </div>
        <div id="projectsList"></div>
      </div>
    </div>
  </section>

  <!-- ===== [جديد v3.0] تبويب المستخدمين ===== -->
  <section class="panel" id="panel-users">
    <div class="card">
      <h2>👥 إدارة المستخدمين</h2>
      <p class="hint" style="margin-bottom:12px;">إدارة الحسابات والأدوار. صلاحيات: <code>admin</code> (كامل) أو <code>user</code> (دردشة ومشاريع فقط).</p>
      <div id="usersLoginNote" class="auth-banner" style="display:none;">
        🔒 يجب تسجيل الدخول كـ admin لإدارة المستخدمين.
      </div>
      <div id="usersApp" style="display:none;">
        <div class="stats" id="usersStats" style="margin-bottom:14px;"></div>
        <div class="card" style="margin-bottom:14px; background:var(--bg);">
          <h2 style="font-size:1rem;">➕ إضافة مستخدم</h2>
          <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:8px;">
            <input type="text" id="newUserUsername" placeholder="اسم المستخدم">
            <input type="password" id="newUserPass" placeholder="كلمة المرور">
            <select id="newUserRole"><option value="user">user</option><option value="admin">admin</option></select>
            <input type="text" id="newUserDisplay" placeholder="الاسم المعروض (اختياري)">
            <button class="btn btn-primary" onclick="createUser()">➕ إضافة</button>
          </div>
        </div>
        <div id="usersList"></div>
      </div>
    </div>
  </section>
</main>

<div class="toast" id="toast"></div>

<script>
"use strict";
let providersCache = [];
let chainsCache = [];
let allModelsCache = [];
const testResults = {};
let currentTab = "overview";

// مفتاح API الحالي — يُخزَّن في sessionStorage ويرسل تلقائيًا مع كل طلب.
// ضروري: بمجرد تفعيل مفتاح API، كل طلبات اللوحة يجب أن تحمل Authorization، وإلا تُرفض بـ 401.
function getStoredKey() {
  try { return sessionStorage.getItem("gw_api_key") || ""; } catch (e) { return ""; }
}
function setStoredKey(key) {
  try {
    if (key) sessionStorage.setItem("gw_api_key", key);
    else sessionStorage.removeItem("gw_api_key");
  } catch (e) {}
}

async function api(path, opts) {
  opts = opts || {};
  opts.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
  // أرفق مفتاح API تلقائيًا (إن وُجد) — يحمي كل الطلبات بعد تفعيل المفتاح
  const key = getStoredKey();
  if (key && !opts.headers["Authorization"]) {
    opts.headers["Authorization"] = "Bearer " + key;
  }
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch (e) {}
  return { status: res.status, data: data };
}

function showToast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 2200);
}
function copyText(text) {
  navigator.clipboard.writeText(text).then(() => showToast("✅ تم النسخ"), () => showToast("❌ تعذّر النسخ"));
}
function toggleKey(inputId, btn) {
  const inp = document.getElementById(inputId);
  const isPwd = inp.type === "password";
  inp.type = isPwd ? "text" : "password";
  btn.textContent = isPwd ? "🙈" : "👁";
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;" }[c]));
}

// ===== التبويبات =====
document.querySelectorAll(".tab").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    const tab = btn.dataset.tab;
    currentTab = tab;
    document.getElementById("panel-" + tab).classList.add("active");
    if (tab === "overview") loadOverview();
    else if (tab === "providers") loadProviders();
    else if (tab === "models") loadAllModels();
    else if (tab === "chains") loadChains();
    else if (tab === "playground") pgLoadModels();
    else if (tab === "resilience") loadResilience();
    else if (tab === "usage") loadUsage();
    else if (tab === "logs") loadLogs();
    else if (tab === "settings") loadSettings();
    else if (tab === "security") loadSecurity();
    else if (tab === "chat") loadChat();
    else if (tab === "projects") loadProjects();
    else if (tab === "users") loadUsers();
  });
});

// ===== نظرة عامة =====
async function loadOverview() {
  const { data: info } = await api("/api/info");
  const { data: usage } = await api("/api/usage");
  const { data: prov } = await api("/api/providers");
  if (!info) return;
  const okP = (prov && prov.providers || []).filter(p => p.health && p.health.status === "ok").length;
  const failP = (prov && prov.providers || []).filter(p => p.health && p.health.status === "fail").length;
  document.getElementById("overviewStats").innerHTML = `
    <div class="stat ok"><div class="num">${info.providersCount}</div><div class="lbl">مزود مُهيّأ</div></div>
    <div class="stat ok"><div class="num">${okP}</div><div class="lbl">مزود سليم ✅</div></div>
    <div class="stat ${failP ? 'err' : ''}"><div class="num">${failP}</div><div class="lbl">مزود فاشل ❌</div></div>
    <div class="stat"><div class="num">${info.modelsCount}</div><div class="lbl">موديل ظاهر</div></div>
    <div class="stat"><div class="num">${info.chainsCount}</div><div class="lbl">سلسلة احتياط</div></div>
    <div class="stat"><div class="num">${info.hiddenCount}</div><div class="lbl">موديل مخفي</div></div>
    <div class="stat warn"><div class="num">${(usage && usage.total && usage.total.calls) || 0}</div><div class="lbl">إجمالي الطلبات</div></div>
    <div class="stat warn"><div class="num">$${((usage && usage.total && usage.total.cost) || 0).toFixed(4)}</div><div class="lbl">إجمالي التكلفة</div></div>
  `;
  document.getElementById("badgeProviders").textContent = info.providersCount;
  document.getElementById("badgeModels").textContent = info.modelsCount;
  document.getElementById("badgeChains").textContent = info.chainsCount;
  let healthHtml = "<div class='provider-list'>";
  (prov && prov.providers || []).forEach(p => {
    const h = p.health || { status: "unknown" };
    const cls = h.status || "unknown";
    const emoji = { ok: "✅", fail: "❌", unknown: "⚪" }[cls] || "⚪";
    healthHtml += `<div class="item-card">
      <div class="item-head">
        <div>
          <div class="item-title">${emoji} ${escapeHtml(p.name)} <span class="health-pill ${cls}">${cls}</span></div>
          <div class="item-id">${escapeHtml(p.id)}</div>
          <div class="item-meta">${escapeHtml(p.baseUrl)} • ${p.modelsCount} موديل • نجاح: ${h.succ||0} فشل: ${h.fail||0}</div>
        </div>
        <div class="item-actions">
          <button class="btn btn-sm btn-secondary" onclick="probeProvider('${escapeHtml(p.id)}')">🩺 فحص</button>
        </div>
      </div>
    </div>`;
  });
  if (!(prov && prov.providers && prov.providers.length)) {
    healthHtml += "<div class='empty-state'><span class='emoji'>📭</span>لا توجد مزودون. انتقل إلى تبويب المزودين لإضافة أول مزود.</div>";
  }
  healthHtml += "</div>";
  document.getElementById("overviewHealth").innerHTML = healthHtml;
}

// ===== المزودون =====
async function loadProviders() {
  const { data } = await api("/api/providers");
  if (!data || !data.providers) {
    document.getElementById("providerList").innerHTML = '<div class="empty-state"><span class="emoji">⚠️</span>تعذّر جلب المزودين.</div>';
    return;
  }
  providersCache = data.providers;
  renderProviders(data.providers);
}
function renderProviders(providers) {
  const list = document.getElementById("providerList");
  if (!providers.length) {
    list.innerHTML = '<div class="empty-state"><span class="emoji">📭</span>لا توجد مزودون بعد. أضف أول مزود من الأعلى.</div>';
    return;
  }
  list.innerHTML = providers.map(p => {
    const h = p.health || { status: "unknown" };
    const cls = h.status || "unknown";
    const emoji = { ok: "✅", fail: "❌", unknown: "⚪" }[cls] || "⚪";
    const tr = testResults[p.id];
    const trCls = tr ? "show " + tr.cls : "";
    const trHtml = tr ? tr.html : "";
    return `
    <div class="item-card" id="prov-${escapeHtml(p.id)}">
      <div class="item-head">
        <div>
          <div class="item-title">${emoji} ${escapeHtml(p.name)} <span class="health-pill ${cls}">${cls}</span></div>
          <div class="item-id">${escapeHtml(p.id)}</div>
          <div class="item-meta">${escapeHtml(p.baseUrl)} • ${p.apiKeyMasked} • ${p.modelsCount} موديل${p.apiType === "manus" ? ' <span class="tag" title="مزود مهام — ترويسة API_KEY">⚙ manus</span>' : (p.authStyle && p.authStyle !== "bearer" ? ' <span class="tag">' + escapeHtml(p.authStyle) + '</span>' : "")}</div>
        </div>
        <div class="item-actions">
          <button class="btn btn-sm btn-secondary" onclick="testProvider('${escapeHtml(p.id)}')">🔍 اختبار</button>
          <button class="btn btn-sm btn-secondary" onclick="probeProvider('${escapeHtml(p.id)}')">🩺 فحص صحة</button>
          <button class="btn btn-sm btn-secondary" onclick="refreshProvider('${escapeHtml(p.id)}')">🔄 تحديث</button>
          <button class="btn btn-sm btn-secondary" onclick="editProvider('${escapeHtml(p.id)}')">✏️ تعديل</button>
          <button class="btn btn-sm btn-danger" onclick="deleteProvider('${escapeHtml(p.id)}')">🗑 حذف</button>
        </div>
      </div>
      <div class="test-result ${trCls}" id="test-${escapeHtml(p.id)}">${trHtml}</div>
      ${p.modelsSample && p.modelsSample.length ? `
        <details>
          <summary>عرض عيّنة من الموديلات (${p.modelsCount})</summary>
          <div class="model-chips">
            ${p.modelsSample.map(m => `<span class="model-chip">${escapeHtml(p.id)}/${escapeHtml(m)}</span>`).join("")}
          </div>
        </details>
      ` : ""}
    </div>`;
  }).join("");
}
async function addProvider() {
  const name = document.getElementById("newName").value.trim();
  const baseUrl = document.getElementById("newBaseUrl").value.trim();
  const apiKey = document.getElementById("newApiKey").value.trim();
  const apiType = document.getElementById("newApiType").value;
  const authStyle = document.getElementById("newAuthStyle").value;
  if (!baseUrl || !apiKey) { showToast("❌ أدخل Base URL و API Key"); return; }
  const btn = document.getElementById("addBtn");
  btn.disabled = true; btn.textContent = "⏳ جارٍ الإضافة…";
  const { status, data } = await api("/api/providers", { method: "POST", body: JSON.stringify({ name, baseUrl, apiKey, apiType, authStyle }) });
  btn.disabled = false; btn.textContent = "➕ إضافة المزود";
  if (status === 201) {
    document.getElementById("newName").value = "";
    document.getElementById("newBaseUrl").value = "";
    document.getElementById("newApiKey").value = "";
    document.getElementById("newApiType").value = "openai";
    document.getElementById("newAuthStyle").value = "bearer";
    showToast("✅ تمت إضافة المزود: " + (data && data.id));
    loadProviders();
  } else {
    showToast("❌ فشل: " + ((data && data.error && data.error.message) || status));
  }
}
async function deleteProvider(pid) {
  if (!confirm("حذف المزود " + pid + "؟ سيُحذف من كل السلاسل والموديلات المخفاة.")) return;
  const { status } = await api("/api/providers/" + encodeURIComponent(pid), { method: "DELETE" });
  if (status === 200) { showToast("🗑 تم الحذف: " + pid); loadProviders(); }
  else showToast("❌ تعذّر الحذف");
}
async function testProvider(pid) {
  testResults[pid] = { cls: "loading", html: "⏳ جارٍ الاختبار…" };
  renderProviders(providersCache);
  const { data } = await api("/api/test/" + encodeURIComponent(pid));
  if (data && data.ok) {
    testResults[pid] = { cls: "ok", html: "✅ المفتاح يعمل. " + (data.models ? data.models.length : 0) + " موديل. رد: <strong>" + escapeHtml(data.reply || "(فارغ)") + "</strong>" };
  } else {
    const step = data && data.step ? data.step : "?";
    const err = data && data.error ? data.error : "خطأ غير معروف";
    const mn = (data && data.models && data.models.length) ? " (جلب " + data.models.length + " موديل)" : "";
    testResults[pid] = { cls: "fail", html: "❌ فشل عند: <strong>" + step + "</strong>" + mn + " — " + escapeHtml(err) };
  }
  loadProviders();
}
async function probeProvider(pid) {
  showToast("🩺 جارٍ الفحص…");
  const { data } = await api("/api/probe/" + encodeURIComponent(pid));
  if (data && data.ok) showToast("✅ المزود يستجيب");
  else showToast("❌ المزود لا يستجيب: " + (data && data.message));
  loadProviders();
}
async function refreshProvider(pid) {
  showToast("🔄 تحديث…");
  await api("/api/refresh/" + encodeURIComponent(pid));
  showToast("✅ تم التحديث");
  loadProviders();
}
function editProvider(pid) {
  const p = providersCache.find(x => x.id === pid);
  if (!p) return;
  document.getElementById("newName").value = p.name || "";
  document.getElementById("newBaseUrl").value = p.baseUrl || "";
  document.getElementById("newApiKey").value = p.apiKey || "";
  document.getElementById("newApiType").value = p.apiType || "openai";
  document.getElementById("newAuthStyle").value = p.authStyle || "bearer";
  document.getElementById("newName").focus();
  const btn = document.getElementById("addBtn");
  btn.dataset.editId = pid;
  btn.textContent = "💾 حفظ التعديل";
  btn.onclick = updateProvider;
  window.scrollTo({ top: 0, behavior: "smooth" });
}
async function updateProvider() {
  const btn = document.getElementById("addBtn");
  const pid = btn.dataset.editId;
  if (!pid) return;
  const name = document.getElementById("newName").value.trim();
  const baseUrl = document.getElementById("newBaseUrl").value.trim();
  const apiKey = document.getElementById("newApiKey").value.trim();
  const body = {
    apiType: document.getElementById("newApiType").value,
    authStyle: document.getElementById("newAuthStyle").value,
  };
  if (name) body.name = name;
  if (baseUrl) body.baseUrl = baseUrl;
  if (apiKey) body.apiKey = apiKey;
  const { status } = await api("/api/providers/" + encodeURIComponent(pid), { method: "PUT", body: JSON.stringify(body) });
  if (status === 200) {
    showToast("✅ تم التعديل");
    btn.dataset.editId = "";
    btn.textContent = "➕ إضافة المزود";
    btn.onclick = addProvider;
    document.getElementById("newName").value = "";
    document.getElementById("newBaseUrl").value = "";
    document.getElementById("newApiKey").value = "";
    document.getElementById("newApiType").value = "openai";
    document.getElementById("newAuthStyle").value = "bearer";
    loadProviders();
  } else showToast("❌ تعذّر التعديل");
}

// ===== الموديلات (إظهار/إخفاء) =====
async function loadAllModels() {
  const { data } = await api("/api/hidden");
  if (!data || !data.models) {
    document.getElementById("modelsList").innerHTML = '<div class="empty-state"><span class="emoji">📭</span>لا توجد موديلات. أضف مزودًا أولًا.</div>';
    return;
  }
  allModelsCache = data.models;
  renderModels();
}
function renderModels() {
  const grouped = {};
  allModelsCache.forEach(m => {
    const pid = m.owned_by;
    if (!grouped[pid]) grouped[pid] = [];
    grouped[pid].push(m);
  });
  let html = "";
  for (const pid in grouped) {
    const models = grouped[pid];
    const h = models[0] && models[0].providerHealth || "unknown";
    const cls = h;
    const emoji = { ok: "✅", fail: "❌", unknown: "⚪" }[cls] || "⚪";
    html += `<div class="item-card">
      <div class="item-title">${emoji} ${escapeHtml(pid)} <span class="health-pill ${cls}">${cls}</span> — ${models.length} موديل</div>`;
    if (cls === "fail") {
      html += `<div class="hint" style="margin:5px 0;">⚠️ هذا المزود فاشل — موديلاته مخفاة تلقائيًا من Kilo Code. أصلح المزود لإظهارها.</div>`;
    }
    html += `<div class="model-chips" style="margin-top:6px;">`;
    models.forEach(m => {
      const hideBtn = `<button onclick="toggleModelHidden('${escapeHtml(m.id)}')" title="إظهار/إخفاء">${m.hidden ? "🙈" : "👁"}</button>`;
      html += `<span class="model-chip ${m.hidden ? "hidden" : ""}">${escapeHtml(m.id)} ${hideBtn}</span>`;
    });
    html += `</div></div>`;
  }
  if (!html) html = '<div class="empty-state"><span class="emoji">📭</span>لا توجد موديلات.</div>';
  document.getElementById("modelsList").innerHTML = html;
}
async function toggleModelHidden(modelId) {
  const current = new Set(allModelsCache.filter(m => m.hidden).map(m => m.id));
  if (current.has(modelId)) current.delete(modelId);
  else current.add(modelId);
  await api("/api/hidden", { method: "POST", body: JSON.stringify({ hidden: Array.from(current) }) });
  showToast(current.has(modelId) ? "🙈 تم الإخفاء" : "👁 تم الإظهار");
  loadAllModels();
}
async function setAllHidden(hide) {
  if (!allModelsCache.length) return;
  const ids = hide ? allModelsCache.map(m => m.id) : [];
  await api("/api/hidden", { method: "POST", body: JSON.stringify({ hidden: ids }) });
  showToast(hide ? "🚫 تم إخفاء الكل" : "👁 تم إظهار الكل");
  loadAllModels();
}
async function refreshModelsList() {
  // نضمن تحميل المزودين قبل التحديث
  if (!providersCache.length) await loadProviders();
  for (const p of providersCache) {
    await api("/api/refresh/" + encodeURIComponent(p.id));
  }
  showToast("🔄 تم التحديث");
  loadAllModels();
}

// ===== السلاسل =====
async function loadChains() {
  const { data } = await api("/api/chains");
  if (!data || !data.chains) {
    document.getElementById("chainList").innerHTML = "";
    return;
  }
  chainsCache = data.chains;
  const list = document.getElementById("chainList");
  if (!data.chains.length) {
    list.innerHTML = '<div class="empty-state"><span class="emoji">⛓️</span>لا توجد سلاسل بعد. عرّف سلسلة من الأعلى.</div>';
    return;
  }
  const stratLabel = { round_robin: "دوري", least_latency: "الأقل زمنًا", weighted: "حسب الوزن", cheapest_first: "الأرخص أولًا" };
  list.innerHTML = data.chains.map(c => {
    const strat = c.strategy || "round_robin";
    const stratText = stratLabel[strat] || strat;
    const weights = c.weights || {};
    return `
    <div class="item-card">
      <div class="item-head">
        <div>
          <div class="item-title">⛓️ ${escapeHtml(c.alias)}
            <span class="health-pill" style="background:#e0e7ff; color:#3730a3;">⚡ ${stratText}</span>
          </div>
          <div class="item-meta">
            ${c.membersInfo.map((mi, i) => {
              const h = mi.health && mi.health.status || "unknown";
              const emoji = { ok: "✅", fail: "❌", unknown: "⚪" }[h] || "⚪";
              const w = weights[mi.id] || 1;
              const wTag = strat === "weighted" ? ` (وزن: ${w})` : "";
              return (i > 0 ? '<span class="chain-arrow">→</span>' : "") + `${emoji} ${escapeHtml(mi.id)}${wTag}`;
            }).join(" ")}
          </div>
        </div>
        <div class="item-actions">
          <button class="btn btn-sm btn-secondary" onclick="editChain('${escapeHtml(c.alias)}')">✏️ تعديل</button>
          <button class="btn btn-sm btn-danger" onclick="deleteChain('${escapeHtml(c.alias)}')">🗑 حذف</button>
        </div>
      </div>
    </div>
  `;}).join("");
}
async function addChain() {
  const alias = document.getElementById("chainAlias").value.trim();
  const membersText = document.getElementById("chainMembers").value.trim();
  const strategy = document.getElementById("chainStrategy").value;
  const members = membersText.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  if (!alias || !members.length) { showToast("❌ أدخل alias وأعضاء"); return; }
  const { status, data } = await api("/api/chains", { method: "POST", body: JSON.stringify({ alias, members, strategy }) });
  if (status === 201) {
    document.getElementById("chainAlias").value = "";
    document.getElementById("chainMembers").value = "";
    showToast("✅ تمت إضافة السلسلة");
    loadChains();
  } else {
    showToast("❌ فشل: " + ((data && data.error && data.error.message) || status));
  }
}
async function deleteChain(alias) {
  if (!confirm("حذف السلسلة " + alias + "؟")) return;
  const { status } = await api("/api/chains/" + encodeURIComponent(alias), { method: "DELETE" });
  if (status === 200) { showToast("🗑 تم الحذف"); loadChains(); }
  else showToast("❌ تعذّر الحذف");
}
function editChain(alias) {
  const c = chainsCache.find(x => x.alias === alias);
  if (!c) return;
  document.getElementById("chainAlias").value = c.alias;
  document.getElementById("chainMembers").value = (c.members || []).join("\n");
  const sel = document.getElementById("chainStrategy");
  if (c.strategy) sel.value = c.strategy;
  document.getElementById("chainAlias").focus();
}

// ===== [ميزة 3] Playground =====
async function pgLoadModels() {
  const { data } = await api("/api/playground/models");
  if (!data || !data.models) return;
  const sel = document.getElementById("pgModel");
  sel.innerHTML = data.models.map(m =>
    `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)}${m.health ? ' [' + escapeHtml(m.health) + ']' : ''}</option>`
  ).join("");
}
async function pgSend() {
  const model = document.getElementById("pgModel").value;
  if (!model) { showToast("❌ اختر موديلًا"); return; }
  let messages;
  try {
    messages = JSON.parse(document.getElementById("pgMessages").value || "[]");
  } catch (e) { showToast("❌ صيغة المحادثة غير صالحة: " + e.message); return; }
  const temperature = parseFloat(document.getElementById("pgTemperature").value) || 1.0;
  const max_tokens = parseInt(document.getElementById("pgMaxTokens").value) || 1024;
  const stream = document.getElementById("pgStream").checked;
  const btn = document.getElementById("pgSendBtn");
  btn.disabled = true; btn.textContent = "⏳ جارٍ...";
  document.getElementById("pgOutput").value = "";
  document.getElementById("pgMeta").innerHTML = '<div class="meta-item"><span class="meta-key">الحالة</span><span class="meta-val warn">جارٍ التوجيه...</span></div>';
  try {
    if (stream) {
      await pgSendStream(model, messages, temperature, max_tokens);
    } else {
      const body = JSON.stringify({ model, messages, temperature, max_tokens, stream: false });
      const t0 = performance.now();
      const { status, data } = await api("/api/playground/chat", { method: "POST", body });
      const elapsed = Math.round(performance.now() - t0);
      if (status === 200 && data) {
        const meta = data.meta || {};
        const out = meta.content || (data.response && data.response.choices && data.response.choices[0] && data.response.choices[0].message && data.response.choices[0].message.content) || "";
        document.getElementById("pgOutput").value = out;
        pgRenderMeta({ ...meta, latencyMs: meta.latencyMs || elapsed });
      } else {
        const err = (data && data.error && data.error.message) || (data && data.rawError) || ("HTTP " + status);
        document.getElementById("pgOutput").value = "❌ " + err;
        pgRenderMeta({ status, error: err });
      }
    }
  } catch (e) {
    document.getElementById("pgOutput").value = "❌ استثناء: " + e.message;
    pgRenderMeta({ error: e.message });
  } finally {
    btn.disabled = false; btn.textContent = "▶ إرسال";
  }
}
async function pgSendStream(model, messages, temperature, max_tokens) {
  const body = JSON.stringify({ model, messages, temperature, max_tokens, stream: true });
  const resp = await fetch("/api/playground/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + (window.GW_KEY || "anykey") },
    body,
  });
  if (!resp.ok) throw new Error("HTTP " + resp.status);
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "", out = "", meta = null;
  const outEl = document.getElementById("pgOutput");
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop();
    for (const line of lines) {
      if (line.startsWith("event: meta")) { /* التالي هو data بالـ meta */ continue; }
      if (line.startsWith("data:")) {
        const payload = line.slice(5).trim();
        if (payload === "[DONE]") continue;
        try {
          const evt = JSON.parse(payload);
          if (evt.__meta || (evt.meta && !evt.choices)) { meta = evt.meta || evt; continue; }
          if (evt.error) { out += "\n[خطأ] " + (evt.error.message || JSON.stringify(evt.error)); outEl.value = out; continue; }
          if (evt.choices && evt.choices[0]) {
            const d = evt.choices[0].delta;
            if (d && d.content) { out += d.content; outEl.value = out; }
          }
        } catch (e) { /* تجاهل الأجزاء غير JSON */ }
      }
    }
  }
  if (meta) pgRenderMeta(meta);
  else pgRenderMeta({ note: "تم البث — لا توجد بيانات وصفية إضافية" });
}
function pgRenderMeta(meta) {
  const el = document.getElementById("pgMeta");
  if (!meta) { el.innerHTML = ""; return; }
  const items = [];
  if (meta.usedProvider) items.push(["المزود المُستخدم", meta.usedProvider, "ok"]);
  if (meta.usedModel) items.push(["الموديل المُستخدم", meta.usedModel, ""]);
  if (meta.resolvedProvider) items.push(["المزود المُستهدف", meta.resolvedProvider, ""]);
  if (meta.circuitState) items.push(["حالة القاطع", meta.circuitState, meta.circuitState === "closed" ? "ok" : "warn"]);
  if (meta.chain) {
    items.push(["السلسلة", meta.chain.alias, ""]);
    items.push(["السياسة", meta.chain.strategy, ""]);
    items.push(["ترتيب التجربة", (meta.chain.orderedTries || []).join(" ← "), ""]);
  }
  if (meta.latencyMs !== undefined) items.push(["زمن الاستجابة", meta.latencyMs + " ms", ""]);
  if (meta.tokensIn !== undefined) items.push(["رموز دخل", meta.tokensIn, ""]);
  if (meta.tokensOut !== undefined) items.push(["رموز خرج", meta.tokensOut, ""]);
  if (meta.costTotal !== undefined) items.push(["التكلفة", "$" + meta.costTotal.toFixed(6), "ok"]);
  if (meta.status !== undefined && meta.status !== 200) items.push(["HTTP", meta.status, "err"]);
  if (meta.error) items.push(["الخطأ", meta.error, "err"]);
  if (meta.note) items.push(["ملاحظة", meta.note, ""]);
  el.innerHTML = items.map(([k, v, cls]) =>
    `<div class="meta-item"><span class="meta-key">${escapeHtml(k)}</span><span class="meta-val ${cls || ''}">${escapeHtml(String(v))}</span></div>`
  ).join("");
}
function pgClear() {
  document.getElementById("pgOutput").value = "";
  document.getElementById("pgMeta").innerHTML = "";
  document.getElementById("pgMessages").value = '[{"role":"user","content":"مرحبًا، من أنت؟"}]';
}

// ===== [ميزة 2] الموثوقية: قواطع + ذاكرة مؤقتة =====
async function loadResilience() {
  const { data } = await api("/api/circuit");
  if (!data) return;
  // إحصائيات مختصرة
  const open = (data.providers || []).filter(p => p.state === "open").length;
  const half = (data.providers || []).filter(p => p.state === "half_open").length;
  const closed = (data.providers || []).filter(p => p.state === "closed").length;
  document.getElementById("resilienceStats").innerHTML = `
    <div class="stat ok"><div class="num">${closed}</div><div class="lbl">قاطع مغلق (سليم)</div></div>
    <div class="stat warn"><div class="num">${half}</div><div class="lbl">قاطع نصف مفتوح</div></div>
    <div class="stat err"><div class="num">${open}</div><div class="lbl">قاطع مفتوح (متعطل)</div></div>
    <div class="stat"><div class="num">${(data.config || {}).failThreshold || 5}</div><div class="lbl">عتبة الفشل</div></div>
    <div class="stat"><div class="num">${(data.config || {}).openSeconds || 30}s</div><div class="lbl">مدة الفتح</div></div>
  `;
  const rows = data.providers || [];
  const head = `<div class="circuit-row head">
    <div>المزود</div><div>الحالة</div><div>الفشل المتتالي</div><div>زمن الاستجابة</div><div>الصحة</div><div>إجراء</div>
  </div>`;
  const body = rows.map(p => {
    const stateClass = p.state;
    const stateLabel = { closed: "مغلق", open: "مفتوح", half_open: "نصف مفتوح" }[p.state] || p.state;
    const lat = p.avgLatencyMs !== null && p.avgLatencyMs !== undefined ? Math.round(p.avgLatencyMs) + " ms" : "—";
    const healthStatus = (p.health && p.health.status) || "unknown";
    const healthEmoji = { ok: "✅", fail: "❌", unknown: "⚪" }[healthStatus] || "⚪";
    return `<div class="circuit-row">
      <div><b>${escapeHtml(p.providerName)}</b><br><span class="item-id">${escapeHtml(p.providerId)}</span></div>
      <div><span class="circuit-state ${stateClass}">${stateLabel}</span></div>
      <div>${p.fails}</div>
      <div>${lat}</div>
      <div>${healthEmoji} ${escapeHtml(healthStatus)}</div>
      <div><button class="btn btn-sm btn-secondary" onclick="resetCircuit('${escapeHtml(p.providerId)}')">🔁 ضبط</button></div>
    </div>`;
  }).join("");
  document.getElementById("circuitList").innerHTML = head + (body || '<div style="padding:10px; color:var(--muted);">لا مزودين.</div>');
  loadCacheStats();
}
async function resetCircuit(pid) {
  const { status } = await api("/api/circuit/" + encodeURIComponent(pid), { method: "DELETE" });
  if (status === 200) { showToast("✅ تمت إعادة الضبط"); loadResilience(); }
  else showToast("❌ فشل");
}
async function resetAllCircuits() {
  const { status } = await api("/api/circuit/reset", { method: "POST" });
  if (status === 200) { showToast("✅ تمت إعادة ضبط كل القواطع"); loadResilience(); }
  else showToast("❌ فشل");
}
async function loadCacheStats() {
  const { data } = await api("/api/cache");
  if (!data) return;
  document.getElementById("cacheTtl").value = data.ttl;
  const total = data.hits + data.misses;
  const rate = total > 0 ? Math.round((data.hits / total) * 100) : 0;
  const rateClass = rate >= 50 ? "" : (total > 5 ? "low" : "");
  document.getElementById("cacheStats").innerHTML = `
    <div class="stat-grid">
      <div class="cs-card"><div class="cs-num ${data.enabled ? '' : 'err'}">${data.enabled ? "مُفعّل" : "مُعطّل"}</div><div class="cs-lbl">الحالة</div></div>
      <div class="cs-card"><div class="cs-num">${data.size}</div><div class="cs-lbl">إدخالات مخزّنة</div></div>
      <div class="cs-card"><div class="cs-num">${data.hits}</div><div class="cs-lbl">إصابات (hits)</div></div>
      <div class="cs-card"><div class="cs-num">${data.misses}</div><div class="cs-lbl">أخطاء هدف (misses)</div></div>
      <div class="cs-card"><div class="cs-num hit-rate ${rateClass}">${rate}%</div><div class="cs-lbl">نسبة الإصابة</div></div>
      <div class="cs-card"><div class="cs-num">${data.ttl}s</div><div class="cs-lbl">TTL الحالي</div></div>
    </div>
    <p class="hint" style="margin:6px 0 0;">إن TTL = 0 التخزين مُعطّل. الطلبات المتدفقة (stream) لا تُخزَّن أبدًا.</p>
  `;
}
async function invalidateCache() {
  if (!confirm("إفراغ كل الردود المخزّنة؟")) return;
  const { status } = await api("/api/cache/invalidate", { method: "POST" });
  if (status === 200) { showToast("🗑 تم الإفراغ"); loadCacheStats(); }
  else showToast("❌ فشل");
}
async function setCacheTtl() {
  const ttl = parseInt(document.getElementById("cacheTtl").value) || 0;
  const { status } = await api("/api/cache/config", { method: "POST", body: JSON.stringify({ ttlSeconds: ttl }) });
  if (status === 200) { showToast("✅ حُفظ TTL = " + ttl + "s"); loadCacheStats(); }
  else showToast("❌ تعذّر الحفظ");
}

// ===== الاستهلاك =====
async function loadUsage() {
  const { data } = await api("/api/usage");
  if (!data) return;
  const t = data.total || {};
  document.getElementById("usageStats").innerHTML = `
    <div class="stat warn"><div class="num">${t.calls || 0}</div><div class="lbl">إجمالي الطلبات</div></div>
    <div class="stat"><div class="num">${t.tokensIn || 0}</div><div class="lbl">رموز دخل</div></div>
    <div class="stat"><div class="num">${t.tokensOut || 0}</div><div class="lbl">رموز خرج</div></div>
    <div class="stat ok"><div class="num">$${(t.cost || 0).toFixed(4)}</div><div class="lbl">التكلفة الإجمالية</div></div>
    <div class="stat ${t.errors ? 'err' : ''}"><div class="num">${t.errors || 0}</div><div class="lbl">أخطاء</div></div>
  `;
  const pm = data.perModel || {};
  const rows = Object.keys(pm).map(k => {
    const m = pm[k];
    const pid = k.split("/")[0];
    return `<tr>
      <td class="mono">${escapeHtml(k)}</td>
      <td>${escapeHtml(pid)}</td>
      <td>${m.calls}</td>
      <td>${m.tokensIn}</td>
      <td>${m.tokensOut}</td>
      <td>$${(m.cost || 0).toFixed(4)}</td>
      <td>${m.errors || 0}</td>
    </tr>`;
  }).join("");
  document.getElementById("usageBody").innerHTML = rows || '<tr><td colspan="7" style="text-align:center; color:var(--muted);">لا توجد بيانات بعد.</td></tr>';
  const pp = data.perProvider || {};
  const prows = Object.keys(pp).map(k => {
    const m = pp[k];
    return `<tr>
      <td class="mono">${escapeHtml(k)}</td>
      <td>${m.calls}</td>
      <td>${m.tokensIn}</td>
      <td>${m.tokensOut}</td>
      <td>$${(m.cost || 0).toFixed(4)}</td>
      <td>${m.errors || 0}</td>
    </tr>`;
  }).join("");
  document.getElementById("providerUsageBody").innerHTML = prows || '<tr><td colspan="6" style="text-align:center; color:var(--muted);">لا توجد بيانات بعد.</td></tr>';
}
async function resetUsage() {
  if (!confirm("تصفير كل سجل الاستهلاك؟ لا يمكن التراجع.")) return;
  await api("/api/usage/reset", { method: "POST" });
  showToast("🗑 تم التصفير");
  loadUsage();
}

// ===== السجلات =====
async function loadLogs() {
  const { data } = await api("/api/logs?limit=100");
  const logs = (data && data.logs) || [];
  const list = document.getElementById("logsList");
  if (!logs.length) {
    list.innerHTML = '<div class="empty-state"><span class="emoji">📜</span>لا توجد سجلات بعد.</div>';
    return;
  }
  list.innerHTML = logs.map(l => {
    const d = new Date(l.ts * 1000);
    const t = d.toLocaleTimeString("ar-EG", { hour12: false });
    const okCls = l.ok ? "ok" : "err";
    const statusBadge = l.status === 200 ? "200" : (l.status || "—");
    return `<div class="log-line ${okCls}">
      <span class="tag">${t}</span>
      <span class="tag">${l.type || "chat"}</span>
      <span class="tag">${escapeHtml(l.provider || "?")}</span>
      <span class="tag">${escapeHtml(l.model || "?")}</span>
      <span class="tag">HTTP ${statusBadge}</span>
      <span class="tag">${Math.round(l.latencyMs || 0)}ms</span>
      ${l.stream ? '<span class="tag">stream</span>' : ""}
      ${l.chain ? `<span class="tag">chain:${escapeHtml(l.chain)}</span>` : ""}
      ${l.tokensIn ? `<span class="tag">in:${l.tokensIn}</span>` : ""}
      ${l.tokensOut ? `<span class="tag">out:${l.tokensOut}</span>` : ""}
    </div>`;
  }).join("");
}

// ===== الإعدادات =====
async function loadSettings() {
  const { data: info } = await api("/api/info");
  const banner = document.getElementById("authBanner");
  const storedKey = getStoredKey();
  if (info && info.authEnabled) {
    banner.style.display = "block";
    if (storedKey) {
      banner.innerHTML = "🔒 المصادقة مُفعّلة. مفتاحك الحالي مُخزّن في هذه الجلسة: <code>" + storedKey + "</code>. انسخه للأدوات الأخرى (Kilo Code / Roo Code) في ترويسة <code>Authorization: Bearer ...</code>.";
      document.getElementById("gatewayApiKey").value = storedKey;
      document.getElementById("gatewayApiKey").placeholder = "(مفتاحك الحالي — أدخل قيمة جديدة للاستبدال)";
    } else {
      banner.innerHTML = "🔒 المصادقة مُفعّلة. أدخل مفتاحك الحالي في الحقل أدناه ثم احفظه، ليُستخدم تلقائيًا في كل تعديل لاحق في اللوحة. (الأدوات الأخرى تضعه في <code>Authorization: Bearer ...</code>.)";
      document.getElementById("gatewayApiKey").value = "";
      document.getElementById("gatewayApiKey").placeholder = "أدخل مفتاحك الحالي للتفعيل في الجلسة";
    }
    document.getElementById("connApiKey").textContent = storedKey || "(أدخل المفتاح أدناه)";
  } else {
    banner.style.display = "none";
    document.getElementById("connApiKey").textContent = "anykey";
    document.getElementById("gatewayApiKey").value = "";
    document.getElementById("gatewayApiKey").placeholder = "اختر مفتاحًا قويًا";
  }
}
async function setAuth() {
  const key = document.getElementById("gatewayApiKey").value.trim();
  // الخادم يشترط currentKey مطابقًا للمفتاح الحالي المُهيّأ (أو فارغًا إن لم يُهيّأ أي مفتاح بعد).
  // إن لم يوجد مفتاح مخزّن في الجلسة والمصادقة مفعّلة، نفترض أن ما أدخله المستخدم هو المفتاح الحالي
  // (سيرد الخادم بـ 403 إن كان في الحقل مفتاحًا جديدًا).
  let keySet = false;
  try { const st = await api("/api/security/status"); keySet = !!(st.data && st.data.gatewayApiKeySet); } catch (e) {}
  const stored = getStoredKey();
  const currentKey = keySet ? (stored || key) : "";
  const { status, data } = await api("/api/auth", { method: "POST", body: JSON.stringify({ gatewayApiKey: key, currentKey }) });
  if (status === 200) {
    // خزّن المفتاح الجديد فورًا في sessionStorage ليُرسل مع كل طلب لاحق
    setStoredKey(key);
    if (key) {
      showToast("🔐 تم تفعيل المصادقة — المفتاح الحالي مُخزّن في الجلسة. انسخه للأدوات الأخرى: " + key);
    } else {
      showToast("🔓 تم تعطيل المصادقة (anykey)");
    }
    loadSettings();
    loadSecurity();
  } else if (status === 403) {
    showToast("❌ " + ((data && data.error && data.error.message) || "المفتاح الحالي غير صحيح"));
  } else {
    showToast("❌ فشل الحفظ (HTTP " + status + ")");
  }
}

// ===== [أمن] تبويب الأمان =====
async function loadSecurity() {
  // الحالة العامة (عامة)
  const { data: status } = await api("/api/security/status");
  if (status) {
    document.getElementById("securityStats").innerHTML = `
      <div class="stat ${status.gatewayApiKeySet ? 'ok' : 'err'}"><div class="num">${status.gatewayApiKeySet ? '✓' : '✗'}</div><div class="lbl">مفتاح API</div></div>
      <div class="stat ${status.allowlistActive ? 'ok' : 'warn'}"><div class="num">${status.allowlistActive ? '✓' : '—'}</div><div class="lbl">قائمة IP (${status.allowlistCount})</div></div>
      <div class="stat ${status.rateLimitPerMin > 0 ? 'ok' : 'warn'}"><div class="num">${status.rateLimitPerMin > 0 ? status.rateLimitPerMin : '—'}</div><div class="lbl">حد/دقيقة</div></div>
      <div class="stat ${status.blockCrawlers ? 'ok' : 'warn'}"><div class="num">${status.blockCrawlers ? '✓' : '✗'}</div><div class="lbl">حظر الزواحف</div></div>
      <div class="stat ${status.adminEnabled ? 'ok' : 'warn'}"><div class="num">${status.adminEnabled ? '✓' : '—'}</div><div class="lbl">دخول الإدارة</div></div>
      <div class="stat"><div class="num">${status.activeSessions}</div><div class="lbl">جلسات نشطة</div></div>
    `;
  }
  // الإعدادات الكاملة (تتطلب مصادقة)
  const { data: sec, status: st } = await api("/api/security");
  if (st !== 200 || !sec) {
    showToast("⚠️ تعذّر تحميل إعدادات الأمان (تحتاج مصادقة)");
    return;
  }
  document.getElementById("secAllowlist").value = (sec.allowlist || []).join("\n");
  document.getElementById("secRateLimit").value = sec.rateLimitPerMin || 0;
  document.getElementById("secBlockCrawlers").checked = !!sec.blockCrawlers;
  document.getElementById("secTrustProxy").checked = !!sec.trustProxyHeaders;
  document.getElementById("secAdminEnabled").checked = !!sec.adminEnabled;
  document.getElementById("secAdminUser").value = sec.adminUsername || "";
  document.getElementById("secAdminPass").value = "";
  document.getElementById("secAdminPass").placeholder = sec.adminPasswordSet ? "(مُهيّأة — اترك فارغًا للإبقاء)" : "كلمة مرور قوية";
  document.getElementById("secGatewayKey").value = "";
  document.getElementById("secGatewayKey").placeholder = (status && status.gatewayApiKeySet) ? "(مُهيّأ — أدخل قيمة جديدة للاستبدال)" : "اختر مفتاحًا قويًا";
  // إذا كان مفتاح API مُخزّنًا في الجلسة (أدخله المستخدم سابقًا)، أظهره في الحقل لينسخه
  const storedKey = getStoredKey();
  if (storedKey) {
    document.getElementById("secGatewayKey").value = storedKey;
    document.getElementById("secGatewayKey").placeholder = "مفتاحك الحالي (أدخل قيمة جديدة للاستبدال)";
  }
  // تحقق من تطابق حالة الجلسة مع حالة الخادم
  const keyBanner = document.getElementById("securityKeyBanner");
  if (keyBanner) {
    if (status && status.gatewayApiKeySet && !storedKey) {
      keyBanner.style.display = "block";
      keyBanner.innerHTML = "⚠️ مفتاح API مُفعّل على الخادم لكنه غير مُدخل في هذه الجلسة. كل تعديل في هذا التبويب سيفشل بـ 401. أدخل المفتاح الحالي في حقل «مفتاح API للبوابة» أدناه ثم اضغط «💾 حفظ المفتاح» (أو ضع نفس القيمة).";
    } else {
      keyBanner.style.display = "none";
    }
  }
}
async function setGatewayKey() {
  const key = document.getElementById("secGatewayKey").value.trim();
  if (!key) { showToast("❌ أدخل مفتاحًا أو استخدم تبويب الإعدادات للتعطيل"); return; }
  // الخادم يشترط currentKey مطابقًا للمفتاح الحالي (فارغ إن لم يُهيّأ أي مفتاح بعد)
  let keySet = false;
  try { const st = await api("/api/security/status"); keySet = !!(st.data && st.data.gatewayApiKeySet); } catch (e) {}
  const currentKey = keySet ? getStoredKey() : "";
  const res = await fetch("/api/auth", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + getStoredKey() },
    body: JSON.stringify({ gatewayApiKey: key, currentKey })
  });
  if (res.status === 200) {
    setStoredKey(key);  // خزّنه فورًا لكل الطلبات اللاحقة
    showToast("🔐 تم حفظ مفتاح API. المفتاح الحالي مُخزّن في هذه الجلسة. انسخه للأدوات: " + key);
    loadSecurity();
  } else if (res.status === 403) {
    const d = await res.json().catch(() => ({}));
    showToast("❌ " + ((d && d.error && d.error.message) || "المفتاح الحالي غير صحيح"));
  } else {
    showToast("❌ فشل الحفظ (HTTP " + res.status + ")");
  }
}
async function saveAllowlist() {
  const text = document.getElementById("secAllowlist").value;
  const list = text.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  const { status, data } = await api("/api/security", { method: "POST", body: JSON.stringify({ allowlist: list }) });
  if (status === 200) { showToast("✅ حُفظت قائمة IP"); loadSecurity(); }
  else if (status === 401) showToast("🔒 401: مفتاح API غير صحيح. أدخله في تبويب الإعدادات.");
  else showToast("❌ فشل (HTTP " + status + "): " + ((data && data.error && data.error.message) || ""));
}
async function saveRateLimit() {
  const v = parseInt(document.getElementById("secRateLimit").value) || 0;
  const { status, data } = await api("/api/security", { method: "POST", body: JSON.stringify({ rateLimitPerMin: v }) });
  if (status === 200) { showToast("✅ حُفظ حد المعدل = " + v + "/دقيقة"); loadSecurity(); }
  else if (status === 401) showToast("🔒 401: مفتاح API غير صحيح. أدخله في تبويب الإعدادات.");
  else showToast("❌ فشل (HTTP " + status + ")");
}
async function saveBlockCrawlers() {
  const v = document.getElementById("secBlockCrawlers").checked;
  const { status, data } = await api("/api/security", { method: "POST", body: JSON.stringify({ blockCrawlers: v }) });
  if (status === 200) { showToast("✅ حُفظ إعداد حظر الزواحف"); loadSecurity(); }
  else if (status === 401) showToast("🔒 401: مفتاح API غير صحيح. أدخله في تبويب الإعدادات.");
  else showToast("❌ فشل (HTTP " + status + ")");
}
async function saveTrustProxy() {
  const v = document.getElementById("secTrustProxy").checked;
  const { status, data } = await api("/api/security", { method: "POST", body: JSON.stringify({ trustProxyHeaders: v }) });
  if (status === 200) { showToast(v ? "✅ تُوثق X-Forwarded-For الآن (فعّله فقط خلف وكيل موثوق)" : "✅ تُهمل X-Forwarded-For (يُستخدم IP الاتصال الفعلي)"); loadSecurity(); }
  else if (status === 401) showToast("🔒 401: مفتاح API غير صحيح. أدخله في تبويب الإعدادات.");
  else showToast("❌ فشل (HTTP " + status + ")");
}
async function saveAdminCredentials() {
  const enabled = document.getElementById("secAdminEnabled").checked;
  const username = document.getElementById("secAdminUser").value.trim();
  const password = document.getElementById("secAdminPass").value;
  const payload = { adminEnabled: enabled, adminUsername: username };
  if (password) payload.adminPassword = password;
  if (!enabled && !password) payload.clearPassword = true;
  if (enabled && !username) { showToast("❌ أدخل اسم المستخدم"); return; }
  if (enabled && !password && !document.getElementById("secAdminPass").placeholder.includes("مُهيّأة")) {
    showToast("❌ أدخل كلمة المرور أول مرة"); return;
  }
  const { status, data } = await api("/api/security", { method: "POST", body: JSON.stringify(payload) });
  if (status === 200) {
    showToast("✅ حُفظت بيانات الإدارة — قد تحتاج لإعادة الدخول");
    loadSecurity();
  } else if (status === 401) showToast("🔒 401: مفتاح API غير صحيح. أدخله في تبويب الإعدادات.");
  else showToast("❌ فشل (HTTP " + status + "): " + ((data && data.error && data.error.message) || ""));
}
function copyToClipboard(text) {
  if (!text) return;
  navigator.clipboard.writeText(text).then(() => showToast("📋 نُسخ")).catch(() => {
    const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta);
    ta.select(); try { document.execCommand("copy"); showToast("📋 نُسخ"); } catch (e) { showToast("❌ تعذّر النسخ"); }
    document.body.removeChild(ta);
  });
}
async function exportConfig(withKeys) {
  window.location.href = "/api/export?keys=" + (withKeys ? "1" : "0");
  showToast("📥 جارٍ التنزيل…");
}
async function importConfig(event) {
  const file = event.target.files[0];
  if (!file) return;
  const text = await file.text();
  try {
    const data = JSON.parse(text);
    const { status } = await api("/api/import", { method: "POST", body: JSON.stringify(data) });
    if (status === 200) {
      showToast("✅ تم الاستيراد");
      loadSettings();
    } else {
      showToast("❌ فشل الاستيراد");
    }
  } catch (e) {
    showToast("❌ ملف JSON غير صالح");
  }
  event.target.value = "";
}

// ============================================================
//  [جديد v3.0] الدردشة + المستخدمون + المشاريع
// ============================================================

// --- حالة المستخدم الحالي (في الذاكرة) ---
let currentUser = null;       // {user: {...}} من /api/users/me
let chatAbort = null;          // لوقف التدفق

function userToken() {
  // نعتمد على الكوكي gw_user_session (HttpOnly) — لا نقرأه من JS.
  // الطلبات تتضمنه تلقائيًا same-origin. هذه الدالة للتوافق فقط.
  return null;
}

// ===== تبويب المستخدمين =====
async function loadUsers() {
  // إن لم يكن المستخدم مسجلاً (أو ليس admin) نُظهر بانر
  const me = await getCurrentUser();
  const note = document.getElementById("usersLoginNote");
  const app = document.getElementById("usersApp");
  if (!me) {
    note.style.display = "block";
    note.innerHTML = "🔒 يجب تسجيل الدخول (من تبويب «المحادثة») كمستخدم admin لإدارة المستخدمين.";
    app.style.display = "none";
    return;
  }
  if (me.role !== "admin") {
    note.style.display = "block";
    note.innerHTML = "🔒 صلاحياتك غير كافية. هذا التبويب يتطلب دور admin (حسابك: <code>" + escapeHtml(me.username) + "</code>).";
    app.style.display = "none";
    return;
  }
  note.style.display = "none";
  app.style.display = "block";
  const { data, status } = await api("/api/users");
  if (status !== 200 || !data) { showToast("❌ تعذّر تحميل المستخدمين"); return; }
  const users = data.users || [];
  // إحصاءات
  const admins = users.filter(u => u.role === "admin").length;
  const active = users.filter(u => u.active).length;
  document.getElementById("usersStats").innerHTML = `
    <div class="stat"><div class="num">${users.length}</div><div class="lbl">إجمالي</div></div>
    <div class="stat ok"><div class="num">${admins}</div><div class="lbl">مدراء</div></div>
    <div class="stat"><div class="num">${users.length - admins}</div><div class="lbl">مستخدمون</div></div>
    <div class="stat ok"><div class="num">${active}</div><div class="lbl">نشطون</div></div>
  `;
  // قائمة المستخدمين
  const html = users.map(u => `
    <div class="user-row">
      <div><strong>${escapeHtml(u.username)}</strong><br><span class="hint">${escapeHtml(u.displayName || "")}</span></div>
      <div class="hint">${u.createdAt ? new Date(u.createdAt*1000).toLocaleDateString("ar") : "—"}</div>
      <div><span class="badge-role ${u.role}">${u.role}</span></div>
      <div>${u.active ? '✅ نشط' : '⛔ موقوف'}</div>
      <div>
        <button class="btn btn-sm btn-secondary" onclick="toggleUserActive('${u.id}', ${!u.active})">${u.active ? '⛔' : '✅'}</button>
        <button class="btn btn-sm btn-danger" onclick="deleteUser('${u.id}', '${escapeHtml(u.username)}')">🗑</button>
      </div>
    </div>
  `).join("");
  document.getElementById("usersList").innerHTML = html || '<div class="empty-state"><div class="emoji">👥</div>لا مستخدمون بعد.</div>';
}

async function createUser() {
  const username = document.getElementById("newUserUsername").value.trim();
  const password = document.getElementById("newUserPass").value;
  const role = document.getElementById("newUserRole").value;
  const displayName = document.getElementById("newUserDisplay").value.trim();
  if (!username || !password) { showToast("❌ اسم المستخدم وكلمة المرور مطلوبان"); return; }
  const { status, data } = await api("/api/users", { method: "POST", body: JSON.stringify({ username, password, role, displayName }) });
  if (status === 200) {
    showToast("✅ أُنشئ المستخدم " + username);
    document.getElementById("newUserUsername").value = "";
    document.getElementById("newUserPass").value = "";
    document.getElementById("newUserDisplay").value = "";
    loadUsers();
  } else {
    showToast("❌ " + ((data && data.error && data.error.message) || "HTTP " + status));
  }
}

async function toggleUserActive(uid, makeActive) {
  const { status, data } = await api("/api/users/" + uid, { method: "PUT", body: JSON.stringify({ active: makeActive }) });
  if (status === 200) { showToast(makeActive ? "✅ تفعيل" : "⛔ إيقاف"); loadUsers(); }
  else showToast("❌ " + ((data && data.error && data.error.message) || "HTTP " + status));
}

async function deleteUser(uid, name) {
  if (!confirm("حذف المستخدم «" + name + "»؟ لا يمكن التراجع.")) return;
  const { status, data } = await api("/api/users/" + uid, { method: "DELETE" });
  if (status === 200) { showToast("🗑 حُذف"); loadUsers(); }
  else showToast("❌ " + ((data && data.error && data.error.message) || "HTTP " + status));
}

// ===== تبويب المشاريع =====
async function loadProjects() {
  const me = await getCurrentUser();
  const note = document.getElementById("projectsLoginNote");
  const app = document.getElementById("projectsApp");
  if (!me) {
    note.style.display = "block";
    note.innerHTML = "🔒 يجب تسجيل الدخول (من تبويب «المحادثة») لإدارة المشاريع.";
    app.style.display = "none";
    return;
  }
  note.style.display = "none";
  app.style.display = "block";
  const { data, status } = await api("/api/projects");
  if (status !== 200 || !data) { showToast("❌ تعذّر تحميل المشاريع"); return; }
  const projects = data.projects || [];
  if (!projects.length) {
    document.getElementById("projectsList").innerHTML = '<div class="empty-state"><div class="emoji">📁</div>لا مشاريع بعد. أنشئ أول مشروع أعلاه.</div>';
    return;
  }
  // اعرض كل مشروع مع ملفاته (تحميل كسول عند النقر)
  const html = projects.map(p => `
    <div class="proj-card" id="proj-${p.id}">
      <h3>📁 ${escapeHtml(p.name)} <button class="btn btn-sm btn-danger" style="float:inline-start;" onclick="deleteProject('${p.id}', '${escapeHtml(p.name)}')">🗑 حذف</button></h3>
      <div class="meta">${escapeHtml(p.description || "بدون وصف")} · أُنشئ ${p.createdAt ? new Date(p.createdAt*1000).toLocaleDateString("ar") : ""}</div>
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:8px;">
        <input type="file" id="file-${p.id}">
        <button class="btn btn-sm btn-primary" onclick="uploadFile('${p.id}')">⬆ رفع</button>
        <button class="btn btn-sm btn-secondary" onclick="loadProjectFiles('${p.id}')">🔄 تحديث الملفات</button>
      </div>
      <div id="files-${p.id}" class="hint">اضغط «تحديث الملفات» لعرض الملفات.</div>
    </div>
  `).join("");
  document.getElementById("projectsList").innerHTML = html;
  // حمّل ملفات كل مشروع تلقائيًا
  projects.forEach(p => loadProjectFiles(p.id));
}

async function createProject() {
  const name = document.getElementById("projName").value.trim();
  const description = document.getElementById("projDesc").value.trim();
  if (!name) { showToast("❌ اسم المشروع مطلوب"); return; }
  const { status, data } = await api("/api/projects", { method: "POST", body: JSON.stringify({ name, description }) });
  if (status === 200) {
    showToast("✅ أُنشئ المشروع");
    document.getElementById("projName").value = "";
    document.getElementById("projDesc").value = "";
    loadProjects();
  } else showToast("❌ " + ((data && data.error && data.error.message) || "HTTP " + status));
}

async function deleteProject(pid, name) {
  if (!confirm("حذف المشروع «" + name + "» وكل ملفاته؟")) return;
  const { status } = await api("/api/projects/delete", { method: "POST", body: JSON.stringify({ id: pid }) });
  if (status === 200) { showToast("🗑 حُذف"); loadProjects(); }
  else showToast("❌ فشل الحذف");
}

async function loadProjectFiles(pid) {
  const { data, status } = await api("/api/projects/files?project=" + encodeURIComponent(pid));
  const el = document.getElementById("files-" + pid);
  if (status !== 200 || !data) { el.innerHTML = "❌ تعذّر تحميل الملفات"; return; }
  const files = data.files || [];
  if (!files.length) { el.innerHTML = '<span class="hint">لا ملفات بعد.</span>'; return; }
  el.innerHTML = files.map(f => `
    <div class="file-item">
      <span>📄</span>
      <span class="name">${escapeHtml(f.name)}</span>
      <span class="size">${formatSize(f.size)}</span>
      ${f.isText ? `<button class="btn btn-sm btn-secondary" onclick="readFile('${pid}', '${escapeHtml(f.name)}')">👁 عرض</button>` : ''}
      <button class="btn btn-sm btn-danger" onclick="deleteFile('${pid}', '${escapeHtml(f.name)}')">🗑</button>
    </div>
  `).join("");
}

function formatSize(b) {
  if (b < 1024) return b + " B";
  if (b < 1048576) return (b/1024).toFixed(1) + " KB";
  return (b/1048576).toFixed(1) + " MB";
}

async function uploadFile(pid) {
  const input = document.getElementById("file-" + pid);
  if (!input.files || !input.files[0]) { showToast("❌ اختر ملفًا أولًا"); return; }
  const fd = new FormData();
  fd.append("project", pid);
  fd.append("file", input.files[0]);
  // api() لا يدعم multipart — نستخدم fetch مباشرة
  const res = await fetch("/api/projects/upload", { method: "POST", body: fd });
  const data = await res.json().catch(() => ({}));
  if (res.ok) { showToast("⬆ رُفع " + (data.name || "")); loadProjectFiles(pid); input.value = ""; }
  else showToast("❌ " + ((data.error && data.error.message) || "HTTP " + res.status));
}

async function readFile(pid, fname) {
  const { data, status } = await api("/api/projects/file?project=" + encodeURIComponent(pid) + "&file=" + encodeURIComponent(fname));
  if (status !== 200 || !data) { showToast("❌ تعذّر قراءة الملف"); return; }
  const content = data.content || "";
  const trunc = data.truncated ? " (مقتطع — عرض أول 200 ألف حرف)" : "";
  // اعرض في نافذة منبثقة بسيطة
  const w = window.open("", "_blank");
  if (!w) { showToast("❌ اسمح بالنوافذ المنبثقة"); return; }
  w.document.write("<!DOCTYPE html><html dir='rtl' lang='ar'><head><meta charset='utf-8'><title>" + escapeHtml(fname) + "</title><style>body{font-family:monospace;direction:ltr;padding:16px;background:#0f172a;color:#e2e8f0;white-space:pre-wrap;word-wrap:break-word;}</style></head><body>" + escapeHtml(content) + trunc + "</body></html>");
  w.document.close();
}

async function deleteFile(pid, fname) {
  if (!confirm("حذف الملف «" + fname + "»؟")) return;
  const { status } = await api("/api/projects/file/" + encodeURIComponent(pid) + "/" + encodeURIComponent(fname), { method: "DELETE" });
  if (status === 200) { showToast("🗑 حُذف"); loadProjectFiles(pid); }
  else showToast("❌ فشل الحذف");
}

// ===== تبويب الدردشة =====
async function getCurrentUser() {
  if (currentUser) return currentUser;
  const { data, status } = await api("/api/users/me");
  if (status === 200 && data && data.user) {
    currentUser = data.user;
    return currentUser;
  }
  return null;
}

async function loadChat() {
  const me = await getCurrentUser();
  if (!me) {
    document.getElementById("chatLoginCard").style.display = "block";
    document.getElementById("chatAppCard").style.display = "none";
    return;
  }
  document.getElementById("chatLoginCard").style.display = "none";
  document.getElementById("chatAppCard").style.display = "block";
  document.getElementById("chatWelcome").textContent = "مرحبًا " + (me.displayName || me.username) + " 👋";
  await chatLoadModels();
  await chatLoadList();
}

async function chatLogin() {
  const username = document.getElementById("chatLoginUser").value.trim() || "admin";
  const password = document.getElementById("chatLoginPass").value;
  const msgEl = document.getElementById("chatLoginMsg");
  msgEl.textContent = "";
  const res = await fetch("/api/users/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password })
  });
  const data = await res.json().catch(() => ({}));
  if (res.ok && data.ok) {
    currentUser = data.user;
    showToast("✅ مرحبًا " + (data.user.displayName || data.user.username));
    // امسح الحقول
    document.getElementById("chatLoginPass").value = "";
    loadChat();
    // حدّث التبويبات الأخرى
    if (currentTab !== "chat") loadChat();
  } else {
    msgEl.textContent = (data.error && data.error.message) || "فشل تسجيل الدخول";
  }
}

async function chatLogout() {
  await api("/api/users/logout", { method: "POST" });
  currentUser = null;
  chatCurrent = null;
  chatMessages = [];
  showToast("👋 تم تسجيل الخروج");
  loadChat();
}

async function chatLoadModels() {
  const { data, status } = await api("/api/playground/models");
  if (status !== 200 || !data) return;
  const sel = document.getElementById("chatModel");
  const models = data.models || [];
  sel.innerHTML = models.map(m => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.name || m.id)}</option>`).join("");
}

let chatCurrent = null;       // {id, title, messages: []}
let chatMessages = [];

async function chatLoadList() {
  const { data, status } = await api("/api/chats");
  if (status !== 200 || !data) return;
  const chats = data.chats || [];
  const el = document.getElementById("chatList");
  if (!chats.length) {
    el.innerHTML = '<div class="hint" style="padding:8px;">لا محادثات. اضغط «محادثة جديدة».</div>';
    chatCurrent = null;
    chatRenderMessages();
    return;
  }
  el.innerHTML = chats.map(c => `
    <div class="chat-item ${chatCurrent && chatCurrent.id === c.id ? 'active' : ''}" onclick="chatOpen('${c.id}')">
      ${escapeHtml(c.title || "محادثة")}
      <span class="del" onclick="event.stopPropagation(); chatDelete('${c.id}')">🗑</span>
    </div>
  `).join("");
}

async function chatNew() {
  chatCurrent = { id: "", title: "محادثة جديدة", messages: [], model: document.getElementById("chatModel").value };
  chatMessages = [];
  chatRenderMessages();
  // ألغِ تحديد أي محادثة في القائمة
  document.querySelectorAll(".chat-item").forEach(e => e.classList.remove("active"));
}

async function chatOpen(id) {
  // ابحث عن المحادثة — تحتاج GET فردي. نحفظها عند الإنشاء، أو نحمّل القائمة ونجدها.
  // للحفاظ على البساطة: نطلب القائمة (صغيرة) ثم نختار.
  const { data } = await api("/api/chats");
  const chats = (data && data.chats) || [];
  // القائمة المختصرة لا تحتوي messages؛ نحتاج endpoint فردي. كبديل مؤقت، نحفظ التاريخ في الذاكرة عند الاستخدام.
  // لذا نعتمد على localStorage كذاكرة مؤقتة للتاريخ الكامل.
  const stored = JSON.parse(localStorage.getItem("netpro_chat_" + id) || "null");
  const c = chats.find(x => x.id === id);
  if (!c && !stored) return;
  chatCurrent = {
    id: id,
    title: (c && c.title) || (stored && stored.title) || "محادثة",
    messages: (stored && stored.messages) || [],
    model: (stored && stored.model) || (c && c.model) || ""
  };
  chatMessages = chatCurrent.messages.slice();
  if (chatCurrent.model) document.getElementById("chatModel").value = chatCurrent.model;
  chatRenderMessages();
  document.querySelectorAll(".chat-item").forEach(e => e.classList.remove("active"));
  // حدّد العنصر الحالي
  const items = document.querySelectorAll(".chat-item");
  items.forEach(it => { if (it.textContent.includes(chatCurrent.title)) it.classList.add("active"); });
}

function chatRenderMessages() {
  const el = document.getElementById("chatMessages");
  if (!chatMessages.length) {
    el.innerHTML = '<div class="hint" style="text-align:center; padding:40px 12px;">ابدأ الكتابة في الأسفل لإرسال أول رسالة 💬</div>';
    return;
  }
  el.innerHTML = chatMessages.map(m => {
    const role = m.role || "user";
    const label = role === "user" ? "أنت" : (role === "assistant" ? "المساعد" : "النظام");
    return `<div class="msg ${role}"><span class="role">${label}</span>${escapeHtml(m.content || "")}</div>`;
  }).join("");
  el.scrollTop = el.scrollHeight;
}

async function chatSend() {
  const input = document.getElementById("chatInput");
  const text = input.value.trim();
  if (!text) return;
  if (!chatCurrent) await chatNew();
  // أضف رسالة المستخدم
  chatMessages.push({ role: "user", content: text });
  // لو أول رسالة، اجعلها العنوان
  if (chatMessages.length === 1) chatCurrent.title = text.slice(0, 40);
  input.value = "";
  chatRenderMessages();
  // أضف رسالة مساعد فارغة (placeholder للتدفق)
  const aiMsg = { role: "assistant", content: "" };
  chatMessages.push(aiMsg);
  chatRenderMessages();
  const model = document.getElementById("chatModel").value;
  const temperature = parseFloat(document.getElementById("chatTemp").value) || 0.7;
  const maxTokens = parseInt(document.getElementById("chatMaxTokens").value) || 2048;
  const stream = document.getElementById("chatStream").checked;
  chatCurrent.model = model;
  // زر الإيقاف
  document.getElementById("chatSendBtn").style.display = "none";
  document.getElementById("chatStopBtn").style.display = "inline-block";
  try {
    if (stream) {
      await chatSendStream(chatMessages.slice(0, -1), model, temperature, maxTokens, aiMsg);
    } else {
      const res = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Authorization": "Bearer " + (getStoredKey() || "anykey") },
        body: JSON.stringify({ model, messages: chatMessages.slice(0, -1).map(m => ({role:m.role, content:m.content})), temperature, max_tokens: maxTokens, stream: false })
      });
      const data = await res.json();
      if (!res.ok) throw new Error((data.error && data.error.message) || "HTTP " + res.status);
      aiMsg.content = data.choices?.[0]?.message?.content || "";
    }
  } catch (e) {
    aiMsg.content = "❌ خطأ: " + e.message;
  } finally {
    document.getElementById("chatSendBtn").style.display = "inline-block";
    document.getElementById("chatStopBtn").style.display = "none";
    chatRenderMessages();
    // احفظ المحادثة
    await chatSave();
  }
}

async function chatSendStream(history, model, temperature, maxTokens, aiMsg) {
  const ctrl = new AbortController();
  chatAbort = ctrl;
  const res = await fetch("/v1/chat/completions", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + (getStoredKey() || "anykey") },
    body: JSON.stringify({ model, messages: history.map(m => ({role:m.role, content:m.content})), temperature, max_tokens: maxTokens, stream: true }),
    signal: ctrl.signal
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error((data.error && data.error.message) || "HTTP " + res.status);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop();
    for (const line of lines) {
      const t = line.trim();
      if (!t || !t.startsWith("data:")) continue;
      const payload = t.slice(5).trim();
      if (payload === "[DONE]") { return; }
      try {
        const j = JSON.parse(payload);
        const delta = j.choices?.[0]?.delta?.content || "";
        if (delta) {
          aiMsg.content += delta;
          chatRenderMessages();
        }
      } catch (e) {}
    }
  }
}

function chatStop() {
  if (chatAbort) { chatAbort.abort(); chatAbort = null; }
}

async function chatSave() {
  if (!chatCurrent) return;
  chatCurrent.messages = chatMessages;
  // احفظ في الخادم (metadata + الرسائل) + في localStorage (التاريخ الكامل)
  const { status, data } = await api("/api/chats", { method: "POST", body: JSON.stringify({
    id: chatCurrent.id,
    title: chatCurrent.title,
    model: chatCurrent.model,
    messages: chatCurrent.messages
  })});
  if (status === 200) {
    // التقط الـ id الجديد إن كانت محادثة جديدة
    if (data && data.id && !chatCurrent.id) {
      chatCurrent.id = data.id;
    }
    if (chatCurrent.id) {
      localStorage.setItem("netpro_chat_" + chatCurrent.id, JSON.stringify(chatCurrent));
    }
    await chatLoadList();
    // حدّد العنصر الحالي
    document.querySelectorAll(".chat-item").forEach(it => {
      const txt = it.textContent || "";
      if (chatCurrent.id && txt.includes(chatCurrent.id)) it.classList.add("active");
      else if (chatCurrent.title && txt.includes(chatCurrent.title.slice(0, 20))) it.classList.add("active");
    });
  }
}

async function chatDelete(id) {
  if (!confirm("حذف المحادثة؟")) return;
  await api("/api/chats/delete", { method: "POST", body: JSON.stringify({ id }) });
  localStorage.removeItem("netpro_chat_" + id);
  if (chatCurrent && chatCurrent.id === id) { chatCurrent = null; chatMessages = []; chatRenderMessages(); }
  chatLoadList();
  showToast("🗑 حُذفت");
}

// ربط Enter في حقل الإدخال
document.addEventListener("DOMContentLoaded", () => {
  const inp = document.getElementById("chatInput");
  if (inp) {
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); chatSend(); }
    });
  }
});

// ===== دوري =====
setInterval(() => {
  if (currentTab === "overview") loadOverview();
  else if (currentTab === "usage") loadUsage();
  else if (currentTab === "logs") loadLogs();
}, 8000);

// تحميل أولي
loadOverview();
</script>
</body>
</html>
"""


LOGIN_PAGE_HTML = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>🔐 تسجيل الدخول — NetPro AI Gateway</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
    color: #e2e8f0; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 16px;
  }
  .login-card {
    background: rgba(30, 41, 59, 0.95); border: 1px solid #334155;
    border-radius: 14px; padding: 32px 28px; max-width: 380px; width: 100%;
    box-shadow: 0 20px 50px rgba(0,0,0,0.4);
  }
  h1 { text-align: center; font-size: 1.6rem; margin-bottom: 6px; }
  .sub { text-align: center; color: #94a3b8; font-size: 0.86rem; margin-bottom: 24px; }
  .field { margin-bottom: 14px; }
  label { display: block; font-size: 0.84rem; color: #cbd5e1; margin-bottom: 6px; font-weight: 600; }
  input[type="text"], input[type="password"] {
    width: 100%; padding: 11px 14px; border-radius: 8px;
    border: 1px solid #475569; background: #0f172a; color: #f1f5f9;
    font-size: 1rem; transition: border 0.15s;
  }
  input:focus { outline: none; border-color: #3b82f6; }
  button {
    width: 100%; padding: 12px; border: none; border-radius: 8px;
    background: #3b82f6; color: white; font-size: 1rem; font-weight: 700;
    cursor: pointer; transition: background 0.15s; margin-top: 6px;
  }
  button:hover { background: #2563eb; }
  button:disabled { background: #475569; cursor: not-allowed; }
  .err { color: #f87171; font-size: 0.84rem; text-align: center; margin-top: 12px; min-height: 1.2em; }
  .hint { text-align: center; font-size: 0.78rem; color: #64748b; margin-top: 18px; }
  .lock { text-align: center; font-size: 2.6rem; margin-bottom: 8px; }
</style>
</head>
<body>
  <div class="login-card">
    <div class="lock">🔐</div>
    <h1>NetPro AI Gateway</h1>
    <p class="sub">لوحة الإدارة محميّة — سجّل الدخول للمتابعة</p>
    <form onsubmit="doLogin(event)">
      <div class="field">
        <label for="u">اسم المستخدم</label>
        <input type="text" id="u" autocomplete="username" required autofocus>
      </div>
      <div class="field">
        <label for="p">كلمة المرور</label>
        <input type="password" id="p" autocomplete="current-password" required>
      </div>
      <button type="submit" id="btn">دخول</button>
    </form>
    <div class="err" id="err"></div>
    <p class="hint">الجلسة تدوم 8 ساعات. هذا تسجيل دخول إضافي فوق مفتاح API.</p>
  </div>
<script>
async function doLogin(e) {
  e.preventDefault();
  const btn = document.getElementById("btn");
  const err = document.getElementById("err");
  btn.disabled = true; btn.textContent = "جارٍ…"; err.textContent = "";
  try {
    const resp = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: document.getElementById("u").value, password: document.getElementById("p").value })
    });
    const data = await resp.json();
    if (resp.ok && data.ok) {
      window.location.href = "/";
    } else {
      err.textContent = (data && data.error && data.error.message) || ("فشل (HTTP " + resp.status + ")");
      btn.disabled = false; btn.textContent = "دخول";
    }
  } catch (ex) {
    err.textContent = "خطأ شبكة: " + ex.message;
    btn.disabled = false; btn.textContent = "دخول";
  }
}
</script>
</body>
</html>
"""


# ============================================================
#  خادم متعدد الخيوط + فحص صحي دوري
# ============================================================
class ReusableThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """خادم HTTP متعدد الخيوط مع SO_REUSEADDR لتجنّب خطأ المنفذ المحجوز عند إعادة التشغيل."""
    allow_reuse_address = True
    daemon_threads = True


def health_check_loop():
    """خيط خلفي يفحص صحة كل مزود كل 5 دقائق."""
    while True:
        try:
            maybe_probe_all_providers()
        except Exception as e:
            sys.stderr.write("Health check error: %s\n" % str(e))
        time.sleep(60)


def main():
    """نقطة تشغيل البوابة: يحلّل وسائط CLI/البيئة، يهيّئ المخازن والمستخدم
    الافتراضي، يبدأ خيط الفحص الصحي، ثم يشغّل الخادم."""
    global HOST, PORT
    # Fuerza UTF-8 para stdout/stderr en Windows (evita UnicodeEncodeError con texto árabe)
    import io as _io, sys as _sys
    if _sys.stdout and hasattr(_sys.stdout, "reconfigure"):
        try:
            _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if _sys.stderr and hasattr(_sys.stderr, "reconfigure"):
        try:
            _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = _parse_cli_args()
    if args.host or args.bind:
        HOST = args.host or args.bind
    if args.port:
        PORT = args.port
    print("=" * 64)
    print("  NetPro AI Gateway v3.0 — بوابة ذكاء اصطناعي متكاملة")
    print("  واجهة الإدارة:   http://%s:%d/" % (HOST, PORT))
    print("  نقطة OpenAI:     http://%s:%d/v1" % (HOST, PORT))
    # [جديد v3.0] تهيئة متاجر المستخدمين والمشاريع
    os.makedirs(PROJECTS_DIR, exist_ok=True)
    ensure_default_admin()
    print("  المستخدمون:      gateway-users.json  (افتراضي: admin / admin123)")
    print("  المشاريع:        gateway-projects/   (ملفات المستخدمين)")
    if HOST in ("0.0.0.0", "::"):
        # اطبع عنوان الشبكة المحلية للاستخدام من أجهزة أخرى
        try:
            import socket as _sock
            s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            lan_ip = s.getsockname()[0]
            s.close()
            print("  شبكة محلية:      http://%s:%d/v1  (للأجهزة الأخرى)" % (lan_ip, PORT))
        except Exception:
            pass
    gateway_key = get_gateway_api_key()
    if gateway_key:
        print("  مفتاح البوابة:   %s  (مُهيّأ)" % _mask_key(gateway_key))
    else:
        print("  مفتاح محلي:      anykey   (أي قيمة مقبولة — للإنتاج: عيّن مفتاحًا)")
    # طباعة حالة الأمان
    sec = get_security_config()
    print("  — الحماية —")
    print("    IP allowlist:    %s" % ("مفعّل (%d شبكة/IP)" % len(sec.get("allowlist", [])) if sec.get("allowlist") else "معطّل (الكل مسموح)"))
    print("    Rate limiting:   %s" % ("%d/دقيقة" % sec.get("rateLimitPerMin", 0) if sec.get("rateLimitPerMin", 0) else "معطّل"))
    print("    حظر الزواحف:     %s" % ("مفعّل (Shodan/ZoomEye/...)" if sec.get("blockCrawlers", True) else "معطّل"))
    print("    تسجيل دخول الإدارة: %s" % ("مفعّل" if sec.get("adminEnabled", False) else "معطّل"))
    print("  ملف الإعدادات:   %s" % CONFIG_FILE)
    print("  ملف السجل:        %s" % LOG_FILE)
    print("  ملف الاستهلاك:   %s" % USAGE_FILE)
    print("  اضغط Ctrl+C للإيقاف.")
    if HOST == "0.0.0.0" and not sec.get("allowlist") and not gateway_key:
        print("  ⚠️  تحذير: أنت تربط على 0.0.0.0 بدون مفتاح ولا قائمة IP. أي شخص على")
        print("     شبكتك يمكنه الوصول. عيّن مفتاحًا و/أو قائمة IP من تبويب الأمان.")
    print("=" * 64)
    providers = get_providers()
    chains = get_chains()
    if not providers:
        print("\n  ℹ لا توجد مزودون مُهيّؤون بعد. افتح واجهة الإدارة لإضافة مزود.")
    else:
        print("\n  المزودون المُهيّؤون (%d):" % len(providers))
        for p in providers:
            h = get_provider_health(p["id"])
            status_emoji = {"ok": "✅", "fail": "❌", "unknown": "⚪"}.get(h.get("status", "unknown"), "⚪")
            print("    %s %s  →  %s" % (status_emoji, p["id"], p.get("baseUrl", "")))
    if chains:
        print("\n  السلاسل (%d):" % len(chains))
        for c in chains:
            print("    • %s  →  %s" % (c["alias"], " → ".join(c.get("members", []))))
    print()
    # بدء خيط الفحص الصحي
    t = threading.Thread(target=health_check_loop, daemon=True)
    t.start()
    # فحص أولي فوري
    threading.Thread(target=maybe_probe_all_providers, args=(True,), daemon=True).start()

    with ReusableThreadingServer((HOST, PORT), GatewayHandler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nتم إيقاف البوابة.")
            sys.exit(0)


if __name__ == "__main__":
    main()
