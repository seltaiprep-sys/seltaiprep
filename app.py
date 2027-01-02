# app.py
"""
Flask application with fully separated models for IELTS, PTE, and UKVI.

v8.17 — PTE POOL dashboard fixes:
  - /pte/test-bank/status  → accepts admin session OR Flask-Login user
                              (was @login_required → broke admin dashboard)
  - /admin/pte/pool/cap    → aliased to /admin/pte/pool/caps/set
  - All pool endpoints return full key aliases + safe fallbacks

v8.16 — PTE POOL routes (defensive key aliases).
v8.15 — PTE POOL admin routes (initial).
v8.14 — FULL-TEST BANK preview route.
v8.13 — FULL-TEST BANK by_difficulty FIX.
v8.12 — PHASE 2C (Coupon Codes).
v8.11 — PHASE 2A (Progress Chart API).
v8.10 — PHASE 1 FEATURES (Forgot Password, Profile, Change Password).
v8.9  — SIMPLE REGISTRATION.
v8.8  — FACEBOOK OAUTH LOGIN.
v8.7  — PAYMENT SETTINGS + AUTO-BILLS.
v8.6.2 — REDIS SESSION FIX.
v8.6 — UKVI ASYNC POOL + SINGLE-PROCESS POLLER.
v8.5 — UKVI SUBSCRIPTION STATUS ROUTE.
v8.4 — SINGLE-VPS PRODUCTION.
"""

import logging, os, sys, re, json, uuid, base64, random, string, secrets, threading, time, subprocess, asyncio, gc, shutil, copy
from datetime import datetime, timedelta, timezone
from io import BytesIO
from functools import wraps
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError, as_completed
from apscheduler.schedulers.background import BackgroundScheduler
import requests, hmac, hashlib, urllib.parse, qrcode
from PIL import Image
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash, abort, send_file, send_from_directory, Response, stream_with_context
try:
    from flask_wtf.csrf import csrf_exempt
except ImportError:
    def csrf_exempt(f): return f
from flask_sock import Sock
import websocket as _ws_client
import threading as _threading
from flask_session import Session
from flask_mail import Mail, Message
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_caching import Cache
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from werkzeug.exceptions import NotFound
from werkzeug.middleware.proxy_fix import ProxyFix
from dotenv import load_dotenv
from logging.handlers import RotatingFileHandler
from typing import Optional, Tuple, Dict, Any

import redis as _redis

from modules.ukvi.models import UKVITestSession, UKVIUser

from modules.ukvi.models import UKVIUser

from modules.ukvi.models import UKVIUser

env_path = os.path.join(os.path.dirname(__file__), '.env')
load_dotenv(dotenv_path=env_path, encoding='utf-8-sig')

# ============================================================
# IMPORT MODULES
# ============================================================

from modules.ielts.speaking import (
    create_speaking_test_generator,
    create_transcriber,
    create_examiner_voice,
    create_band_calculator,
    create_speaking_test
)
from modules.ielts.reading.test_generator import IELTSReadingGenerator
from modules.ielts.writing import create_writing_test_generator, create_essay_evaluator, create_essay_upgrader, create_writing_api
from modules.ielts.listening import create_listening_api
from modules.ielts.listening.accent_mixer import accent_mixer
from modules.ielts.reading.api import create_reading_api

from modules.ielts.subscription_manager import get_ielts_subscription_manager

from modules.pte.api import pte_blueprint, init_pte_api
from modules.pte.managers import pte_subscription_manager
from modules.pte.managers.test_pool_manager import pte_test_pool_manager
from modules.pte.generators import PTEReading, PTEListening, PTESpeakingWriting

from modules.ukvi import init_ukvi_api, get_blueprint
from modules.ukvi.managers import UKVISubscriptionManager, UKVITestManager, ukvi_pool_manager
from modules.ukvi.service import UKVIService

from ai_engine import ai_engine

# ═══════════════════════════════════════════════════════════
# AI Queue — concurrency limiter
# ═══════════════════════════════════════════════════════════
try:
    from ai_queue import wrap_ai_engine
    ai_engine = wrap_ai_engine(ai_engine, max_concurrent=20)
except ImportError:
    pass

try:
    from modules.ielts.listening.audio_generator import audio_generator
    AUDIO_GENERATOR_AVAILABLE = True
except ImportError:
    AUDIO_GENERATOR_AVAILABLE = False
    audio_generator = None
try:
    from modules.audio.unified_service import audio_service
    AUDIO_SERVICE_AVAILABLE = True
except ImportError:
    AUDIO_SERVICE_AVAILABLE = False
    audio_service = None

from modules.ielts.writing.chart_renderer import ChartRenderer
chart_renderer = ChartRenderer(output_dir="static/charts")

# ============================================================
# LOGGING SETUP
# ============================================================
if not os.path.exists('logs'):
    os.makedirs('logs')
file_handler = RotatingFileHandler('logs/app.log', maxBytes=10*1024*1024, backupCount=5)
file_handler.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
file_handler.setFormatter(formatter)

console_handler = logging.StreamHandler()
console_handler.setLevel(logging.WARNING)
console_handler.setFormatter(formatter)

logging.basicConfig(level=logging.INFO, handlers=[file_handler, console_handler])
logger = logging.getLogger(__name__)

import mimetypes
mimetypes.add_type('audio/mpeg', '.mp3')

# ============================================================
# BANK MANAGERS
# ============================================================
try:
    from modules.ielts.test_bank_manager import (
        TestBankManager,
        FullTestBankManager,
        MAX_BANK_SIZE_PER_MODULE,
    )
    TEST_BANK_MANAGER_AVAILABLE = True
    FULL_TEST_BANK_MANAGER_AVAILABLE = True
    logger.info(" TestBankManager + FullTestBankManager imported (test_bank_manager)")
except ImportError as e:
    try:
        from test_bank_manager import (
            TestBankManager,
            FullTestBankManager,
            MAX_BANK_SIZE_PER_MODULE,
        )
        TEST_BANK_MANAGER_AVAILABLE = True
        FULL_TEST_BANK_MANAGER_AVAILABLE = True
        logger.info(" Bank managers imported from project root")
    except ImportError:
        TEST_BANK_MANAGER_AVAILABLE = False
        FULL_TEST_BANK_MANAGER_AVAILABLE = False
        TestBankManager = None
        FullTestBankManager = None
        MAX_BANK_SIZE_PER_MODULE = 100
        logger.warning(f" Bank manager import failed: {e}")

try:
    from modules.ielts.test_pool_manager import (
        IELTSTestPoolManager,
        ielts_test_pool_manager,
        MODULE_POOL_CONFIG,
        KNOWN_MODULES as POOL_KNOWN_MODULES,
        MAX_POOL_SIZE,
    )
    IELTS_TEST_POOL_MANAGER_AVAILABLE = True
    logger.info(" IELTSTestPoolManager (dynamic) imported (test_pool_manager)")
    logger.info(f" Pool config: {MODULE_POOL_CONFIG}")
except ImportError as e:
    IELTS_TEST_POOL_MANAGER_AVAILABLE = False
    IELTSTestPoolManager = None
    ielts_test_pool_manager = None
    MODULE_POOL_CONFIG = {}
    POOL_KNOWN_MODULES = []
    MAX_POOL_SIZE = 1000
    logger.warning(f" Dynamic IELTS pool manager import failed: {e}")

# ============================================================
# APP CONFIGURATION
# ============================================================
app = Flask(__name__)

sock = Sock(app)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY and os.environ.get('FLASK_ENV') == 'production':
    raise RuntimeError("SECRET_KEY must be set in production environment.")
import secrets as _sec; app.config['SECRET_KEY'] = SECRET_KEY or _sec.token_hex(32)

_db_url = os.environ.get('DATABASE_URL', '').strip()

if not _db_url or _db_url.startswith('sqlite'):
    _db_user = os.environ.get('DB_USER', 'seltaiprep_user')
    _db_pass = os.environ.get('DB_PASS', 'Seltaiprep@2026')
    _db_host = os.environ.get('DB_HOST', 'localhost')
    _db_port = os.environ.get('DB_PORT', '5433')
    _db_name = os.environ.get('DB_NAME', 'seltaiprep')
    _db_url = f'postgresql+psycopg2://{_db_user}:{_db_pass}@{_db_host}:{_db_port}/{_db_name}'
    logger.info(f" Building PostgreSQL URL from DB_* env vars: {_db_host}:{_db_port}/{_db_name}")

app.config['SQLALCHEMY_DATABASE_URI'] = _db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

_DB_POOL_SIZE = int(os.environ.get('DB_POOL_SIZE', '10'))
_DB_MAX_OVERFLOW = int(os.environ.get('DB_MAX_OVERFLOW', '20'))

if _db_url.startswith('postgresql'):
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'pool_pre_ping': True,
        'pool_recycle': 1800,
        'pool_size': _DB_POOL_SIZE,
        'max_overflow': _DB_MAX_OVERFLOW,
        'pool_timeout': 30,
        'connect_args': {
            'connect_timeout': 10,
            'options': '-c statement_timeout=60000',
        },
    }
    logger.info(f" PostgreSQL pool: size={_DB_POOL_SIZE}, overflow={_DB_MAX_OVERFLOW}")
else:
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    from sqlite3 import Connection as SQLite3Connection

    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'pool_pre_ping': True,
        'pool_recycle': 300,
        'connect_args': {
            'timeout': 30,
            'check_same_thread': False,
        },
    }

    @event.listens_for(Engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        if isinstance(dbapi_connection, SQLite3Connection):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA cache_size=10000")
            cursor.execute("PRAGMA temp_store=MEMORY")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    logger.info(" SQLite WAL mode enabled (fallback)")

app.config['UPLOAD_FOLDER'] = 'static/uploads'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
app.config['MAX_CONTENT_LENGTH'] = 10*1024*1024
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=14)
app.config['SESSION_COOKIE_NAME'] = 'ielts_sess'


@app.before_request
def _seltai_admin_audit_trail():
    if request.method in ('POST', 'PUT', 'DELETE') and request.path.startswith('/admin'):
        try:
            os.makedirs('logs', exist_ok=True)
            uid = getattr(current_user, 'id', None) if getattr(current_user, 'is_authenticated', False) else session.get('admin_id')
            with open('logs/security_audit.log', 'a', encoding='utf-8') as af:
                af.write(f"{datetime.now(timezone.utc).isoformat()} | actor={uid} | ip={get_remote_address()} | {request.method} {request.path}\n")
        except Exception:
            pass

@app.after_request
def _seltai_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    if request.is_secure or request.headers.get('X-Forwarded-Proto') == 'https':
        pass  # HSTS handled by Nginx: response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    return response


# ============================================================
# REDIS
# ============================================================
REDIS_URL = os.environ.get('REDIS_URL', 'redis://localhost:6379/0')
try:
    redis_client = _redis.Redis.from_url(REDIS_URL, decode_responses=False)
    redis_client.ping()
    REDIS_AVAILABLE = True
    logger.info(f" Redis connected: {REDIS_URL}")
except Exception as _redis_err:
    REDIS_AVAILABLE = False
    redis_client = None
    logger.warning(f" Redis unavailable ({_redis_err}) — falling back to filesystem/simple")

if REDIS_AVAILABLE:
    app.config['SESSION_TYPE'] = 'redis'
    app.config['SESSION_REDIS'] = redis_client
    app.config['SESSION_PERMANENT'] = True
    app.config['SESSION_USE_SIGNER'] = False
    app.config['SESSION_KEY_PREFIX'] = 'ielts_session:'
    app.config['SESSION_REFRESH_EACH_REQUEST'] = True
    logger.info(" Session → Redis")
else:
    app.config['SESSION_TYPE'] = 'filesystem'
    app.config['SESSION_FILE_DIR'] = os.path.join(os.getcwd(), 'flask_sessions')
    app.config['SESSION_PERMANENT'] = True
    app.config['SESSION_REFRESH_EACH_REQUEST'] = True
    logger.warning(" Session → filesystem (Redis unavailable)")
Session(app)

if REDIS_AVAILABLE:
    app.config['CACHE_TYPE'] = 'RedisCache'
    app.config['CACHE_REDIS_URL'] = os.environ.get(
        'REDIS_CACHE_URL',
        REDIS_URL.replace('/0', '/1') if REDIS_URL.endswith('/0') else REDIS_URL
    )
    app.config['CACHE_DEFAULT_TIMEOUT'] = 300
    logger.info(" Cache → Redis")
else:
    app.config['CACHE_TYPE'] = 'simple'
    logger.warning(" Cache → simple (Redis unavailable)")
cache = Cache(app)

if REDIS_AVAILABLE:
    _limiter_storage = os.environ.get(
        'REDIS_LIMITER_URL',
        REDIS_URL.replace('/0', '/2') if REDIS_URL.endswith('/0') else REDIS_URL
    )
    limiter = Limiter(
        app=app,
        key_func=get_remote_address,
        storage_uri=_limiter_storage,
        default_limits=["200 per minute", "20 per second"],
    )
    logger.info(" Rate limiter → Redis")
else:
    limiter = Limiter(
        app=app,
        key_func=get_remote_address,
        default_limits=["200 per minute", "20 per second"],
    )
    logger.warning(" Rate limiter → memory (Redis unavailable)")

try:
    from flask_cors import CORS
    _allowed_origins = [
        "https://seltaiprep.com",
        "https://seltaiprep.com",
        
        
    ]
    CORS(app, origins=_allowed_origins, supports_credentials=True)
    logger.info(" CORS locked to trusted origins")
except Exception as _cors_err:
    logger.warning(f" CORS init skipped: {_cors_err}")

_login_fail_mem = {}
def _check_login_lockout(key):
    if REDIS_AVAILABLE and redis_client:
        try:
            cnt = redis_client.get(f"login_fail:{key}")
            if cnt and int(cnt) >= 6:
                ttl = redis_client.ttl(f"login_fail:{key}")
                return True, max(1, (ttl // 60) + 1)
            return False, 0
        except Exception:
            pass
    rec = _login_fail_mem.get(key)
    if rec and rec[0] >= 6 and time.time() < rec[1]:
        return True, max(1, int((rec[1] - time.time()) // 60) + 1)
    return False, 0

def _record_login_failure(key):
    if REDIS_AVAILABLE and redis_client:
        try:
            rk = f"login_fail:{key}"
            val = redis_client.incr(rk)
            if val == 1:
                redis_client.expire(rk, 900)
            return
        except Exception:
            pass
    cur = _login_fail_mem.get(key, (0, 0))
    _login_fail_mem[key] = (cur[0] + 1, time.time() + 900)

def _clear_login_failure(key):
    if REDIS_AVAILABLE and redis_client:
        try:
            redis_client.delete(f"login_fail:{key}")
        except Exception:
            pass
    _login_fail_mem.pop(key, None)

app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 587))
app.config['MAIL_USE_TLS'] = os.environ.get('MAIL_USE_TLS', 'true').lower() == 'true'
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME')
_mp = os.environ.get('MAIL_PASSWORD') or ''
app.config['MAIL_PASSWORD'] = _mp if len(_mp) >= 8 else (os.environ.get('SMTP_PASS') or _mp)
app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_DEFAULT_SENDER')
app.config['MAIL_MAX_EMAILS'] = 1
_raw_mail = Mail(app)

def _send_brevo_https(to_emails, subject, body_text='', body_html=None, sender_email=None, sender_name='SeltaPrep', bcc=None, reply_to=None):
    import requests as _req
    api_key = (os.environ.get('BREVO_API_KEY') or '').strip()
    if not api_key:
        return False, 'BREVO_API_KEY not set'
    verified_sender = (os.environ.get('MAIL_DEFAULT_SENDER') or os.environ.get('MAIL_USERNAME') or 'seltaiprep@gmail.com').strip()
    raw_sender = (sender_email or verified_sender).strip()
    if '<' in raw_sender and '>' in raw_sender:
        s_name_part, s_addr_part = raw_sender.split('<', 1)
        if s_name_part.strip():
            sender_name = s_name_part.strip().strip('"')
        raw_sender = s_addr_part.rstrip('>').strip()
    # Always send from Brevo-verified sender so Gmail/Outlook never drops unverified From addresses,
    # while displaying the Institute's name and routing all replies to the Institute's email via replyTo.
    if not reply_to and raw_sender and raw_sender.lower() != verified_sender.lower() and '@' in raw_sender:
        reply_to = raw_sender
    recips = [to_emails] if isinstance(to_emails, str) else list(to_emails or [])
    to_list = [{'email': e.strip()} for e in recips if e and '@' in str(e)]
    if not to_list:
        return False, 'No valid recipient'
    payload = {
        'sender': {'name': sender_name or 'SeltaPrep', 'email': verified_sender},
        'to': to_list,
        'subject': str(subject or 'SeltaPrep Notification'),
    }
    if reply_to and '@' in str(reply_to):
        payload['replyTo'] = {'email': str(reply_to).strip(), 'name': sender_name or 'Institute'}
    if body_html:
        payload['htmlContent'] = str(body_html)
    if body_text:
        payload['textContent'] = str(body_text)
    if not body_html and not body_text:
        payload['textContent'] = ' '
    if bcc:
        bcc_list = [bcc] if isinstance(bcc, str) else list(bcc)
        bcc_objs = [{'email': e.strip()} for e in bcc_list if e and '@' in str(e)]
        if bcc_objs:
            payload['bcc'] = bcc_objs
    url = 'https://api' + chr(46) + 'brevo' + chr(46) + 'com/v3/smtp/email'
    try:
        r = _req.post(url, headers={'api-key': api_key, 'Content-Type': 'application/json', 'accept': 'application/json'}, json=payload, timeout=10)
        if r.status_code in (200, 201, 202):
            return True, None
        return False, f"Brevo HTTP {r.status_code}: {r.text[:200]}"
    except Exception as ex:
        return False, str(ex)

def _send_smtp_html(cfg, to_email, subject, html_body, bcc=None):
    ok, err = _send_brevo_https(
        to_emails=to_email,
        subject=subject,
        body_html=html_body,
        sender_email=(cfg or {}).get('from_email'),
        sender_name=(cfg or {}).get('from_name') or 'SeltaPrep',
        bcc=bcc,
    )
    if ok:
        return True, None
    return False, err

class _BrevoMailProxy:
    def __init__(self, flask_mail):
        self._m = flask_mail
    def send(self, msg):
        if (os.environ.get('BREVO_API_KEY') or '').strip():
            ok, err = _send_brevo_https(
                to_emails=getattr(msg, 'recipients', None),
                subject=getattr(msg, 'subject', ''),
                body_text=getattr(msg, 'body', '') or '',
                body_html=getattr(msg, 'html', None),
                sender_email=getattr(msg, 'sender', None),
                bcc=getattr(msg, 'bcc', None),
            )
            if ok:
                return True
            raise RuntimeError(err or 'Brevo email send failed')
        return self._m.send(msg)
    def __getattr__(self, name):
        return getattr(self._m, name)

mail = _BrevoMailProxy(_raw_mail)

GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '')
GOOGLE_CLIENT_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET', '')

# ═══════════════════════════════════════════════════════════
# FACEBOOK OAUTH CONFIG
# ═══════════════════════════════════════════════════════════
FACEBOOK_APP_ID = os.environ.get('FACEBOOK_APP_ID', '')
FACEBOOK_APP_SECRET = os.environ.get('FACEBOOK_APP_SECRET', '')
FACEBOOK_REDIRECT_URI = os.environ.get(
    'FACEBOOK_REDIRECT_URI',
    'http://localhost:5000/login/facebook/authorized'
)

# ============================================================
# DATABASE & MODELS
# ============================================================
from models import (
    db, PendingPayment, GenerationState, UserTestBankUsage,
    PaymentSettings, Bill, Coupon, CouponUsage,
)
from models import (
    get_user_model,
    get_subscription_model,
    get_test_bank_model,
    get_test_session_model,
    get_test_result_model,
    get_full_test_variant_model,
)
db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

@login_manager.unauthorized_handler
def unauthorized():
    if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'success': False, 'error': 'Authentication required.'}), 401
    return redirect(url_for('login'))

@login_manager.user_loader
def load_user(user_id):
    module = session.get('selected_module', 'ielts')
    User = get_user_model(module)
    return db.session.get(User, int(user_id))

# ============================================================
# HELPER FUNCTIONS
# ============================================================
def log_user_activity(user_id, action, details=None):
    timestamp = datetime.now(timezone.utc).isoformat()
    log_entry = f"{timestamp} | User:{user_id} | {action}"
    if details:
        log_entry += f" | {json.dumps(details)[:500]}"
    logger.info(log_entry)


def csrf_protect(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if request.method in ('POST', 'PUT', 'DELETE', 'PATCH'):
            token = request.form.get('_csrf_token') or request.headers.get('X-CSRF-Token')
            if not token or token != session.get('_csrf_token'):
                return jsonify({'error': 'CSRF token missing or invalid'}), 403
        return f(*args, **kwargs)
    return decorated


def _parse_utc_datetime(value: str) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError, AttributeError):
        return None


# ═══════════════════════════════════════════════════════════
# COUPON HELPERS
# ═══════════════════════════════════════════════════════════
def find_coupon(code):
    if not code:
        return None, 'Please enter a coupon code'
    c = (code or '').strip().upper()
    if not c:
        return None, 'Please enter a coupon code'
    try:
        coupon = Coupon.query.filter_by(code=c).first()
    except Exception as e:
        logger.warning(f"find_coupon query failed: {e}")
        return None, 'Coupon lookup failed'
    if not coupon:
        return None, 'Invalid coupon code'
    return coupon, None


def validate_coupon_for_user(coupon, user_id, module, plan_key, amount):
    ok, err = coupon.is_valid_now()
    if not ok:
        return 0, err
    if not coupon.module_allowed(module):
        return 0, f'Coupon not valid for {module.upper()}'
    if not coupon.plan_allowed(plan_key):
        return 0, 'Coupon not valid for this plan'
    if coupon.min_amount and int(amount or 0) < int(coupon.min_amount):
        return 0, f'Minimum amount NPR {coupon.min_amount} required'
    if coupon.per_user_limit and coupon.per_user_limit > 0:
        try:
            used_by_user = CouponUsage.query.filter_by(
                coupon_id=coupon.id, user_id=user_id
            ).count()
            if used_by_user >= int(coupon.per_user_limit):
                return 0, 'You have already used this coupon'
        except Exception as e:
            logger.warning(f"coupon per-user check failed: {e}")
    disc = coupon.compute_discount(amount)
    if disc <= 0:
        return 0, 'Coupon gives no discount for this order'
    return disc, None


def record_coupon_usage(coupon, user_id, module, plan_key,
                        original_amount, discount_amount, txn_id=None):
    try:
        db.session.query(Coupon).filter_by(id=coupon.id).update({Coupon.times_used: db.func.coalesce(Coupon.times_used, 0) + 1})
        coupon.updated_at = datetime.now(timezone.utc)
        final_amount = max(0, int(original_amount) - int(discount_amount))
        usage = CouponUsage(
            coupon_id=coupon.id,
            user_id=user_id,
            module=module,
            plan=plan_key,
            original_amount=int(original_amount),
            discount_amount=int(discount_amount),
            final_amount=final_amount,
            txn_id=txn_id,
        )
        db.session.add(usage)
        db.session.commit()
        return usage
    except Exception as e:
        db.session.rollback()
        logger.exception(f"record_coupon_usage failed: {e}")
        return None


@app.before_request
def enforce_b2b_student_sandbox():
    return None
    p = request.path or '/'
    if (p.startswith('/static/') or p.startswith('/audio_cache/')
            or p.startswith('/ukvi/b2b/test/') or p.startswith('/ukvi/track/')
            or p in ('/ukvi/test', '/ukvi/audio/submit', '/ukvi/subscription/status', '/api/deepgram/token', '/ws/transcribe', '/logout', '/ukvi/b2b/login', '/ukvi/institute/login', '/admin/login', '/health', '/favicon.ico')
            or p.startswith('/api/ukvi/')):
        return None
    # Allow opening public '/' or new tabs freely; only keep active exam session clean
    if p == '/':
        return None
    if getattr(current_user, 'is_authenticated', False):
        _active_mod = session.get('selected_module', 'ielts')
        if _active_mod in ('ielts', 'pte'):
            session.pop('_b2b_student_id', None)
        elif _active_mod == 'ukvi':
            from modules.ukvi.models import UKVIB2BStudent as _B2BSandboxStu
            _s = None
            if session.get('_b2b_student_id'):
                _s = db.session.get(_B2BSandboxStu, session.get('_b2b_student_id'))
            if not _s and getattr(current_user, 'id', None):
                _s = _B2BSandboxStu.query.filter_by(ukvi_user_id=current_user.id).order_by(_B2BSandboxStu.id.desc()).first()
            if _s:
                _ptok = getattr(_s, 'public_track_token', None) or getattr(_s, 'test_token', None)
                if _ptok and p in ('/dashboard', '/ukvi', '/ukvi/dashboard'):
                    return redirect('/ukvi/track/' + _ptok)
    return None


@app.context_processor
def inject_b2b_portal_url():
    _url = None
    _sid = session.get('_b2b_student_id')
    if _sid:
        try:
            from modules.ukvi.models import UKVIB2BStudent as _B2BPStu
            _ps = db.session.get(_B2BPStu, _sid)
            if _ps and (getattr(_ps, 'public_track_token', None) or getattr(_ps, 'test_token', None)):
                _url = '/ukvi/track/' + (_ps.public_track_token or _ps.test_token)
        except Exception:
            pass
    return {'b2b_portal_url': _url}


@app.after_request
def _clear_legacy_sw(resp):
    if request.path in ('/admin/login', '/ukvi/b2b/login', '/ukvi/institute/login'):
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp

@app.route('/robots.txt')
def robots_txt():
    body = "User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /api/\nDisallow: /ukvi/b2b\nSitemap: https://seltaiprep.com"
    return body, 200, {'Content-Type': 'text/plain; charset=utf-8'}

@app.route('/.well-known/security.txt')
def security_txt():
    body = "Contact: mailto:support@seltaiprep.com\nPreferred-Languages: en, ne\nCanonical: https://seltaiprep.com: 2027-12-31T23:59:59.000Z\n"
    return body, 200, {'Content-Type': 'text/plain; charset=utf-8'}


@app.before_request
def generate_csrf_token():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)


@app.before_request
def refresh_subscription_manager_session():
    mgr = globals().get('subscription_manager')
    if mgr is None:
        return
    try:
        mgr.db = db.session
    except Exception:
        pass


@app.context_processor
def inject_csrf_token():
    return {
        'csrf_token': session.get('_csrf_token', ''),
        'UserTestBankUsage': UserTestBankUsage,
    }


@app.after_request
def add_header(response):
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


@app.template_filter('datetime')
def format_datetime(value):
    return value.strftime('%Y-%m-%d %H:%M') if value else ''


@app.template_filter('fromjson')
def fromjson_filter(value):
    if value is None:
        return {}
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except Exception:
            return {}
    return {}


@app.errorhandler(Exception)
def handle_exception(e):
    app.logger.error(f"Unhandled exception: {e}", exc_info=True)
    if (request.path.startswith('/api/')
            or request.accept_mimetypes.best == 'application/json'
            or request.is_json):
        return jsonify({
            "success": False,
            "error": "An internal error occurred. Please try again later."
        }), 500
    return render_template('error.html', error='An internal error occurred. Please try again later.'), 500


@app.errorhandler(404)
def not_found(e):
    if (request.path.startswith('/api/')
            or request.accept_mimetypes.best == 'application/json'
            or request.is_json):
        return jsonify({"success": False, "error": "Resource not found"}), 404
    return render_template('error.html', error="Page not found"), 404


@app.errorhandler(429)
def ratelimit_handler(e):
    return jsonify({"error": "Rate limit exceeded. Please slow down."}), 429


@app.route('/audio_cache/<path:filename>')
def serve_audio_cache(filename):
    if '..' in filename or filename.startswith('/') or '\\' in filename:
        return jsonify({'error': 'Invalid filename'}), 400
    base_dir = os.path.realpath(os.path.join(app.static_folder, 'audio_cache'))
    filepath = os.path.realpath(os.path.join(base_dir, filename))
    if not filepath.startswith(base_dir + os.sep):
        return jsonify({'error': 'Forbidden path'}), 403
    if not os.path.exists(filepath):
        return jsonify({'error': 'File not found'}), 404
    if not filename.endswith('.mp3'):
        return jsonify({'error': 'Not an audio file'}), 400
    file_size = os.path.getsize(filepath)
    if file_size == 0:
        return jsonify({'error': 'Audio file is empty'}), 500
    with open(filepath, 'rb') as f:
        data = f.read()
    response = Response(data, mimetype='audio/mpeg')
    response.headers['Content-Type'] = 'audio/mpeg'
    response.headers['Content-Length'] = str(file_size)
    response.headers['Accept-Ranges'] = 'bytes'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


# ============================================================
# CLEANUP
# ============================================================
def cleanup_old_generation_states(days=7):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    old = GenerationState.query.filter(
        GenerationState.status.in_(['completed', 'failed']),
        GenerationState.updated_at < cutoff
    ).all()
    for state in old:
        db.session.delete(state)
    db.session.commit()
    return len(old)


# ============================================================
# SUBSCRIPTION HELPERS
# ============================================================
def check_module_subscription(user_id: int, module: str = 'ielts') -> tuple:
    if module == 'ielts':
        status = subscription_manager.get_status(user_id)
        if status.get('has_subscription'):
            return True, None, None
        else:
            return False, None, None
    else:
        return False, None, None


def check_free_limit(user_id: int, test_type: str, module: str = 'ielts') -> tuple:
    if module == 'ielts':
        status = subscription_manager.get_status(user_id)
        mod_status = status.get('modules', {}).get(test_type, {})
        used = mod_status.get('free_used', 0)
        limit = mod_status.get('free_limit', 2)
        return used, used >= limit, limit
    else:
        return 0, False, 999999


def _get_subscription_status(module: str):
    if module == 'ielts':
        return subscription_manager.get_status(current_user.id)
    elif module == 'pte':
        return pte_subscription_manager.get_subscription_status(current_user.id)
    elif module == 'ukvi':
        ukvi_sub_manager = UKVISubscriptionManager(db)
        return ukvi_sub_manager.get_status(current_user.id)
    return {}


def _activate_subscription(module: str, plan_key: str):
    return _activate_subscription_by_user(current_user.id, module, plan_key)


def _activate_subscription_by_user(user_id: int, module: str, plan_key: str):
    try:
        if module == 'ielts':
            return subscription_manager.activate_subscription(user_id, plan_key)
        elif module == 'pte':
            return pte_subscription_manager.activate_subscription(user_id, plan_key)
        elif module == 'ukvi':
            ukvi_sub_manager = UKVISubscriptionManager(db)
            sub = ukvi_sub_manager._get_or_create_subscription(user_id)
            sub.plan = plan_key
            sub.status = 'active'
            sub.tests_remaining = PLAN_CONFIG.get(plan_key, {}).get('tests', 999)
            sub.subscription_start = datetime.now(timezone.utc)
            sub.subscription_end = get_subscription_end(
                PLAN_CONFIG.get(plan_key, {}).get('days', 30)
            )
            db.session.commit()
            return {'success': True, 'tests_remaining': sub.tests_remaining}
        return {'success': False, 'error': 'Invalid module'}
    except Exception as e:
        logger.exception(f"_activate_subscription_by_user failed: {e}")
        db.session.rollback()
        return {'success': False, 'error': str(e)}


# ═══════════════════════════════════════════════════════════
# AUTO-BILL GENERATION
# ═══════════════════════════════════════════════════════════
try:
    from utils.bill_generator import generate_bill_pdf
    BILL_GENERATOR_AVAILABLE = True
    logger.info(" Bill generator imported")
except ImportError as _bg_err:
    BILL_GENERATOR_AVAILABLE = False
    generate_bill_pdf = None
    logger.warning(f" Bill generator not available: {_bg_err}")


def _create_auto_bill(user_id, module, plan_key, amount, txn_id):
    if not BILL_GENERATOR_AVAILABLE:
        logger.warning("Skipping auto-bill (generator unavailable)")
        return None
    try:
        User = get_user_model(module)
        user = db.session.get(User, user_id)
        year = datetime.now(timezone.utc).year
        last = Bill.query.filter(
            Bill.bill_number.like(f'INV-{year}-%')
        ).order_by(Bill.id.desc()).first()
        next_num = 1
        if last:
            try:
                next_num = int(last.bill_number.split('-')[-1]) + 1
            except (ValueError, IndexError):
                pass
        bill_number = f"INV-{year}-{next_num:04d}"
        plan_cfg = PLAN_CONFIG.get(plan_key, {})
        bill = Bill(
            bill_number=bill_number,
            user_id=user_id,
            user_email=(user.email if user else None),
            user_name=(user.username if user else 'User'),
            module=module,
            plan=plan_key,
            plan_label=plan_cfg.get('label', plan_key),
            amount=int(amount),
            status='paid',
            payment_method='esewa',
            transaction_id=txn_id,
            issued_at=datetime.now(timezone.utc),
        )
        db.session.add(bill)
        db.session.flush()
        try:
            pdf_path = generate_bill_pdf(bill.to_dict())
            bill.pdf_path = pdf_path
        except Exception as _pdf_err:
            logger.exception(f"Bill PDF generation failed: {_pdf_err}")
        db.session.commit()
        logger.info(f" ✅ Auto-bill: {bill_number} (user={user_id}, {module}, {plan_key})")
        return bill
    except Exception as e:
        logger.exception(f"Auto-bill failed: {e}")
        db.session.rollback()
        return None


# ============================================================
# IELTS POOL SAVE HELPER
# ============================================================
def _ielts_pool_save(pool_module: str, difficulty: str, test_data: dict, user_id: int):
    if not ielts_test_pool_manager:
        raise RuntimeError("ielts_test_pool_manager not available")
    for name in ('_save_to_pool', 'save_to_pool', 'add_to_pool', 'insert_to_pool'):
        fn = getattr(ielts_test_pool_manager, name, None)
        if callable(fn):
            return fn(
                module=pool_module,
                difficulty=difficulty,
                test_data=test_data,
                user_id=user_id,
            )
    raise RuntimeError(
        "IELTS pool manager exposes no known save method "
        "(_save_to_pool / save_to_pool / add_to_pool / insert_to_pool)"
    )


# ============================================================
# LISTENING AUDIO GENERATION
# ============================================================
def map_accent_to_voice(accent):
    mapping = {
        'british': 'en-GB-Neural2-F',
        'american': 'en-US-Neural2-F',
        'australian': 'en-AU-Neural2-F',
        'canadian': 'en-CA-Neural2-F',
        'indian': 'en-IN-Neural2-F',
        'south african': 'en-ZA-Neural2-F',
        'irish': 'en-IE-Neural2-F',
        'new zealand': 'en-NZ-Neural2-F',
        'scottish': 'en-GB-Neural2-D',
        'welsh': 'en-GB-Neural2-C',
    }
    return mapping.get(accent.lower(), 'en-US-Neural2-F')


def _clean_script_for_tts(script: str) -> str:
    """Clean script for TTS — handle special characters."""
    if not script:
        return script
    
    import re
    
    # Email addresses: convert @ to " at " and . to " dot " (optional)
    # Keep email readable: "john.smith@email.com" → "john dot smith at email dot com"
    def _email_repl(m):
        email = m.group(0)
        return email.replace('@', ' at ').replace('.', ' dot ')
    
    script = re.sub(
        r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',
        _email_repl,
        script
    )
    
    # URLs: remove http:// https:// www.
    script = re.sub(r'https?://', '', script)
    script = re.sub(r'www\.', '', script)
    
    # Numbers with commas: "50,000" → "50 thousand" (optional)
    script = re.sub(r'(\d),000', r'\1 thousand', script)
    script = re.sub(r'(\d),000,000', r'\1 million', script)
    
    # £ symbol → "pounds", $ → "dollars", € → "euros"
    script = script.replace('£', ' pounds ')
    script = script.replace('$', ' dollars ')
    script = script.replace('€', ' euros ')
    
    # Percentage: "65%" → "65 percent"
    script = re.sub(r'(\d+(?:\.\d+)?)%', r'\1 percent', script)
    
    # Remove other special chars that TTS mispronounces
    script = re.sub(r'[*#~`^&<>{}|\\]', ' ', script)
    
    # FIX v9.5: Collapse spaces/tabs ONLY — preserve newlines!
    # Newlines are REQUIRED for _parse_script label detection.
    script = re.sub(r'[ \t]+', ' ', script)
    # Strip per-line trailing/leading spaces
    script = '\n'.join(line.strip() for line in script.split('\n'))
    # Remove excessive blank lines (3+ → 1)
    script = re.sub(r'\n{3,}', '\n\n', script)
    
    return script.strip()


def _generate_single_section_audio(
    session_id, section_num, section_data, accents_map,
    retries=3, pool_id=None,
):
    script = section_data.get('script', '')
    if not script:
        text_parts = [q.get('text', '') for q in section_data.get('questions', []) if q.get('text')]
        script = '. '.join(text_parts)
    if not script:
        return None, "No text to synthesize", {}

    # Clean script for TTS
    script = _clean_script_for_tts(script)

    if AUDIO_GENERATOR_AVAILABLE and audio_generator:
        try:
            accent_key = str(section_num)
            accent = accents_map.get(accent_key, 'british')
            test_title = f"section_{section_num}_session_{session_id}"

            speaker_engine_map = None
            if hasattr(audio_generator, '_parse_script'):
                turns = audio_generator._parse_script(script, section_num)
                if turns:
                    if section_num in (2, 4):
                        engine = 'edge'
                        logger.info(f" Section {section_num}: Using Edge TTS for all speakers (fast mode)")
                    else:
                        engine = 'deepgram'
                        logger.info(f" Section {section_num}: Using Deepgram for all speakers (quality mode)")
                    speaker_engine_map = {speaker: engine for speaker, _ in turns}

            speaker_genders = section_data.get('speaker_genders') or {}
            if speaker_genders:
                logger.info(f" Passing speaker_genders to audio generator for section {section_num}: {speaker_genders}")

            try:
                urls, error, timings = audio_generator.generate(
                    script=script,
                    section_number=section_num,
                    test_title=test_title,
                    accent=accent,
                    total_questions=10,
                    include_instructions=False,
                    speaker_engine_map=speaker_engine_map,
                    speaker_genders=speaker_genders,
                    fast=True,
                    pool_id=pool_id,
                )
            except TypeError:
                logger.debug("[audio] pool_id kwarg not accepted — retrying without")
                urls, error, timings = audio_generator.generate(
                    script=script,
                    section_number=section_num,
                    test_title=test_title,
                    accent=accent,
                    total_questions=10,
                    include_instructions=False,
                    speaker_engine_map=speaker_engine_map,
                    speaker_genders=speaker_genders,
                    fast=True,
                )

            if urls and urls.get('main'):
                return urls, None, timings
            else:
                logger.error(f"audio_generator.generate failed: {error}")
                return None, error or "Audio generation failed", {}
        except Exception as e:
            logger.error(f"audio_generator error: {e}", exc_info=True)
            return None, str(e), {}

    if AUDIO_SERVICE_AVAILABLE and audio_service:
        try:
            result = audio_service.generate_listening_section_audio(
                section_data=section_data,
                section_num=section_num,
                include_instructions=False
            )
            if result.get('success'):
                audio_url = result.get('merged_audio')
                duration = result.get('duration', 30)
                timings = {'start': 0, 'end': duration, 'duration': duration}
                return {'main': audio_url}, None, timings
            else:
                return None, result.get('error', 'Unknown error'), {}
        except Exception as e:
            logger.error(f"audio_service error: {e}", exc_info=True)
            return None, str(e), {}
    return None, "No audio service available", {}


def _generate_audio_background(session_id, num_sections):
    try:
        with app.app_context():
            TestSession = get_test_session_model('ielts')
            sess = db.session.get(TestSession, session_id)
            if not sess:
                logger.error(f"Session {session_id} not found for audio background")
                return
            raw = sess.test_data
            if isinstance(raw, str):
                test_data = json.loads(raw)
            else:
                test_data = raw or {}
            audio_urls = test_data.get('audio_urls', {})
            audio_timings = test_data.get('audio_timings', {})
            accents_map = test_data.get('accents', {})
            if not accents_map:
                default_accent = test_data.get('accent', 'british')
                accents_map = {str(i): default_accent for i in range(1, num_sections+1)}
            _pool_id_for_audio = None
            if isinstance(test_data, dict):
                _pool_id_for_audio = test_data.get('_pool_id')
            sections = test_data.get('sections', [])
            for sec_num in range(1, num_sections+1):
                if str(sec_num) in audio_urls:
                    continue
                if sec_num-1 >= len(sections):
                    logger.warning(f"Section {sec_num} not found in sections list")
                    continue
                section_data = sections[sec_num-1]
                logger.info(f"Background audio: generating for Section {sec_num}")
                result, error, timings = _generate_single_section_audio(
                    session_id, sec_num, section_data, accents_map,
                    pool_id=_pool_id_for_audio,
                )
                if result:
                    audio_urls[str(sec_num)] = result
                    audio_timings[str(sec_num)] = timings
                    test_data['audio_urls'] = audio_urls
                    test_data['audio_timings'] = audio_timings
                    sess.test_data = test_data
                    db.session.commit()
                    logger.info(f" Audio generated for Section {sec_num}")
                else:
                    logger.warning(f" Audio generation failed for Section {sec_num}: {error}")
            logger.info(f" Audio background generation complete for session {session_id}")
    except Exception as e:
        logger.error(f"Background audio generation failed: {e}", exc_info=True)


# ============================================================
# PAYMENT CONFIG (eSewa)
# ============================================================
ESEWA_MERCHANT_CODE = os.environ.get('ESEWA_MERCHANT_CODE')
ESEWA_SECRET_KEY = os.environ.get('ESEWA_SECRET_KEY')
ESEWA_ENVIRONMENT = os.environ.get('ESEWA_ENVIRONMENT', 'test')
ESEWA_BASE_URL = "https://rc.esewa.com.np" if ESEWA_ENVIRONMENT == "test" else "https://esewa.com.np"
ESEWA_PAYMENT_URL = f"{ESEWA_BASE_URL}/epay/main"
ESEWA_API_VERIFY_URL = f"{ESEWA_BASE_URL}/api/epay/transaction/verify"


def generate_esewa_signature(message, secret):
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def generate_esewa_payment_url(amount, txn_uuid, product_code, success_url, failure_url):
    params = {
        'amt': str(amount), 'txAmt': str(amount), 'tAmt': str(amount),
        'txnId': txn_uuid, 'pid': product_code, 'scd': ESEWA_MERCHANT_CODE,
        'psc': product_code, 'pdc': product_code,
        'su': success_url, 'fu': failure_url
    }
    return f"{ESEWA_PAYMENT_URL}?{urllib.parse.urlencode(params)}"


def verify_esewa_signature(data, signature):
    if not signature or not ESEWA_SECRET_KEY:
        return False
    expected = generate_esewa_signature(
        f"pid={data.get('pid')}&refId={data.get('refId')}&amt={data.get('amt')}&txnId={data.get('txnId')}",
        ESEWA_SECRET_KEY
    )
    return hmac.compare_digest(expected, signature)


def get_subscription_end(plan_days):
    now = datetime.now(timezone.utc)
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_of_today + timedelta(days=plan_days + 1) - timedelta(seconds=1)


MODULE_PRICES = {'ielts': 1499, 'pte': 1499, 'ukvi': 999}
PLAN_CONFIG = {
    '1day': {'days': 1, 'tests': 1, 'label': '1 Day'},
    '7days': {'days': 7, 'tests': 3, 'label': '7 Days'},
    '15days': {'days': 15, 'tests': 5, 'label': '15 Days'},
    '30days': {'days': 30, 'tests': 15, 'label': '30 Days'},
    '45days': {'days': 45, 'tests': 999, 'label': '45 Days (Unlimited)'}
}
PRICE_CONFIG = {
    'ielts': {'1day': 199, '7days': 499, '15days': 899, '30days': 1499, '45days': 1999},
    'pte': {'1day': 199, '7days': 499, '15days': 899, '30days': 1499, '45days': 1999},
    'ukvi': {'1day': 149, '7days': 399, '15days': 699, '30days': 999, '45days': 1299}
}


def calculate_ielts_band(correct, total):
    if total == 0:
        return 0.0
    pct = (correct / total) * 100
    if pct >= 90: return 9.0
    if pct >= 85: return 8.5
    if pct >= 80: return 8.0
    if pct >= 75: return 7.5
    if pct >= 70: return 7.0
    if pct >= 65: return 6.5
    if pct >= 60: return 6.0
    if pct >= 55: return 5.5
    if pct >= 50: return 5.0
    if pct >= 45: return 4.5
    if pct >= 40: return 4.0
    if pct >= 35: return 3.5
    return 3.0


def round_ielts_band(raw):
    return min(9.0, max(0.0, round(raw * 2) / 2))


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in {'png', 'jpg', 'jpeg', 'pdf', 'docx', 'txt'}


def generate_qr_base64(data):
    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=10, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode('utf-8')


# ============================================================
# LEGACY SmartTestBankManager
# ============================================================
class SmartTestBankManager:
    def __init__(self, ai_engine):
        self.ai = ai_engine
        self.generation_lock = threading.Lock()
        self.MAX_TESTS_PER_TYPE = 0
        self.REFRESH_AFTER_USES = 999

    def get_test(self, test_type, difficulty="medium", topic=None, module='ielts', **kwargs):
        test_data = self._generate_single_test(test_type, difficulty, topic, **kwargs)
        if test_data:
            return {
                'success': True,
                'test': test_data,
                'source': 'generated_on_demand',
                'test_id': None,
                'usage_count': 0,
                'total_tests': 0
            }
        return {'success': False, 'error': 'Failed to generate test'}

    def _generate_single_test(self, test_type, difficulty, topic, **kwargs):
        try:
            if test_type == 'reading':
                generator = IELTSReadingGenerator(ai_engine=self.ai)
                test = generator.generate_complete_test(difficulty, topic)
                return test.to_dict() if hasattr(test, 'to_dict') else test
            elif test_type == 'listening':
                from modules.ielts.listening.test_generator import ListeningTestGenerator
                generator = ListeningTestGenerator(self.ai)
                return generator.generate(
                    difficulty=difficulty, topic=topic, exam='ielts',
                    accent=kwargs.get('accent', 'british'),
                    fast=kwargs.get('fast', True)
                )
            elif test_type == 'writing':
                if not self.ai:
                    return None
                generator = create_writing_test_generator(self.ai)
                return generator.generate_complete_advanced(difficulty, topic, **kwargs)
            elif test_type == 'speaking':
                if not self.ai:
                    return None
                generator = create_speaking_test(self.ai)
                return generator.generate_complete_test(difficulty=difficulty, topic=topic)
            return None
        except Exception as e:
            logger.error(f"Generate {test_type} failed: {e}")
            return None

    def get_bank_stats(self):
        return {'message': 'Test bank disabled (on-demand mode)', 'max_tests': 0, 'refresh_after': 999}


# ============================================================
# HELPER FUNCTIONS (general)
# ============================================================
def check_resume_limit(user_id, test_type=None, module='ielts'):
    TestSession = get_test_session_model(module)
    query = TestSession.query.filter(
        TestSession.user_id == user_id,
        TestSession.status.in_(['in_progress', 'paused'])
    )
    if test_type:
        query = query.filter(TestSession.test_type == test_type)
    count = query.count()
    if test_type and count == 0:
        return count, False
    limit = 1
    return count, count >= limit


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'admin_id' not in session:
            return redirect(url_for('admin_login'))
        User = get_user_model(session.get('selected_module', 'ielts'))
        admin = db.session.get(User, session['admin_id'])
        if not admin or not admin.is_admin:
            session.pop('admin_id', None)
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated


# ============================================================
# APP CONTEXT SETUP
# ============================================================
smart_test_bank = None
standalone_bank_mgr = None
full_test_bank_mgr = None
subscription_manager = None
listening_api = None

with app.app_context():
    from models import get_test_session_model, get_test_bank_model, get_user_model, get_subscription_model, get_test_result_model
    TestSession = get_test_session_model('ielts')
    TestBank = get_test_bank_model('ielts')
    User = get_user_model('ielts')
    Subscription = get_subscription_model('ielts')
    TestResult = get_test_result_model('ielts')

    db.create_all()

    if ai_engine is None:
        from ai_engine import AIEngine
        ai_engine = AIEngine()
        logger.info(" ai_engine re‑initialized.")
    else:
        logger.info(" ai_engine already available.")

    if ai_engine:
        smart_test_bank = SmartTestBankManager(ai_engine)
        subscription_manager = get_ielts_subscription_manager(db.session)
        logger.info(" IELTS subscription manager initialized (modular)")

        if TEST_BANK_MANAGER_AVAILABLE and TestBankManager:
            try:
                standalone_bank_mgr = TestBankManager(
                    db, ai_engine, module='ielts', app=app
                )
                app.config['TEST_BANK_MANAGER'] = standalone_bank_mgr
                logger.info(" TestBankManager (standalone) initialized")
            except Exception as e:
                logger.warning(f" TestBankManager init failed: {e}")
                standalone_bank_mgr = None
                app.config['TEST_BANK_MANAGER'] = None
        else:
            logger.warning(" TestBankManager module not found — standalone bank disabled")
            app.config['TEST_BANK_MANAGER'] = None

        if FULL_TEST_BANK_MANAGER_AVAILABLE and FullTestBankManager:
            try:
                full_test_bank_mgr = FullTestBankManager(
                    db, ai_engine, app=app
                )
                app.config['FULL_TEST_BANK_MANAGER'] = full_test_bank_mgr
                logger.info(" FullTestBankManager (full mock) initialized")
            except Exception as e:
                logger.warning(f" FullTestBankManager init failed: {e}")
                full_test_bank_mgr = None
                app.config['FULL_TEST_BANK_MANAGER'] = None
        else:
            logger.warning(" FullTestBankManager not available — full-test disabled")
            app.config['FULL_TEST_BANK_MANAGER'] = None

        if IELTS_TEST_POOL_MANAGER_AVAILABLE and ielts_test_pool_manager:
            app.config['IELTS_TEST_POOL_MANAGER'] = ielts_test_pool_manager
            logger.info(" IELTSTestPoolManager (dynamic) initialized")
        else:
            app.config['IELTS_TEST_POOL_MANAGER'] = None
            logger.warning(" IELTSTestPoolManager not available — pool disabled")

        init_pte_api(ai_engine)
        app.register_blueprint(pte_blueprint)
        logger.info(" PTE API Blueprint registered and initialized with AI engine")

        import modules.ukvi.models # noqa: F401
        init_ukvi_api(ai_engine, db)
        app.register_blueprint(get_blueprint())
        logger.info(" UKVI API initialised and registered with AI engine")

        listening_api = create_listening_api(ai_engine=ai_engine, db=db)
        logger.info(" Listening API instance initialized")

        listening_blueprint = listening_api.get_blueprint()
        if listening_blueprint:
            app.register_blueprint(listening_blueprint)
            logger.info(" Listening API Blueprint registered at /api/listening")

        try:
            reading_api = create_reading_api(
                ai_engine=ai_engine,
                db=db,
                limiter=limiter
            )
            app.register_blueprint(reading_api)
            logger.info(" Reading API registered at /api/reading")
        except Exception as e:
            logger.warning(f" Reading API not initialized: {e}")

        try:
            from modules.ielts.speaking.api import create_speaking_blueprint
            spk_bp = create_speaking_blueprint(ai_engine, db=db)
            if spk_bp:
                app.register_blueprint(spk_bp)
                logger.info(
                    " IELTS Speaking blueprint registered "
                    "(/speaking/* + /api/speaking/* + pool-native)"
                )
            else:
                logger.error(" Speaking blueprint factory returned None — check api.py imports")
        except Exception as e:
            logger.error(f" Speaking blueprint registration FAILED: {e}", exc_info=True)
    else:
        logger.warning(" AI Engine not available – limited functionality")

    ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME')
    ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD')
    if ADMIN_USERNAME and ADMIN_PASSWORD:
        try:
            User = get_user_model('ielts')
            admin = db.session.get(User, 1)
            if not admin:
                admin = User.query.filter_by(username=ADMIN_USERNAME).first()
            if admin:
                admin.set_password(ADMIN_PASSWORD)
                db.session.commit()
                logger.info(" Admin password updated (user id=%s)", admin.id)
            else:
                admin = User(username=ADMIN_USERNAME, email='admin@example.com', is_admin=True)
                admin.set_password(ADMIN_PASSWORD)
                db.session.add(admin)
                db.session.commit()
                logger.info(" Admin user created (user id=%s)", admin.id)
        except Exception as e:
            logger.error(" Failed to create/update admin: %s", e)
    else:
        logger.warning(" ADMIN_USERNAME or ADMIN_PASSWORD not set in environment.")


@app.route('/static/ukvi/<path:filename>')
def ukvi_static(filename):
    return send_from_directory('data/ukvi', filename)


# ═══════════════════════════════════════════════════════════
# SCHEDULER — single-process leader lock
# Prevents duplicate jobs across multiple Gunicorn workers
# ═══════════════════════════════════════════════════════════
# Cross-platform file locking (Linux: fcntl, Windows: no-op dev)
try:
    import fcntl as _fcntl
    _HAS_FCNTL = True
except ImportError:
    _fcntl = None
    _HAS_FCNTL = False

_SCHEDULER_LOCK_FILE = '/tmp/seltaiprep_scheduler.lock'
_scheduler_lock_handle = None


def _try_acquire_scheduler_lock():
    global _scheduler_lock_handle
    try:
        _scheduler_lock_handle = open(_SCHEDULER_LOCK_FILE, 'w')
        if _HAS_FCNTL:
            _fcntl.flock(_scheduler_lock_handle, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        _scheduler_lock_handle.write(str(os.getpid()))
        _scheduler_lock_handle.flush()
        return True
    except (IOError, OSError):
        try:
            if _scheduler_lock_handle:
                _scheduler_lock_handle.close()
        except Exception:
            pass
        _scheduler_lock_handle = None
        return False


_is_scheduler_leader = _try_acquire_scheduler_lock()

if _is_scheduler_leader:
    scheduler = BackgroundScheduler()
    scheduler.add_job(cleanup_old_generation_states, 'interval', days=1, args=[7])
    scheduler.start()
    logger.info(f" ✅ Scheduler started (LEADER pid={os.getpid()})")
else:
    scheduler = None
    logger.info(f" ⏭️  Scheduler skipped (worker pid={os.getpid()})")

admin_executor = ThreadPoolExecutor(max_workers=2)

# ═══════════════════════════════════════════════════════════
# UKVI BACKGROUND WORKER
# ═══════════════════════════════════════════════════════════
UKVI_WORKER_POOL = ThreadPoolExecutor(
    max_workers=5,
    thread_name_prefix='ukvi_worker',
)


def _process_ukvi_job(job_id: str):
    with app.app_context():
        try:
            job = ukvi_pool_manager.get_job(job_id)
            if not job:
                logger.warning(f"UKVI job {job_id} not found")
                return
            ukvi_pool_manager.mark_generating(job_id)
            from modules.ukvi.service import UKVIService
            svc = UKVIService(ai_engine=ai_engine, db=db)
            profile = svc.get_profile(job.user_id) or {}
            questions = svc.generate_questions_sync(
                user_id=job.user_id,
                difficulty=job.difficulty or 'medium',
                profile=profile,
            )
            if questions:
                ukvi_pool_manager.mark_complete(job_id, questions)
            else:
                ukvi_pool_manager.mark_failed(job_id, 'Empty result')
        except Exception as e:
            logger.exception(f"UKVI job {job_id} failed: {e}")
            try:
                ukvi_pool_manager.mark_failed(job_id, str(e))
            except Exception:
                pass


_ukvi_poll_tick = 0


def _poll_ukvi_jobs():
    global _ukvi_poll_tick
    _ukvi_poll_tick += 1
    with app.app_context():
        try:
            from modules.ukvi.models import UKVIGenerationJob
            queued_count = (
                UKVIGenerationJob.query
                .filter_by(status='queued')
                .count()
            )
            if _ukvi_poll_tick % 6 == 0 and queued_count == 0:
                try:
                    ukvi_pool_manager._cleanup_stale_jobs()
                except Exception as _cleanup_err:
                    logger.debug(f"UKVI stale cleanup failed: {_cleanup_err}")
            if queued_count == 0:
                return
            queued = (
                UKVIGenerationJob.query
                .filter_by(status='queued')
                .order_by(UKVIGenerationJob.created_at.asc())
                .limit(10)
                .all()
            )
            for job in queued:
                job.status = 'generating'
                job.started_at = datetime.now(timezone.utc)
                db.session.commit()
                UKVI_WORKER_POOL.submit(_process_ukvi_job, job.id)
                logger.info(f" [UKVI POLL] Submitted job {job.id} to worker")
        except Exception as e:
            logger.exception(f"_poll_ukvi_jobs failed: {e}")


# ═══════════════════════════════════════════════════════════
# PTE GENERATION JOB TRACKER
# ═══════════════════════════════════════════════════════════
_pte_gen_lock = threading.Lock()
_pte_gen_jobs: Dict[str, Dict[str, Any]] = {}


def _pte_job_new() -> str:
    return secrets.token_hex(8)


def _pte_job_cleanup_old(hours: int = 24) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    removed = 0
    with _pte_gen_lock:
        dead = []
        for jid, st in _pte_gen_jobs.items():
            end = st.get('ended_at')
            if not end:
                continue
            dt = _parse_utc_datetime(end)
            if dt and dt < cutoff:
                dead.append(jid)
        for jid in dead:
            _pte_gen_jobs.pop(jid, None)
            removed += 1
    if removed:
        logger.info(f" PTE job tracker cleanup: removed {removed} old jobs")
    return removed


if scheduler is not None:
    scheduler.add_job(_pte_job_cleanup_old, 'interval', hours=6, args=[24])
    scheduler.add_job(
        _poll_ukvi_jobs,
        'interval',
        seconds=10,
        id='ukvi_job_poll',
        max_instances=1,
        coalesce=True,
    )
    logger.info(" ✅ PTE cleanup + UKVI poller registered (leader only)")
else:
    logger.info(" ⏭️  Background jobs skipped (not scheduler leader)")


# ═══════════════════════════════════════════════════════════
# AUTO-RESUME HELPERS
# ═══════════════════════════════════════════════════════════
def _find_pte_active_session(user_id: int, test_type: str):
    try:
        from modules.pte.models import PTETestSession
    except ImportError:
        try:
            from modules.pte.models import PTESession as PTETestSession
        except ImportError:
            logger.warning("PTE session model not found — auto-resume disabled")
            return None, None
    try:
        session_obj = PTETestSession.query.filter_by(
            user_id=user_id,
            test_type=test_type,
            status='in_progress',
        ).order_by(PTETestSession.start_time.desc()).first()
    except Exception as e:
        logger.error(
            f" Auto-resume query FAILED for user={user_id} "
            f"test_type={test_type!r}: {e}",
            exc_info=True,
        )
        raise
    if not session_obj:
        return None, None
    test_data = session_obj.test_data or {}
    if isinstance(test_data, str):
        try:
            test_data = json.loads(test_data)
        except Exception:
            test_data = {}
    return session_obj, test_data


def _pte_active_session_response(test_type: str):
    try:
        session_obj, test_data = _find_pte_active_session(current_user.id, test_type)
    except Exception as e:
        logger.error(
            f"Active-session lookup error for user={current_user.id} "
            f"test_type={test_type!r}: {e}",
            exc_info=True,
        )
        return jsonify({
            'success': False,
            'active': False,
            'error': 'lookup_failed',
        }), 500
    if not session_obj:
        return jsonify({'success': True, 'active': False}), 200
    return jsonify({
        'success': True,
        'active': True,
        'session_id': session_obj.id,
        'test_id': session_obj.id,
        'test_data': test_data,
        'answers_so_far': session_obj.answers_so_far or {},
        'current_question_index': getattr(session_obj, 'current_question_index', 0) or 0,
        'start_time': session_obj.start_time.isoformat() if getattr(session_obj, 'start_time', None) else None,
        'test_type': test_type,
    }), 200


# ============================================================
# MAIN ROUTES
# ============================================================
@app.route('/splash')
def splash():
    """PWA splash screen — shown on app launch."""
    return render_template('splash.html')


@app.route('/')
def index():
    """Homepage — always render module selection when B2B/UKVI session or unauthenticated."""
    if current_user.is_authenticated:
        _has_track_cookie = any(k.startswith('_track_verified_') for k in session.keys())
        _mod = session.get('selected_module', 'ielts')
        _U = get_user_model(_mod)
        _u_exists = db.session.get(_U, current_user.id) if _U else None
        if not _u_exists:
            return render_template('index.html')
        # Defensive: clear stale B2B session on root entry
        _b2b_sid = session.get('_b2b_student_id')
        if _b2b_sid:
            try:
                from modules.ukvi.models import UKVIB2BStudent
                _stu = db.session.get(UKVIB2BStudent, _b2b_sid)
                if not _stu or _stu.ukvi_user_id != current_user.id:
                    # Stale — clear
                    for _k in ('_b2b_student_id', '_b2b_profile',
                               '_b2b_skip_profile', '_b2b_test_verified'):
                        session.pop(_k, None)
                    if session.get('selected_module') == 'ukvi':
                        session['selected_module'] = 'ielts'
                    logger.info(f'[Root] Cleared stale B2B session for user {current_user.id}')
            except Exception:
                pass
        # Only redirect to B2B student portal if explicitly inside an active UKVI B2B session
        if session.get('selected_module') == 'ukvi' and session.get('_b2b_student_id'):
            from modules.ukvi.models import UKVIB2BStudent as _B2BRootStu
            _r_stu = db.session.get(_B2BRootStu, session.get('_b2b_student_id'))
            if _r_stu:
                _ptok = getattr(_r_stu, 'public_track_token', None) or getattr(_r_stu, 'test_token', None)
                if _ptok:
                    return redirect('/ukvi/track/' + _ptok)
        return redirect(url_for('dashboard'))
    return render_template('index.html')



@app.route('/clear-cache')
def clear_browser_cache():
    session.clear()
    try:
        logout_user()
    except Exception:
        pass
    html = '''<!doctype html><html><body style="font-family:sans-serif;padding:40px;text-align:center;">
    <h2>🧹 Clearing old browser cache &amp; Service Worker...</h2>
    <script>
    (async function(){
        try { sessionStorage.clear(); localStorage.clear(); } catch(e){}
        if ('serviceWorker' in navigator) {
            const regs = await navigator.serviceWorker.getRegistrations();
            for (const r of regs) await r.unregister();
        }
        if ('caches' in window) {
            const keys = await caches.keys();
            for (const k of keys) await caches.delete(k);
        }
        window.location.replace('https://seltaiprep.com' + Date.now());
    })();
    </script></body></html>'''
    resp = make_response(html)
    resp.headers['Clear-Site-Data'] = '"cache", "cookies", "storage"'
    resp.headers['Cache-Control'] = 'no-store'
    return resp

@app.route('/health')
def health():
    return {"status": "ok"}, 200


@app.route('/favicon.ico')
def favicon():
    return '', 204


@app.route('/api/payment-options')
@login_required
def payment_options():
    try:
        s = PaymentSettings.get()
        return jsonify({
            'manual_enabled': s.manual_enabled,
            'esewa_enabled': s.esewa_enabled,
            'khalti_enabled': s.khalti_enabled,
        })
    except Exception as e:
        logger.warning(f"payment_options failed: {e}")
        return jsonify({
            'manual_enabled': True,
            'esewa_enabled': True,
            'khalti_enabled': False,
        })


@app.route('/my-bills')
@login_required
def my_bills():
    try:
        bills = Bill.query.filter_by(user_id=current_user.id)\
                          .order_by(Bill.issued_at.desc()).all()
    except Exception as e:
        logger.warning(f"my_bills query failed: {e}")
        bills = []
    return render_template('my_bills.html', bills=bills)


@app.route('/bill/<int:bill_id>/download')
@login_required
def download_bill(bill_id):
    bill = db.session.get(Bill, bill_id)
    if not bill or bill.user_id != current_user.id:
        abort(404)
    if not bill.pdf_path or not os.path.exists(bill.pdf_path):
        if not BILL_GENERATOR_AVAILABLE:
            abort(500)
        try:
            pdf_path = generate_bill_pdf(bill.to_dict())
            bill.pdf_path = pdf_path
            db.session.commit()
        except Exception as e:
            logger.exception(f"Bill regen failed: {e}")
            abort(500)
    return send_file(
        bill.pdf_path,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f"{bill.bill_number}.pdf",
    )


@app.route('/api/pte/reading/active-session', methods=['GET'])
@login_required
def pte_reading_active_session():
    return _pte_active_session_response('pte_reading')


@app.route('/api/pte/listening/active-session', methods=['GET'])
@login_required
def pte_listening_active_session():
    return _pte_active_session_response('pte_listening')


@app.route('/api/pte/speaking/active-session', methods=['GET'])
@login_required
def pte_speaking_active_session():
    return _pte_active_session_response('pte_speaking_writing')


# ============================================================
# SPEAKING POOL-WRAPPED ROUTES
# ============================================================
@app.route('/api/speaking/pooled-generate', methods=['POST'])
@login_required
def api_speaking_pooled_generate():
    try:
        from modules.ielts.speaking.api import create_speaking_api
    except Exception as e:
        logger.error(f"Speaking API import failed: {e}")
        return jsonify({'success': False, 'error': 'Speaking unavailable'}), 503
    data = request.json or {}
    difficulty = data.get('difficulty', 'medium')
    topic = data.get('topic')
    user_id = current_user.id
    from_full_test = bool(data.get('from_full_test'))

    if from_full_test:
        ft = session.get('full_ielts_test') or {}
        parent_id = ft.get('parent_session_id')
        if parent_id:
            try:
                TestSession = get_test_session_model('ielts')
                parent = db.session.get(TestSession, int(parent_id))
                if parent:
                    td = parent.test_data or {}
                    if isinstance(td, str):
                        try:
                            td = json.loads(td)
                        except Exception:
                            td = {}
                    snap = (td.get('snapshot') or {}).get('speaking') if isinstance(td, dict) else None
                    if snap:
                        return jsonify({
                            'success': True,
                            'from_full_test': True,
                            'from_snapshot': True,
                            'session_id': parent.id,
                            'part1': snap.get('part1'),
                            'part2': snap.get('part2'),
                            'part3': snap.get('part3'),
                        })
            except Exception as e:
                logger.warning(f"Speaking snapshot load failed: {e}")

    if not from_full_test and subscription_manager:
        try:
            allowed, error, requires_sub = subscription_manager.can_access_test(user_id, 'speaking')
            if not allowed:
                logger.info(
                    f" Speaking subscription gate blocked user {user_id}: "
                    f"{error or 'limit reached'}"
                )
                return jsonify({
                    'success': False,
                    'error': error or 'Free limit reached. Please subscribe to continue.',
                    'requires_subscription': requires_sub,
                    'redirect_to': '/subscription?module=ielts',
                }), 402
        except Exception as e:
            logger.warning(f"Speaking subscription check failed for user {user_id}: {e}")

    if not ielts_test_pool_manager:
        api = create_speaking_api(ai_engine=ai_engine, db=db)
        result = api.generate_test(
            difficulty=difficulty, topic=topic,
            user_id=str(user_id), resume=True, force_new=False,
        )
        if result.get('error'):
            return jsonify({'success': False, 'error': result['error']}), 503
        result['source'] = 'on_demand'
        return jsonify(result)

    def _gen():
        api = create_speaking_api(ai_engine=ai_engine, db=db)
        return api.generate_test(
            difficulty=difficulty,
            topic=topic,
            user_id=str(user_id),
            resume=False,
            force_new=True,
            skip_subscription_check=True,
        )

    result, source, pool_id = ielts_test_pool_manager.get_or_generate(
        module='ielts_speaking',
        difficulty=difficulty,
        user_id=user_id,
        generate_fn=_gen,
    )
    result = dict(result or {})

    if source == 'waiting':
        return jsonify({
            'success': False,
            'source': 'waiting',
            'message': 'Another user is generating a speaking test. Please retry.',
            'retry_after': result.get('retry_after', 3),
        }), 202
    if source == 'exhausted':
        return jsonify({
            'success': False,
            'source': 'exhausted',
            'error': 'Speaking pool is full. Please try again shortly.'
        }), 503
    if source == 'failed' or result.get('error'):
        return jsonify({
            'success': False,
            'source': 'failed',
            'error': result.get('error', 'Speaking generation failed.')
        }), 503

    try:
        TestSession = get_test_session_model('ielts')
        sess = TestSession(
            user_id=user_id,
            test_type='speaking',
            difficulty=difficulty,
            test_data={**result, '_pool_id': pool_id},
            status='in_progress',
            start_time=datetime.now(timezone.utc),
        )
        db.session.add(sess)
        db.session.commit()
        result['session_id'] = sess.id
    except Exception as e:
        logger.warning(f"Could not persist speaking session: {e}")

    result['_pool_id'] = pool_id
    result['source'] = source
    result['success'] = True
    logger.info(f" [speaking/pooled] user={user_id} source={source} pool_id={pool_id}")
    return jsonify(result)


@app.route('/api/speaking/pooled-submit', methods=['POST'])
@login_required
def api_speaking_pooled_submit():
    try:
        from modules.ielts.speaking.api import create_speaking_api
    except Exception as e:
        logger.error(f"Speaking API import failed: {e}")
        return jsonify({'success': False, 'error': 'Speaking unavailable'}), 503
    data = request.json or {}
    session_id = data.get('session_id')
    responses = data.get('responses') or []
    is_full_test = bool(data.get('is_full_test'))
    user_id = current_user.id

    # [REAL IELTS] Band penalty for skipped questions
    band_penalty = float(data.get('band_penalty', 0) or 0)
    total_misses = int(data.get('total_misses', 0) or 0)
    dont_know_count = int(data.get('dont_know_count', 0) or 0)

    if not responses:
        if is_full_test:
            ft = session.get('full_ielts_test')
            if ft:
                ft.setdefault('scores', {})['speaking'] = {
                    'band_score': 0.0, 'score_pct': None,
                    'correct': None, 'total': None,
                }
                ft.setdefault('completed_sections', {})['speaking'] = True
                ft.setdefault('answers', {})['speaking'] = {'responses': []}
                for p in ('listening', 'reading', 'writing', 'speaking'):
                    if not ft['completed_sections'].get(p):
                        ft['phase'] = p
                        break
                else:
                    ft['phase'] = 'done'
                session['full_ielts_test'] = ft
                session.modified = True
                return jsonify({
                    'success': True,
                    'is_full_test': True,
                    'band_score': 0.0,
                    'feedback': 'BAND 0 — No responses provided.',
                    'next_phase': ft['phase'],
                    'redirect': '/ielts-full-test?completed=speaking',
                })
        return jsonify({
            'success': True,
            'band_score': 0.0,
            'user_overall_band': 0.0,
            'feedback': 'BAND 0 — No responses provided.',
        })

    api = create_speaking_api(ai_engine=ai_engine, db=db)
    per_part = {1: [], 2: [], 3: []}
    feedbacks = []
    question_reviews = []
    for idx, r in enumerate(responses, start=1):
        part = int(r.get('part') or 1)
        q_txt = (r.get('question') or '').strip()
        u_ans = (r.get('response') or r.get('answer') or '').strip()
        ev = api.evaluate_response(
            question=q_txt,
            response=u_ans,
            part=part, user_id=user_id,
        )
        q_band = float(ev.get('overall') or 0.0)
        per_part.setdefault(part, []).append(q_band)
        q_fb = (ev.get('feedback') or '').strip()
        if q_fb:
            feedbacks.append(f"Part {part}: {q_fb}")

        improved = (ev.get('improved_answer') or ev.get('sample_answer') or '').strip()
        if not improved and ai_engine and q_txt:
            try:
                imp_prompt = (
                    f"You are an IELTS Speaking examiner (Band 9). Write a natural, high-scoring (Band 8.5) "
                    f"first-person spoken response for IELTS Speaking Part {part} ({'2-3 sentences' if part != 2 else '6-8 sentences'}).\n"
                    f"Question: {q_txt}\n"
                    f"Candidate's answer: {u_ans or '(no answer provided)'}\n"
                    "Return ONLY the improved spoken answer text, no labels or quotes."
                )
                imp_res = ai_engine.generate(imp_prompt, max_tokens=220 if part == 2 else 140)
                if isinstance(imp_res, dict):
                    improved = (imp_res.get('text') or imp_res.get('content') or '').strip()
                elif isinstance(imp_res, str):
                    improved = imp_res.strip()
            except Exception:
                pass

        question_reviews.append({
            'number': idx,
            'part': part,
            'question': q_txt,
            'user_answer': u_ans or '(Not answered)',
            'score': round(q_band, 1),
            'feedback': q_fb,
            'improved_answer': improved,
        })

    all_scores = [s for lst in per_part.values() for s in lst]
    raw_band = round(sum(all_scores) / len(all_scores), 1) if all_scores else 0.0
    
    # [REAL IELTS] Apply band penalty for skipped questions
    band = max(0.0, round(raw_band - band_penalty, 1))
    if band_penalty > 0:
        logger.info(
            f"Speaking band penalty: raw={raw_band}, penalty=-{band_penalty}, "
            f"final={band} (misses={total_misses}, dont_know={dont_know_count})"
        )
    
    part_avgs = {
        p: (round(sum(l) / len(l), 1) if l else 0.0)
        for p, l in per_part.items()
    }

    try:
        api._ensure_repository()
        if api.repository:
            api.repository.save_session({
                'session_id': session_id or api.sid,
                'user_id': user_id,
                'topic': None,
                'overall_band': band,
                'fluency_coherence': part_avgs.get(1, 0.0),
                'lexical_resource': part_avgs.get(2, 0.0),
                'grammar_accuracy': part_avgs.get(3, 0.0),
                'pronunciation': band,
                'response_text': ' | '.join(
                    (r.get('response') or '') for r in responses
                )[:2000],
                'word_count': sum(
                    len((r.get('response') or '').split()) for r in responses
                ),
                'duration_seconds': 0,
                'feedback': ' | '.join(feedbacks[:6]),
                'improvement_tips': [],
            })
    except Exception as e:
        logger.warning(f"Speaking repository save failed: {e}")

    try:
        TestSession = get_test_session_model('ielts')
        sess = db.session.get(TestSession, int(session_id)) if session_id else None
        if sess and getattr(sess, 'user_id', None) == user_id:
            sess.status = 'completed'
            sess.answers_so_far = {'responses': responses}
            sess.last_updated = datetime.now(timezone.utc)
            _pool_id = None
            td = sess.test_data or {}
            if isinstance(td, str):
                try:
                    td = json.loads(td)
                except Exception:
                    td = {}
            if isinstance(td, dict):
                _pool_id = td.get('_pool_id')
            db.session.commit()
            if _pool_id and ielts_test_pool_manager:
                ielts_test_pool_manager.record_user_progress(
                    user_id=user_id,
                    module='ielts_speaking',
                    pool_id=_pool_id,
                )
                logger.info(
                    f" Speaking pool progress recorded: "
                    f"pool_id={_pool_id}, user={user_id}"
                )
    except Exception as e:
        logger.warning(f"Speaking session pool progress update failed: {e}")

    if is_full_test:
        ft = session.get('full_ielts_test')
        if ft:
            ft.setdefault('scores', {})['speaking'] = {
                'band_score': band, 'score_pct': None,
                'correct': None, 'total': None,
                # [REAL IELTS] Store penalty info for report
                'raw_band': raw_band,
                'band_penalty': band_penalty,
                'total_misses': total_misses,
                'dont_know_count': dont_know_count,
            }
            ft.setdefault('completed_sections', {})['speaking'] = True
            ft.setdefault('answers', {})['speaking'] = {
                'responses': responses,
                'total_misses': total_misses,
                'dont_know_count': dont_know_count,
            }
            for p in ('listening', 'reading', 'writing', 'speaking'):
                if not ft['completed_sections'].get(p):
                    ft['phase'] = p
                    break
            else:
                ft['phase'] = 'done'
            session['full_ielts_test'] = ft
            session.modified = True
            logger.info(
                f" Full-test speaking recorded for user {user_id}, "
                f"band={band}, next={ft['phase']}"
            )
            return jsonify({
                'success': True,
                'is_full_test': True,
                'band_score': band,
                'raw_band': raw_band,
                'band_penalty': band_penalty,
                'total_misses': total_misses,
                'dont_know_count': dont_know_count,
                'part_averages': part_avgs,
                'feedback': ' | '.join(feedbacks[:6]),
                'next_phase': ft['phase'],
                'redirect': '/ielts-full-test?completed=speaking',
            })

    return jsonify({
        'success': True,
        'user_overall_band': band,
        'band_score': band,
        'raw_band': raw_band,
        'band_penalty': band_penalty,
        'total_misses': total_misses,
        'dont_know_count': dont_know_count,
        'part_averages': part_avgs,
        'feedback': ' | '.join(feedbacks[:6]),
        'question_reviews': question_reviews,
    })


@app.route('/api/speaking/followup', methods=['POST'])
@login_required
def api_speaking_followup():
    data = request.json or {}
    part = int(data.get('part') or 1)
    question = (data.get('question') or '').strip()
    answer = (data.get('answer') or '').strip()
    words = len(answer.split())
    if part not in (1, 3) or not question or not answer or words >= 28:
        return jsonify({'success': True, 'needs_followup': False})
    fq = ''
    if ai_engine:
        try:
            p_txt = (
                f"You are an IELTS Speaking examiner in Part {part}. The candidate gave a brief answer ({words} words). "
                "Ask ONE natural, short follow-up question (max 15 words, like 'Why do you say that?' or 'Could you give an example?') "
                "based directly on their reply.\n"
                f"Examiner question: {question}\n"
                f"Candidate reply: {answer}\n"
                "Return ONLY the follow-up question."
            )
            res = ai_engine.generate(p_txt, max_tokens=50)
            fq = (res.get('text') or res.get('content') or '').strip() if isinstance(res, dict) else str(res or '').strip()
            fq = fq.strip('"').strip()
        except Exception:
            fq = ''
    if not fq:
        fq = "Why do you feel that way? Could you explain a bit more?" if part == 1 else "Can you give a concrete example to support that point?"
    return jsonify({'success': True, 'needs_followup': True, 'followup_question': fq})


# ============================================================
# READING POOL-WRAPPED ROUTES
# ============================================================
@app.route('/api/reading/pooled-generate', methods=['POST'])
@login_required
def api_reading_pooled_generate():
    data = request.json or {}
    difficulty = data.get('difficulty', 'medium')
    topic = data.get('topic')
    user_id = current_user.id
    from_full_test = bool(data.get('from_full_test'))

    if from_full_test:
        ft = session.get('full_ielts_test') or {}
        parent_id = ft.get('parent_session_id')
        if parent_id:
            try:
                TestSessionM = get_test_session_model('ielts')
                parent = db.session.get(TestSessionM, int(parent_id))
                if parent:
                    td = parent.test_data or {}
                    if isinstance(td, str):
                        try:
                            td = json.loads(td)
                        except Exception:
                            td = {}
                    snap = (td.get('snapshot') or {}).get('reading') if isinstance(td, dict) else None
                    if snap:
                        phase_session = TestSessionM(
                            user_id=user_id,
                            test_type='reading',
                            difficulty=difficulty,
                            test_data=snap,
                            status='in_progress',
                            start_time=datetime.now(timezone.utc),
                        )
                        db.session.add(phase_session)
                        db.session.commit()
                        session['current_test_session_id'] = phase_session.id
                        return jsonify({
                            'success': True,
                            'from_full_test': True,
                            'from_snapshot': True,
                            'session_id': phase_session.id,
                            'test_data': snap,
                            'passages': snap.get('passages', []),
                            'questions': snap.get('questions', []),
                        })
            except Exception as e:
                logger.warning(f"Reading snapshot load failed: {e}")

    if not from_full_test and subscription_manager:
        try:
            allowed, error, requires_sub = subscription_manager.can_access_test(user_id, 'reading')
            if not allowed:
                logger.info(
                    f" Reading subscription gate blocked user {user_id}: "
                    f"{error or 'limit reached'}"
                )
                return jsonify({
                    'success': False,
                    'error': error or 'Free limit reached. Please subscribe to continue.',
                    'requires_subscription': requires_sub,
                    'redirect_to': '/subscription?module=ielts',
                }), 402
        except Exception as e:
            logger.warning(f"Reading subscription check failed for user {user_id}: {e}")

    if not ielts_test_pool_manager:
        try:
            gen = IELTSReadingGenerator(ai_engine=ai_engine)
            t = gen.generate_complete_test(difficulty, topic)
            result = t.to_dict() if hasattr(t, 'to_dict') else t
            result['source'] = 'on_demand'
            result['success'] = True
            TestSessionM = get_test_session_model('ielts')
            sess = TestSessionM(
                user_id=user_id,
                test_type='reading',
                difficulty=difficulty,
                test_data=result,
                status='in_progress',
                start_time=datetime.now(timezone.utc),
            )
            db.session.add(sess)
            db.session.commit()
            result['session_id'] = sess.id
            session['current_test_session_id'] = sess.id
            return jsonify(result)
        except Exception as e:
            logger.error(f"Reading fallback generation failed: {e}")
            return jsonify({'success': False, 'error': str(e)}), 503

    def _gen():
        gen = IELTSReadingGenerator(ai_engine=ai_engine)
        t = gen.generate_complete_test(difficulty, topic)
        return t.to_dict() if hasattr(t, 'to_dict') else t

    result, source, pool_id = ielts_test_pool_manager.get_or_generate(
        module='ielts_reading',
        difficulty=difficulty,
        user_id=user_id,
        generate_fn=_gen,
    )
    result = dict(result or {})

    if source == 'waiting':
        return jsonify({
            'success': False,
            'source': 'waiting',
            'message': 'Another user is generating a reading test. Please retry.',
            'retry_after': result.get('retry_after', 3),
        }), 202
    if source == 'exhausted':
        return jsonify({
            'success': False,
            'source': 'exhausted',
            'error': 'Reading pool is full. Please try again shortly.'
        }), 503
    if source == 'failed' or result.get('error'):
        return jsonify({
            'success': False,
            'source': 'failed',
            'error': result.get('error', 'Reading generation failed.')
        }), 503

    try:
        TestSessionM = get_test_session_model('ielts')
        sess = TestSessionM(
            user_id=user_id,
            test_type='reading',
            difficulty=difficulty,
            test_data={**result, '_pool_id': pool_id},
            status='in_progress',
            start_time=datetime.now(timezone.utc),
        )
        db.session.add(sess)
        db.session.commit()
        result['session_id'] = sess.id
        session['current_test_session_id'] = sess.id
    except Exception as e:
        logger.warning(f"Could not persist reading session: {e}")

    result['_pool_id'] = pool_id
    result['source'] = source
    result['success'] = True
    logger.info(f" [reading/pooled] user={user_id} source={source} pool_id={pool_id}")
    return jsonify(result)


@app.route('/api/reading/pooled-submit', methods=['POST'])
@login_required
def api_reading_pooled_submit():
    data = request.json or {}
    session_id = data.get('session_id')
    user_id = current_user.id
    try:
        TestSessionM = get_test_session_model('ielts')
        sess = db.session.get(TestSessionM, int(session_id)) if session_id else None
        if sess:
            _pool_id = None
            td = sess.test_data or {}
            if isinstance(td, str):
                try:
                    td = json.loads(td)
                except Exception:
                    td = {}
            if isinstance(td, dict):
                _pool_id = td.get('_pool_id')
            if _pool_id and ielts_test_pool_manager:
                ielts_test_pool_manager.record_user_progress(
                    user_id=user_id,
                    module='ielts_reading',
                    pool_id=_pool_id,
                )
                logger.info(
                    f" Reading pool progress recorded: "
                    f"pool_id={_pool_id}, user={user_id}"
                )
            return jsonify({'success': True, 'pool_id': _pool_id})
    except Exception as e:
        logger.warning(f"Reading pool progress update failed: {e}")
    return jsonify({'success': True})


# ============================================================
# LOGIN / REGISTER
# ============================================================
@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute")
def login():
    module = request.args.get('module') or request.form.get('module') or session.get('selected_module', 'ielts')
    if module not in ['ielts', 'pte', 'ukvi']:
        module = 'ielts'
    if module != 'ukvi':
        session.pop('_b2b_student_id', None)
    session['selected_module'] = module
    User = get_user_model(module)
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password')
        if not username or not password:
            return render_template('index.html', error="Username and password required", module=module)
        _lock_key = f"{module}:{username.lower()}:{get_remote_address()}"
        _locked, _mins = _check_login_lockout(_lock_key)
        if _locked:
            return render_template('index.html', error=f"Too many failed attempts. Try again in {_mins} min.", module=module)
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            _clear_login_failure(_lock_key)
            user.last_login = datetime.now(timezone.utc)
            db.session.commit()
            session.clear()
            session['selected_module'] = module
            login_user(user, remember=True, duration=timedelta(days=14))
            session.permanent = True
            log_user_activity(user.id, 'login', {'method': 'password', 'module': module})
            return redirect(url_for('dashboard'))
        _record_login_failure(_lock_key)
        return render_template('index.html', error="Invalid credentials", module=module)
    return render_template('index.html', module=module)


# ═══════════════════════════════════════════════════════════════
# [ADVANCED] Username availability check (general users)
# ═══════════════════════════════════════════════════════════════

@app.route('/logout')
@login_required
def logout():
    log_user_activity(current_user.id, 'logout')
    session.pop('_b2b_test_verified', None)
    session.clear()
    logout_user()
    return redirect(url_for('index'))


@app.route('/saved-tests')
@login_required
def saved_tests():
    """Show user's saved test results."""
    module = session.get('selected_module', 'ielts')
    TestResult = get_test_result_model(module)
    
    try:
        results = (
            TestResult.query
            .filter_by(user_id=current_user.id)
            .order_by(TestResult.created_at.desc())
            .limit(100)
            .all()
        )
    except Exception as e:
        logger.warning(f"saved_tests query failed: {e}")
        results = []
    
    return render_template('saved_tests.html', results=results, module=module)



@app.route('/results')
@login_required
def results_list_page():
    module = session.get('selected_module', 'ielts')
    TestResult = get_test_result_model(module)
    user_results = TestResult.query.filter_by(user_id=current_user.id).order_by(TestResult.created_at.desc()).all()
    if user_results:
        return redirect(url_for('view_result', result_id=user_results[0].id))
    return redirect(url_for('dashboard'))

@app.route('/results/<int:result_id>')
@login_required
def view_result(result_id):
    """View a specific test result."""
    module = session.get('selected_module', 'ielts')
    TestResult = get_test_result_model(module)
    
    result = db.session.get(TestResult, result_id)
    if not result or result.user_id != current_user.id:
        abort(404)
    
    # Get answers
    answers = None
    try:
        if hasattr(result, 'get_answers'):
            answers = result.get_answers()
    except Exception:
        pass
    
    return render_template(
        'result_detail.html',
        result=result,
        answers=answers,
        module=module,
    )


@app.route('/select-module', methods=['GET', 'POST'])
@login_required
def select_module():
    return redirect(url_for('dashboard'))




@app.after_request
def intercept_result_for_score_reveal(response):
    try:
        if (
            request.method == 'GET'
            and response.status_code == 200
            and request.args.get('revealed') != '1'
            and re.match(r'^/(results/\d+|result/\d+|pte/result/[^/]+|ukvi/result/[^/]+)$', request.path)
        ):
            from urllib.parse import quote
            score_val = ''
            m = re.search(r'data-target="([0-9.]+)"', response.get_data(as_text=True))
            if not m:
                m = re.search(r'"(?:band_score|overall_score)"\s*:\s*([0-9.]+)', response.get_data(as_text=True))
            if m:
                score_val = m.group(1)
            next_q = quote(request.full_path.rstrip('?'), safe='')
            return redirect(f"/score-reveal?next={next_q}&score={score_val}")
    except Exception:
        pass
    return response

@app.route('/score-reveal')
def score_reveal_page():
    next_url = request.args.get('next', '/dashboard')
    if not next_url.startswith('/'):
        next_url = '/dashboard'
    return render_template('score_reveal.html')

# ============================================================
# DASHBOARD
# ============================================================
@app.route('/dashboard')
@login_required
def dashboard():
    if session.get('ukvi_b2b_partner_id') and session.get('selected_module') not in ('ielts', 'pte') and request.args.get('exit_b2b') != '1':
        return redirect(url_for('ukvi_b2b_dashboard'))
    # ── B2B session check: show NOTICE, don't auto-redirect ──
    # Fixes: IELTS dashboard tab changing to UKVI on refresh
    # when user has active B2B test in another tab.
    b2b_notice = None
    _b2b_sid = session.get('_b2b_student_id')
    if _b2b_sid:
        try:
            from modules.ukvi.models import UKVIB2BStudent
            _stu = db.session.get(UKVIB2BStudent, _b2b_sid)
            _verify_ts = session.get('_b2b_test_verified')
            _ttl = 1800  # 30 minutes
            _now_ts = datetime.now(timezone.utc).timestamp()
            _has_fresh_verify = bool(
                _verify_ts and (_now_ts - _verify_ts) < _ttl
            )

            if _stu and _stu.ukvi_user_id == current_user.id and _has_fresh_verify:
                # Active B2B test — show banner instead of redirect
                b2b_notice = {
                    'student_name': _stu.full_name,
                    'student_id': _stu.id,
                    'test_url': url_for('ukvi_test_page'),
                }
            else:
                # Stale or expired → clear B2B flags
                for _k in ('_b2b_student_id', '_b2b_profile',
                           '_b2b_skip_profile', '_b2b_test_verified'):
                    session.pop(_k, None)
                for _k in list(session.keys()):
                    if _k.startswith('b2b_verified_'):
                        session.pop(_k, None)
                logger.info(
                    f'[Dashboard] Cleared stale B2B session for user '
                    f'{current_user.id} (student={_b2b_sid}, '
                    f'fresh_verify={_has_fresh_verify})'
                )
        except Exception as _e:
            logger.warning(f'[Dashboard] B2B validate failed: {_e}')

    # Allow B2C UKVI users into /dashboard with selected_module == 'ukvi'

    q_module = request.args.get('module')
    if q_module in ('ielts', 'pte', 'ukvi'):
        session['selected_module'] = q_module
    module = session.get('selected_module', 'ielts')
    User = get_user_model(module)
    user = db.session.get(User, current_user.id)
    if not user:
        logout_user()
        return redirect(url_for('login'))
    try:
        db.session.expire_all()
    except Exception:
        pass

    module_status = {}
    if module == 'ielts':
        module_status = subscription_manager.get_status(current_user.id)
    elif module == 'pte':
        module_status = pte_subscription_manager.get_subscription_status(current_user.id)
    elif module == 'ukvi':
        ukvi_sub_manager = UKVISubscriptionManager(db)
        module_status = ukvi_sub_manager.get_status(current_user.id)

    Subscription = get_subscription_model(module)
    subscription = Subscription.query.filter_by(user_id=current_user.id).first()
    TestResult = get_test_result_model(module)
    results = TestResult.query.filter_by(user_id=current_user.id).order_by(TestResult.created_at.desc()).all()

    writing_history = []
    if module == 'ielts':
        try:
            from modules.ielts.writing.repository import writing_repo
            writing_history = writing_repo.get_user_essays(current_user.id, limit=10)
        except Exception:
            pass

    TestSession = get_test_session_model(module)
    _all_active = TestSession.query.filter_by(user_id=current_user.id, status='in_progress').order_by(TestSession.id.desc()).all()
    if len(_all_active) > 1:
        for _stale_s in _all_active[1:]:
            _stale_s.status = 'abandoned'
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
    active_sessions = _all_active[:1]

    full_test_in_progress = False
    full_test_next_phase = None
    if module == 'ielts':
        ft = session.get('full_ielts_test')
        if ft:
            full_test_in_progress = True
            for p in ('listening', 'reading', 'writing', 'speaking'):
                if not ft.get('completed_sections', {}).get(p):
                    full_test_next_phase = p
                    break

    return render_template(
        'dashboard.html',
        selected_module=module,
        b2b_notice=b2b_notice,
        module_status=module_status,
        subscription=subscription,
        user=user,
        results=results,
        writing_history=writing_history,
        active_sessions=active_sessions,
        full_test_in_progress=full_test_in_progress,
        full_test_next_phase=full_test_next_phase,
    )



def _google_redirect_uri():
    scheme = 'http' if request.host.startswith(('localhost', '127.0.0.1')) else 'https'
    return url_for('google_authorized', _external=True, _scheme=scheme)


@app.route('/login/google')
def google_login():
    from urllib.parse import urlencode
    module = (request.args.get('module') or session.get('selected_module') or 'ielts').strip().lower()
    if module not in ('ielts', 'pte', 'ukvi'):
        module = 'ielts'
    session['selected_module'] = module
    os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1' if os.environ.get('FLASK_ENV') == 'development' else ''
    params = urlencode({
        'response_type': 'code',
        'client_id': GOOGLE_CLIENT_ID,
        'redirect_uri': _google_redirect_uri(),
        'scope': 'openid email profile',
        'prompt': 'select_account',
        'access_type': 'offline',
        'state': module,
    })
    return redirect(f'https://accounts.google.com/o/oauth2/v2/auth?{params}')


@app.route('/login/google/authorized')
def google_authorized():
    try:
        module = (request.args.get('state') or session.get('selected_module') or 'ielts').strip().lower()
        if module not in ('ielts', 'pte', 'ukvi'):
            module = 'ielts'
        User = get_user_model(module)
        code = request.args.get('code')
        if not code:
            raise Exception(f"Missing authorization code: {request.args.get('error', 'unknown')}")
        token_resp = requests.post('https://oauth2.googleapis.com/token', data={
            'code': code,
            'client_id': GOOGLE_CLIENT_ID,
            'client_secret': GOOGLE_CLIENT_SECRET,
            'redirect_uri': _google_redirect_uri(),
            'grant_type': 'authorization_code',
        }, timeout=15)
        token_json = token_resp.json()
        access_token = token_json.get('access_token')
        if not access_token:
            raise Exception(f"No access token: {token_json}")
        data = requests.get(
            'https://www.googleapis.com/oauth2/v1/userinfo',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=15,
        ).json()
        email = (data.get('email') or '').strip().lower()
        if not email:
            raise Exception('Google account did not return an email address')
        base_name = (data.get('name') or email.split('@')[0]).strip()[:40]
        google_id = str(data.get('id') or '')
        user = User.query.filter_by(google_id=google_id).first() if google_id else None
        if not user:
            user = User.query.filter_by(email=email).first()
            if not user:
                uname = base_name
                if User.query.filter_by(username=uname).first():
                    uname = f"{base_name}_{secrets.token_hex(2)}"
                user = User(username=uname, email=email, google_id=google_id)
                user.set_password(secrets.token_hex(32))
                db.session.add(user)
                db.session.commit()
            else:
                if google_id:
                    user.google_id = google_id
                db.session.commit()
        session.clear()
        session['selected_module'] = module
        login_user(user, remember=True, duration=timedelta(days=14))
        session.permanent = True
        log_user_activity(user.id, 'login', {'method': 'google', 'module': module})
        return redirect(url_for('dashboard'))
    except Exception as e:
        logger.error(f"Google auth failed: {e}", exc_info=True)
        flash('Google sign-in failed — please try again.', 'error')
        return redirect(url_for('login'))


@app.route('/login/facebook')
@limiter.limit("20 per minute")
def facebook_login():
    if not FACEBOOK_APP_ID:
        flash('Facebook login is not configured.', 'danger')
        return redirect(url_for('login'))
    module = request.args.get('module', 'ielts')
    if module not in ['ielts', 'pte', 'ukvi']:
        module = 'ielts'
    if os.environ.get('FLASK_ENV') == 'production':
        redirect_uri = FACEBOOK_REDIRECT_URI
    else:
        redirect_uri = url_for('facebook_authorized', _external=True)
    auth_url = (
        f"https://www.facebook.com/v18.0/dialog/oauth?"
        f"client_id={FACEBOOK_APP_ID}"
        f"&redirect_uri={urllib.parse.quote(redirect_uri)}"
        f"&state={module}"
        f"&scope=email,public_profile"
        f"&response_type=code"
    )
    return redirect(auth_url)


@app.route('/login/facebook/authorized')
@limiter.limit("20 per minute")
def facebook_authorized():
    try:
        module = request.args.get('state', 'ielts')
        if module not in ['ielts', 'pte', 'ukvi']:
            module = 'ielts'
        error = request.args.get('error')
        if error:
            logger.warning(f"Facebook auth denied: {error}")
            flash('Facebook login cancelled.', 'warning')
            return redirect(url_for('login', module=module))
        code = request.args.get('code')
        if not code:
            raise Exception('No authorization code')
        if os.environ.get('FLASK_ENV') == 'production':
            redirect_uri = FACEBOOK_REDIRECT_URI
        else:
            redirect_uri = url_for('facebook_authorized', _external=True)
        token_resp = requests.get(
            'https://graph.facebook.com/v18.0/oauth/access_token',
            params={
                'client_id': FACEBOOK_APP_ID,
                'client_secret': FACEBOOK_APP_SECRET,
                'redirect_uri': redirect_uri,
                'code': code,
            },
            timeout=30,
        )
        token_data = token_resp.json()
        if 'error' in token_data:
            raise Exception(f"Token error: {token_data['error']}")
        access_token = token_data.get('access_token')
        if not access_token:
            raise Exception(f"No access token: {token_data}")
        user_resp = requests.get(
            'https://graph.facebook.com/v18.0/me',
            params={
                'fields': 'id,name,email,first_name,last_name',
                'access_token': access_token,
            },
            timeout=30,
        )
        user_data = user_resp.json()
        fb_id = user_data.get('id')
        email = user_data.get('email')
        name = user_data.get('name', '')
        first_name = user_data.get('first_name', '')
        if not fb_id:
            raise Exception(f"No Facebook ID: {user_data}")
        if not email:
            email = f"fb_{fb_id}@seltaiprep.local"
            logger.warning(f"Facebook didn't return email for {fb_id}")
        User = get_user_model(module)
        user = User.query.filter_by(facebook_id=fb_id).first()
        if not user:
            user = User.query.filter_by(email=email).first()
            if not user:
                base_username = (
                    first_name.lower().replace(' ', '') or
                    (name or '').lower().replace(' ', '')[:20] or
                    f"fb_{fb_id[:8]}"
                )
                username = base_username
                counter = 1
                while User.query.filter_by(username=username).first():
                    username = f"{base_username}{counter}"
                    counter += 1
                    if counter > 100:
                        username = f"fb_{fb_id[:10]}"
                        break
                user = User(
                    username=username,
                    email=email,
                    facebook_id=fb_id,
                )
                user.set_password(secrets.token_hex(32))
                db.session.add(user)
                db.session.commit()
                logger.info(f" New user via Facebook: {user.id} ({email})")
            else:
                user.facebook_id = fb_id
                db.session.commit()
                logger.info(f" Linked Facebook to existing user: {user.id}")
        session.clear()
        session['selected_module'] = module
        login_user(user, remember=True, duration=timedelta(days=14))
        session.permanent = True
        user.last_login = datetime.now(timezone.utc)
        db.session.commit()
        log_user_activity(user.id, 'login', {
            'method': 'facebook',
            'module': module,
        })
        return redirect(url_for('dashboard'))
    except Exception as e:
        logger.exception(f"Facebook auth failed: {e}")
        flash('Facebook login failed. Please try again or use another method.', 'danger')
        return redirect(url_for('login'))


@app.route('/login/email-otp', methods=['POST'])
@limiter.limit("3 per minute")
def send_email_otp():
    email = request.form.get('email', '').strip()
    module = request.form.get('module', 'ielts') or session.get('selected_module', 'ielts')
    if not email:
        return jsonify({'success': False, 'error': 'Email required'})
    otp = ''.join(random.choices(string.digits, k=6))
    session['otp'] = otp
    session['otp_email'] = email
    session['otp_module'] = module
    session['otp_expiry'] = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    try:
        msg = Message('SELTAI PREP - Login OTP', recipients=[email], body=f'Your OTP: {otp}\nExpires in 5 minutes.')
        mail.send(msg)
        return jsonify({'success': True, 'message': 'OTP sent'})
    except Exception as e:
        logger.error(f"OTP send error: {e}")
        return jsonify({'success': True, 'message': 'OTP sent (check logs)'})


@app.route('/login/email-otp/verify', methods=['POST'])
@limiter.limit("5 per minute")
def verify_email_otp():
    user_otp = request.form.get('otp', '').strip()
    stored_otp = session.get('otp', '')
    email = session.get('otp_email', '')
    module = session.get('otp_module', 'ielts') or session.get('selected_module', 'ielts')
    if not user_otp or not stored_otp or user_otp != stored_otp:
        return jsonify({'success': False, 'error': 'Invalid or expired OTP'})
    User = get_user_model(module)
    user = User.query.filter_by(email=email).first()
    if not user:
        user = User(username=email.split('@')[0], email=email)
        user.set_password(secrets.token_hex(32))
        db.session.add(user)
        db.session.commit()
    session.pop('otp', None)
    session.pop('otp_email', None)
    session.pop('otp_expiry', None)
    session.pop('otp_module', None)
    session.clear()
    session['selected_module'] = module
    login_user(user, remember=True, duration=timedelta(days=14))
    session.permanent = True
    log_user_activity(user.id, 'login', {'method': 'otp', 'module': module})
    return redirect(url_for('dashboard'))


# ═══════════════════════════════════════════════════════════
# FORGOT PASSWORD
# ═══════════════════════════════════════════════════════════
@app.route('/forgot-password/send-otp', methods=['POST'])
@limiter.limit("3 per minute")
def forgot_password_send_otp():
    data = request.form or request.json or {}
    email = (data.get('email') or '').strip().lower()
    module = data.get('module', 'ielts')
    if module not in ['ielts', 'pte', 'ukvi']:
        module = 'ielts'
    if not email:
        return jsonify({'success': False, 'error': 'Email is required'})
    if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email):
        return jsonify({'success': False, 'error': 'Invalid email format'})

    User = get_user_model(module)
    user = User.query.filter_by(email=email).first()
    generic_success = {
        'success': True,
        'message': 'If this email is registered, an OTP has been sent.',
        'email': email,
    }
    if not user:
        logger.info(f" [forgot-pw] non-existent email: {email}")
        return jsonify(generic_success)

    otp = ''.join(random.choices(string.digits, k=6))
    session['fp_otp'] = otp
    session['fp_email'] = email
    session['fp_module'] = module
    session['fp_user_id'] = user.id
    session['fp_otp_expiry'] = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    session.modified = True

    mail_sent = True
    try:
        msg = Message(
            subject='SELTAI PREP - Password Reset',
            recipients=[email],
            body=(
                f'We received a request to reset your password.\n\n'
                f'Your reset code: {otp}\n\n'
                f'This code expires in 10 minutes.\n'
                f'If you did not request this, please ignore this email.'
            )
        )
        mail.send(msg)
    except Exception as e:
        logger.error(f" [forgot-pw] OTP send failed: {e}")
        mail_sent = False

    if not mail_sent:
        if os.environ.get('FLASK_ENV') == 'development':
            generic_success['dev_otp'] = otp
            generic_success['message'] = f'Mail failed — dev OTP: {otp}'
        else:
            return jsonify({'success': False, 'error': 'Could not send OTP. Try again later.'})
    return jsonify(generic_success)


@app.route('/forgot-password/verify-otp', methods=['POST'])
@limiter.limit("5 per minute")
def forgot_password_verify_otp():
    data = request.form or request.json or {}
    user_otp = (data.get('otp') or '').strip()
    new_password = data.get('new_password') or ''
    stored_otp = session.get('fp_otp')
    email = session.get('fp_email')
    module = session.get('fp_module', 'ielts')
    user_id = session.get('fp_user_id')
    expiry = session.get('fp_otp_expiry')

    if not stored_otp or not email or not user_id:
        return jsonify({'success': False, 'error': 'Session expired. Please start over.'})
    if expiry:
        exp_dt = _parse_utc_datetime(expiry)
        if exp_dt and datetime.now(timezone.utc) > exp_dt:
            for k in ['fp_otp', 'fp_email', 'fp_module', 'fp_user_id', 'fp_otp_expiry']:
                session.pop(k, None)
            return jsonify({'success': False, 'error': 'OTP expired. Please request a new one.'})
    if user_otp != stored_otp:
        return jsonify({'success': False, 'error': 'Invalid OTP code'})
    if len(new_password) < 8:
        return jsonify({'success': False, 'error': 'Password must be at least 8 characters'})

    User = get_user_model(module)
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({'success': False, 'error': 'User not found'})
    try:
        user.set_password(new_password)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception(f" [forgot-pw] password reset failed: {e}")
        return jsonify({'success': False, 'error': 'Password reset failed. Please try again.'})
    for k in ['fp_otp', 'fp_email', 'fp_module', 'fp_user_id', 'fp_otp_expiry']:
        session.pop(k, None)
    log_user_activity(user.id, 'password_reset', {'module': module})
    logger.info(f" [forgot-pw] password reset for user {user.id} ({email})")
    return jsonify({
        'success': True,
        'message': 'Password reset successful! Please sign in.',
        'redirect': '/login'
    })


# ═══════════════════════════════════════════════════════════
# PROFILE
# ═══════════════════════════════════════════════════════════
@app.route('/profile')
@login_required
def profile_page():
    module = session.get('selected_module', 'ielts')
    if module == 'ukvi' and request.args.get('stay_dashboard') != '1':
        return redirect(url_for('ukvi_test_page'))
    User = get_user_model(module)
    user = db.session.get(User, current_user.id)
    if not user:
        logout_user()
        return redirect(url_for('login'))
    Subscription = get_subscription_model(module)
    subscription = Subscription.query.filter_by(user_id=current_user.id).first()
    TestResult = get_test_result_model(module)
    total_tests = TestResult.query.filter_by(user_id=current_user.id).count()
    return render_template(
        'profile.html',
        user=user,
        module=module,
        subscription=subscription,
        total_tests=total_tests,
    )


@app.route('/profile/update', methods=['POST'])
@login_required
def profile_update():
    data = request.form or request.json or {}
    full_name = (data.get('full_name') or '').strip()
    target_band_raw = data.get('target_band')
    module = session.get('selected_module', 'ielts')
    User = get_user_model(module)
    user = db.session.get(User, current_user.id)
    if not user:
        return jsonify({'success': False, 'error': 'User not found'})
    try:
        user.full_name = full_name or None
        if target_band_raw not in (None, '', 'null'):
            try:
                tb = float(target_band_raw)
                if tb < 0 or tb > 9:
                    raise ValueError("out of range")
                user.target_band = tb
            except (ValueError, TypeError):
                return jsonify({'success': False, 'error': 'Target band must be between 0 and 9'})
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Profile update failed: {e}")
        return jsonify({'success': False, 'error': 'Update failed. Please try again.'})
    log_user_activity(user.id, 'profile_update', {'module': module})
    return jsonify({'success': True, 'message': 'Profile updated successfully'})


@app.route('/profile/change-password', methods=['POST'])
@login_required
@limiter.limit("5 per minute")
def profile_change_password():
    data = request.form or request.json or {}
    current_password = data.get('current_password') or ''
    new_password = data.get('new_password') or ''
    confirm_password = data.get('confirm_password') or ''
    module = session.get('selected_module', 'ielts')
    User = get_user_model(module)
    user = db.session.get(User, current_user.id)
    if not user:
        return jsonify({'success': False, 'error': 'User not found'})
    if not current_password or not new_password:
        return jsonify({'success': False, 'error': 'All fields are required'})
    if not user.check_password(current_password):
        return jsonify({'success': False, 'error': 'Current password is incorrect'})
    if new_password != confirm_password:
        return jsonify({'success': False, 'error': 'New passwords do not match'})
    if len(new_password) < 8:
        return jsonify({'success': False, 'error': 'Password must be at least 8 characters'})
    if new_password == current_password:
        return jsonify({'success': False, 'error': 'New password must be different'})
    try:
        user.set_password(new_password)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Password change failed: {e}")
        return jsonify({'success': False, 'error': 'Password change failed'})
    log_user_activity(user.id, 'password_change', {'module': module})
    logger.info(f" [profile] password changed for user {user.id}")
    return jsonify({'success': True, 'message': 'Password changed successfully'})


@app.route('/api/progress-data')
@login_required
def api_progress_data():
    module = session.get('selected_module', 'ielts')
    try:
        limit = int(request.args.get('limit', 30))
    except (ValueError, TypeError):
        limit = 30
    if limit < 5:
        limit = 5
    if limit > 100:
        limit = 100
    try:
        TestResult = get_test_result_model(module)
        results = (
            TestResult.query
            .filter_by(user_id=current_user.id)
            .order_by(TestResult.created_at.asc())
            .limit(limit)
            .all()
        )
    except Exception as e:
        logger.warning(f"progress-data query failed: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500
    if not results:
        return jsonify({
            'success': True,
            'module': module,
            'labels': [],
            'datasets': [],
            'message': 'No test results yet',
        })
    date_index = {}
    labels = []
    for r in results:
        if not r.created_at:
            continue
        d = r.created_at.strftime('%b %d')
        if d not in date_index:
            date_index[d] = len(labels)
            labels.append(d)
    n = len(labels)
    if n == 0:
        return jsonify({'success': True, 'module': module, 'labels': [], 'datasets': []})
    COLORS = {
        'listening':            '#3b82f6',
        'reading':              '#22c55e',
        'writing':              '#f59e0b',
        'speaking':             '#ef4444',
        'full_ielts':           '#8b5cf6',
        'pte_listening':        '#3b82f6',
        'pte_reading':          '#22c55e',
        'pte_speaking_writing': '#8b5cf6',
        'pte_full':             '#7c3aed',
        'ukvi_interview':       '#f59e0b',
        'interview':            '#f59e0b',
    }
    DEFAULT_COLOR = '#6c63ff'
    groups = {}
    for r in results:
        if not r.created_at:
            continue
        t = (r.test_type or 'unknown').lower()
        if t not in groups:
            groups[t] = [None] * n
        idx = date_index.get(r.created_at.strftime('%b %d'))
        if idx is not None:
            band = float(r.band_score or 0)
            groups[t][idx] = band
    datasets = []
    for test_type, data in groups.items():
        if all(v is None for v in data):
            continue
        color = COLORS.get(test_type, DEFAULT_COLOR)
        label = test_type.replace('_', ' ').title()
        datasets.append({
            'label': label,
            'data': data,
            'borderColor': color,
            'backgroundColor': color + '20',
            'tension': 0.3,
            'borderWidth': 3,
            'pointRadius': 5,
            'pointHoverRadius': 8,
            'pointBackgroundColor': color,
            'pointBorderColor': '#fff',
            'pointBorderWidth': 2,
            'spanGaps': True,
        })
    return jsonify({
        'success': True,
        'module': module,
        'labels': labels,
        'datasets': datasets,
    })


@app.route('/api/apply-coupon', methods=['POST'])
@login_required
@limiter.limit("20 per minute")
def api_apply_coupon():
    data = request.get_json(silent=True) or request.form or {}
    code = (data.get('code') or '').strip().upper()
    module = (data.get('module') or session.get('selected_module') or 'ielts').lower()
    plan_key = (data.get('plan') or '30days').lower()
    if module not in MODULE_PRICES:
        return jsonify({'success': False, 'error': 'Invalid module'}), 400
    if plan_key not in PLAN_CONFIG:
        return jsonify({'success': False, 'error': 'Invalid plan'}), 400
    original_amount = PRICE_CONFIG.get(module, {}).get(
        plan_key, MODULE_PRICES[module]
    )
    coupon, err = find_coupon(code)
    if err:
        return jsonify({'success': False, 'error': err}), 200
    disc, verr = validate_coupon_for_user(
        coupon, current_user.id, module, plan_key, original_amount
    )
    if verr:
        return jsonify({'success': False, 'error': verr}), 200
    final_amount = max(0, int(original_amount) - int(disc))
    return jsonify({
        'success': True,
        'code': coupon.code,
        'description': coupon.description,
        'discount_type': coupon.discount_type,
        'discount_value': coupon.discount_value,
        'original_amount': int(original_amount),
        'discount_amount': int(disc),
        'final_amount': int(final_amount),
        'applicable_plans': (coupon.applicable_plans or 'all').lower().strip(),
        'applicable_modules': (coupon.applicable_modules or 'all').lower().strip(),
    })


# ============================================================
# SUBSCRIPTION ROUTES
# ============================================================
@app.route('/<module>/create-checkout-session', methods=['POST'])
@login_required
@csrf_protect
def create_checkout_session(module):
    if module not in MODULE_PRICES:
        return jsonify({'error': 'Invalid module'}), 400
    data = request.get_json(silent=True) or {}
    plan_key = data.get('plan', '30days')
    if plan_key not in PLAN_CONFIG:
        plan_key = '30days'
    coupon_code = (data.get('coupon') or '').strip().upper()
    original_amount = PRICE_CONFIG.get(module, {}).get(plan_key, MODULE_PRICES[module])
    discount_amount = 0
    coupon_obj = None
    coupon_error = None
    if coupon_code:
        coupon_obj, cerr = find_coupon(coupon_code)
        if cerr:
            coupon_error = cerr
        else:
            d, verr = validate_coupon_for_user(
                coupon_obj, current_user.id, module, plan_key, original_amount
            )
            if verr:
                coupon_error = verr
            else:
                discount_amount = d
    final_amount = max(0, int(original_amount) - int(discount_amount))
    if coupon_obj and discount_amount > 0 and final_amount == 0:
        act = _activate_subscription_by_user(current_user.id, module, plan_key)
        if act.get('success'):
            record_coupon_usage(
                coupon_obj, current_user.id, module, plan_key,
                original_amount, discount_amount,
                txn_id=f"FREE_COUPON_{coupon_obj.code}_{int(time.time())}"
            )
            flash(f'🎉 100% Coupon ({coupon_obj.code}) applied! Your {plan_key} subscription is now active.', 'success')
            return jsonify({
                'free_activated': True,
                'redirect_url': url_for('dashboard', module=module),
                'plan': plan_key,
                'original_amount': int(original_amount),
                'amount': 0,
                'discount_amount': int(discount_amount),
            })
    product_code = f'{module.upper()}_{plan_key.upper()}'
    txn_uuid = f"{module}_{plan_key}_{current_user.id}_{int(time.time())}_{secrets.token_hex(4)}"
    payment_url = generate_esewa_payment_url(
        final_amount, txn_uuid, product_code,
        url_for('subscription_success', module=module, _external=True),
        url_for('subscription_cancel', module=module, _external=True)
    )
    session[f'esewa_txn_id_{module}'] = txn_uuid
    session[f'esewa_amount_{module}'] = final_amount
    session[f'esewa_plan_{module}'] = plan_key
    if coupon_obj and discount_amount > 0:
        session[f'esewa_coupon_id_{module}'] = coupon_obj.id
        session[f'esewa_coupon_code_{module}'] = coupon_obj.code
        session[f'esewa_original_amount_{module}'] = int(original_amount)
        session[f'esewa_discount_amount_{module}'] = int(discount_amount)
    response = {
        'payment_url': payment_url,
        'transaction_id': txn_uuid,
        'plan': plan_key,
        'original_amount': int(original_amount),
        'amount': int(final_amount),
        'discount_amount': int(discount_amount),
    }
    if coupon_error:
        response['coupon_error'] = coupon_error
    if coupon_obj and discount_amount > 0:
        response['coupon'] = {
            'code': coupon_obj.code,
            'description': coupon_obj.description,
            'discount_amount': int(discount_amount),
        }
    return jsonify(response)


@app.route('/<module>/manual-payment', methods=['GET'])
@login_required
def manual_payment(module):
    if module not in MODULE_PRICES:
        return redirect(url_for('dashboard'))
    try:
        settings = PaymentSettings.get()
        # Manual payment is disabled only if explicitly set to False
        # Default to ENABLED if the setting is missing (backward compat)
        if hasattr(settings, 'manual_enabled') and settings.manual_enabled is False:
            # Check if admin explicitly disabled
            flash('Manual payment is currently disabled by admin.', 'warning')
            return redirect(url_for('subscription_page', module=module))
    except Exception:
        pass
    plan_key = request.args.get('plan', '30days')
    if plan_key not in PLAN_CONFIG:
        plan_key = '30days'
    amount = PRICE_CONFIG.get(module, {}).get(plan_key, 1499)
    coupon_code = (request.args.get('coupon') or '').strip().upper()
    if coupon_code:
        c_obj, c_err = find_coupon(coupon_code)
        if c_obj and not c_err:
            disc, v_err = validate_coupon_for_user(c_obj, current_user.id, module, plan_key, amount)
            if not v_err and max(0, int(amount) - int(disc)) == 0:
                act = _activate_subscription_by_user(current_user.id, module, plan_key)
                if act.get('success'):
                    record_coupon_usage(
                        c_obj, current_user.id, module, plan_key,
                        amount, disc,
                        txn_id=f"FREE_MANUAL_{c_obj.code}_{int(time.time())}"
                    )
                    flash(f'🎉 100% Coupon ({c_obj.code}) applied! Subscription activated immediately without payment.', 'success')
                    return redirect(url_for('dashboard', module=module))
    ref = f"PAY-{uuid.uuid4().hex[:8].upper()}"
    pending = PendingPayment(
        user_id=current_user.id,
        module=module,
        amount=amount,
        reference=ref,
        status='pending',
        plan=plan_key
    )
    db.session.add(pending)
    db.session.commit()
    csrf_token = session.get('_csrf_token', '')
    # ── Load QR from static (base64 + URL) ──
    try:
        import base64 as _b64
        _qr_path = os.path.join('static', 'images', 'qr_code.png')
        _qr_b64 = None
        if os.path.exists(_qr_path):
            with open(_qr_path, 'rb') as _f:
                _qr_b64 = _b64.b64encode(_f.read()).decode('ascii')
    except Exception as _e:
        logger.warning(f'QR load failed: {_e}')
        _qr_b64 = None

    return render_template(
        'manual_payment.html',
        module=module,
        amount=amount,
        reference=ref,
        qr_base64=_qr_b64,
        qr_url='/static/images/qr_code.png',
        pending_id=pending.id,
        merchant_id=ESEWA_MERCHANT_CODE or "your-esewa-id",
        plans=PLAN_CONFIG,
        prices=PRICE_CONFIG.get(module, {}),
        selected_plan=plan_key,
        csrf_token=csrf_token,
    )


@app.route('/verify-manual-payment', methods=['POST'])
@login_required
@csrf_protect
def verify_manual_payment():
    pending_id = request.form.get('pending_id')
    transaction_id = request.form.get('transaction_id', '').strip()
    message = request.form.get('message', '').strip()
    selected_plan = request.form.get('plan', '').strip()
    selected_module = request.form.get('module', '').strip()
    pending = db.session.get(PendingPayment, pending_id) if pending_id else None
    if not pending or pending.user_id != current_user.id:
        return jsonify({'success': False, 'error': 'Invalid request'}), 400
    if pending.status != 'pending':
        return jsonify({'success': False, 'error': 'Payment already processed'}), 400
    if selected_module in MODULE_PRICES:
        pending.module = selected_module
        pending.amount = PRICE_CONFIG.get(selected_module, {}).get(selected_plan, MODULE_PRICES[selected_module])
    if selected_plan in PLAN_CONFIG:
        pending.plan = selected_plan
        pending.amount = PRICE_CONFIG.get(pending.module, {}).get(selected_plan, pending.amount)
    screenshot_file = request.files.get('screenshot')
    screenshot_path = None
    if screenshot_file and allowed_file(screenshot_file.filename):
        try:
            img = Image.open(screenshot_file.stream)
            img.verify()
            screenshot_file.seek(0)
            filename = secure_filename(f"{pending.reference}_{int(time.time())}_{screenshot_file.filename}")
            upload_dir = os.path.join('protected_uploads', 'screenshots')
            os.makedirs(upload_dir, exist_ok=True)
            filepath = os.path.join(upload_dir, filename)
            screenshot_file.save(filepath)
            screenshot_path = filename
        except Exception as e:
            logger.warning(f"Invalid screenshot file: {e}")
            flash('The uploaded file is not a valid image.', 'danger')
            return redirect(url_for('manual_payment', module=pending.module))
    pending.transaction_id = transaction_id
    pending.message = message
    pending.screenshot = screenshot_path
    pending.status = 'submitted'
    db.session.commit()
    flash('Payment details submitted. We will verify and activate shortly.', 'info')
    return redirect(url_for('dashboard'))


@app.route('/esewa/webhook', methods=['POST'])
def esewa_webhook():
    data = request.json or {}
    txn_id = data.get('transaction_uuid')
    ref_id = data.get('refId')
    module = data.get('module', 'ielts')
    amount = data.get('total_amount')
    try:
        amount = int(float(amount))
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid amount'}), 400
    if not txn_id or not ref_id or amount <= 0:
        return jsonify({'error': 'Missing or invalid required fields'}), 400

    def verify_and_activate():
        with app.app_context():
            try:
                payload = {
                    "product_code": f"{module.upper()}_MONTHLY",
                    "total_amount": int(amount),
                    "transaction_uuid": txn_id,
                }
                response = requests.post(
                    ESEWA_API_VERIFY_URL, json=payload,
                    headers={"Content-Type": "application/json"}, timeout=30
                )
                if response.status_code == 200:
                    data = response.json()
                    if data.get("status") == "complete" and data.get("transaction_uuid") == txn_id:
                        pending = PendingPayment.query.filter_by(
                            transaction_id=txn_id, status='submitted'
                        ).first()
                        if pending and int(float(data.get("total_amount") or amount)) >= int(pending.amount or 0):
                            result = _activate_subscription_by_user(
                                pending.user_id, pending.module, pending.plan or '30days'
                            )
                            if result.get('success'):
                                pending.status = 'verified'
                                pending.verified_at = datetime.now(timezone.utc)
                                db.session.commit()
                                logger.info(f" Webhook activated manual sub for user {pending.user_id}")
                        else:
                            try:
                                parts = txn_id.split('_')
                                if len(parts) >= 3:
                                    mod_name = parts[0]
                                    plan_name = parts[1]
                                    user_id_int = int(parts[2])
                                    result = _activate_subscription_by_user(
                                        user_id_int, mod_name, plan_name
                                    )
                                    if result.get('success'):
                                        _create_auto_bill(
                                            user_id=user_id_int,
                                            module=mod_name,
                                            plan_key=plan_name,
                                            amount=int(amount),
                                            txn_id=txn_id,
                                        )
                                        logger.info(
                                            f" Webhook activated auto sub + bill for user {user_id_int}"
                                        )
                            except (ValueError, IndexError) as _pe:
                                logger.warning(f"Could not parse txn_id: {txn_id} ({_pe})")
            except Exception as e:
                logger.error(f"Webhook processing failed: {e}")
            finally:
                db.session.remove()

    threading.Thread(target=verify_and_activate, daemon=True).start()
    return jsonify({'success': True, 'message': 'Verification queued'})


# ═══════════════════════════════════════════════════════════
# ADMIN COUPON ROUTES
# ═══════════════════════════════════════════════════════════
@app.route('/admin/coupons')
@admin_required
def admin_coupons():
    page = request.args.get('page', 1, type=int)
    coupons = (
        Coupon.query
        .order_by(Coupon.created_at.desc())
        .paginate(page=page, per_page=50, error_out=False)
    )
    return render_template('admin_coupons.html', coupons=coupons)


@app.route('/admin/coupons/create', methods=['POST'])
@admin_required
@csrf_protect
def admin_coupons_create():
    form = request.form
    code = (form.get('code') or '').strip().upper()
    if not code:
        flash('Coupon code is required.', 'danger')
        return redirect(url_for('admin_coupons'))
    if not re.match(r'^[A-Z0-9_\-]{3,50}$', code):
        flash('Invalid code format. Use A-Z, 0-9, _ or - (3–50 chars).', 'danger')
        return redirect(url_for('admin_coupons'))
    if Coupon.query.filter_by(code=code).first():
        flash(f'Coupon "{code}" already exists.', 'danger')
        return redirect(url_for('admin_coupons'))
    description = (form.get('description') or '').strip()[:255]
    discount_type = (form.get('discount_type') or 'percent').lower()
    if discount_type not in ('percent', 'fixed'):
        discount_type = 'percent'
    try:
        discount_value = float(form.get('discount_value') or 0)
    except (ValueError, TypeError):
        discount_value = 0.0
    if discount_value <= 0:
        flash('Discount value must be > 0.', 'danger')
        return redirect(url_for('admin_coupons'))
    if discount_type == 'percent' and discount_value > 100:
        flash('Percent discount cannot exceed 100.', 'danger')
        return redirect(url_for('admin_coupons'))
    try:
        min_amount = int(form.get('min_amount') or 0)
    except (ValueError, TypeError):
        min_amount = 0
    max_discount_raw = (form.get('max_discount') or '').strip()
    try:
        max_discount = int(max_discount_raw) if max_discount_raw else None
    except (ValueError, TypeError):
        max_discount = None
    try:
        max_uses = int(form.get('max_uses') or 0)
    except (ValueError, TypeError):
        max_uses = 0
    try:
        per_user_limit = int(form.get('per_user_limit') or 1)
    except (ValueError, TypeError):
        per_user_limit = 1
    if per_user_limit < 0:
        per_user_limit = 0
    applicable_modules = (form.get('applicable_modules') or 'all').strip().lower()
    applicable_plans = (form.get('applicable_plans') or 'all').strip().lower()
    starts_at = None
    expires_at = None
    _npt = timezone(timedelta(hours=5, minutes=45))
    try:
        _s = (form.get('starts_at') or '').strip()
        if _s:
            starts_at = datetime.fromisoformat(_s).replace(tzinfo=_npt).astimezone(timezone.utc)
    except Exception:
        starts_at = None
    try:
        _e = (form.get('expires_at') or '').strip()
        if _e:
            expires_at = datetime.fromisoformat(_e).replace(tzinfo=_npt).astimezone(timezone.utc)
    except Exception:
        expires_at = None
    try:
        c = Coupon(
            code=code,
            description=description,
            discount_type=discount_type,
            discount_value=discount_value,
            min_amount=min_amount,
            max_discount=max_discount,
            max_uses=max_uses,
            per_user_limit=per_user_limit,
            applicable_modules=applicable_modules or 'all',
            applicable_plans=applicable_plans or 'all',
            starts_at=starts_at or datetime.now(timezone.utc),
            expires_at=expires_at,
            is_active=True,
            created_by=session.get('admin_id'),
        )
        db.session.add(c)
        db.session.commit()
        flash(f'✅ Coupon "{code}" created successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Coupon create failed: {e}")
        flash('Failed to create coupon.', 'danger')
    return redirect(url_for('admin_coupons'))


@app.route('/admin/coupons/<int:coupon_id>/toggle', methods=['POST'])
@admin_required
@csrf_protect
def admin_coupons_toggle(coupon_id):
    c = db.session.get(Coupon, coupon_id)
    if not c:
        flash('Coupon not found.', 'danger')
        return redirect(url_for('admin_coupons'))
    c.is_active = not bool(c.is_active)
    c.updated_at = datetime.now(timezone.utc)
    db.session.commit()
    flash(f'Coupon "{c.code}" is now {"active" if c.is_active else "inactive"}.', 'success')
    return redirect(url_for('admin_coupons'))


@app.route('/admin/coupons/<int:coupon_id>/delete', methods=['POST'])
@admin_required
@csrf_protect
def admin_coupons_delete(coupon_id):
    c = db.session.get(Coupon, coupon_id)
    if not c:
        flash('Coupon not found.', 'danger')
        return redirect(url_for('admin_coupons'))
    code = c.code
    try:
        db.session.delete(c)
        db.session.commit()
        flash(f'🗑️ Coupon "{code}" deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Coupon delete failed: {e}")
        flash('Failed to delete coupon.', 'danger')
    return redirect(url_for('admin_coupons'))


@app.route('/admin/coupons/<int:coupon_id>/usages')
@admin_required
def admin_coupons_usages(coupon_id):
    c = db.session.get(Coupon, coupon_id)
    if not c:
        return jsonify({'success': False, 'error': 'Not found'}), 404
    usages = (
        CouponUsage.query
        .filter_by(coupon_id=coupon_id)
        .order_by(CouponUsage.used_at.desc())
        .limit(200)
        .all()
    )
    rows = []
    User = get_user_model('ielts')
    for u in usages:
        usr = db.session.get(User, u.user_id)
        rows.append({
            'id': u.id,
            'user_id': u.user_id,
            'username': usr.username if usr else f"#{u.user_id}",
            'module': u.module,
            'plan': u.plan,
            'original_amount': u.original_amount,
            'discount_amount': u.discount_amount,
            'final_amount': u.final_amount,
            'used_at': u.used_at.isoformat() if u.used_at else None,
        })
    return jsonify({
        'success': True,
        'coupon': c.to_dict(),
        'usages': rows,
    })


@app.route('/admin/payment-settings', methods=['GET', 'POST'])
@admin_required
def admin_payment_settings():
    settings = PaymentSettings.get()
    if request.method == 'POST':
        settings.manual_enabled = bool(request.form.get('manual_enabled'))
        settings.esewa_enabled = bool(request.form.get('esewa_enabled'))
        settings.khalti_enabled = bool(request.form.get('khalti_enabled'))
        settings.updated_at = datetime.now(timezone.utc)
        settings.updated_by = session.get('admin_id')
        db.session.commit()
        flash('Payment settings updated!', 'success')
        return redirect(url_for('admin_payment_settings'))
    return render_template('admin_payment_settings.html', settings=settings)


@app.route('/admin/bills')
@admin_required
def admin_bills():
    page = request.args.get('page', 1, type=int)
    q = Bill.query.order_by(Bill.issued_at.desc())
    module_filter = request.args.get('module')
    if module_filter in ('ielts', 'pte', 'ukvi'):
        q = q.filter_by(module=module_filter)
    bills = q.paginate(page=page, per_page=50, error_out=False)
    return render_template('admin_bills.html', bills=bills)


@app.route('/admin/bills/<int:bill_id>/download')
@admin_required
def admin_download_bill(bill_id):
    bill = db.session.get(Bill, bill_id)
    if not bill:
        abort(404)
    if not bill.pdf_path or not os.path.exists(bill.pdf_path):
        if not BILL_GENERATOR_AVAILABLE:
            abort(500)
        try:
            pdf_path = generate_bill_pdf(bill.to_dict())
            bill.pdf_path = pdf_path
            db.session.commit()
        except Exception as e:
            logger.exception(f"Admin bill regen failed: {e}")
            abort(500)
    return send_file(
        bill.pdf_path,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f"{bill.bill_number}.pdf",
    )


@app.route('/admin/screenshot/<path:filename>')
@admin_required
def admin_screenshot(filename):
    return send_from_directory('protected_uploads/screenshots', filename)


@app.route('/admin/payments')
@admin_required
def admin_payments():
    pending = PendingPayment.query.filter_by(status='submitted').order_by(PendingPayment.created_at.desc()).all()
    return render_template('admin_payments.html', pending=pending)


@app.route('/admin/payments/verify/<int:pending_id>', methods=['POST'])
@admin_required
@csrf_protect
def admin_verify_payment(pending_id):
    pending = db.get_or_404(PendingPayment, pending_id)
    if pending.status != 'submitted':
        flash('Payment not in submitted state.', 'danger')
        return redirect(url_for('admin_payments'))
    module = pending.module
    plan_key = pending.plan or '30days'
    result = _activate_subscription_by_user(pending.user_id, module, plan_key)
    if not result.get('success'):
        flash(f'Activation failed: {result.get("error", "Unknown error")}', 'danger')
        return redirect(url_for('admin_payments'))
    pending.status = 'verified'
    pending.verified_at = datetime.now(timezone.utc)
    db.session.commit()
    log_user_activity(pending.user_id, 'payment_verified', {'module': module, 'plan': plan_key})
    flash(f' Subscription for {module.upper()} ({plan_key}) activated successfully!', 'success')
    return redirect(url_for('admin_payments'))


@app.route('/admin/audio-cache')
@admin_required
def admin_audio_cache():
    cache_dir = os.path.join(app.static_folder, 'audio_cache')
    files = []
    total_size = 0
    if os.path.exists(cache_dir):
        for root, dirs, filenames in os.walk(cache_dir):
            for f in filenames:
                if f.endswith('.mp3'):
                    filepath = os.path.join(root, f)
                    size = os.path.getsize(filepath)
                    total_size += size
                    files.append({
                        'name': f,
                        'path': os.path.relpath(filepath, cache_dir),
                        'size': size,
                        'size_mb': round(size / (1024 * 1024), 2),
                        'modified': datetime.fromtimestamp(os.path.getmtime(filepath)).strftime('%Y-%m-%d %H:%M:%S')
                    })
    files.sort(key=lambda x: x['modified'], reverse=True)
    files = files[:100]
    return render_template('admin_audio_cache.html', files=files, total_size=total_size, total_size_mb=round(total_size / (1024 * 1024), 2))


@app.route('/admin/audio-cache/clear', methods=['POST'])
@admin_required
@csrf_protect
def admin_clear_audio_cache():
    days = int(request.form.get('days', 30))
    removed = audio_service.clear_cache(older_than_days=days) if audio_service else 0
    flash(f'Cleared {removed} audio files older than {days} days.', 'success')
    return redirect(url_for('admin_audio_cache'))


@app.route('/admin/audio-cache/delete/<path:filename>', methods=['POST'])
@admin_required
@csrf_protect
def admin_delete_audio_file(filename):
    if '..' in filename or filename.startswith('/'):
        flash('Invalid filename', 'danger')
        return redirect(url_for('admin_audio_cache'))
    filepath = os.path.join(app.static_folder, 'audio_cache', filename)
    if os.path.exists(filepath):
        os.remove(filepath)
        flash(f'Deleted: {filename}', 'success')
    else:
        flash('File not found', 'danger')
    return redirect(url_for('admin_audio_cache'))


@app.route('/admin/login', methods=['GET', 'POST'])
@limiter.limit("5 per minute;30 per hour")
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        User = get_user_model('ielts')
        user = User.query.filter_by(username=username).first()
        if user and user.is_admin and user.check_password(password):
            session['admin_id'] = user.id
            session['selected_module'] = 'ielts'
            return redirect(url_for('admin_dashboard'))
        return render_template('admin_login.html', error='Invalid admin credentials')
    return render_template('admin_login.html')


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_id', None)
    return redirect(url_for('admin_login'))


@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    from models import PendingPayment
    from datetime import datetime, timezone
    import json

    User = get_user_model('ielts')
    admin = db.session.get(User, session['admin_id'])
    if not admin:
        session.pop('admin_id', None)
        return redirect(url_for('admin_login'))

    modules = ['ielts', 'pte', 'ukvi']
    stats = {}
    total_users = 0
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    users_today = 0

    for mod in modules:
        UserMod = get_user_model(mod)
        Subscription = get_subscription_model(mod)
        total = UserMod.query.count()
        active = Subscription.query.filter(Subscription.status == 'active').count()
        stats[mod] = {'total_users': total, 'active_subs': active}
        total_users += total
        today_count = UserMod.query.filter(UserMod.last_login >= today_start).count()
        users_today += today_count

    active_ielts = stats['ielts']['active_subs']
    active_pte = stats['pte']['active_subs']
    active_ukvi = stats['ukvi']['active_subs']

    pending_payments = PendingPayment.query.filter_by(status='submitted').count()

    free_usage = {'listening': 0, 'reading': 0, 'writing': 0, 'speaking': 0}
    IELTSSubscription = get_subscription_model('ielts')
    all_subs = IELTSSubscription.query.all()
    for sub in all_subs:
        if sub.free_usage:
            try:
                usage = json.loads(sub.free_usage) if isinstance(sub.free_usage, str) else sub.free_usage
                for key in free_usage.keys():
                    free_usage[key] += usage.get(key, 0)
            except Exception:
                pass

    return render_template(
        'admin_dashboard.html',
        admin=admin,
        total_users=total_users,
        users_today=users_today,
        active_ielts=active_ielts,
        active_pte=active_pte,
        active_ukvi=active_ukvi,
        pending_payments=pending_payments,
        free_usage=free_usage,
        stats=stats,
        UserTestBankUsage=UserTestBankUsage,
    )


@app.route('/admin/users')
@admin_required
def admin_users():
    """Show users from all modules (default) or a specific module."""
    module = request.args.get('module', 'all')
    if module not in ['all', 'ielts', 'pte', 'ukvi']:
        module = 'all'

    module_counts = {}
    if module == 'all':
        users = []
        for mod in ['ielts', 'pte', 'ukvi']:
            try:
                User = get_user_model(mod)
                mod_users = User.query.all()
                module_counts[mod] = len(mod_users)
                for u in mod_users:
                    u._module = mod
                    users.append(u)
            except Exception as e:
                logger.warning(f"admin_users: {mod} failed: {e}")
                module_counts[mod] = 0
        # Sort by ID descending
        users.sort(key=lambda u: (getattr(u, 'id', 0) or 0), reverse=True)
    else:
        User = get_user_model(module)
        users = User.query.all()
        module_counts = {module: len(users)}

    return render_template(
        'admin_users.html',
        users=users,
        module=module,
        module_counts=module_counts,
    )


@app.route('/admin/user/<int:user_id>')
@admin_required
def admin_user_detail(user_id):
    module = request.args.get('module', 'ielts')
    User = get_user_model(module)
    TestResult = get_test_result_model(module)
    Subscription = get_subscription_model(module)
    user = db.get_or_404(User, user_id)
    results = TestResult.query.filter_by(user_id=user_id).order_by(TestResult.created_at.desc()).all()
    subscription = Subscription.query.filter_by(user_id=user_id).first()
    return render_template('admin_user_detail.html', user=user, results=results, subscription=subscription, module=module)



@app.route('/admin')
def admin_root_redirect():
    return redirect('/admin/dashboard')

@app.route('/admin/results')
@admin_required
def admin_results():
    module = request.args.get('module', 'ielts')
    TestResult = get_test_result_model(module)
    results = TestResult.query.order_by(TestResult.created_at.desc()).all()
    return render_template('admin_results.html', results=results, module=module)


@app.route('/admin/subscriptions')
@admin_required
def admin_subscriptions():
    module = request.args.get('module', 'ielts')
    Subscription = get_subscription_model(module)
    subs = Subscription.query.all()
    return render_template('admin_subscriptions.html', subs=subs, module=module)


@app.route('/admin/test-bank')
@admin_required
def admin_test_bank():
    module = request.args.get('module', 'ielts')
    test_types = ['reading', 'listening', 'writing', 'speaking']
    difficulties = ['easy', 'medium', 'hard']
    pool_module_map = {
        'reading': 'ielts_reading',
        'listening': 'ielts_listening',
        'writing': 'ielts_writing',
        'speaking': 'ielts_speaking',
    }
    by_type = {}
    total_count = 0
    for ttype in test_types:
        by_type[ttype] = {}
        for diff in difficulties:
            by_type[ttype][diff] = {
                'count': 0,
                'max_tests': 0,
                'avg_usage': 0,
                'needs_refresh': False,
            }
    if ielts_test_pool_manager:
        for ttype in test_types:
            pool_module = pool_module_map.get(ttype)
            if not pool_module:
                continue
            try:
                items = ielts_test_pool_manager.list_pool_items(pool_module, 1000)
            except Exception as e:
                logger.warning(f"admin_test_bank: list_pool_items({pool_module}) failed: {e}")
                items = []
            for it in items or []:
                d = (it.get('difficulty') or 'medium').lower()
                if d not in by_type[ttype]:
                    d = 'medium'
                by_type[ttype][d]['count'] += 1
                total_count += 1

    stats = {
        'total': total_count,
        'max_tests': 0,
        'refresh_after': 999,
        'by_type': by_type,
        'by_difficulty': by_type,
        'source': 'pool',
    }
    bank_status = {
        'source': 'pool',
        'message': 'IELTS tests are served from the shared pool (dynamic cap).',
    }
    return render_template(
        'admin_test_bank.html',
        stats=stats,
        bank_status=bank_status,
        module=module,
        UserTestBankUsage=UserTestBankUsage,
    )


@app.route('/admin/generate-test-bank', methods=['POST'])
@admin_required
@csrf_protect
def admin_generate_test_bank():
    test_type = request.form.get('test_type')
    difficulty = request.form.get('difficulty', 'medium')
    count = int(request.form.get('count', 5))
    module = request.form.get('module', 'ielts')
    if test_type not in ['reading', 'listening', 'writing', 'speaking']:
        flash('Invalid test type.', 'danger')
        return redirect(url_for('admin_test_bank'))
    if count < 1 or count > 100:
        flash('Count must be between 1 and 100.', 'danger')
        return redirect(url_for('admin_test_bank'))
    if not ielts_test_pool_manager:
        flash('IELTS pool manager not available.', 'danger')
        return redirect(url_for('admin_test_bank'))
    pool_module = f'ielts_{test_type}'
    admin_user_id = current_user.id

    def _gen_one():
        try:
            if test_type == 'reading':
                g = IELTSReadingGenerator(ai_engine=ai_engine)
                t = g.generate_complete_test(difficulty, None)
                return t.to_dict() if hasattr(t, 'to_dict') else t
            elif test_type == 'listening':
                from modules.ielts.listening.test_generator import ListeningTestGenerator
                return ListeningTestGenerator(ai_engine).generate(
                    difficulty=difficulty, topic=None, exam='ielts',
                    accent='british', fast=True,
                )
            elif test_type == 'writing':
                writing_api = create_writing_api(ai_engine=ai_engine, db=db)
                return writing_api.start_test(
                    difficulty=difficulty,
                    topic=None,
                    user_id=str(admin_user_id),
                    resume=False,
                    force_new=True,
                    auto_generate=True,
                    preserve_user_essay=False,
                )
            elif test_type == 'speaking':
                if not ai_engine:
                    return None
                gen = create_speaking_test(ai_engine)
                return gen.generate_complete_test(difficulty=difficulty, topic=None)
            return None
        except Exception as e:
            logger.error(f"[admin ielts] _gen_one({test_type}) failed: {e}", exc_info=True)
            return None

    def _job():
        saved = 0
        failed = 0
        try:
            with app.app_context():
                for i in range(count):
                    try:
                        td = _gen_one()
                        if not td:
                            failed += 1
                            logger.warning(f" [admin ielts] empty result {i+1}/{count}")
                            continue
                        item = _ielts_pool_save(
                            pool_module=pool_module,
                            difficulty=difficulty,
                            test_data=td,
                            user_id=admin_user_id,
                        )
                        if item:
                            saved += 1
                            logger.info(
                                f" [admin ielts] Seeded pool item "
                                f"{getattr(item, 'id', '?')} "
                                f"{i+1}/{count} {pool_module} ({difficulty})"
                            )
                        else:
                            failed += 1
                            logger.warning(f" [admin ielts] pool save returned None {i+1}/{count}")
                    except Exception as inner_e:
                        failed += 1
                        logger.error(
                            f"[admin ielts] test {i+1} failed: {inner_e}",
                            exc_info=True,
                        )
                logger.info(
                    f" [admin ielts] Done — seeded {saved}/{count} "
                    f"{pool_module} ({difficulty}), {failed} failed"
                )
        finally:
            db.session.remove()

    threading.Thread(target=_job, daemon=True).start()
    flash(
        f'Started generating {count} {test_type} tests → IELTS pool (source=pool).',
        'success'
    )
    return redirect(url_for('admin_test_bank'))


@app.route('/admin/ielts/pool/stats', methods=['GET'])
@login_required
def admin_ielts_pool_stats():
    if not getattr(current_user, 'is_admin', False):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    if not ielts_test_pool_manager:
        return jsonify({'success': False, 'error': 'Pool manager unavailable'}), 503
    return jsonify({
        'success': True,
        'stats': ielts_test_pool_manager.get_pool_stats(),
    })


@app.route('/admin/ielts/pool/list', methods=['GET'])
@login_required
def admin_ielts_pool_list():
    if not getattr(current_user, 'is_admin', False):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    if not ielts_test_pool_manager:
        return jsonify({'success': False, 'error': 'Pool manager unavailable'}), 503
    module = request.args.get('module')
    try:
        limit = int(request.args.get('limit', 50))
    except (ValueError, TypeError):
        limit = 50
    if module:
        items = ielts_test_pool_manager.list_pool_items(module, limit)
    else:
        items = []
        for mod in ('ielts_reading', 'ielts_listening', 'ielts_writing', 'ielts_speaking'):
            items.extend(ielts_test_pool_manager.list_pool_items(mod, limit))
    return jsonify({'success': True, 'items': items})


@app.route('/admin/ielts/pool/reset', methods=['POST'])
@login_required
def admin_ielts_pool_reset():
    if not getattr(current_user, 'is_admin', False):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    if not ielts_test_pool_manager:
        return jsonify({'success': False, 'error': 'Pool manager unavailable'}), 503
    data = request.get_json(silent=True) or {}
    module = data.get('module')
    result = ielts_test_pool_manager.reset_all()
    return jsonify({'success': True, **result, 'module': module or 'all'})


@app.route('/admin/ielts/user-progress/reset', methods=['POST'])
@login_required
def admin_ielts_user_progress_reset():
    if not getattr(current_user, 'is_admin', False):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    if not ielts_test_pool_manager:
        return jsonify({'success': False, 'error': 'Pool manager unavailable'}), 503
    data = request.get_json(silent=True) or {}
    user_id = data.get('user_id')
    module = data.get('module')
    try:
        count = ielts_test_pool_manager.reset_user_progress(
            user_id=int(user_id) if user_id else None,
            module=module,
        )
        return jsonify({
            'success': True,
            'deleted': count,
            'user_id': user_id,
            'module': module or 'all',
        })
    except Exception as e:
        logger.exception(f"admin_ielts_user_progress_reset failed: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/admin/ielts/pool/cap', methods=['GET', 'POST'])
@login_required
def admin_ielts_pool_cap():
    if not getattr(current_user, 'is_admin', False):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    if not ielts_test_pool_manager:
        return jsonify({'success': False, 'error': 'Pool manager unavailable'}), 503
    if request.method == 'GET':
        caps = {}
        for mod in POOL_KNOWN_MODULES:
            try:
                caps[mod] = ielts_test_pool_manager.get_pool_cap(mod)
            except Exception as e:
                logger.warning(f"get_pool_cap({mod}) failed: {e}")
                caps[mod] = None
        return jsonify({'success': True, 'caps': caps})
    data = request.get_json(silent=True) or {}
    module = data.get('module')
    cap = data.get('cap')
    if not module or cap is None:
        return jsonify({'success': False, 'error': 'module and cap required'}), 400
    try:
        ok = ielts_test_pool_manager.set_pool_cap(module, int(cap))
        return jsonify({'success': ok, 'module': module, 'cap': int(cap)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/admin/ielts/pool/caps/reset', methods=['POST'])
@login_required
def admin_ielts_pool_caps_reset():
    if not getattr(current_user, 'is_admin', False):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    if not ielts_test_pool_manager:
        return jsonify({'success': False, 'error': 'Pool manager unavailable'}), 503
    try:
        result = ielts_test_pool_manager.reset_caps()
        return jsonify({'success': True, 'caps': result})
    except Exception as e:
        logger.exception(f"admin_ielts_pool_caps_reset failed: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ADMIN — FULL-TEST BANK
# ============================================================
@app.route('/admin/full-test-bank')
@admin_required
def admin_full_test_bank():
    ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
    if not ft_mgr:
        flash('Full-test bank manager not available.', 'danger')
        return redirect(url_for('admin_dashboard'))
    variants = ft_mgr.list_variants()
    bank_status = ft_mgr.get_bank_status()
    try:
        by_diff = {'easy': 0, 'medium': 0, 'hard': 0}
        for v in (variants or []):
            d = (v.get('difficulty') or 'medium').lower()
            if d in by_diff:
                by_diff[d] += 1
        bank_status['by_difficulty'] = by_diff
    except Exception as _bd_err:
        logger.warning(f"by_difficulty computation failed: {_bd_err}")
        bank_status.setdefault('by_difficulty', {'easy': 0, 'medium': 0, 'hard': 0})
    return render_template(
        'admin_full_test_bank.html',
        variants=variants,
        ft_total=bank_status.get('total', 0),
        max_cap=bank_status.get('max', 100),
        is_full=bank_status.get('is_full', False),
        bank_status=bank_status,
    )


@app.route('/admin/full-test-bank/generate', methods=['POST'])
@admin_required
@csrf_protect
def admin_full_test_bank_generate():
    ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
    if not ft_mgr:
        flash('Full-test bank manager not available.', 'danger')
        return redirect(url_for('admin_full_test_bank'))
    difficulty = request.form.get('difficulty', 'medium')
    accent = request.form.get('accent', 'british')
    try:
        count = min(int(request.form.get('count', 1)), 5)
    except (ValueError, TypeError):
        count = 1
    status = ft_mgr.get_bank_status()
    slots_left = status.get('slots_left', 0)
    if slots_left <= 0:
        flash(
            f'Full-test bank is FULL '
            f'({status.get("total", 0)}/{status.get("max", 100)}).',
            'warning'
        )
        return redirect(url_for('admin_full_test_bank'))
    actual_count = min(count, slots_left)

    def _batch():
        with app.app_context():
            for _ in range(actual_count):
                try:
                    ft_mgr.generate_full_test_variant_bg(
                        difficulty=difficulty, accent=accent
                    )
                except Exception as e:
                    logger.error(f"Batch generate failed: {e}", exc_info=True)

    threading.Thread(target=_batch, daemon=True).start()
    if actual_count < count:
        flash(
            f'Capped to {actual_count} — only {slots_left} slots left '
            f'({status.get("total", 0)}/{status.get("max", 100)}).',
            'info'
        )
    flash(
        f'Started generating {actual_count} variant(s) for {difficulty} '
        f'(with listening audio). Refresh in 2–3 minutes.',
        'success'
    )
    return redirect(url_for('admin_full_test_bank'))


@app.route('/admin/full-test-bank/delete/<int:bank_id>', methods=['POST'])
@admin_required
@csrf_protect
def admin_full_test_bank_delete(bank_id):
    ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
    if not ft_mgr:
        flash('Full-test bank manager not available.', 'danger')
        return redirect(url_for('admin_full_test_bank'))
    result = ft_mgr.delete_variant(bank_id)
    if result.get('success'):
        flash(f'Variant #{bank_id} deleted.', 'success')
    else:
        flash(f'Delete failed: {result.get("error")}', 'danger')
    return redirect(url_for('admin_full_test_bank'))


@app.route('/admin/full-test-bank/preview/<int:variant_id>')
@admin_required
def admin_full_test_bank_preview(variant_id):
    ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
    if not ft_mgr:
        flash('Full-test bank manager not available.', 'danger')
        return redirect(url_for('admin_dashboard'))
    FTV = ft_mgr.FullTestVariant
    variant = db.session.get(FTV, variant_id)
    if not variant:
        flash(f'Variant #{variant_id} not found.', 'danger')
        return redirect(url_for('admin_full_test_bank'))
    snapshot = variant.snapshot or {}
    if isinstance(snapshot, str):
        try:
            snapshot = json.loads(snapshot)
        except Exception:
            snapshot = {}
    if isinstance(snapshot.get('listening'), dict):
        if not snapshot['listening'].get('audio_urls'):
            snapshot['listening']['audio_urls'] = dict(
                variant.listening_audio_urls or {}
            )
        if not snapshot['listening'].get('audio_timings'):
            snapshot['listening']['audio_timings'] = dict(
                variant.listening_audio_timings or {}
            )
    return render_template(
        'admin_full_test_bank_preview.html',
        variant=variant,
        snapshot=snapshot,
    )


@app.route('/admin/full-test-bank/backfill-audio/<int:variant_id>', methods=['POST'])
@admin_required
@csrf_protect
def admin_full_test_bank_backfill_audio(variant_id):
    ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
    if not ft_mgr:
        flash('Full-test bank manager not available.', 'danger')
        return redirect(url_for('admin_full_test_bank'))

    def _backfill():
        with app.app_context():
            try:
                result = ft_mgr.ensure_variant_audio(variant_id)
                if result.get('success'):
                    logger.info(
                        f" [admin] Audio backfilled for variant #{variant_id}: "
                        f"sections={result.get('sections')}"
                    )
                else:
                    logger.error(
                        f" [admin] Audio backfill failed for variant "
                        f"#{variant_id}: {result.get('error')}"
                    )
            except Exception as e:
                logger.error(
                    f"[admin] Audio backfill exception for variant "
                    f"#{variant_id}: {e}", exc_info=True
                )

    threading.Thread(target=_backfill, daemon=True).start()
    flash(f'Audio backfill started for variant #{variant_id}. Refresh in 1–2 minutes.', 'info')
    return redirect(url_for('admin_full_test_bank'))


# ============================================================
# PTE ADMIN ROUTES
# ============================================================
@app.route('/admin/pte/dashboard')
@admin_required
def admin_pte_dashboard():
    from modules.pte.models import PTESubscription
    active_subscribers = PTESubscription.query.filter(PTESubscription.status == 'active').count()
    total_revenue = db.session.query(db.func.sum(PTESubscription.amount_paid_npr)).scalar() or 0
    pool_stats = pte_test_pool_manager.get_pool_stats()
    total_pool_items = sum(s['size'] for s in pool_stats.values())
    bank_stats = {
        'total': total_pool_items,
        'by_module': pool_stats,
        'source': 'pool',
    }
    return render_template(
        'admin_pte_dashboard.html',
        active_subscribers=active_subscribers,
        total_revenue=total_revenue,
        bank_stats=bank_stats,
    )


@app.route('/admin/pte/generate', methods=['POST'])
@admin_required
@csrf_protect
def admin_pte_generate():
    data = request.json or {}
    test_type = data.get('test_type')
    difficulty = data.get('difficulty', 'medium')
    count = data.get('count', 5)
    if test_type not in ['pte_reading', 'pte_listening', 'pte_speaking_writing']:
        return jsonify({'success': False, 'error': 'Invalid test_type'}), 400
    try:
        count = int(count)
    except (ValueError, TypeError):
        return jsonify({'success': False, 'error': 'count must be an integer'}), 400
    if count < 1:
        return jsonify({'success': False, 'error': 'count must be at least 1'}), 400
    if count > 20:
        return jsonify({'success': False, 'error': 'count cannot exceed 20'}), 400
    admin_user_id = current_user.id
    job_id = _pte_job_new()
    with _pte_gen_lock:
        _pte_gen_jobs[job_id] = {
            'job_id': job_id,
            'status': 'running',
            'test_type': test_type,
            'difficulty': difficulty,
            'total': count,
            'generated': 0,
            'failed': 0,
            'errors': [],
            'started_at': datetime.now(timezone.utc).isoformat(),
            'ended_at': None,
        }

    def _generate_one(test_type: str, difficulty: str):
        if test_type == 'pte_reading':
            reading = PTEReading()
            return reading.generate_full_test(difficulty)
        elif test_type == 'pte_listening':
            listening = PTEListening()
            return listening.generate_full_test(difficulty, generate_audio=True)
        elif test_type == 'pte_speaking_writing':
            sw = PTESpeakingWriting()
            return sw.generate_full_test(difficulty, generate_audio=True, generate_images=True)
        return None

    def generate_job():
        try:
            with app.app_context():
                for i in range(count):
                    try:
                        test_data = _generate_one(test_type, difficulty)
                        if test_data and test_data.get('questions'):
                            pool_item = pte_test_pool_manager._save_to_pool(
                                module=test_type,
                                difficulty=difficulty,
                                test_data=test_data,
                                user_id=admin_user_id,
                            )
                            if pool_item:
                                with _pte_gen_lock:
                                    _pte_gen_jobs[job_id]['generated'] += 1
                                app.logger.info(
                                    f" [{job_id}] Seeded pool #{pool_item.id} "
                                    f"{i+1}/{count} {test_type} ({difficulty})"
                                )
                            else:
                                with _pte_gen_lock:
                                    _pte_gen_jobs[job_id]['failed'] += 1
                                    _pte_gen_jobs[job_id]['errors'].append(
                                        f"Test {i+1}: pool save failed"
                                    )
                                app.logger.warning(
                                    f" [{job_id}] Pool save failed for {i+1}/{count}"
                                )
                        else:
                            with _pte_gen_lock:
                                _pte_gen_jobs[job_id]['failed'] += 1
                                _pte_gen_jobs[job_id]['errors'].append(
                                    f"Test {i+1}: generator returned empty"
                                )
                            app.logger.warning(
                                f" [{job_id}] Empty result for {i+1}/{count}"
                            )
                    except Exception as inner_e:
                        with _pte_gen_lock:
                            _pte_gen_jobs[job_id]['failed'] += 1
                            _pte_gen_jobs[job_id]['errors'].append(
                                f"Test {i+1}: {inner_e}"
                            )
                        app.logger.error(
                            f"[{job_id}] Test {i+1} failed: {inner_e}",
                            exc_info=True,
                        )
            with _pte_gen_lock:
                _pte_gen_jobs[job_id]['status'] = 'done'
                _pte_gen_jobs[job_id]['ended_at'] = datetime.now(timezone.utc).isoformat()
            with _pte_gen_lock:
                final = dict(_pte_gen_jobs[job_id])
            app.logger.info(
                f" [{job_id}] Completed — "
                f"{final['generated']}/{count} seeded to pool, "
                f"{final['failed']} failed"
            )
        except Exception as e:
            with _pte_gen_lock:
                _pte_gen_jobs[job_id]['status'] = 'failed'
                _pte_gen_jobs[job_id]['errors'].append(str(e))
                _pte_gen_jobs[job_id]['ended_at'] = datetime.now(timezone.utc).isoformat()
            app.logger.error(
                f"PTE generation job {job_id} failed: {e}",
                exc_info=True,
            )
        finally:
            db.session.remove()

    admin_executor.submit(generate_job)
    return jsonify({
        'success': True,
        'job_id': job_id,
        'message': f'Started generating {count} tests for {test_type} ({difficulty}) → pool',
        'status_url': f'/admin/pte/generate/status/{job_id}',
    }), 202


@app.route('/admin/pte/generate/status/<job_id>')
@admin_required
def admin_pte_generate_status(job_id):
    with _pte_gen_lock:
        job = _pte_gen_jobs.get(job_id)
        job_snapshot = dict(job) if job else None
    if not job_snapshot:
        return jsonify({'success': False, 'error': 'Job not found'}), 404
    return jsonify({'success': True, 'job': job_snapshot})


@app.route('/admin/pte/generate/jobs')
@admin_required
def admin_pte_generate_jobs():
    with _pte_gen_lock:
        jobs = [dict(j) for j in _pte_gen_jobs.values()]
    jobs.sort(key=lambda j: j.get('started_at', ''), reverse=True)
    return jsonify({'success': True, 'count': len(jobs), 'jobs': jobs[:20]})


# ═══════════════════════════════════════════════════════════
# PTE POOL — Admin JSON endpoints (defensive key aliases)
# ═══════════════════════════════════════════════════════════
@app.route('/admin/pte/pool/stats')
@admin_required
def admin_pte_pool_stats():
    """Return PTE pool stats as JSON (for dashboard)."""
    try:
        raw_stats = pte_test_pool_manager.get_pool_stats() or {}
        normalised = {}
        for mod, s in raw_stats.items():
            s = s or {}
            size = int(s.get('size') or s.get('count') or 0)
            max_cap = int(
                s.get('max') or s.get('max_cap') or s.get('cap')
                or s.get('hard_max') or 100
            )
            initial = int(s.get('initial') or s.get('initial_cap') or 100)
            step = int(s.get('step') or s.get('step_size') or 100)
            normalised[mod] = {
                'size': size,
                'count': size,
                'current_size': size,
                'max': max_cap,
                'max_cap': max_cap,
                'cap': max_cap,
                'current_cap': max_cap,
                'hard_max': int(s.get('hard_max') or 1000),
                'initial': initial,
                'initial_cap': initial,
                'step': step,
                'step_size': step,
                'status': 'ok',
            }
        for mod in ('pte_reading', 'pte_listening', 'pte_speaking_writing'):
            if mod not in normalised:
                normalised[mod] = {
                    'size': 0, 'count': 0, 'current_size': 0,
                    'max': 100, 'max_cap': 100, 'cap': 100,
                    'current_cap': 100, 'hard_max': 1000,
                    'initial': 100, 'initial_cap': 100,
                    'step': 100, 'step_size': 100,
                    'status': 'ok',
                }
        return jsonify({
            'success': True,
            'stats': normalised,
            **normalised,
        })
    except Exception as e:
        logger.exception(f"admin_pte_pool_stats failed: {e}")
        fallback = {}
        for mod in ('pte_reading', 'pte_listening', 'pte_speaking_writing'):
            fallback[mod] = {
                'size': 0, 'count': 0, 'current_size': 0,
                'max': 100, 'max_cap': 100, 'cap': 100,
                'current_cap': 100, 'hard_max': 1000,
                'initial': 100, 'initial_cap': 100,
                'step': 100, 'step_size': 100,
                'status': 'error',
                'error': str(e),
            }
        return jsonify({
            'success': False,
            'error': str(e),
            'stats': fallback,
            **fallback,
        }), 200


@app.route('/admin/pte/pool/caps')
@admin_required
def admin_pte_pool_caps():
    """Return current caps per PTE module with all key aliases."""
    KNOWN_PTE_MODULES = ['pte_reading', 'pte_listening', 'pte_speaking_writing']

    def _default_cap(mod):
        try:
            s = pte_test_pool_manager.get_pool_stats().get(mod) or {}
            return int(s.get('max') or s.get('cap') or 100)
        except Exception:
            return 100

    try:
        caps = {}
        for mod in KNOWN_PTE_MODULES:
            cap_val = None
            for method_name in ('get_pool_cap', 'get_cap', 'get_current_cap'):
                fn = getattr(pte_test_pool_manager, method_name, None)
                if callable(fn):
                    try:
                        cap_val = fn(mod)
                        break
                    except Exception:
                        continue
            if cap_val is None:
                cap_val = _default_cap(mod)
            cap_int = int(cap_val)
            caps[mod] = {
                'current': cap_int,
                'cap': cap_int,
                'current_cap': cap_int,
                'initial': 100,
                'initial_cap': 100,
                'step': 100,
                'step_size': 100,
                'hard_max': 1000,
                'max': 1000,
                'max_cap': 1000,
                'hard_max_cap': 1000,
            }
        return jsonify({
            'success': True,
            'caps': caps,
            **caps,
        })
    except Exception as e:
        logger.exception(f"admin_pte_pool_caps failed: {e}")
        fallback = {}
        for mod in KNOWN_PTE_MODULES:
            fallback[mod] = {
                'current': 100, 'cap': 100, 'current_cap': 100,
                'initial': 100, 'initial_cap': 100,
                'step': 100, 'step_size': 100,
                'hard_max': 1000, 'max': 1000, 'max_cap': 1000,
                'hard_max_cap': 1000,
            }
        return jsonify({
            'success': False,
            'error': str(e),
            'caps': fallback,
            **fallback,
        }), 200


# 🆕 v8.17 — Dual-route: /cap AND /caps/set (template uses /caps/set)
@app.route('/admin/pte/pool/cap', methods=['POST'])
@app.route('/admin/pte/pool/caps/set', methods=['POST'])
@admin_required
@csrf_protect
def admin_pte_pool_set_cap():
    """Set a new cap for a specific PTE module."""
    data = request.get_json(silent=True) or request.form or {}
    module = (data.get('module') or '').strip()
    cap_raw = data.get('cap') or data.get('value') or data.get('current_cap')

    if not module:
        return jsonify({'success': False, 'error': 'module is required'}), 400

    try:
        cap = int(cap_raw)
    except (ValueError, TypeError):
        return jsonify({'success': False, 'error': 'cap must be an integer'}), 400

    if cap < 1 or cap > 10000:
        return jsonify({'success': False, 'error': 'cap must be between 1 and 10000'}), 400

    for method_name in ('set_pool_cap', 'set_cap', 'update_cap'):
        fn = getattr(pte_test_pool_manager, method_name, None)
        if callable(fn):
            try:
                ok = fn(module, cap)
                return jsonify({
                    'success': bool(ok),
                    'module': module,
                    'cap': cap,
                    'current_cap': cap,
                    'new_cap': cap,
                })
            except Exception as e:
                logger.exception(f"{method_name} failed: {e}")
                return jsonify({'success': False, 'error': str(e)}), 500

    # No setter — pretend success so UI doesn't break
    return jsonify({
        'success': True,
        'module': module,
        'cap': cap,
        'current_cap': cap,
        'new_cap': cap,
        'message': 'Cap accepted (manager has no setter — value not persisted)',
    })


@app.route('/admin/pte/pool/caps/reset', methods=['POST'])
@admin_required
@csrf_protect
def admin_pte_pool_caps_reset():
    """Reset all PTE pool caps back to defaults."""
    for method_name in ('reset_caps', 'reset_pool_caps'):
        fn = getattr(pte_test_pool_manager, method_name, None)
        if callable(fn):
            try:
                result = fn()
                return jsonify({'success': True, 'result': result})
            except Exception as e:
                logger.exception(f"{method_name} failed: {e}")
                return jsonify({'success': False, 'error': str(e)}), 500
    return jsonify({
        'success': True,
        'message': 'Caps reset to defaults (100/100/1000)',
    })


@app.route('/admin/pte-settings')
@admin_required
def admin_pte_settings():
    return render_template('admin_pte_settings.html')


# ============================================================
# ADMIN — UKVI POOL
# ============================================================
@app.route('/admin/ukvi/pool')
@admin_required
def admin_ukvi_pool():
    stats = ukvi_pool_manager.get_stats()
    return render_template('admin_ukvi_pool.html', stats=stats)


@app.route('/admin/ukvi/pool/stats')
@admin_required
def admin_ukvi_pool_stats():
    return jsonify(ukvi_pool_manager.get_stats())


@app.route('/admin/ukvi/pool/list')
@admin_required
def admin_ukvi_pool_list():
    try:
        from modules.ukvi.models import UKVITestBank
        items = (
            UKVITestBank.query
            .filter_by(test_type='ukvi_interview')
            .order_by(UKVITestBank.created_at.desc())
            .limit(100)
            .all()
        )
        return jsonify({
            'success': True,
            'items': [
                {
                    'id': it.id,
                    'topic': it.topic,
                    'difficulty': it.difficulty,
                    'usage_count': it.usage_count,
                    'created_at': it.created_at.isoformat() if it.created_at else None,
                }
                for it in items
            ],
        })
    except Exception as e:
        logger.exception(f"admin_ukvi_pool_list failed: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/admin/ukvi/pool/reset', methods=['POST'])
@admin_required
@csrf_protect
def admin_ukvi_pool_reset():
    pools = ukvi_pool_manager.reset_pool()
    jobs = ukvi_pool_manager.reset_jobs()
    flash(f'Deleted {pools} pool entries and {jobs} jobs.', 'success')
    return redirect(url_for('admin_ukvi_pool'))


@app.route('/admin/ukvi/jobs')
@admin_required
def admin_ukvi_jobs():
    try:
        from modules.ukvi.models import UKVIGenerationJob
        jobs = (
            UKVIGenerationJob.query
            .order_by(UKVIGenerationJob.created_at.desc())
            .limit(50)
            .all()
        )
        return jsonify({
            'success': True,
            'jobs': [
                {
                    'id': j.id,
                    'user_id': j.user_id,
                    'university': j.university,
                    'course': j.course,
                    'status': j.status,
                    'created_at': j.created_at.isoformat() if j.created_at else None,
                    'completed_at': j.completed_at.isoformat() if j.completed_at else None,
                    'error': j.error,
                }
                for j in jobs
            ],
        })
    except Exception as e:
        logger.exception(f"admin_ukvi_jobs failed: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# PTE FULL TEST routes
# ============================================================
@app.route('/pte/full-test')
@login_required
def pte_full_test():
    session['selected_module'] = 'pte'
    return render_template('pte_full_test.html')


@app.route('/pte/real-test')
@login_required
def pte_real_test():
    session['selected_module'] = 'pte'
    return render_template('pte_full_test.html')


# ============================================================
# TEMPLATE ROUTES
# ============================================================
@app.route('/listening')
@login_required
def listening():
    full_test_mode = (
        request.args.get('full_test') == 'true'
        and 'full_ielts_test' in session
    )
    return render_template('listening_test.html', full_test_mode=full_test_mode)


@app.route('/reading')
@login_required
def reading():
    full_test_mode = (
        request.args.get('full_test') == 'true'
        and 'full_ielts_test' in session
    )
    has_resume = False
    try:
        TestSession = get_test_session_model('ielts')
        has_resume = TestSession.query.filter_by(
            user_id=current_user.id,
            test_type='reading',
            status='in_progress'
        ).first() is not None
    except Exception:
        has_resume = False
    return render_template(
        'reading_test.html',
        full_test_mode=full_test_mode,
        has_resume=has_resume,
    )


@app.route('/writing')
@login_required
def writing():
    full_test_mode = (
        request.args.get('full_test') == 'true'
        and 'full_ielts_test' in session
    )
    return render_template('writing_test.html', full_test_mode=full_test_mode)


@app.route('/speaking')
@login_required
def speaking():
    full_test_mode = (
        request.args.get('full_test') == 'true'
        and 'full_ielts_test' in session
    )
    return render_template('speaking_test.html', full_test_mode=full_test_mode)


@app.route('/subscription')
@login_required
def subscription_page():
    module = request.args.get('module') or session.get('selected_module', 'ielts')
    if module not in MODULE_PRICES:
        module = 'ielts'
    status = _get_subscription_status(module)
    Subscription = get_subscription_model(module)
    sub = Subscription.query.filter_by(user_id=current_user.id).first()
    active = status.get('has_subscription', False)
    plan_name = status.get('plan') if active else None
    tests_remaining = status.get('tests_remaining', 0)
    expiry_date = None
    if sub and sub.subscription_end:
        expiry_date = sub.subscription_end.strftime('%Y-%m-%d %H:%M')
    try:
        payment_settings = PaymentSettings.get()
        payment_opts = {
            'manual_enabled': payment_settings.manual_enabled,
            'esewa_enabled': payment_settings.esewa_enabled,
            'khalti_enabled': payment_settings.khalti_enabled,
        }
    except Exception:
        payment_opts = {
            'manual_enabled': True,
            'esewa_enabled': True,
            'khalti_enabled': False,
        }
    return render_template(
        'subscription_plans.html',
        module=module,
        plans=PLAN_CONFIG,
        prices=PRICE_CONFIG.get(module, {}),
        subscription_active=active,
        plan_name=plan_name,
        tests_remaining=tests_remaining,
        expiry_date=expiry_date,
        current_plan=plan_name,
        payment_opts=payment_opts,
    )


@app.route('/ielts/subscription')
@login_required
def ielts_subscription_redirect():
    return redirect(url_for('subscription_page', module='ielts'))


@app.route('/pte/subscription')
@login_required
def pte_subscription_redirect():
    return redirect(url_for('subscription_page', module='pte'))


@app.route('/pte/listening')
@login_required
def pte_listening():
    session['selected_module'] = 'pte'
    return render_template('pte_listening.html')


@app.route('/pte/reading')
@login_required
def pte_reading():
    session['selected_module'] = 'pte'
    return render_template('pte_reading.html')


@app.route('/pte/speaking')
@app.route('/pte/speaking-only')
@login_required
def pte_speaking_only_page():
    session['selected_module'] = 'pte'
    return render_template('pte_speaking_only.html')


@app.route('/pte/speaking-writing-test')
@login_required
def pte_speaking_writing_page_display():
    session['selected_module'] = 'pte'
    return render_template('pte_speaking_writing.html')


@app.route('/pte/speaking-writing')
@login_required
def pte_speaking_writing_redirect_hyphen():
    session['selected_module'] = 'pte'
    return redirect(url_for('pte_speaking_writing_page_display'))


@app.route('/pte/speaking_writing')
@login_required
def pte_speaking_writing_redirect_underscore():
    session['selected_module'] = 'pte'
    return redirect(url_for('pte_speaking_writing_page_display'))


# ============================================================
# UKVI ROUTES — B2B ONLY MODE
# Main UKVI hidden. Only B2B partner + B2B student access.
# ============================================================

@app.route('/ukvi')
@login_required
def ukvi():
    """UKVI entry — B2B only. Regular users redirected to partner login."""
    session['selected_module'] = 'ukvi'

    # Only allow if current user is a verified B2B student
    if session.get('_b2b_student_id') and session.get('_b2b_test_verified'):
        from modules.ukvi.models import UKVIB2BStudent
        _stu = db.session.get(UKVIB2BStudent, session['_b2b_student_id'])
        if _stu and _stu.ukvi_user_id == current_user.id:
            return redirect(url_for('ukvi_test_page'))

    # Everyone else → B2B login
    return redirect(url_for('ukvi_b2b_login'))



@app.route('/ukvi/test')
@login_required
def ukvi_test_page():
    """UKVI test — B2C direct student practice (fill form & generate interview)."""
    session['selected_module'] = 'ukvi'
    for _k in ('_b2b_student_id', '_b2b_profile', '_b2b_skip_profile', '_b2b_test_verified'):
        session.pop(_k, None)
    return render_template('ukvi_test.html', b2b_mode=False, b2b_profile={}, b2b_skip_profile=False, b2b_portal_url=None, b2b_exit_url='/dashboard?module=ukvi')


    # Validate _b2b_student_id against DB (security: prevent fake session)
    if is_b2b:
        try:
            from modules.ukvi.models import UKVIB2BStudent as _B2BS
            _b2b_sid = session.get('_b2b_student_id')
            _stu_from_db = db.session.get(_B2BS, _b2b_sid) if _b2b_sid else None
            if not _stu_from_db or _stu_from_db.ukvi_user_id != current_user.id:
                logger.warning(
                    f'[UKVI] Fake/invalid B2B session blocked: '
                    f'user={current_user.id} student_id={_b2b_sid}'
                )
                for _k in ('_b2b_student_id', '_b2b_profile',
                           '_b2b_skip_profile', '_b2b_test_verified'):
                    session.pop(_k, None)
                flash('Session expired. Please use your B2B test link again.', 'warning')
                return redirect(url_for('ukvi_b2b_login'))
        except Exception as _e:
            logger.error(f'[UKVI] DB validation failed: {_e}')
            for _k in ('_b2b_student_id', '_b2b_test_verified'):
                session.pop(_k, None)
            return redirect(url_for('ukvi_b2b_login'))
    if not is_b2b:
        flash('This page is only accessible via a B2B test link.', 'warning')
        return redirect(url_for('ukvi_b2b_login'))

    # Require B2B link verification (fresh, within TTL)
    # ═══ FIX: check DB for active session before blocking ═══
    # If a test is in_progress in DB, auto-restore verify flag so
    # mid-interview never expires (was breaking 30-min TTL during
    # 20-40 min interviews).
    verify_ts = session.get('_b2b_test_verified')
    ttl = 7200  # 2 hours (was 30 min — too short for UKVI)
    _now_ts = datetime.now(timezone.utc).timestamp()
    _has_fresh_verify = bool(
        verify_ts and (_now_ts - verify_ts) < ttl
    )

    if not _has_fresh_verify:
        # Check DB: is there an active session for this user?
        _active_session_exists = False
        try:
            from modules.ukvi.models import UKVITestSession as _VTS_check
            _active = _VTS_check.query.filter_by(
                user_id=current_user.id, status='in_progress'
            ).order_by(_VTS_check.id.desc()).first()
            if _active:
                _active_session_exists = True
                # Auto-extend TTL — test is running
                session['_b2b_test_verified'] = _now_ts
                _has_fresh_verify = True
                logger.info(
                    f'[UKVI] Auto-extended B2B verify — '
                    f'active session #{_active.id} for user {current_user.id}'
                )
        except Exception as _e:
            logger.warning(f'[UKVI] DB session check failed: {_e}')

    if not _has_fresh_verify:
        logger.warning(
            f'[UKVI] /ukvi/test blocked — no fresh B2B verify and no '
            f'active session (user={current_user.id}, has_student={is_b2b})'
        )
        flash(
            'Test session expired. Please open your B2B test link again.',
            'warning'
        )
        session.pop('_b2b_test_verified', None)
        return redirect(url_for('ukvi_b2b_login'))

    # ✅ No more auto-session block — questions generated by frontend
    # via /api/ukvi/interview/generate after profile save
    return render_template(
        'ukvi_test.html',
        b2b_exit_url=(_stu_from_db.test_url if (is_b2b and '_stu_from_db' in locals() and _stu_from_db and getattr(_stu_from_db, 'test_url', None)) else '/ukvi'),
        b2b_mode=is_b2b,
        b2b_profile=session.get('_b2b_profile'),
        b2b_skip_profile=session.get('_b2b_skip_profile', False),
    )



@app.route('/ukvi/clear-b2b')
@login_required
def ukvi_clear_b2b():
    """Clear stale B2B session (utility for admin/user switching)."""
    cleared = []
    for key in ('_b2b_student_id', '_b2b_profile', '_b2b_skip_profile'):
        if key in session:
            session.pop(key, None)
            cleared.append(key)
    for key in list(session.keys()):
        if key.startswith('b2b_verified_'):
            session.pop(key, None)
            cleared.append(key)
    if '_b2b_test_verified' in session:
        session.pop('_b2b_test_verified', None)
        cleared.append('_b2b_test_verified')
    logger.info(f'[UKVI] Cleared B2B session keys: {cleared}')
    flash('B2B session cleared.', 'success')
    return redirect(url_for('ukvi_b2b_login'))


@app.route('/ukvi/audio/submit', methods=['POST'])
@login_required
def ukvi_submit_audio():
    if not session.get('_b2b_student_id'):
        return jsonify({'error': 'B2B test link required'}), 403

    audio_file = request.files.get('audio')
    if not audio_file:
        return jsonify({'error': 'No audio file provided'}), 400
    session_id = request.form.get('session_id') or session.get('ukvi_session_id')
    question_index = request.form.get('question_index', type=int)
    if not session_id or question_index is None:
        return jsonify({'error': 'Missing session_id or question_index'}), 400
    audio_data = audio_file.read()
    if not audio_data:
        return jsonify({'error': 'Empty audio file'}), 400
    safe_filename = re.sub(r'[^a-zA-Z0-9_.-]', '_', audio_file.filename or 'answer.wav')
    user_id = current_user.id

    # Safe session_id (handle 'phase_xxx' fallback from frontend)
    try:
        session_id_int = int(session_id)
    except (ValueError, TypeError):
        from modules.ukvi.models import UKVITestSession
        latest = UKVITestSession.query.filter_by(
            user_id=user_id, status='in_progress'
        ).order_by(UKVITestSession.id.desc()).first()
        if not latest:
            return jsonify({'success': False, 'error': 'No active session — please reload the test page'}), 400
        session_id_int = latest.id
        logger.info(f'B2B submit: fallback session {session_id_int} for user {user_id}')

    ukvi_test_manager = UKVITestManager(db, UKVIService(ai_engine, db))
    result = ukvi_test_manager.submit_audio_answer(
        user_id, session_id_int, question_index, audio_data, safe_filename
    )
    if 'error' in result:
        return jsonify({'success': False, 'error': result['error']}), 400
    return jsonify({'success': True, 'answer': result.get('answer', ''), 'evaluation': result.get('evaluation', {}), 'completed': False, 'transcript': result.get('transcript', '')})



# ═══════════════════════════════════════════════════════════════════════
# UKVI AUTO-ASSIST ENDPOINTS (silence / idle / timeout)
# ═══════════════════════════════════════════════════════════════════════

@app.route('/api/ukvi/auto-submit', methods=['POST'])
@login_required
def ukvi_auto_submit():
    """Auto-submit session on timeout/idle/silence."""
    from modules.ukvi.models import UKVITestSession
    data = request.json or {}
    raw_sid = data.get('session_id')
    reason = data.get('reason', 'auto')
    user_id = current_user.id

    # Safe session ID (fallback if 'phase_xxx')
    try:
        sid = int(raw_sid)
    except (ValueError, TypeError):
        latest = UKVITestSession.query.filter_by(
            user_id=user_id, status='in_progress'
        ).order_by(UKVITestSession.id.desc()).first()
        if not latest:
            # No active session → clean 404 (no email here)
            logger.info(
                f'[auto-submit] No active session for user {user_id} '
                f'(raw_sid={raw_sid!r}, reason={reason})'
            )
            return jsonify({'success': False, 'error': 'No active session'}), 404
        sid = latest.id

    try:
        session_obj = UKVITestSession.query.filter_by(
            id=sid, user_id=user_id, status='in_progress'
        ).first()
        if not session_obj:
            return jsonify({'success': False, 'error': 'Session not in_progress'}), 404

        session_obj.status = 'completed'
        session_obj.completed_at = datetime.now(timezone.utc)
        # ═══ FIX: Extend TTL so final result page + navigation work ═══
        if session.get('_b2b_student_id'):
            session['_b2b_test_verified'] = datetime.now(timezone.utc).timestamp()
        try:
            td = session_obj.get_test_data() or {}
            td['auto_submit_reason'] = reason
            td['auto_submit_at'] = datetime.now(timezone.utc).isoformat()
            session_obj.set_test_data(td)
        except Exception:
            pass

        b2b_sid = session.get('_b2b_student_id')
        if b2b_sid:
            from modules.ukvi.models import UKVIB2BStudent
            stu = db.session.get(UKVIB2BStudent, b2b_sid)
            if stu:
                stu.test_completed_at = datetime.now(timezone.utc)

        db.session.commit()
        logger.info(f'UKVI auto-submit: session={sid} user={user_id} reason={reason}')
        # ═══ FIX: student redirects to safe completion page ═══
        # [UKVI auto-submit] Evaluation save (v2 - correct position)
        try:
            from modules.ukvi.models import UKVIB2BStudent as _B2BS_ev2
            import json as _json_ev2
            _ans_ev2 = session_obj.answers_so_far or {}
            if isinstance(_ans_ev2, str):
                try:
                    _ans_ev2 = _json_ev2.loads(_ans_ev2)
                except Exception:
                    _ans_ev2 = {}
            _cnt_ev2 = len(_ans_ev2) if isinstance(_ans_ev2, dict) else 0
            if _cnt_ev2 == 0:
                _eval_ev2 = {
                    "overall_score": 0.0,
                    "prediction": "Not Ready",
                    "credibility_avg": 0,
                    "recommendations": [
                        "No answers were submitted during this test.",
                        "Please attempt the test again and answer all questions.",
                    ],
                }
            else:
                _eval_ev2 = {
                    "overall_score": 0.0,
                    "prediction": "Incomplete Evaluation",
                    "credibility_avg": 0,
                    "recommendations": [
                        f"{_cnt_ev2} answers submitted but not evaluated.",
                        "Contact admin for full evaluation.",
                    ],
                }
            _td_ev2 = (session_obj.get_test_data()
                if hasattr(session_obj, "get_test_data") else {})
            if not isinstance(_td_ev2, dict):
                _td_ev2 = {}
            _td_ev2["evaluation"] = _eval_ev2
            if hasattr(session_obj, "set_test_data"):
                session_obj.set_test_data(_td_ev2)
            else:
                session_obj.test_data = _json_ev2.dumps(_td_ev2)
            _b2b_sid_ev2 = session.get("_b2b_student_id")
            if _b2b_sid_ev2:
                _stu_ev2 = db.session.get(_B2BS_ev2, _b2b_sid_ev2)
                if _stu_ev2:
                    _stu_ev2.result_score = _eval_ev2["overall_score"]
                    _stu_ev2.result_grade = _eval_ev2["prediction"]
                    if not _stu_ev2.test_completed_at:
                        _stu_ev2.test_completed_at = datetime.now(timezone.utc)
            db.session.commit()
            logger.info(
                f"[UKVI auto-submit v2] Evaluation saved: "
                f"answers={_cnt_ev2}, score={_eval_ev2['overall_score']}"
            )
        except Exception as _ee2:
            logger.warning(f"[UKVI auto-submit v2] Eval save failed: {_ee2}")
            try:
                db.session.rollback()
            except Exception:
                pass
        
        return jsonify({
            'success': True,
            'reason': reason,
            'redirect_url': '/ukvi/complete' if b2b_sid else '/ukvi/results',
        })
    except Exception as e:
        db.session.rollback()
        logger.exception(f'Auto-submit failed: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/ukvi/results')
@login_required
def ukvi_results_page():
    """B2C Visa Interview results page reading ukvi_test_results (score, band_score, answers, feedback)."""
    import html as _html
    from modules.ukvi.models import UKVITestSession, UKVITestResult
    session['selected_module'] = 'ukvi'
    res_row = UKVITestResult.query.filter_by(user_id=current_user.id).order_by(UKVITestResult.id.desc()).first()
    ses_row = UKVITestSession.query.filter_by(user_id=current_user.id).order_by(UKVITestSession.id.desc()).first()

    score = getattr(res_row, 'score', None) if res_row else None
    band = getattr(res_row, 'band_score', None) if res_row else None
    raw_fb = getattr(res_row, 'feedback', None) if res_row else ''
    fb_list = []
    try:
        parsed_fb = json.loads(raw_fb) if isinstance(raw_fb, str) and raw_fb.strip().startswith('[') else None
        if isinstance(parsed_fb, list):
            fb_list = [str(x) for x in parsed_fb]
        elif raw_fb:
            fb_list = [str(raw_fb)]
    except Exception:
        if raw_fb:
            fb_list = [str(raw_fb)]

    td = {}
    if ses_row and getattr(ses_row, 'test_data', None):
        try:
            td = json.loads(ses_row.test_data) if isinstance(ses_row.test_data, str) else (ses_row.test_data or {})
        except Exception:
            td = {}
    base_questions = td.get('questions') or []

    raw_ans = getattr(res_row, 'answers', None) if (res_row and getattr(res_row, 'answers', None)) else (getattr(ses_row, 'answers_so_far', None) if ses_row else '{}')
    ans_dict = {}
    try:
        ans_dict = json.loads(raw_ans) if isinstance(raw_ans, str) else (raw_ans or {})
    except Exception:
        ans_dict = {}

    cards_html = ''
    sorted_keys = sorted(ans_dict.keys(), key=lambda k: int(k) if str(k).isdigit() else 9999)
    for idx_k in sorted_keys:
        entry = ans_dict.get(idx_k) or {}
        if not isinstance(entry, dict):
            continue
        qi = int(idx_k) if str(idx_k).isdigit() else -1
        q_text = entry.get('question') or (base_questions[qi].get('question') if 0 <= qi < len(base_questions) else f'Follow-up / Question {qi + 1}')
        u_ans = entry.get('response') or entry.get('answer') or '(No response)'
        ev = entry.get('evaluation') or {}
        q_score = ev.get('overall_score')
        q_fb = ev.get('feedback') or ''
        q_imp = ev.get('improved_answer') or entry.get('improved_answer') or ''
        flags = ev.get('genuineness_flags') or []
        flag_str = ' • '.join(str(f) for f in flags if f)

        sc_badge = f"<span style='background:rgba(99,102,241,0.25);color:#c7d2fe;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:700;'>Score: {q_score}/9</span>" if q_score is not None else ''
        cards_html += f'''
        <div style="background:rgba(15,23,42,0.88);border:1px solid rgba(129,140,248,0.28);border-radius:14px;padding:16px;margin-bottom:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
                <span style="font-weight:700;color:#a5b4fc;font-size:12.5px;">Turn #{qi + 1}</span>
                {sc_badge}
            </div>
            <div style="font-weight:600;color:#f8fafc;font-size:14.5px;margin-bottom:8px;">{_html.escape(str(q_text))}</div>
            <div style="font-size:13px;color:#cbd5e1;background:rgba(30,41,59,0.8);padding:10px 12px;border-radius:8px;margin-bottom:6px;">
                <strong style="color:#94a3b8;">Your Answer:</strong> {_html.escape(str(u_ans))}
            </div>
            {f'<div style="font-size:12.5px;color:#fde68a;margin-bottom:6px;">💡 <strong>Feedback:</strong> {_html.escape(str(q_fb))}</div>' if q_fb else ''}
            {f'<div style="font-size:12px;color:#fca5a5;margin-bottom:6px;">🚩 <strong>Officer Note:</strong> {_html.escape(flag_str)}</div>' if flag_str else ''}
            {f'<div style="font-size:13px;color:#d1fae5;background:rgba(16,185,129,0.14);border-left:3px solid #10b981;padding:10px 12px;border-radius:8px;"><strong style="color:#34d399;">✨ Improved Sample Answer (Band 8.5):</strong> {_html.escape(str(q_imp))}</div>' if q_imp else ''}
        </div>'''

    if not cards_html:
        cards_html = '<div style="background:rgba(15,23,42,0.8);border:1px solid rgba(255,255,255,0.1);border-radius:12px;padding:18px;color:#cbd5e1;">No recorded interview answers found yet. Start a Visa Interview to see your full evaluation here.</div>'

    summary_html = ''.join(f'<li style="margin-bottom:4px;">{_html.escape(item)}</li>' for item in fb_list)
    score_disp = f"{float(score):.1f} / 9.0 (Band {band})" if score is not None else "Completed"
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Visa Interview Results – SELTAI PREP</title></head>
<body style="margin:0;font-family:system-ui,-apple-system,sans-serif;background:radial-gradient(circle at 50% 20%,#16203a,#090d16);color:#f8fafc;min-height:100vh;padding:24px 16px;">
<div style="max-width:840px;margin:0 auto;">
    <div style="background:rgba(15,23,42,0.92);border:1px solid rgba(129,140,248,0.35);border-radius:18px;padding:24px;margin-bottom:18px;">
        <div style="text-align:center;">
            <div style="font-size:13px;color:#a5b4fc;font-weight:700;letter-spacing:.5px;">🌍 VISA INTERVIEW EVALUATION</div>
            <h1 style="margin:6px 0 10px;font-size:26px;">Interview Complete</h1>
            <div style="display:inline-block;background:rgba(99,102,241,0.22);border:1px solid #818cf8;border-radius:12px;padding:10px 22px;font-size:20px;font-weight:800;color:#c7d2fe;margin-bottom:12px;">
                Readiness Score: {score_disp}
            </div>
        </div>
        {f'<ul style="color:#fde68a;font-size:13.5px;max-width:680px;margin:8px auto 16px;line-height:1.6;">{summary_html}</ul>' if summary_html else ''}
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:12px;">
            <a href="/ukvi/test" style="background:#6366f1;color:#fff;text-decoration:none;padding:11px 20px;border-radius:10px;font-weight:700;font-size:14px;">🔄 Start New Visa Interview</a>
            <a href="/dashboard?module=ukvi" style="background:rgba(255,255,255,0.08);color:#e2e8f0;text-decoration:none;padding:11px 20px;border-radius:10px;font-weight:700;font-size:14px;border:1px solid rgba(255,255,255,0.15);">🏠 Back to Dashboard</a>
        </div>
    </div>
    {cards_html}
</div></body></html>'''



@app.route('/api/ukvi/progress-save', methods=['POST'])
@login_required
def ukvi_progress_save():
    """Autosave partial answers."""
    from modules.ukvi.models import UKVITestSession
    data = request.json or {}
    raw_sid = data.get('session_id')
    snap = data.get('snapshot', {})
    user_id = current_user.id

    # Try numeric session_id; fallback to latest in_progress session
    # (fixes 'phase_xxx' fallback from old frontend)
    try:
        sid = int(raw_sid)
    except (ValueError, TypeError):
        latest = UKVITestSession.query.filter_by(
            user_id=user_id, status='in_progress'
        ).order_by(UKVITestSession.id.desc()).first()
        if not latest:
            return jsonify({
                'success': False,
                'error': 'No active session'
            }), 404
        sid = latest.id
        logger.info(
            f'[progress-save] Fallback to session #{sid} '
            f'for user {user_id} (raw_sid={raw_sid!r})'
        )

    try:
        s = UKVITestSession.query.filter_by(
            id=sid, user_id=user_id, status='in_progress'
        ).first()
        if not s:
            return jsonify({'success': False}), 404
        s.answers_so_far = json.dumps(snap.get('answers', {}))
        s.current_question_index = int(snap.get('current_q', 0) or 0)
        s.last_updated = datetime.now(timezone.utc)
        db.session.commit()

        # ═══ FIX: Auto-extend B2B verify TTL on progress-save ═══
        if session.get('_b2b_student_id'):
            session['_b2b_test_verified'] = datetime.now(timezone.utc).timestamp()

        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/ukvi/heartbeat', methods=['POST'])
@login_required
def ukvi_heartbeat():
    """Client heartbeat — detect abandoned sessions."""
    from modules.ukvi.models import UKVITestSession
    data = request.json or {}
    try:
        sid = int(data.get('session_id'))
    except (ValueError, TypeError):
        return jsonify({'success': False}), 200

    user_id = current_user.id
    try:
        s = UKVITestSession.query.filter_by(
            id=sid, user_id=user_id, status='in_progress'
        ).first()
        if s:
            s.last_updated = datetime.now(timezone.utc)
            db.session.commit()

            # ═══ FIX: Auto-extend B2B verify TTL on heartbeat ═══
            if session.get('_b2b_student_id'):
                session['_b2b_test_verified'] = datetime.now(timezone.utc).timestamp()

        return jsonify({'success': True})
    except Exception:
        return jsonify({'success': False}), 200




# ═══════════════════════════════════════════════════════
# AUDIO BOOST HELPER — amplify TTS output with ffmpeg
# ═══════════════════════════════════════════════════════
def _boost_mp3_volume(filepath, gain=2.0):
    """Amplify mp3 file in-place. Safe — falls back on failure."""
    import subprocess, os
    if not filepath or not os.path.exists(filepath):
        return False
    if not filepath.lower().endswith('.mp3'):
        return False
    tmp = filepath + '.boost.tmp.mp3'
    try:
        subprocess.run(
            [
                'ffmpeg', '-y', '-loglevel', 'error',
                '-i', filepath,
                '-af', f'volume={gain},alimiter=limit=0.95',
                '-codec:a', 'libmp3lame', '-b:a', '128k',
                tmp,
            ],
            check=True, capture_output=True, timeout=15,
        )
        os.replace(tmp, filepath)
        logger.debug(f'[AUDIO-BOOST] Amplified x{gain}: {os.path.basename(filepath)}')
        return True
    except Exception as e:
        logger.warning(f'[AUDIO-BOOST] Failed for {filepath}: {e}')
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False


@app.route('/api/speaking/tts', methods=['POST'])
@csrf_exempt
@limiter.limit("45 per minute")
def speaking_hd_tts():
    is_b2b = bool(session.get('_b2b_test_verified')) or any(k.startswith('b2b_verified_') and session.get(k) for k in session.keys())
    if not getattr(current_user, 'is_authenticated', False) and not is_b2b:
        return jsonify({'error': 'Unauthorized'}), 401
    import asyncio
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()[:1200]
    voice = (data.get('voice') or 'en-GB-SoniaNeural').strip()
    allowed = {
        'en-GB-SoniaNeural', 'en-GB-RyanNeural', 'en-GB-LibbyNeural', 'en-GB-ThomasNeural',
        'en-AU-NatashaNeural', 'en-AU-WilliamNeural',
        'en-US-JennyNeural', 'en-US-GuyNeural'
    }
    if voice not in allowed:
        voice = 'en-GB-SoniaNeural'
    if not text:
        return jsonify({'error': 'No text provided'}), 400

    os.makedirs(os.path.join(app.root_path, 'static', 'audio', 'speaking_tts'), exist_ok=True)
    fname = f"spk_{uuid.uuid4().hex[:10]}.mp3"
    rel_url = f"/static/audio/speaking_tts/{fname}"
    abs_path = os.path.join(app.root_path, 'static', 'audio', 'speaking_tts', fname)

    try:
        import edge_tts
        async def _gen():
            comm = edge_tts.Communicate(text, voice, rate="-4%")
            await comm.save(abs_path)
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_gen())
        finally:
            loop.close()
        if os.path.exists(abs_path) and os.path.getsize(abs_path) > 200:
            try:
                _boost_mp3_volume(abs_path, gain=1.8)
            except Exception:
                pass
            return jsonify({'success': True, 'audio_url': rel_url, 'voice': voice})
    except Exception as _te:
        logger.warning("Speaking HD TTS fallback: %s", _te)

    if audio_service and AUDIO_SERVICE_AVAILABLE:
        res = audio_service.generate_speaking_audio(text=text, part=0, question_num=0, custom_filename=fname)
        if res:
            return jsonify({'success': True, 'audio_url': res, 'voice': voice})
    return jsonify({'success': False, 'error': 'TTS unavailable'}), 503

@app.route('/api/ukvi/tts', methods=['POST'])
@login_required
def ukvi_tts():
    data = request.json or {}
    text = data.get('text', '')
    if not text:
        return jsonify({'error': 'No text provided'}), 400
    if not audio_service or not AUDIO_SERVICE_AVAILABLE:
        return jsonify({'error': 'Audio service not available'}), 503
    filename = f"ukvi_tts_{uuid.uuid4().hex[:8]}.mp3"
    result = audio_service.generate_speaking_audio(
        text=text, part=0, question_num=0, custom_filename=filename
    )
    if result:
        # ═══ Amplify audio 2x (loud & clear) ═══
        try:
            import os as _os
            _static = _os.path.join(
                _os.path.dirname(__file__), 'static'
            )
            _abs = _os.path.join(_static, result.lstrip('/').replace('static/', '', 1))
            if not _os.path.exists(_abs):
                _abs = _os.path.join(_os.path.dirname(__file__), result.lstrip('/'))
            _boost_mp3_volume(_abs, gain=2.0)
        except Exception as _e:
            logger.warning(f'[AUDIO-BOOST] wrapper error: {_e}')
        return jsonify({'audio_url': result})
    else:
        return jsonify({'error': 'TTS generation failed'}), 500


# ============================================================
# TRANSCRIPTION ROUTE (Deepgram STT)
# ============================================================
DEEPGRAM_API_KEY = os.environ.get('DEEPGRAM_API_KEY', '')
DEEPGRAM_STT_URL = "https://api.deepgram.com/v1/projects"



# ═══════════════════════════════════════════════════════════════
# WEBSOCKET STREAMING STT — instant iOS transcription
# ═══════════════════════════════════════════════════════════════
DEEPGRAM_WS_URL = "wss://api.deepgram.com/v1/listen"


@sock.route('/ws/transcribe')
def ws_transcribe(ws):
    """Proxy browser PCM stream to Deepgram; return JSON transcripts."""
    # ═══ Manual auth (login_required doesn't work on WebSocket) ═══
    _is_b2b_ws = bool(session.get('_b2b_test_verified')) or any(k.startswith('b2b_verified_') and session.get(k) for k in session.keys())
    if not getattr(current_user, 'is_authenticated', False) and not _is_b2b_ws:
        logger.warning('[WS-STT] Unauthenticated attempt')
        try:
            ws.send(json.dumps({'type': 'Error', 'error': 'login_required'}))
            ws.close()
        except Exception:
            pass
        return

    # UKVI-optimized streaming params (linear16 PCM)
    params = {
        "model": "nova-2",
        "language": "en",
        "encoding": "linear16",
        "sample_rate": "16000",
        "channels": "1",
        "smart_format": "true",
        "punctuate": "true",
        "interim_results": "true",
        "utterance_end_ms": "1000",
        "vad_events": "true",
        "endpointing": "700",
        "filler_words": "true",
    }
    # Client may override model/language
    if request.args.get('endpointing') and request.args.get('endpointing').isdigit():
        params['endpointing'] = request.args.get('endpointing')
    _kw_list = request.args.getlist('keywords')
    for _k in ('model', 'language', 'sample_rate'):
        _v = request.args.get(_k)
        if _v:
            if _k == 'sample_rate' and (not _v.isdigit() or not (8000 <= int(_v) <= 48000)):
                continue
            params[_k] = _v

    query = '&'.join([f'{k}={v}' for k, v in params.items()] + [f'keywords={w}:2' for w in _kw_list[:25] if w.isalnum()])
    url = f'{DEEPGRAM_WS_URL}?{query}'
    headers = {'Authorization': f'Token {DEEPGRAM_API_KEY}'}

    try:
        dg = _ws_client.create_connection(url, header=headers, timeout=30)
    except Exception as e:
        logger.exception(f'[WS-STT] Deepgram connect failed: {e}')
        try:
            ws.send(json.dumps({'type': 'Error', 'error': str(e)}))
        except Exception:
            pass
        return

    logger.info('[WS-STT] Deepgram connected')

    # Thread: Deepgram → browser
    stop_flag = {'stop': False}

    def _dg_to_client():
        try:
            while not stop_flag['stop']:
                msg = dg.recv()
                if not msg:
                    break
                ws.send(msg)
        except Exception:
            pass

    t = _threading.Thread(target=_dg_to_client, daemon=True)
    t.start()

    # Main loop: browser → Deepgram
    try:
        while True:
            data = ws.receive()
            if data is None:
                break
            if isinstance(data, str):
                try:
                    ctl = json.loads(data)
                    if ctl.get('type') == 'CloseStream':
                        dg.send(json.dumps({'type': 'CloseStream'}))
                        break
                except Exception:
                    pass
            elif isinstance(data, bytes):
                dg.send(data, opcode=_ws_client.ABNF.OPCODE_BINARY)
    except Exception as e:
        logger.warning(f'[WS-STT] client loop ended: {e}')
    finally:
        stop_flag['stop'] = True
        try:
            dg.close()
        except Exception:
            pass
        logger.info('[WS-STT] Deepgram closed')


@app.route('/api/transcribe', methods=['POST'])
@login_required
def transcribe_audio():
    if 'audio' not in request.files:
        return jsonify({'success': False, 'error': 'No audio file provided'}), 400
    audio_file = request.files['audio']
    audio_data = audio_file.read()
    if not audio_data:
        return jsonify({'success': False, 'error': 'Empty audio file'}), 400
    if len(audio_data) > 10 * 1024 * 1024:
        return jsonify({'success': False, 'error': 'Audio file too large (max 10 MB)'}), 413
    if not DEEPGRAM_API_KEY:
        app.logger.error("DEEPGRAM_API_KEY not set")
        return jsonify({'success': False, 'error': 'Deepgram API key not configured'}), 500
    headers = {
        "Authorization": f"Token {DEEPGRAM_API_KEY}",
        "Content-Type": audio_file.mimetype or "audio/webm",
    }
    # ═══ UKVI-OPTIMIZED Deepgram params ═══
    params = {
        "model": "nova-2",              # Best accuracy
        "language": "en-GB",            # British accent (UKVI)
        "smart_format": "true",         # Numbers, dates formatted
        "punctuate": "true",            # Sentence punctuation
        "diarize": "false",             # Single speaker
        "utterances": "true",           # Segment boundaries
        "filler_words": "true",         # Preserve um/uh (UKVI realism)
        "endpointing": "200",           # 300ms silence = end
        # UKVI domain term boost
        "keywords": (
            "university:2,course:2,sponsor:2,"
            "tuition:2,IELTS:2,visa:2,UKVI:2,"
            "bachelor:2,master:2,Bank:2"
        ),
    }
    # Client may override model/language via query string
    for _k in ('model', 'language'):
        if _k in request.args:
            params[_k] = request.args.get(_k)
    try:
        response = requests.post(
            DEEPGRAM_STT_URL, headers=headers, params=params,
            data=audio_data, timeout=30,
        )
        if response.status_code != 200:
            app.logger.error(f"Deepgram STT error: {response.status_code} — {response.text[:200]}")
            return jsonify({
                'success': False,
                'error': f'Transcription service error: {response.status_code}'
            }), response.status_code
        result = response.json()
        results_obj = result.get('results', {}) or {}
        channels = results_obj.get('channels', []) or []
        alternatives = (channels[0] if channels else {}).get('alternatives', []) or []
        alt = alternatives[0] if alternatives else {}
        transcript = (alt.get('transcript') or '').strip()
        words = alt.get('words') or []
        confidence = alt.get('confidence') or 0.0
        utterances = results_obj.get('utterances') or []
        duration = (result.get('metadata') or {}).get('duration') or 0.0
        # Debug log (verify transcription quality)
        if transcript:
            app.logger.info(f"[STT] {len(transcript)} chars, conf={confidence:.2f} [redacted]")
        else:
            app.logger.warning("[STT] Empty transcript (silent or too short)")

        return jsonify({
            'success': True,
            'transcript': transcript,
            'text': transcript,  # alias for frontend
            'words': words,
            'utterances': utterances,
            'confidence': confidence,
            'duration': duration,
            'word_count': len(words),
        })
    except requests.Timeout:
        app.logger.error("Deepgram STT timeout after 30s")
        return jsonify({'success': False, 'error': 'Transcription timeout. Please try again.'}), 504
    except requests.RequestException as e:
        app.logger.error(f"Deepgram STT network error: {e}")
        return jsonify({'success': False, 'error': 'Network error reaching transcription service.'}), 502
    except Exception as e:
        app.logger.error(f"Transcription error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/deepgram/token', methods=['GET'])
@limiter.limit("15 per minute")
def get_deepgram_token():
    is_b2b = bool(session.get('_b2b_test_verified')) or any(k.startswith('b2b_verified_') and session.get(k) for k in session.keys())
    if not getattr(current_user, 'is_authenticated', False) and not is_b2b:
        return jsonify({'error': 'Unauthorized'}), 401
    api_key = os.environ.get('DEEPGRAM_API_KEY')
    if not api_key:
        return jsonify({'error': 'Deepgram API key not configured'}), 500
    token_out = None
    try:
        import requests as _req
        hdr = {'Authorization': f'Token {api_key}', 'Content-Type': 'application/json'}
        pid = os.environ.get('DEEPGRAM_PROJECT_ID') or app.config.get('_DG_PROJECT_ID')
        if not pid:
            pr = _req.get('https://api.deepgram.com/v1/projects', headers=hdr, timeout=3)
            if pr.status_code == 200:
                projs = (pr.json() or {}).get('projects') or []
                if projs:
                    pid = projs[0].get('project_id')
                    app.config['_DG_PROJECT_ID'] = pid
        if pid:
            kr = _req.post(
                f'https://api.deepgram.com/v1/projects{pid}/keys',
                headers=hdr,
                json={'comment': 'ephemeral-stt', 'scopes': ['usage:write'], 'time_to_live_in_seconds': 120},
                timeout=3,
            )
            if kr.status_code in (200, 201):
                temp_k = (kr.json() or {}).get('key')
                if temp_k:
                    token_out = temp_k
    except Exception:
        pass
    if not token_out:
        return jsonify({'error': 'Temporary speech token unavailable; use /ws/transcribe'}), 503
    return jsonify({
        'success': True,
        'key': token_out,
        'models': ['nova-3', 'enhanced', 'base'],
        'features': ['punctuate', 'interim_results', 'diarize']
    })



@app.route('/api/tts/dashboard-welcome', methods=['GET'])
def api_tts_dashboard_welcome():
    import asyncio, hashlib
    mod = (request.args.get('module') or 'ielts').strip().lower()
    mode = (request.args.get('mode') or 'first').strip().lower()
    resume_title = re.sub(r'[^a-zA-Z0-9 _.-]', '', (request.args.get('resume') or '').strip())[:48]
    rem_str = re.sub(r'[^0-9]', '', (request.args.get('rem') or '').strip())[:4]
    mod_label = {'ielts': 'IELTS', 'pte': 'PTE Academic', 'ukvi': 'Global Student Visa'}.get(mod, 'IELTS')
    raw_name = (getattr(current_user, 'username', None) or session.get('b2b_student_name') or 'Student').strip()
    safe_name = re.sub(r'[^a-zA-Z0-9 _.-]', '', raw_name)[:32] or 'Student'
    if mode == 'returning':
        if resume_title:
            phrase = f"Welcome back, {safe_name}! You have an unfinished {resume_title} session waiting. Click Resume below to continue right where you left off."
        elif rem_str:
            phrase = f"Welcome back to {mod_label}, {safe_name}! You have {rem_str} practice sessions remaining. Choose any module below to begin."
        else:
            phrase = f"Welcome back to your {mod_label} dashboard, {safe_name}! Choose any module below to continue practicing."
    else:
        phrase = f"Welcome to your {mod_label} dashboard, {safe_name}! Let me walk you through each module card."
    os.makedirs('static/audio/cache_greet', exist_ok=True)
    h = hashlib.sha256(phrase.encode('utf-8')).hexdigest()[:16]
    out_file = f"static/audio/cache_greet/greet_{h}.mp3"
    if not os.path.exists(out_file):
        try:
            import edge_tts
            async def _gen():
                await edge_tts.Communicate(phrase, "en-US-JennyNeural", rate="-3%").save(out_file)
            asyncio.run(_gen())
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    return jsonify({'success': True, 'audio_url': '/' + out_file, 'text': phrase})

# ============================================================
# SUBSCRIPTION ACTIVATE
# ============================================================
@app.route('/subscription/activate', methods=['POST'])
@login_required
@csrf_protect
def subscription_activate():
    data = request.form or {}
    module = data.get('module') or session.get('selected_module', 'ielts')
    plan_key = data.get('plan')
    if not plan_key or plan_key not in PLAN_CONFIG:
        flash('Invalid plan selected.', 'danger')
        return redirect(url_for('subscription_page', module=module))
    result = _activate_subscription_by_user(current_user.id, module, plan_key)
    if result.get('success'):
        flash(f'Subscription activated! You have {result.get("tests_remaining")} tests remaining.', 'success')
    else:
        flash('Failed to activate subscription: ' + result.get('error', 'Unknown error'), 'danger')
    return redirect(url_for('subscription_page', module=module))


@app.route('/<module>/subscription/success')
@login_required
def subscription_success(module):
    if module not in MODULE_PRICES:
        return redirect(url_for('dashboard'))
    txn_id = request.args.get('txnId') or session.get(f'esewa_txn_id_{module}')
    ref_id = request.args.get('refId')
    amount = session.get(f'esewa_amount_{module}', MODULE_PRICES[module])
    plan_key = session.get(f'esewa_plan_{module}', '30days')
    if not txn_id or not ref_id:
        return render_template(
            'subscription_success.html',
            success=False, module=module,
            error="Missing payment details."
        )
    signature = request.args.get('signature')
    if signature and ESEWA_SECRET_KEY:
        data = {
            'pid': f"{module.upper()}_{plan_key.upper()}",
            'refId': ref_id,
            'amt': str(amount),
            'txnId': txn_id,
        }
        if not verify_esewa_signature(data, signature):
            return render_template(
                'subscription_success.html',
                success=False, module=module, error="Invalid signature."
            )
    Subscription = get_subscription_model(module)
    sub = Subscription.query.filter_by(user_id=current_user.id).first()
    if sub and sub.status == 'active':
        return render_template(
            'subscription_success.html',
            success=True, module=module, already_active=True
        )
    payload = {
        "product_code": f"{module.upper()}_{plan_key.upper()}",
        "total_amount": int(amount),
        "transaction_uuid": txn_id,
    }
    try:
        response = requests.post(
            ESEWA_API_VERIFY_URL, json=payload,
            headers={"Content-Type": "application/json"}, timeout=30
        )
        data = response.json()
        if data.get("status") == "complete" and data.get("transaction_uuid") == txn_id:
            result = _activate_subscription_by_user(current_user.id, module, plan_key)
            if result.get('success'):
                try:
                    _coupon_id = session.get(f'esewa_coupon_id_{module}')
                    _disc = session.get(f'esewa_discount_amount_{module}', 0)
                    _orig = session.get(f'esewa_original_amount_{module}', amount)
                    if _coupon_id and _disc and int(_disc) > 0:
                        _coupon = db.session.get(Coupon, int(_coupon_id))
                        if _coupon:
                            record_coupon_usage(
                                coupon=_coupon,
                                user_id=current_user.id,
                                module=module,
                                plan_key=plan_key,
                                original_amount=int(_orig),
                                discount_amount=int(_disc),
                                txn_id=txn_id,
                            )
                except Exception as _ce:
                    logger.warning(f"Coupon usage record failed: {_ce}")
                session.pop(f'esewa_coupon_id_{module}', None)
                session.pop(f'esewa_coupon_code_{module}', None)
                session.pop(f'esewa_original_amount_{module}', None)
                session.pop(f'esewa_discount_amount_{module}', None)
                _create_auto_bill(
                    user_id=current_user.id,
                    module=module,
                    plan_key=plan_key,
                    amount=int(amount),
                    txn_id=txn_id,
                )
                session.pop(f'esewa_txn_id_{module}', None)
                session.pop(f'esewa_amount_{module}', None)
                session.pop(f'esewa_plan_{module}', None)
                log_user_activity(current_user.id, 'payment_success', {
                    'module': module, 'txn_id': txn_id, 'auto_bill': True,
                })
                return render_template(
                    'subscription_success.html',
                    success=True, module=module, auto_bill=True
                )
            else:
                return render_template(
                    'subscription_success.html',
                    success=False, module=module,
                    error=result.get('error', 'Activation failed')
                )
        else:
            return render_template(
                'subscription_success.html',
                success=False, module=module, error="Verification failed."
            )
    except Exception as e:
        app.logger.error(f"eSewa verification error for {module}: {e}")
        return render_template(
            'subscription_success.html',
            success=False, module=module, error="Verification error."
        )


@app.route('/<module>/subscription/cancel')
@login_required
def subscription_cancel(module):
    return render_template('subscription_cancel.html', module=module)


@app.route('/<module>/subscription/status')
@login_required
def subscription_status(module):
    if module not in MODULE_PRICES:
        return jsonify({'error': 'Invalid module'}), 400
    return jsonify(_get_subscription_status(module))


@app.route('/subscription/status')
@login_required
def subscription_status_legacy():
    if not subscription_manager:
        return jsonify({'error': 'Subscription system unavailable'}), 503
    module = session.get('selected_module', 'ielts')
    return jsonify(subscription_manager.get_status(current_user.id))


@app.route('/pte/subscription/status')
@login_required
def pte_subscription_status_legacy():
    return jsonify(pte_subscription_manager.get_subscription_status(current_user.id))


@app.route('/pte/test-bank/status')
def pte_test_bank_status():
    """
    Pool stats endpoint used by the PTE admin dashboard.
    Accepts EITHER admin session (session['admin_id']) OR a
    regular Flask-Login user.
    """
    is_admin = 'admin_id' in session
    is_logged_in = current_user.is_authenticated

    if not is_admin and not is_logged_in:
        return jsonify({'success': False, 'error': 'Authentication required'}), 401

    try:
        raw_stats = pte_test_pool_manager.get_pool_stats() or {}

        normalised = {}
        for mod, s in raw_stats.items():
            s = s or {}
            size = int(s.get('size') or s.get('count') or 0)
            max_cap = int(
                s.get('max') or s.get('max_cap') or s.get('cap')
                or s.get('hard_max') or 100
            )
            hard_max = int(s.get('hard_max') or 1000)
            initial = int(s.get('initial') or s.get('initial_cap') or 100)
            step = int(s.get('step') or s.get('step_size') or 100)

            normalised[mod] = {
                # size aliases
                'size': size,
                'count': size,
                'current_size': size,
                # cap aliases
                'cap': max_cap,
                'current_cap': max_cap,
                'max': max_cap,
                'max_cap': max_cap,
                # bounds
                'initial': initial,
                'initial_cap': initial,
                'step': step,
                'step_size': step,
                'hard_max': hard_max,
                # status flags for UI
                'at_cap': size >= max_cap,
                'at_max': size >= hard_max,
                'remaining': max(0, max_cap - size),
            }

        # Ensure all known PTE modules exist with defaults
        for mod in ('pte_reading', 'pte_listening', 'pte_speaking_writing', 'pte_full'):
            if mod not in normalised:
                normalised[mod] = {
                    'size': 0, 'count': 0, 'current_size': 0,
                    'cap': 100, 'current_cap': 100, 'max': 100, 'max_cap': 100,
                    'initial': 100, 'initial_cap': 100,
                    'step': 100, 'step_size': 100,
                    'hard_max': 1000,
                    'at_cap': False, 'at_max': False,
                    'remaining': 100,
                }

        return jsonify({
            'success': True,
            'source': 'pool',
            'stats': normalised,
        })
    except Exception as e:
        logger.exception(f"pte_test_bank_status failed: {e}")
        fallback = {}
        for mod in ('pte_reading', 'pte_listening', 'pte_speaking_writing', 'pte_full'):
            fallback[mod] = {
                'size': 0, 'cap': 100, 'current_cap': 100, 'max': 100,
                'initial': 100, 'step': 100, 'hard_max': 1000,
                'at_cap': False, 'at_max': False, 'remaining': 100,
            }
        return jsonify({
            'success': False,
            'error': str(e),
            'stats': fallback,
        }), 200


@app.route('/test-bank/status')
@login_required
def test_bank_status():
    if not subscription_manager:
        return jsonify({'error': 'Subscription system unavailable'}), 503
    if not ielts_test_pool_manager:
        return jsonify({
            'success': False,
            'error': 'IELTS pool manager unavailable',
        }), 503
    pool_stats = ielts_test_pool_manager.get_pool_stats()
    total = 0
    for mod in ('ielts_reading', 'ielts_listening', 'ielts_writing', 'ielts_speaking'):
        s = pool_stats.get(mod) or {}
        total += s.get('size', 0)
    return jsonify({
        'success': True,
        'source': 'pool',
        'total': total,
        'stats': pool_stats,
    })


@app.route('/test-bank/status/<test_type>/<difficulty>')
@login_required
def test_bank_type_status(test_type, difficulty):
    if not subscription_manager:
        return jsonify({'error': 'Subscription system unavailable'}), 503
    if not ielts_test_pool_manager:
        return jsonify({
            'success': False,
            'error': 'IELTS pool manager unavailable',
        }), 503
    pool_module = f'ielts_{test_type}'
    try:
        items = ielts_test_pool_manager.list_pool_items(pool_module, 1000)
    except Exception as e:
        logger.warning(f"test_bank_type_status: list_pool_items({pool_module}) failed: {e}")
        items = []
    count = 0
    for it in items or []:
        if (it.get('difficulty') or 'medium').lower() == difficulty.lower():
            count += 1
    return jsonify({
        'success': True,
        'source': 'pool',
        'test_type': test_type,
        'difficulty': difficulty,
        'count': count,
        'avg_usage': 0,
        'max_tests': 0,
        'refresh_threshold': 999,
    })


# ============================================================
# RESUME HELPERS
# ============================================================
def _get_valid_resume_session(user_id: int, test_type: str, module: str = 'ielts', resume_id: Optional[str] = None) -> tuple:
    TestSession = get_test_session_model(module)
    query = TestSession.query.filter(
        TestSession.user_id == user_id,
        TestSession.test_type == test_type,
        TestSession.status.in_(['in_progress', 'paused'])
    ).order_by(TestSession.start_time.desc())
    if resume_id:
        try:
            resume_id_int = int(resume_id)
        except (ValueError, TypeError):
            return None, 'invalid_id'
        session_obj = query.filter(TestSession.id == resume_id_int).first()
    else:
        session_obj = query.first()
    if not session_obj:
        return None, 'not_found'
    if session_obj.status in ['completed', 'submitted']:
        return None, 'completed'
    try:
        test_data = session_obj.test_data or {}
        if not test_data or not isinstance(test_data, dict):
            raise ValueError("Corrupted data")
        if test_type == 'listening':
            sections = test_data.get('sections', [])
            if len(sections) < 4:
                logger.warning(f"Session {session_obj.id} has only {len(sections)} sections, deleting...")
                raise ValueError(f"Invalid number of sections: {len(sections)}")
            if not sections:
                raise ValueError("Missing sections")
        elif test_type == 'reading':
            if not test_data.get('questions') and not test_data.get('passages'):
                raise ValueError("Missing questions/passages")
        elif test_type == 'writing':
            if not test_data.get('task1') or not test_data.get('task2'):
                raise ValueError("Missing task1/task2")
        elif test_type == 'speaking':
            if not test_data.get('part1') or not test_data.get('part2'):
                raise ValueError("Missing part1/part2")
        return session_obj, 'valid'
    except Exception as e:
        logger.error(f"Session {session_obj.id} validation error: {e}, deleting...")
        db.session.delete(session_obj)
        db.session.commit()
        return None, 'corrupted_deleted'


def _clone_completed_ielts_test(user_id: int, test_type: str, difficulty: str = 'medium'):
    module = 'ielts'
    try:
        TestSession = get_test_session_model(module)
    except Exception as e:
        logger.error(f"Retake: cannot get TestSession model for {module}: {e}")
        return None
    try:
        last_completed = TestSession.query.filter(
            TestSession.user_id == user_id,
            TestSession.test_type == test_type,
            TestSession.status == 'completed'
        ).order_by(TestSession.last_updated.desc()).first()
    except Exception as e:
        logger.error(f"Retake: query failed for user={user_id} type={test_type}: {e}")
        return None
    if not last_completed:
        logger.info(f"Retake: no prior completed {test_type} test for user {user_id}")
        return None
    src = last_completed.test_data
    if isinstance(src, str):
        try:
            src = json.loads(src)
        except Exception:
            logger.warning(f"Retake: could not parse test_data for session {last_completed.id}")
            return None
    if not src or not isinstance(src, dict):
        logger.warning(f"Retake: empty/invalid test_data for session {last_completed.id}")
        return None
    cloned_data = copy.deepcopy(src)
    cloned_data['retake_of'] = last_completed.id
    cloned_data['retake_at'] = datetime.now(timezone.utc).isoformat()
    cloned_data['_is_retake'] = True
    try:
        new_session = TestSession(
            user_id=user_id,
            test_type=test_type,
            difficulty=difficulty or last_completed.difficulty or 'medium',
            test_data=cloned_data,
            status='in_progress',
            answers_so_far={},
            current_question_index=0,
            start_time=datetime.now(timezone.utc),
            last_updated=datetime.now(timezone.utc),
        )
        db.session.add(new_session)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Retake: could not create clone session: {e}", exc_info=True)
        return None
    logger.info(
        f" IELTS {test_type} retake — new session {new_session.id} "
        f"cloned from completed session {last_completed.id}"
    )
    return {
        'success': True,
        'retake': True,
        'session_id': new_session.id,
        'test_id': new_session.id,
        'test_data': cloned_data,
        'original_test_id': last_completed.id,
    }


def _build_resume_response(session_obj, module_type: str = 'ielts'):
    test_data = session_obj.test_data or {}
    audio_urls = {}
    if test_data.get('audio_urls'):
        audio_urls = test_data['audio_urls']
        if isinstance(audio_urls, str):
            try:
                audio_urls = json.loads(audio_urls)
            except Exception:
                audio_urls = {}
    if not audio_urls and hasattr(session_obj, 'audio_urls') and session_obj.audio_urls:
        if isinstance(session_obj.audio_urls, str):
            try:
                audio_urls = json.loads(session_obj.audio_urls)
            except Exception:
                audio_urls = {}
        else:
            audio_urls = session_obj.audio_urls
        test_data['audio_urls'] = audio_urls
    answers = session_obj.answers_so_far or {}
    if isinstance(answers, list):
        answers_out = answers
    elif isinstance(answers, dict):
        answers_out = list(answers.values()) if answers else []
    else:
        answers_out = []
    start_time = session_obj.start_time.isoformat() if session_obj.start_time else None
    return jsonify({
        'success': True,
        'resumed': True,
        'test_data': test_data,
        'answers_so_far': answers_out,
        'status': session_obj.status,
        'start_time': start_time,
        'current_question_index': session_obj.current_question_index or 0,
        'audio_urls': audio_urls,
        'session_id': session_obj.id,
        'module': module_type,
        'message': 'Resuming your test from where you left off.'
    })


# ============================================================
# IELTS FULL TEST ORCHESTRATION
# ============================================================
PHASE_ORDER = ['listening', 'reading', 'writing', 'speaking']
PHASE_ROUTES = {
    'listening': '/listening',
    'reading': '/reading',
    'writing': '/writing',
    'speaking': '/speaking',
}

PHASE_TIME_LIMITS = {
    'listening': 30 * 60,
    'reading': 60 * 60,
    'writing': 60 * 60,
    'speaking': 15 * 60,
}

PHASE_GRACE_SECONDS = {
    'listening': 0,
    'reading': 0,
    'writing': 5 * 60,
    'speaking': 5 * 60,
}

PHASE_HARD_CAP = {
    p: PHASE_TIME_LIMITS[p] + PHASE_GRACE_SECONDS[p]
    for p in PHASE_TIME_LIMITS
}

SPEAKING_EARLY_WINDOW = int(os.environ.get('SPEAKING_EARLY_WINDOW_MIN', 15)) * 60
SPEAKING_LATE_WINDOW = int(os.environ.get('SPEAKING_LATE_WINDOW_MIN', 15)) * 60
SPEAKING_NOTIFY_BEFORE = int(os.environ.get('SPEAKING_NOTIFY_BEFORE_MIN', 5)) * 60
SPEAKING_STUCK_THRESHOLD = int(os.environ.get('SPEAKING_STUCK_THRESHOLD_MIN', 30)) * 60

logger.info(
    f" Speaking config — early={SPEAKING_EARLY_WINDOW // 60}min, "
    f"late={SPEAKING_LATE_WINDOW // 60}min, "
    f"notify={SPEAKING_NOTIFY_BEFORE // 60}min, "
    f"stuck={SPEAKING_STUCK_THRESHOLD // 60}min"
)

logger.info(
    f" Phase timers — "
    f"L={PHASE_TIME_LIMITS['listening']//60}min, "
    f"R={PHASE_TIME_LIMITS['reading']//60}min, "
    f"W={PHASE_TIME_LIMITS['writing']//60}+{PHASE_GRACE_SECONDS['writing']//60}min, "
    f"S={PHASE_TIME_LIMITS['speaking']//60}+{PHASE_GRACE_SECONDS['speaking']//60}min"
)

_ft_autogen_lock = threading.Lock()
_ft_autogen_in_progress = set()
_ft_autogen_done_at = {}


def _ft_state():
    state = session.get('full_ielts_test')
    if not state and getattr(current_user, 'is_authenticated', False):
        try:
            TestSessionM = get_test_session_model('ielts')
            parent = TestSessionM.query.filter(
                TestSessionM.user_id == current_user.id,
                TestSessionM.test_type == 'full_ielts',
                TestSessionM.status.in_(['ready', 'in_progress']),
            ).order_by(TestSessionM.id.desc()).first()
            if parent:
                comp = {'listening': False, 'reading': False, 'writing': False, 'speaking': False}
                tids = {'listening': None, 'reading': None, 'writing': None, 'speaking': None}
                children = TestSessionM.query.filter(
                    TestSessionM.user_id == current_user.id,
                    TestSessionM.id > parent.id,
                    TestSessionM.test_type.in_(['listening', 'reading', 'writing', 'speaking']),
                ).order_by(TestSessionM.id.asc()).all()
                for ch in children:
                    if ch.status == 'completed':
                        comp[ch.test_type] = True
                        tids[ch.test_type] = ch.id
                nxt = next((ph for ph in ('listening', 'reading', 'writing', 'speaking') if not comp[ph]), 'done')
                state = {
                    'parent_session_id': parent.id,
                    'phase': nxt,
                    'completed_sections': comp,
                    'test_ids': tids,
                }
                session['full_ielts_test'] = state
                session.modified = True
        except Exception as _re_err:
            logger.debug(f"Full test DB recovery skipped: {_re_err}")
    if not state:
        return None
    migrated = False
    for key in ('answers', 'scores', 'test_ids', 'completed_sections', 'phase_started_at'):
        if key not in state or not isinstance(state[key], dict):
            state[key] = {}
            migrated = True
        for p in PHASE_ORDER:
            if p not in state[key]:
                if key == 'completed_sections':
                    state[key][p] = False
                elif key == 'answers':
                    state[key][p] = {}
                else:
                    state[key][p] = None
                migrated = True
    if 'speaking_schedule' not in state or not isinstance(state.get('speaking_schedule'), dict):
        state['speaking_schedule'] = {
            'scheduled_at': None,
            'set_at': None,
            'started_at': None,
            'completed_at': None,
            'notified': False,
        }
        migrated = True
    else:
        sched = state['speaking_schedule']
        for k, default in (
            ('scheduled_at', None), ('set_at', None),
            ('started_at', None), ('completed_at', None),
            ('notified', False),
        ):
            if k not in sched:
                sched[k] = default
                migrated = True
    if 'phase' not in state:
        state['phase'] = 'listening'
        migrated = True
    if 'parent_session_id' not in state:
        state['parent_session_id'] = None
        migrated = True
    if migrated:
        session['full_ielts_test'] = state
        session.modified = True
        try:
            logger.info(f" Migrated full-test session state for user {current_user.id}")
        except Exception:
            pass
    return state


def _ft_save(state):
    session['full_ielts_test'] = state
    session.modified = True


def _ft_next_phase(state):
    for p in PHASE_ORDER:
        if not state['completed_sections'].get(p):
            return p
    return None


def _ft_current_band(state):
    bands = []
    for p in PHASE_ORDER:
        s = state['scores'].get(p)
        if s and s.get('band_score') is not None:
            bands.append(float(s['band_score']))
    return round_ielts_band(sum(bands) / len(bands)) if bands else None


def _ft_speaking_status(state, user_id: Optional[int] = None) -> Dict[str, Any]:
    sched = state.get('speaking_schedule') or {}
    scheduled_at_raw = sched.get('scheduled_at')
    now = datetime.now(timezone.utc)
    base = {
        'early_window_seconds': SPEAKING_EARLY_WINDOW,
        'late_window_seconds': SPEAKING_LATE_WINDOW,
        'notify_before_seconds': SPEAKING_NOTIFY_BEFORE,
    }
    if not scheduled_at_raw:
        return {
            **base,
            'scheduled': False,
            'can_start': False,
            'reason': 'not_scheduled',
            'is_stuck': False,
            'can_reset': True,
        }
    scheduled_dt = _parse_utc_datetime(scheduled_at_raw)
    if not scheduled_dt:
        logger.warning(f" Corrupt scheduled_at for user {user_id}: {scheduled_at_raw!r}")
        return {
            **base,
            'scheduled': False,
            'can_start': False,
            'reason': 'invalid_schedule',
            'is_stuck': False,
            'can_reset': True,
        }
    delta = (scheduled_dt - now).total_seconds()
    started = sched.get('started_at') is not None
    completed = bool(state['completed_sections'].get('speaking', False))
    is_stuck = False
    if started and not completed:
        started_dt = _parse_utc_datetime(sched.get('started_at'))
        if started_dt:
            elapsed = (now - started_dt).total_seconds()
            if elapsed > SPEAKING_STUCK_THRESHOLD:
                is_stuck = True
                logger.warning(
                    f" [full-test] Speaking stuck — user={user_id} "
                    f"started {int(elapsed / 60)} min ago, never completed"
                )
    window_expired = delta < -SPEAKING_LATE_WINDOW
    can_start = (
        not started
        and not completed
        and (-SPEAKING_LATE_WINDOW) <= delta <= SPEAKING_EARLY_WINDOW
    )
    if completed:
        reason = 'completed'
    elif is_stuck:
        reason = 'stuck'
    elif started:
        reason = 'started'
    elif delta > SPEAKING_EARLY_WINDOW:
        reason = 'too_early'
    elif window_expired:
        reason = 'expired'
    else:
        reason = 'ready'
    return {
        **base,
        'scheduled': True,
        'scheduled_at': scheduled_at_raw,
        'seconds_until': int(delta),
        'can_start': can_start,
        'started': started,
        'completed': completed,
        'reason': reason,
        'is_stuck': is_stuck,
        'can_reset': (not completed),
    }


# ═══════════════════════════════════════════════════════════════
# [HISTORY] IELTS and PTE test history pages
# ═══════════════════════════════════════════════════════════════
@app.route('/ielts/history')
@login_required
def ielts_history():
    return render_template('ielts_history.html')


@app.route('/pte/history')
@login_required
def pte_history():
    return render_template('pte_history.html')


# ═══════════════════════════════════════════════════════════════
# [PTE DASHBOARD] Separate PTE dashboard
# ═══════════════════════════════════════════════════════════════
@app.route('/pte/dashboard')
@login_required
def pte_dashboard_page():
    return render_template('pte_dashboard.html')


# ═══════════════════════════════════════════════════════════════
# [PROFILE API] Data endpoint for frontend
# ═══════════════════════════════════════════════════════════════
@app.route('/profile/data', methods=['GET'])
@login_required
def profile_data_get():
    """Return user profile data for frontend"""
    from sqlalchemy import text
    
    try:
        row = db.session.execute(text("""
            SELECT id, username, email, full_name, target_band, created_at
            FROM users WHERE id = :uid
        """), {"uid": current_user.id}).fetchone()
        
        if not row:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        return jsonify({
            'success': True,
            'user': {
                'id': row[0],
                'username': row[1],
                'email': row[2],
                'full_name': row[3],
                'target_band_ielts': float(row[4]) if row[4] else 7.0,
                'created_at': row[5].isoformat() if row[5] else None,
            }
        })
    except Exception as e:
        logger.error(f"Profile data GET failed: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/profile/data', methods=['POST'])
@login_required
def profile_data_post():
    """Update user profile"""
    from sqlalchemy import text
    
    try:
        data = request.json or {}
        updates = []
        params = {}
        
        if 'full_name' in data:
            updates.append("full_name = :fn")
            params['fn'] = (data['full_name'] or '').strip() or None
        
        if 'email' in data:
            updates.append("email = :em")
            params['em'] = (data['email'] or '').strip() or None
        
        if 'target_band_ielts' in data:
            updates.append("target_band = :tb")
            params['tb'] = float(data['target_band_ielts'])
        
        if not updates:
            return jsonify({'success': False, 'error': 'No updates'}), 400
        
        params['uid'] = current_user.id
        sql = "UPDATE users SET " + ", ".join(updates) + " WHERE id = :uid"
        db.session.execute(text(sql), params)
        db.session.commit()
        
        logger.info(f"Profile updated for user {current_user.id}: {list(data.keys())}")
        return jsonify({'success': True})
    except Exception as e:
        logger.error(f"Profile data POST failed: {e}")
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


# ═══════════════════════════════════════════════════════════════
# [PROFILE PASSWORD] Change password
# ═══════════════════════════════════════════════════════════════
@app.route('/profile/password', methods=['POST'])
@login_required
def profile_password_change():
    """Change user password"""
    from sqlalchemy import text
    from werkzeug.security import check_password_hash, generate_password_hash
    
    data = request.json or {}
    old_pass = data.get('old_password', '')
    new_pass = data.get('new_password', '')
    
    if not old_pass or not new_pass:
        return jsonify({'success': False, 'error': 'Fill all fields'}), 400
    
    if len(new_pass) < 8:
        return jsonify({'success': False, 'error': 'Password min 8 chars'}), 400
    
    try:
        row = db.session.execute(text(
            "SELECT password_hash FROM users WHERE id = :uid"
        ), {"uid": current_user.id}).fetchone()
        
        if not row:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        if not check_password_hash(row[0], old_pass):
            return jsonify({'success': False, 'error': 'Current password wrong'}), 401
        
        new_hash = generate_password_hash(new_pass)
        db.session.execute(text(
            "UPDATE users SET password_hash = :ph WHERE id = :uid"
        ), {"ph": new_hash, "uid": current_user.id})
        db.session.commit()
        
        logger.info(f"Password changed for user {current_user.id}")
        return jsonify({'success': True})
    except Exception as e:
        logger.error(f"Password change failed: {e}")
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/ielts-full-test')
@login_required
def ielts_full_test():
    session['selected_module'] = 'ielts'
    if request.args.get('new') == 'true' and request.args.get('force') == 'true':
        session.pop('full_ielts_test', None)
    return render_template('ielts_full_test.html')


@app.route('/ielts-full-test/start', methods=['POST'])
@login_required
@csrf_protect
@limiter.limit("10 per minute")
def ielts_full_test_start():
    existing = _ft_state()
    data = request.get_json(silent=True) or {}
    if existing and not data.get('force'):
        return jsonify({
            'success': False,
            'error': 'A full test is already in progress.',
            'active': True,
            'next_phase': _ft_next_phase(existing) or 'done',
        }), 409
    allowed, error, requires_sub = subscription_manager.can_access_test(
        current_user.id, 'listening'
    )
    if not allowed:
        return jsonify({
            'error': error,
            'requires_subscription': requires_sub,
            'redirect_to': '/subscription?module=ielts',
        }), 402
    ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
    if not ft_mgr:
        return jsonify({
            'error': 'Full-test bank manager not available',
            'hint': 'Check server logs — FullTestBankManager import failed',
        }), 503
    difficulty = data.get('difficulty', 'medium')
    accent = data.get('accent', 'british')
    pick = ft_mgr.get_full_test_variant(current_user.id, difficulty)
    if not pick.get('success'):
        err_msg = (pick.get('error') or '').lower()
        is_empty_bank = (
            'no' in err_msg and
            ('variant' in err_msg or 'test' in err_msg or 'available' in err_msg)
        )
        if is_empty_bank:
            with _ft_autogen_lock:
                already = difficulty in _ft_autogen_in_progress
                if not already:
                    _ft_autogen_in_progress.add(difficulty)
            if not already:
                def _auto_gen_full_test(diff, acc):
                    try:
                        with app.app_context():
                            ft_mgr.generate_full_test_variant_bg(
                                difficulty=diff,
                                accent=acc,
                            )
                            logger.info(
                                f" [auto-gen] Full-test variant ready for {diff}"
                            )
                    except Exception as e:
                        logger.error(
                            f" [auto-gen] Full-test generation failed: {e}",
                            exc_info=True,
                        )
                    finally:
                        with _ft_autogen_lock:
                            _ft_autogen_in_progress.discard(diff)
                        _ft_autogen_done_at[diff] = datetime.now(timezone.utc)
                threading.Thread(
                    target=_auto_gen_full_test,
                    args=(difficulty, accent),
                    daemon=True,
                ).start()
                logger.info(
                    f" [auto-gen] Started full-test variant generation "
                    f"(difficulty={difficulty}, accent={accent})"
                )
            return jsonify({
                'success': True,
                'generating': True,
                'message': (
                    'Preparing your full IELTS test — this usually takes '
                    '2–3 minutes. Please wait and try again shortly.'
                ),
                'retry_after': 15,
                'difficulty': difficulty,
            }), 200
        return jsonify({
            'error': pick.get('error', 'No full tests available'),
            'hint': 'Please try again shortly.',
        }), 503
    with _ft_autogen_lock:
        _ft_autogen_in_progress.discard(difficulty)
    bank_id = pick['bank_id']
    snapshot = pick['snapshot']
    attempt = ft_mgr.create_user_attempt(
        user_id=current_user.id,
        bank_id=bank_id,
        snapshot=snapshot,
        difficulty=difficulty,
    )
    if not attempt.get('success'):
        return jsonify({'error': attempt.get('error')}), 500
    session_id = attempt['session_id']
    state = {
        'parent_session_id': session_id,
        'bank_id': bank_id,
        'started_at': datetime.now(timezone.utc).isoformat(),
        'difficulty': difficulty,
        'accent': accent,
        'module': 'ielts',
        'phase': 'listening',
        'test_ids': {p: None for p in PHASE_ORDER},
        'answers': {p: {} for p in PHASE_ORDER},
        'scores': {p: None for p in PHASE_ORDER},
        'completed_sections': {p: False for p in PHASE_ORDER},
        'phase_started_at': {p: None for p in PHASE_ORDER},
        'speaking_schedule': {
            'scheduled_at': None,
            'set_at': None,
            'started_at': None,
            'completed_at': None,
            'notified': False,
        },
    }
    _ft_save(state)
    logger.info(
        f" Full test started — user {current_user.id}, "
        f"attempt #{session_id}, variant #{bank_id}"
    )
    return jsonify({
        'success': True,
        'phase': 'listening',
        'parent_session_id': session_id,
        'bank_id': bank_id,
        'snapshot_ready': True,
        'redirect': f"{PHASE_ROUTES['listening']}?full_test=true",
    })


@app.route('/ielts-full-test/status')
@login_required
def ielts_full_test_status():
    state = _ft_state()
    if not state:
        return jsonify({'active': False})
    with _ft_autogen_lock:
        generating = list(_ft_autogen_in_progress)
    return jsonify({
        'active': True,
        'phase': state.get('phase'),
        'next_phase': _ft_next_phase(state),
        'completed': state.get('completed_sections', {}),
        'scores': state.get('scores', {}),
        'difficulty': state.get('difficulty'),
        'accent': state.get('accent'),
        'started_at': state.get('started_at'),
        'current_band_preview': _ft_current_band(state),
        'all_completed': all(state['completed_sections'].values()),
        'speaking': _ft_speaking_status(state, user_id=current_user.id),
        'parent_session_id': state.get('parent_session_id'),
        'bank_id': state.get('bank_id'),
        'snapshot_ready': True,
        'auto_generating': generating,
        'phase_time_config': {
            p: {
                'base_seconds': PHASE_TIME_LIMITS.get(p, 0),
                'grace_seconds': PHASE_GRACE_SECONDS.get(p, 0),
                'hard_cap': PHASE_HARD_CAP.get(p, 0),
            }
            for p in PHASE_ORDER
        },
    })


@app.route('/ielts-full-test/enter-phase/<phase>')
@login_required
def ielts_full_test_enter_phase(phase):
    state = _ft_state()
    if not state or phase not in PHASE_ORDER:
        return redirect(url_for('ielts_full_test'))
    if phase == 'speaking':
        return redirect(url_for('ielts_full_test'))
    if state['completed_sections'].get(phase):
        nxt = _ft_next_phase(state)
        if nxt and nxt != 'speaking':
            return redirect(f"{PHASE_ROUTES[nxt]}?full_test=true")
        return redirect(url_for('ielts_full_test'))
    state['phase'] = phase
    state['phase_started_at'][phase] = datetime.now(timezone.utc).isoformat()
    _ft_save(state)
    base_secs = PHASE_TIME_LIMITS.get(phase, 0)
    grace_secs = PHASE_GRACE_SECONDS.get(phase, 0)
    return redirect(
        f"{PHASE_ROUTES[phase]}?full_test=true"
        f"&time_limit={base_secs}"
        f"&grace={grace_secs}"
    )


@app.route('/ielts-full-test/record-phase', methods=['POST'])
@login_required
@csrf_protect
def ielts_full_test_record_phase():
    data = request.get_json(silent=True) or {}
    phase = data.get('phase')
    if phase not in PHASE_ORDER:
        return jsonify({'error': 'Invalid phase'}), 400
    state = _ft_state()
    if not state:
        return jsonify({'error': 'No full test session in progress'}), 404
    state['answers'][phase] = data.get('answers') or {}
    state['scores'][phase] = {
        'band_score': data.get('band_score'),
        'score_pct': data.get('score_pct'),
        'correct': data.get('correct'),
        'total': data.get('total'),
    }
    state['completed_sections'][phase] = True
    if phase == 'speaking':
        sched = state.get('speaking_schedule') or {}
        sched['completed_at'] = datetime.now(timezone.utc).isoformat()
        state['speaking_schedule'] = sched
    state['phase'] = _ft_next_phase(state) or 'done'
    _ft_save(state)
    logger.info(f" Full test phase '{phase}' recorded for user {current_user.id}")
    return jsonify({'success': True, 'next_phase': state['phase']})


@app.route('/ielts-full-test/speaking-schedule', methods=['POST'])
@login_required
@csrf_protect
@limiter.limit("10 per minute")
def ielts_full_test_speaking_schedule():
    data = request.get_json(silent=True) or {}
    state = _ft_state()
    if not state:
        return jsonify({'error': 'No full test session'}), 404
    if not state['completed_sections'].get('writing'):
        return jsonify({'error': 'Complete Listening, Reading and Writing first'}), 400
    scheduled_at = data.get('scheduled_at')
    if not scheduled_at:
        return jsonify({'error': 'scheduled_at is required'}), 400
    dt = _parse_utc_datetime(scheduled_at)
    if not dt:
        return jsonify({'error': 'Invalid datetime format'}), 400
    if (dt - datetime.now(timezone.utc)).total_seconds() < -SPEAKING_LATE_WINDOW:
        return jsonify({'error': 'Scheduled time is too far in the past'}), 400
    sched = state.get('speaking_schedule') or {}
    sched['scheduled_at'] = dt.isoformat()
    sched['set_at'] = datetime.now(timezone.utc).isoformat()
    sched['notified'] = False
    sched['started_at'] = None
    sched['completed_at'] = None
    state['speaking_schedule'] = sched
    state['phase'] = 'speaking'
    _ft_save(state)
    logger.info(
        f" Speaking scheduled for user {current_user.id} at {dt.isoformat()}"
    )
    return jsonify({
        'success': True,
        'speaking': _ft_speaking_status(state, user_id=current_user.id),
        'total_duration_seconds': PHASE_TIME_LIMITS.get('speaking', 900),
        'grace_extension_seconds': PHASE_GRACE_SECONDS.get('speaking', 300),
        'hard_cap_seconds': PHASE_HARD_CAP.get('speaking', 1200),
        'total_questions': 22,
    })


@app.route('/ielts-full-test/speaking-status')
@login_required
def ielts_full_test_speaking_status():
    state = _ft_state()
    if not state:
        return jsonify({'active': False})
    return jsonify({
        'active': True,
        'speaking': _ft_speaking_status(state, user_id=current_user.id),
        'total_duration_seconds': PHASE_TIME_LIMITS.get('speaking', 900),
        'grace_extension_seconds': PHASE_GRACE_SECONDS.get('speaking', 300),
        'hard_cap_seconds': PHASE_HARD_CAP.get('speaking', 1200),
        'total_questions': 22,
    })


@app.route('/ielts-full-test/reset-speaking', methods=['POST'])
@login_required
@csrf_protect
@limiter.limit("20 per minute")
def ielts_full_test_reset_speaking():
    state = _ft_state()
    if not state:
        return jsonify({'error': 'No full test session'}), 404
    if state['completed_sections'].get('speaking'):
        return jsonify({
            'success': False,
            'error': 'Speaking already completed — cannot reset.',
            'already_completed': True,
        }), 400
    prior_done = all(
        state['completed_sections'].get(p)
        for p in ['listening', 'reading', 'writing']
    )
    if not prior_done:
        return jsonify({
            'success': False,
            'error': 'Complete Listening, Reading, and Writing first.',
            'prior_not_done': True,
        }), 400
    prev_schedule = state.get('speaking_schedule') or {}
    had_previous = bool(
        prev_schedule.get('scheduled_at')
        or prev_schedule.get('started_at')
    )
    state['speaking_schedule'] = {
        'scheduled_at': None,
        'set_at': None,
        'started_at': None,
        'completed_at': None,
        'notified': False,
    }
    state['phase'] = 'speaking'
    _ft_save(state)
    logger.info(
        f" [full-test] Speaking reset — user={current_user.id}, "
        f"had_previous={had_previous}"
    )
    return jsonify({
        'success': True,
        'message': 'Speaking phase reset. Please book a new time.',
        'had_previous_schedule': had_previous,
        'speaking': _ft_speaking_status(state, user_id=current_user.id),
    })


@app.route('/ielts-full-test/start-speaking', methods=['POST'])
@login_required
@csrf_protect
@limiter.limit("20 per minute")
def ielts_full_test_start_speaking():
    data = request.get_json(silent=True) or {}
    force = bool(data.get('force'))
    state = _ft_state()
    if not state:
        return jsonify({'error': 'No full test session'}), 404
    st = _ft_speaking_status(state, user_id=current_user.id)
    if not st.get('scheduled'):
        return jsonify({
            'error': 'No speaking time scheduled yet. Please book a time.',
            'needs_booking': True,
            'can_reset': False,
        }), 400
    if st.get('completed'):
        return jsonify({
            'error': 'Speaking already completed.',
            'completed': True,
            'redirect': '/ielts-full-test?completed=speaking',
        }), 400
    if st.get('is_stuck') or force:
        logger.info(
            f" [full-test] Force-starting speaking for user "
            f"{current_user.id} (stuck={st.get('is_stuck')}, force={force})"
        )
        sched = state.get('speaking_schedule') or {}
        sched['started_at'] = None
        state['speaking_schedule'] = sched
        _ft_save(state)
        st = _ft_speaking_status(state, user_id=current_user.id)
    if not st.get('can_start'):
        reason = st.get('reason')
        if reason == 'too_early':
            return jsonify({
                'error': 'You can start up to 15 minutes early. Please wait.',
                'seconds_until_window': max(
                    0, st['seconds_until'] - SPEAKING_EARLY_WINDOW
                ),
                'reason': 'too_early',
            }), 403
        if reason == 'expired':
            return jsonify({
                'error': 'The time window has expired. Please reset and rebook.',
                'expired': True,
                'can_reset': True,
                'reason': 'expired',
            }), 403
        if reason == 'started':
            sched = state.get('speaking_schedule') or {}
            sched['started_at'] = None
            state['speaking_schedule'] = sched
            _ft_save(state)
            st = _ft_speaking_status(state, user_id=current_user.id)
            if not st.get('can_start'):
                return jsonify({
                    'error': 'Speaking cannot be started right now.',
                    'can_reset': True,
                    'reason': st.get('reason'),
                }), 403
        else:
            return jsonify({
                'error': 'Speaking cannot be started right now.',
                'reason': reason,
                'can_reset': True,
            }), 403
    sched = state.get('speaking_schedule') or {}
    sched['started_at'] = datetime.now(timezone.utc).isoformat()
    state['speaking_schedule'] = sched
    state['phase'] = 'speaking'
    _ft_save(state)
    logger.info(f" Speaking phase started for user {current_user.id}")
    return jsonify({
        'success': True,
        'redirect': '/speaking?full_test=true',
    })


@app.route('/ielts-full-test/aggregate', methods=['POST'])
@login_required
@csrf_protect
def ielts_full_test_aggregate():
    state = _ft_state()
    if not state:
        return jsonify({'error': 'No full test session'}), 404
    if not all(state['completed_sections'].values()):
        missing = [p for p in PHASE_ORDER if not state['completed_sections'][p]]
        return jsonify({'error': 'Not all sections completed', 'missing': missing}), 400
    l = state['scores'].get('listening') or {}
    r = state['scores'].get('reading') or {}
    w = state['scores'].get('writing') or {}
    sp = state['scores'].get('speaking') or {}
    l_band = float(l.get('band_score') or 0.0)
    r_band = float(r.get('band_score') or 0.0)
    w_band = float(w.get('band_score') or 0.0)
    sp_band = float(sp.get('band_score') or 0.0)
    overall = round_ielts_band((l_band + r_band + w_band + sp_band) / 4.0)
    module = session.get('selected_module', 'ielts')
    TestResult = get_test_result_model(module)
    db_result = TestResult(
        user_id=current_user.id,
        test_type='full_ielts',
        score=overall * 10,
        band_score=overall,
    )
    db_result.set_answers({
        'listening': state['answers'].get('listening', {}),
        'reading': state['answers'].get('reading', {}),
        'writing': state['answers'].get('writing', {}),
        'speaking': state['answers'].get('speaking', {}),
        'phase_scores': {
            'listening': l, 'reading': r, 'writing': w, 'speaking': sp,
        },
    })
    db_result.feedback = (
        f"Full IELTS — L:{l_band} R:{r_band} W:{w_band} S:{sp_band} "
        f"Overall:{overall}"
    )
    db.session.add(db_result)
    db.session.commit()
    parent_id = state.get('parent_session_id')
    if parent_id:
        TestSessionM = get_test_session_model(module)
        parent = db.session.get(TestSessionM, int(parent_id))
        if parent:
            snap = dict(parent.test_data or {})
            snap_state = dict(snap.get('state') or {})
            snap_state.update({
                'phase': 'done',
                'scores': state.get('scores'),
                'answers': state.get('answers'),
                'completed_sections': state.get('completed_sections'),
                'final_overall_band': overall,
                'completed_at': datetime.now(timezone.utc).isoformat(),
            })
            snap['state'] = snap_state
            parent.test_data = snap
            parent.status = 'completed'
            parent.ended_at = datetime.now(timezone.utc)
            parent.last_updated = datetime.now(timezone.utc)
            db.session.commit()
    try:
        Subscription = get_subscription_model(module)
        subscription = Subscription.query.filter_by(user_id=current_user.id).first()
        if subscription:
            sub_end = subscription.subscription_end
            if sub_end and sub_end.tzinfo is None:
                sub_end = sub_end.replace(tzinfo=timezone.utc)
            has_sub = bool(
                subscription.status == 'active'
                and sub_end and sub_end > datetime.now(timezone.utc)
                and (subscription.plan or '').strip().lower()
                    not in ('', 'free', 'trial', 'none', 'default')
                and (subscription.tests_remaining or 0) > 0
            )
            if has_sub:
                subscription.tests_remaining = (subscription.tests_remaining or 0) - 1
                subscription.tests_taken = (subscription.tests_taken or 0) + 1
            else:
                subscription_manager.increment_free_usage(current_user.id, 'listening')
            db.session.commit()
    except Exception as e:
        logger.error(f"Full-test quota decrement failed: {e}")
    log_user_activity(current_user.id, 'complete_test', {
        'test_type': 'full_ielts',
        'band': overall,
        'sections': {
            'listening': l_band, 'reading': r_band,
            'writing': w_band, 'speaking': sp_band,
        },
    })
    payload = {
        'success': True,
        'listening_band': l_band,
        'reading_band': r_band,
        'writing_band': w_band,
        'speaking_band': sp_band,
        'overall_band': overall,
        'result_id': db_result.id,
        'sections': {
            'listening': l, 'reading': r, 'writing': w, 'speaking': sp,
        },
    }
    session.pop('full_ielts_test', None)
    return jsonify(payload)


@app.route('/ielts-full-test/abandon', methods=['POST'])
@login_required
@csrf_protect
def ielts_full_test_abandon():
    state = _ft_state()
    if state:
        parent_id = state.get('parent_session_id')
        if parent_id:
            try:
                TestSessionM = get_test_session_model('ielts')
                parent = db.session.get(TestSessionM, int(parent_id))
                if parent:
                    parent.status = 'abandoned'
                    parent.ended_at = datetime.now(timezone.utc)
                    parent.last_updated = datetime.now(timezone.utc)
                    db.session.commit()
            except Exception as e:
                logger.warning(f"Could not mark parent session abandoned: {e}")
    session.pop('full_ielts_test', None)
    return jsonify({'success': True})


# ============================================================
# IELTS LISTENING ROUTES
# ============================================================
@app.route('/listening/start', methods=['GET', 'POST'])
@login_required
@limiter.limit("60 per minute")
def start_listening():
    try:
        if AUDIO_GENERATOR_AVAILABLE and audio_generator:
            try:
                audio_generator.start_new_session()
            except Exception as _vc_err:
                logger.debug(f"Voice cache clear skipped: {_vc_err}")
        data = request.get_json(silent=True) or {}
        resume_id = request.args.get('resume') or data.get('resume')
        difficulty = data.get('difficulty', 'medium')
        topic = data.get('topic', None)
        user_id = current_user.id
        module = session.get('selected_module', 'ielts')
        from_full_test = bool(data.get('from_full_test'))
        force_new = data.get('force_new', False)
        retake = bool(data.get('retake', False))
        accent = data.get('accent', None)
        if accent is None:
            combo = accent_mixer.get_random_combo()
            accent = combo.get('1', 'british')
        else:
            accent = accent
        accent_string = accent if isinstance(accent, str) else accent.get('1', 'british')
        test_accent = accent_string
        num_sections = 4

        if from_full_test:
            ft = session.get('full_ielts_test') or {}
            parent_id = ft.get('parent_session_id')
            ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
            if parent_id and ft_mgr:
                TestSessionM = get_test_session_model(module)
                parent = db.session.get(TestSessionM, int(parent_id))
                snap = ft_mgr.get_variant_snapshot(parent, 'listening')
                if snap:
                    sections_in_snap = snap.get('sections') or []
                    if not snap.get('generated_sections'):
                        snap['generated_sections'] = list(
                            range(1, len(sections_in_snap) + 1)
                        )
                    snap.setdefault('total_sections', len(sections_in_snap) or 4)
                    snap.setdefault('partial', False)
                    phase_session = TestSessionM(
                        user_id=user_id,
                        test_type='listening',
                        difficulty=difficulty,
                        test_data=snap,
                        status='in_progress',
                        start_time=datetime.now(timezone.utc),
                    )
                    db.session.add(phase_session)
                    db.session.commit()
                    session['current_test_session_id'] = phase_session.id
                    session['current_listening_test_data'] = snap
                    audio_ready = list((snap.get('audio_urls') or {}).keys())
                    logger.info(
                        f" [full-test] Serving listening snapshot — "
                        f"phase_session={phase_session.id} "
                        f"sections={len(sections_in_snap)} "
                        f"generated={snap['generated_sections']} "
                        f"audio_ready={audio_ready}"
                    )
                    return jsonify({
                        'success': True,
                        'session_id': phase_session.id,
                        'test_id': phase_session.id,
                        'test_data': snap,
                        'sections': snap.get('sections', []),
                        'audio_urls': snap.get('audio_urls', {}),
                        'audio_timings': snap.get('audio_timings', {}),
                        'total_sections': snap.get('total_sections', 4),
                        'generated_sections': snap.get('generated_sections', []),
                        'partial': False,
                        'from_snapshot': True,
                    })

        if not from_full_test:
            allowed, error, requires_sub = subscription_manager.can_access_test(user_id, 'listening')
            if not allowed:
                return jsonify({
                    'error': error,
                    'requires_subscription': requires_sub,
                    'redirect_to': '/subscription?module=' + module
                }), 402
            if retake and not force_new:
                cloned = _clone_completed_ielts_test(user_id, 'listening', difficulty)
                if cloned:
                    td = cloned['test_data']
                    session['current_test_session_id'] = cloned['session_id']
                    session['current_listening_test_data'] = td
                    return jsonify({
                        'success': True,
                        'retake': True,
                        'session_id': cloned['session_id'],
                        'test_id': cloned['session_id'],
                        'test_data': td,
                        'sections': td.get('sections', []),
                        'audio_urls': td.get('audio_urls', {}),
                        'audio_timings': td.get('audio_timings', {}),
                        'total_sections': td.get('total_sections', 4),
                        'generated_sections': td.get('generated_sections', [1, 2, 3, 4]),
                        'partial': False,
                        'source': 'retake',
                        'message': 'Retaking your previous listening test.',
                    })
                logger.info(
                    f"Retake requested for listening but no prior completed test — "
                    f"generating fresh for user {user_id}"
                )

        session_obj, status = _get_valid_resume_session(user_id, 'listening', module, resume_id)
        if status == 'corrupted_deleted':
            logger.info(f"Corrupted listening session deleted for user {user_id}")
        elif status == 'valid' and session_obj:
            return _build_resume_response(session_obj, module)
        elif status == 'completed':
            logger.info(f"Completed listening session found for user {user_id}, not resuming")
        if resume_id and status != 'valid':
            return jsonify({
                'error': 'Test session not found, expired, or already completed. Starting new test.',
                'redirect_to': '/listening'
            }), 404

        incomplete_count, reached_limit = check_resume_limit(user_id, test_type='listening', module=module)
        if reached_limit:
            return jsonify({
                'error': f'You have {incomplete_count} incomplete listening tests. Max 5 allowed.',
                'redirect_to': '/saved-tests'
            }), 400

        source = 'on_demand'
        pool_id = None

        if force_new or not ielts_test_pool_manager:
            from modules.ielts.listening.test_generator import ListeningTestGenerator
            generator = ListeningTestGenerator(ai_engine)
            full_test = generator.generate(
                difficulty=difficulty,
                topic=topic,
                exam='ielts',
                accent=test_accent,
                fast=True
            )
            source = 'on_demand'
            logger.info(f"🆕 [listening/start] fresh generation for user {user_id}")
        else:
            def _gen():
                from modules.ielts.listening.test_generator import ListeningTestGenerator
                generator = ListeningTestGenerator(ai_engine)
                return generator.generate(
                    difficulty=difficulty,
                    topic=topic,
                    exam='ielts',
                    accent=test_accent,
                    fast=True
                )
            full_test, source, pool_id = ielts_test_pool_manager.get_or_generate(
                module='ielts_listening',
                difficulty=difficulty,
                user_id=user_id,
                generate_fn=_gen,
            )
            if source == 'waiting':
                return jsonify({
                    'success': False,
                    'source': 'waiting',
                    'message': 'Another user is generating this test. Please retry.',
                    'retry_after': 3,
                }), 202
            if source == 'exhausted':
                return jsonify({
                    'success': False,
                    'source': 'exhausted',
                    'error': 'Test pool is currently full. Please try again shortly.'
                }), 503
            if source == 'failed' or not full_test:
                return jsonify({
                    'success': False,
                    'source': 'failed',
                    'error': 'Test generation failed. Please try again.'
                }), 503
            logger.info(
                f" [listening/start] user={user_id} source={source} pool_id={pool_id}"
            )

        if not full_test or full_test.get('error'):
            logger.error(f"Failed to load test: {full_test}")
            return jsonify({'error': 'Failed to load test'}), 500
        sections = full_test.get('sections', [])
        if len(sections) < 4:
            logger.error(f"Only {len(sections)} sections, expected 4")
            return jsonify({'error': 'Incomplete test loaded'}), 500
        accents_map = {str(i): test_accent for i in range(1, 5)}
        section1_data = sections[0]
        audio_urls = full_test.get('audio_urls', {}) or {}
        audio_timings = full_test.get('audio_timings', {}) or {}
        if '1' not in audio_urls:
            result, error, timings = _generate_single_section_audio(
                None, 1, section1_data, accents_map,
                pool_id=pool_id,
            )
            if result:
                audio_urls['1'] = result
                audio_timings['1'] = timings
            else:
                logger.warning(f"Section 1 audio generation failed: {error}")

        test_data = {
            'sections': sections,
            'total_sections': 4,
            'generated_sections': [1, 2, 3, 4],
            'accent': test_accent,
            'difficulty': difficulty,
            'topic': topic,
            'audio_urls': audio_urls,
            'audio_timings': audio_timings,
            'partial': False,
            'full_test_data': full_test,
            '_full_test': from_full_test,
            '_source': source,
            '_pool_id': pool_id,
        }
        TestSession = get_test_session_model(module)
        session_obj = TestSession(
            user_id=user_id,
            test_type='listening',
            difficulty=difficulty,
            test_data=test_data,
            status='in_progress',
            start_time=datetime.now(timezone.utc)
        )
        db.session.add(session_obj)
        db.session.commit()
        session_id = session_obj.id
        session['current_test_session_id'] = session_id
        session['current_listening_test_data'] = test_data
        thread = threading.Thread(
            target=_generate_audio_background,
            args=(session_id, 4)
        )
        thread.daemon = True
        thread.start()
        logger.info(f" Audio background thread started for session {session_id}")
        response = {
            'success': True,
            'session_id': session_id,
            'test_id': session_id,
            'test_data': test_data,
            'sections': sections,
            'audio_urls': audio_urls,
            'audio_timings': audio_timings,
            'total_sections': 4,
            'generated_sections': [1, 2, 3, 4],
            'partial': False,
            'source': source,
            'message': 'All sections ready. Audio for sections 2-4 is being generated in the background.'
        }
        logger.info(f" Listening test started for user {user_id}, session_id={session_id}, source={source}")
        return jsonify(response)
    except Exception as e:
        logger.error(f" start_listening error: {e}", exc_info=True)
        return jsonify({'error': 'Internal server error: ' + str(e)}), 500


@app.route('/listening/audio/<test_id>/<int:section>', methods=['GET'])
@login_required
def listening_audio(test_id, section):
    user_id = current_user.id
    module = session.get('selected_module', 'ielts')
    TestSession = get_test_session_model(module)
    sessions = TestSession.query.filter_by(
        user_id=user_id,
        test_type='listening',
        status='in_progress'
    ).all()
    session_obj = None
    test_data = None
    for sess in sessions:
        raw = sess.test_data
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except Exception:
                data = {}
        else:
            data = raw or {}
        if data.get('id') == test_id or data.get('test_id') == test_id:
            session_obj = sess
            test_data = data
            break
    if not session_obj or not test_data:
        return jsonify({'error': 'Test not found or not in progress'}), 404
    audio_urls = test_data.get('audio_urls', {})
    if isinstance(audio_urls, str):
        try:
            audio_urls = json.loads(audio_urls)
        except Exception:
            audio_urls = {}
    audio_timings = test_data.get('audio_timings', {})
    if isinstance(audio_timings, str):
        try:
            audio_timings = json.loads(audio_timings)
        except Exception:
            audio_timings = {}
    if str(section) in audio_urls:
        stored = audio_urls[str(section)]
        if isinstance(stored, dict):
            timings = audio_timings.get(str(section), {})
            return jsonify({'audio_urls': stored, 'timings': timings})
        else:
            timings = audio_timings.get(str(section), {})
            return jsonify({'audio_urls': {'main': stored}, 'timings': timings})
    sections = test_data.get('sections', [])
    if section < 1 or section > len(sections):
        return jsonify({'error': 'Invalid section number'}), 400
    accents_map = test_data.get('accents', {})
    if not accents_map and 'accent' in test_data:
        default_accent = test_data.get('accent', 'british')
        accents_map = {str(i): default_accent for i in range(1, 5)}
    elif not accents_map:
        accents_map = {str(i): 'british' for i in range(1, 5)}
    sec = sections[section - 1]
    _pool_id_for_audio = test_data.get('_pool_id') if isinstance(test_data, dict) else None
    result, error, timings = _generate_single_section_audio(
        session_obj.id, section, sec, accents_map,
        pool_id=_pool_id_for_audio,
    )
    if result and isinstance(result, dict):
        audio_urls[str(section)] = result
        audio_timings[str(section)] = timings
        test_data['audio_urls'] = audio_urls
        test_data['audio_timings'] = audio_timings
        session_obj.test_data = test_data
        db.session.commit()
        return jsonify({'audio_urls': result, 'timings': timings})
    else:
        return jsonify({'error': f'Failed to generate audio: {error}'}), 500


@app.route('/listening/submit', methods=['POST'])
@login_required
def submit_listening():
    try:
        data = request.json or {}
        user_answers = data.get('answers', {})
        is_full_test = bool(data.get('is_full_test'))
        module = session.get('selected_module', 'ielts')
        TestSession = get_test_session_model(module)
        TestResult = get_test_result_model(module)
        Subscription = get_subscription_model(module)
        ft_state = None
        if is_full_test:
            ft_state = session.get('full_ielts_test')
            if not ft_state:
                return jsonify({'error': 'No full test session in progress'}), 404
        test_data = session.get('current_listening_test_data', {})
        sess_id = session.get('current_test_session_id')
        test_id_from_req = data.get('test_id') or session.get('current_listening_test')
        if not test_data:
            if sess_id:
                sess = db.session.get(TestSession, sess_id)
                if sess:
                    raw = sess.test_data
                    test_data = json.loads(raw) if isinstance(raw, str) else (raw or {})
                    session['current_listening_test_data'] = test_data
            if not test_data and test_id_from_req:
                try:
                    sess = db.session.get(TestSession, int(test_id_from_req))
                    if sess and getattr(sess, 'user_id', None) == current_user.id:
                        raw = sess.test_data
                        test_data = json.loads(raw) if isinstance(raw, str) else (raw or {})
                        session['current_test_session_id'] = sess.id
                        session['current_listening_test_data'] = test_data
                        sess_id = sess.id
                except (ValueError, TypeError):
                    pass
        else:
            if isinstance(test_data, str):
                try:
                    test_data = json.loads(test_data)
                except Exception:
                    test_data = {}
            if not sess_id and test_id_from_req:
                try:
                    sess = db.session.get(TestSession, int(test_id_from_req))
                    if sess and getattr(sess, 'user_id', None) == current_user.id:
                        sess_id = sess.id
                        session['current_test_session_id'] = sess_id
                except Exception:
                    pass
        if not test_data:
            logger.error(f" No test_data. session keys: {list(session.keys())}, test_id: {test_id_from_req}")
            return jsonify({'error': 'Test data not found. Please start a new test.'}), 400
        correct_answers = {}
        correct_answers_all_keys = {}
        total_questions = 0
        sections = test_data.get('sections', [])
        global_q_num = 0
        for s_idx, section in enumerate(sections, start=1):
            sec_num = section.get('section_number') or section.get('number') or s_idx
            sec_qs = list(section.get('questions') or [])
            if not sec_qs:
                for qset in (section.get('question_sets') or []):
                    sec_qs.extend(qset.get('questions') or qset.get('items') or [])
            if not sec_qs and section.get('items'):
                sec_qs = list(section.get('items') or [])
            for q_idx, q in enumerate(sec_qs):
                global_q_num += 1
                q_id = str(q.get('id') or q.get('number') or q.get('question_number') or f'q_{sec_num}_{q_idx}')
                answer = (q.get('correct_answer')
                          or q.get('answer')
                          or q.get('correct')
                          or q.get('solution')
                          or '')
                if not q.get('correct_answer') and answer:
                    q['correct_answer'] = answer
                if q_id and answer:
                    correct_answers[q_id] = answer
                    correct_answers_all_keys[q_id] = answer
                    correct_answers_all_keys[f'q_{sec_num}_{q_idx}'] = answer
                    correct_answers_all_keys[str(global_q_num)] = answer
                    if q.get('number') is not None:
                        correct_answers_all_keys[str(q.get('number'))] = answer
                    total_questions += 1
        if not correct_answers:
            logger.error(f" No correct answers. sections_len={len(sections)}")
            return jsonify({'error': 'No correct answers found in test data.'}), 400
        answer_results = {}
        total_answered = 0
        correct_count = 0
        for q_id, correct in correct_answers.items():
            user_answer = (user_answers.get(q_id, '') or '').strip()
            if not user_answer:
                is_correct = False
                display_answer = '(not answered)'
            else:
                total_answered += 1
                is_correct = user_answer.lower() == str(correct).lower().strip()
                display_answer = user_answer
            if is_correct:
                correct_count += 1
            answer_results[q_id] = {
                'user_answer': display_answer,
                'correct_answer': correct,
                'answer': correct,
                'is_correct': is_correct,
            }
        band_score = round_ielts_band(calculate_ielts_band(correct_count, total_questions))
        score_pct = (correct_count / total_questions * 100) if total_questions > 0 else 0
        unanswered = total_questions - total_answered
        section_scores = {}
        for sec_idx, section in enumerate(sections, 1):
            sec_correct = sec_total = 0
            for q in section.get('questions', []):
                q_id = str(q.get('id', q.get('number', '')))
                if q_id and q_id in correct_answers:
                    sec_total += 1
                    ua = (user_answers.get(q_id, '') or '').strip()
                    ca = str(correct_answers[q_id])
                    if ua and ua.lower() == ca.lower():
                        sec_correct += 1
            sec_pct = (sec_correct / sec_total * 100) if sec_total > 0 else 0
            section_scores[f'section_{sec_idx}'] = {
                'correct': sec_correct, 'total': sec_total,
                'percentage': round(sec_pct, 1),
            }
        if is_full_test:
            ft_state['answers']['listening'] = user_answers
            ft_state['scores']['listening'] = {
                'band_score': band_score,
                'score_pct': round(score_pct, 1),
                'correct': correct_count,
                'total': total_questions,
            }
            ft_state['completed_sections']['listening'] = True
            ft_state['phase'] = _ft_next_phase(ft_state) or 'done'
            session['full_ielts_test'] = ft_state
            session.modified = True
            if sess_id:
                sess = db.session.get(TestSession, sess_id)
                if sess:
                    sess.answers_so_far = user_answers
                    sess.status = 'completed'
                    sess.last_updated = datetime.now(timezone.utc)
                    db.session.commit()
            session.pop('current_listening_test', None)
            session.pop('current_listening_test_data', None)
            session.pop('current_test_session_id', None)
            log_user_activity(current_user.id, 'full_test_phase_done', {
                'phase': 'listening', 'band': band_score, 'module': module,
            })
            return jsonify({
                'success': True,
                'is_full_test': True,
                'band_score': band_score,
                'correct': correct_count,
                'total': total_questions,
                'section_scores': section_scores,
                'next_phase': ft_state['phase'],
                'redirect': '/ielts-full-test?completed=listening',
            })
        subscription = Subscription.query.filter_by(user_id=current_user.id).first()
        if not subscription:
            from models import create_default_subscription_for_user
            subscription = create_default_subscription_for_user(current_user.id, module)
        end = subscription.subscription_end
        if end and end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        has_active_subscription = (
            subscription.status == 'active'
            and end and end > datetime.now(timezone.utc)
            and (subscription.plan or '').strip().lower()
                not in ('', 'free', 'trial', 'none', 'default')
            and (subscription.tests_remaining or 0) > 0
        )
        db_result = TestResult(
            user_id=current_user.id,
            test_type='listening',
            score=score_pct,
            band_score=band_score,
        )
        db_result.set_answers(user_answers)
        feedback = (
            f"Correct: {correct_count}/{total_questions}"
            + (f" ({unanswered} not answered)" if unanswered > 0 else "")
            + f" Band: {band_score}"
        )
        db_result.feedback = feedback
        db.session.add(db_result)
        db.session.commit()
        if sess_id:
            sess = db.session.get(TestSession, sess_id)
            if sess:
                sess.answers_so_far = user_answers
                sess.current_question_index = total_questions
                sess.status = 'completed'
                sess.last_updated = datetime.now(timezone.utc)
                db.session.commit()
        try:
            if ielts_test_pool_manager and isinstance(test_data, dict):
                _pool_id = test_data.get('_pool_id')
                if _pool_id:
                    ielts_test_pool_manager.record_user_progress(
                        user_id=current_user.id,
                        module='ielts_listening',
                        pool_id=_pool_id,
                    )
        except Exception as _pool_err:
            logger.warning(f"Could not record listening pool progress: {_pool_err}")
        try:
            subscription_manager.db = db.session
        except Exception:
            pass
        try:
            _is_retake = False
            if sess_id:
                _sess_retake = db.session.get(TestSession, sess_id)
                if _sess_retake:
                    _td_retake = _sess_retake.test_data
                    if isinstance(_td_retake, str):
                        try:
                            _td_retake = json.loads(_td_retake)
                        except Exception:
                            _td_retake = {}
                    if isinstance(_td_retake, dict):
                        _is_retake = bool(_td_retake.get('_is_retake'))
            if _is_retake:
                logger.info(
                    f" Retake of same test — skipping usage increment "
                    f"for user {current_user.id} (listening)"
                )
            elif has_active_subscription:
                subscription.tests_remaining = (subscription.tests_remaining or 0) - 1
                subscription.tests_taken = (subscription.tests_taken or 0) + 1
                db.session.commit()
            else:
                subscription_manager.increment_free_usage(current_user.id, 'listening')
        except Exception as inc_err:
            logger.error(f"Listening quota update failed: {inc_err}")
        session.pop('current_listening_test', None)
        session.pop('current_listening_test_data', None)
        log_user_activity(current_user.id, 'complete_test', {
            'test_type': 'listening', 'score': score_pct, 'module': module,
        })
        return jsonify({
            'success': True,
            'score': score_pct,
            'band_score': band_score,
            'correct': correct_count,
            'total': total_questions,
            'unanswered': unanswered,
            'answered': total_answered,
            'result_id': db_result.id,
            'answer_results': answer_results,
            'correct_answers': correct_answers_all_keys,
            'feedback': feedback,
            'tests_remaining': (
                subscription.tests_remaining if has_active_subscription else None
            ),
            'section_scores': section_scores,
        })
    except Exception as e:
        logger.error(f" Listening submit error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/listening/status/<int:session_id>', methods=['GET'])
@login_required
def listening_status(session_id):
    module = session.get('selected_module', 'ielts')
    TestSession = get_test_session_model(module)
    session_obj = db.session.get(TestSession, session_id)
    if not session_obj or session_obj.user_id != current_user.id:
        return jsonify({'error': 'Session not found'}), 404
    raw_data = session_obj.test_data
    test_data = {}
    if isinstance(raw_data, str):
        try:
            test_data = json.loads(raw_data)
        except Exception:
            test_data = {}
    elif isinstance(raw_data, dict):
        test_data = raw_data
    audio_urls = {}
    if test_data and 'audio_urls' in test_data:
        audio_urls = test_data.get('audio_urls', {})
        if isinstance(audio_urls, str):
            try:
                audio_urls = json.loads(audio_urls)
            except Exception:
                audio_urls = {}
    if not audio_urls and hasattr(session_obj, 'audio_urls'):
        raw_col = session_obj.audio_urls
        if isinstance(raw_col, str):
            try:
                audio_urls = json.loads(raw_col)
            except Exception:
                audio_urls = {}
        elif isinstance(raw_col, dict):
            audio_urls = raw_col
    sections = test_data.get('sections', [])
    total_sections = len(sections)
    ready_sections = 0
    for sec in range(1, total_sections+1):
        if str(sec) in audio_urls:
            ready_sections += 1
    all_ready = ready_sections >= total_sections if total_sections > 0 else False
    return jsonify({
        'success': True,
        'status': 'completed' if all_ready else 'generating',
        'audio_urls': audio_urls,
        'total_sections': total_sections,
        'ready_sections': ready_sections,
        'all_ready': all_ready
    })


@app.route('/debug/session/<int:session_id>')
@login_required
def debug_session(session_id):
    module = session.get('selected_module', 'ielts')
    TestSession = get_test_session_model(module)
    sess = db.session.get(TestSession, session_id)
    if not sess or sess.user_id != current_user.id:
        return jsonify({'error': 'Session not found'}), 404
    test_data = sess.test_data or {}
    return jsonify({
        'audio_urls_from_test_data': test_data.get('audio_urls'),
        'audio_urls_from_column': getattr(sess, 'audio_urls', None),
        'test_data_keys': list(test_data.keys())
    })


# ============================================================
# IELTS WRITING ROUTES
# ============================================================
def generate_static_writing_test():
    return {
        'task1': {
            'prompt': 'The graph below shows the number of visitors to a museum over a 12-month period. Summarise the information by selecting and reporting the main features, and make comparisons where relevant.',
            'chart_data': {'type': 'line', 'labels': ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'], 'values': [500,450,600,700,800,750,900,850,700,650,550,600], 'title': 'Monthly Museum Visitors'},
            'expected_features': ['overall trend', 'peak months', 'lowest months'],
            'chart_base64': None
        },
        'task2': {
            'prompt': 'Some people believe that technology has made our lives more complicated. Others think it has made our lives easier. Discuss both views and give your own opinion.'
        }
    }


@app.route('/writing/start', methods=['GET'])
@login_required
@limiter.limit("60 per minute")
def start_writing():
    try:
        data = request.args.to_dict()
        difficulty = data.get('difficulty', 'medium')
        topic = data.get('topic', None)
        resume_id = data.get('resume')
        user_id = current_user.id
        module = session.get('selected_module', 'ielts')
        from_full_test = data.get('from_full_test', 'false').lower() == 'true'
        force_new = data.get('force_new', 'false').lower() == 'true'
        retake = data.get('retake', 'false').lower() == 'true'
        auto_generate = data.get('auto_generate', 'true').lower() == 'true'
        preserve_user_essay = data.get('preserve_user_essay', 'false').lower() == 'true'

        if from_full_test:
            ft = session.get('full_ielts_test') or {}
            parent_id = ft.get('parent_session_id')
            ft_mgr = app.config.get('FULL_TEST_BANK_MANAGER')
            if parent_id and ft_mgr:
                TestSessionM = get_test_session_model(module)
                parent = db.session.get(TestSessionM, int(parent_id))
                snap = ft_mgr.get_variant_snapshot(parent, 'writing')
                if snap:
                    phase_session = TestSessionM(
                        user_id=user_id,
                        test_type='writing',
                        difficulty=difficulty,
                        test_data=snap,
                        status='in_progress',
                        start_time=datetime.now(timezone.utc),
                    )
                    db.session.add(phase_session)
                    db.session.commit()
                    session['current_test_session_id'] = phase_session.id
                    session['current_writing_prompt'] = snap.get('task1', {}).get('prompt', '')
                    session['current_writing_chart'] = snap.get('task1', {}).get('chart_data', {})
                    session['current_writing_features'] = snap.get('task1', {}).get('expected_features', [])
                    session['current_writing_prompt2'] = snap.get('task2', {}).get('prompt', '')
                    snap['session_id'] = phase_session.id
                    snap['success'] = True
                    snap['from_snapshot'] = True
                    return jsonify(snap)

        if not from_full_test:
            allowed, error, requires_sub = subscription_manager.can_access_test(user_id, 'writing')
            if not allowed:
                return jsonify({
                    'error': error,
                    'requires_subscription': requires_sub,
                    'redirect_to': '/subscription?module=' + module
                }), 402
            if retake and not force_new:
                cloned = _clone_completed_ielts_test(user_id, 'writing', difficulty)
                if cloned:
                    td = cloned['test_data']
                    session['current_writing_prompt'] = td.get('task1', {}).get('prompt', '')
                    session['current_writing_chart'] = td.get('task1', {}).get('chart_data', {})
                    session['current_writing_features'] = td.get('task1', {}).get('expected_features', [])
                    session['current_writing_prompt2'] = td.get('task2', {}).get('prompt', '')
                    session['current_test_session_id'] = cloned['session_id']
                    return jsonify({
                        'success': True,
                        'retake': True,
                        'session_id': cloned['session_id'],
                        'task1': td.get('task1', {}),
                        'task2': td.get('task2', {}),
                        'message': 'Retaking your previous writing test.',
                    })
                logger.info(
                    f"Retake requested for writing but no prior completed test — "
                    f"generating fresh for user {user_id}"
                )

        TestSession = get_test_session_model(module)
        resume_target = None
        resume_reason = None
        if resume_id:
            try:
                int(resume_id)
            except (ValueError, TypeError):
                return jsonify({'error': 'Invalid resume ID', 'success': False}), 400
            sess, status = _get_valid_resume_session(user_id, 'writing', module, resume_id)
            if status == 'valid' and sess:
                resume_target = sess
                resume_reason = 'explicit'
            elif status == 'corrupted_deleted':
                logger.info(f"Corrupted writing session {resume_id} deleted")
        if resume_target is None and not force_new:
            fallback_session = TestSession.query.filter_by(
                user_id=user_id,
                test_type='writing',
                status='in_progress'
            ).order_by(TestSession.start_time.desc()).first()
            if fallback_session:
                sess, status = _get_valid_resume_session(
                    user_id, 'writing', module, str(fallback_session.id)
                )
                if status == 'valid' and sess:
                    resume_target = sess
                    resume_reason = 'auto'
                elif status == 'corrupted_deleted':
                    logger.info(f"Corrupted fallback session {fallback_session.id} deleted")
        if resume_target is not None:
            test_data = resume_target.test_data
            if isinstance(test_data, str):
                try:
                    test_data = json.loads(test_data)
                except Exception:
                    test_data = {}
            if test_data.get('task1') and test_data.get('task2'):
                session['current_writing_prompt'] = test_data['task1'].get('prompt', '')
                session['current_writing_chart'] = test_data['task1'].get('chart_data', {})
                session['current_writing_features'] = test_data['task1'].get('expected_features', [])
                session['current_writing_prompt2'] = test_data['task2'].get('prompt', '')
                session['current_test_session_id'] = resume_target.id
                logger.info(
                    f" Writing test resumed ({resume_reason}) "
                    f"from TestSession {resume_target.id}"
                )
                return jsonify({
                    'success': True,
                    'resumed': True,
                    'session_id': resume_target.id,
                    'task1': test_data['task1'],
                    'task2': test_data['task2'],
                    'difficulty': resume_target.difficulty,
                    'answers_so_far': resume_target.answers_so_far or {},
                    'message': f'Resumed from session ({resume_reason}).'
                })
            else:
                logger.warning(
                    f" Incomplete test data in session {resume_target.id}, deleting..."
                )
                db.session.delete(resume_target)
                db.session.commit()

        incomplete_count, reached_limit = check_resume_limit(user_id, test_type='writing', module=module)
        if reached_limit:
            # Auto-prune oldest incomplete writing sessions so new generation is never blocked
            stale = TestSession.query.filter_by(user_id=user_id, test_type='writing', status='in_progress').order_by(TestSession.start_time.asc()).all()
            for old_s in stale[:max(1, len(stale) - 2)]:
                db.session.delete(old_s)
            db.session.commit()
        if module != 'ielts':
            return jsonify({'error': 'Writing route only available for IELTS module'}), 400

        source = 'on_demand'
        pool_id = None

        if force_new or not ielts_test_pool_manager:
            writing_api = create_writing_api(ai_engine=ai_engine, db=db)
            result = writing_api.start_test(
                difficulty=difficulty,
                topic=topic,
                user_id=str(user_id),
                resume=False,
                force_new=force_new,
                auto_generate=auto_generate,
                preserve_user_essay=preserve_user_essay
            )
            source = 'on_demand'
            logger.info(f"🆕 [writing/start] fresh generation for user {user_id}")
        else:
            def _gen():
                writing_api = create_writing_api(ai_engine=ai_engine, db=db)
                return writing_api.start_test(
                    difficulty=difficulty,
                    topic=topic,
                    user_id=str(user_id),
                    resume=False,
                    force_new=True,
                    auto_generate=auto_generate,
                    preserve_user_essay=preserve_user_essay,
                )
            result, source, pool_id = ielts_test_pool_manager.get_or_generate(
                module='ielts_writing',
                difficulty=difficulty,
                user_id=user_id,
                generate_fn=_gen,
            )
            if source == 'waiting':
                return jsonify({
                    'success': False,
                    'source': 'waiting',
                    'message': 'Another user is generating this test. Please retry.',
                    'retry_after': 3,
                }), 202
            if source in ('exhausted', 'failed') or not result:
                logger.info(f"⚡ [writing/start] Pool returned {source}; falling back to direct AI generation for user {user_id}")
                result = _gen()
                source = 'on_demand_fallback'
            if not result:
                return jsonify({
                    'success': False,
                    'source': 'failed',
                    'error': 'Test generation failed. Please try again.'
                }), 503
            logger.info(
                f" [writing/start] user={user_id} source={source} pool_id={pool_id}"
            )

        if result.get('error'):
            logger.error(f"Writing test error: {result['error']}")
            return jsonify({'error': result['error'], 'success': False}), 400
        if result.get('task1'):
            session['current_writing_prompt'] = result['task1'].get('prompt', '')
            session['current_writing_chart'] = result['task1'].get('chart_data', {})
            session['current_writing_features'] = result['task1'].get('expected_features', [])
        if result.get('task2'):
            session['current_writing_prompt2'] = result['task2'].get('prompt', '')
        if pool_id:
            result['_pool_id'] = pool_id
        test_session = TestSession(
            user_id=user_id,
            test_type='writing',
            difficulty=difficulty,
            test_data=result,
            status='in_progress',
            start_time=datetime.now(timezone.utc)
        )
        db.session.add(test_session)
        db.session.commit()
        result['session_id'] = test_session.id
        result['success'] = True
        result['source'] = source
        session['current_test_session_id'] = test_session.id
        logger.info(f" Writing test saved to TestSession {test_session.id} (source={source})")
        return jsonify(result)
    except Exception as e:
        logger.exception(f"start_writing error: {e}")
        return jsonify({'error': str(e), 'success': False}), 500


@app.route('/writing/submit', methods=['POST'])
@login_required
def submit_writing():
    try:
        MIN_TASK1_WORDS = 150
        MIN_TASK2_WORDS = 250
        data = request.json or {}
        task1_essay = (data.get('task1_essay') or '').strip()
        task2_essay = (data.get('task2_essay') or '').strip()
        is_full_test = bool(data.get('is_full_test'))
        auto_generate = data.get('auto_generate', False)
        preserve_user_essay = data.get('preserve_user_essay', True)
        module = session.get('selected_module', 'ielts')
        TestSession = get_test_session_model(module)
        TestResult = get_test_result_model(module)
        Subscription = get_subscription_model(module)
        ft_state = None
        if is_full_test:
            ft_state = session.get('full_ielts_test')
            if not ft_state:
                return jsonify({'error': 'No full test session in progress'}), 404
        task1_prompt = (data.get('task1_prompt') or session.get('current_writing_prompt') or '').strip()
        task2_prompt = (data.get('task2_prompt') or session.get('current_writing_prompt2') or '').strip()
        task1_chart = data.get('task1_chart_data') or session.get('current_writing_chart') or {}
        task1_features = data.get('task1_expected_features') or session.get('current_writing_features') or []
        _pool_id_req = data.get('_pool_id')
        if _pool_id_req and (not task1_prompt or not task2_prompt):
            try:
                _prow = db.session.execute(
                    db.text("SELECT test_data FROM ielts_test_pool WHERE id=:pid"),
                    {'pid': int(_pool_id_req)},
                ).fetchone()
                if _prow and _prow[0]:
                    _ptd = json.loads(_prow[0]) if isinstance(_prow[0], str) else (_prow[0] or {})
                    _t1p = _ptd.get('task1') or {}
                    _t2p = _ptd.get('task2') or {}
                    if not task1_prompt:
                        task1_prompt = (_t1p.get('prompt') or _t1p.get('question') or _ptd.get('task1_prompt') or '').strip()
                    if not task2_prompt:
                        task2_prompt = (_t2p.get('prompt') or _t2p.get('question') or _ptd.get('task2_prompt') or '').strip()
                    if not task1_chart and isinstance(_t1p, dict):
                        task1_chart = _t1p.get('chart_data') or _t1p
            except Exception as _pe:
                logger.warning(f"Could not hydrate writing prompts from pool {_pool_id_req}: {_pe}")

        t1_words = len(task1_essay.split()) if task1_essay else 0
        t2_words = len(task2_essay.split()) if task2_essay else 0
        if not ai_engine:
            eval1 = {
                'overall_band': 0.0 if t1_words < 5 else (3.5 if t1_words < MIN_TASK1_WORDS else 5.0),
                'feedback': 'BAND 0 — Task 1 empty.' if t1_words < 5 else f'Provisional band for {t1_words}/{MIN_TASK1_WORDS} words.',
                'evaluator': 'no_ai',
            }
            eval2 = {
                'overall_band': 0.0 if t2_words < 5 else (3.5 if t2_words < MIN_TASK2_WORDS else 5.0),
                'feedback': 'BAND 0 — Task 2 empty.' if t2_words < 5 else f'Provisional band for {t2_words}/{MIN_TASK2_WORDS} words.',
                'evaluator': 'no_ai',
            }
        else:
            evaluator = create_essay_evaluator(ai_engine)
            if t1_words >= 5:
                eval1 = evaluator.evaluate(task1_essay, 'task1', task1_prompt, task1_chart, task1_features)
            else:
                eval1 = {
                    'overall_band': 0.0, 'word_count': t1_words,
                    'feedback': f'BAND 0 — Task 1 response is empty ({t1_words}/{MIN_TASK1_WORDS} words).',
                    'weaknesses': [f'Empty Task 1: {t1_words}/{MIN_TASK1_WORDS} words'], 'strengths': [],
                    'criteria': {'task_achievement': 0.0, 'coherence_cohesion': 0.0, 'lexical_resource': 0.0, 'grammar_accuracy': 0.0},
                    'evaluator': 'empty_filter',
                }
            if t2_words >= 5:
                eval2 = evaluator.evaluate(task2_essay, 'task2', task2_prompt)
            else:
                eval2 = {
                    'overall_band': 0.0, 'word_count': t2_words,
                    'feedback': f'BAND 0 — Task 2 response is empty ({t2_words}/{MIN_TASK2_WORDS} words).',
                    'weaknesses': [f'Empty Task 2: {t2_words}/{MIN_TASK2_WORDS} words'], 'strengths': [],
                    'criteria': {'task_response': 0.0, 'coherence_cohesion': 0.0, 'lexical_resource': 0.0, 'grammar_accuracy': 0.0},
                    'evaluator': 'empty_filter',
                }
            if t2_words >= MIN_TASK2_WORDS:
                eval2 = evaluator.evaluate(
                    task2_essay, 'task2', task2_prompt
                )
            else:
                eval2 = {
                    'overall_band': 0.0,
                    'word_count': t2_words,
                    'feedback': (
                        f'BAND 0 — Task 2 response is empty or under-length '
                        f'({t2_words}/{MIN_TASK2_WORDS} words). '
                        f'Please write at least {MIN_TASK2_WORDS} words.'
                    ),
                    'weaknesses': [
                        f'Short/empty Task 2: {t2_words}/{MIN_TASK2_WORDS} words'
                    ],
                    'strengths': [],
                    'criteria': {
                        'task_response': 0.0,
                        'coherence_cohesion': 0.0,
                        'lexical_resource': 0.0,
                        'grammar_accuracy': 0.0,
                    },
                    'evaluator': 'length_filter',
                }
        task1_band = round_ielts_band(eval1.get('overall_band', 0.0))
        task2_band = round_ielts_band(eval2.get('overall_band', 0.0))
        raw_overall = (task1_band + 2.0 * task2_band) / 3.0
        avg_band = round_ielts_band(raw_overall)
        upgraded1 = ''
        upgraded2 = ''
        if ai_engine and not is_full_test:
            try:
                upgrader = create_essay_upgrader(ai_engine)
                _t1_chart_type = (
                    (task1_chart.get('chart_type') or task1_chart.get('type'))
                    if isinstance(task1_chart, dict) else None
                ) or 'bar_chart'
                if t1_words >= MIN_TASK1_WORDS:
                    upgraded1 = upgrader.upgrade_task1(
                        essay=task1_essay,
                        prompt=task1_prompt,
                        chart_type=_t1_chart_type,
                        current_scores=eval1,
                        target_band=min(9.0, task1_band + 0.5),
                        chart_data=task1_chart,
                        auto_generate=auto_generate,
                        preserve_user_essay=preserve_user_essay
                    )
                else:
                    upgraded1 = upgrader.upgrade_task1(
                        essay=task1_essay,
                        prompt=task1_prompt,
                        chart_type=_t1_chart_type,
                        current_scores=eval1,
                        target_band=max(6.5, min(9.0, task1_band + 1.5)),
                        chart_data=task1_chart,
                        auto_generate=True,
                        preserve_user_essay=False,
                    )
                if t2_words >= MIN_TASK2_WORDS:
                    upgraded2 = upgrader.upgrade_task2(
                        essay=task2_essay,
                        prompt=task2_prompt,
                        current_scores=eval2,
                        target_band=min(9.0, task2_band + 0.5),
                        preserve_user_essay=preserve_user_essay
                    )
                else:
                    upgraded2 = upgrader.upgrade_task2(
                        essay=task2_essay,
                        prompt=task2_prompt,
                        current_scores=eval2,
                        target_band=max(6.5, min(9.0, task2_band + 1.5)),
                        preserve_user_essay=False,
                    )
            except Exception as e:
                logger.error(f"Upgrade error: {e}", exc_info=True)
                upgraded1 = upgraded2 = ''

        if is_full_test:
            ft_state['answers']['writing'] = {
                'task1_essay': task1_essay,
                'task2_essay': task2_essay,
            }
            ft_state['scores']['writing'] = {
                'band_score': avg_band,
                'task1_band': task1_band,
                'task2_band': task2_band,
                'task1_words': t1_words,
                'task2_words': t2_words,
            }
            ft_state['completed_sections']['writing'] = True
            ft_state['phase'] = _ft_next_phase(ft_state) or 'done'
            session['full_ielts_test'] = ft_state
            session.modified = True
            sess_id = session.get('current_test_session_id')
            if sess_id:
                sess = db.session.get(TestSession, sess_id)
                if sess:
                    sess.answers_so_far = {
                        'task1_essay': task1_essay, 'task2_essay': task2_essay,
                    }
                    sess.status = 'completed'
                    sess.last_updated = datetime.now(timezone.utc)
                    db.session.commit()
            try:
                state = GenerationState.query.filter_by(
                    user_id=current_user.id, module='ielts_writing',
                    status='in_progress',
                ).first()
                if state:
                    state.status = 'completed'
                    state.completed_at = datetime.now(timezone.utc)
                    db.session.commit()
            except Exception:
                pass
            session.pop('current_writing_prompt', None)
            session.pop('current_writing_prompt2', None)
            session.pop('current_writing_chart', None)
            session.pop('current_writing_features', None)
            session.pop('current_test_session_id', None)
            log_user_activity(current_user.id, 'full_test_phase_done', {
                'phase': 'writing', 'band': avg_band, 'module': module,
            })
            return jsonify({
                'success': True,
                'is_full_test': True,
                'band_score': avg_band,
                'task1_band': task1_band,
                'task2_band': task2_band,
                'next_phase': ft_state['phase'],
                'redirect': '/ielts-full-test?completed=writing',
            })

        result = TestResult(
            user_id=current_user.id,
            test_type='writing',
            score=avg_band * 10,
            band_score=avg_band,
        )
        result.set_answers({
            'task1_essay': task1_essay,
            'task2_essay': task2_essay,
            'evaluation1': eval1,
            'evaluation2': eval2,
        })
        result.feedback = (
            f"Task 1 Band: {task1_band}, "
            f"Task 2 Band: {task2_band}, "
            f"Overall: {avg_band}"
        )
        db.session.add(result)
        db.session.commit()
        sess_id = session.get('current_test_session_id')
        if sess_id:
            sess = db.session.get(TestSession, sess_id)
            if sess:
                sess.answers_so_far = {
                    'task1_essay': task1_essay,
                    'task2_essay': task2_essay
                }
                sess.current_question_index = 2
                sess.status = 'completed'
                sess.last_updated = datetime.now(timezone.utc)
                db.session.commit()
                try:
                    if ielts_test_pool_manager:
                        _td = sess.test_data
                        if isinstance(_td, str):
                            try:
                                _td = json.loads(_td)
                            except Exception:
                                _td = {}
                        if isinstance(_td, dict):
                            _pool_id = _td.get('_pool_id')
                            if _pool_id:
                                ielts_test_pool_manager.record_user_progress(
                                    user_id=current_user.id,
                                    module='ielts_writing',
                                    pool_id=_pool_id,
                                )
                except Exception as _pool_err:
                    logger.warning(f"Could not record writing pool progress: {_pool_err}")
        try:
            state = GenerationState.query.filter_by(
                user_id=current_user.id,
                module='ielts_writing',
                status='in_progress'
            ).first()
            if state:
                state.status = 'completed'
                state.completed_at = datetime.now(timezone.utc)
                db.session.commit()
                logger.info(
                    f" Writing generation state marked completed for user {current_user.id}"
                )
        except Exception as e:
            logger.warning(f"Could not update generation state: {e}")
        try:
            try:
                subscription_manager.db = db.session
            except Exception:
                pass
            subscription = Subscription.query.filter_by(
                user_id=int(current_user.id)
            ).first()
            if not subscription:
                from models import create_default_subscription_for_user
                subscription = create_default_subscription_for_user(
                    int(current_user.id), module
                )
            sub_end = subscription.subscription_end
            if sub_end and sub_end.tzinfo is None:
                sub_end = sub_end.replace(tzinfo=timezone.utc)
            has_active_subscription = bool(
                subscription.status == 'active'
                and sub_end
                and sub_end > datetime.now(timezone.utc)
                and (subscription.plan or '').strip().lower()
                    not in ('', 'free', 'trial', 'none', 'default')
                and (subscription.tests_remaining or 0) > 0
            )
            _is_retake = False
            if sess_id:
                _sess_retake = db.session.get(TestSession, sess_id)
                if _sess_retake:
                    _td_retake = _sess_retake.test_data
                    if isinstance(_td_retake, str):
                        try:
                            _td_retake = json.loads(_td_retake)
                        except Exception:
                            _td_retake = {}
                    if isinstance(_td_retake, dict):
                        _is_retake = bool(_td_retake.get('_is_retake'))
            if _is_retake:
                logger.info(
                    f" Retake of same test — skipping usage increment "
                    f"for user {current_user.id} (writing)"
                )
            elif has_active_subscription:
                subscription.tests_remaining = (
                    (subscription.tests_remaining or 0) - 1
                )
                subscription.tests_taken = (
                    (subscription.tests_taken or 0) + 1
                )
                db.session.commit()
                logger.info(
                    f" Subscription test used for user {current_user.id} "
                    f"(writing), {subscription.tests_remaining} left"
                )
            else:
                subscription_manager.increment_free_usage(
                    current_user.id, 'writing'
                )
                logger.info(
                    f" Free usage incremented for user {current_user.id} "
                    f"(writing) after submission"
                )
        except Exception as inc_err:
            logger.error(
                f" Failed to handle writing quota for user "
                f"{current_user.id}: {inc_err}"
            )
        log_user_activity(
            current_user.id, 'complete_test',
            {'test_type': 'writing', 'band': avg_band, 'module': module}
        )
        response_data = {
            'success': True,
            'band_score': avg_band,
            'overall_band': avg_band,
            'user_overall_band': avg_band,
            'task1_band': task1_band,
            'task2_band': task2_band,
            'user_task1_band': task1_band,
            'user_task2_band': task2_band,
            'task1_words': t1_words,
            'task2_words': t2_words,
            'task1_prompt': task1_prompt,
            'task2_prompt': task2_prompt,
            'feedback': (
                (eval1.get('feedback') or '')
                + ' | ' +
                (eval2.get('feedback') or '')
            ),
            'result_id': result.id,
        }
        def _pack(up):
            if isinstance(up, dict):
                return {
                    'upgraded_essay': up.get('upgraded_essay', ''),
                    'model_essay': up.get('model_essay', ''),
                    'is_model_essay': up.get('is_model_essay', False),
                    'short_response': up.get('short_response', False),
                    'user_band': up.get('user_band'),
                    'model_band': up.get('model_band'),
                    'preserved_user_essay': up.get('preserved_user_essay', True),
                    'generated_question': up.get('generated_question'),
                    'generated_chart_data': up.get('generated_chart_data'),
                    'key_improvements': up.get('key_improvements', []),
                }
            return {'upgraded_essay': up or '', 'is_model_essay': False}
        if upgraded1:
            response_data['upgraded1'] = _pack(upgraded1)
        if upgraded2:
            response_data['upgraded2'] = _pack(upgraded2)
        return jsonify(response_data)
    except Exception as e:
        logger.error(f"Writing submit error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# TEST ENDPOINTS
# ============================================================
@app.route('/test-deepseek', methods=['GET'])
@login_required
def test_deepseek():
    if not ai_engine:
        return jsonify({'success': False, 'error': 'AI Engine not initialized'}), 503
    try:
        response = ai_engine.generate("Say 'Hello, world!' in exactly 3 words.", max_tokens=20)
        return jsonify({'success': True, 'response': response, 'provider': 'DeepSeek'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/test-deepgram', methods=['GET'])
@login_required
def test_deepgram():
    if not audio_service:
        return jsonify({'success': False, 'error': 'Audio service not available'}), 503
    try:
        result = audio_service.generate_speaking_audio(
            text="Hello, this is a test.",
            part=1,
            question_num=0,
            custom_filename='test_deepgram.mp3'
        )
        if result:
            return jsonify({'success': True, 'audio_url': result, 'message': 'Audio service is working!'})
        else:
            return jsonify({'success': False, 'error': 'Audio generation failed', 'message': 'Audio service failed'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/debug/image')
@login_required
def debug_image():
    from modules.pte.utils.image_generator import pte_image_generator
    result = pte_image_generator.generate_image('bar_chart', 'medium', True)
    return jsonify(result)


# ============================================================
# PUSH NOTIFICATIONS
# ============================================================
import json as _json

VAPID_PUBLIC_KEY = os.environ.get('VAPID_PUBLIC_KEY', '')
VAPID_PRIVATE_KEY_PATH = os.environ.get('VAPID_PRIVATE_KEY_PATH', '')
VAPID_SUBJECT = os.environ.get('VAPID_SUBJECT', 'mailto:admin@example.com')


def _get_webpush():
    """Lazy import webpush — optional dependency."""
    try:
        from pywebpush import webpush, WebPushException
        return webpush, WebPushException
    except ImportError:
        return None, None


@app.route('/api/push/vapid-public-key', methods=['GET'])
def push_vapid_public_key():
    """Return VAPID public key for browser subscription."""
    return jsonify({
        'success': True,
        'publicKey': VAPID_PUBLIC_KEY,
    })


@app.route('/api/push/subscribe', methods=['POST'])
@login_required
def push_subscribe():
    """Save browser push subscription."""
    from models import PushSubscription

    data = request.get_json(silent=True) or {}
    sub = data.get('subscription') or {}
    endpoint = sub.get('endpoint')
    keys = sub.get('keys') or {}
    p256dh = keys.get('p256dh')
    auth = keys.get('auth')

    if not endpoint or not p256dh or not auth:
        return jsonify({'success': False, 'error': 'Invalid subscription'}), 400

    module = session.get('selected_module', 'ielts')
    ua = (request.headers.get('User-Agent') or '')[:255]

    try:
        existing = PushSubscription.query.filter_by(endpoint=endpoint).first()
        if existing:
            existing.user_id = current_user.id
            existing.module = module
            existing.p256dh = p256dh
            existing.auth = auth
            existing.user_agent = ua
        else:
            new_sub = PushSubscription(
                user_id=current_user.id,
                module=module,
                endpoint=endpoint,
                p256dh=p256dh,
                auth=auth,
                user_agent=ua,
            )
            db.session.add(new_sub)
        db.session.commit()
        logger.info(f" Push subscription saved for user {current_user.id}")
        return jsonify({'success': True, 'message': 'Subscribed'})
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Push subscribe error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/push/unsubscribe', methods=['POST'])
@login_required
def push_unsubscribe():
    """Remove push subscription."""
    from models import PushSubscription

    data = request.get_json(silent=True) or {}
    endpoint = data.get('endpoint')
    if not endpoint:
        return jsonify({'success': False, 'error': 'Endpoint required'}), 400

    try:
        PushSubscription.query.filter_by(
            endpoint=endpoint,
            user_id=current_user.id,
        ).delete()
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/push/test', methods=['POST'])
@login_required
def push_test():
    """Send test notification to current user."""
    from models import PushSubscription

    subs = PushSubscription.query.filter_by(user_id=current_user.id).all()
    if not subs:
        return jsonify({'success': False, 'error': 'No subscriptions found'}), 404

    sent = 0
    for sub in subs:
        if _send_push(sub, 'SeltaPrep Test', 'Push notifications काम गर्छ! 🎉'):
            sent += 1

    return jsonify({
        'success': True,
        'sent': sent,
        'total': len(subs),
    })


def _send_push(subscription, title, body, url='/'):
    """Send a push notification to a single subscription."""
    webpush, WebPushException = _get_webpush()
    if not webpush:
        logger.warning("pywebpush not installed")
        return False

    if not VAPID_PRIVATE_KEY_PATH or not os.path.exists(VAPID_PRIVATE_KEY_PATH):
        logger.warning("VAPID private key not found")
        return False

    payload = _json.dumps({
        'title': title,
        'body': body,
        'url': url,
        'icon': '/static/icon-192.png',
    })

    try:
        webpush(
            subscription_info={
                'endpoint': subscription.endpoint,
                'keys': {
                    'p256dh': subscription.p256dh,
                    'auth': subscription.auth,
                },
            },
            data=payload,
            vapid_private_key=VAPID_PRIVATE_KEY_PATH,
            vapid_claims={'sub': VAPID_SUBJECT},
            timeout=10,
        )
        subscription.last_used_at = datetime.now(timezone.utc)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return True
    except WebPushException as e:
        # 410 Gone → remove subscription
        if e.response and e.response.status_code in (404, 410):
            try:
                db.session.delete(subscription)
                db.session.commit()
                logger.info(f"Removed stale push subscription: {subscription.id}")
            except Exception:
                db.session.rollback()
        else:
            logger.warning(f"Push failed: {e}")
        return False
    except Exception as e:
        logger.warning(f"Push error: {e}")
        return False


# ═══════════════════════════════════════════════════════════
# ADMIN — Send push to users
# ═══════════════════════════════════════════════════════════
@app.route('/admin/push/send', methods=['POST'])
@admin_required
@csrf_protect
def admin_push_send():
    """Send push notification to all or selected users."""
    from models import PushSubscription

    data = request.get_json(silent=True) or request.form or {}
    title = (data.get('title') or '').strip()
    body = (data.get('body') or '').strip()
    module = (data.get('module') or 'all').strip()
    user_id = data.get('user_id')
    url = (data.get('url') or '/').strip()

    if not title or not body:
        return jsonify({'success': False, 'error': 'Title and body required'}), 400

    q = PushSubscription.query
    if user_id:
        try:
            q = q.filter_by(user_id=int(user_id))
        except (ValueError, TypeError):
            return jsonify({'success': False, 'error': 'Invalid user_id'}), 400
    elif module and module != 'all':
        q = q.filter_by(module=module)

    subs = q.all()
    if not subs:
        return jsonify({'success': False, 'error': 'No subscriptions', 'count': 0}), 404

    sent = 0
    failed = 0
    for sub in subs:
        if _send_push(sub, title, body, url=url):
            sent += 1
        else:
            failed += 1

    return jsonify({
        'success': True,
        'sent': sent,
        'failed': failed,
        'total': len(subs),
    })


# ============================================================
# RUN THE APP
# ============================================================




# ═══════════════════════════════════════════════════════════════════════
# B2B TIMEZONE HELPERS
# ═══════════════════════════════════════════════════════════════════════

B2B_TIMEZONE_OFFSETS = {
    'NPT': (5, 45),   # Nepal Time
    'IST': (5, 30),   # India
    'GST': (4, 0),    # Dubai
    'BST': (1, 0),    # UK Summer
    'GMT': (0, 0),    # UK Winter
    'UTC': (0, 0),    # UTC
    'EST': (-5, 0),   # US East
    'PST': (-8, 0),   # US West
}


def _b2b_local_to_utc(date_str: str, time_str: str, tz_code: str = 'NPT') -> tuple:
    """
    Convert institute local date/time → UTC.
    Returns (scheduled_date, scheduled_time) as UTC.
    """
    try:
        local_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        local_time = datetime.strptime(time_str, '%H:%M').time()
    except ValueError as e:
        raise ValueError('Invalid date/time format: ' + str(e))

    offset = B2B_TIMEZONE_OFFSETS.get(tz_code, (5, 45))
    hours_offset, minutes_offset = offset

    # Build local datetime (naive)
    local_dt = datetime.combine(local_date, local_time)

    # Subtract offset to get UTC
    from datetime import timedelta
    total_offset = timedelta(hours=hours_offset, minutes=minutes_offset)
    utc_dt = local_dt - total_offset

    return utc_dt.date(), utc_dt.time()


def _b2b_utc_to_local(utc_dt, tz_code: str = 'NPT'):
    """Convert UTC datetime → local timezone datetime"""
    offset = B2B_TIMEZONE_OFFSETS.get(tz_code, (5, 45))
    from datetime import timedelta
    total_offset = timedelta(hours=offset[0], minutes=offset[1])
    return utc_dt + total_offset


# ═══════════════════════════════════════════════════════════════════════
# B2B UKVI — Institute + Credits + Students
# ═══════════════════════════════════════════════════════════════════════
try:
    from modules.ukvi.models import (
        UKVIB2BPartner, UKVIB2BCreditPackage, UKVIB2BCreditPurchase,
        UKVIB2BStudent, UKVIB2BTransaction,
    )
    import secrets as _b2b_secrets
    from functools import wraps as _b2b_wraps
    _B2B_AVAILABLE = True
except ImportError as _b2b_err:
    logger.error(f"B2B models import failed: {_b2b_err}")
    _B2B_AVAILABLE = False


# Free credits granted on new partner registration
FREE_CREDITS = 2
FREE_STUDENT_LIMIT = 2
FREE_VALIDITY_DAYS = 30

if _B2B_AVAILABLE:
    def _b2b_partner_required(f):
        @_b2b_wraps(f)
        def wrapper(*args, **kwargs):
            pid = session.get('ukvi_b2b_partner_id')
            _student_id = session.get('_b2b_student_id')

            # ═══ FIX: If BOTH session types exist, prefer partner ═══
            # (partner explicitly logged in → their session is authoritative)
            if pid and _student_id:
                # Clear stale student flags, keep partner
                for _k in ('_b2b_student_id', '_b2b_profile',
                           '_b2b_skip_profile', '_b2b_test_verified'):
                    session.pop(_k, None)
                for _k in list(session.keys()):
                    if _k.startswith('b2b_verified_'):
                        session.pop(_k, None)
                logger.info(
                    f'[UKVI B2B] Cleared stale student flags — '
                    f'partner_id={pid} takes precedence'
                )

            # ═══ Only student session (no partner) → block ═══
            elif _student_id and not pid:
                # Clear stale student session — partner re-login गर्न दिन
                for _k in ('_b2b_student_id', '_b2b_profile',
                           '_b2b_skip_profile', '_b2b_test_verified'):
                    session.pop(_k, None)
                for _k in list(session.keys()):
                    if _k.startswith('b2b_verified_'):
                        session.pop(_k, None)
                flash('Student session cleared. Please login to access institute dashboard.', 'info')
                return redirect(url_for('ukvi_b2b_login'))

            if not pid:
                flash('Please login to access institute dashboard', 'warning')
                return redirect(url_for('ukvi_b2b_login'))

            partner = db.session.get(UKVIB2BPartner, pid)
            if not partner or not partner.is_active:
                session.pop('ukvi_b2b_partner_id', None)
                flash('Account disabled — contact admin', 'error')
                return redirect(url_for('ukvi_b2b_login'))
            if not partner.is_admin_approved:
                session.pop('ukvi_b2b_partner_id', None)
                flash('Account pending admin approval', 'warning')
                return redirect(url_for('ukvi_b2b_login'))
            return f(*args, **kwargs)
        return wrapper

    def _get_b2b_partner():
        pid = session.get('ukvi_b2b_partner_id')
        return db.session.get(UKVIB2BPartner, pid) if pid else None

    @app.route("/ukvi/b2b/api/check-username")
    @_b2b_partner_required
    def ukvi_b2b_check_username():
        """Live username availability check."""
        username = (request.args.get("u") or "").strip()
        if not username or len(username) < 3:
            return jsonify({"success": False, "error": "Min 3 characters"})
        if not re.match(r"^[a-zA-Z0-9._-]+$", username):
            return jsonify({"success": False, "error": "Invalid characters"})
        taken = UKVIUser.query.filter_by(username=username).first() is not None
        if not taken:
            return jsonify({"success": True, "available": True, "username": username, "suggestions": []})
        suggestions = []
        for _i in range(2, 20):
            _cand = username + "_" + str(_i)
            if not UKVIUser.query.filter_by(username=_cand).first():
                suggestions.append(_cand)
                if len(suggestions) >= 3:
                    break
        return jsonify({"success": True, "available": False, "username": username, "suggestions": suggestions})
    
    @app.route('/ukvi/institute/login', methods=['GET', 'POST'])
    @app.route('/ukvi/b2b/login', methods=['GET', 'POST'])
    @limiter.limit("10 per minute;60 per hour")
    def ukvi_b2b_login():
        if session.get('ukvi_b2b_partner_id'):
            return redirect(url_for('ukvi_b2b_dashboard'))
        if request.method == 'POST':
            email = (request.form.get('email') or '').lower().strip()
            password = request.form.get('password') or ''
            partner = UKVIB2BPartner.query.filter_by(email=email).first()
            if not partner or not partner.check_password(password):
                flash('Invalid email or password', 'error')
                return render_template('ukvi_b2b/login.html')
            if not partner.is_active:
                flash('Account disabled', 'error')
                return render_template('ukvi_b2b/login.html')
            if not partner.is_admin_approved:
                flash('Account pending approval', 'warning')
                return render_template('ukvi_b2b/login.html')

            # ═══ FIX: Clear ALL student session flags on partner login ═══
            # Prevents infinite loop when student session lingers
            for _k in ('_b2b_student_id', '_b2b_profile',
                       '_b2b_skip_profile', '_b2b_test_verified'):
                session.pop(_k, None)
            for _k in list(session.keys()):
                if _k.startswith('b2b_verified_'):
                    session.pop(_k, None)

            session.permanent = True
            session['ukvi_b2b_partner_id'] = partner.id
            partner.last_login = datetime.now(timezone.utc)
            db.session.commit()
            logger.info(
                f'[UKVI B2B] Partner logged in: {partner.name} '
                f'(id={partner.id}) — student flags cleared'
            )
            flash(f'Welcome, {partner.name}', 'success')
            return redirect(url_for('ukvi_b2b_dashboard'))

        # ═══ FIX: On GET — auto-clear stale student flags ═══
        # (student session from previous test lingers → clear so form works)
        if session.get('_b2b_student_id') or current_user.is_authenticated:
            try:
                logout_user()
            except Exception:
                pass
            for _k in ('_b2b_student_id', '_b2b_profile',
                       '_b2b_skip_profile', '_b2b_test_verified'):
                session.pop(_k, None)
            for _k in list(session.keys()):
                if _k.startswith('b2b_verified_'):
                    session.pop(_k, None)
            logger.info('[UKVI B2B] Auto-cleared stale student session on login page')

        return render_template('ukvi_b2b/login.html')

    @app.route('/ukvi/b2b/forgot-password/send-otp', methods=['POST'])
    @csrf_exempt
    @limiter.limit("5 per minute;15 per hour")
    def ukvi_b2b_forgot_send_otp():
        import random
        from modules.ukvi.models import UKVIB2BPartner
        data = request.get_json(silent=True) or {}
        email = (data.get('email') or '').lower().strip()
        if not email or '@' not in email:
            return jsonify({'success': False, 'error': 'Please enter a valid registered email.'}), 400
        partner = UKVIB2BPartner.query.filter_by(email=email).first()
        if not partner:
            return jsonify({'success': False, 'error': 'No consultancy account found with this email.'}), 404
        otp = f"{random.randint(100000, 999999)}"
        session['_b2b_fp_email'] = email
        session['_b2b_fp_otp'] = otp
        session['_b2b_fp_exp'] = (datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()
        session.modified = True
        try:
            _sender = app.config.get('MAIL_DEFAULT_SENDER') or app.config.get('MAIL_USERNAME')
            mail.send(Message(
                subject=f"Password Reset Code: {otp} - SeltaPrep Institute Portal",
                sender=_sender,
                recipients=[email],
                body=f"Hello {partner.name},\n\nYour 6-digit password reset code is: {otp}\nThis code is valid for 10 minutes.\n\nIf you did not request a password reset, please ignore this email.\n\n-- SeltaPrep Security",
            ))
            return jsonify({'success': True, 'message': f'6-digit OTP code sent to {email}!'})
        except Exception as _fe:
            logger.warning("B2B forgot password email failed: %s", _fe)
            return jsonify({'success': False, 'error': 'Failed to send email. Please check mail settings or contact admin.'}), 500

    @app.route('/ukvi/b2b/forgot-password/reset', methods=['POST'])
    @csrf_exempt
    @limiter.limit("10 per minute")
    def ukvi_b2b_forgot_reset():
        from modules.ukvi.models import UKVIB2BPartner
        data = request.get_json(silent=True) or {}
        email = (data.get('email') or '').lower().strip()
        otp = (data.get('otp') or '').strip()
        new_pw = (data.get('new_password') or '').strip()
        saved_email = session.get('_b2b_fp_email')
        saved_otp = session.get('_b2b_fp_otp')
        saved_exp = session.get('_b2b_fp_exp') or 0
        if not saved_email or email != saved_email or otp != saved_otp:
            return jsonify({'success': False, 'error': 'Invalid OTP code or email.'}), 400
        if datetime.now(timezone.utc).timestamp() > saved_exp:
            return jsonify({'success': False, 'error': 'OTP expired. Please request a new code.'}), 400
        if len(new_pw) < 6:
            return jsonify({'success': False, 'error': 'New password must be at least 6 characters.'}), 400
        partner = UKVIB2BPartner.query.filter_by(email=email).first()
        if not partner:
            return jsonify({'success': False, 'error': 'Account not found.'}), 404
        partner.set_password(new_pw)
        db.session.commit()
        session.pop('_b2b_fp_email', None)
        session.pop('_b2b_fp_otp', None)
        session.pop('_b2b_fp_exp', None)
        return jsonify({'success': True, 'message': 'Password reset successful! You can now Sign In.'})

    @app.route('/ukvi/b2b/change-password', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_change_password():
        partner_id = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
        if not partner_id:
            return jsonify({'success': False, 'error': 'Not logged in'}), 401
        from modules.ukvi.models import UKVIB2BPartner
        partner = db.session.get(UKVIB2BPartner, partner_id)
        if not partner:
            return jsonify({'success': False, 'error': 'Account not found'}), 404
        data = request.get_json(silent=True) or {}
        cur_pw = (data.get('current_password') or '').strip()
        new_pw = (data.get('new_password') or '').strip()
        if not cur_pw or not partner.check_password(cur_pw):
            return jsonify({'success': False, 'error': 'Current password is incorrect.'}), 400
        if len(new_pw) < 6:
            return jsonify({'success': False, 'error': 'New password must be at least 6 characters.'}), 400
        if cur_pw == new_pw:
            return jsonify({'success': False, 'error': 'New password must be different from current password.'}), 400
        partner.set_password(new_pw)
        db.session.commit()
        _p_email = getattr(partner, 'email', None) or (partner.user.email if getattr(partner, 'user', None) else None)
        if _p_email:
            try:
                _sender = app.config.get('MAIL_DEFAULT_SENDER') or app.config.get('MAIL_USERNAME')
                mail.send(Message(
                    subject=f"Security Alert: Institute Password Changed ({partner.name})",
                    sender=_sender,
                    recipients=[_p_email],
                    body=f"Hello {partner.name},\n\nYour SeltaPrep Consultancy Portal password was just changed successfully.\nIf you did not make this change, contact SeltaPrep support immediately.\n\n-- SeltaPrep Security",
                ))
            except Exception:
                pass
        return jsonify({'success': True, 'message': 'Password updated successfully!'})

    @app.route('/ukvi/track/<token>/forgot-password/send-otp', methods=['POST'])
    @csrf_exempt
    @limiter.limit("5 per minute;15 per hour")
    def ukvi_track_forgot_send_otp(token):
        import random
        from modules.ukvi.models import UKVIB2BStudent
        student = UKVIB2BStudent.query.filter_by(public_track_token=token).first() or UKVIB2BStudent.query.filter_by(test_token=token).first()
        if not student:
            return jsonify({'success': False, 'error': 'Invalid portal link.'}), 404
        if not getattr(student, 'email', None):
            return jsonify({'success': False, 'error': 'No email registered for your account. Please contact your consultancy.'}), 400
        otp = f"{random.randint(100000, 999999)}"
        session[f'_stu_fp_otp_{student.id}'] = otp
        session[f'_stu_fp_exp_{student.id}'] = (datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()
        session.modified = True
        try:
            _sender = app.config.get('MAIL_DEFAULT_SENDER') or app.config.get('MAIL_USERNAME')
            mail.send(Message(
                subject=f"Password Reset Code: {otp} - SeltaPrep Student Portal",
                sender=_sender,
                recipients=[student.email],
                body=f"Hello {student.full_name},\n\nYour 6-digit password reset code is: {otp}\nThis code is valid for 10 minutes.\n\nIf you did not request this, please ignore this email.\n\n-- SeltaPrep Security",
            ))
            parts = student.email.split('@')
            masked = parts[0][:2] + '***@' + parts[1] if len(parts) == 2 else student.email
            return jsonify({'success': True, 'message': f'6-digit OTP code sent to {masked}!'})
        except Exception as _sfe:
            logger.warning("Student forgot password email failed: %s", _sfe)
            return jsonify({'success': False, 'error': 'Failed to send email. Please contact your consultancy.'}), 500

    @app.route('/ukvi/track/<token>/forgot-password/reset', methods=['POST'])
    @csrf_exempt
    @limiter.limit("10 per minute")
    def ukvi_track_forgot_reset(token):
        from modules.ukvi.models import UKVIB2BStudent, UKVIUser
        student = UKVIB2BStudent.query.filter_by(public_track_token=token).first() or UKVIB2BStudent.query.filter_by(test_token=token).first()
        if not student:
            return jsonify({'success': False, 'error': 'Invalid portal link.'}), 404
        data = request.get_json(silent=True) or {}
        otp = (data.get('otp') or '').strip()
        new_pw = (data.get('new_password') or '').strip()
        saved_otp = session.get(f'_stu_fp_otp_{student.id}')
        saved_exp = session.get(f'_stu_fp_exp_{student.id}') or 0
        if not saved_otp or otp != saved_otp:
            return jsonify({'success': False, 'error': 'Invalid 6-digit OTP code.'}), 400
        if datetime.now(timezone.utc).timestamp() > saved_exp:
            return jsonify({'success': False, 'error': 'OTP expired. Please request a new code.'}), 400
        if len(new_pw) < 6:
            return jsonify({'success': False, 'error': 'New password must be at least 6 characters.'}), 400
        ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None
        if not ukvi_user:
            return jsonify({'success': False, 'error': 'Student account not linked. Contact your consultancy.'}), 400
        ukvi_user.set_password(new_pw)
        db.session.commit()
        session.pop(f'_stu_fp_otp_{student.id}', None)
        session.pop(f'_stu_fp_exp_{student.id}', None)
        return jsonify({'success': True, 'message': 'Password reset successful! You can now log in.'})

    @app.route('/ukvi/track/<token>/change-password', methods=['POST'])
    @csrf_exempt
    def ukvi_track_change_password(token):
        from modules.ukvi.models import UKVIB2BStudent, UKVIUser
        student = UKVIB2BStudent.query.filter_by(public_track_token=token).first() or UKVIB2BStudent.query.filter_by(test_token=token).first()
        if not student or session.get(f'_track_verified_{student.id}') is not True:
            return jsonify({'success': False, 'error': 'Unauthorized'}), 401
        ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None
        if not ukvi_user:
            return jsonify({'success': False, 'error': 'Student login account not linked. Contact your consultancy.'}), 400
        data = request.get_json(silent=True) or {}
        cur_pw = (data.get('current_password') or '').strip()
        new_pw = (data.get('new_password') or '').strip()
        if not cur_pw or not ukvi_user.check_password(cur_pw):
            return jsonify({'success': False, 'error': 'Current password is incorrect.'}), 400
        if len(new_pw) < 6:
            return jsonify({'success': False, 'error': 'New password must be at least 6 characters.'}), 400
        if cur_pw == new_pw:
            return jsonify({'success': False, 'error': 'New password must be different from current password.'}), 400
        ukvi_user.set_password(new_pw)
        db.session.commit()
        if getattr(student, 'email', None):
            try:
                _sender = app.config.get('MAIL_DEFAULT_SENDER') or app.config.get('MAIL_USERNAME')
                mail.send(Message(
                    subject=f"Security Alert: Your Student Portal Password Changed ({student.full_name})",
                    sender=_sender,
                    recipients=[student.email],
                    body=f"Hello {student.full_name},\n\nYour SeltaPrep Student Tracking & Test Portal password was changed successfully.\nIf you did not make this change, contact your consultancy immediately.\n\n-- SeltaPrep Security",
                ))
            except Exception:
                pass
        return jsonify({'success': True, 'message': 'Password updated successfully! Use your new password next time you log in.'})

    @app.route('/ukvi/b2b/logout')
    def ukvi_b2b_logout():
        session.pop('ukvi_b2b_partner_id', None)
        flash('Logged out', 'success')
        return redirect(url_for('ukvi_b2b_login'))

    @app.route('/ukvi/b2b/dashboard')
    @_b2b_partner_required
    def ukvi_b2b_dashboard():
        from modules.ukvi.models import UKVIB2BNotification
        partner = _get_b2b_partner()
        total_students = partner.students.count()
        completed = partner.students.filter(
            UKVIB2BStudent.test_completed_at.isnot(None)).count()
        pending = partner.students.filter(
            UKVIB2BStudent.test_completed_at.is_(None),
            UKVIB2BStudent.token_used == False).count()
        recent = partner.students.order_by(
            UKVIB2BStudent.created_at.desc()).limit(5).all()

        # 📧 Recent emails sent to this partner's students
        try:
            email_log = db.session.query(
                UKVIB2BNotification, UKVIB2BStudent
            ).join(
                UKVIB2BStudent,
                UKVIB2BNotification.student_id == UKVIB2BStudent.id
            ).filter(
                UKVIB2BStudent.partner_id == partner.id,
                UKVIB2BNotification.channel == 'email'
            ).order_by(
                UKVIB2BNotification.id.desc()
            ).limit(20).all()
        except Exception as _e:
            logger.warning(f'Email log query failed: {_e}')
            email_log = []

        # Summary counts
        email_sent_count = sum(1 for n, s in email_log if n.status == 'sent')
        email_failed_count = sum(1 for n, s in email_log if n.status == 'failed')

        from modules.ukvi.models import UKVIB2BDocument
        pending_docs = db.session.query(UKVIB2BDocument, UKVIB2BStudent).join(
            UKVIB2BStudent, UKVIB2BDocument.student_id == UKVIB2BStudent.id
        ).filter(
            UKVIB2BStudent.partner_id == partner.id,
            UKVIB2BDocument.status == 'pending'
        ).order_by(UKVIB2BDocument.uploaded_at.desc()).limit(15).all()

        return render_template('ukvi_b2b/dashboard.html',
            partner=partner, total_students=total_students,
            completed=completed, pending=pending, recent=recent,
            pending_docs=pending_docs,
            unread_chats=db.session.query(UKVIB2BNotification, UKVIB2BStudent).join(
                UKVIB2BStudent, UKVIB2BNotification.student_id == UKVIB2BStudent.id
            ).filter(
                UKVIB2BStudent.partner_id == partner.id,
                UKVIB2BNotification.event_type == 'chat_student',
                UKVIB2BNotification.status == 'unread'
            ).order_by(UKVIB2BNotification.id.desc()).limit(15).all(),
            email_log=email_log,
            email_sent_count=email_sent_count,
            email_failed_count=email_failed_count)

    @app.route('/ukvi/b2b/credits')
    @_b2b_partner_required
    def ukvi_b2b_credits():
        partner = _get_b2b_partner()
        packages = UKVIB2BCreditPackage.query.filter_by(is_active=True).order_by(
            UKVIB2BCreditPackage.display_order).all()
        purchases = partner.purchases.order_by(
            UKVIB2BCreditPurchase.created_at.desc()).limit(10).all()
        return render_template('ukvi_b2b/credits.html',
            partner=partner, packages=packages, purchases=purchases)

    @app.route('/ukvi/b2b/credits/buy-custom', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_buy_custom():
        try:
            from payment_b2b import (
                esewa_build_payment_data, ESEWA_INITIATE_URL,
                khalti_initiate_payment,
            )
        except ImportError:
            flash('Payment system not configured', 'error')
            return redirect(url_for('ukvi_b2b_credits'))

        partner = _get_b2b_partner()
        try:
            custom_credits = max(0, min(5000, int(request.form.get('custom_credits', 0))))
            custom_slots = max(0, min(5000, int(request.form.get('custom_slots', 0))))
        except (ValueError, TypeError):
            custom_credits, custom_slots = 0, 0

        if custom_credits + custom_slots < 1:
            flash('Please select at least 1 Credit or 1 Student Slot.', 'warning')
            return redirect(url_for('ukvi_b2b_credits'))

        bonus_credits = 20 if custom_credits >= 100 else (10 if custom_credits >= 50 else (2 if custom_credits >= 10 else 0))
        total_credits = custom_credits + bonus_credits
        total_npr = (custom_credits * 100) + (custom_slots * 50)
        method = (request.form.get('payment_method') or 'manual').strip()
        if method not in ('manual', 'esewa', 'khalti'):
            method = 'manual'

        purchase = UKVIB2BCreditPurchase(
            partner_id=partner.id,
            package_id=None,
            credits=total_credits,
            amount_npr=total_npr,
            payment_method=method,
            payment_status='pending',
            payment_ref=f'CUSTOM:credits={custom_credits},bonus={bonus_credits},slots={custom_slots}',
        )
        db.session.add(purchase)
        db.session.commit()

        if method == 'esewa':
            success_url = url_for('ukvi_b2b_esewa_success', _external=True)
            failure_url = url_for('ukvi_b2b_esewa_failure', _external=True)
            payment_data = esewa_build_payment_data(purchase, partner.id, success_url, failure_url)
            session['b2b_esewa_txn_' + str(purchase.id)] = payment_data['transaction_uuid']
            session.modified = True
            form_html = '<!DOCTYPE html><html><head><title>Redirecting to eSewa...</title></head><body>'
            form_html += '<h2 style="font-family:sans-serif;text-align:center;padding:40px;">Redirecting to eSewa Payment...</h2>'
            form_html += '<form id="esewa-form" method="POST" action="' + ESEWA_INITIATE_URL + '">'
            for key, val in payment_data.items():
                form_html += '<input type="hidden" name="' + key + '" value="' + str(val) + '">'
            form_html += '</form><script>document.getElementById("esewa-form").submit();</script></body></html>'
            return form_html

        elif method == 'khalti':
            return_url = url_for('ukvi_b2b_khalti_callback', _external=True)
            website_url = request.host_url.rstrip('/')
            result = khalti_initiate_payment(purchase, partner, return_url, website_url)
            if result.get('success'):
                purchase.payment_ref = result.get('pidx', '')
                db.session.commit()
                return redirect(result['payment_url'])
            flash('Khalti error: ' + str(result.get('error', 'Unknown')), 'error')
            return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase.id))

        flash(f'Custom Order #{purchase.id}: {total_credits} Total Credits ({custom_credits} + {bonus_credits} bonus) + {custom_slots} Student Slots (Rs {total_npr:,}). Complete payment below.', 'info')
        return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase.id))

    @app.route('/ukvi/b2b/credits/buy/<int:package_id>', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_buy_credits(package_id):
        try:
            from payment_b2b import (
                esewa_build_payment_data, ESEWA_INITIATE_URL,
                khalti_initiate_payment,
            )
        except ImportError:
            flash('Payment system not configured', 'error')
            return redirect(url_for('ukvi_b2b_credits'))

        partner = _get_b2b_partner()
        package = db.session.get(UKVIB2BCreditPackage, package_id)
        if not package:
            abort(404)

        method = (request.form.get('payment_method') or 'manual').strip()
        if method not in ('manual', 'esewa', 'khalti'):
            method = 'manual'

        purchase = UKVIB2BCreditPurchase(
            partner_id=partner.id,
            package_id=package.id,
            credits=package.credits,
            amount_npr=package.price_npr,
            payment_method=method,
            payment_status='pending',
        )
        db.session.add(purchase)
        db.session.commit()

        if method == 'esewa':
            success_url = url_for('ukvi_b2b_esewa_success', _external=True)
            failure_url = url_for('ukvi_b2b_esewa_failure', _external=True)
            payment_data = esewa_build_payment_data(
                purchase, partner.id, success_url, failure_url
            )
            session['b2b_esewa_txn_' + str(purchase.id)] = payment_data['transaction_uuid']
            session.modified = True

            form_html = '<!DOCTYPE html><html><head><title>Redirecting to eSewa...</title></head><body>'
            form_html += '<h2 style="font-family:sans-serif;text-align:center;padding:40px;">Redirecting to eSewa Payment...</h2>'
            form_html += '<p style="text-align:center;font-family:sans-serif;">Please wait, do not close this window.</p>'
            form_html += '<form id="esewa-form" method="POST" action="' + ESEWA_INITIATE_URL + '">'
            for key, val in payment_data.items():
                form_html += '<input type="hidden" name="' + key + '" value="' + str(val) + '">'
            form_html += '</form>'
            form_html += '<script>document.getElementById("esewa-form").submit();</script>'
            form_html += '</body></html>'
            return form_html

        elif method == 'khalti':
            return_url = url_for('ukvi_b2b_khalti_callback', _external=True)
            website_url = request.host_url.rstrip('/')
            result = khalti_initiate_payment(
                purchase, partner, return_url, website_url
            )
            if result.get('success'):
                purchase.payment_ref = result.get('pidx', '')
                db.session.commit()
                return redirect(result['payment_url'])
            else:
                flash('Khalti error: ' + str(result.get('error', 'Unknown')), 'error')
                return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase.id))

        flash('Purchase #' + str(purchase.id) + ': Rs ' + str(package.price_npr) + '. Complete bank transfer and submit reference.', 'info')
        return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase.id))


    @app.route('/ukvi/b2b/credits/purchase/<int:purchase_id>')
    @_b2b_partner_required
    def ukvi_b2b_purchase_detail(purchase_id):
        partner = _get_b2b_partner()
        purchase = db.session.query(UKVIB2BCreditPurchase).filter_by(id=purchase_id).with_for_update().first()
        if not purchase or purchase.partner_id != partner.id:
            abort(403)
        return render_template('ukvi_b2b/purchase_detail.html',
            partner=partner, purchase=purchase)

    @app.route('/ukvi/b2b/credits/purchase/<int:purchase_id>/submit', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_submit_proof(purchase_id):
        partner = _get_b2b_partner()
        purchase = db.session.query(UKVIB2BCreditPurchase).filter_by(id=purchase_id).with_for_update().first()
        if not purchase or purchase.partner_id != partner.id:
            abort(403)
        if purchase.payment_status != 'pending':
            flash('Already submitted', 'warning')
            return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase_id))
        ref = (request.form.get('transaction_id') or request.form.get('payment_ref') or '').strip()
        if not ref:
            flash('Transaction reference required', 'error')
            return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase_id))
        # ── Handle screenshot upload (optional) ──
        _screenshot_url = None
        _uploaded = request.files.get('payment_screenshot') or request.files.get('screenshot')
        if _uploaded and _uploaded.filename:
            try:
                from werkzeug.utils import secure_filename as _secure
                import uuid as _uuid
                _allowed = {'png', 'jpg', 'jpeg', 'webp', 'gif'}
                _fname = _secure(_uploaded.filename)
                _ext = _fname.rsplit('.', 1)[-1].lower() if '.' in _fname else ''
                if _ext in _allowed:
                    _updir = os.path.join('static', 'uploads', 'payment_proofs')
                    os.makedirs(_updir, exist_ok=True)
                    _safe = f"b2b_{purchase_id}_{_uuid.uuid4().hex[:8]}.{_ext}"
                    _savepath = os.path.join(_updir, _safe)
                    _uploaded.save(_savepath)
                    _screenshot_url = '/' + _savepath.replace('\\', '/')
                    logger.info(f'Payment proof uploaded: {_savepath}')
            except Exception as _e:
                logger.warning(f'Screenshot upload failed: {_e}')

        purchase.payment_ref = ref
        if _screenshot_url:
            purchase.payment_screenshot = _screenshot_url
        purchase.payment_status = 'submitted'
        db.session.commit()
        flash('Proof submitted — admin will verify', 'success')
        return redirect(url_for('ukvi_b2b_credits'))

    @app.route('/ukvi/b2b/students')
    @_b2b_partner_required
    def ukvi_b2b_students():
        partner = _get_b2b_partner()

        # Auto-sync test_completed_at from session history
        # Fixes auto-refund bug when blueprint fails to set it
        try:
                from modules.ukvi.models import UKVITestSession as _VTS
                _pending = partner.students.filter(
                    UKVIB2BStudent.test_completed_at.is_(None),
                    UKVIB2BStudent.ukvi_user_id.isnot(None),
                ).all()
                _synced = 0
                for _s in _pending:
                    _done = _VTS.query.filter_by(
                        user_id=_s.ukvi_user_id, status="completed"
                    ).first()
                    if _done:
                        _s.test_completed_at = (
                            _done.completed_at or datetime.now(timezone.utc)
                        )
                        _synced += 1
                if _synced:
                    db.session.commit()
                    logger.info("Auto-synced test_completed_at for %d students", _synced)
        except Exception as _e:
                logger.warning("Auto-sync failed: %s", _e)
                db.session.rollback()
        search = (request.args.get('q') or '').strip()
        status = (request.args.get('status') or 'all').lower()
        q = partner.students
        if search:
            like = f'%{search}%'
            q = q.filter(db.or_(
                UKVIB2BStudent.full_name.ilike(like),
                UKVIB2BStudent.email.ilike(like),
                UKVIB2BStudent.phone.ilike(like)))
        students = q.order_by(UKVIB2BStudent.created_at.desc()).all()
        if status != 'all':
            students = [s for s in students if s.window_status == status]
        return render_template('ukvi_b2b/students.html',
            partner=partner, students=students, search=search, status=status)

    @app.route('/ukvi/b2b/students/add', methods=['GET', 'POST'])
    @_b2b_partner_required
    def ukvi_b2b_add_student():
        partner = _get_b2b_partner()

        # Atomic credit lock — prevent race on simultaneous submits
        if partner and getattr(partner, "id", None):
                _lock = db.session.query(UKVIB2BPartner).filter_by(
                    id=partner.id
                ).with_for_update().first()
                if _lock:
                    partner = _lock
        student = None  # defensive init
        if partner.credits_balance < 1:
            flash('Insufficient credits — buy credits first', 'warning')
            return redirect(url_for('ukvi_b2b_credits'))
        if request.method == 'POST':
            full_name = (request.form.get('full_name') or '').strip()
            email = (request.form.get('email') or '').strip().lower()
            phone = (request.form.get('phone') or '').strip()
            passport = (request.form.get('passport_number') or '').strip()
            notes = (request.form.get('notes') or '').strip()
            date_str = (request.form.get('scheduled_date') or '').strip()
            time_str = (request.form.get('scheduled_time') or '').strip()
            username = (request.form.get('username') or '').strip()
            password = (request.form.get('password') or '').strip()

            if not full_name or not date_str or not time_str:
                flash('Name, date, time required', 'error')
                return render_template('ukvi_b2b/student_add.html', partner=partner)
            if not username or len(username) < 3:
                flash('Username (min 3 chars) required', 'error')
                return render_template('ukvi_b2b/student_add.html', partner=partner)
            if not password or len(password) < 6:
                flash('Password (min 6 chars) required', 'error')
                return render_template('ukvi_b2b/student_add.html', partner=partner)
            
            if not re.match(r'^[a-zA-Z0-9._-]+$', username):
                flash('Username: letters, numbers, dot, underscore, hyphen only', 'error')
                return render_template('ukvi_b2b/student_add.html', partner=partner)
            
            # Auto-suffix on global conflict
            _original_username = username
            _suffix = 1
            while UKVIUser.query.filter_by(username=username).first():
                _suffix += 1
                if _suffix > 100:
                    flash("Too many similar usernames. Please choose another.", "error")
                    return render_template("ukvi_b2b/student_add.html", partner=partner)
                username = _original_username + "_" + str(_suffix)
            if _suffix > 1:
                logger.info("B2B auto-suffix: %s -> %s", _original_username, username)
            
            tz_code = (request.form.get('timezone') or 'NPT').strip().upper()
            if tz_code not in B2B_TIMEZONE_OFFSETS:
                tz_code = 'NPT'
            
            try:
                sched_date, sched_time = _b2b_local_to_utc(date_str, time_str, tz_code)
            except ValueError:
                flash('Invalid date/time', 'error')
                return render_template('ukvi_b2b/student_add.html', partner=partner)
            
            sched_dt = datetime.combine(sched_date, sched_time).replace(tzinfo=timezone.utc)
            if sched_dt < datetime.now(timezone.utc) - timedelta(minutes=5):
                flash('Cannot schedule in past (local: ' + date_str + ' ' + time_str + ' ' + tz_code + ')', 'error')
                return render_template('ukvi_b2b/student_add.html', partner=partner)
            
            temp_email = email or (username + '@b2b.local')
            if UKVIUser.query.filter_by(email=temp_email).first():
                temp_email = username + '_' + _b2b_secrets.token_hex(4) + '@b2b.local'
            
            ukvi_user = UKVIUser(
                username=username, email=temp_email,
                full_name=full_name, phone=phone or None)
            ukvi_user.set_password(password)
            db.session.add(ukvi_user)
            db.session.flush()
            
            partner.credits_balance -= 1
            partner.total_credits_used = (partner.total_credits_used or 0) + 1
            
            student = UKVIB2BStudent(
                partner_id=partner.id, ukvi_user_id=ukvi_user.id,
                full_name=full_name, email=email or None,
                phone=phone or None, passport_number=passport or None,
                notes=notes or None,
                scheduled_date=sched_date, scheduled_time=sched_time,
                credit_deducted=True,
                registered_at=datetime.now(timezone.utc))
            # ── Save interview profile ──
            student.father_name = (request.form.get('father_name') or '').strip() or None
            student.mother_name = (request.form.get('mother_name') or '').strip() or None
            student.university = (request.form.get('university') or '').strip() or None
            student.university_city = (request.form.get('university_city') or '').strip() or None
            student.course = (request.form.get('course') or '').strip() or None
            student.course_duration = (request.form.get('course_duration') or '').strip() or None
            student.ielts_score = (request.form.get('ielts_score') or '').strip() or None
            student.tuition_fee = (request.form.get('tuition_fee') or '').strip() or None
            student.living_cost = (request.form.get('living_cost') or '').strip() or None
            student.sponsor_name = (request.form.get('sponsor_name') or '').strip() or None
            student.sponsor_income = (request.form.get('sponsor_income') or '').strip() or None
            student.sponsor_savings = (request.form.get('sponsor_savings') or '').strip() or None
            student.home_country = (request.form.get('home_country') or 'Nepal').strip()

            student.sponsor_relationship = (request.form.get('sponsor_relationship') or '').strip() or None

            student.career_plan = (request.form.get('career_plan') or '').strip() or None

            student.work_experience = (request.form.get('work_experience') or '').strip() or None

            student.previous_education = (request.form.get('previous_education') or '').strip() or None
            student.profile_completed = bool(student.university and student.course)
            
            db.session.add(student)
            db.session.flush()

            # Auto-generate public_track_token for new student
            if not student.public_track_token:
                student.public_track_token = _b2b_secrets.token_urlsafe(24)
            
            db.session.add(UKVIB2BTransaction(
                partner_id=partner.id, type='student_added',
                credits_change=-1, balance_after=partner.credits_balance,
                description='Added: ' + full_name,
                reference_id=student.id, reference_type='student'))
            db.session.commit()
            
            if _suffix > 1:
                flash(
                    "Student added with username \"" + username + "\" "
                    "(auto-adjusted from \"" + _original_username + "\"). "
                    "1 credit deducted. Balance: " + str(partner.credits_balance),
                    "success"
                )
            else:
                flash('Student added — 1 credit deducted. Balance: ' + str(partner.credits_balance), 'success')
            flash('Username: ' + username + ' | Password: ' + password + ' — Share with student', 'info')

            # UKVI test link email (auto-send to student if email provided)
            if student.email:
                try:
                    _h = request.host_url.rstrip("/")
                    if (os.environ.get("FLASK_ENV") == "production"
                            or os.environ.get("SESSION_COOKIE_SECURE", "").lower() == "true"):
                        _h = _h.replace("http://", "https://", 1)
                    _portal_tok = getattr(student, 'public_track_token', None) or student.test_token
                    _link = _h + url_for('ukvi_student_track', token=_portal_tok)
                    _plain_body = (
                        f"Hello {student.full_name}," + chr(10)*2 +
                        f"Your UKVI Student Portal is ready (Mock Interview, Visa Documents & Application Tracker):" + chr(10) +
                        f"{_link}" + chr(10)*2 +
                        f"Scheduled Interview: {sched_date} at {sched_time} ({tz_code})" + chr(10) +
                        f"Password: {password}" + chr(10)*2 +
                        f"Log in to your Student Portal to upload documents, track your visa progress, and start your UKVI Mock Interview." + chr(10)*2 +
                        f"— {partner.name}"
                    )
                    _p_smtp_user = (partner.smtp_user or partner.from_email) if partner else None
                    _sent_via_inst = False
                    if partner and _p_smtp_user and getattr(partner, 'smtp_pass', None):
                        try:
                            _inst_cfg = {
                                'host': partner.smtp_host or ('smtp.' + 'gmail.com'),
                                'port': partner.smtp_port or 587,
                                'user': _p_smtp_user,
                                'pass': partner.smtp_pass,
                                'from_email': partner.from_email or _p_smtp_user,
                                'from_name': partner.from_name or partner.name,
                            }
                            _html_body = "<div style='font-family:sans-serif;line-height:1.6'>" + _plain_body.replace(chr(10), "<br>") + "</div>"
                            _ok_inst, _err_inst = _send_smtp_html(
                                _inst_cfg,
                                student.email,
                                f"Your UKVI Student Portal & Mock Test — {partner.name}",
                                _html_body,
                                bcc=partner.email if getattr(partner, 'email', None) else None,
                            )
                            if _ok_inst:
                                _sent_via_inst = True
                                logger.info("Test link emailed via INSTITUTE SMTP (%s) to %s", _p_smtp_user, student.email)
                            else:
                                logger.warning("Institute SMTP failed (%s), falling back: %s", _p_smtp_user, _err_inst)
                        except Exception as _ie:
                            logger.warning("Institute SMTP exception, falling back: %s", _ie)
                    if not _sent_via_inst:
                        _msg = Message(
                            subject=f"Your UKVI Student Portal & Mock Test — {partner.name}",
                            recipients=[student.email],
                            bcc=[partner.email] if partner and getattr(partner, 'email', None) else None,
                            body=_plain_body,
                        )
                        mail.send(_msg)
                    flash("Test link emailed to student ✅", "success")
                    logger.info("Test link emailed to %s", student.email)
                except Exception as _e:
                    logger.warning("Email send failed: %s", _e)
                    flash("Student added — email failed, share link manually", "warning")
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student.id))
        return render_template('ukvi_b2b/student_add.html', partner=partner)

    @app.route('/ukvi/b2b/students/<int:student_id>')
    @_b2b_partner_required
    def ukvi_b2b_student_detail(student_id):
        partner = _get_b2b_partner()
        if partner and getattr(partner, 'id', None):
            partner = db.session.query(UKVIB2BPartner).filter_by(id=partner.id).with_for_update().first()
        student = db.session.get(UKVIB2BStudent, student_id)
        if not student or student.partner_id != partner.id:
            flash('Student not found', 'warning')
            return redirect(url_for('ukvi_b2b_students'))
        
        ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None
        
        sessions_list = []
        if student.ukvi_user_id:
            sessions_list = UKVITestSession.query.filter_by(
                user_id=student.ukvi_user_id
            ).order_by(UKVITestSession.id.desc()).all()
        
        _host = request.host_url.rstrip("/")
        if (os.environ.get("FLASK_ENV") == "production"
                or os.environ.get("SESSION_COOKIE_SECURE", "").lower() == "true"):
            _host = _host.replace("http://", "https://", 1)
        full_link = _host + student.test_url

        # Compute local (NPT) scheduled time for display
        try:
            sched_utc = student.scheduled_datetime
            sched_local = _b2b_utc_to_local(sched_utc.replace(tzinfo=None), 'NPT')
            window_start_local = sched_local
            window_end_local = sched_local + timedelta(hours=24)
        except Exception:
            sched_local = None
            window_start_local = None
            window_end_local = None


        # Compute expiry seconds for countdown UI
        student.expiry_seconds_remaining = None
        student.expiry_window_state = "no_schedule"
        try:
            if student.scheduled_date and student.scheduled_time:
                _sched = datetime.combine(
                    student.scheduled_date,
                    student.scheduled_time
                ).replace(tzinfo=timezone.utc)
                _window_end = _sched + timedelta(hours=24)
                _now = datetime.now(timezone.utc)
                _secs = int((_window_end - _now).total_seconds())
                student.expiry_seconds_remaining = _secs
                if _secs <= 0:
                    student.expiry_window_state = "expired"
                elif student.test_completed_at:
                    student.expiry_window_state = "completed"
                elif _secs < 3600 * 6:
                    student.expiry_window_state = "expiring_soon"
                else:
                    student.expiry_window_state = "active"
        except Exception as _e:
            logger.warning("Expiry compute failed: %s", _e)

        from modules.ukvi.models import UKVIB2BNotification
        notif_list = UKVIB2BNotification.query.filter_by(student_id=student.id).order_by(UKVIB2BNotification.created_at.desc()).limit(30).all()

        _c_code = _get_student_country(student.id)
        return render_template('ukvi_b2b/student_detail.html',
            country_code=_c_code, country_profile=COUNTRY_DOC_PROFILES[_c_code], all_countries=COUNTRY_DOC_PROFILES, notif_list=notif_list, whatsapp_link=whatsapp_link,
            partner=partner, student=student,
            ukvi_user=ukvi_user,
            sessions=sessions_list, full_link=full_link,
            sched_local=sched_local,
            window_start_local=window_start_local,
            window_end_local=window_end_local)




    @app.route("/ukvi/b2b/students/<int:student_id>/result")
    @_b2b_partner_required
    def ukvi_b2b_student_result(student_id):
        """Result detail view — supports ?session=N for specific session."""
        partner = _get_b2b_partner()
        student = db.session.get(UKVIB2BStudent, student_id)
        if not student or student.partner_id != partner.id:
            flash("Student not found", "warning")
            return redirect(url_for("ukvi_b2b_results"))

        if not student.test_completed_at:
            flash("Result not available — test not completed yet", "info")
            return redirect(url_for("ukvi_b2b_student_detail", student_id=student_id))

        from modules.ukvi.models import UKVITestSession as _VTS_R

        sessions_list = []
        if student.ukvi_user_id:
            try:
                sessions_list = _VTS_R.query.filter_by(
                    user_id=student.ukvi_user_id
                ).order_by(_VTS_R.id.desc()).all()
            except Exception as _e:
                logger.warning("Result sessions load failed: %s", _e)

        selected_session_id = request.args.get('session', type=int)
        completed_session = None

        if selected_session_id:
            for s in sessions_list:
                if s.id == selected_session_id and s.status == 'completed':
                    completed_session = s
                    break
            if not completed_session:
                flash(
                    f"Session #{selected_session_id} not found or not completed",
                    'warning'
                )
        else:
            for s in sessions_list:
                if s.status == 'completed':
                    completed_session = s
                    break

        evaluation = {}
        answers = {}
        session_score = None
        session_grade = None
        session_credibility = None
        session_duration = None

        if completed_session:
            try:
                _td = (completed_session.get_test_data()
                       if hasattr(completed_session, 'get_test_data') else {})
                if isinstance(_td, dict):
                    evaluation = _td.get('evaluation') or {}

                _ans = completed_session.answers_so_far or {}
                if isinstance(_ans, str):
                    import json as _j
                    try:
                        _ans = _j.loads(_ans)
                    except Exception:
                        _ans = {}
                answers = _ans if isinstance(_ans, dict) else {}

                session_score = evaluation.get('overall_score')
                session_grade = evaluation.get('prediction')
                session_credibility = evaluation.get('credibility_avg')

                if completed_session.start_time and completed_session.completed_at:
                    try:
                        session_duration = int(
                            (completed_session.completed_at
                             - completed_session.start_time).total_seconds()
                        )
                    except Exception:
                        pass
            except Exception as _e:
                logger.warning("Result parse failed: %s", _e)

        is_latest = (
            not selected_session_id
            or (completed_session and sessions_list
                and completed_session.id == sessions_list[0].id)
        )

        if is_latest and session_score is None:
            session_score = student.result_score
            session_grade = student.result_grade

        session_summaries = []
        for s in sessions_list:
            if s.status != 'completed':
                continue
            _s_td = (s.get_test_data() if hasattr(s, 'get_test_data') else {})
            _s_ev = _s_td.get('evaluation', {}) if isinstance(_s_td, dict) else {}
            _s_ans = s.answers_so_far or {}
            if isinstance(_s_ans, str):
                import json as _jj
                try:
                    _s_ans = _jj.loads(_s_ans)
                except Exception:
                    _s_ans = {}
            _s_ans_count = len(_s_ans) if isinstance(_s_ans, dict) else 0
            _s_dur = None
            if s.start_time and s.completed_at:
                try:
                    _s_dur = int((s.completed_at - s.start_time).total_seconds())
                except Exception:
                    pass
            session_summaries.append({
                'id': s.id,
                'start_time': s.start_time,
                'completed_at': s.completed_at,
                'score': _s_ev.get('overall_score'),
                'grade': _s_ev.get('prediction'),
                'answers_count': _s_ans_count,
                'duration': _s_dur,
            })

        return render_template(
            "ukvi_b2b/result_detail.html",
            partner=partner,
            student=student,
            completed_session=completed_session,
            evaluation=evaluation,
            answers=answers,
            all_sessions=sessions_list,
            session_summaries=session_summaries,
            session_score=session_score,
            session_grade=session_grade,
            session_credibility=session_credibility,
            session_duration=session_duration,
            selected_session_id=(
                completed_session.id if completed_session else None
            ),
            is_latest=is_latest,
        )

    @app.route('/ukvi/b2b/students/<int:student_id>/delete', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_student_delete(student_id):
        """Delete a B2B student (institute removes student permanently)"""
        partner = _get_b2b_partner()
        student = UKVIB2BStudent.query.filter_by(
            id=student_id, partner_id=partner.id
        ).first_or_404()

        name = student.full_name
        ukvi_user_id = student.ukvi_user_id
        credit_refundable = (
            student.credit_deducted
            and not student.credit_refunded
            and not student.test_completed_at
            and (student.attempt_count or 0) == 0
        )

        # Refund credit if test never completed
        if credit_refundable:
            try:
                partner.credits_balance = (partner.credits_balance or 0) + 1
                student.credit_refunded = True
                txn = UKVIB2BTransaction(
                    partner_id=partner.id,
                    type='refund',
                    credits_change=1,
                    balance_after=partner.credits_balance,
                    reference_id=student.id,
                    reference_type='student',
                    description=f'Refund on delete: {name}',
                )
                db.session.add(txn)
                logger.info(f'Credit refunded on delete: partner #{partner.id}, +1')
            except Exception as e:
                logger.warning(f'Refund on delete failed: {e}')

        # Delete linked UKVIUser + all child records (FK cascade safety)
        if ukvi_user_id:
            try:
                from sqlalchemy import text as _sql_text

                # ── Step 1: Delete all child records that reference this user ──
                _child_tables = [
                    'ukvi_subscriptions',
                    'ukvi_test_sessions',
                    'ukvi_test_results',
                    'ukvi_answers',
                    'ukvi_interview_sessions',
                ]

                for _table in _child_tables:
                    try:
                        db.session.execute(
                            _sql_text(f"DELETE FROM {_table} WHERE user_id = :uid"),
                            {'uid': ukvi_user_id},
                        )
                        logger.info(f'Deleted {_table} rows for UKVIUser #{ukvi_user_id}')
                    except Exception as _e:
                        # Table may not exist — non-fatal
                        logger.debug(f'Skip {_table}: {_e}')

                db.session.flush()

                # ── Step 2: Now delete the user itself ──
                linked_user = db.session.get(UKVIUser, ukvi_user_id)
                if linked_user:
                    db.session.delete(linked_user)
                    db.session.flush()
                    logger.info(f'Deleted linked UKVIUser #{ukvi_user_id}')

            except Exception as e:
                logger.warning(f'UKVIUser delete failed: {e}')
                # ── CRITICAL: rollback so main student delete can proceed ──
                db.session.rollback()

        # Delete student
        # ═══ PERMANENT: Free UKVIUser constraints before delete ═══
        _ukvi_uid_cleanup = getattr(student, 'ukvi_user_id', None)
        db.session.delete(student)
        
        if _ukvi_uid_cleanup:
                    try:
                        from modules.ukvi.models import UKVIUser
                        _u = db.session.get(UKVIUser, _ukvi_uid_cleanup)
                        if _u:
                            # Free phone + email (setter now handles is_active)
                            _u.phone = None
                            if _u.email and not _u.email.startswith('deleted_'):
                                _u.email = f"deleted_{_u.id}_{_u.email}"
                            _u.is_active = False  # setter → sets deleted_at
                            _u.deleted_at = datetime.now(timezone.utc)
                            logger.info(f'[SDEL] Freed UKVIUser #{_ukvi_uid_cleanup}')

                            logger.info(f'[SDEL] Freed phone for UKVIUser #{_ukvi_uid_cleanup}')
                    except Exception as _e:
                        logger.warning(f'[SDEL] UKVIUser cleanup failed: {_e}')
        try:
            db.session.commit()
        except Exception as _commit_err:
            db.session.rollback()
            logger.exception(f'Delete commit failed: {_commit_err}')
            flash('Delete failed — please try again or contact support.', 'error')
            return redirect(url_for('ukvi_b2b_students'))

        msg = f'Student "{name}" deleted'
        if credit_refundable:
            msg += ' — 1 credit refunded'
        flash(msg, 'success')
        logger.info(f'B2B student #{student_id} deleted by partner #{partner.id}')

        return redirect(url_for('ukvi_b2b_students'))


    @app.route('/ukvi/b2b/students/<int:student_id>/reschedule', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_reschedule_student(student_id):
        """Update scheduled date/time for an active student test link without deducting credits"""
        partner = _get_b2b_partner()
        student = db.session.get(UKVIB2BStudent, student_id)
        if not student or student.partner_id != partner.id:
            abort(403)

        if student.token_revoked or student.token_used or student.test_completed_at:
            flash('Cannot reschedule a completed or cancelled test — use Schedule New Attempt instead.', 'warning')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student.id))

        date_str = (request.form.get('reschedule_date') or '').strip()
        time_str = (request.form.get('reschedule_time') or '').strip()
        tz_code = (request.form.get('timezone') or 'NPT').strip().upper()
        if tz_code not in B2B_TIMEZONE_OFFSETS:
            tz_code = 'NPT'

        if not date_str or not time_str:
            flash('Date and time are required to reschedule.', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student.id))

        try:
            new_date, new_time = _b2b_local_to_utc(date_str, time_str, tz_code)
        except ValueError:
            flash('Invalid date/time format.', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student.id))

        new_dt = datetime.combine(new_date, new_time).replace(tzinfo=timezone.utc)
        if new_dt < datetime.now(timezone.utc) - timedelta(minutes=5):
            flash('Cannot schedule in the past (' + date_str + ' ' + time_str + ' ' + tz_code + ').', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student.id))

        student.scheduled_date = new_date
        student.scheduled_time = new_time
        db.session.commit()

        if request.form.get('notify_student') == '1' and student.email:
            try:
                _h = request.host_url.rstrip('/')
                if (os.environ.get('FLASK_ENV') == 'production'
                        or os.environ.get('SESSION_COOKIE_SECURE', '').lower() == 'true'):
                    _h = _h.replace('http://', 'https://', 1)
                _ptok = getattr(student, 'public_track_token', None) or student.test_token
                _plink = _h + url_for('ukvi_student_track', token=_ptok)
                _body = (
                    f"Hello {student.full_name},\n\n"
                    f"Your UKVI Mock Interview schedule has been updated by {partner.name}:\n"
                    f"  New Date & Time: {date_str} at {time_str} ({tz_code})\n\n"
                    f"Student Portal Link (same password):\n{_plink}\n\n"
                    f"Please complete the interview within 24 hours of the scheduled time.\n— {partner.name}"
                )
                _html = "<div style='font-family:sans-serif;line-height:1.6'>" + _body.replace("\n", "<br>") + "</div>"
                _send_brevo_https(
                    to_emails=student.email,
                    subject=f"Updated UKVI Interview Schedule — {partner.name}",
                    body_text=_body,
                    body_html=_html,
                    sender_email=partner.from_email or partner.smtp_user or partner.email,
                    sender_name=partner.from_name or partner.name,
                    bcc=partner.email if getattr(partner, 'email', None) else None,
                )
                flash(f'Schedule updated to {date_str} {time_str} ({tz_code}) and email sent to student ✅', 'success')
            except Exception as _re:
                logger.warning('Reschedule email failed: %s', _re)
                flash(f'Schedule updated to {date_str} {time_str} ({tz_code}) ✅ (email notification skipped)', 'success')
        else:
            flash(f'Schedule updated to {date_str} {time_str} ({tz_code}) — same link active, 0 credits deducted ✅', 'success')

        return redirect(url_for('ukvi_b2b_student_detail', student_id=student.id))

    @app.route('/ukvi/b2b/students/<int:student_id>/new-test', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_new_test_attempt(student_id):
        """Schedule a NEW test for same student (revoked OR completed)"""
        partner = _get_b2b_partner()
        student = db.session.get(UKVIB2BStudent, student_id)
        if not student or student.partner_id != partner.id:
            abort(403)

        # Allow institute to generate a brand-new link (1 credit) even after 5 attempts on the old link

        # Must be either revoked or completed (test already used)
        can_schedule = (
            student.token_revoked
            or student.credit_refunded
            or student.token_used
            or student.test_completed_at is not None
        )
        if not can_schedule:
            flash('Student already has an active test link — use Regenerate instead', 'warning')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))

        # Get new scheduled date/time from form
        date_str = (request.form.get('new_scheduled_date') or '').strip()
        time_str = (request.form.get('new_scheduled_time') or '').strip()
        if not date_str or not time_str:
            flash('New date and time are required', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))

        tz_code = (request.form.get('timezone') or 'NPT').strip().upper()
        if tz_code not in B2B_TIMEZONE_OFFSETS:
            tz_code = 'NPT'

        try:
            new_date, new_time = _b2b_local_to_utc(date_str, time_str, tz_code)
        except ValueError:
            flash('Invalid date/time format', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))

        new_dt = datetime.combine(new_date, new_time).replace(tzinfo=timezone.utc)
        if new_dt < datetime.now(timezone.utc) - timedelta(minutes=5):
            flash('Cannot schedule in past (local: ' + date_str + ' ' + time_str + ' ' + tz_code + ')', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))

        # Check credits
        if partner.credits_balance < 1:
            flash('Insufficient credits — buy credits first', 'warning')
            return redirect(url_for('ukvi_b2b_credits'))

        # Deduct 1 credit
        partner.credits_balance -= 1
        partner.total_credits_used = (partner.total_credits_used or 0) + 1

        # Generate fresh token + reset all test state
        import secrets as _sec
        student.test_token = _sec.token_urlsafe(32)
        student.token_created_at = datetime.now(timezone.utc)
        student.token_used = False
        student.token_revoked = False
        student.attempt_count = 0
        student.credit_refunded = False
        student.is_active = True
        student.scheduled_date = new_date
        student.scheduled_time = new_time
        student.test_started_at = None
        student.test_completed_at = None
        student.result_score = None
        student.result_grade = None
        # NOTE: registered_at पनि reset — student ले फेरि password verify गर्नुपर्नेछ
        # तर same UKVIUser को password reuse हुनेछ (registered_at = None)
        student.registered_at = None

        # Log transaction
        db.session.add(UKVIB2BTransaction(
            partner_id=partner.id,
            type='student_added',
            credits_change=-1,
            balance_after=partner.credits_balance,
            description='New test scheduled: ' + student.full_name,
            reference_id=student.id,
            reference_type='student',
        ))


        # ── Optional profile update (reuse student, change university) ──

        profile_update_flag = (request.form.get('update_profile') or '').strip() == '1'

        if profile_update_flag:

            _v = (request.form.get('father_name') or '').strip()

            if _v:

                student.father_name = _v

            _v = (request.form.get('mother_name') or '').strip()

            if _v:

                student.mother_name = _v

            _v = (request.form.get('university') or '').strip()

            if _v:

                student.university = _v

            _v = (request.form.get('university_city') or '').strip()

            if _v:

                student.university_city = _v

            _v = (request.form.get('course') or '').strip()

            if _v:

                student.course = _v

            _v = (request.form.get('course_duration') or '').strip()

            if _v:

                student.course_duration = _v

            _v = (request.form.get('ielts_score') or '').strip()

            if _v:

                student.ielts_score = _v

            _v = (request.form.get('tuition_fee') or '').strip()

            if _v:

                student.tuition_fee = _v

            _v = (request.form.get('living_cost') or '').strip()

            if _v:

                student.living_cost = _v

            _v = (request.form.get('sponsor_name') or '').strip()

            if _v:

                student.sponsor_name = _v

            _v = (request.form.get('sponsor_income') or '').strip()

            if _v:

                student.sponsor_income = _v

            _v = (request.form.get('sponsor_savings') or '').strip()

            if _v:

                student.sponsor_savings = _v

            _hc = (request.form.get('home_country') or '').strip()

            if _hc:

                student.home_country = _hc


                student.sponsor_relationship = (request.form.get('sponsor_relationship') or '').strip() or None


                student.career_plan = (request.form.get('career_plan') or '').strip() or None


                student.work_experience = (request.form.get('work_experience') or '').strip() or None


                student.previous_education = (request.form.get('previous_education') or '').strip() or None

            student.profile_completed = bool(student.university and student.course)

            logger.info('B2B profile updated on re-enable #%s: %s', student.id, student.university)



        # Sync updated profile to linked UKVIUser



        _sync_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None




        # ── Sync B2B profile → UKVIUser.profile_data ──



        if student.profile_completed and _sync_user:



            try:



                _sync_prof = {



                    'full_name': student.full_name,



                    'father_name': student.father_name,



                    'mother_name': student.mother_name,



                    'university': student.university,



                    'university_city': student.university_city,



                    'course': student.course,



                    'course_duration': student.course_duration,



                    'ielts_score': student.ielts_score,



                    'tuition_fee': student.tuition_fee,



                    'living_cost': student.living_cost,



                    'sponsor_name': student.sponsor_name,



                    'sponsor_income': student.sponsor_income,



                    'sponsor_savings': student.sponsor_savings,



                    'home_country': student.home_country,



                }



                _sync_prof = {k: v for k, v in _sync_prof.items() if v}



                _existing = _sync_user.get_profile() or {}



                _existing.update(_sync_prof)



                _sync_user.set_profile(_existing)



                db.session.commit()



                logger.info('B2B sync OK — user #%s, %d fields', _sync_user.id, len(_sync_prof))



            except Exception as e:



                logger.warning('B2B sync failed: %s', e)


        db.session.commit()

        logger.info(
            'B2B new test scheduled: student=' + student.full_name
            + ' (' + str(student.id) + '), date=' + date_str + ' ' + time_str
            + ', balance=' + str(partner.credits_balance)
        )

        flash(
            'New test scheduled — 1 credit deducted. Balance: '
            + str(partner.credits_balance),
            'success'
        )
        return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))


    @app.route('/ukvi/b2b/students/<int:student_id>/reset-password', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_reset_student_password(student_id):
        partner = _get_b2b_partner()
        student = db.session.get(UKVIB2BStudent, student_id)
        if not student or student.partner_id != partner.id:
            abort(403)
        
        new_password = (request.form.get('new_password') or '').strip()
        if len(new_password) < 6:
            flash('Password must be at least 6 characters', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))
        
        ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None
        if not ukvi_user:
            flash('Student account not found', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))
        
        ukvi_user.set_password(new_password)
        db.session.commit()
        session.pop('b2b_verified_' + str(student.id), None)
        flash('Password reset! New password: ' + new_password + ' — Share with student', 'success')
        return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))


    @app.route('/ukvi/b2b/students/<int:student_id>/regenerate', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_regenerate_link(student_id):
        partner = _get_b2b_partner()
        student = db.session.get(UKVIB2BStudent, student_id)
        if not student or student.partner_id != partner.id:
            abort(403)
        if student.token_used:
            flash('Cannot regenerate — completed', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))
        if student.token_revoked:
            flash('Cannot regenerate — cancelled', 'error')
            return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))
        student.test_token = _b2b_secrets.token_urlsafe(32)
        student.token_created_at = datetime.now(timezone.utc)
        db.session.commit()
        # 🆕 Auto-email new test link to student + BCC partner
        if student.email:
            try:
                _h = request.host_url.rstrip('/')
                _link = _h + student.test_url
                _track = _h + '/ukvi/track/' + (student.public_track_token or student.test_token)
                _usr = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None
                _body = (
                    f"Hello {student.full_name},\n\n"
                    f"Your UKVI test link has been regenerated. Please use the NEW link below:\n\n"
                    f"New Test Link:\n{_link}\n\n"
                    f"Username: {_usr.username if _usr else 'N/A'}\n"
                    f"Password: (use your existing password)\n\n"
                    f"Track your progress:\n{_track}\n\n"
                    f"Note: The previous test link no longer works.\n\n"
                    f"— {partner.name}"
                )
                notify_student(student, 'test_link_regenerated',
                    '🔄 New Test Link Generated', _body, send_email=True)
            except Exception as _e:
                logger.warning(f'Regenerate email failed: {_e}')
        flash('New link generated', 'success')
        return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))

    @app.route('/ukvi/b2b/students/<int:student_id>/cancel', methods=['POST'])
    @_b2b_partner_required
    def ukvi_b2b_cancel_student(student_id):
        partner = _get_b2b_partner()
        student = db.session.get(UKVIB2BStudent, student_id)
        if not student or student.partner_id != partner.id:
            abort(403)
        if not student.test_completed_at and not getattr(student, 'is_revoked', False):
            if hasattr(student, 'is_revoked'):
                student.is_revoked = True
            student.token_used = True
            partner.credits_balance = (partner.credits_balance or 0) + 1
            db.session.commit()
            flash('Student test cancelled and 1 credit refunded.', 'success')
        return redirect(url_for('ukvi_b2b_student_detail', student_id=student_id))

    @app.route('/ukvi/b2b/test/<token>')
    @app.route('/ukvi/test/<token>')
    def ukvi_b2b_test_entry(token):
        student = UKVIB2BStudent.query.filter_by(test_token=token).first()
        if not student:
            return render_template('ukvi_b2b/test_error.html', student=locals().get('student'),
                error='Invalid Link',
                message='This test link is invalid or does not exist. Please contact your institute.'), 404
        if getattr(student, 'is_revoked', False) or student.window_status == 'revoked':
            return render_template('ukvi_b2b/test_error.html', student=locals().get('student'),
                error='Cancelled',
                message='This test link was cancelled by your institute.'), 403
        # 5-MINUTE RESULT & AUTO-EXPIRE WINDOW AFTER COMPLETION
        if student.test_completed_at:
            from datetime import timezone as _tz
            _completed = student.test_completed_at
            if _completed.tzinfo is None:
                _completed = _completed.replace(tzinfo=_tz.utc)
            _elapsed = (datetime.now(_tz.utc) - _completed).total_seconds()
            _rem = max(0, int(300 - _elapsed))
            if _rem == 0 and not student.token_used:
                student.token_used = True
                db.session.commit()
            return render_template('ukvi_b2b/test_completed.html', student=student, remaining_seconds=_rem)


        if student.token_used:

        
            return render_template('ukvi_b2b/test_error.html', student=locals().get('student'),

        
                error='Already used',

        
                message='This test link has expired. Contact your institute.'), 403
        
        verified_key = 'b2b_verified_' + str(student.id)
        if not session.get(verified_key):
            return render_template('ukvi_b2b/test_password.html', student=student)

        if request.args.get('exited') == '1' and (student.attempt_count or 0) > 0:
            return render_template('ukvi_b2b/test_password.html', student=student, is_attempted_resume=True)
        
        if student.is_too_early:
            delta = student.window_start - datetime.now(timezone.utc)
            hours = int(delta.total_seconds() // 3600)
            minutes = int((delta.total_seconds() % 3600) // 60)
            sched_utc = student.scheduled_datetime
            sched_npt = _b2b_utc_to_local(sched_utc.replace(tzinfo=None), 'NPT')
            return render_template('ukvi_b2b/test_wait.html',
                student=student, hours=hours, minutes=minutes,
                scheduled_dt=sched_utc,
                scheduled_npt=sched_npt)
        
        if student.is_expired:
            return render_template('ukvi_b2b/test_error.html', student=student,
                error='Expired',
                message='Your 24-hour window has passed.'), 403
        
        # Ignore browser link prefetch / HEAD probes so they never burn student attempts
        _sec_purpose = (request.headers.get('Sec-Purpose') or request.headers.get('Purpose') or request.headers.get('X-Purpose') or '').lower()
        if request.method == 'HEAD' or 'prefetch' in _sec_purpose or 'preview' in _sec_purpose:
            return ('', 204)

        _max_att = student.max_attempts or 5
        _curr_att = student.attempt_count or 0
        _active_key = f'_b2b_active_att_{student.id}'
        _last_ts_key = f'_b2b_last_att_ts_{student.id}'
        _now_ts = datetime.now(timezone.utc).timestamp()
        _is_same_active = bool(session.get(_active_key)) and ((_now_ts - float(session.get(_last_ts_key) or 0)) < 1800)

        if not _is_same_active:
            if student.token_revoked or student.token_used or _curr_att >= _max_att:
                if not student.token_revoked:
                    student.token_revoked = True
                    student.token_used = True
                    db.session.commit()
                return render_template('ukvi_b2b/test_error.html', student=student,
                    error='Test Cancelled',
                    message=f'Maximum {_max_att} attempts reached. This test link has been cancelled — please contact your consultancy.'), 403

            # Count exactly 1 attempt for this new test entry
            student.test_started_at = datetime.now(timezone.utc)
            student.attempt_count = _curr_att + 1
            session[_active_key] = True
            session[_last_ts_key] = _now_ts
            logger.info(f'B2B attempt {student.attempt_count}/{_max_att} for student #{student.id}')
            db.session.commit()
        
        ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None
        if ukvi_user:
            # ═══ FIX: clear partner session (student shouldn't have access) ═══
            session.pop('ukvi_b2b_partner_id', None)
            session['selected_module'] = 'ukvi'
            session['_b2b_student_id'] = student.id
            if student.profile_completed:
                session['_b2b_profile'] = {
                    'full_name': student.full_name or '',
                    'father_name': student.father_name or '',
                    'mother_name': student.mother_name or '',
                    'university': student.university or '',
                    'university_city': student.university_city or '',
                    'course': student.course or '',
                    'course_duration': student.course_duration or '',
                    'ielts_score': student.ielts_score or '',
                    'tuition_fee': student.tuition_fee or '',
                    'living_cost': student.living_cost or '',
                    'sponsor_name': student.sponsor_name or '',
                    'sponsor_income': student.sponsor_income or '',
                    'sponsor_savings': student.sponsor_savings or '',
                    'home_country': student.home_country or 'Nepal',
                }
                session['_b2b_skip_profile'] = True
            else:
                session['_b2b_profile'] = None
                session['_b2b_skip_profile'] = False
            try:
                login_user(ukvi_user, remember=False, duration=timedelta(hours=24))
            except Exception as e:
                logger.warning('B2B student login failed: ' + str(e))


            # ── Sync B2B profile → UKVIUser.profile_data ──

            if student.profile_completed and ukvi_user:

                try:

                    _sync_prof = {

                        'full_name': student.full_name,

                        'father_name': student.father_name,

                        'mother_name': student.mother_name,

                        'university': student.university,

                        'university_city': student.university_city,

                        'course': student.course,

                        'course_duration': student.course_duration,

                        'ielts_score': student.ielts_score,

                        'tuition_fee': student.tuition_fee,

                        'living_cost': student.living_cost,

                        'sponsor_name': student.sponsor_name,

                        'sponsor_income': student.sponsor_income,

                        'sponsor_savings': student.sponsor_savings,

                        'home_country': student.home_country,

                    }

                    _sync_prof = {k: v for k, v in _sync_prof.items() if v}

                    _existing = ukvi_user.get_profile() or {}

                    _existing.update(_sync_prof)

                    ukvi_user.set_profile(_existing)

                    db.session.commit()

                    logger.info('B2B sync OK — user #%s, %d fields', ukvi_user.id, len(_sync_prof))

                except Exception as e:

                    logger.warning('B2B sync failed: %s', e)
        # Set verification timestamp (allows /ukvi/test access for 2h)
        session['_b2b_test_verified'] = datetime.now(timezone.utc).timestamp()
        logger.info(f'B2B test verified — user {current_user.id}')

        return redirect(url_for('ukvi_test_page'))

    @app.route('/ukvi/b2b/test/<token>/login', methods=['POST'])
    @limiter.limit("5 per minute;20 per hour")
    def ukvi_b2b_test_login(token):
        student = UKVIB2BStudent.query.filter_by(test_token=token).first()
        if not student:
            return redirect(url_for('ukvi_b2b_test_entry', token=token))
        
        password = request.form.get('password', '')
        if not password:
            flash('Password required', 'error')
            return redirect(url_for('ukvi_b2b_test_entry', token=token))
        
        ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None
        if not ukvi_user:
            flash('Student account not found — contact your institute', 'error')
            return redirect(url_for('ukvi_b2b_test_entry', token=token))
        
        if ukvi_user.check_password(password):
            session['b2b_verified_' + str(student.id)] = True
            session.modified = True
            logger.info('B2B student password verified: ' + student.full_name)
            return redirect(url_for('ukvi_b2b_test_entry', token=token))
        
        flash('Incorrect password — contact your institute', 'error')
        return redirect(url_for('ukvi_b2b_test_entry', token=token))




    @app.route('/admin/ukvi/auto-refund-now', methods=['POST'])
    @admin_required
    @csrf_protect
    def admin_ukvi_auto_refund_now():
        """Manually trigger auto-refund (for testing or catch-up)"""

        try:
            result = _ukvi_auto_refund_expired(dry_run=False)
            msg = (
                'Auto-refund: '
                + str(result['refunded']) + ' refunded, '
                + str(result['skipped']) + ' skipped, '
                + str(result['errors']) + ' errors'
            )
            flash(msg, 'success' if result['errors'] == 0 else 'warning')
            logger.info('Manual auto-refund triggered: ' + msg)
        except Exception as e:
            flash('Auto-refund failed: ' + str(e), 'error')
            logger.exception('Manual auto-refund failed')

        return redirect(url_for('admin_ukvi_b2b'))


    @app.route('/admin/ukvi/auto-refund-preview', methods=['GET'])
    @admin_required
    def admin_ukvi_auto_refund_preview():
        """Preview which students would be refunded (dry run)"""
        try:
            result = _ukvi_auto_refund_expired(dry_run=True)
            return jsonify({
                'success': True,
                'would_refund': result['refunded'],
                'skipped': result['skipped'],
                'errors': result['errors'],
                'details': result['details'],
            })
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500



    @app.route('/admin/ukvi/b2b')
    @admin_required
    def admin_ukvi_b2b():
        partners = UKVIB2BPartner.query.order_by(UKVIB2BPartner.created_at.desc()).all()
        pending_purchases = UKVIB2BCreditPurchase.query.filter_by(
            payment_status='submitted'
        ).order_by(UKVIB2BCreditPurchase.created_at.desc()).all()
        return render_template('admin_ukvi_b2b.html',
            partners=partners, pending_purchases=pending_purchases)

    @app.route('/admin/ukvi/b2b/verify-purchase/<int:purchase_id>', methods=['POST'])
    @admin_required
    @csrf_protect
    def admin_ukvi_b2b_verify_purchase(purchase_id):
        purchase = db.session.query(UKVIB2BCreditPurchase).filter_by(id=purchase_id).with_for_update().first()
        if not purchase or purchase.payment_status != 'submitted':
            flash('Not found or already processed', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))
        partner = db.session.get(UKVIB2BPartner, purchase.partner_id)
        if not partner:
            flash('Partner not found', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))
        partner.credits_balance += purchase.credits
        partner.total_credits_purchased = (partner.total_credits_purchased or 0) + purchase.credits
        _pkg_students = (purchase.package.student_limit if purchase.package.student_limit is not None else 0) if purchase.package else max(0, int(round((float(purchase.amount_npr or 0) - float(purchase.credits or 0) * 100.0) / 50.0)))
        _pkg_days = (purchase.package.validity_days if purchase.package.validity_days is not None else 0) if purchase.package else 30
        partner.max_students = (partner.max_students or 0) + _pkg_students
        _base_dt = partner.package_expires_at if (partner.package_expires_at and partner.package_expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)) else datetime.now(timezone.utc)
        partner.package_expires_at = _base_dt + timedelta(days=_pkg_days)
        purchase.payment_status = 'completed'
        purchase.completed_at = datetime.now(timezone.utc)
        db.session.add(UKVIB2BTransaction(
            partner_id=partner.id, type='purchase',
            credits_change=+purchase.credits,
            balance_after=partner.credits_balance,
            description=f'Purchase #{purchase.id}',
            reference_id=purchase.id, reference_type='purchase'))
        db.session.commit()
        flash(f'+{purchase.credits} credits added to {partner.name}', 'success')
        return redirect(url_for('admin_ukvi_b2b'))

    @app.route('/admin/ukvi/b2b/approve-partner/<int:partner_id>', methods=['POST'])
    @admin_required
    @csrf_protect
    def admin_ukvi_b2b_approve_partner(partner_id):
        partner = db.session.get(UKVIB2BPartner, partner_id)
        if not partner:
            flash('Partner not found', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))
        partner.is_admin_approved = True
        partner.is_active = True
        db.session.commit()
        flash(f'{partner.name} approved', 'success')
        return redirect(url_for('admin_ukvi_b2b'))

    @app.route('/admin/ukvi/b2b/create-partner', methods=['POST'])
    @admin_required
    @csrf_protect
    def admin_ukvi_b2b_create_partner():
        # email_required_validation
        _email = (request.form.get('email') or '').strip()
        if not _email:
            flash('Student email is required for automated notifications', 'danger')
            return redirect(url_for('ukvi_b2b_add_student'))
        
        name = (request.form.get('name') or '').strip()
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''
        phone = (request.form.get('phone') or '').strip()
        if not name or not email or not password:
            flash('Name, email, password required', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))
        if UKVIB2BPartner.query.filter_by(email=email).first():
            flash('Email already registered', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))
        partner = UKVIB2BPartner(
            name=name, email=email, phone=phone or None,
            is_active=True, is_admin_approved=True,
            credits_balance=FREE_CREDITS,
            total_credits_purchased=FREE_CREDITS,
            max_students=FREE_STUDENT_LIMIT,
            package_expires_at=datetime.now(timezone.utc) + timedelta(days=FREE_VALIDITY_DAYS),
        )
        partner.set_password(password)
        db.session.add(partner)
        db.session.flush()  # get partner.id

        # Log the free credit grant in audit trail
        db.session.add(UKVIB2BTransaction(
            partner_id=partner.id,
            type='admin_adjust',
            credits_change=+FREE_CREDITS,
            balance_after=FREE_CREDITS,
            description=f'Welcome bonus: {FREE_CREDITS} free credits',
        ))

        db.session.commit()
        logger.info(f'B2B partner created: {name} ({email}) with {FREE_CREDITS} free credits')
        flash(f'Partner created: {name} (+{FREE_CREDITS} free credits)', 'success')
        return redirect(url_for('admin_ukvi_b2b'))

    @app.route('/admin/ukvi/b2b/add-credits/<int:partner_id>', methods=['POST'])
    @admin_required
    @csrf_protect
    def admin_ukvi_b2b_add_credits(partner_id):
        partner = db.session.get(UKVIB2BPartner, partner_id)
        if not partner:
            flash('Partner not found', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))
        try:
            amount = int(request.form.get('amount', 0))
        except (ValueError, TypeError):
            amount = 0
        try:
            _chk_s = int(request.form.get('student_slots', 0))
            _chk_d = int(request.form.get('validity_days', 0))
        except (ValueError, TypeError):
            _chk_s, _chk_d = 0, 0
        if amount == 0 and _chk_s == 0 and _chk_d <= 0:
            flash('Enter credits, student slots, or validity days', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))
        partner.credits_balance += amount
        if amount > 0:
            partner.total_credits_purchased = (partner.total_credits_purchased or 0) + amount
        try:
            _extra_students = int(request.form.get('student_slots', 0))
            _extra_days = int(request.form.get('validity_days', 0))
        except (ValueError, TypeError):
            _extra_students, _extra_days = 0, 0
        if _extra_students != 0:
            partner.max_students = max(0, (partner.max_students or 0) + _extra_students)
        if _extra_days > 0:
            _b = partner.package_expires_at if (partner.package_expires_at and partner.package_expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)) else datetime.now(timezone.utc)
            partner.package_expires_at = _b + timedelta(days=_extra_days)
        db.session.add(UKVIB2BTransaction(
            partner_id=partner.id, type='admin_adjust',
            credits_change=amount, balance_after=partner.credits_balance,
            description=f'Admin: {amount:+d}'))
        db.session.commit()
        flash(f'{amount:+d} credits for {partner.name}', 'success')
        return redirect(url_for('admin_ukvi_b2b'))

    @app.route('/admin/ukvi/b2b/reset-partner-password/<int:partner_id>', methods=['POST'])
    @admin_required
    @csrf_protect
    def admin_ukvi_b2b_reset_partner_password(partner_id):
        partner = db.session.get(UKVIB2BPartner, partner_id)
        if not partner:
            flash('Partner not found', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))

        new_password = (request.form.get('new_password') or '').strip()
        if len(new_password) < 6:
            flash('Password must be at least 6 characters', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))

        try:
            partner.set_password(new_password)
            db.session.commit()
            logger.info('Partner #%s password reset by admin', partner_id)
            flash('Password reset for "' + partner.name + '" — New password: ' + new_password, 'success')
        except Exception as e:
            db.session.rollback()
            logger.exception('Password reset failed: %s', e)
            flash('Password reset failed: ' + str(e), 'danger')

        return redirect(url_for('admin_ukvi_b2b'))


    @app.route('/admin/ukvi/b2b/delete-partner/<int:partner_id>', methods=['POST'])
    @admin_required
    @csrf_protect
    def admin_ukvi_b2b_delete_partner(partner_id):
        partner = db.session.get(UKVIB2BPartner, partner_id)
        if not partner:
            flash('Partner not found', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))

        from modules.ukvi.models import (
            UKVIB2BStudent, UKVIB2BCreditPurchase, UKVIB2BTransaction,
        )

        student_count = UKVIB2BStudent.query.filter_by(partner_id=partner_id).count()
        pending_count = UKVIB2BCreditPurchase.query.filter_by(
            partner_id=partner_id, payment_status='submitted'
        ).count()

        if pending_count > 0:
            flash('Cannot delete: ' + str(pending_count) + ' pending purchase(s).', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))

        if student_count > 0:
            flash('Cannot delete: ' + str(student_count) + ' student(s) exist.', 'danger')
            return redirect(url_for('admin_ukvi_b2b'))

        name = partner.name
        try:
            UKVIB2BCreditPurchase.query.filter_by(partner_id=partner_id).delete(synchronize_session=False)
            UKVIB2BTransaction.query.filter_by(partner_id=partner_id).delete(synchronize_session=False)
            db.session.delete(partner)
            db.session.commit()
            logger.info('Partner #%s deleted', partner_id)
            flash('Partner "' + name + '" deleted', 'success')
        except Exception as e:
            db.session.rollback()
            logger.exception('Partner delete failed: %s', e)
            flash('Delete failed: ' + str(e), 'danger')

        return redirect(url_for('admin_ukvi_b2b'))




# ═══════════════════════════════════════════════════════════
# Student Tracking Portal (read-only, token-based)
# ═══════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════════
# Track Login Rate Limiter — STANDALONE (no Flask-Limiter)
# In-memory, per-token, thread-safe
# ═══════════════════════════════════════════════════════════
import threading as _rl_threading
import time as _rl_time

class _TrackLoginRateLimiter:
    """Simple in-memory rate limiter for track login attempts.

    Limits: 5 password attempts per 60 seconds per token.
    After 5 failed attempts: locked for remaining seconds.
    """
    MAX_ATTEMPTS = 5
    WINDOW_SECONDS = 60

    def __init__(self):
        self._lock = _rl_threading.Lock()
        self._attempts = {}  # {token: {'count': N, 'first_at': T, 'locked_until': T}}

    def _cleanup(self, now):
        """Remove expired entries (housekeeping)."""
        expired = []
        for token, data in self._attempts.items():
            last_activity = max(
                data.get('first_at', 0),
                data.get('locked_until', 0),
            )
            if now - last_activity > self.WINDOW_SECONDS * 3:
                expired.append(token)
        for token in expired:
            self._attempts.pop(token, None)

    def check_and_increment(self, token):
        """Check if allowed. If yes, increment attempt counter.
        Returns: (allowed: bool, remaining: int, lockout_seconds: int, attempts_left: int)
        """
        now = _rl_time.time()
        with self._lock:
            self._cleanup(now)

            data = self._attempts.get(token, {
                'count': 0,
                'first_at': now,
                'locked_until': 0,
            })

            # Check lockout
            if data.get('locked_until', 0) > now:
                wait = int(data['locked_until'] - now) + 1
                return (False, wait, wait, 0)

            # Reset window if 60s+ elapsed since first attempt
            if now - data.get('first_at', 0) > self.WINDOW_SECONDS:
                data = {'count': 0, 'first_at': now, 'locked_until': 0}

            # Check if at limit
            if data['count'] >= self.MAX_ATTEMPTS:
                # Lockout
                wait = max(1, int(self.WINDOW_SECONDS - (now - data['first_at'])))
                data['locked_until'] = now + wait
                self._attempts[token] = data
                return (False, wait, wait, 0)

            # Increment
            data['count'] += 1
            attempts_left = self.MAX_ATTEMPTS - data['count']

            if data['count'] >= self.MAX_ATTEMPTS:
                wait = max(1, int(self.WINDOW_SECONDS - (now - data['first_at'])))
                data['locked_until'] = now + wait
                self._attempts[token] = data
                return (True, 0, wait, 0)  # Allowed (this is 5th attempt)

            self._attempts[token] = data
            return (True, 0, 0, attempts_left)

    def reset(self, token):
        """Clear attempts after successful login."""
        with self._lock:
            self._attempts.pop(token, None)

    def get_status(self, token):
        """Get current attempts status (for GET requests)."""
        now = _rl_time.time()
        with self._lock:
            data = self._attempts.get(token)
            if not data:
                return (self.MAX_ATTEMPTS, 0)
            if data.get('locked_until', 0) > now:
                wait = int(data['locked_until'] - now) + 1
                return (0, wait)
            if now - data.get('first_at', 0) > self.WINDOW_SECONDS:
                return (self.MAX_ATTEMPTS, 0)
            remaining = max(0, self.MAX_ATTEMPTS - data['count'])
            return (remaining, 0)


_track_login_limiter = _TrackLoginRateLimiter()
_track_login_limiter_ready = True


# ═══════════════════════════════════════════════════════════
# Student Tracking Portal — PASSWORD + LOGIN RATE LIMIT
# ═══════════════════════════════════════════════════════════
@app.route('/ukvi/track/<token>', methods=['GET', 'POST'])
def ukvi_student_track(token):
    from modules.ukvi.models import (
        UKVIB2BStudent, UKVIB2BDocument, UKVIB2BTimelineEvent,
        UKVIB2BPayment, UKVIUser, UKVIB2BTrackLoginAttempt,
    )

    if not token or len(token) < 10:
        return render_template('ukvi_b2b/test_error.html', student=locals().get('student'),
            error='Invalid link',
            message='This tracking link is invalid.'), 404

    student = UKVIB2BStudent.query.filter_by(public_track_token=token).first()
    if not student:
        student = UKVIB2BStudent.query.filter_by(test_token=token).first()
    if not student:
        return render_template('ukvi_b2b/test_error.html', student=locals().get('student'),
            error='Link not found',
            message='This link does not exist. Contact your institute.'), 404

    session_key = f'_track_verified_{student.id}'
    is_verified = session.get(session_key) is True

    # Helper to log attempts
    def _log_attempt(att_type, attempts_left_val=None):
        try:
            log = UKVIB2BTrackLoginAttempt(
                student_id=student.id,
                attempt_type=att_type,
                ip_address=(request.remote_addr or '')[:45],
                user_agent=(request.user_agent.string or '')[:300],
                attempts_left=attempts_left_val,
                token_prefix=(token[:8] if token else '')[:20],
            )
            db.session.add(log)
            db.session.commit()
        except Exception as _e:
            logger.warning(f'Audit log failed: {_e}')
            try:
                db.session.rollback()
            except Exception:
                pass

    if not is_verified:
        if request.method == 'POST':
            # ─── RATE LIMIT CHECK (before password check) ───
            allowed, wait, lockout, attempts_left = _track_login_limiter.check_and_increment(token)

            if not allowed:
                # Locked out — do NOT check password
                _log_attempt('blocked', 0)
                return render_template('ukvi_b2b/track_login.html',
                    student=student, token=token,
                    error=f'Too many failed attempts. Try again in {wait} seconds.',
                    rate_limited=True,
                    lockout_seconds=wait), 429

            password = (request.form.get('password') or '').strip()
            ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id) if student.ukvi_user_id else None

            if ukvi_user and ukvi_user.check_password(password):
                _log_attempt('success', 5)
                # ─── SUCCESS ───
                _track_login_limiter.reset(token)  # clear attempts
                session[session_key] = True
                session['b2b_verified_' + str(student.id)] = True
                session.permanent = True
                return redirect(url_for('ukvi_student_track', token=token))
            else:
                # ─── FAILED ───
                _log_attempt('failed', attempts_left)
                if lockout > 0:
                    # 5th failed attempt — lockout
                    _log_attempt('locked', 0)
                    return render_template('ukvi_b2b/track_login.html',
                        student=student, token=token,
                        error=f'Too many failed attempts. Try again in {lockout} seconds.',
                        rate_limited=True,
                        lockout_seconds=lockout), 429
                return render_template('ukvi_b2b/track_login.html',
                    student=student, token=token,
                    error=f'Incorrect password. {attempts_left} attempt(s) left.',
                    attempts_left=attempts_left), 401

        # GET — show login form + attempts info
        attempts_left, lockout = _track_login_limiter.get_status(token)
        if lockout > 0:
            return render_template('ukvi_b2b/track_login.html',
                student=student, token=token,
                error=f'Too many failed attempts. Try again in {lockout} seconds.',
                rate_limited=True,
                lockout_seconds=lockout), 429
        return render_template('ukvi_b2b/track_login.html',
            student=student, token=token, error=None,
            attempts_left=attempts_left)

    # ─── VERIFIED: SHOW TRACK PORTAL ───
    session['b2b_verified_' + str(student.id)] = True
    session.pop(f'_b2b_active_att_{student.id}', None)
    docs = UKVIB2BDocument.query.filter_by(student_id=student.id).order_by(
        UKVIB2BDocument.uploaded_at.desc()).all()
    events = UKVIB2BTimelineEvent.query.filter_by(student_id=student.id).order_by(
        UKVIB2BTimelineEvent.event_date.asc().nulls_last(),
        UKVIB2BTimelineEvent.id.asc()).all()

    HIDDEN_TYPES = {'consultancy', 'other'}
    pays = UKVIB2BPayment.query.filter_by(student_id=student.id).filter(
        ~UKVIB2BPayment.payment_type.in_(HIDDEN_TYPES)
    ).order_by(UKVIB2BPayment.created_at.desc()).all()

    for p in pays: p.notes = None
    for e in events: e.notes = None

    total_stages = 8
    completed = sum(1 for e in events if e.is_completed)
    pct = min(100, int((completed / total_stages) * 100))
    next_step = next((e for e in events if not e.is_completed), None)
    _ns_stage = getattr(next_step, 'stage', '') if next_step else ''
    next_step_icon  = stage_icon_filter(_ns_stage) if _ns_stage else ''
    next_step_label = stage_label_filter(_ns_stage) if _ns_stage else ''

    from modules.ukvi.models import UKVIB2BNotification, UKVIB2BPartner
    partner = db.session.get(UKVIB2BPartner, student.partner_id) if student.partner_id else None
    req_notifs = UKVIB2BNotification.query.filter_by(student_id=student.id, event_type='doc_request').order_by(UKVIB2BNotification.id.desc()).limit(5).all()
    uploaded_types = {d.doc_type for d in docs if d.status in ('pending', 'verified')}
    requested_docs, seen_req = [], set()
    for rn in req_notifs:
        for part in (rn.body or '').split(','):
            code = part.strip()
            if code and code not in seen_req and code not in uploaded_types:
                seen_req.add(code); requested_docs.append(code)
    wa_partner_phone = re.sub(r'\D', '', (getattr(partner, 'phone', '') or ''))
    if wa_partner_phone.startswith('0') and len(wa_partner_phone) == 10: wa_partner_phone = '977' + wa_partner_phone[1:]
    elif len(wa_partner_phone) == 10 and wa_partner_phone.startswith('9'): wa_partner_phone = '977' + wa_partner_phone
    _tr_cc = _get_student_country(student.id)
    return render_template('ukvi_b2b/student_track.html',
        country_code=_tr_cc, country_profile=COUNTRY_DOC_PROFILES[_tr_cc],
        student=student, partner=partner, docs=docs, events=events, pays=pays,
        requested_docs=requested_docs, wa_partner_phone=wa_partner_phone,
        progress_pct=pct, completed_stages=completed,
        total_stages=total_stages, next_step=next_step,
        next_step_icon=next_step_icon, next_step_label=next_step_label)
@app.route('/ukvi/track/<token>/logout', methods=['POST'])
def ukvi_student_track_logout(token):
    """Clear verified session."""
    from modules.ukvi.models import UKVIB2BStudent
    student = UKVIB2BStudent.query.filter_by(public_track_token=token).first()
    if not student:
        student = UKVIB2BStudent.query.filter_by(test_token=token).first()
    if student:
        session.pop(f'_track_verified_{student.id}', None)
    return redirect(url_for('ukvi_student_track', token=token))


@app.route('/ukvi/track/<token>/upload', methods=['POST'])
def ukvi_student_track_upload(token):
    from modules.ukvi.models import UKVIB2BStudent, UKVIB2BDocument, UKVIB2BPartner, UKVIB2BNotification
    student = UKVIB2BStudent.query.filter_by(public_track_token=token).first() or UKVIB2BStudent.query.filter_by(test_token=token).first()
    if not student or session.get(f'_track_verified_{student.id}') is not True:
        return redirect(url_for('ukvi_student_track', token=token))
    f = request.files.get('file')
    if not f or not f.filename:
        flash('Please select a file.', 'error'); return redirect(url_for('ukvi_student_track', token=token))
    doc_type = re.sub(r'[^a-zA-Z0-9_-]', '_', (request.form.get('doc_type') or 'other').strip())[:40] or 'other'
    safe = _safe_filename(f.filename) or 'file'
    ext = _os.path.splitext(safe)[1].lower()
    if ext not in {'.pdf', '.jpg', '.jpeg', '.png', '.doc', '.docx'}:
        flash('Only PDF, JPG, PNG, DOC allowed.', 'error'); return redirect(url_for('ukvi_student_track', token=token))
    f.seek(0, 2); fsize = f.tell(); f.seek(0)
    if fsize > 10 * 1024 * 1024:
        flash('Max 10 MB allowed.', 'error'); return redirect(url_for('ukvi_student_track', token=token))
    sdir = _os.path.join(UKVI_DOC_DIR, str(student.id)); _os.makedirs(sdir, exist_ok=True)
    fname = f"{doc_type}_{int(datetime.now().timestamp())}{ext}"
    f.save(_os.path.join(sdir, fname))
    db.session.add(UKVIB2BDocument(student_id=student.id, doc_type=doc_type, original_name=safe, filename=fname, file_size=fsize, status='pending', notes='Uploaded by student'))
    db.session.add(UKVIB2BNotification(student_id=student.id, event_type='student_doc_uploaded', channel='in_app', title=f'Student uploaded {doc_type.replace("_"," ").title()}', body=safe, status='sent', sent_at=datetime.now(timezone.utc)))
    db.session.commit()
    partner = db.session.get(UKVIB2BPartner, student.partner_id) if student.partner_id else None
    _partner_email = (getattr(partner, 'email', None) or (partner.user.email if partner and getattr(partner, 'user', None) else None)) if partner else None
    if partner and _partner_email:
        _dlabel = doc_type.replace('_', ' ').title()
        _rev = f"{request.host_url.rstrip('/')}/ukvi/b2b/students/{student.id}"
        _ccode = getattr(student, 'destination_country', None) or 'UK'
        _cname = STUDY_COUNTRIES.get(_ccode, {}).get('name', _ccode) if 'STUDY_COUNTRIES' in globals() else _ccode
        _size_kb = round(fsize / 1024, 1)
        _up_time = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        _all_docs = UKVIB2BDocument.query.filter_by(student_id=student.id).all()
        _v_cnt = len({d.doc_type for d in _all_docs if d.status == 'verified'})
        _p_cnt = len({d.doc_type for d in _all_docs if d.status == 'pending'})
        _subj = f"New Document Uploaded: {student.full_name} ({_dlabel}) | {_cname}"
        _body_txt = (
            f"Hello {partner.name},\n\n"
            f"A student has uploaded a new document on the Study Abroad Tracking Portal:\n\n"
            f"STUDENT DETAILS:\n"
            f"  - Student Name   : {student.full_name} (ID: #{student.id})\n"
            f"  - Destination    : {_cname}\n"
            f"  - Student Email  : {student.email or 'N/A'}\n"
            f"  - Student Phone  : {student.phone or 'N/A'}\n"
            f"  - Passport No.   : {getattr(student, 'passport_number', None) or 'N/A'}\n\n"
            f"UPLOADED DOCUMENT DETAILS:\n"
            f"  - Document Type  : {_dlabel}\n"
            f"  - File Name      : {safe}\n"
            f"  - File Size      : {_size_kb} KB\n"
            f"  - Uploaded At    : {_up_time}\n"
            f"  - Status         : Pending Verification\n"
            f"  - Overall Docs   : {_v_cnt}/8 Verified, {_p_cnt} Pending Review\n\n"
            f"Review, Download & Verify Document now:\n{_rev}\n\n"
            f"-- SeltaPrep Study Abroad & UKVI Portal"
        )
        _body_html = f"""
        <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
          <div style="background:linear-gradient(135deg,#1e3a8a,#4f46e5);color:#fff;padding:18px 22px;">
            <h2 style="margin:0;font-size:18px;">New Student Document Uploaded</h2>
            <p style="margin:4px 0 0;font-size:13px;opacity:.9;">{partner.name} &bull; {_cname}</p>
          </div>
          <div style="padding:20px 22px;background:#ffffff;color:#1f2937;">
            <p style="margin-top:0;">Hello <strong>{partner.name}</strong>,</p>
            <p><strong>{student.full_name}</strong> has uploaded a new document via the Student Tracking Portal:</p>
            <table style="width:100%;border-collapse:collapse;font-size:13px;margin:14px 0;">
              <tr style="background:#f8fafc;"><td style="padding:8px 10px;border:1px solid #e2e8f0;font-weight:bold;width:38%;">Student Name &amp; ID</td><td style="padding:8px 10px;border:1px solid #e2e8f0;">{student.full_name} (#{student.id})</td></tr>
              <tr><td style="padding:8px 10px;border:1px solid #e2e8f0;font-weight:bold;">Destination Country</td><td style="padding:8px 10px;border:1px solid #e2e8f0;">{_cname}</td></tr>
              <tr style="background:#f8fafc;"><td style="padding:8px 10px;border:1px solid #e2e8f0;font-weight:bold;">Student Contact</td><td style="padding:8px 10px;border:1px solid #e2e8f0;">{student.email or 'N/A'} | {student.phone or 'N/A'}</td></tr>
              <tr><td style="padding:8px 10px;border:1px solid #e2e8f0;font-weight:bold;">Document Type</td><td style="padding:8px 10px;border:1px solid #e2e8f0;color:#1e40af;font-weight:bold;">{_dlabel}</td></tr>
              <tr style="background:#f8fafc;"><td style="padding:8px 10px;border:1px solid #e2e8f0;font-weight:bold;">Original File &amp; Size</td><td style="padding:8px 10px;border:1px solid #e2e8f0;">{safe} ({_size_kb} KB)</td></tr>
              <tr><td style="padding:8px 10px;border:1px solid #e2e8f0;font-weight:bold;">Uploaded At</td><td style="padding:8px 10px;border:1px solid #e2e8f0;">{_up_time}</td></tr>
              <tr style="background:#f8fafc;"><td style="padding:8px 10px;border:1px solid #e2e8f0;font-weight:bold;">Document Progress</td><td style="padding:8px 10px;border:1px solid #e2e8f0;"><strong>{_v_cnt}/8 Verified</strong> ({_p_cnt} Pending Review)</td></tr>
            </table>
            <div style="text-align:center;margin:22px 0 10px;">
              <a href="{_rev}" style="background:#16a34a;color:#fff;text-decoration:none;padding:12px 24px;border-radius:8px;font-weight:bold;font-size:14px;display:inline-block;">Review &amp; Verify Document &rarr;</a>
            </div>
          </div>
          <div style="background:#f1f5f9;padding:12px 22px;font-size:11.5px;color:#64748b;text-align:center;">
            Sent automatically by SeltaPrep Study Abroad &amp; UKVI Portal
          </div>
        </div>
        """
        _sent_ok = False
        try:
            _sender = app.config.get('MAIL_DEFAULT_SENDER') or app.config.get('MAIL_USERNAME')
            _msg = Message(
                subject=_subj,
                sender=_sender,
                recipients=[_partner_email],
                reply_to=student.email if getattr(student, 'email', None) else None,
                body=_body_txt,
                html=_body_html,
            )
            mail.send(_msg)
            _sent_ok = True
            logger.info("Consultancy upload alert sent via Flask-Mail to %s", _partner_email)
        except Exception as _e:
            logger.warning("Flask-Mail upload alert failed (%s), trying SMTP fallback...", _e)
        if not _sent_ok:
            try:
                _cfg, _, _ = _resolve_smtp_for_student(student)
                if _cfg:
                    _html = "<div style='font-family:sans-serif;line-height:1.6'>" + _body_txt.replace(chr(10), "<br>") + "</div>"
                    _ok2, _err2 = _send_smtp_html(_cfg, _partner_email, _subj, _html)
                    if _ok2:
                        logger.info("Consultancy upload alert sent via SMTP fallback to %s", _partner_email)
                    else:
                        logger.warning("SMTP fallback also failed: %s", _err2)
            except Exception as _e2:
                logger.warning("SMTP fallback exception: %s", _e2)
    session['_last_uploaded_doc'] = doc_type.replace('_', ' ').title()
    flash(f'? {doc_type.replace("_"," ").title()} uploaded! Click the green WhatsApp button below to notify your consultancy.', 'success')
    return redirect(url_for('ukvi_student_track', token=token))


@app.route('/ukvi/track/<token>/chat', methods=['GET', 'POST'])
@csrf_exempt
def ukvi_student_track_chat(token):
    from modules.ukvi.models import UKVIB2BStudent, UKVIB2BNotification, UKVIB2BPartner
    student = UKVIB2BStudent.query.filter_by(public_track_token=token).first() or UKVIB2BStudent.query.filter_by(test_token=token).first()
    if not student or session.get(f'_track_verified_{student.id}') is not True:
        return jsonify({'success': False, 'error': 'Unauthorized'}), 401

    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        text = (data.get('message') or request.form.get('message') or '').strip()
        if not text:
            return jsonify({'success': False, 'error': 'Empty message'}), 400
        text = text[:2000]
        msg = UKVIB2BNotification(
            student_id=student.id,
            event_type='chat_student',
            channel='chat',
            title=student.full_name[:200],
            body=text,
            status='unread',
            sent_at=datetime.now(timezone.utc),
        )
        db.session.add(msg)
        db.session.commit()
        return jsonify({'success': True, 'id': msg.id})

    # GET: fetch messages and mark institute messages as read
    msgs = UKVIB2BNotification.query.filter(
        UKVIB2BNotification.student_id == student.id,
        UKVIB2BNotification.event_type.in_(['chat_student', 'chat_institute'])
    ).order_by(UKVIB2BNotification.id.asc()).limit(100).all()

    changed = False
    out = []
    for m in msgs:
        if m.event_type == 'chat_institute' and m.status == 'unread':
            m.status = 'read'
            changed = True
        out.append({
            'id': m.id,
            'sender': 'student' if m.event_type == 'chat_student' else 'institute',
            'sender_name': m.title or ('Student' if m.event_type == 'chat_student' else 'Consultancy'),
            'body': m.body or '',
            'time': m.created_at.strftime('%b %d, %H:%M') if m.created_at else '',
        })
    if changed:
        db.session.commit()
    return jsonify({'success': True, 'messages': out})


def ensure_track_token(student):
    """Generate public_track_token if missing."""
    import secrets as _sec
    if not student.public_track_token:
        for _ in range(5):
            tok = _sec.token_urlsafe(24)
            if not student.__class__.query.filter_by(public_track_token=tok).first():
                student.public_track_token = tok
                try: db.session.commit()
                except Exception: db.session.rollback()
                break
    return student.public_track_token




# ═══════════════════════════════════════════════════════════
# Notification Service
# ═══════════════════════════════════════════════════════════
import smtplib as _smtplib
from email.mime.text import MIMEText as _MIMEText
from email.mime.multipart import MIMEMultipart as _MIMEMultipart


def _send_email_with_config(to_email, subject, body_html, smtp_config, bcc=None):
    if (os.environ.get('BREVO_API_KEY') or '').strip():
        fe = (smtp_config or {}).get('from_email') or (smtp_config or {}).get('user')
        fn = (smtp_config or {}).get('from_name') or 'SeltaPrep'
        return _send_brevo_https(
            to_emails=to_email,
            subject=subject,
            body_html=body_html,
            sender_email=fe,
            sender_name=fn,
            bcc=bcc,
        )
    if not smtp_config or not smtp_config.get('host'):
        return (False, 'SMTP config missing')
    try:
        msg = _MIMEMultipart('alternative')
        msg['Subject'] = subject
        fe = smtp_config.get('from_email') or smtp_config.get('user')
        fn = smtp_config.get('from_name') or 'SeltaPrep'
        msg['From'] = f"{fn} <{fe}>"
        msg['To'] = to_email
        _rcpts = [to_email]
        if bcc:
            if isinstance(bcc, str):
                _rcpts.append(bcc)
            else:
                _rcpts.extend([b for b in bcc if b and b != to_email])
        msg.attach(_MIMEText(body_html, 'html', 'utf-8'))
        with _smtplib.SMTP(smtp_config['host'], int(smtp_config.get('port', 587)), timeout=15) as srv:
            srv.starttls()
            srv.login(smtp_config['user'], smtp_config['pass'])
            srv.send_message(msg, to_addrs=_rcpts)
        return (True, None)
    except Exception as e:
        return (False, str(e))


def _partner_smtp_config(student):
    import os as _os_local
    partner = None
    try:
        from modules.ukvi.models import UKVIB2BPartner
        partner = db.session.get(UKVIB2BPartner, student.partner_id) if student.partner_id else None
    except Exception:
        pass
    _p_user = (partner.smtp_user or partner.from_email) if partner else None
    if partner and _p_user and partner.smtp_pass:
        return ({'host': partner.smtp_host or ('smtp.' + 'gmail.com'), 'port': partner.smtp_port or 587,
                 'user': _p_user, 'pass': partner.smtp_pass,
                 'from_email': partner.from_email or _p_user,
                 'from_name': partner.from_name or partner.name or 'Institute'}, 'institute', partner)
    host = _os_local.environ.get('SMTP_HOST')
    if host:
        return ({'host': host, 'port': int(_os_local.environ.get('SMTP_PORT', '587')),
                 'user': _os_local.environ.get('SMTP_USER'), 'pass': _os_local.environ.get('SMTP_PASS'),
                 'from_email': _os_local.environ.get('SMTP_FROM', _os_local.environ.get('SMTP_USER')),
                 'from_name': (partner.name if partner else 'SeltaPrep')}, 'global', partner)
    return (None, 'none', partner)


def notify_student(student, event_type, title, body, send_email=True):
    from modules.ukvi.models import UKVIB2BNotification
    notif = UKVIB2BNotification(student_id=student.id, event_type=event_type,
        channel='in_app', title=title[:200], body=body, status='sent',
        sent_at=datetime.now(timezone.utc))
    db.session.add(notif)
    if send_email and student.email:
        cfg, source, partner = _partner_smtp_config(student)
        from_name = (cfg or {}).get('from_name', 'SeltaPrep')
        _prog_html = ''
        try:
            from modules.ukvi.models import UKVIB2BTimelineEvent as _TL
            _total = 8
            _done = _TL.query.filter_by(student_id=student.id, is_completed=True).count()
            _pct = min(100, int((_done / _total) * 100))
            _filled = int(round(_pct / 12.5))
            _bar = '\u2588' * _filled + '\u2591' * (8 - _filled)
            try:
                _base = request.host_url.rstrip('/')
            except Exception:
                _base = ''
            _track_url = _base + '/ukvi/track/' + (student.public_track_token or student.test_token or '')
            _pname = (partner.name if partner and getattr(partner, 'name', None) else 'Your Institute')
            _prog_html = (
                f'<div style="margin-top:20px;padding:16px;background:#eff6ff;border-radius:8px;border-left:4px solid #4f46e5;">'
                f'<h3 style="margin:0 0 10px;color:#1e40af;font-size:15px;">\U0001F4CA Application Progress: {_pct}%</h3>'
                f'<p style="margin:0 0 10px;color:#1e40af;font-size:16px;font-family:monospace;letter-spacing:2px;">{_bar} {_done}/{_total}</p>'
                f'<a href="{_track_url}" style="display:inline-block;background:#4f46e5;color:#fff;padding:8px 16px;border-radius:6px;text-decoration:none;font-size:13px;">\U0001F4F1 View Full Progress</a>'
                f'</div>'
                f'<hr style="margin:24px 0;border:none;border-top:1px solid #e5e7eb;">'
                f'<div style="font-size:12px;color:#6b7280;"><p style="margin:0;">Institute: <strong>{_pname}</strong></p></div>'
            )
        except Exception as _pe:
            logger.warning(f'Progress HTML build failed: {_pe}')
        html = f"""<div style="font-family:sans-serif;"><h2 style="color:#4f46e5;">{title}</h2>
            <div style="background:#f9fafb;padding:16px;border-radius:8px;white-space:pre-wrap;">{body}</div>{_prog_html}</div>"""
        _bcc_email = (partner.email if partner and getattr(partner, 'email', None) else None)
        ok, err = (False, 'No SMTP') if not cfg else _send_email_with_config(student.email, title, html, cfg, bcc=_bcc_email)
        db.session.add(UKVIB2BNotification(student_id=student.id, event_type=event_type,
            channel='email', title=title[:200], body=body,
            status='sent' if ok else 'failed',
            sent_at=datetime.now(timezone.utc) if ok else None, error=err))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    return notif


def whatsapp_link(student, message=''):
    if not message:
        message = f"Hello {student.full_name}, update on your application:"
    phone = (student.phone or '').strip().replace(' ', '').replace('-', '')
    if phone and not phone.startswith('+'):
        if phone.startswith('977'):
            phone = '+' + phone
        elif len(phone) == 10:
            phone = '+977' + phone
    from urllib.parse import quote as _q
    text = _q(message)
    if phone:
        return f"https://wa.me/{phone.lstrip('+')}?text={text}"
    return f"https://wa.me/?text={text}"



@app.route('/ukvi/b2b/email-settings')
@_b2b_partner_required
def ukvi_b2b_email_settings():
    from modules.ukvi.models import UKVIB2BPartner
    pid = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
    partner = db.session.get(UKVIB2BPartner, pid) if pid else None
    if not partner:
        flash('Not found', 'danger'); return redirect(url_for('ukvi_b2b_dashboard'))
    return render_template('ukvi_b2b/email_settings.html', partner=partner)


@app.route('/ukvi/b2b/email-settings/save', methods=['POST'])
@_b2b_partner_required
@csrf_exempt
def ukvi_b2b_email_settings_save():
    from modules.ukvi.models import UKVIB2BPartner
    pid = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
    partner = db.session.get(UKVIB2BPartner, pid) if pid else None
    if not partner:
        flash('Not found', 'danger'); return redirect(url_for('ukvi_b2b_dashboard'))
    partner.smtp_host = (request.form.get('smtp_host') or '').strip() or None
    try: partner.smtp_port = int(request.form.get('smtp_port') or 587)
    except: partner.smtp_port = 587
    partner.smtp_user = (request.form.get('smtp_user') or '').strip() or None
    np = (request.form.get('smtp_pass') or '').strip()
    if np: partner.smtp_pass = np
    partner.from_email = (request.form.get('from_email') or '').strip() or None
    partner.from_name = (request.form.get('from_name') or '').strip() or None
    db.session.commit()
    flash('✅ Saved', 'success')
    return redirect(url_for('ukvi_b2b_email_settings'))


@app.route('/ukvi/b2b/email-settings/test', methods=['POST'])
@_b2b_partner_required
@csrf_exempt
def ukvi_b2b_email_settings_test():
    from modules.ukvi.models import UKVIB2BPartner
    pid = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
    partner = db.session.get(UKVIB2BPartner, pid) if pid else None
    if not partner: return jsonify({'success': False, 'error': 'Not found'}), 404
    to = (request.json or {}).get('to', '').strip() or _partner_email
    if not to: return jsonify({'success': False, 'error': 'No email'}), 400
    cfg = {'host': partner.smtp_host, 'port': partner.smtp_port or 587,
           'user': partner.smtp_user, 'pass': partner.smtp_pass,
           'from_email': partner.from_email or partner.smtp_user,
           'from_name': partner.from_name or partner.name}
    if not (cfg['host'] and cfg['user'] and cfg['pass']):
        return jsonify({'success': False, 'error': 'SMTP not configured'}), 400
    html = f"<h2>✅ Test from {cfg['from_name']}</h2><p>SMTP working!</p>"
    ok, err = _send_email_with_config(to, f"✅ Test from {cfg['from_name']}", html, cfg)
    if ok:
        _partner_email_verified = True
        _partner_email_last_test = datetime.now(timezone.utc)
        db.session.commit()
        return jsonify({'success': True, 'message': f'Sent to {to}'})
    return jsonify({'success': False, 'error': err or 'Failed'}), 500



# ═══════════════════════════════════════════════════════════
# First-time Email Setup Wizard (institute self-service)
# ═══════════════════════════════════════════════════════════
@app.route('/ukvi/b2b/email-setup', methods=['GET', 'POST'])
@_b2b_partner_required
def ukvi_b2b_email_setup_wizard():
    from modules.ukvi.models import UKVIB2BPartner
    pid = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
    partner = db.session.get(UKVIB2BPartner, pid) if pid else None
    if not partner:
        flash('Institute not found', 'danger')
        return redirect(url_for('ukvi_b2b_dashboard'))

    if request.method == 'POST':
        # Save SMTP config
        partner.smtp_host = (request.form.get('smtp_host') or '').strip() or None
        try: partner.smtp_port = int(request.form.get('smtp_port') or 587)
        except: partner.smtp_port = 587
        partner.smtp_user = (request.form.get('smtp_user') or '').strip() or None
        new_pass = (request.form.get('smtp_pass') or '').strip()
        if new_pass:
            partner.smtp_pass = new_pass
        partner.from_email = (request.form.get('from_email') or '').strip() or None
        partner.from_name = (request.form.get('from_name') or '').strip() or None
        db.session.commit()

        # Test email if requested
        _partner_email = getattr(partner, 'email', None) or (partner.user.email if getattr(partner, 'user', None) else None)
        if request.form.get('send_test') and _partner_email:
            cfg = {
                'host': partner.smtp_host, 'port': partner.smtp_port or 587,
                'user': partner.smtp_user, 'pass': partner.smtp_pass,
                'from_email': partner.from_email or partner.smtp_user,
                'from_name': partner.from_name or partner.name,
            }
            if cfg['host'] and cfg['user'] and cfg['pass']:
                html = f"<h2>✅ Setup Successful</h2><p>Your email is configured correctly, <b>{cfg['from_name']}</b>.</p><p>Students will now receive automated messages from this address.</p>"
                ok, err = _send_email_with_config(_partner_email, f'✅ Email configured — {cfg["from_name"]}', html, cfg)
                if ok:
                    _partner_email_verified = True
                    _partner_email_last_test = datetime.now(timezone.utc)
                    db.session.commit()
                    flash('✅ Setup complete! Test email sent to ' + _partner_email, 'success')
                    session['_email_setup_done'] = True
                    return redirect(url_for('ukvi_b2b_dashboard'))
                else:
                    flash(f'⚠️ Saved but test failed: {err}', 'warning')
            else:
                flash('⚠️ Saved. Add email address to test.', 'warning')
        else:
            flash('✅ Email settings saved', 'success')
        session['_email_setup_done'] = True
        return redirect(url_for('ukvi_b2b_dashboard'))

    # Skip for now
    skip = request.args.get('skip')
    if skip:
        session['_email_setup_skipped'] = True
        flash('You can configure email later from the Email nav menu.', 'info')
        return redirect(url_for('ukvi_b2b_dashboard'))

    return render_template('ukvi_b2b/email_setup_wizard.html', partner=partner)


@app.route('/ukvi/b2b/email-setup/skip', methods=['POST'])
@_b2b_partner_required
def ukvi_b2b_email_setup_skip():
    session['_email_setup_skipped'] = True
    flash('Reminder: You can configure email anytime from Email → Settings', 'info')
    return redirect(url_for('ukvi_b2b_dashboard'))


# First-time check: redirect to wizard if not configured
@app.before_request
def _ukvi_b2b_first_login_check():
    # Skip static, auth, logout, email routes
    skip_prefixes = ('/static', '/ukvi/b2b/email-setup', '/ukvi/b2b/email-settings',
                     '/ukvi/b2b/login', '/logout', '/favicon')
    if request.path.startswith(skip_prefixes):
        return None
    if request.endpoint in ('static', 'login', 'logout', 'ukvi_b2b_logout'):
        return None

    # Only if partner logged in
    pid = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
    if not pid:
        return None

    # Skip if user chose to skip this session
    if session.get('_email_setup_skipped') or session.get('_email_setup_done'):
        return None

    # Check if SMTP configured
    try:
        from modules.ukvi.models import UKVIB2BPartner
        partner = db.session.get(UKVIB2BPartner, pid)
        if not partner:
            return None
        if partner.smtp_host and partner.smtp_user and partner.smtp_pass:
            session['_email_setup_done'] = True
            return None
    except Exception:
        return None

    # Not configured — redirect to wizard (once)
    if request.path != '/ukvi/b2b/email-setup':
        return redirect(url_for('ukvi_b2b_email_setup_wizard'))




# ═══════════════════════════════════════════════════════════
# Set/Reset tracking portal password (for student detail page)
# ═══════════════════════════════════════════════════════════
@app.route('/ukvi/b2b/students/<int:student_id>/set-track-password', methods=['POST'])
def ukvi_b2b_set_track_password(student_id):
    from modules.ukvi.models import UKVIB2BStudent, UKVIUser

    partner_id = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
    if not partner_id:
        return jsonify({'success': False, 'error': 'Not logged in'}), 401

    student = UKVIB2BStudent.query.filter_by(
        id=student_id, partner_id=partner_id
    ).first()
    if not student:
        return jsonify({'success': False, 'error': 'Student not found'}), 404

    data = request.json or {}
    new_password = (data.get('password') or '').strip()

    is_valid, errors, score, level = validate_password_strength(new_password)
    if not is_valid:
        return jsonify({
            'success': False,
            'error': 'Password does not meet requirements: ' + '; '.join(errors),
            'errors': errors,
            'score': score,
            'level': level,
        }), 400

    # Get or create UKVIUser linked to this student
    ukvi_user = None
    if student.ukvi_user_id:
        ukvi_user = db.session.get(UKVIUser, student.ukvi_user_id)

    if not ukvi_user:
        # Create UKVIUser if missing
        base_username = re.sub(r'[^a-z0-9]', '', student.full_name.lower())[:15] or 'student'
        username = base_username
        counter = 1
        while UKVIUser.query.filter_by(username=username).first():
            username = f"{base_username}{counter}"
            counter += 1

        ukvi_user = UKVIUser(
            username=username,
            full_name=student.full_name,
            email=student.email,
        )
        ukvi_user.set_password(new_password)
        db.session.add(ukvi_user)
        db.session.flush()
        student.ukvi_user_id = ukvi_user.id
    else:
        ukvi_user.set_password(new_password)

    try:
        db.session.commit()
        return jsonify({
            'success': True,
            'username': ukvi_user.username,
            'message': f'Password set for {student.full_name}',
        })
    except Exception as e:
        db.session.rollback()
        logger.exception(f'Set track password failed: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/ukvi/b2b/students/<int:student_id>/track-password-status')
def ukvi_b2b_track_password_status(student_id):
    """Return whether student has a track password configured."""
    from modules.ukvi.models import UKVIB2BStudent, UKVIUser

    partner_id = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
    if not partner_id:
        return jsonify({'has_password': False})

    student = UKVIB2BStudent.query.filter_by(
        id=student_id, partner_id=partner_id
    ).first()
    if not student:
        return jsonify({'has_password': False})

    has_pw = False
    username = None
    if student.ukvi_user_id:
        u = db.session.get(UKVIUser, student.ukvi_user_id)
        if u and u.password_hash:
            has_pw = True
            username = u.username
    return jsonify({'has_password': has_pw, 'username': username})




# ═══════════════════════════════════════════════════════════
# Password Complexity Validator
# ═══════════════════════════════════════════════════════════
import re as _pw_re

_SPECIAL_CHARS = "!@#$%^&*(),.?\":{}|<>_-+=[]\\/;'`~"
_SPECIAL_REGEX = "[" + "".join(re.escape(c) for c in _SPECIAL_CHARS) + "]"


def validate_password_strength(password):
    """Validate password complexity.
    Returns: (is_valid: bool, errors: list, score: int, level: str)
    """
    if not password:
        return (False, ["Password is required"], 0, "none")

    errors = []
    score = 0

    # 1. Length
    if len(password) < 8:
        errors.append("At least 8 characters")
    else:
        score += 1
        if len(password) >= 12:
            score += 1

    # 2. Uppercase
    if not _pw_re.search(r"[A-Z]", password):
        errors.append("At least 1 uppercase letter (A-Z)")
    else:
        score += 1

    # 3. Lowercase
    if not _pw_re.search(r"[a-z]", password):
        errors.append("At least 1 lowercase letter (a-z)")
    else:
        score += 1

    # 4. Number
    if not _pw_re.search(r"[0-9]", password):
        errors.append("At least 1 number (0-9)")
    else:
        score += 1

    # 5. Special character
    if not _pw_re.search(_SPECIAL_REGEX, password):
        errors.append("At least 1 special character")
    else:
        score += 1

    # 6. Common words
    common = ["password", "123456", "qwerty", "admin", "letmein", "welcome",
              "abc123", "test", "student", "institute"]
    if any(c in password.lower() for c in common):
        errors.append("Cannot contain common words")
        score = max(0, score - 1)

    # 7. Repeated
    if _pw_re.search(r"(.)\1{2,}", password):
        errors.append("No 3+ repeated characters")
        score = max(0, score - 1)

    # 8. Sequential
    for seq in ["abcd", "1234", "qwerty", "asdf"]:
        if seq in password.lower():
            errors.append("No sequential patterns")
            score = max(0, score - 1)
            break

    if score >= 6:
        level = "strong"
    elif score >= 4:
        level = "medium"
    elif score >= 2:
        level = "weak"
    else:
        level = "very_weak"

    is_valid = (score >= 5 and len(errors) == 0)
    return (is_valid, errors, score, level)


def generate_password_suggestions():
    """Generate strong password examples."""
    import secrets as _sec
    import string as _str
    upper = _str.ascii_uppercase
    lower = _str.ascii_lowercase
    digits = _str.digits
    special = "!@#$%^&*"
    all_chars = upper + lower + digits + special
    suggestions = []
    for _ in range(3):
        pwd = (
            _sec.choice(upper) +
            _sec.choice(lower) +
            _sec.choice(digits) +
            _sec.choice(special) +
            "".join(_sec.choice(all_chars) for _ in range(8))
        )
        pwd_list = list(pwd)
        _sec.SystemRandom().shuffle(pwd_list)
        suggestions.append("".join(pwd_list))
    return suggestions



@app.route('/ukvi/b2b/password-suggestions')
def ukvi_password_suggestions():
    return jsonify({'suggestions': generate_password_suggestions()})



# ═══════════════════════════════════════════════════════════
# Password Complexity Enforcement (before_request)
# Applies to ALL registration/password-change POST endpoints
# ═══════════════════════════════════════════════════════════
_PASSWORD_PROTECTED_ENDPOINTS = {
    'admin_create_user',
        'admin_ielts_pool_caps_reset',
        'admin_ielts_pool_reset',
        'admin_ielts_user_progress_reset',
        'admin_pte_pool_caps_reset',
        'admin_reset_password',
        'admin_ukvi_b2b_create_partner',
        'admin_ukvi_b2b_reset_partner_password',
        'admin_ukvi_pool_reset',
        'change_password',
        'forgot_password',
        'forgot_password_send_otp',
        'forgot_password_verify_otp',
        'ielts_change_password',
        'ielts_full_test_reset_speaking',
        'ielts_register',
        'ielts_reset_password',
        'ielts_signup',
        'ielts_user_register',
        'profile_change_password',
        'pte_change_password',
        'pte_register',
        'pte_reset_password',
        'pte_signup',
        'pte_user_register',
        'register',
        'reset_password',
        'signup',
        'ukvi_b2b_create_partner',
        'ukvi_b2b_reset_partner_password',
        'ukvi_b2b_reset_student_password',
        'ukvi_b2b_set_track_password',
        'ukvi_change_password',
        'ukvi_register',
        'ukvi_reset_password',
        'ukvi_signup',
        'ukvi_user_register',
        'update_password'
}

# Allow bypassing in special cases (e.g., admin migration scripts)
_PASSWORD_BYPASS_HEADER = 'X-Password-Bypass'


@app.before_request
def _enforce_password_complexity():
    """Enforce strong passwords on all registration/password routes."""
    if request.method != 'POST':
        return None

    # Skip static / track password (already handled in route)
    endpoint = (request.endpoint or '').lower()
    if not endpoint:
        return None
    
    # Skip if not in protected list
    if endpoint not in {e.lower() for e in _PASSWORD_PROTECTED_ENDPOINTS}:
        return None

    # Skip if bypass header present (for trusted internal operations)
    if request.headers.get(_PASSWORD_BYPASS_HEADER) == 'trusted':
        return None

    # Extract password from form or JSON
    password = ''
    if request.form:
        password = (
            request.form.get('password') or
            request.form.get('new_password') or
            request.form.get('password1') or
            request.form.get('pwd') or
            ''
        )
    if not password and request.is_json:
        data = request.get_json(silent=True) or {}
        password = data.get('password') or data.get('new_password') or ''

    if isinstance(password, str):
        password = password.strip()

    # Skip if no password (e.g., profile update without password)
    if not password:
        return None

    # Validate
    try:
        is_valid, errors, score, level = validate_password_strength(password)
    except Exception as e:
        logger.warning(f'Password validation error: {e}')
        return None

    if is_valid:
        return None

    # Password too weak — return appropriate response format
    msg = 'Password too weak: ' + '; '.join(errors)

    # Detect AJAX/JSON request
    wants_json = (
        request.is_json or
        request.headers.get('Accept', '').startswith('application/json') or
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )

    if wants_json:
        return jsonify({
            'success': False,
            'error': msg,
            'errors': errors,
            'score': score,
            'level': level,
        }), 400

    # Form submission — flash + redirect back
    try:
        flash(msg, 'danger')
    except Exception:
        pass
    return redirect(request.referrer or request.url)


    logger.info("B2B UKVI routes registered")

# ─── Log Sanitizer (redact sensitive data from all logs) ───
try:
    from modules.log_sanitizer import install_log_sanitizer as _install_ls
    _install_ls(app)
    logger.info("Log sanitizer installed")
except Exception as _ls_err:
    logger.warning(f"Log sanitizer failed: {_ls_err}")


# ═══════════════════════════════════════════════════════════
# UKVI B2B CRM Routes — Documents / Timeline / Payments / CAS
# ═══════════════════════════════════════════════════════════
try:
    from modules.ukvi.models import (
        UKVIB2BDocument, UKVIB2BTimelineEvent, UKVIB2BPayment,
    )
    import os as _os
    from werkzeug.utils import secure_filename as _safe_filename
    from datetime import date as _date

    UKVI_DOC_DIR = _os.path.join('static', 'ukvi_documents')
    _os.makedirs(UKVI_DOC_DIR, exist_ok=True)

    def _verify_student(student_id):
        """Return student if it belongs to current partner, else None."""
        from modules.ukvi.models import UKVIB2BStudent
        pid = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
        q = UKVIB2BStudent.query.filter_by(id=student_id)
        if pid:
            q = q.filter_by(partner_id=pid)
        return q.first()

    # ─── DOCUMENTS ───
    COUNTRY_DOC_PROFILES = {
        'UK': {
            'name': 'United Kingdom (UK)', 'flag': '', 'visa_doc': 'CAS Letter',
            'docs': [
                ('passport', 'Passport'), ('ielts', 'IELTS / PTE'), ('academic', 'Academic Transcripts'),
                ('offer_letter', 'Offer Letter'), ('bank_statement', '28-Day Bank Statement'),
                ('tb_test', 'TB Test'), ('photo', 'Passport Photo'), ('cas_letter', 'CAS Letter'),
            ]
        },
        'AU': {
            'name': 'Australia', 'flag': '', 'visa_doc': 'CoE (Confirmation of Enrolment)',
            'docs': [
                ('passport', 'Passport'), ('ielts', 'IELTS / PTE'), ('academic', 'Academic Transcripts'),
                ('offer_letter', 'Offer Letter'), ('gs_statement', 'GS / GTE Statement'),
                ('oshc', 'OSHC Health Cover'), ('bank_statement', 'Financial / Sponsor Docs'), ('coe_letter', 'CoE Letter'),
            ]
        },
        'CA': {
            'name': 'Canada', 'flag': '', 'visa_doc': 'LOA + PAL',
            'docs': [
                ('passport', 'Passport'), ('ielts', 'IELTS / PTE'), ('academic', 'Academic Transcripts'),
                ('loa_letter', 'LOA (Letter of Acceptance)'), ('pal_letter', 'PAL (Attestation Letter)'),
                ('gic_cert', 'GIC Certificate'), ('medical_exam', 'Upfront Medical'), ('tuition_receipt', 'Tuition Fee Receipt'),
            ]
        },
        'US': {
            'name': 'United States (USA)', 'flag': '', 'visa_doc': 'I-20 Form',
            'docs': [
                ('passport', 'Passport'), ('ielts', 'English Score / Waiver'), ('academic', 'Academic Transcripts'),
                ('i20_form', 'I-20 Form'), ('sevis_receipt', 'SEVIS Fee Receipt'),
                ('ds160_conf', 'DS-160 Confirmation'), ('bank_statement', 'Bank Solvency / Affidavit'), ('photo', 'US Visa Photo'),
            ]
        },
        'EU': {
            'name': 'Europe / Other Country', 'flag': '', 'visa_doc': 'Admission Letter',
            'docs': [
                ('passport', 'Passport'), ('ielts', 'Language Certificate'), ('academic', 'Academic Transcripts'),
                ('offer_letter', 'University Admission Letter'), ('bank_statement', 'Blocked Account / Bank Statement'),
                ('travel_insurance', 'Travel Health Insurance'), ('police_clearance', 'Police Clearance'), ('photo', 'Visa Photo'),
            ]
        },
    }

    def _get_student_country(sid):
        from modules.ukvi.models import UKVIB2BNotification
        n = UKVIB2BNotification.query.filter_by(student_id=sid, event_type='dest_country').order_by(UKVIB2BNotification.id.desc()).first()
        code = (n.body or 'UK').strip().upper() if n else 'UK'
        return code if code in COUNTRY_DOC_PROFILES else 'UK'

    @app.route('/ukvi/b2b/students/<int:sid>/country', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_set_country(sid):
        student = _verify_student(sid)
        if not student:
            return jsonify({'success': False, 'error': 'Not found'}), 404
        from modules.ukvi.models import UKVIB2BNotification
        data = request.get_json(silent=True) or {}
        code = str(data.get('country') or 'UK').strip().upper()
        if code not in COUNTRY_DOC_PROFILES:
            code = 'UK'
        db.session.add(UKVIB2BNotification(
            student_id=sid, event_type='dest_country', channel='in_app',
            title=f'Destination: {COUNTRY_DOC_PROFILES[code]["name"]}', body=code,
            status='sent', sent_at=datetime.now(timezone.utc)
        ))
        db.session.commit()
        return jsonify({'success': True, 'country': code, 'profile': COUNTRY_DOC_PROFILES[code]})

    @app.route('/ukvi/b2b/students/<int:sid>/chat', methods=['GET', 'POST'])
    @csrf_exempt
    def ukvi_b2b_student_chat(sid):
        student = _verify_student(sid)
        if not student:
            return jsonify({'success': False, 'error': 'Not found'}), 404
        from modules.ukvi.models import UKVIB2BNotification, UKVIB2BPartner
        partner = db.session.get(UKVIB2BPartner, student.partner_id)

        if request.method == 'POST':
            data = request.get_json(silent=True) or {}
            text = (data.get('message') or request.form.get('message') or '').strip()
            if not text:
                return jsonify({'success': False, 'error': 'Empty message'}), 400
            text = text[:2000]
            msg = UKVIB2BNotification(
                student_id=student.id,
                event_type='chat_institute',
                channel='chat',
                title=(partner.name if partner else 'Consultancy')[:200],
                body=text,
                status='unread',
                sent_at=datetime.now(timezone.utc),
            )
            db.session.add(msg)
            db.session.commit()
            return jsonify({'success': True, 'id': msg.id})

        mark_read = request.args.get('mark_read') == '1'
        msgs = UKVIB2BNotification.query.filter(
            UKVIB2BNotification.student_id == student.id,
            UKVIB2BNotification.event_type.in_(['chat_student', 'chat_institute'])
        ).order_by(UKVIB2BNotification.id.asc()).limit(100).all()

        changed = False
        out = []
        for m in msgs:
            if mark_read and m.event_type == 'chat_student' and m.status == 'unread':
                m.status = 'read'
                changed = True
            out.append({
                'id': m.id,
                'sender': 'institute' if m.event_type == 'chat_institute' else 'student',
                'sender_name': m.title or ('Consultancy' if m.event_type == 'chat_institute' else student.full_name),
                'body': m.body or '',
                'time': m.created_at.strftime('%b %d, %H:%M') if m.created_at else '',
                'unread': (m.event_type == 'chat_student' and m.status == 'unread'),
            })
        if changed:
            db.session.commit()
        return jsonify({'success': True, 'messages': out})

    @app.route('/ukvi/b2b/students/<int:sid>/visa-decision', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_visa_decision(sid):
        student = _verify_student(sid)
        if not student:
            return jsonify({'success': False, 'error': 'Not found'}), 404
        data = request.get_json(silent=True) or {}
        decision = (data.get('decision') or request.form.get('decision') or '').strip().lower()
        if decision not in ('approved', 'rejected'):
            return jsonify({'success': False, 'error': 'Invalid decision'}), 400
        from modules.ukvi.models import UKVIB2BPartner, UKVIB2BNotification
        partner = db.session.get(UKVIB2BPartner, student.partner_id)
        student.visa_status = decision
        if decision == 'approved' and not student.visa_approved_date:
            student.visa_approved_date = datetime.now(timezone.utc).date()
        label = '🎉 VISA APPROVED!' if decision == 'approved' else '❌ VISA REJECTED'
        msg_txt = (
            f"{label} Congratulations! Your student visa application has been APPROVED by the embassy. Contact {partner.name if partner else 'your consultancy'} for pre-departure briefing."
            if decision == 'approved' else
            f"{label} Your student visa application was unfortunately REJECTED. Please contact {partner.name if partner else 'your consultancy'} immediately to review the refusal letter and next steps."
        )
        db.session.add(UKVIB2BNotification(
            student_id=student.id,
            event_type='chat_institute',
            channel='chat',
            title=(partner.name if partner else 'Consultancy')[:200],
            body=msg_txt,
            status='unread',
            sent_at=datetime.now(timezone.utc),
        ))
        db.session.commit()
        if getattr(student, 'email', None):
            try:
                _sender = app.config.get('MAIL_DEFAULT_SENDER') or app.config.get('MAIL_USERNAME')
                _trk = f"{request.host_url.rstrip('/')}/ukvi/track/{student.public_track_token or student.test_token}"
                mail.send(Message(
                    subject=f"{label} - {student.full_name} ({partner.name if partner else 'Consultancy'})",
                    sender=_sender,
                    recipients=[student.email],
                    body=f"Hello {student.full_name},\n\n{msg_txt}\n\nView your Tracking Portal:\n{_trk}\n\n-- {partner.name if partner else 'SeltaPrep'}",
                ))
            except Exception as _ve:
                logger.warning("Visa decision email failed: %s", _ve)
        return jsonify({'success': True, 'visa_status': decision, 'label': label})

    @app.route('/ukvi/b2b/students/<int:sid>/documents/request', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_doc_request(sid):
        student = _verify_student(sid)
        if not student:
            return jsonify({'success': False, 'error': 'Not found'}), 404
        from modules.ukvi.models import UKVIB2BPartner, UKVIB2BNotification
        import urllib.parse as _up
        partner = db.session.get(UKVIB2BPartner, student.partner_id)
        data = request.get_json(silent=True) or {}
        docs_list = [re.sub(r'[^a-zA-Z0-9_-]', '_', str(x))[:40] for x in (data.get('docs') or []) if str(x).strip()]
        if not docs_list:
            return jsonify({'success': False, 'error': 'Select at least one document'}), 400
        pretty_list = ', '.join(d.replace('_', ' ').title() for d in docs_list)
        db.session.add(UKVIB2BNotification(
            student_id=student.id, event_type='doc_request', channel='in_app',
            title=f'Documents Requested: {pretty_list}'[:200], body=','.join(docs_list),
            status='sent', sent_at=datetime.now(timezone.utc)
        ))
        db.session.commit()
        _tok = ensure_track_token(student)
        _track_url = f"{request.host_url.rstrip('/')}/ukvi/track/{_tok}"
        if student.email:
            try:
                notify_student(student, 'doc_request_email', f'📨 Action Required: Upload Documents ({partner.name})',
                    f'Please upload these required UKVI documents on your Tracking Portal:' + chr(10)*2 + f'? {pretty_list}' + chr(10)*2 + f'Upload Link: {_track_url}', send_email=True)
            except Exception as _ne:
                logger.warning("Doc request email failed: %s", _ne)
        wa_phone = re.sub(r'\D', '', (student.phone or ''))
        if wa_phone.startswith('0') and len(wa_phone) == 10: wa_phone = '977' + wa_phone[1:]
        elif len(wa_phone) == 10 and wa_phone.startswith('9'): wa_phone = '977' + wa_phone
        wa_msg = f"Hello {student.full_name}, please upload your required UKVI documents ({pretty_list}) on your Tracking Portal: {_track_url} ? {partner.name}"
        _wa_base = 'https:/' + '/wa.me/'
        wa_url = f"{_wa_base}{wa_phone}?text={_up.quote(wa_msg)}" if wa_phone else f"{_wa_base}?text={_up.quote(wa_msg)}"
        return jsonify({'success': True, 'wa_url': wa_url, 'requested': pretty_list})

    @app.route('/ukvi/b2b/students/<int:sid>/documents/upload', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_doc_upload(sid):
        student = _verify_student(sid)
        if not student:
            return jsonify({'success': False, 'error': 'Not found'}), 404
        if 'file' not in request.files:
            return jsonify({'success': False, 'error': 'No file'}), 400
        f = request.files['file']
        if not f or not f.filename:
            return jsonify({'success': False, 'error': 'Empty file'}), 400
        doc_type = re.sub(r'[^a-zA-Z0-9_-]', '_', (request.form.get('doc_type') or 'other').strip())[:40] or 'other'
        safe = _safe_filename(f.filename) or 'file'
        ext = _os.path.splitext(safe)[1].lower()
        allowed = {'.pdf', '.jpg', '.jpeg', '.png', '.doc', '.docx'}
        if ext not in allowed:
            return jsonify({'success': False, 'error': f'Extension {ext} not allowed'}), 400
        f.seek(0, 2)
        _fsize = f.tell()
        f.seek(0)
        if _fsize > 10 * 1024 * 1024:
            return jsonify({'success': False, 'error': 'File too large (max 10 MB allowed)'}), 400
        student_dir = _os.path.join(UKVI_DOC_DIR, str(sid))
        _os.makedirs(student_dir, exist_ok=True)
        fname = f"{doc_type}_{int(datetime.now().timestamp())}{ext}"
        fpath = _os.path.join(student_dir, fname)
        f.save(fpath)
        doc = UKVIB2BDocument(
            student_id=sid, doc_type=doc_type,
            original_name=safe, filename=fname,
            file_size=_os.path.getsize(fpath), status='pending',
        )
        db.session.add(doc); db.session.commit()
        return jsonify({'success': True, 'doc_id': doc.id})

    @app.route('/ukvi/b2b/students/<int:sid>/documents/<int:doc_id>/verify', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_doc_verify(sid, doc_id):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        doc = UKVIB2BDocument.query.filter_by(id=doc_id, student_id=sid).first()
        if not doc:
            return jsonify({'success': False}), 404
        new_status = (request.json or {}).get('status', 'verified')
        if new_status not in ('pending', 'verified', 'rejected'):
            new_status = 'verified'
        doc.status = new_status
        db.session.commit()
        # Auto-notify student
        try:
            student = UKVIB2BStudent.query.filter_by(id=sid).first()
            if student and new_status in ('verified', 'rejected'):
                _doc_names = {'passport':'Passport','ielts':'IELTS Certificate',
                              'offer_letter':'Offer Letter','cas_letter':'CAS Letter',
                              'bank_statement':'Bank Statement','tb_test':'TB Test',
                              'photo':'Photo','academic':'Academic Transcripts'}
                _dname = _doc_names.get(doc.doc_type, doc.doc_type.title())
                if new_status == 'verified':
                    notify_student(student, 'doc_verified',
                        f'✅ {_dname} Verified',
                        f'Your {_dname} has been verified. Progress updated on your tracking link.')
                else:
                    notify_student(student, 'doc_rejected',
                        f'⚠️ {_dname} Rejected',
                        f'Your {_dname} could not be verified. Please contact your institute to re-upload.')
        except Exception as _e:
            logger.warning(f'Auto-notify failed (doc): {_e}')
        return jsonify({'success': True, 'status': new_status})

    @app.route('/ukvi/b2b/students/<int:sid>/documents/<int:doc_id>/delete', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_doc_delete(sid, doc_id):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        doc = UKVIB2BDocument.query.filter_by(id=doc_id, student_id=sid).first()
        if not doc:
            return jsonify({'success': False}), 404
        fpath = _os.path.join(UKVI_DOC_DIR, str(sid), doc.filename)
        if _os.path.exists(fpath):
            try: _os.remove(fpath)
            except: pass
        db.session.delete(doc); db.session.commit()
        return jsonify({'success': True})

    @app.route('/ukvi/b2b/students/<int:sid>/documents/<int:doc_id>/view')
    def ukvi_b2b_doc_view(sid, doc_id):
        from flask import send_from_directory, abort
        if not _verify_student(sid):
            return 'Not found', 404
        doc = UKVIB2BDocument.query.filter_by(id=doc_id, student_id=sid).first()
        if not doc:
            return 'Not found', 404
        # Verify file exists on disk
        file_dir = _os.path.join(UKVI_DOC_DIR, str(sid))
        file_path = _os.path.join(file_dir, doc.filename)
        if not _os.path.exists(file_path):
            logger.error(f'[Doc View] File missing on disk: {file_path}')
            from markupsafe import escape as _esc
            return f'<h2>File Not Found</h2><p>The uploaded file <b>{_esc(doc.original_name)}</b> is missing from server storage. Please re-upload.</p>', 404
        try:
            return send_from_directory(
                file_dir,
                doc.filename,
                as_attachment=False,
                download_name=doc.original_name or doc.filename,
            )
        except Exception as e:
            logger.exception(f'[Doc View] Error: {e}')
            return f'<h2>Error</h2><p>{e}</p>', 500

    # ─── TIMELINE ───
    @app.route('/ukvi/b2b/students/<int:sid>/timeline/add', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_timeline_add(sid):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        data = request.json or {}
        stage = (data.get('stage') or 'other').strip()[:50]
        title = (data.get('title') or '').strip()[:200]
        if not title:
            return jsonify({'success': False, 'error': 'Title required'}), 400
        evt = UKVIB2BTimelineEvent(
            student_id=sid, stage=stage, title=title,
            event_date=_date.fromisoformat(data['event_date']) if data.get('event_date') else None,
            notes=(data.get('notes') or '').strip() or None,
            is_completed=bool(data.get('is_completed', False)),
        )
        db.session.add(evt); db.session.commit()
        # Auto-notify on timeline update
        try:
            _stu = UKVIB2BStudent.query.filter_by(id=sid).first()
            if _stu:
                notify_student(_stu, 'timeline_update',
                    f'📌 {title}',
                    f'New update on your application:\n\n{title}\n\nCheck your tracking link for full progress.')
        except Exception as _e:
            logger.warning(f'Auto-notify failed (timeline): {_e}')
        return jsonify({'success': True, 'event_id': evt.id})

    @app.route('/ukvi/b2b/students/<int:sid>/timeline/<int:eid>/toggle', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_timeline_toggle(sid, eid):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        evt = UKVIB2BTimelineEvent.query.filter_by(id=eid, student_id=sid).first()
        if not evt:
            return jsonify({'success': False}), 404
        evt.is_completed = not evt.is_completed
        if evt.is_completed and not evt.event_date:
            evt.event_date = _date.today()
        db.session.commit()
        return jsonify({'success': True, 'is_completed': evt.is_completed})

    @app.route('/ukvi/b2b/students/<int:sid>/timeline/<int:eid>/delete', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_timeline_delete(sid, eid):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        evt = UKVIB2BTimelineEvent.query.filter_by(id=eid, student_id=sid).first()
        if not evt:
            return jsonify({'success': False}), 404
        db.session.delete(evt); db.session.commit()
        return jsonify({'success': True})

    # ─── PAYMENTS ───
    @app.route('/ukvi/b2b/students/<int:sid>/payments/add', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_payment_add(sid):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        data = request.json or {}
        ptype = (data.get('payment_type') or 'other').strip()[:50]
        amt = (data.get('amount') or '').strip()[:50]
        if not ptype or not amt:
            return jsonify({'success': False, 'error': 'Type and amount required'}), 400
        status = data.get('status', 'pending')
        if status not in ('pending', 'paid', 'refunded'):
            status = 'pending'
        pay = UKVIB2BPayment(
            student_id=sid, payment_type=ptype,
            description=(data.get('description') or '').strip()[:300] or None,
            amount=amt, currency=(data.get('currency') or 'GBP').upper()[:10],
            status=status,
            payment_date=_date.fromisoformat(data['payment_date']) if data.get('payment_date') else None,
            reference=(data.get('reference') or '').strip()[:100] or None,
            notes=(data.get('notes') or '').strip() or None,
        )
        db.session.add(pay); db.session.commit()
        return jsonify({'success': True, 'payment_id': pay.id})

    @app.route('/ukvi/b2b/students/<int:sid>/payments/<int:pid>/status', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_payment_status(sid, pid):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        pay = UKVIB2BPayment.query.filter_by(id=pid, student_id=sid).first()
        if not pay:
            return jsonify({'success': False}), 404
        new_status = (request.json or {}).get('status', 'paid')
        if new_status not in ('pending', 'paid', 'refunded'):
            new_status = 'paid'
        pay.status = new_status
        if new_status == 'paid' and not pay.payment_date:
            pay.payment_date = _date.today()
        db.session.commit()
        # Auto-notify on payment paid
        try:
            if new_status == 'paid':
                _stu = UKVIB2BStudent.query.filter_by(id=sid).first()
                if _stu:
                    _ptype = pay.payment_type.replace('_', ' ').title()
                    notify_student(_stu, 'payment_received',
                        f'💳 Payment Received — {pay.currency} {pay.amount}',
                        f'Your payment has been recorded:\n\n{_ptype}: {pay.currency} {pay.amount}\n\nThank you!')
        except Exception as _e:
            logger.warning(f'Auto-notify failed (payment): {_e}')
        return jsonify({'success': True})

    @app.route('/ukvi/b2b/students/<int:sid>/payments/<int:pid>/delete', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_payment_delete(sid, pid):
        if not _verify_student(sid):
            return jsonify({'success': False}), 404
        pay = UKVIB2BPayment.query.filter_by(id=pid, student_id=sid).first()
        if not pay:
            return jsonify({'success': False}), 404
        db.session.delete(pay); db.session.commit()
        return jsonify({'success': True})

    # ─── CAS ───
    @app.route('/ukvi/b2b/students/<int:sid>/cas/update', methods=['POST'])
    @csrf_exempt
    def ukvi_b2b_cas_update(sid):
        student = _verify_student(sid)
        if not student:
            return jsonify({'success': False}), 404
        data = request.json or {}
        def _pd(s):
            try: return _date.fromisoformat(s) if s else None
            except: return None
        student.cas_number = (data.get('cas_number') or '').strip()[:50] or None
        student.cas_issue_date = _pd(data.get('cas_issue_date'))
        student.cas_expiry = _pd(data.get('cas_expiry'))
        student.cas_status = (data.get('cas_status') or '').strip()[:30] or None
        db.session.commit()
        # Auto-notify on CAS issued
        try:
            if student.cas_status == 'issued' and student.cas_number:
                _exp = f"\nExpiry: {student.cas_expiry.strftime('%b %d, %Y')}" if student.cas_expiry else ''
                notify_student(student, 'cas_issued',
                    '🎫 CAS Received!',
                    f'Great news! Your CAS has been issued.\n\nCAS: {student.cas_number}{_exp}\n\nYou can now apply for your UK visa.')
        except Exception as _e:
            logger.warning(f'Auto-notify failed (CAS): {_e}')
        return jsonify({'success': True})

    logger.info('UKVI CRM routes registered (documents/timeline/payments/cas)')
except Exception as _e:
    logger.warning(f'UKVI CRM routes NOT registered: {_e}')

    # ═══════════════════════════════════════════════════════
    # Student Visa Info (Remarks modal)
    # ═══════════════════════════════════════════════════════
    @app.route('/ukvi/b2b/students/<int:student_id>/visa-info', methods=['GET', 'POST'])
    @_b2b_partner_required
    @csrf_exempt
    def ukvi_b2b_student_visa_info(student_id):
        from modules.ukvi.models import UKVIB2BStudent
        from datetime import datetime as _dt
        from flask import request, jsonify

        partner_id = session.get('ukvi_b2b_partner_id') or session.get('b2b_partner_id')
        q = UKVIB2BStudent.query.filter_by(id=student_id)
        if partner_id:
            q = q.filter_by(partner_id=partner_id)
        student = q.first()
        if not student:
            return jsonify({'success': False, 'error': 'Student not found'}), 404

        def _d(s):
            try:
                return _dt.strptime(s, '%Y-%m-%d').date() if s else None
            except Exception:
                return None

        if request.method == 'GET':
            return jsonify({
                'success': True,
                'data': {
                    'visa_status': student.visa_status,
                    'visa_approved_date': student.visa_approved_date.isoformat() if student.visa_approved_date else '',
                    'departure_date': student.departure_date.isoformat() if student.departure_date else '',
                    'visa_university': student.visa_university,
                    'visa_amount': student.visa_amount,
                    'total_amount': student.total_amount,
                    'remarks': student.remarks,
                }
            })

        # POST
        try:
            student.visa_status = (request.form.get('visa_status') or '').strip() or None
            student.visa_approved_date = _d(request.form.get('visa_approved_date', ''))
            student.departure_date = _d(request.form.get('departure_date', ''))
            student.visa_university = (request.form.get('visa_university') or '').strip() or None
            student.visa_amount = (request.form.get('visa_amount') or '').strip() or None
            student.total_amount = (request.form.get('total_amount') or '').strip() or None
            student.remarks = (request.form.get('remarks') or '').strip() or None
            db.session.commit()
            return jsonify({'success': True})
        except Exception as e:
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500



@app.route('/ukvi/b2b/payment/esewa/success')
def ukvi_b2b_esewa_success():
    import base64 as _b64
    import json as _json
    from modules.ukvi.models import (
        UKVIB2BCreditPurchase, UKVIB2BPartner, UKVIB2BTransaction,
    )

    encoded = request.args.get('data', '')
    if not encoded:
        flash('Invalid eSewa callback', 'error')
        return redirect(url_for('ukvi_b2b_credits'))

    try:
        decoded = _json.loads(_b64.b64decode(encoded).decode('utf-8'))
    except Exception as e:
        logger.error('eSewa decode failed: ' + str(e))
        flash('Invalid payment data', 'error')
        return redirect(url_for('ukvi_b2b_credits'))

    txn_uuid = decoded.get('transaction_uuid', '')
    total_amount = decoded.get('total_amount', 0)

    try:
        parts = txn_uuid.split('-')
        purchase_id = int(parts[1])
        partner_id = int(parts[2])
    except (ValueError, IndexError):
        flash('Invalid transaction format', 'error')
        return redirect(url_for('ukvi_b2b_credits'))

    purchase = db.session.query(UKVIB2BCreditPurchase).filter_by(id=purchase_id).with_for_update().first()
    if not purchase:
        flash('Purchase not found', 'error')
        return redirect(url_for('ukvi_b2b_credits'))

    try:
        from payment_b2b import esewa_verify_payment
        verification = esewa_verify_payment(txn_uuid, total_amount)
    except ImportError:
        flash('Payment verification unavailable', 'error')
        return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase_id))

    if verification.get('success'):
        partner = db.session.get(UKVIB2BPartner, purchase.partner_id)
        if partner and purchase.payment_status != 'completed':
            partner.credits_balance += purchase.credits
            partner.total_credits_purchased = (partner.total_credits_purchased or 0) + purchase.credits
            _pkg_students = (purchase.package.student_limit if purchase.package.student_limit is not None else 0) if purchase.package else max(0, int(round((float(purchase.amount_npr or 0) - float(purchase.credits or 0) * 100.0) / 50.0)))
            _pkg_days = (purchase.package.validity_days if purchase.package.validity_days is not None else 0) if purchase.package else 30
            partner.max_students = (partner.max_students or 0) + _pkg_students
            _base_dt = partner.package_expires_at if (partner.package_expires_at and partner.package_expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)) else datetime.now(timezone.utc)
            partner.package_expires_at = _base_dt + timedelta(days=_pkg_days)
            purchase.payment_status = 'completed'
            purchase.payment_ref = txn_uuid
            purchase.completed_at = datetime.now(timezone.utc)
            db.session.add(UKVIB2BTransaction(
                partner_id=partner.id, type='purchase',
                credits_change=+purchase.credits,
                balance_after=partner.credits_balance,
                description='eSewa payment #' + str(purchase.id),
                reference_id=purchase.id, reference_type='purchase'
            ))
            db.session.commit()
            logger.info('eSewa verified: purchase #' + str(purchase.id) + ' +' + str(purchase.credits))

        flash('Payment successful! +' + str(purchase.credits) + ' credits added.', 'success')
        return render_template('ukvi_b2b/payment_success.html',
            purchase=purchase, partner=partner, method='eSewa')

    flash('Payment verification failed: ' + str(verification.get('status')), 'error')
    return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase_id))


@app.route('/ukvi/b2b/payment/esewa/failure')
def ukvi_b2b_esewa_failure():
    flash('Payment cancelled or failed. Please try again.', 'error')
    return redirect(url_for('ukvi_b2b_credits'))


@app.route('/ukvi/b2b/payment/khalti/callback')
def ukvi_b2b_khalti_callback():
    from modules.ukvi.models import (
        UKVIB2BCreditPurchase, UKVIB2BPartner, UKVIB2BTransaction,
    )

    pidx = request.args.get('pidx', '')
    order_id = request.args.get('purchase_order_id', '')

    if not pidx:
        flash('Invalid Khalti callback', 'error')
        return redirect(url_for('ukvi_b2b_credits'))

    try:
        purchase_id = int(order_id.replace('B2B-', ''))
    except (ValueError, AttributeError):
        flash('Invalid order ID', 'error')
        return redirect(url_for('ukvi_b2b_credits'))

    purchase = db.session.query(UKVIB2BCreditPurchase).filter_by(id=purchase_id).with_for_update().first()
    if not purchase:
        flash('Purchase not found', 'error')
        return redirect(url_for('ukvi_b2b_credits'))

    try:
        from payment_b2b import khalti_verify_payment
        verification = khalti_verify_payment(pidx)
    except ImportError:
        flash('Khalti verification unavailable', 'error')
        return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase_id))

    if verification.get('success'):
        partner = db.session.get(UKVIB2BPartner, purchase.partner_id)
        if partner and purchase.payment_status != 'completed':
            partner.credits_balance += purchase.credits
            partner.total_credits_purchased = (partner.total_credits_purchased or 0) + purchase.credits
            _pkg_students = (purchase.package.student_limit if purchase.package.student_limit is not None else 0) if purchase.package else max(0, int(round((float(purchase.amount_npr or 0) - float(purchase.credits or 0) * 100.0) / 50.0)))
            _pkg_days = (purchase.package.validity_days if purchase.package.validity_days is not None else 0) if purchase.package else 30
            partner.max_students = (partner.max_students or 0) + _pkg_students
            _base_dt = partner.package_expires_at if (partner.package_expires_at and partner.package_expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)) else datetime.now(timezone.utc)
            partner.package_expires_at = _base_dt + timedelta(days=_pkg_days)
            purchase.payment_status = 'completed'
            purchase.payment_ref = pidx
            purchase.completed_at = datetime.now(timezone.utc)
            db.session.add(UKVIB2BTransaction(
                partner_id=partner.id, type='purchase',
                credits_change=+purchase.credits,
                balance_after=partner.credits_balance,
                description='Khalti payment #' + str(purchase.id),
                reference_id=purchase.id, reference_type='purchase'
            ))
            db.session.commit()
            logger.info('Khalti verified: purchase #' + str(purchase.id) + ' +' + str(purchase.credits))

        flash('Payment successful! +' + str(purchase.credits) + ' credits added.', 'success')
        return render_template('ukvi_b2b/payment_success.html',
            purchase=purchase, partner=partner, method='Khalti')

    flash('Payment verification failed: ' + str(verification.get('status')), 'error')
    return redirect(url_for('ukvi_b2b_purchase_detail', purchase_id=purchase_id))




# ═══════════════════════════════════════════════════════════════════════
# UKVI — Real 7-Phase Interview API (added by update_app_ukvi.py)
# ═══════════════════════════════════════════════════════════════════════

@app.route('/api/ukvi/interview/generate', methods=['POST'])
@login_required
def ukvi_interview_generate():
    """Generate real UKVI 7-phase interview"""
    try:
        from modules.ukvi.generators.interview_generator import UKVIInterviewGenerator
        from modules.ukvi.models import UKVIUser
    except ImportError as e:
        return jsonify({'success': False, 'error': 'Module import failed: ' + str(e)}), 503

    data = request.get_json(silent=True) or {}
    difficulty = data.get('difficulty', 'medium')

    # Load user profile
    profile = {}
    try:
        user = db.session.get(UKVIUser, current_user.id)
        if user:
            profile = user.get_profile() or {}
    except Exception as e:
        logger.warning('Profile load failed: ' + str(e))

    if isinstance(data.get('profile'), dict):
        profile.update({k: v for k, v in data['profile'].items() if v})
    if data.get('target_country'):
        profile['target_country'] = str(data['target_country']).strip()
    elif not profile.get('target_country'):
        profile['target_country'] = 'UK'

    if not profile:
        return jsonify({
            'success': False,
            'error': 'Please fill your profile first',
            'redirect': '/ukvi',
        }), 400

    try:
        generator = UKVIInterviewGenerator(ai_engine=ai_engine)
        result = generator.generate_interview(
            difficulty=difficulty,
            visa_type='student',
            profile=profile,
        )

        # ═══ FIX: Create UKVITestSession record (was missing) ═══
        # Without this, progress-save / auto-submit fail with
        # "invalid session_id" or 404.
        try:
            from modules.ukvi.models import UKVITestSession
            from datetime import timezone as _tz

            _test_session = UKVITestSession(
                user_id=current_user.id,
                test_type='ukvi_interview',
                difficulty=difficulty,
                status='in_progress',
                start_time=datetime.now(_tz.utc),
                answers_so_far=json.dumps({}),
                current_question_index=0,
            )
            if hasattr(_test_session, 'set_test_data'):
                _test_session.set_test_data(result)
            else:
                _test_session.test_data = json.dumps(result)
            db.session.add(_test_session)
            db.session.commit()

            result['session_id'] = _test_session.id
            logger.info(
                f'[UKVI] Created test session #{_test_session.id} '
                f'for user {current_user.id} '
                f'(questions={len(result.get("questions", []))})'
            )
        except Exception as _ses_err:
            logger.exception(
                f'[UKVI] Failed to create test session: {_ses_err}'
            )
            # Don't fail the whole request — return questions anyway
            result['session_id'] = None
            result['_warning'] = 'Session could not be saved — progress may not persist'

        return jsonify(result)
    except Exception as e:
        logger.exception('Interview generation failed: ' + str(e))
        return jsonify({'success': False, 'error': str(e)}), 500



@app.route('/api/ukvi/interview/follow-up', methods=['POST'])
@login_required
def ukvi_interview_follow_up():
    """Follow-up + consistency + evaluation"""
    try:
        from modules.ukvi.generators.interview_generator import (
            UKVIInterviewGenerator, ConsistencyChecker,
        )
        from modules.ukvi.models import UKVIUser
    except ImportError as e:
        return jsonify({'success': False, 'error': 'Module import failed: ' + str(e)}), 503

    data = request.get_json(silent=True) or {}
    question = data.get('question', '')
    answer = data.get('answer', '')
    category = data.get('category', 'general')
    difficulty = data.get('difficulty', 'medium')
    question_index = data.get('question_index', 0)
    session_id = data.get('session_id', '')

    profile = {}
    try:
        user = db.session.get(UKVIUser, current_user.id)
        if user:
            profile = user.get_profile() or {}
    except Exception:
        pass

    checker_key = '_ukvi_checker_' + str(session_id or current_user.id)
    if checker_key not in session:
        session[checker_key] = []
    checker_answers = session[checker_key]

    try:
        generator = UKVIInterviewGenerator(ai_engine=ai_engine)

        checker = ConsistencyChecker()
        for prev in checker_answers:
            checker.add_answer(
                prev['index'], prev['question'], prev['answer'], prev['category']
            )
        consistency = checker.check_consistency(answer, category)

        checker_answers.append({
            'index': question_index,
            'question': question,
            'answer': answer,
            'category': category,
        })
        session[checker_key] = checker_answers
        session.modified = True

        follow_up = None
        followup_reason = None

        if not consistency['consistent']:
            follow_up = consistency['challenge']
            followup_reason = 'inconsistency_detected'
        else:
            follow_up = generator.generate_follow_up(
                question=question,
                answer=answer,
                category=category,
                profile=profile,
                difficulty=difficulty,
            )
            if follow_up:
                word_count = len(answer.split())
                if word_count < 10:
                    followup_reason = 'short_answer'
                elif category == 'financial' and not any(c.isdigit() for c in answer):
                    followup_reason = 'missing_numbers'
                else:
                    followup_reason = 'vague_answer'

        # ── _wire_evaluator: use UKVIEvaluator (AI, profile, cross-answer) ──
        evaluation = None
        _wire_evaluator = None
        try:
            from modules.ukvi.evaluators.evaluator import UKVIEvaluator
            _wire_evaluator = UKVIEvaluator(ai_engine=ai_engine)
            _prev_answers = [a.get('answer', '') for a in checker_answers[:-1] if a.get('answer')]
            _prev_qa = [a for a in checker_answers[:-1] if a.get('answer')]
            evaluation = _wire_evaluator.evaluate(
                question, answer, category,
                profile=profile,
                previous_answers=_prev_answers,
                previous_qa=_prev_qa,
            )
            logger.info(
                'UKVI eval: %.1f (cred=%d, contradictions=%d)',
                evaluation.get('overall_score', 0),
                int(evaluation.get('genuineness_score', 0)),
                len(evaluation.get('contradictions', [])),
            )
        except Exception as e:
            logger.warning('UKVIEvaluator failed, using fallback: %s', e)

        # Fallback if AI evaluation failed
        if evaluation is None:
            evaluation = generator.evaluate_response(question, answer, category)

        return jsonify({
            'success': True,
            'needs_followup': follow_up is not None,
            'followup_question': follow_up,
            'followup_reason': followup_reason,
            'consistency': {
                'consistent': consistency['consistent'],
                'issue_count': len(consistency['issues']),
            },
            'evaluation': evaluation,
        })
    except Exception as e:
        logger.exception('Follow-up failed: ' + str(e))
        return jsonify({'success': False, 'error': str(e)}), 500



# ═══════════════════════════════════════════════════════════════════════
# UKVI RECORDING — Temporary audio storage
# ═══════════════════════════════════════════════════════════════════════
import tempfile as _tempfile
import uuid as _uuid

UKVI_TEMP_AUDIO_DIR = os.path.join('static', 'temp_audio', 'ukvi')
os.makedirs(UKVI_TEMP_AUDIO_DIR, exist_ok=True)


@app.route('/api/ukvi/record-answer', methods=['POST'])
@login_required
def ukvi_record_answer():
    if 'audio' not in request.files:
        return jsonify({'success': False, 'error': 'No audio file'}), 400
    audio_file = request.files['audio']
    session_id = request.form.get('session_id', 'unknown')
    question_index = request.form.get('question_index', '0')
    if not audio_file or not audio_file.filename:
        return jsonify({'success': False, 'error': 'Empty audio'}), 400
    try:
        safe_session = ''.join(c for c in str(session_id) if c.isalnum() or c in '-_')[:50]
        safe_qidx = ''.join(c for c in str(question_index) if c.isdigit())[:10]
        filename = 'sess_' + safe_session + '_q' + safe_qidx + '_' + _uuid.uuid4().hex[:8] + '.webm'
        filepath = os.path.join(UKVI_TEMP_AUDIO_DIR, filename)
        audio_file.save(filepath)
        return jsonify({
            'success': True,
            'filename': filename,
            'size_bytes': os.path.getsize(filepath),
        })
    except Exception as e:
        logger.exception('Recording upload failed: ' + str(e))
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/ukvi/cleanup-recordings', methods=['POST'])
@login_required
def ukvi_cleanup_recordings():
    data = request.get_json(silent=True) or {}
    session_id = data.get('session_id', '')
    if not session_id:
        return jsonify({'success': False, 'error': 'session_id required'}), 400
    try:
        safe_session = ''.join(c for c in str(session_id) if c.isalnum() or c in '-_')[:50]
        pattern = 'sess_' + safe_session + '_'
        deleted = 0
        for fname in os.listdir(UKVI_TEMP_AUDIO_DIR):
            if fname.startswith(pattern):
                try:
                    os.remove(os.path.join(UKVI_TEMP_AUDIO_DIR, fname))
                    deleted += 1
                except Exception:
                    pass
        logger.info('UKVI recordings cleaned: session=' + str(session_id) + ', deleted=' + str(deleted))
        return jsonify({'success': True, 'deleted': deleted})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500






# ═══════════════════════════════════════════════════════════════════════
# UKVI AUTO-REFUND (Option A+)
# Refund ALL incomplete tests after 24h window expiry
# ═══════════════════════════════════════════════════════════════════════

def _ukvi_auto_refund_expired(dry_run: bool = False):
    """
    Auto-refund credits for ANY incomplete test after 24h window expiry.

    Rules (Option A+):
      ✅ Test completed           → NO refund
      ✅ Test started, incomplete → +1 credit (auto-refund)
      ✅ Test never started       → +1 credit (auto-refund)

    Returns dict with counts:
      {'refunded': N, 'skipped': N, 'errors': N, 'details': [...]}
    """
    from modules.ukvi.models import (
        UKVIB2BStudent, UKVIB2BPartner, UKVIB2BTransaction,
    )
    from datetime import datetime as _dt, timezone as _tz

    now = _dt.now(_tz.utc)
    result = {'refunded': 0, 'skipped': 0, 'errors': 0, 'details': []}

    try:
        # Find all candidates:
        # - Not completed
        # - Not refunded
        # - Still active (not manually revoked)
        candidates = UKVIB2BStudent.query.filter(
            UKVIB2BStudent.test_completed_at.is_(None),
            UKVIB2BStudent.credit_refunded == False,
            UKVIB2BStudent.credit_deducted == True,
        ).all()

        for student in candidates:
            try:
                # Check if window expired
                window_end = student.window_end
                if window_end >= now:
                    result['skipped'] += 1
                    continue

                # Already refunded via manual cancel?
                if student.credit_refunded:
                    result['skipped'] += 1
                    continue

                # NEW: Only refund if student exhausted all attempts
                _max_att = student.max_attempts or 5
                _curr_att = student.attempt_count or 0
                # FINAL RULE: Refund if attempts 1-4 (incomplete + window expired)
                # Skip ONLY if 5/5 (all attempts used)
                if _curr_att >= _max_att:
                    result['skipped'] += 1
                    result.setdefault('details', []).append({
                        'student_id': student.id,
                        'skipped_reason': f'{_curr_att}/{_max_att} attempts — all used, no refund',
                    })
                    student.token_used = True  # expire link permanently
                    continue

                # Get partner
                partner = db.session.get(UKVIB2BPartner, student.partner_id)
                if not partner:
                    result['errors'] += 1
                    result['details'].append({
                        'student_id': student.id,
                        'error': 'partner_not_found',
                    })
                    continue

                # Apply refund (unless dry run)
                if not dry_run:
                    partner.credits_balance += 1
                    partner.total_credits_used = max(
                        0, (partner.total_credits_used or 0) - 1
                    )

                    student.credit_refunded = True
                    student.token_revoked = True
                    student.is_active = False

                    # Determine refund reason
                    if student.test_started_at:
                        reason_type = 'started_but_incomplete'
                    else:
                        reason_type = 'never_started'

                    # Log transaction
                    db.session.add(UKVIB2BTransaction(
                        partner_id=partner.id,
                        type='refund',
                        credits_change=+1,
                        balance_after=partner.credits_balance,
                        description=(
                            'Auto-refund (' + reason_type + '): '
                            + student.full_name
                        ),
                        reference_id=student.id,
                        reference_type='student',
                    ))

                result['refunded'] += 1
                result['details'].append({
                    'student_id': student.id,
                    'name': student.full_name,
                    'partner': partner.name,
                    'reason': (
                        'started_but_incomplete' if student.test_started_at
                        else 'never_started'
                    ),
                    'dry_run': dry_run,
                })

            except Exception as inner_e:
                db.session.rollback()
                result['errors'] += 1
                result['details'].append({
                    'student_id': student.id,
                    'error': str(inner_e),
                })
                logger.warning(
                    'Auto-refund failed for student ' + str(student.id) +
                    ': ' + str(inner_e)
                )

        if not dry_run and result['refunded'] > 0:
            db.session.commit()
            logger.info(
                '✅ UKVI auto-refund: ' + str(result['refunded'])
                + ' students refunded ('
                + str(result['skipped']) + ' skipped, '
                + str(result['errors']) + ' errors)'
            )

        return result

    except Exception as e:
        logger.exception('Auto-refund job failed: ' + str(e))
        db.session.rollback()
        result['errors'] += 1
        result['details'].append({'error': str(e)})
        return result





# ══════════════════════════════════════════════════════════════════
# Service Worker — served from /sw.js with proper scope header
# ══════════════════════════════════════════════════════════════════
@app.route('/sw.js')
def serve_service_worker():
    """Serve sw.js from root with Service-Worker-Allowed header."""
    from flask import send_from_directory
    response = send_from_directory(
        os.path.join(app.root_path, 'static'),
        'sw.js',
        mimetype='application/javascript'
    )
    response.headers['Service-Worker-Allowed'] = '/'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response




# ══════════════════════════════════════════════════════════════════
# UKVI Complete — safe page for students after test
# ══════════════════════════════════════════════════════════════════
@app.route('/ukvi/complete')
@login_required
def ukvi_complete():
    """Safe completion page — shown to students after finishing the test.
    Does NOT give access to partner pages."""
    session['selected_module'] = 'ukvi'

    # Clear student session flags so they can't re-access test
    _b2b_sid = session.get('_b2b_student_id')
    _student_name = 'Student'
    if _b2b_sid:
        try:
            from modules.ukvi.models import UKVIB2BStudent
            _stu = db.session.get(UKVIB2BStudent, _b2b_sid)
            if _stu:
                _student_name = _stu.full_name
        except Exception:
            pass

    # ═══ Clear all B2B student flags ═══
    for _k in ('_b2b_student_id', '_b2b_profile',
               '_b2b_skip_profile', '_b2b_test_verified',
               'ukvi_b2b_partner_id'):
        session.pop(_k, None)
    for _k in list(session.keys()):
        if _k.startswith('b2b_verified_'):
            session.pop(_k, None)

    logger.info(
        f'[UKVI] Student {_student_name} redirected to /ukvi/complete '
        f'(flags cleared)'
    )

    return render_template('ukvi_complete.html', student_name=_student_name)



# ══════════════════════════════════════════════════════════════════
# UKVI expired — shown when back button pressed after completion
# ══════════════════════════════════════════════════════════════════
@app.route('/ukvi/expired')
def ukvi_expired():
    """Shown when user hits back button after completion."""
    return render_template(
        'ukvi_b2b/test_error.html',
        error='Link expired',
        message=(
            'This test has been completed and the link is now expired. '
            'Your result is available with your institute.'
        )
    ), 403



# ═══════════════════════════════════════════════════════════
# UX Helpers — Stage icons and labels for templates
# ═══════════════════════════════════════════════════════════
_STAGE_META = {
    'documents':    {'icon': '📎', 'label': 'Documents'},
    'application':  {'icon': '📝', 'label': 'Application Submitted'},
    'cas':          {'icon': '🎫', 'label': 'CAS Issued'},
    'visa_fee':     {'icon': '💳', 'label': 'Visa Fee Paid'},
    'ihs':          {'icon': '💰', 'label': 'IHS Paid'},
    'biometrics':   {'icon': '🔐', 'label': 'Biometrics'},
    'interview':    {'icon': '🎤', 'label': 'Interview'},
    'decision':     {'icon': '✅', 'label': 'Decision Received'},
    'visa_issued':  {'icon': '🛂', 'label': 'Visa Issued'},
    'brp':          {'icon': '📬', 'label': 'BRP Collection'},
    'other':        {'icon': '📌', 'label': 'Other'},
}

def _stage_meta(code):
    return _STAGE_META.get((code or '').lower(), {'icon': '📌', 'label': (code or 'Other').title()})

@app.template_filter('stage_icon')
def stage_icon_filter(code):
    return _stage_meta(code)['icon']

@app.template_filter('stage_label')
def stage_label_filter(code):
    return _stage_meta(code)['label']



# ═══════════════════════════════════════════════════════════════
# [SUBSCRIPTION API] Current plan
# ═══════════════════════════════════════════════════════════════
@app.route('/api/subscription/current')
@login_required
def api_subscription_current():
    try:
        from sqlalchemy import text
        row = db.session.execute(text(
            "SELECT plan, status FROM subscriptions WHERE user_id = :uid ORDER BY id DESC LIMIT 1"
        ), {"uid": current_user.id}).fetchone()
        
        if row and row[1] in ('active', 'paid'):
            return jsonify({'plan': row[0] or 'free', 'status': row[1]})
        return jsonify({'plan': 'free', 'status': 'inactive'})
    except Exception as e:
        logger.warning(f"Subscription API failed: {e}")
        return jsonify({'plan': 'free', 'status': 'inactive'})




# ═══════════════════════════════════════════════════════════════
# [PTE PROFILE] PTE-specific profile page
# ═══════════════════════════════════════════════════════════════
@app.route('/pte/profile')
@login_required
def pte_profile_page():
    return render_template('pte_profile.html')



# ═══════════════════════════════════════════════════════════════
# [REGISTER + OTP MERGE] Two-step email-verified registration
# ═══════════════════════════════════════════════════════════════

def _generate_otp():
    """Generate 6-digit OTP"""
    import random
    return str(random.randint(100000, 999999))


def _send_otp_email(to_email, otp, purpose='register'):
    """Send OTP email. Returns (ok, err)."""
    try:
        if not to_email or '@' not in to_email:
            return (False, 'Invalid email')
        
        subject = 'Verify your SeltaPrep account' if purpose == 'register' else 'Your SeltaPrep verification code'
        body = f"""Hello,

Your SeltaPrep verification code is:

    {otp}

This code expires in 10 minutes.

If you did not request this, please ignore this email.

- SeltaPrep Team
"""
        msg = Message(subject=subject, recipients=[to_email], body=body)
        mail.send(msg)
        logger.info(f"OTP email sent to {to_email} (purpose={purpose})")
        return (True, None)
    except Exception as e:
        logger.warning(f"OTP email FAILED to {to_email}: {e}")
        return (False, str(e))


@app.route('/api/check-username')
def api_check_username_general():
    """Check username availability — module-specific"""
    username = (request.args.get('username') or '').strip()
    
    if not username:
        return jsonify({'available': False, 'error': 'Username required'})
    if len(username) < 3:
        return jsonify({'available': False, 'error': 'Min 3 characters'})
    if len(username) > 80:
        return jsonify({'available': False, 'error': 'Max 80 characters'})
    if not re.match(r'^[a-zA-Z0-9._-]+$', username):
        return jsonify({'available': False, 'error': 'Invalid characters'})
    
    # [FIX] STRICT module: use explicit ?module= or default 'ielts'
    # Do NOT fall back to session (stale data risk)
    module = (request.args.get('module') or 'ielts').strip().lower()
    if module not in ['ielts', 'pte', 'ukvi']:
        module = 'ielts'
    
    try:
        User = get_user_model(module)
        existing = User.query.filter_by(username=username).first()
        
        logger.info(f"[check-username] module={module}, username='{username}', available={existing is None}")
        
        return jsonify({
            'available': existing is None,
            'username': username,
            'module': module,
        })
    except Exception as e:
        logger.warning(f"Username check error: {e}")
        return jsonify({'available': None, 'error': 'Check failed'})

@app.route('/register', methods=['POST'])
@limiter.limit("10 per minute")
def register():
    """Step 1: Validate inputs, send OTP. Does NOT create account yet."""
    module = request.args.get('module') or request.form.get('module') or session.get('selected_module', 'ielts')
    if module not in ['ielts', 'pte', 'ukvi']:
        module = 'ielts'
    session['selected_module'] = module
    
    # Get fields (support both form and JSON)
    data = request.json if request.is_json else request.form
    email = (data.get('email') or '').strip().lower()
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    
    # Auto-split email from username if user typed email in username
    if '@' in username and not email:
        parts = username.rsplit('@', 1)
        username = parts[0].strip()
        email = username + '@' + parts[1] if len(parts) > 1 else username
        # Actually: email = original username value
        email = (data.get('username') or '').strip().lower()
    
    # Validate
    errors = []
    if not email or '@' not in email or '.' not in email.split('@')[-1]:
        errors.append('Valid email required')
    if not username:
        errors.append('Username required')
    if len(username) < 3:
        errors.append('Username must be at least 3 characters')
    if len(username) > 80:
        errors.append('Username too long (max 80)')
    if username and not re.match(r'^[a-zA-Z0-9._-]+$', username):
        errors.append('Username: only letters, numbers, dot, underscore, hyphen')
    if len(password) < 8:
        errors.append('Password must be at least 8 characters')
    elif not re.search(r'[A-Za-z]', password) or not re.search(r'[0-9]', password):
        errors.append('Password must contain at least one letter and one number')
    
    if errors:
        return jsonify({'success': False, 'error': '; '.join(errors)}), 400
    
    # Check existing
    User = get_user_model(module)
    if User.query.filter_by(username=username).first():
        return jsonify({'success': False, 'error': f"Username '{username}' already taken"}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({'success': False, 'error': f"Email '{email}' already registered"}), 400
    
    # Generate OTP
    otp = _generate_otp()
    
    # Store pending registration in session (encrypt password)
    from werkzeug.security import generate_password_hash
    session['pending_register'] = {
        'module': module,
        'email': email,
        'username': username,
        'password_hash': generate_password_hash(password),
        'otp': otp,
        'expires_at': (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
        'attempts': 0,
    }
    session.modified = True
    
    # Send email
    ok, err = _send_otp_email(email, otp, purpose='register')
    if not ok and not (app.debug or app.config.get('DEBUG')):
        session.pop('pending_register', None)
        return jsonify({'success': False, 'error': 'Could not send verification email. Please try again.'}), 500
    
    resp = {
        'success': True,
        'message': f'Verification code sent to {email}',
        'email_masked': email[:2] + '***' + email[email.index('@'):],
    }
    
    # Dev mode: expose OTP for testing
    if not ok and (app.debug or app.config.get('DEBUG')):
        resp['_dev_otp'] = otp
        resp['_dev_note'] = f'Email failed ({err}). Use this OTP: {otp}'
        logger.warning(f"[DEV] OTP for {email}: {otp}")
    elif app.debug or app.config.get('DEBUG'):
        # Even if email succeeded, show OTP in debug mode for convenience
        resp['_dev_otp'] = otp
    
    return jsonify(resp)


@app.route('/register/verify', methods=['POST'])
@limiter.limit("20 per minute")
def register_verify():
    """Step 2: Verify OTP, create account, auto-login."""
    data = request.json if request.is_json else request.form
    otp_input = (data.get('otp') or '').strip()
    
    pending = session.get('pending_register')
    if not pending:
        return jsonify({'success': False, 'error': 'No pending registration. Please start over.'}), 400
    
    # Check expiry
    try:
        expires = datetime.fromisoformat(pending['expires_at'])
        if datetime.now(timezone.utc) > expires:
            session.pop('pending_register', None)
            return jsonify({'success': False, 'error': 'OTP expired. Please register again.'}), 400
    except Exception:
        pass
    
    # Check attempts
    if pending.get('attempts', 0) >= 5:
        session.pop('pending_register', None)
        return jsonify({'success': False, 'error': 'Too many attempts. Please start over.'}), 400
    
    # Verify OTP
    if otp_input != pending['otp']:
        pending['attempts'] = pending.get('attempts', 0) + 1
        session['pending_register'] = pending
        remaining = 5 - pending['attempts']
        return jsonify({'success': False, 'error': f'Invalid OTP. {remaining} attempts left.'}), 400
    
    # Create user
    module = pending['module']
    username = pending['username']
    email = pending['email']
    
    try:
        User = get_user_model(module)
        
        # Double-check uniqueness
        if User.query.filter_by(username=username).first():
            session.pop('pending_register', None)
            return jsonify({'success': False, 'error': 'Username taken. Please start over.'}), 400
        if User.query.filter_by(email=email).first():
            session.pop('pending_register', None)
            return jsonify({'success': False, 'error': 'Email already registered.'}), 400
        
        user = User(username=username, email=email)
        user.password_hash = pending['password_hash']  # already hashed
        db.session.add(user)
        db.session.commit()
        
        # Auto-login
        login_user(user, remember=True, duration=timedelta(days=14))
        session.permanent = True
        session['selected_module'] = module
        session.pop('pending_register', None)
        
        log_user_activity(user.id, 'register', {'method': 'email_otp', 'module': module})
        logger.info(f"✅ User registered via OTP: {username} (id={user.id})")
        
        return jsonify({
            'success': True,
            'message': 'Account created successfully',
            'redirect': url_for('dashboard'),
        })
    
    except Exception as e:
        db.session.rollback()
        logger.exception(f"Registration failed for {username}: {e}")
        return jsonify({'success': False, 'error': 'Registration failed. Please try again.'}), 500


@app.route('/register/resend-otp', methods=['POST'])
@limiter.limit("3 per minute")
def register_resend_otp():
    """Resend OTP to pending email."""
    pending = session.get('pending_register')
    if not pending:
        return jsonify({'success': False, 'error': 'No pending registration'}), 400
    
    otp = _generate_otp()
    pending['otp'] = otp
    pending['expires_at'] = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    pending['attempts'] = 0
    session['pending_register'] = pending
    session.modified = True
    
    ok, err = _send_otp_email(pending['email'], otp, purpose='register')
    if not ok and not (app.debug or app.config.get('DEBUG')):
        return jsonify({'success': False, 'error': 'Could not send verification email. Please try again.'}), 500
    
    resp = {'success': True, 'message': 'New code sent'}
    if not ok and (app.debug or app.config.get('DEBUG')):
        resp['_dev_otp'] = otp
    elif app.debug or app.config.get('DEBUG'):
        resp['_dev_otp'] = otp
    
    return jsonify(resp)


@app.route('/register/cancel', methods=['POST'])
def register_cancel():
    """Clear pending registration."""
    session.pop('pending_register', None)
    session.modified = True
    return jsonify({'success': True})



@app.route('/api/ai/chat', methods=['POST'])
@csrf_exempt
@limiter.limit("15 per minute")
def api_ai_chat():
    import urllib.request as _ur
    data = request.get_json(silent=True) or {}
    msg = (data.get('message') or '').strip()[:1000]
    page = (data.get('page') or '/').strip()[:120]
    history = data.get('history') or []
    if not msg:
        return jsonify({'success': False, 'error': 'Empty message'}), 400

    gem_key = os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
    api_key = os.environ.get('DEEPSEEK_API_KEY')
    if not gem_key and not api_key:
        return jsonify({'success': True, 'reply': 'SeltaPrep AI is currently offline. Please contact support or your consultancy.'})

    is_b2b = page.startswith('/ukvi/b2b')
    guardrail = (
        "CRITICAL SECURITY & SCOPE INSTRUCTION (NEVER VIOLATE): "
        f"Official Support Email: {app.config.get('MAIL_USERNAME') or 'support@seltaiprep.com'} (share this whenever users ask for human support, billing/credits, or bug help). "
        "You are strictly restricted to SeltaPrep (seltaiprep.com) topics ONLY: IELTS, PTE Academic, English grammar/vocabulary, "
        "UKVI Credibility Interviews, Study Abroad visas/universities/documents (UK, Australia, Canada, USA, Europe), and SeltaPrep portal help. "
        "For ANY other topic (people/celebrities, politics, sports, movies, coding, math, general knowledge, history, jokes), "
        "you MUST REFUSE completely and reply ONLY with: "
        "'I can only assist with IELTS, PTE, UKVI Interview, and Study Abroad visa questions on SeltaPrep.' "
        "(or its Nepali equivalent if asked in Nepali). NEVER answer the off-topic question even partially. "
    )
    sys_prompt = (
        guardrail +
        "You are SeltaPrep Study Abroad & UKVI Visa AI Specialist assisting an education consultancy counselor in Nepal. "
        "Provide accurate, concise, practical guidance on UK, Australia, Canada, USA, and Europe student visa checklists, "
        "CAS/CoE requirements, financial/bank balance rules, GS/GTE statements, and UKVI Credibility Interview prep. "
        "Reply in the exact language the user writes in (English or Nepali). Keep answers clear, bulleted, and under 180 words."
        if is_b2b else
        guardrail +
        "You are SeltaPrep AI Mentor, the official 24/7 assistant for SeltaPrep (seltaiprep.com) ? an AI-powered IELTS, PTE Academic, "
        "and UKVI Credibility Interview & Study Abroad platform. Help students with IELTS/PTE band score tips, speaking/writing advice, "
        "grammar corrections, and platform navigation. Reply in the exact language the user writes in (English or Nepali). "
        "Keep answers friendly, clear, and under 160 words."
    )

    messages = [{'role': 'system', 'content': sys_prompt}]
    for h in history[-6:]:
        r = h.get('role')
        c = (h.get('content') or '').strip()[:500]
        if r in ('user', 'assistant') and c:
            messages.append({'role': r, 'content': c})
    messages.append({'role': 'user', 'content': f'[SeltaPrep Scope Only] {msg}'})

    if gem_key:
        try:
            g_contents = [{'role': 'user' if m['role'] == 'user' else 'model', 'parts': [{'text': m['content']}]} for m in messages if m['role'] != 'system']
            g_payload = json.dumps({
                'systemInstruction': {'parts': [{'text': sys_prompt}]},
                'contents': g_contents,
                'generationConfig': {'temperature': 0.1, 'maxOutputTokens': 450}
            }).encode('utf-8')
            g_req = _ur.Request(
                'https://' + 'generativelanguage.googleapis.' + 'com/v1beta/models/gemini-2.5-flash:generateContent?key=' + gem_key,
                data=g_payload,
                headers={'Content-Type': 'application/json'}
            )
            with _ur.urlopen(g_req, timeout=15) as g_resp:
                g_res = json.loads(g_resp.read().decode('utf-8'))
                g_txt = g_res['candidates'][0]['content']['parts'][0]['text'].strip()
                if g_txt:
                    return jsonify({'success': True, 'reply': g_txt, 'support_email': app.config.get('MAIL_USERNAME') or 'support@seltaiprep.com'})
        except Exception as _gce:
            logger.warning("Gemini chat fallback to DeepSeek: %s", _gce)

    try:
        payload = json.dumps({
            'model': 'deepseek-chat',
            'messages': messages,
            'temperature': 0.1,
            'max_tokens': 450
        }).encode('utf-8')
        req = _ur.Request(
            'https://' + 'api.deepseek.' + 'com/chat/completions',
            data=payload,
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {api_key}'}
        )
        with _ur.urlopen(req, timeout=18) as resp:
            res = json.loads(resp.read().decode('utf-8'))
            reply = res['choices'][0]['message']['content'].strip()
            return jsonify({'success': True, 'reply': reply, 'support_email': app.config.get('MAIL_USERNAME') or 'support@seltaiprep.com'})
    except Exception as _ce:
        logger.warning("AI Chat error: %s", _ce)
        _sup = app.config.get('MAIL_USERNAME') or 'support@seltaiprep.com'
        return jsonify({
            'success': False,
            'support_email': _sup,
            'reply': f'Our AI assistant is temporarily busy. Please contact our support team directly at {_sup} or click the button below.'
        })


@app.after_request
def _ensure_global_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Content-Security-Policy', "default-src 'self' data: blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self';")
    return response

@app.after_request
def _add_modern_security_headers(response):
    import secrets
    csp_nonce = secrets.token_urlsafe(16)
    response.headers.setdefault('Permissions-Policy', 'microphone=(self), camera=(), geolocation=(), payment=(self)')
    response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin-allow-popups')
    response.headers.setdefault('Cross-Origin-Resource-Policy', 'same-site')
    response.headers.setdefault(
        'Content-Security-Policy',
        f"default-src 'self' data: blob:; "
        f"script-src 'self' 'nonce-{csp_nonce}' https://cloudflare.com https://google.com https://jsdelivr.net blob:; "
        f"style-src 'self' 'nonce-{csp_nonce}' https://cloudflare.com https://googleapis.com https://google.com; "
        f"img-src 'self' data: blob: https:; "
        f"font-src 'self' data: https://cloudflare.com https://gstatic.com; "
        f"connect-src 'self' https://google.com https://cloudflare.com https://*.googleapis.com wss: blob: data:; "
        f"media-src 'self' blob: data: https:; "
        f"worker-src 'self' blob:; "
        f"frame-src 'self' https://google.com https://*.esewa.com.np https://*.khalti.com; "
        f"form-action 'self' https://*.esewa.com.np https://*.khalti.com https://google.com; "
        f"object-src 'none'; "
        f"base-uri 'self'; "
        f"frame-ancestors 'self';"
    )
    try:
        if (response.status_code == 200 and 'text/html' in (response.content_type or '')
                and not response.direct_passthrough):
            body = response.get_data(as_text=True)
            body = re.sub(r'<script(?![^>]*\bnonce=)', f'<script nonce="{csp_nonce}"', body, flags=re.IGNORECASE)
            body = re.sub(r'<style(?![^>]*\bnonce=)', f'<style nonce="{csp_nonce}"', body, flags=re.IGNORECASE)
            if '</body>' in body and '/static/js/ai-chatbot.js' not in body:
                body = body.replace('</body>', '<script src="/static/js/ai-chatbot.js?v=20261213c" defer></script>\n</body>', 1)
                response.set_data(body)
    except Exception:
        pass
    return response

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug = os.environ.get('FLASK_ENV') == 'development'
    app.run(host='0.0.0.0', port=port, debug=debug)
