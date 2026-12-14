# -*- coding: utf-8 -*-
"""SmsMessenger - Kivy Android SMS client.

Keeps the legacy encrypted storage format for compatibility. Encryption fails
closed if the cryptography package is unavailable.
"""

import os
import json
import time
import re
import functools
import threading
import traceback
import hashlib
import base64
import secrets
import uuid
import urllib.parse
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.utils import platform
from kivy.graphics import Color, RoundedRectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.screenmanager import ScreenManager, Screen, SlideTransition
from kivy.uix.widget import Widget
from kivy.uix.popup import Popup

# --- Encryption Imports ---
try:
    from cryptography.fernet import Fernet
    ENCRYPTION_AVAILABLE = True
except ImportError:
    ENCRYPTION_AVAILABLE = False

# --- Android SMS Role Declaration ---
if platform == "android":
    try:
        from jnius import autoclass
        RoleManager = autoclass('android.app.role.RoleManager')
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
    except Exception as e:
        print("RoleManager import error:", e)

# -------------------- Fix Kivy ActionButton Bug --------------------
try:
    from kivy.uix.actionbar import ActionButton
    if not hasattr(ActionButton, 'inside_group'):
        ActionButton.inside_group = False
except Exception:
    pass

# -------------------- Persian text and font --------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(BASE_DIR, "Vazirmatn-Regular.ttf")
FONT = "Roboto"
try:
    if os.path.isfile(FONT_PATH):
        LabelBase.register(name="Vazirmatn", fn_regular=FONT_PATH)
        FONT = "Vazirmatn"
except Exception as exc:
    print("Font registration error:", exc)

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    def fa(value):
        value = str(value or "")
        try:
            return get_display(arabic_reshaper.reshape(value))
        except Exception:
            return value
except Exception:
    def fa(value):
        return str(value or "")

# -------------------- Theme --------------------
BG = (0.957, 0.969, 0.984, 1)
SURFACE = (1, 1, 1, 1)
INK = (0.10, 0.15, 0.23, 1)
MUTED = (0.43, 0.49, 0.58, 1)
PRIMARY = (0.22, 0.35, 0.91, 1)
PRIMARY_DARK = (0.15, 0.25, 0.73, 1)
PALE_BLUE = (0.91, 0.93, 1, 1)
GREEN = (0.08, 0.58, 0.40, 1)
RED = (0.78, 0.22, 0.25, 1)
BORDER = (0.89, 0.91, 0.94, 1)

DEFAULT_KEYWORDS = [
    "تبلیغ", "تخفیف", "فروش", "حراج", "کد تخفیف", "لغو ۱۱", "لغو11",
    "هدیه", "جشنواره", "برنده", "قرعه‌کشی", "شارژ رایگان",
    "اینترنت رایگان", "وام", "سود", "سرمایه‌گذاری", "ثبت‌نام", "فرصت شغلی"
]

# -------------------- Threat Detector (URL Analyzer) --------------------
class ThreatDetector:
    def __init__(self):
        self.suspicious_tlds = ['.xyz', '.top', '.club', '.ru', '.cn', '.tk', '.ml', '.ga', '.cf']
        self.phishing_keywords = ['bank', 'verify', 'login', 'password', 'account', 'update', 'security', 'alert', 'pay', 'wallet']

    def check_url(self, text):
        urls = re.findall(r'(https?://[^\s]+)', text)
        alerts = []
        for url in urls:
            try:
                parsed = urllib.parse.urlparse(url)
                domain = parsed.netloc.lower()
                if any(domain.endswith(tld) for tld in self.suspicious_tlds):
                    alerts.append(f"لینک مشکوک (دامنه پرخطر): {domain}")
                if re.match(r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$', domain):
                    alerts.append(f"لینک مشکوک (IP مستقیم): {domain}")
                if any(k in url.lower() for k in self.phishing_keywords):
                    alerts.append(f"لینک مشکوک (کلمات فیشینگ): {url}")
            except Exception:
                pass
        return alerts

THREAT = ThreatDetector()

# -------------------- Storage --------------------
def app_data_dir():
    if platform == "android":
        try:
            from android.storage import app_storage_path
            return app_storage_path()
        except Exception:
            pass
    return BASE_DIR

DATA_DIR = app_data_dir()
DATA_FILE = os.path.join(DATA_DIR, "sms_data_secure.enc")

SPAM_KEYWORDS = list(DEFAULT_KEYWORDS)
MESSAGES = []
CONTACTS = []
BLOCKED_NUMBERS = set()
DELETED_SPAM_IDS = set()

_DATA_LOCK = threading.RLock()

# -------------------- Security Manager --------------------
class SecurityManager:
    def __init__(self):
        self.password_hash = None
        self.salt = None
        self.failed_attempts = 0
        self.lockout_until = 0
        self.security_log = []
        self.key = None
        self.fernet = None

    def _generate_key(self):
        if not ENCRYPTION_AVAILABLE: return None
        try:
            base_key = hashlib.sha256(b"ir.mostafa.smsmessenger_secure_key_v1").digest()
            self.key = base64.urlsafe_b64encode(base_key)
            self.fernet = Fernet(self.key)
            return True
        except Exception as e:
            print("Encryption key error:", e)
            return False

    def initialize(self, stored_hash, stored_salt):
        self._generate_key()
        if stored_hash and stored_salt:
            self.password_hash = stored_hash
            self.salt = stored_salt
        else:
            self.password_hash = None
            self.salt = None

    def set_password(self, password):
        self.salt = secrets.token_hex(16)
        self.password_hash = self._hash_password(password, self.salt)
        self.failed_attempts = 0
        self.lockout_until = 0
        self.log_event("PASSWORD_CHANGED", "رمز عبور جدید تنظیم شد.")
        return True

    def _hash_password(self, password, salt, iterations=300000):
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"),
            int(iterations), dklen=32
        ).hex()
        return f"pbkdf2_sha256${int(iterations)}${digest}"

    def _verify_hash(self, password):
        stored = str(self.password_hash or "")
        try:
            if stored.startswith("pbkdf2_sha256$"):
                _, rounds, expected = stored.split("$", 2)
                actual = self._hash_password(password, self.salt, int(rounds)).split("$", 2)[2]
                legacy = False
            else:
                expected = stored
                actual = hashlib.pbkdf2_hmac(
                    "sha256", password.encode("utf-8"),
                    self.salt.encode("utf-8"), 100000, dklen=32
                ).hex()
                legacy = True
            return secrets.compare_digest(actual, expected), legacy
        except Exception:
            return False, False

    def verify_password(self, password):
        now = time.time()
        if now < self.lockout_until:
            remaining = int(self.lockout_until - now)
            return False, f"لطفاً {remaining} ثانیه دیگر تلاش کنید."

        if not self.password_hash or not self.salt:
            return False, "رمز عبور تنظیم نشده است."

        valid, legacy_hash = self._verify_hash(password)
        if valid:
            self.failed_attempts = 0
            if legacy_hash:
                self.password_hash = self._hash_password(password, self.salt)
                if not save_data():
                    self.log_event("HASH_UPGRADE_FAILED", "ارتقای هش رمز ذخیره نشد.")
            self.log_event("LOGIN_SUCCESS", "ورود موفق.")
            return True, "خوش آمدید."
        else:
            self.failed_attempts += 1
            self.log_event("LOGIN_FAILED", f"تلاش ناموفق ({self.failed_attempts}).")
            if self.failed_attempts >= 5:
                self.lockout_until = now + 60
                self.failed_attempts = 0
                self.log_event("LOCKOUT", "قفل موقت به دلیل تلاش‌های مکرر.")
                return False, "تلاش‌های زیاد! ۱ دقیقه صبر کنید."
            return False, f"رمز اشتباه است. ({5 - self.failed_attempts} تلاش باقی مانده)"

    def log_event(self, event_type, detail):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.security_log.append({"time": timestamp, "type": event_type, "detail": detail})
        if len(self.security_log) > 50: self.security_log.pop(0)

    def encrypt_data(self, data_dict):
        if not self.fernet: return None
        json_str = json.dumps(data_dict, ensure_ascii=False)
        return self.fernet.encrypt(json_str.encode('utf-8'))

    def decrypt_data(self, encrypted_bytes):
        if not self.fernet: return None
        try:
            decrypted = self.fernet.decrypt(encrypted_bytes)
            return json.loads(decrypted.decode('utf-8'))
        except Exception:
            return None

SECURITY = SecurityManager()

# -------------------- Storage load/save --------------------
def load_data():
    global SPAM_KEYWORDS, MESSAGES, BLOCKED_NUMBERS, DELETED_SPAM_IDS
    try:
        # The previous release decrypted before initializing Fernet. Initialize
        # the legacy cipher first so existing sms_data_secure.enc files survive.
        SECURITY.initialize(None, None)
        if not os.path.isfile(DATA_FILE):
            SECURITY.initialize(None, None)
            return

        with open(DATA_FILE, "rb") as file:
            encrypted_bytes = file.read()

        data = SECURITY.decrypt_data(encrypted_bytes)
        if not isinstance(data, dict):
            print("Decryption failed or encrypted file is not valid.")
            return

        stored_hash = data.get("password_hash")
        stored_salt = data.get("salt")
        SECURITY.initialize(stored_hash, stored_salt)

        keywords = data.get("keywords", list(DEFAULT_KEYWORDS))
        messages = data.get("messages", [])
        blocked = data.get("blocked_numbers", [])
        deleted = data.get("deleted_spam_ids", [])

        if not isinstance(keywords, list): keywords = list(DEFAULT_KEYWORDS)
        if not isinstance(messages, list): messages = []
        if not isinstance(blocked, list): blocked = []
        if not isinstance(deleted, list): deleted = []

        blocked_set = set(canonical_phone(n) for n in blocked if canonical_phone(n))
        deleted_set = set(d for d in deleted if isinstance(d, str) and d)

        for msg in messages:
            if isinstance(msg, dict):
                msg.pop("_id", None)

        with _DATA_LOCK:
            SPAM_KEYWORDS = keywords
            MESSAGES = messages
            BLOCKED_NUMBERS = blocked_set
            DELETED_SPAM_IDS = deleted_set

    except Exception as exc:
        print("Load error:", exc)


def save_data():
    temp = DATA_FILE + ".tmp"
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with _DATA_LOCK:
            clean_messages = [{k: v for k, v in msg.items() if k != "_id"} for msg in MESSAGES if isinstance(msg, dict)]
            payload = {
                "keywords": list(SPAM_KEYWORDS),
                "messages": clean_messages,
                "password_hash": SECURITY.password_hash,
                "salt": SECURITY.salt,
                "blocked_numbers": sorted(BLOCKED_NUMBERS),
                "deleted_spam_ids": sorted(DELETED_SPAM_IDS),
            }
            
            if not ENCRYPTION_AVAILABLE or not SECURITY.fernet:
                SECURITY.log_event("SAVE_BLOCKED", "رمزنگاری در دسترس نیست؛ ذخیره ناامن مسدود شد.")
                return False
            encrypted_data = SECURITY.encrypt_data(payload)
            if not encrypted_data:
                return False
            with open(temp, "wb") as file:
                file.write(encrypted_data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, DATA_FILE)
        return True
    except Exception as exc:
        print("Save error:", exc)
        return False

# -------------------- Utils --------------------
@functools.lru_cache(maxsize=16384)
def _normalize_number_cached(number):
    return re.sub(r"[^0-9+]", "", str(number or ""))

def _normalize_number(number):
    if number is None: return ""
    try: return _normalize_number_cached(number)
    except TypeError: return re.sub(r"[^0-9+]", "", str(number or ""))

def canonical_phone(number):
    n = _normalize_number(number)
    if not n: return ""
    if n.startswith("+"): n = n[1:]
    if n.startswith("00"): n = n[2:]
    if n.startswith("98") and len(n) >= 11: n = "0" + n[2:]
    elif n.startswith("98") and len(n) == 10: n = "0" + n[2:]
    if n.startswith("9") and len(n) == 10: n = "0" + n
    return n

def _message_id_raw(number, timestamp, body):
    raw = f"{number}|{int(timestamp)}|{body}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def message_id(item):
    cached = item.get("_id")
    if cached: return cached
    number = canonical_phone(item.get("sender") or item.get("address", ""))
    body = str(item.get("body", ""))
    timestamp = int(item.get("time", 0))
    mid = _message_id_raw(number, timestamp, body)
    if item.get("uid"):
        mid = hashlib.sha256((mid + "|" + str(item["uid"])).encode("utf-8")).hexdigest()
    try: item["_id"] = mid
    except Exception: pass
    return mid

def is_number_blocked(number):
    number = canonical_phone(number)
    if not number: return False
    return number in BLOCKED_NUMBERS

def format_time(timestamp):
    try:
        value = float(timestamp)
        if value > 10**11: value = value / 1000.0
        return datetime.fromtimestamp(value).strftime("%H:%M")
    except Exception: return ""

def normalize_spam_text(value):
    return (str(value or "").lower().replace("ي", "ی").replace("ك", "ک")
            .replace("ۀ", "ه").replace("ة", "ه")
            .replace("\u200c", " ").replace("\u200f", "").replace("\u200e", ""))

def is_spam_body(body, keywords_lower=None):
    body_lower = normalize_spam_text(body)
    if not body_lower:
        return False
    terms = SPAM_KEYWORDS if keywords_lower is None else keywords_lower
    terms = [normalize_spam_text(word) for word in terms if word]
    return any(word and word in body_lower for word in terms)

# -------------------- Android bridge --------------------
ANDROID_READY = False
BroadcastReceiver = None
SmsMessage = None
PythonActivity = None
mActivity = None
android_import_error = ""

if platform == "android":
    try:
        from android.permissions import request_permissions, Permission
        from android.broadcast import BroadcastReceiver as _BroadcastReceiver
        from jnius import autoclass
        BroadcastReceiver = _BroadcastReceiver
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        mActivity = PythonActivity.mActivity
        SmsMessage = autoclass("android.telephony.SmsMessage")
        ANDROID_READY = True
    except Exception as exc:
        android_import_error = str(exc)

# -------------------- Reusable UI widgets --------------------
class RoundedPanel(BoxLayout):
    def __init__(self, bg=SURFACE, radius=dp(18), **kwargs):
        super().__init__(**kwargs)
        self._bg = bg
        with self.canvas.before:
            self._color = Color(*bg)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[radius])
        self.bind(pos=self._sync_bg, size=self._sync_bg)

    def _sync_bg(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size

class MessageBubble(RoundedPanel):
    def __init__(self, on_long_press=None, **kwargs):
        super().__init__(**kwargs)
        self.on_long_press = on_long_press
        self._hold_event = None
        self._hold_triggered = False
        self._touch_uid = None
        self._touch_start_pos = None

    def _cancel_hold(self):
        if self._hold_event:
            self._hold_event.cancel()
            self._hold_event = None

    def _fire_long_press(self, *_):
        self._hold_event = None
        self._hold_triggered = True
        if self.on_long_press: self.on_long_press()

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self._cancel_hold()
            self._hold_triggered = False
            self._touch_uid = touch.uid
            self._touch_start_pos = touch.pos
            self._hold_event = Clock.schedule_once(self._fire_long_press, 0.65)
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if self._touch_uid == touch.uid and self._touch_start_pos:
            if abs(touch.x - self._touch_start_pos[0]) > dp(12) or abs(touch.y - self._touch_start_pos[1]) > dp(12):
                self._cancel_hold()
                self._touch_uid = None
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if self._touch_uid == touch.uid:
            self._cancel_hold()
            self._touch_uid = None
        return super().on_touch_up(touch)

class Txt(Label):
    def __init__(self, text="", size=sp(14), color=INK, bold=False, align="right", shorten=False, **kwargs):
        super().__init__(**kwargs)
        self.text = fa(text)
        self.font_name = FONT
        self.font_size = size
        self.color = color
        self.bold = bold
        self.halign = align
        self.valign = "middle"
        self.shorten = shorten
        self.bind(size=self._fit)

    def _fit(self, *_):
        self.text_size = (max(0, self.width - dp(2)), self.height)

class ModernActionButton(Label):
    def __init__(self, text, callback=None, primary=False, height=dp(46), **kwargs):
        super().__init__(**kwargs)
        self.register_event_type("on_release")
        self._pressed = False
        self.text = fa(text)
        self.font_name = FONT
        self.font_size = sp(14)
        self.bold = True
        self.halign = "center"
        self.valign = "middle"
        self.size_hint_y = None
        self.height = height
        self.normal_color = PRIMARY if primary else PALE_BLUE
        self.down_color = PRIMARY_DARK if primary else BORDER
        self.color = SURFACE if primary else PRIMARY_DARK
        with self.canvas.before:
            self.bg_color = Color(*self.normal_color)
            self.bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(12)])
        self.bind(pos=self.update_background, size=self.update_background)
        if callback: self.bind(on_release=callback)

    def update_background(self, *_):
        self.bg_rect.pos = self.pos
        self.bg_rect.size = self.size

    def on_release(self, *args): pass

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self._pressed = True
            self.bg_color.rgba = self.down_color
            return True
        return super().on_touch_down(touch)

    def on_touch_up(self, touch):
        if self._pressed:
            self._pressed = False
            self.bg_color.rgba = self.normal_color
            if self.collide_point(*touch.pos): self.dispatch("on_release")
            return True
        return super().on_touch_up(touch)

class Field(TextInput):
    def __init__(self, hint="", multiline=False, height=dp(48), rtl=True, **kwargs):
        super().__init__(**kwargs)
        self.hint_text = fa(hint)
        self.font_name = FONT
        self.font_size = sp(15)
        self.foreground_color = INK
        self.cursor_color = PRIMARY
        self.hint_text_color = MUTED
        self.background_normal = ""
        self.background_active = ""
        self.background_color = (0.96, 0.97, 0.99, 1)
        self.padding = [dp(14), dp(12), dp(14), dp(12)]
        self.multiline = multiline
        self.size_hint_y = None
        self.height = height
        
        # رفع مشکل چپکی نوشتن
        if rtl:
            self.halign = "right"
            self.base_direction = "rtl"
        else:
            self.halign = "left"
            self.base_direction = "ltr"
        self.write_tab = False

class EmptyState(BoxLayout):
    def __init__(self, title, detail="", **kwargs):
        super().__init__(orientation="vertical", padding=dp(24), spacing=dp(8), **kwargs)
        self.add_widget(Widget(size_hint_y=0.35))
        self.add_widget(Txt("✉", size=sp(42), color=PRIMARY, align="center", shorten=False, size_hint_y=None, height=dp(60)))
        self.add_widget(Txt(title, size=sp(17), bold=True, align="center", shorten=False, size_hint_y=None, height=dp(34)))
        if detail:
            self.add_widget(Txt(detail, size=sp(12), color=MUTED, align="center", shorten=False, size_hint_y=None, height=dp(48)))
        self.add_widget(Widget(size_hint_y=0.65))

def get_time_group(timestamp):
    try:
        value = float(timestamp)
        if value > 10**11: value = value / 1000.0
        msg_time = datetime.fromtimestamp(value).date()
        today = datetime.now().date()
        diff = (today - msg_time).days

        if diff == 0: return "امروز"
        if diff == 1: return "دیروز"
        if diff < 7: return "این هفته"
        if diff < 30: return "این ماه"
        return "قدیمی‌تر"
    except Exception:
        return "نامشخص"

# -------------------- Screens --------------------
class HomeScreen(Screen): pass
class ChatScreen(Screen): pass
class ContactsScreen(Screen): pass
class SettingsScreen(Screen): pass
class SpamScreen(Screen): pass
class SecurityScreen(Screen): pass
class LoginScreen(Screen): pass
class SuspiciousScreen(Screen): pass

class SmsApp(App):
    def build(self):
        self.title = "پیام‌رسان امن"
        Window.clearcolor = BG
        try: Window.softinput_mode = "below_target"
        except Exception: pass

        load_data()

        self.receiver = None
        self.receiver_started = False
        self.settings_unlocked = False
        self.current_number = ""
        self.current_name = ""
        self.permission_ready = False
        self.sms_timestamps = [] # For flood detection
        
        self.screen_manager = ScreenManager(transition=SlideTransition(duration=0.16))
        
        self.login_screen = LoginScreen(name="login")
        self.home = HomeScreen(name="home")
        self.chat = ChatScreen(name="chat")
        self.contacts_screen = ContactsScreen(name="contacts")
        self.settings_screen = SettingsScreen(name="settings")
        self.spam_screen = SpamScreen(name="spam")
        self.security_screen = SecurityScreen(name="security")
        self.suspicious_screen = SuspiciousScreen(name="suspicious")
        
        self.screen_manager.add_widget(self.login_screen)
        self.screen_manager.add_widget(self.home)
        self.screen_manager.add_widget(self.chat)
        self.screen_manager.add_widget(self.contacts_screen)
        self.screen_manager.add_widget(self.settings_screen)
        self.screen_manager.add_widget(self.spam_screen)
        self.screen_manager.add_widget(self.security_screen)
        self.screen_manager.add_widget(self.suspicious_screen)
        
        self.spam_selected_ids = set()
        self.spam_selection_mode = False
        self._select_mode = False
        self._selected_messages = []
        self._conv_search_event = None
        self._contact_search_event = None
        self._contact_name_cache = {}
        self._build_contact_name_cache()
        
        self.build_login()
        self.build_home()
        self.build_chat()
        self.build_contacts()
        self.build_settings()
        self.build_spam_screen()
        self.build_security_screen()
        self.build_suspicious_screen()
        
        Window.bind(on_request_close=self.on_request_close)
        Window.bind(on_keyboard=self.on_keyboard)
        
        if not SECURITY.password_hash:
            self.screen_manager.current = "login"
        else:
            self.screen_manager.current = "login"

        Clock.schedule_once(lambda dt: self.refresh_conversations(), 0.1)
        return self.screen_manager

    # --- Login Screen ---
    def build_login(self):
        root = BoxLayout(orientation="vertical", padding=dp(24), spacing=dp(14))
        root.add_widget(Widget(size_hint_y=0.2))
        root.add_widget(Txt("ورود امن", size=sp(28), bold=True, align="center", size_hint_y=None, height=dp(50)))
        
        self.login_status = Txt("", size=sp(12), color=RED, align="center", size_hint_y=None, height=dp(30))
        root.add_widget(self.login_status)
        
        self.login_password = Field("رمز عبور", height=dp(50))
        self.login_password.password = True
        root.add_widget(self.login_password)
        
        self.login_btn = ModernActionButton("ورود به برنامه", self.attempt_login, primary=True, height=dp(50))
        root.add_widget(self.login_btn)
        
        if not SECURITY.password_hash:
            self.login_btn.text = fa("تنظیم رمز عبور اولیه")
            self.login_status.text = fa("برای اولین بار، یک رمز عبور تعیین کنید.")
            self.login_status.color = MUTED
        
        root.add_widget(Widget(size_hint_y=0.5))
        self.login_screen.add_widget(root)

    def attempt_login(self, *_):
        if not SECURITY.password_hash:
            pwd = self.login_password.text.strip()
            if len(pwd) < 4:
                self.login_status.text = fa("رمز باید حداقل ۴ کاراکتر باشد.")
                return
            SECURITY.set_password(pwd)
            if not save_data():
                SECURITY.password_hash = None
                SECURITY.salt = None
                self.login_status.text = fa("ذخیره امن رمز ناموفق بود؛ کتابخانه رمزنگاری را بررسی کنید.")
                return
            self.login_status.text = fa("رمز تنظیم شد. اکنون وارد شوید.")
            self.login_password.text = ""
            self.login_btn.text = fa("ورود به برنامه")
            self.login_status.color = GREEN
            return

        success, message = SECURITY.verify_password(self.login_password.text.strip())
        if success:
            self.settings_unlocked = False
            self.login_password.text = ""
            self.screen_manager.current = "home"
            self.set_status("خوش آمدید.")
        else:
            self.login_status.text = fa(message)
            self.login_password.text = ""

    # --- Suspicious Screen ---
    def build_suspicious_screen(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(10)], spacing=dp(9))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("لینک‌ها و پیام‌های مشکوک", size=sp(20), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("settings"), height=dp(40), size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        
        self.suspicious_status = Txt("", size=sp(11), color=MUTED, size_hint_y=None, height=dp(26))
        root.add_widget(self.suspicious_status)
        
        scroll, self.suspicious_list = self.make_scroll_list()
        root.add_widget(scroll)
        self.suspicious_screen.add_widget(root)
        self.refresh_suspicious_view()

    def refresh_suspicious_view(self):
        if not hasattr(self, "suspicious_list"): return
        self.suspicious_list.clear_widgets()
        suspicious = []
        with _DATA_LOCK:
            for item in MESSAGES:
                body = str(item.get("body", ""))
                # تشخیص لینک مشکوک
                alerts = THREAT.check_url(body)
                if alerts or item.get("spam", False):
                    suspicious.append((item, alerts))
        
        if not suspicious:
            self.suspicious_status.text = "مورد مشکوکی یافت نشد."
            self.suspicious_list.add_widget(EmptyState("لیست مشکوک خالی است", "پیام‌ها و لینک‌های مشکوک در اینجا نمایش داده می‌شوند.", size_hint_y=None, height=dp(180)))
            return
            
        self.suspicious_status.text = f"{len(suspicious)} مورد مشکوک"
        for item, alerts in suspicious:
            row = RoundedPanel(orientation="vertical", size_hint_y=None, height=dp(100), padding=[dp(12), dp(8)], spacing=dp(4), bg=PALE_BLUE)
            row.add_widget(Txt("فرستنده: " + str(item.get("sender") or item.get("address", "")), size=sp(12), bold=True, color=PRIMARY))
            row.add_widget(Txt(str(item.get("body", ""))[:60] + "...", size=sp(11), color=INK))
            if alerts:
                row.add_widget(Txt("⚠️ " + alerts[0], size=sp(10), color=RED))
            else:
                row.add_widget(Txt("⚠️ کلمات تبلیغاتی", size=sp(10), color=RED))
            row.bind(on_touch_up=lambda obj, touch, i=item: self.show_full_suspicious_message(obj, touch, i))
            self.suspicious_list.add_widget(row)

    def show_full_suspicious_message(self, obj, touch, item):
        if not obj.collide_point(*touch.pos): return False
        content = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(12))
        content.add_widget(Txt("فرستنده: " + str(item.get("sender") or item.get("address", "")), size=sp(12), bold=True, color=PRIMARY))
        content.add_widget(Txt("زمان: " + format_time(item.get("time", 0)), size=sp(10), color=MUTED))
        
        msg_scroll = ScrollView(do_scroll_x=False)
        msg_label = Txt(str(item.get("body", "")), size=sp(13), color=INK, shorten=False)
        msg_label.text_size = (Window.width - dp(100), None)
        msg_label.bind(texture_size=lambda instance, size: setattr(instance, "height", size[1] + dp(10)))
        msg_scroll.add_widget(msg_label)
        content.add_widget(msg_scroll)
        
        popup = Popup(title="متن کامل پیام مشکوک", content=content, size_hint=(0.9, 0.8))
        popup.open()
        return True

    # --- Settings ---
    def build_settings(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(10)], spacing=dp(9))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("تنظیمات", size=sp(22), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("home"), height=dp(40), size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        self.settings_content = BoxLayout(orientation="vertical", spacing=dp(9))
        root.add_widget(self.settings_content)
        self.settings_screen.add_widget(root)
        self.refresh_settings_view()

    def refresh_settings_view(self):
        if not hasattr(self, "settings_content"): return
        self.settings_content.clear_widgets()
        self.settings_status = Txt("", size=sp(11), color=GREEN, size_hint_y=None, height=dp(26))
        self.settings_content.add_widget(self.settings_status)
        
        if not self.settings_unlocked:
            self.settings_content.add_widget(Txt("برای مدیریت تنظیمات، رمز عبور خود را وارد کنید.", size=sp(13), color=MUTED, size_hint_y=None, height=dp(42)))
            self.password_input = Field("رمز عبور", height=dp(48))
            self.password_input.password = True
            self.settings_content.add_widget(self.password_input)
            self.settings_content.add_widget(ModernActionButton("ورود به تنظیمات", self.unlock_settings, primary=True))
            self.settings_content.add_widget(Widget())
            self.settings_content.add_widget(Txt("نسخه ۳٫۱  •  امن", size=sp(10), color=MUTED, align="center", shorten=False, size_hint_y=None, height=dp(28)))
            return
            
        self.settings_content.add_widget(Txt("مدیریت امنیت", size=sp(16), bold=True, size_hint_y=None, height=dp(34)))
        self.settings_content.add_widget(ModernActionButton("مرکز امنیت", self.open_security_screen, primary=True))
        self.settings_content.add_widget(ModernActionButton("لینک‌ها و پیام‌های مشکوک", self.open_suspicious_screen))
        self.settings_content.add_widget(ModernActionButton("تغییر رمز عبور", self.open_change_password))
        self.settings_content.add_widget(ModernActionButton("تنظیم به عنوان پیامک پیش‌فرض", self.request_default_sms_role, primary=True))
        
        self.settings_content.add_widget(Txt("مدیریت کلمات تبلیغاتی", size=sp(16), bold=True, size_hint_y=None, height=dp(34)))
        self.settings_content.add_widget(ModernActionButton("پیام‌های تبلیغاتی", self.open_spam_screen, primary=True))
        self.keyword_input = Field("کلمه یا عبارت جدید", height=dp(46))
        self.settings_content.add_widget(self.keyword_input)
        self.settings_content.add_widget(ModernActionButton("＋ افزودن کلمه", self.add_keyword, primary=True))
        scroll, self.keyword_list = self.make_scroll_list()
        scroll.size_hint_y = 1
        self.settings_content.add_widget(scroll)
        
        self.settings_content.add_widget(ModernActionButton("قفل کردن تنظیمات", self.lock_settings))
        self.refresh_keywords()

    def open_suspicious_screen(self, *_):
        self.refresh_suspicious_view()
        self.go("suspicious")

    def open_security_screen(self, *_):
        self.refresh_security_view()
        self.go("security")

    def unlock_settings(self, *_):
        success, message = SECURITY.verify_password(self.password_input.text)
        if not success:
            self.set_status(message)
            self.password_input.text = ""
            return
        self.settings_unlocked = True
        self.refresh_settings_view()

    def open_change_password(self, *_):
        content = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(14))
        current = Field("رمز فعلی", height=dp(45)); current.password = True
        new_password = Field("رمز جدید", height=dp(45)); new_password.password = True
        confirm = Field("تکرار رمز جدید", height=dp(45)); confirm.password = True
        status = Txt("", size=sp(11), color=RED, size_hint_y=None, height=dp(25))
        content.add_widget(current); content.add_widget(new_password); content.add_widget(confirm); content.add_widget(status)
        popup = Popup(title="تغییر رمز عبور", content=content, size_hint=(0.9, None), height=dp(390), auto_dismiss=False)

        def save_new_password(*_):
            old = current.text.strip(); new = new_password.text.strip(); repeated = confirm.text.strip()
            success, msg = SECURITY.verify_password(old)
            if not success: status.text = fa("رمز فعلی اشتباه است."); return
            if not new: status.text = fa("رمز جدید را وارد کنید."); return
            if len(new) < 4: status.text = fa("رمز باید حداقل ۴ کاراکتر باشد."); return
            if new != repeated: status.text = fa("رمزهای جدید مطابقت ندارند."); return
            
            SECURITY.set_password(new)
            if not save_data():
                status.text = fa("ذخیره رمز ناموفق بود.")
                return
            popup.dismiss()
            self.set_status("رمز عبور با موفقیت تغییر کرد.")

        content.add_widget(ModernActionButton("ذخیره رمز جدید", save_new_password, primary=True))
        content.add_widget(ModernActionButton("انصراف", lambda *_: popup.dismiss()))
        popup.open()

    # --- Security Center ---
    def build_security_screen(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(10)], spacing=dp(9))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("مرکز امنیت", size=sp(22), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("settings"), height=dp(40), size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        
        self.security_status_label = Txt("", size=sp(13), color=INK, size_hint_y=None, height=dp(40))
        root.add_widget(self.security_status_label)
        
        status_panel = RoundedPanel(orientation="vertical", size_hint_y=None, height=dp(120), padding=dp(12), spacing=dp(5))
        status_panel.add_widget(Txt("وضعیت سیستم", size=sp(14), bold=True, color=PRIMARY))
        self.security_details = Txt("", size=sp(12), color=INK)
        status_panel.add_widget(self.security_details)
        root.add_widget(status_panel)

        root.add_widget(Txt("رویدادهای اخیر امنیتی", size=sp(14), bold=True, size_hint_y=None, height=dp(30)))
        scroll, self.security_log_list = self.make_scroll_list()
        scroll.size_hint_y = 1
        root.add_widget(scroll)
        
        self.security_screen.add_widget(root)
        self.refresh_security_view()

    def refresh_security_view(self):
        if not hasattr(self, "security_details"): return
        
        has_encryption = "فعال" if SECURITY.fernet else "غیرفعال (کتابخانه cryptography نصب نیست)"
        has_password = "تنظیم شده" if SECURITY.password_hash else "تنظیم نشده"
        
        self.security_details.text = fa(f"رمزنگاری داده‌ها: {has_encryption}\nرمز عبور: {has_password}\nتعداد رویدادها: {len(SECURITY.security_log)}")
        
        self.security_log_list.clear_widgets()
        for log in reversed(SECURITY.security_log[-20:]):
            row = RoundedPanel(orientation="vertical", size_hint_y=None, height=dp(50), padding=[dp(10), dp(4)], bg=SURFACE)
            color = RED if "FAIL" in log['type'] or "LOCK" in log['type'] else MUTED
            row.add_widget(Txt(f"{log['time']} - {log['type']}", size=sp(11), bold=True, color=color))
            row.add_widget(Txt(log['detail'], size=sp(11), color=INK))
            self.security_log_list.add_widget(row)

    # --- Request Default SMS Role ---
    def request_default_sms_role(self):
        if platform != "android":
            self.set_status("این قابلیت فقط در اندروید فعال است.")
            return
        
        try:
            from jnius import autoclass
            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            activity = PythonActivity.mActivity
            role_manager = activity.getSystemService("role")
            
            if role_manager is not None:
                RoleManager = autoclass('android.app.role.RoleManager')
                role_name = RoleManager.ROLE_SMS
                if role_manager.isRoleAvailable(role_name):
                    intent = role_manager.createRequestRoleIntent(role_name)
                    activity.startActivityForResult(intent, 1)
                    self.set_status("در حال باز کردن تنظیمات پیامک پیش‌فرض…")
                else:
                    self.set_status("نقش پیامک پیش‌فرض در این دستگاه در دسترس نیست.")
            else:
                self.set_status("سیستم از RoleManager پشتیبانی نمی‌کند.")
        except Exception as exc:
            print("RoleManager error:", exc)
            self.set_status("خطا در درخواست پیامک پیش‌فرض: " + str(exc))

    # --- SMS Flood Protection ---
    def _handle_incoming_sms(self, parsed_items):
        now = time.time()
        self.sms_timestamps = [t for t in self.sms_timestamps if now - t < 60]
        flood_detected = len(self.sms_timestamps) + len(parsed_items) > 30
        if flood_detected:
            SECURITY.log_event("SMS_FLOOD", "افزایش غیرعادی پیامک؛ پیام‌ها برای جلوگیری از ازدست‌رفتن ذخیره و علامت‌گذاری می‌شوند.")
            self.set_status("هشدار: حجم غیرعادی پیامک؛ پیام‌های جدید علامت‌گذاری می‌شوند.")
        self.sms_timestamps.extend([now] * len(parsed_items))

        with _DATA_LOCK:
            keywords_lower = [str(w).lower() for w in SPAM_KEYWORDS if w]
            existing_ids = set(message_id(existing) for existing in MESSAGES)
            changed = False; any_spam = False
            for sender, body, timestamp in parsed_items:
                # تشخیص لینک مشکوک
                alerts = THREAT.check_url(body)
                if alerts:
                    for alert in alerts:
                        SECURITY.log_event("THREAT_URL", f"{alert} (از {sender})")
                    self.set_status("⚠️ هشدار امنیتی: " + alerts[0])
                    any_spam = True # Treat as spam
                
                spam = is_spam_body(body, keywords_lower) or bool(alerts) or flood_detected
                if spam: any_spam = True
                
                canon_sender = canonical_phone(sender) or sender
                new_message = {"sender": canon_sender, "body": body, "time": timestamp, "type": "received", "spam": spam, "uid": uuid.uuid4().hex}
                new_id = message_id(new_message)
                if new_id in existing_ids: continue
                MESSAGES.append(new_message); existing_ids.add(new_id); changed = True
            if not changed: return
        if not save_data(): self.set_status("ذخیره پیامک جدید ناموفق بود."); return
        if any_spam:
            self.set_status("یک پیام مشکوک/تبلیغاتی ذخیره شد.")
            if self.screen_manager.current == "spam": self.refresh_spam_view()
            if self.screen_manager.current == "suspicious": self.refresh_suspicious_view()
        else:
            self.refresh_conversations()
            if self.screen_manager.current == "chat":
                for sender, _, _ in parsed_items:
                    if canonical_phone(sender) == canonical_phone(self.current_number): self.refresh_chat_messages(); break

    # --- Misc Methods ---
    def on_keyboard(self, window, key, scancode, codepoint, modifiers):
        if key == 27:
            if self.screen_manager.current == "home": return False
            if self.screen_manager.current in ["settings", "security", "suspicious"]: self.settings_unlocked = False
            if self.screen_manager.current == "chat":
                self.current_number = ""; self.current_name = ""
            self.go("home")
            return True
        return False

    def on_request_close(self, *args, **kwargs):
        if self.screen_manager.current != "home":
            if self.screen_manager.current in ["settings", "security", "suspicious"]: self.settings_unlocked = False
            if self.screen_manager.current == "chat":
                self.current_number = ""; self.current_name = ""
            self.go("home")
            return True
        return False

    def _build_contact_name_cache(self):
        cache = {}
        for contact in CONTACTS:
            canon = canonical_phone(contact.get("number"))
            if canon and contact.get("name"): cache[canon] = contact["name"]
        self._contact_name_cache = cache

    def _invalidate_contact_cache(self):
        self._build_contact_name_cache()

    def set_status(self, message):
        Clock.schedule_once(lambda dt, m=message: self._set_status_ui(m), 0)
        print("STATUS:", message)

    def _set_status_ui(self, message):
        if hasattr(self, "status_text"):
            try: self.status_text.text = fa(message)
            except Exception: pass
        if hasattr(self, "chat_status"):
            try: self.chat_status.text = fa(message)
            except Exception: pass
        if hasattr(self, "settings_status"):
            try: self.settings_status.text = fa(message)
            except Exception: pass

    def make_scroll_list(self):
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3), scroll_type=["bars", "content"])
        content = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(9), padding=[dp(2), dp(4), dp(2), dp(12)])
        content.bind(minimum_height=content.setter("height"))
        scroll.add_widget(content)
        return scroll, content

    def nav_button(self, label, icon, target, active=False):
        btn = ModernActionButton(icon + "\n" + label, callback=lambda *_: self.go(target), primary=False, height=dp(60))
        btn.size_hint_x = 1
        btn.font_size = sp(11)
        btn.bold = active
        btn.normal_color = (0, 0, 0, 0)
        btn.down_color = BORDER
        btn.bg_color.rgba = btn.normal_color
        btn.color = PRIMARY if active else MUTED
        return btn

    def go(self, screen):
        self.screen_manager.current = screen
        if screen == "home": self.refresh_conversations()
        elif screen == "contacts": self.refresh_contacts()
        elif screen == "settings": self.refresh_settings_view()

    def _schedule_conv_search(self, *_):
        if self._conv_search_event: self._conv_search_event.cancel()
        self._conv_search_event = Clock.schedule_once(lambda dt: self.refresh_conversations(), 0.22)

    def _schedule_contact_search(self, *_):
        if self._contact_search_event: self._contact_search_event.cancel()
        self._contact_search_event = Clock.schedule_once(lambda dt: self.refresh_contacts(), 0.22)

    # --- UI Builders & Refreshers (Home, Chat, Contacts) ---
    def build_home(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(6)], spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(8))
        header.add_widget(Txt("پیام‌رسان", size=sp(23), bold=True))
        header.add_widget(ModernActionButton("＋ پیام جدید", self.open_contacts, primary=True, height=dp(42), size_hint_x=None, width=dp(116)))
        root.add_widget(header)
        self.status_text = Txt("در حال آماده‌سازی…", size=sp(11), color=MUTED, size_hint_y=None, height=dp(22))
        root.add_widget(self.status_text)
        search_panel = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(48), padding=[dp(12), dp(2)], spacing=dp(8), bg=SURFACE)
        search_panel.add_widget(Txt("⌕", size=sp(22), color=MUTED, align="center", shorten=False, size_hint_x=None, width=dp(24)))
        self.conversation_search = Field("جست‌وجوی نام یا شماره", height=dp(42))
        self.conversation_search.background_color = (0, 0, 0, 0)
        self.conversation_search.bind(text=self._schedule_conv_search)
        search_panel.add_widget(self.conversation_search)
        root.add_widget(search_panel)
        self.conversation_scroll, self.conversation_list = self.make_scroll_list()
        root.add_widget(self.conversation_scroll)
        nav = BoxLayout(size_hint_y=None, height=dp(60), spacing=dp(4))
        nav.add_widget(self.nav_button("گفتگوها", "▤", "home", True))
        nav.add_widget(self.nav_button("مخاطبین", "♙", "contacts"))
        nav.add_widget(self.nav_button("تنظیمات", "⚙", "settings"))
        root.add_widget(nav)
        self.home.add_widget(root)

    def build_chat(self):
        root = BoxLayout(orientation="vertical", padding=[dp(12), dp(8), dp(12), dp(8)], spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(8))
        back = ModernActionButton("‹ بازگشت", lambda *_: self.go("home"), height=dp(42), size_hint_x=None, width=dp(100))
        back.font_size = sp(25)
        header.add_widget(back)
        title_box = BoxLayout(orientation="vertical", spacing=0)
        # رفع مشکل بریدگی نام: استفاده از Txt با shorten=False
        self.chat_title = Txt("گفتگو", size=sp(17), bold=True, shorten=False)
        title_box.add_widget(self.chat_title)
        header.add_widget(title_box)
        root.add_widget(header)
        self.recipient_bar = BoxLayout(orientation="vertical", size_hint_y=None, height=0)
        self.chat_recipient = Field("شماره گیرنده", multiline=False, height=dp(44), rtl=False)
        self.recipient_bar.add_widget(self.chat_recipient)
        root.add_widget(self.recipient_bar)
        self.chat_scroll, self.chat_messages = self.make_scroll_list()
        self.chat_scroll.scroll_y = 0
        root.add_widget(self.chat_scroll)
        self.chat_status = Txt("", size=sp(10), color=MUTED, size_hint_y=None, height=dp(18))
        root.add_widget(self.chat_status)
        composer = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(62), padding=[dp(8), dp(7)], spacing=dp(7), bg=SURFACE)
        self.chat_input = Field("نوشتن پیام…", multiline=False, height=dp(46))
        self.chat_input.size_hint_x = 1
        composer.add_widget(self.chat_input)
        composer.add_widget(ModernActionButton("ارسال", self.send_from_chat, primary=True, height=dp(46), size_hint_x=None, width=dp(70)))
        root.add_widget(composer)
        self.chat.add_widget(root)

    def build_contacts(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(8)], spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("مخاطبین", size=sp(22), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("home"), height=dp(40), size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        self.contact_search = Field("جست‌وجوی مخاطب یا شماره", height=dp(48))
        self.contact_search.bind(text=self._schedule_contact_search)
        root.add_widget(self.contact_search)
        self.contacts_scroll, self.contacts_list = self.make_scroll_list()
        root.add_widget(self.contacts_scroll)
        self.contacts_screen.add_widget(root)

    def build_spam_screen(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(10)], spacing=dp(9))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("پیام‌های تبلیغاتی", size=sp(20), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("settings"), height=dp(40), size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        self.spam_status = Txt("", size=sp(11), color=MUTED, size_hint_y=None, height=dp(26))
        root.add_widget(self.spam_status)
        actions = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        actions.add_widget(ModernActionButton("انتخاب", self.toggle_spam_selection))
        actions.add_widget(ModernActionButton("حذف", self.delete_selected_spam))
        actions.add_widget(ModernActionButton("ذخیره", self.save_spam_changes, primary=True))
        root.add_widget(actions)
        scroll, self.spam_list = self.make_scroll_list()
        root.add_widget(scroll)
        self.spam_screen.add_widget(root)

    def refresh_chat_messages(self):
        self.chat_messages.clear_widgets()
        target = canonical_phone(self.current_number)
        if is_number_blocked(target):
            self.chat_messages.add_widget(EmptyState("این گفتگو در دسترس نیست", "این شماره مسدود شده است.", size_hint_y=None, height=dp(220)))
            return
            
        items = []
        with _DATA_LOCK:
            for m in MESSAGES:
                num = canonical_phone(m.get("sender") or m.get("address"))
                if num != target: continue
                if is_number_blocked(num) or m.get("spam", False) or message_id(m) in DELETED_SPAM_IDS: continue
                items.append(m)
                
        items.sort(key=lambda x: int(x.get("time", 0)), reverse=True)
        
        if not items:
            self.chat_messages.add_widget(EmptyState("شروع گفتگو", "اولین پیام این گفتگو را بنویسید.", size_hint_y=None, height=dp(220)))
            return
        
        last_group = None
        for item in items:
            current_group = get_time_group(item.get("time", 0))
            if current_group != last_group:
                header = Txt(current_group, size=sp(11), color=MUTED, align="center", shorten=False, size_hint_y=None, height=dp(28))
                self.chat_messages.add_widget(header)
                last_group = current_group

            outgoing = item.get("type") == "sent"
            body_text = str(item.get("body", ""))
            
            row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(10), padding=[dp(2), dp(2)])
            bubble = MessageBubble(orientation="vertical", size_hint=(0.82, None), height=dp(10), 
                                   padding=[dp(12), dp(6)], 
                                   bg=PALE_BLUE if outgoing else SURFACE, 
                                   radius=dp(16), 
                                   on_long_press=lambda item=item: self.show_message_menu(item))
            
            body_label = Txt(body_text, size=sp(13), color=INK, shorten=False, size_hint_y=None, height=dp(10))
            
            def set_text_width(instance, width, label=body_label):
                label.text_size = (width - dp(24), None)
            bubble.bind(width=set_text_width)
            bubble.add_widget(body_label)
            
            time_label = Txt(format_time(item.get("time", 0)), size=sp(9), color=MUTED, align="left" if outgoing else "right", shorten=False, size_hint_y=None, height=dp(15))
            bubble.add_widget(time_label)
            
            def adjust_bubble_height(instance, value, b=bubble, r=row, bl=body_label, tl=time_label):
                total_height = bl.texture_size[1] + tl.height + dp(12)
                b.height = total_height
                r.height = total_height + dp(4)
            
            body_label.bind(texture_size=adjust_bubble_height)
            
            if outgoing:
                row.add_widget(Widget(size_hint_x=0.18)); row.add_widget(bubble)
            else:
                row.add_widget(bubble); row.add_widget(Widget(size_hint_x=0.18))
            self.chat_messages.add_widget(row)
            
        Clock.schedule_once(lambda dt: setattr(self.chat_scroll, "scroll_y", 1), 0.1)

    def refresh_spam_view(self):
        if not hasattr(self, "spam_list"): return
        self.spam_list.clear_widgets()
        spam_messages = []
        with _DATA_LOCK:
            for item in MESSAGES:
                if not item.get("spam", False): continue
                num = canonical_phone(item.get("sender") or item.get("address", ""))
                if is_number_blocked(num): continue
                if message_id(item) in DELETED_SPAM_IDS: continue
                spam_messages.append(item)
                
        spam_messages.sort(key=lambda x: int(x.get("time", 0)), reverse=True)
        if not spam_messages:
            self.spam_status.text = "پیام تبلیغاتی جدیدی وجود ندارد."
            self.spam_list.add_widget(EmptyState("صندوق تبلیغات خالی است", "پیام‌های شناسایی‌شده در این قسمت نمایش داده می‌شوند.", size_hint_y=None, height=dp(180)))
            return
        self.spam_status.text = f"{len(spam_messages)} پیام تبلیغاتی"
        for item in spam_messages:
            mid = message_id(item)
            selected = mid in self.spam_selected_ids
            
            row = RoundedPanel(orientation="vertical", size_hint_y=None, height=dp(94), padding=[dp(12), dp(8)], spacing=dp(4), bg=PALE_BLUE if selected else SURFACE)
            row.add_widget(Txt(("☑ " if selected else "☐ ") + str(item.get("sender") or item.get("address", "")), size=sp(13), bold=True, color=PRIMARY))
            body_preview = str(item.get("body", ""))[:50] + ("..." if len(str(item.get("body", ""))) > 50 else "")
            row.add_widget(Txt(body_preview, size=sp(12), color=INK))
            row.add_widget(Txt(format_time(item.get("time", 0)), size=sp(9), color=MUTED))
            
            def on_row_touch(obj, touch, msg_item=item, msg_id=mid):
                if not obj.collide_point(*touch.pos): return False
                if self.spam_selection_mode:
                    if msg_id in self.spam_selected_ids: self.spam_selected_ids.remove(msg_id)
                    else: self.spam_selected_ids.add(msg_id)
                    self.refresh_spam_view()
                    return True
                else:
                    self.show_full_spam_message(msg_item)
                    return True
            
            row.bind(on_touch_up=on_row_touch)
            self.spam_list.add_widget(row)

    def show_full_spam_message(self, item):
        content = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(12))
        content.add_widget(Txt("فرستنده: " + str(item.get("sender") or item.get("address", "")), size=sp(12), bold=True, color=PRIMARY))
        content.add_widget(Txt("زمان: " + format_time(item.get("time", 0)), size=sp(10), color=MUTED))
        msg_scroll = ScrollView(do_scroll_x=False)
        msg_label = Txt(str(item.get("body", "")), size=sp(13), color=INK, shorten=False)
        msg_label.text_size = (Window.width - dp(100), None)
        msg_label.bind(texture_size=lambda instance, size: setattr(instance, "height", size[1] + dp(10)))
        msg_scroll.add_widget(msg_label)
        content.add_widget(msg_scroll)
        popup = Popup(title="متن کامل پیام", content=content, size_hint=(0.9, 0.8))
        popup.open()

    def toggle_spam_selection(self, *_):
        self.spam_selection_mode = not self.spam_selection_mode
        if not self.spam_selection_mode: self.spam_selected_ids.clear()
        self.refresh_spam_view()

    def delete_selected_spam(self, *_):
        if not self.spam_selected_ids:
            self.spam_status.text = "ابتدا پیام‌ها را انتخاب کنید."
            return
        to_delete = set(self.spam_selected_ids)
        with _DATA_LOCK:
            for item in MESSAGES:
                if item.get("spam", False) and message_id(item) in to_delete:
                    DELETED_SPAM_IDS.add(message_id(item))
            MESSAGES[:] = [item for item in MESSAGES if message_id(item) not in to_delete]
        self.spam_selected_ids.clear()
        self.refresh_spam_view()
        self.spam_status.text = "پیام‌های انتخاب‌شده حذف شدند؛ ذخیره را بزنید."

    def save_spam_changes(self, *_):
        if save_data():
            self.spam_status.text = "تغییرات با موفقیت ذخیره شدند."
            self.refresh_spam_view()
        else:
            self.spam_status.text = "ذخیره اطلاعات ناموفق بود."

    def all_conversations(self):
        grouped = {}
        with _DATA_LOCK:
            for item in MESSAGES:
                number_raw = str(item.get("sender") or item.get("address") or "").strip()
                if not number_raw: continue
                key = canonical_phone(number_raw) or number_raw
                if is_number_blocked(key) or item.get("spam", False) or message_id(item) in DELETED_SPAM_IDS: continue
                
                if key not in grouped:
                    grouped[key] = {"number": number_raw, "name": self._contact_name_cache.get(key, number_raw), "items": []}
                grouped[key]["items"].append(item)
                
        for conv in grouped.values():
            conv["items"].sort(key=lambda x: int(x.get("time", 0)))
            conv["last"] = conv["items"][-1]
        return sorted(grouped.values(), key=lambda c: int(c.get("last", {}).get("time", 0)), reverse=True)

    def contact_name(self, number):
        target = canonical_phone(number)
        return self._contact_name_cache.get(target, number)

    def refresh_conversations(self, *_):
        if not hasattr(self, "conversation_list"): return
        self.conversation_list.clear_widgets()
        query = self.conversation_search.text.strip().lower() if hasattr(self, "conversation_search") else ""
        conversations = self.all_conversations()
        if query:
            conversations = [c for c in conversations if query in c["name"].lower() or query in c["number"].lower()]
        if not conversations:
            self.conversation_list.add_widget(EmptyState("هنوز گفتگویی ندارید", "از دکمه پیام جدید، مخاطب یا شماره‌ای را انتخاب کنید.", size_hint_y=None, height=dp(260)))
            return
        for conv in conversations:
            last = conv["last"]
            body = str(last.get("body", ""))
            direction = "شما: " if last.get("type") == "sent" else ""
            card = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(78), padding=[dp(12), dp(8)], spacing=dp(10), bg=SURFACE)
            avatar = RoundedPanel(orientation="vertical", size_hint_x=None, width=dp(48), bg=PALE_BLUE, radius=dp(24))
            avatar.add_widget(Txt((conv["name"][:1] or "؟"), size=sp(18), bold=True, color=PRIMARY, align="center", shorten=False))
            card.add_widget(avatar)
            info = BoxLayout(orientation="vertical", spacing=dp(3))
            info.add_widget(Txt(conv["name"], size=sp(14), bold=True))
            info.add_widget(Txt(direction + body, size=sp(11), color=MUTED))
            card.add_widget(info)
            card.add_widget(Txt(format_time(last.get("time", 0)), size=sp(10), color=MUTED, align="center", shorten=False, size_hint_x=None, width=dp(44)))
            card.bind(on_touch_up=lambda obj, touch, n=conv["number"], nm=conv["name"]: self._open_card(obj, touch, n, nm))
            self.conversation_list.add_widget(card)

    def _open_card(self, widget, touch, number, name):
        if not widget.collide_point(*touch.pos): return False
        self.open_chat(number, name)
        return True

    def open_chat(self, number, name=None):
        self.current_number = str(number)
        self.current_name = name or self.contact_name(number)
        self.recipient_bar.height = 0
        self.chat_recipient.text = ""
        self.chat_input.hint_text = fa("نوشتن پیام…")
        self.chat_title.text = fa(self.current_name)
        self.chat_input.text = ""
        self.refresh_chat_messages()
        self.screen_manager.current = "chat"

    def show_message_menu(self, item):
        content = BoxLayout(orientation="vertical", spacing=dp(5), padding=dp(10))
        popup = Popup(title="امکانات پیام", content=content, size_hint=(0.82, None), height=dp(480))
        def add_action(label, callback):
            content.add_widget(ModernActionButton(label, lambda *_: (popup.dismiss(), callback()), height=dp(48)))
        add_action("ارسال مجدد", lambda: self.forward_message(item))
        add_action("کپی", lambda: self.copy_message(item))
        add_action("ستاره", lambda: self.toggle_message_star(item))
        add_action("حذف", lambda: self.delete_message(item))
        add_action("اطلاعات", lambda: self.message_info(item))
        add_action("ویرایش", lambda: self.edit_message(item))
        add_action("بازخورد", lambda: self.feedback_message(item))
        popup.open()

    def copy_message(self, item):
        from kivy.core.clipboard import Clipboard
        Clipboard.copy(str(item.get("body", "")))
        self.set_status("متن پیام کپی شد.")

    def toggle_message_star(self, item):
        old_value = item.get("starred", False)
        item["starred"] = not old_value
        if not save_data(): item["starred"] = old_value; self.set_status("ذخیره تغییرات انجام نشد.")

    def delete_message(self, item):
        content = BoxLayout(orientation="vertical", spacing=dp(12), padding=dp(12))
        content.add_widget(Txt("آیا از حذف این پیام مطمئن هستید؟"))
        popup = Popup(title="حذف پیام", content=content, size_hint=(0.85, None), height=dp(190))
        def confirm(*_):
            with _DATA_LOCK:
                original = list(MESSAGES)
                MESSAGES[:] = [m for m in MESSAGES if m is not item]
            if not save_data():
                with _DATA_LOCK: MESSAGES[:] = original
                self.set_status("حذف پیام ذخیره نشد.")
            else: self.set_status("پیام حذف شد."); self.refresh_chat_messages()
            popup.dismiss()
        content.add_widget(ModernActionButton("حذف", confirm, height=dp(45)))
        content.add_widget(ModernActionButton("انصراف", lambda *_: popup.dismiss(), height=dp(40)))
        popup.open()

    def edit_message(self, item):
        content = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(12))
        editor = Field("متن پیام", multiline=True, height=dp(120))
        editor.text = str(item.get("body", ""))
        content.add_widget(editor)
        popup = Popup(title="ویرایش پیام", content=content, size_hint=(0.9, None), height=dp(290))
        def save_edit(*_):
            new_text = editor.text
            if not new_text: self.set_status("متن پیام نمی‌تواند خالی باشد."); return
            old_text = item.get("body", "")
            item["body"] = new_text; item.pop("_id", None)
            if not save_data(): item["body"] = old_text; item.pop("_id", None); self.set_status("ذخیره ویرایش انجام نشد.")
            else: self.set_status("پیام ویرایش شد."); self.refresh_chat_messages()
            popup.dismiss()
        content.add_widget(ModernActionButton("ذخیره", save_edit, height=dp(45)))
        popup.open()

    def message_info(self, item):
        content = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(12))
        content.add_widget(Txt("نوع پیام: " + str(item.get("type", "نامشخص"))))
        content.add_widget(Txt("شماره: " + str(item.get("sender") or item.get("address", ""))))
        content.add_widget(Txt("زمان: " + format_time(item.get("time", 0))))
        popup = Popup(title="اطلاعات پیام", content=content, size_hint=(0.9, None), height=dp(230))
        popup.open()

    def feedback_message(self, item):
        content = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(12))
        editor = Field("بازخورد خود را بنویسید", multiline=True, height=dp(100))
        editor.text = str(item.get("feedback", ""))
        content.add_widget(editor)
        popup = Popup(title="بازخورد پیام", content=content, size_hint=(0.9, None), height=dp(270))
        def save_feedback(*_):
            old_value = item.get("feedback", None)
            item["feedback"] = editor.text.strip()
            if not save_data():
                if old_value is None: item.pop("feedback", None)
                else: item["feedback"] = old_value
                self.set_status("ذخیره بازخورد انجام نشد.")
            else: self.set_status("بازخورد ذخیره شد.")
            popup.dismiss()
        content.add_widget(ModernActionButton("ذخیره بازخورد", save_feedback, height=dp(45)))
        popup.open()

    def forward_message(self, item):
        content = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(12))
        number_field = Field("شماره مقصد", multiline=False, height=dp(45), rtl=False)
        content.add_widget(number_field)
        popup = Popup(title="ارسال مجدد پیام", content=content, size_hint=(0.9, None), height=dp(200))
        def send_forward(*_):
            number = number_field.text.strip()
            message = str(item.get("body", "")).strip()
            if not number or not message: self.set_status("شماره یا متن خالی است."); return
            if platform != "android" or not ANDROID_READY: self.set_status("ارسال فقط در اندروید فعال است."); return
            number_canon = canonical_phone(number) or number
            new_item = {"sender": number_canon, "body": message, "time": int(time.time() * 1000), "type": "sent", "forwarded": True, "uid": uuid.uuid4().hex}
            with _DATA_LOCK: MESSAGES.append(new_item)
            if not save_data(): self.set_status("ذخیره پیام انجام نشد."); return
            try:
                from jnius import autoclass
                manager = autoclass("android.telephony.SmsManager").getDefault()
                parts = manager.divideMessage(message)
                if parts is not None and parts.size() > 1: manager.sendMultipartTextMessage(number, None, parts, None, None)
                else: manager.sendTextMessage(number, None, message, None, None)
                popup.dismiss(); self.set_status("درخواست ارسال به سیستم اندروید تحویل شد؛ تحویل به مقصد تأیید نشده است.")
            except Exception as exc:
                with _DATA_LOCK:
                    try: MESSAGES.remove(new_item)
                    except ValueError: pass
                save_data(); self.set_status("ارسال انجام نشد: " + str(exc))
        content.add_widget(ModernActionButton("ارسال", send_forward, height=dp(45)))
        popup.open()

    def open_contacts(self, *_):
        self.go("contacts")

    def refresh_contacts(self, *_):
        if not hasattr(self, "contacts_list"): return
        self.contacts_list.clear_widgets()
        query = self.contact_search.text.strip().lower() if hasattr(self, "contact_search") else ""
        contacts = list(CONTACTS)
        if query: contacts = [c for c in contacts if query in c.get("name", "").lower() or query in c.get("number", "").lower()]
        if not contacts:
            self.contacts_list.add_widget(EmptyState("مخاطبی پیدا نشد", "مجوز مخاطبین را بررسی کنید یا شماره را دستی وارد کنید.", size_hint_y=None, height=dp(240)))
            self.contacts_list.add_widget(ModernActionButton("ارسال به شماره دلخواه", self.manual_number_dialog, primary=True))
            return
        for contact in contacts:
            row = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(64), padding=[dp(12), dp(7)], spacing=dp(10), bg=SURFACE)
            avatar = RoundedPanel(orientation="vertical", size_hint_x=None, width=dp(42), bg=PALE_BLUE, radius=dp(21))
            avatar.add_widget(Txt(contact.get("name", "؟")[:1], size=sp(17), color=PRIMARY, bold=True, align="center", shorten=False))
            row.add_widget(avatar)
            info = BoxLayout(orientation="vertical", spacing=dp(1))
            info.add_widget(Txt(contact.get("name", "بدون نام"), size=sp(13), bold=True))
            info.add_widget(Txt(contact.get("number", ""), size=sp(11), color=MUTED, shorten=False))
            row.add_widget(info)
            row.add_widget(Txt("›", size=sp(22), color=PRIMARY, align="center", shorten=False, size_hint_x=None, width=dp(24)))
            row.bind(on_touch_up=lambda obj, touch, n=contact.get("number"), nm=contact.get("name"): self._open_card(obj, touch, n, nm))
            self.contacts_list.add_widget(row)
        self.contacts_list.add_widget(ModernActionButton("ارسال به شماره دلخواه", self.manual_number_dialog, primary=False))

    def manual_number_dialog(self, *_):
        self.current_number = ""; self.current_name = "شماره جدید"
        self.recipient_bar.height = dp(50); self.chat_recipient.text = ""
        self.chat_title.text = fa("شماره جدید")
        self.chat_messages.clear_widgets()
        self.chat_messages.add_widget(EmptyState("شروع گفتگو", "شماره تلفن را در کادر بالا وارد کنید.", size_hint_y=None, height=dp(220)))
        self.screen_manager.current = "chat"
        self.chat_input.hint_text = fa("شماره تلفن را وارد کنید و پیام خود را بنویسید")

    def add_keyword(self, *_):
        if not hasattr(self, "keyword_input"): return
        word = self.keyword_input.text.strip()
        if not word: self.set_status("ابتدا یک کلمه وارد کنید."); return
        if word in SPAM_KEYWORDS: self.set_status("این کلمه قبلاً ثبت شده است."); return
        SPAM_KEYWORDS.append(word)
        if not save_data(): SPAM_KEYWORDS.remove(word); self.set_status("ذخیره کلمه ناموفق بود."); return
        self.keyword_input.text = ""; self.refresh_keywords(); self.set_status("کلمه با موفقیت اضافه شد.")

    def refresh_keywords(self):
        if not hasattr(self, "keyword_list"): return
        self.keyword_list.clear_widgets()
        for word in SPAM_KEYWORDS:
            row = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(46), padding=[dp(10), dp(4)], spacing=dp(8), bg=SURFACE)
            row.add_widget(Txt(word, size=sp(12)))
            row.add_widget(ModernActionButton("حذف", lambda *_args, w=word: self.remove_keyword(w), height=dp(34), size_hint_x=None, width=dp(62)))
            self.keyword_list.add_widget(row)

    def remove_keyword(self, word):
        if word not in SPAM_KEYWORDS: return
        index = SPAM_KEYWORDS.index(word)
        SPAM_KEYWORDS.pop(index)
        if not save_data(): SPAM_KEYWORDS.insert(index, word); self.refresh_keywords(); self.set_status("حذف کلمه ذخیره نشد."); return
        self.refresh_keywords(); self.set_status("کلمه با موفقیت حذف شد.")

    def lock_settings(self, *_):
        self.settings_unlocked = False
        self.refresh_settings_view()

    def send_from_chat(self, *_):
        message = self.chat_input.text
        raw_number = self.current_number.strip() or self.chat_recipient.text.strip()
        if not raw_number: self.set_status("شماره گیرنده را وارد کنید."); self.chat_recipient.focus = True; return
        if not message: self.set_status("متن پیام را بنویسید."); return
        if platform != "android" or not ANDROID_READY: self.set_status("ارسال پیامک فقط در نسخه اندروید فعال است."); return
        
        number = canonical_phone(raw_number) or raw_number
        new_item = {"sender": number, "body": message, "time": int(time.time() * 1000), "type": "sent", "uid": uuid.uuid4().hex}
        with _DATA_LOCK: MESSAGES.append(new_item)
        if not save_data():
            with _DATA_LOCK:
                try: MESSAGES.remove(new_item)
                except ValueError: pass
            self.set_status("ذخیره پیام انجام نشد؛ پیام ارسال نشد.")
            return
        try:
            from jnius import autoclass
            manager = autoclass("android.telephony.SmsManager").getDefault()
            parts = manager.divideMessage(message)
            if parts is not None and parts.size() > 1: manager.sendMultipartTextMessage(number, None, parts, None, None)
            else: manager.sendTextMessage(number, None, message, None, None)
            
            self.current_number = number; self.current_name = self.contact_name(number)
            self.recipient_bar.height = 0; self.chat_title.text = fa(self.current_name)
            self.chat_recipient.text = ""
            self.chat_input.text = ""; self.chat_input.hint_text = fa("نوشتن پیام…")
            self.refresh_chat_messages(); self.set_status("درخواست ارسال به سیستم اندروید تحویل شد؛ تحویل به مقصد تأیید نشده است.")
        except Exception as exc:
            with _DATA_LOCK:
                try: MESSAGES.remove(new_item)
                except ValueError: pass
            save_data(); self.refresh_chat_messages(); self.set_status("ارسال انجام نشد: " + str(exc))

    def load_contacts_android(self):
        global CONTACTS
        try:
            from jnius import autoclass
            ContactsContract = autoclass("android.provider.ContactsContract$CommonDataKinds$Phone")
            resolver = mActivity.getContentResolver()
            cursor = resolver.query(ContactsContract.CONTENT_URI, None, None, None, "display_name COLLATE LOCALIZED ASC")
            results = []
            if cursor:
                name_col = cursor.getColumnIndex("display_name"); number_col = cursor.getColumnIndex("data1")
                while cursor.moveToNext():
                    name = cursor.getString(name_col) if name_col >= 0 else ""
                    number = cursor.getString(number_col) if number_col >= 0 else ""
                    if number and str(number).strip(): results.append({"name": str(name or number), "number": str(number)})
                cursor.close()
            unique = {}
            for item in results:
                canon = canonical_phone(item["number"])
                if canon: unique[canon] = item
            sorted_contacts = sorted(unique.values(), key=lambda x: x["name"].lower())
            with _DATA_LOCK: CONTACTS = sorted_contacts
            Clock.schedule_once(self._after_contacts_loaded, 0)
        except Exception as exc: print("Contacts query error:", exc)

    def _after_contacts_loaded(self, *_):
        self._invalidate_contact_cache()
        self.refresh_contacts()
        if self.screen_manager.current == "home": self.refresh_conversations()

    def load_sms_android(self):
        cursor = None
        try:
            from jnius import autoclass
            Uri = autoclass("android.net.Uri")
            uri = Uri.parse("content://sms")
            resolver = mActivity.getContentResolver()
            cursor = resolver.query(uri, ["address", "body", "date", "type"], None, None, "date DESC LIMIT 500")
            with _DATA_LOCK:
                existing_messages = list(MESSAGES)
                deleted_snapshot = set(DELETED_SPAM_IDS)
                keywords_lower = [str(w).lower() for w in SPAM_KEYWORDS if w]
            loaded = []
            existing = {}
            for item in existing_messages:
                key = (canonical_phone(item.get("sender") or item.get("address")), str(item.get("body", "")), int(item.get("time", 0)))
                existing.setdefault(key, []).append(item)
            if cursor:
                address_col = cursor.getColumnIndex("address"); body_col = cursor.getColumnIndex("body")
                date_col = cursor.getColumnIndex("date"); type_col = cursor.getColumnIndex("type")
                while cursor.moveToNext():
                    address_raw = cursor.getString(address_col); body_raw = cursor.getString(body_col)
                    date = cursor.getLong(date_col); kind = cursor.getInt(type_col)
                    if address_raw is None or body_raw is None: continue
                    address = str(address_raw).strip(); body = str(body_raw)
                    if not address or not body: continue
                    date = int(date); canon_addr = canonical_phone(address) or address
                    key = (canon_addr, body, date)
                    previous = existing.get(key); is_sent = kind in (2, 4, 5, 6)
                    if previous:
                        item = previous.pop(0)
                        item["sender"] = canon_addr; item["body"] = body; item["time"] = date; item["type"] = "sent" if is_sent else "received"; item.pop("_id", None)
                    else:
                        item = {"sender": canon_addr, "body": body, "time": date, "type": "sent" if is_sent else "received"}
                    body_lower = body.lower()
                    
                    # تشخیص اسپم و لینک
                    url_alerts = THREAT.check_url(body)
                    item["spam"] = (kind == 1 and (any(w and w in body_lower for w in keywords_lower) or bool(url_alerts)))
                    
                    if message_id(item) in deleted_snapshot: continue
                    loaded.append(item)
            for remaining in existing.values():
                for item in remaining:
                    if message_id(item) not in deleted_snapshot: loaded.append(item)
            loaded.sort(key=lambda x: int(x.get("time", 0)))
            with _DATA_LOCK: MESSAGES[:] = loaded
            if not save_data(): self.set_status("پیام‌ها خوانده شدند، اما ذخیره اطلاعات ناموفق بود."); return
            
            Clock.schedule_once(lambda dt: self.refresh_conversations(), 0)
            if self.screen_manager.current == "chat" and self.current_number:
                Clock.schedule_once(lambda dt: self.refresh_chat_messages(), 0)
        except Exception as exc: print("SMS provider query error:", exc)
        finally:
            if cursor is not None:
                try: cursor.close()
                except Exception: pass

    def on_start(self):
        if platform != "android":
            self.set_status("پیش‌نمایش آماده است؛ امکانات پیامک در اندروید فعال می‌شوند.")
            return
        if not ANDROID_READY: self.set_status("اتصال اندروید آماده نشد: " + android_import_error); return
        try:
            required = [Permission.READ_SMS, Permission.RECEIVE_SMS, Permission.SEND_SMS, Permission.READ_CONTACTS]
            try:
                from jnius import autoclass
                BuildVersion = autoclass("android.os.Build$VERSION")
                if int(BuildVersion.SDK_INT) >= 33 and hasattr(Permission, "POST_NOTIFICATIONS"):
                    required.append(Permission.POST_NOTIFICATIONS)
            except Exception:
                pass
            request_permissions(required, self.permission_result)
        except Exception as exc: self.set_status("خطای درخواست مجوز: " + str(exc))

    def permission_result(self, permissions, grants):
        try: grant_list = list(grants)
        except Exception: grant_list = []
        if not grant_list and grants:
            try: grant_list = [grants.get(p, False) for p in permissions]
            except Exception: grant_list = []
        if len(grant_list) < len(permissions): grant_list = list(grant_list) + [False] * (len(permissions) - len(grant_list))
        
        critical = {Permission.READ_SMS, Permission.RECEIVE_SMS, Permission.SEND_SMS, Permission.READ_CONTACTS}
        denied = [p for p, granted in zip(permissions, grant_list) if p in critical and not granted]
        
        if denied: self.set_status("برای استفاده کامل، دسترسی به پیامک و مخاطبین الزامی است."); return
            
        self.permission_ready = True
        self.set_status("مجوزها تأیید شدند؛ در حال خواندن پیام‌ها و مخاطبین…")
        
        threading.Thread(target=self.load_contacts_android, daemon=True).start()
        threading.Thread(target=self.load_sms_android, daemon=True).start()
        
        Clock.schedule_once(lambda dt: self.start_receiver(), 2.0)

    def start_receiver(self):
        if not ANDROID_READY or self.receiver_started: return
        try:
            self.receiver = BroadcastReceiver(self.on_sms_received, actions=["android.provider.Telephony.SMS_RECEIVED"])
            self.receiver.start()
            self.receiver_started = True
            self.set_status("دریافت پیامک جدید فعال است.")
        except Exception as exc: self.set_status("فعال‌سازی دریافت پیامک ناموفق بود: " + str(exc))

    def stop_receiver(self):
        if self.receiver and self.receiver_started:
            try: self.receiver.stop()
            except Exception as exc: print("Receiver stop error:", exc)
            self.receiver_started = False

    def on_sms_received(self, context, intent):
        try:
            extras = intent.getExtras()
            if extras is None: return
            pdus = extras.get("pdus")
            if not pdus: return
            fmt = None
            try:
                if extras.containsKey("format"): fmt = extras.getString("format")
            except Exception: fmt = None
            pdu_list = []
            try:
                size = pdus.size()
                for i in range(size): pdu_list.append(pdus.get(i))
            except Exception:
                try: pdu_list = list(pdus)
                except Exception: pdu_list = []
            parsed = []
            for pdu in pdu_list:
                try:
                    try: sms = SmsMessage.createFromPdu(pdu, fmt) if fmt else SmsMessage.createFromPdu(pdu)
                    except Exception: sms = SmsMessage.createFromPdu(pdu)
                    body = str(sms.getMessageBody() or "")
                    sender = str(sms.getOriginatingAddress() or "ناشناس").strip()
                    if not body: continue
                    timestamp = int(sms.getTimestampMillis())
                    parsed.append((sender, body, timestamp))
                except Exception as exc: print("SMS PDU parse error:", exc)
            if parsed: Clock.schedule_once(lambda dt, items=parsed: self._handle_incoming_sms(items), 0)
        except Exception as exc: print("SMS receiver error:", exc)

    def on_pause(self):
        self.stop_receiver()
        return True

    def on_resume(self):
        if platform == "android" and self.permission_ready:
            self.start_receiver()
            Clock.schedule_once(lambda dt: self.load_sms_android(), 0.3)

    def on_stop(self):
        self.stop_receiver()
        try:
            Window.unbind(on_request_close=self.on_request_close)
            Window.unbind(on_keyboard=self.on_keyboard)
        except Exception: pass
        save_data()

    def open_spam_screen(self, *_):
        self.refresh_spam_view()
        self.go("spam")

# -------------------- Diagnostics --------------------
def diagnostic_error_widget(app, stage, exc, details):
    error_text = f"STARTUP ERROR\n\nStage: {stage}\n\nError: {exc}\n\nFull details:\n{details}"
    try:
        log_dir = app.user_data_dir
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "startup_error.txt"), "w", encoding="utf-8") as file: file.write(error_text)
    except Exception: pass
    layout = BoxLayout(orientation="vertical", padding=dp(15), spacing=dp(10))
    layout.add_widget(Label(text="PROGRAM STARTUP ERROR", size_hint_y=None, height=dp(45), font_size=sp(17), bold=True, color=(0.05, 0.12, 0.25, 1)))
    scroll = ScrollView()
    error_label = Label(text=error_text, size_hint_y=None, halign="left", valign="top", font_size=sp(12), color=(0.05, 0.12, 0.25, 1))
    error_label.text_size = (max(100, Window.width - dp(55)), None)
    error_label.bind(texture_size=lambda instance, size: setattr(instance, "height", size[1] + dp(20)))
    scroll.add_widget(error_label)
    layout.add_widget(scroll)
    return layout

def diagnostic_show_error(app, stage, exc, details):
    widget = diagnostic_error_widget(app, stage, exc, details)
    try:
        root = app.root
        if isinstance(root, ScreenManager):
            root.clear_widgets()
            error_screen = Screen(name="diagnostic_error")
            error_screen.add_widget(widget)
            root.add_widget(error_screen)
            root.current = "diagnostic_error"
        elif root is not None:
            root.clear_widgets()
            root.add_widget(widget)
    except Exception: pass

_original_build = SmsApp.build
def diagnostic_build(self):
    try: return _original_build(self)
    except Exception as exc: return diagnostic_error_widget(self, "SmsApp.build()", exc, traceback.format_exc())
SmsApp.build = diagnostic_build

_original_on_start = SmsApp.on_start
def diagnostic_on_start(self):
    try: return _original_on_start(self)
    except Exception as exc: diagnostic_show_error(self, "SmsApp.on_start()", exc, traceback.format_exc())
SmsApp.on_start = diagnostic_on_start

_original_permission_result = SmsApp.permission_result
def diagnostic_permission_result(self, *args, **kwargs):
    try: return _original_permission_result(self, *args, **kwargs)
    except Exception as exc: diagnostic_show_error(self, "permission_result()", exc, traceback.format_exc())
SmsApp.permission_result = diagnostic_permission_result

if __name__ == "__main__":
    SmsApp().run()
