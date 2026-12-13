# -*- coding: utf-8 -*-
"""SmsMessenger - Kivy Android SMS Client (Final Stable Performance Version)"""

import os
import json
import time
import re
import functools
import threading
import traceback
import hashlib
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
from kivy.uix.modalview import ModalView
from kivy.core.clipboard import Clipboard
# Patch برای رفع خطای inside_group در Kivy
from kivy.uix.actionbar import ActionButton
if not hasattr(ActionButton, 'inside_group'):
    ActionButton.inside_group = False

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
DEFAULT_PASSWORD = "1234"
APP_PASSWORD = DEFAULT_PASSWORD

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
DATA_FILE = os.path.join(DATA_DIR, "sms_data.json")

SPAM_KEYWORDS = list(DEFAULT_KEYWORDS)
MESSAGES = []
CONTACTS = []
BLOCKED_NUMBERS = set()
DELETED_SPAM_IDS = set()
EMPTY_CONVERSATIONS = {}  # canonical number -> {number, name}; keeps cleared threads visible
SMS_SYNC_TIME = 0
SECURITY_AUTO_BLOCK_FLOOD = False  # local filtering only; cannot stop carrier delivery
SECURITY_AUTO_LOCK_FLOOD = True   # lock the app UI after a detected SMS flood
SECURITY_LOCK_ACTIVE = False      # persisted until the user unlocks with the app password

_DATA_LOCK = threading.RLock()
_SAVE_LOCK = threading.Lock()

# -------------------- Caching Helpers --------------------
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

def _security_normalize_text(value):
    text = str(value or "").lower()
    # Normalize Persian/Arabic digits and remove invisible direction/zero-width marks.
    digit_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    text = text.translate(digit_map)
    return re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", text)


_SUSPICIOUS_URL_RE = re.compile(r"(?i)(?:https?://|www\.)[^\s<>\]\[(){}]+")
_SHORTENER_HOSTS = ("bit.ly", "tinyurl.com", "t.co", "is.gd", "cutt.ly", "rb.gy", "shorturl.at")
_PHISHING_TERMS = (
    "رمز پویا", "رمز یکبار مصرف", "رمز یکبارمصرف", "اطلاعات کارت", "شماره کارت",
    "cvv2", "کد امنیتی", "درگاه پرداخت", "پرداخت ناموفق", "حساب شما مسدود",
    "حساب بانکی", "برنده جایزه", "برای دریافت جایزه", "فورا کلیک", "فوری کلیک",
    "تایید هویت", "تأیید هویت", "اطلاعات خود را وارد", "فعال سازی حساب", "فعال‌سازی حساب"
)


def _message_time_ms(item):
    try:
        value = int(float(item.get("time", 0) or 0))
        return value if value > 10**11 else value * 1000
    except Exception:
        return 0


def detect_sms_flood(sender, body, timestamp, history=None):
    """Detect an incoming burst locally; this cannot stop SMS delivery at carrier level."""
    sender_key = canonical_phone(sender) or str(sender or "").strip().lower()
    if not sender_key:
        return False
    now_ms = int(timestamp or 0)
    if now_ms <= 0:
        now_ms = int(time.time() * 1000)
    elif now_ms < 10**11:
        now_ms *= 1000
    window_start = now_ms - 10 * 60 * 1000
    repeat_start = now_ms - 2 * 60 * 1000
    normalized_body = _security_normalize_text(body)
    sender_count = 0
    repeated_count = 0
    for item in (history or []):
        if not isinstance(item, dict) or item.get("type") != "received":
            continue
        item_sender = item.get("sender") or item.get("address") or ""
        if (canonical_phone(item_sender) or str(item_sender).strip().lower()) != sender_key:
            continue
        item_time = _message_time_ms(item)
        if not item_time or item_time > now_ms or item_time < window_start:
            continue
        sender_count += 1
        if item_time >= repeat_start and _security_normalize_text(item.get("body", "")) == normalized_body:
            repeated_count += 1
    # Thresholds are intentionally conservative to reduce false positives.
    return sender_count >= 7 or repeated_count >= 3


def analyze_sms_security(sender, body, timestamp, history=None, keywords_lower=None):
    text = _security_normalize_text(body)
    reasons = []
    if not text:
        return False, reasons, False
    if keywords_lower is None:
        keywords_lower = [_security_normalize_text(w) for w in SPAM_KEYWORDS if w]
    if any(word and word in text for word in keywords_lower):
        reasons.append("عبارت تبلیغاتی")
    urls = _SUSPICIOUS_URL_RE.findall(str(body or ""))
    for url in urls:
        host = re.sub(r"(?i)^https?://", "", url).split("/", 1)[0].lower().strip(".,;:!?،؛")
        if host.startswith("www."):
            host = host[4:]
        if host in _SHORTENER_HOSTS or host.startswith("xn--") or re.match(r"^\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?$", host):
            reasons.append("پیوند کوتاه‌شده یا غیرمعمول")
            break
    if urls and any(term in text for term in _PHISHING_TERMS):
        reasons.append("احتمال فیشینگ یا سرقت اطلاعات")
    elif any(term in text for term in _PHISHING_TERMS):
        reasons.append("درخواست حساس یا مشکوک")
    flood = detect_sms_flood(sender, body, timestamp, history)
    if flood:
        reasons.append("دریافت پیام‌های پرتعداد از یک فرستنده")
    return bool(reasons), list(dict.fromkeys(reasons)), flood


def is_spam_body(body, keywords_lower=None):
    flagged, _reasons, _flood = analyze_sms_security("", body, 0, [], keywords_lower)
    return flagged

# -------------------- Storage load/save --------------------
SPAM_RETENTION_DAYS = 3

def _timestamp_ms(value):
    try:
        stamp = int(float(value or 0))
        return stamp if stamp > 10**11 else stamp * 1000
    except Exception:
        return 0

def cleanup_old_spam(now_ms=None):
    """Permanently remove locally stored spam older than the retention window."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    cutoff = now_ms - SPAM_RETENTION_DAYS * 24 * 60 * 60 * 1000
    removed = 0
    with _DATA_LOCK:
        kept = []
        for item in MESSAGES:
            if isinstance(item, dict) and item.get("spam", False) and _timestamp_ms(item.get("time", 0)) < cutoff:
                removed += 1
            else:
                kept.append(item)
        if removed:
            MESSAGES[:] = kept
    return removed

def load_data():
    global SPAM_KEYWORDS, MESSAGES, APP_PASSWORD, BLOCKED_NUMBERS, DELETED_SPAM_IDS, EMPTY_CONVERSATIONS, SMS_SYNC_TIME, SECURITY_AUTO_BLOCK_FLOOD, SECURITY_AUTO_LOCK_FLOOD, SECURITY_LOCK_ACTIVE
    try:
        if not os.path.isfile(DATA_FILE): return
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        keywords = data.get("keywords", list(DEFAULT_KEYWORDS))
        messages = data.get("messages", [])
        password = data.get("password", DEFAULT_PASSWORD)
        blocked = data.get("blocked_numbers", [])
        deleted = data.get("deleted_spam_ids", [])
        sync_time = data.get("sms_sync_time", 0)
        empty_conversations = data.get("empty_conversations", {})
        security_auto_block_flood = data.get("security_auto_block_flood", False)
        security_auto_lock_flood = data.get("security_auto_lock_flood", True)
        security_lock_active = data.get("security_lock_active", False)
        
        if not isinstance(keywords, list): keywords = list(DEFAULT_KEYWORDS)
        if not isinstance(messages, list): messages = []
        if not isinstance(password, str) or not password: password = DEFAULT_PASSWORD
        if not isinstance(blocked, list): blocked = []
        if not isinstance(deleted, list): deleted = []
        if not isinstance(empty_conversations, dict): empty_conversations = {}
        try: sync_time = max(0, int(sync_time or 0))
        except Exception: sync_time = 0
        
        blocked_set = set(canonical_phone(n) for n in blocked if canonical_phone(n))
        deleted_set = set(d for d in deleted if isinstance(d, str) and d)
            
        for msg in messages:
            if isinstance(msg, dict): msg.pop("_id", None)
            
        with _DATA_LOCK:
            SPAM_KEYWORDS = keywords
            MESSAGES = messages
            APP_PASSWORD = password
            BLOCKED_NUMBERS = blocked_set
            DELETED_SPAM_IDS = deleted_set
            EMPTY_CONVERSATIONS = {str(k): v for k, v in empty_conversations.items() if isinstance(v, dict)}
            SMS_SYNC_TIME = sync_time
            SECURITY_AUTO_BLOCK_FLOOD = bool(security_auto_block_flood)
            SECURITY_AUTO_LOCK_FLOOD = bool(security_auto_lock_flood)
            SECURITY_LOCK_ACTIVE = bool(security_lock_active)
        removed_spam = cleanup_old_spam()
        if removed_spam:
            print("Expired spam messages removed:", removed_spam)
            save_data()
    except Exception as exc:
        print("Load error:", exc)

def save_data():
    def _do_save():
        temp = DATA_FILE + ".tmp"
        try:
            # Serialize file writes so two rapid saves cannot overwrite the same temp file.
            with _SAVE_LOCK:
                os.makedirs(DATA_DIR, exist_ok=True)
                with _DATA_LOCK:
                    clean_messages = [{k: v for k, v in msg.items() if k != "_id"} for msg in MESSAGES if isinstance(msg, dict)]
                    payload = {
                        "keywords": list(SPAM_KEYWORDS),
                        "messages": clean_messages,
                        "password": APP_PASSWORD,
                        "blocked_numbers": sorted(BLOCKED_NUMBERS),
                        "deleted_spam_ids": sorted(DELETED_SPAM_IDS),
                        "empty_conversations": dict(EMPTY_CONVERSATIONS),
                        "sms_sync_time": int(SMS_SYNC_TIME),
                        "security_auto_block_flood": bool(SECURITY_AUTO_BLOCK_FLOOD),
                        "security_auto_lock_flood": bool(SECURITY_AUTO_LOCK_FLOOD),
                        "security_lock_active": bool(SECURITY_LOCK_ACTIVE),
                    }
                with open(temp, "w", encoding="utf-8") as file:
                    json.dump(payload, file, ensure_ascii=False, separators=(",", ":"))
                os.replace(temp, DATA_FILE)
        except Exception as exc:
            print("Save error:", exc)
    threading.Thread(target=_do_save, daemon=True).start()
    return True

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
            return True
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if self._touch_uid == touch.uid and self._touch_start_pos:
            if abs(touch.x - self._touch_start_pos[0]) > dp(12) or abs(touch.y - self._touch_start_pos[1]) > dp(12):
                self._cancel_hold()
                self._touch_uid = None
                return super().on_touch_move(touch)
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if self._touch_uid == touch.uid:
            self._cancel_hold()
            self._touch_uid = None
            return True
        return super().on_touch_up(touch)

class ConversationCard(RoundedPanel):
    """Conversation row supporting tap and long-press without blocking scroll gestures."""
    def __init__(self, on_tap=None, on_long_press=None, **kwargs):
        super().__init__(**kwargs)
        self.on_tap = on_tap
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
        if self.on_long_press:
            self.on_long_press()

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
            if self._hold_triggered:
                self._hold_triggered = False
                return True
            if self.collide_point(*touch.pos) and self.on_tap:
                self.on_tap()
                return True
        return super().on_touch_up(touch)


class ConversationMenu(ModalView):
    def __init__(self, number, name, on_action, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (0.88, None)
        self.height = dp(245)
        self.background_color = (0, 0, 0, 0.45)
        panel = RoundedPanel(orientation="vertical", padding=dp(16), spacing=dp(10), bg=SURFACE)
        panel.add_widget(Txt(name or number, size=sp(17), bold=True, size_hint_y=None, height=dp(34)))
        panel.add_widget(Txt("عملیات موردنظر را انتخاب کنید.", size=sp(12), color=MUTED, size_hint_y=None, height=dp(26)))
        panel.add_widget(ModernActionButton("حذف گفتگو", lambda *_: self._choose("delete"), height=dp(46)))
        panel.add_widget(ModernActionButton("تخلیه پیام‌ها", lambda *_: self._choose("clear"), height=dp(46)))
        panel.add_widget(ModernActionButton("انصراف", lambda *_: self.dismiss(), height=dp(42)))
        self.number = number
        self.name = name
        self.on_action = on_action
        self.add_widget(panel)

    def _choose(self, action):
        self.dismiss()
        Clock.schedule_once(lambda dt: self.on_action(action, self.number, self.name), 0.1)


class Txt(Label):
    def __init__(self, text="", size=sp(14), color=INK, bold=False, align="right", shorten=True, **kwargs):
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
        self.background_color = (0.96, 0.97, 0.99, 1)
        self.padding = [dp(14), dp(12), dp(14), dp(12)]
        self.multiline = multiline
        self.size_hint_y = None
        self.height = height
        self.halign = "right" if rtl else "left"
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

# -------------------- Custom Message Menu (ModalView) --------------------
class MessageMenu(ModalView):
    def __init__(self, message_obj, phone_number, on_action, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (0.85, None)
        self.height = dp(450)
        self.background_color = (0, 0, 0, 0.5) 
        self.message_obj = message_obj
        self.phone_number = phone_number
        self.on_action = on_action

        layout = RoundedPanel(orientation="vertical", padding=dp(16), spacing=dp(8), bg=SURFACE, radius=dp(16))
        
        layout.add_widget(ModernActionButton("کپی متن پیام 📋", lambda *_: self.do_action("copy"), height=dp(50)))
        star_text = "برداشتن ستاره ⭐" if message_obj.get("starred") else "ستاره دار کردن ⭐"
        layout.add_widget(ModernActionButton(star_text, lambda *_: self.do_action("star"), height=dp(50)))
        
        is_blocked = is_number_blocked(phone_number)
        block_text = "آنبلاک کردن 🔓" if is_blocked else "بلاک کردن 🚫"
        layout.add_widget(ModernActionButton(block_text, lambda *_: self.do_action("block"), height=dp(50)))
        
        layout.add_widget(ModernActionButton("حذف پیام 🗑", lambda *_: self.do_action("delete"), height=dp(50)))
        layout.add_widget(ModernActionButton("اطلاعات پیام ℹ", lambda *_: self.do_action("info"), height=dp(50)))
        layout.add_widget(ModernActionButton("بستن", lambda *_: self.dismiss(), height=dp(45), primary=False))

        self.add_widget(layout)

    def do_action(self, action):
        self.dismiss()
        Clock.schedule_once(lambda dt: self.on_action(action, self.message_obj, self.phone_number), 0.1)

# -------------------- Screens --------------------
class HomeScreen(Screen): pass
class ChatScreen(Screen): pass
class ContactsScreen(Screen): pass
class SettingsScreen(Screen): pass
class SpamScreen(Screen): pass

# -------------------- Main App --------------------
class SmsApp(App):
    def build(self):
        self.title = "پیام‌رسان"
        Window.clearcolor = BG
        # اصلاح کیبورد برای نمایش باکس ارسال بالای کیبورد
        Window.softinput_mode = "below_target"
        try:
            Window.bind(on_keyboard=self.on_keyboard, on_request_close=self.on_request_close)
        except Exception: pass

        load_data()

        self.receiver = None
        self.receiver_started = False
        self.settings_unlocked = False
        self.current_number = ""
        self.current_name = ""
        self.chat_loaded_limit = 100
        self.permission_ready = False
        self.security_lock_modal = None
        self._ding_tone = None
        
        self.screen_manager = ScreenManager(transition=SlideTransition(duration=0.16))
        self.home = HomeScreen(name="home")
        self.chat = ChatScreen(name="chat")
        self.contacts_screen = ContactsScreen(name="contacts")
        self.settings_screen = SettingsScreen(name="settings")
        self.spam_screen = SpamScreen(name="spam")
        
        self.screen_manager.add_widget(self.home)
        self.screen_manager.add_widget(self.chat)
        self.screen_manager.add_widget(self.contacts_screen)
        self.screen_manager.add_widget(self.settings_screen)
        self.screen_manager.add_widget(self.spam_screen)
        
        self.spam_selected_ids = set()
        self.spam_selection_mode = False
        self._select_mode = False
        self._selected_messages = []
        self._conv_search_event = None
        self._contact_search_event = None
        self._contact_name_cache = {}
        self._conversations_dirty = True
        self._spam_dirty = True
        self._spam_cache = []
        self._last_sms_sync_wall = 0.0
        self._build_contact_name_cache()
        
        self.build_home()
        self.build_chat()
        self.build_contacts()
        # اول صفحه تبلیغات ساخته بشه، بعد تنظیمات
        self.build_spam_screen()
        self.build_settings()
        
        Clock.schedule_once(lambda dt: self.refresh_conversations(), 0.1)
        if SECURITY_LOCK_ACTIVE:
            Clock.schedule_once(lambda dt: self.show_security_lock(), 0.7)
        Clock.schedule_once(lambda dt: self.handle_external_send_intent(), 0.9)
        return self.screen_manager

    def play_ding(self):
        """Play one short notification tone for a normal incoming SMS."""
        if platform != "android" or not ANDROID_READY:
            return
        try:
            # When this app is default, the native SMS receiver posts the audible system notification.
            if self.check_default_sms_role():
                return
            ToneGenerator = autoclass("android.media.ToneGenerator")
            self._ding_tone = ToneGenerator(ToneGenerator.STREAM_NOTIFICATION, 75)
            self._ding_tone.startTone(ToneGenerator.TONE_PROP_ACK, 170)
            Clock.schedule_once(lambda dt: self._stop_ding(), 0.28)
        except Exception as exc:
            print("Ding sound unavailable:", exc)

    def _stop_ding(self):
        try:
            if self._ding_tone:
                self._ding_tone.stopTone()
                self._ding_tone.release()
        except Exception:
            pass
        self._ding_tone = None

    def request_default_sms_role(self, *_):
        """Ask Android to make this app the default SMS handler."""
        if platform != "android" or not ANDROID_READY:
            self.set_status("انتخاب برنامه پیامک پیش‌فرض فقط روی اندروید انجام می‌شود.")
            return
        try:
            Build = autoclass("android.os.Build")
            Intent = autoclass("android.content.Intent")
            if int(Build.VERSION.SDK_INT) >= 29:
                RoleManager = autoclass("android.app.role.RoleManager")
                manager = mActivity.getSystemService("role")
                if manager is None or not manager.isRoleAvailable(RoleManager.ROLE_SMS):
                    self.set_status("نقش برنامه پیامک در این دستگاه در دسترس نیست.")
                    return
                if manager.isRoleHeld(RoleManager.ROLE_SMS):
                    self.set_status("این برنامه هم‌اکنون پیامک پیش‌فرض است.")
                    return
                request_intent = manager.createRequestRoleIntent(RoleManager.ROLE_SMS)
                mActivity.startActivityForResult(request_intent, 7341)
            else:
                change_intent = Intent("android.provider.Telephony.ACTION_CHANGE_DEFAULT")
                change_intent.putExtra("package", mActivity.getPackageName())
                mActivity.startActivityForResult(change_intent, 7341)
            self.set_status("درخواست انتخاب پیامک پیش‌فرض باز شد؛ تأیید را در پنجره اندروید بزن.")
        except Exception as exc:
            self.set_status("درخواست پیامک پیش‌فرض ناموفق بود: " + str(exc))

    def handle_external_send_intent(self):
        """Handle sms:/smsto: links launched by other Android apps."""
        if platform != "android" or not ANDROID_READY:
            return
        try:
            intent = mActivity.getIntent()
            if intent is None or str(intent.getAction() or "") != "android.intent.action.SENDTO":
                return
            data = intent.getData()
            address = str(data.getSchemeSpecificPart() or "").strip() if data is not None else ""
            body = intent.getStringExtra("sms_body")
            if not body:
                try:
                    body = intent.getCharSequenceExtra("android.intent.extra.TEXT")
                except Exception:
                    body = ""
            if not address:
                self.manual_number_dialog()
                return
            self.open_chat(address, self.contact_name(address))
            if body:
                self.chat_input.text = str(body)
            self.chat_input.focus = True
        except Exception as exc:
            print("External SENDTO intent error:", exc)

    def check_default_sms_role(self):
        if platform != "android" or not ANDROID_READY:
            return False
        try:
            Build = autoclass("android.os.Build")
            if int(Build.VERSION.SDK_INT) >= 29:
                RoleManager = autoclass("android.app.role.RoleManager")
                manager = mActivity.getSystemService("role")
                return bool(manager and manager.isRoleHeld(RoleManager.ROLE_SMS))
            TelephonySms = autoclass("android.provider.Telephony$Sms")
            return str(TelephonySms.getDefaultSmsPackage(mActivity)) == str(mActivity.getPackageName())
        except Exception as exc:
            print("Default SMS role check error:", exc)
            return False

    def show_security_lock(self):
        """Lock app interaction while continuing to receive and quarantine SMS."""
        global SECURITY_LOCK_ACTIVE
        if not SECURITY_LOCK_ACTIVE or self.security_lock_modal is not None:
            return
        panel = ModalView(size_hint=(0.90, None), height=dp(290), auto_dismiss=False,
                          background_color=(0, 0, 0, 0.55))
        content = RoundedPanel(orientation="vertical", padding=dp(17), spacing=dp(9), bg=SURFACE)
        content.add_widget(Txt("محافظت اضطراری فعال شد", size=sp(19), bold=True, color=RED,
                               align="center", size_hint_y=None, height=dp(42)))
        content.add_widget(Txt("موج پیامک مشکوک شناسایی شد. برنامه برای جلوگیری از تعامل ناخواسته قفل شده است.",
                               size=sp(12), color=INK, align="center", shorten=False,
                               size_hint_y=None, height=dp(58)))
        content.add_widget(Txt("پیام‌های دریافتی حذف نمی‌شوند؛ در دوره محافظت در بخش پیام‌های مشکوک نگهداری می‌شوند.",
                               size=sp(11), color=MUTED, align="center", shorten=False,
                               size_hint_y=None, height=dp(48)))
        password = Field("رمز عبور برنامه برای بازکردن قفل", height=dp(48))
        password.password = True
        content.add_widget(password)
        feedback = Txt("", size=sp(11), color=RED, align="center", size_hint_y=None, height=dp(24))
        content.add_widget(feedback)

        def unlock(*_):
            global SECURITY_LOCK_ACTIVE
            if password.text == APP_PASSWORD:
                SECURITY_LOCK_ACTIVE = False
                save_data()
                panel.dismiss()
                self.security_lock_modal = None
                password.text = ""
                self.set_status("قفل امنیتی با رمز برنامه باز شد.")
            else:
                feedback.text = fa("رمز واردشده صحیح نیست.")
                password.text = ""

        content.add_widget(ModernActionButton("بازکردن قفل امنیتی", unlock, primary=True, height=dp(46)))
        panel.add_widget(content)
        self.security_lock_modal = panel
        panel.bind(on_dismiss=lambda *_: setattr(self, "security_lock_modal", None))
        panel.open()

    def activate_security_lock(self):
        global SECURITY_LOCK_ACTIVE
        if not SECURITY_AUTO_LOCK_FLOOD:
            return
        SECURITY_LOCK_ACTIVE = True
        save_data()
        Clock.schedule_once(lambda dt: self.show_security_lock(), 0.05)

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
        if screen == "home":
            if self._conversations_dirty:
                self.refresh_conversations()
        elif screen == "contacts":
            self.refresh_contacts()
        elif screen == "settings":
            self.refresh_settings_view()

    def on_keyboard(self, window, key, scancode, codepoint, modifiers):
        if key == 27:
            if self.screen_manager.current == "home": return False
            if self.screen_manager.current == "settings": self.settings_unlocked = False
            if self.screen_manager.current == "chat":
                self.current_number = ""; self.current_name = ""
            self.go("home")
            return True
        return False

    def on_request_close(self, *args, **kwargs):
        if self.screen_manager.current != "home":
            if self.screen_manager.current == "settings": self.settings_unlocked = False
            if self.screen_manager.current == "chat":
                self.current_number = ""; self.current_name = ""
            self.go("home")
            return True
        return False

    def _schedule_conv_search(self, *_):
        if self._conv_search_event: self._conv_search_event.cancel()
        self._conv_search_event = Clock.schedule_once(lambda dt: self.refresh_conversations(), 0.22)

    def _schedule_contact_search(self, *_):
        if self._contact_search_event: self._contact_search_event.cancel()
        self._contact_search_event = Clock.schedule_once(lambda dt: self.refresh_contacts(), 0.22)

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
        self.chat_title = Txt("گفتگو", size=sp(17), bold=True)
        self.chat_subtitle = Txt("", size=sp(11), color=MUTED)
        title_box.add_widget(self.chat_title); title_box.add_widget(self.chat_subtitle)
        header.add_widget(title_box)
        root.add_widget(header)
        self.recipient_bar = BoxLayout(orientation="vertical", size_hint_y=None, height=0)
        self.chat_recipient = Field("شماره گیرنده", multiline=False, height=dp(44), rtl=False)
        self.recipient_bar.add_widget(self.chat_recipient)
        root.add_widget(self.recipient_bar)
        self.chat_more_button = ModernActionButton("نمایش پیام‌های قدیمی‌تر", self.load_older_chat_messages, height=dp(38))
        self.chat_more_button.height = 0
        root.add_widget(self.chat_more_button)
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

    def build_spam_screen(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(10)], spacing=dp(9))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("پیام‌های تبلیغاتی", size=sp(20), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("settings"), height=dp(40), size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        self.spam_status = Txt("پیام‌های تبلیغاتی و مشکوک؛ تشخیص محلی است و دریافت شبکه‌ای را متوقف نمی‌کند.", size=sp(10), color=MUTED, size_hint_y=None, height=dp(30))
        root.add_widget(self.spam_status)
        actions = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        actions.add_widget(ModernActionButton("انتخاب", self.toggle_spam_selection))
        actions.add_widget(ModernActionButton("حذف", self.delete_selected_spam))
        actions.add_widget(ModernActionButton("ذخیره", self.save_spam_changes, primary=True))
        root.add_widget(actions)
        scroll, self.spam_list = self.make_scroll_list()
        root.add_widget(scroll)
        self.spam_screen.add_widget(root)

    def refresh_spam_view(self):
        if not hasattr(self, "spam_list"): return
        expired = cleanup_old_spam()
        if expired:
            save_data()
            self._spam_dirty = True
            self._conversations_dirty = True
        self.spam_list.clear_widgets()
        self._cancel_batched_render("_spam_render_event")
        if self._spam_dirty:
            spam_messages = []
            with _DATA_LOCK:
                blocked = set(BLOCKED_NUMBERS)
                deleted = set(DELETED_SPAM_IDS)
                for item in MESSAGES:
                    if not item.get("spam", False): continue
                    raw_num = str(item.get("sender") or item.get("address", "")).strip()
                    num = canonical_phone(raw_num) or raw_num
                    if num in blocked: continue
                    if message_id(item) in deleted: continue
                    spam_messages.append(item)
            spam_messages.sort(key=lambda x: int(x.get("time", 0) or 0), reverse=True)
            self._spam_cache = spam_messages
            self._spam_dirty = False
        spam_messages = list(self._spam_cache)
        if not spam_messages:
            self.spam_status.text = "پیام تبلیغاتی جدیدی وجود ندارد."
            self.spam_list.add_widget(EmptyState("صندوق تبلیغات خالی است", "پیام‌های شناسایی‌شده در این قسمت نمایش داده می‌شوند.", size_hint_y=None, height=dp(180)))
            return
        self.spam_status.text = f"{len(spam_messages)} پیام تبلیغاتی"
        def make_spam_row(item):
            mid = message_id(item)
            selected = mid in self.spam_selected_ids
            row = RoundedPanel(orientation="vertical", size_hint_y=None, height=dp(110), padding=[dp(12), dp(8)], spacing=dp(4), bg=PALE_BLUE if selected else SURFACE)
            row.add_widget(Txt(("☑ " if selected else "☐ ") + str(item.get("sender") or item.get("address", "")), size=sp(13), bold=True, color=PRIMARY))
            row.add_widget(Txt(str(item.get("body", "")), size=sp(12), color=INK))
            reason = "، ".join(item.get("security_reason", [])) if isinstance(item.get("security_reason"), list) else ""
            if reason:
                row.add_widget(Txt("هشدار: " + reason, size=sp(10), color=RED))
            row.add_widget(Txt(format_time(item.get("time", 0)), size=sp(9), color=MUTED))
            row.bind(on_touch_up=lambda obj, touch, msg_id=mid: self._spam_row_touched(obj, touch, msg_id))
            return row
        self._render_items_in_batches(self.spam_list, spam_messages, make_spam_row, "_spam_render_event")

    def _spam_row_touched(self, obj, touch, msg_id):
        if not obj.collide_point(*touch.pos): return False
        if self.spam_selection_mode:
            if msg_id in self.spam_selected_ids: self.spam_selected_ids.remove(msg_id)
            else: self.spam_selected_ids.add(msg_id)
            self.refresh_spam_view()
            return True
        return False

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
        self._spam_dirty = True
        self._conversations_dirty = True
        self.refresh_spam_view()
        save_data()
        self.spam_status.text = "پیام‌های انتخاب‌شده حذف شدند."

    def save_spam_changes(self, *_):
        if save_data():
            self.spam_status.text = "تغییرات با موفقیت ذخیره شدند."
            self.refresh_spam_view()
        else:
            self.spam_status.text = "ذخیره اطلاعات ناموفق بود."

    def _cancel_batched_render(self, event_name):
        event = getattr(self, event_name, None)
        if event is not None:
            try: event.cancel()
            except Exception: pass
        setattr(self, event_name, None)
        generation_name = event_name + "_generation"
        setattr(self, generation_name, getattr(self, generation_name, 0) + 1)

    def _render_items_in_batches(self, container, items, builder, event_name, after=None, batch_size=25):
        """Build long lists over several frames instead of freezing the UI."""
        old_event = getattr(self, event_name, None)
        if old_event is not None:
            try: old_event.cancel()
            except Exception: pass
        generation_name = event_name + "_generation"
        generation = getattr(self, generation_name, 0) + 1
        setattr(self, generation_name, generation)
        index = [0]
        def render_batch(_dt):
            if getattr(self, generation_name, None) != generation:
                return False
            stop = min(index[0] + batch_size, len(items))
            while index[0] < stop:
                try:
                    widget = builder(items[index[0]])
                    if widget is not None:
                        container.add_widget(widget)
                except Exception as exc:
                    print("List item render error:", exc)
                index[0] += 1
            if index[0] < len(items):
                setattr(self, event_name, Clock.schedule_once(render_batch, 0))
            else:
                setattr(self, event_name, None)
                if after:
                    after()
            return False
        setattr(self, event_name, Clock.schedule_once(render_batch, 0))

    def all_conversations(self):
        """Build the conversation list in one pass; avoid sorting every thread."""
        grouped = {}
        with _DATA_LOCK:
            blocked = set(BLOCKED_NUMBERS)
            deleted = set(DELETED_SPAM_IDS)
            for item in MESSAGES:
                number_raw = str(item.get("sender") or item.get("address") or "").strip()
                if not number_raw:
                    continue
                key = canonical_phone(number_raw) or number_raw
                if key in blocked or item.get("spam", False) or message_id(item) in deleted:
                    continue
                stamp = int(item.get("time", 0) or 0)
                current = grouped.get(key)
                if current is None or stamp >= current[0]:
                    grouped[key] = (stamp, number_raw, item)
        result = []
        for key, (stamp, number_raw, last_item) in grouped.items():
            name = self._contact_name_cache.get(key, number_raw)
            result.append({"number": number_raw, "name": name, "last": last_item, "empty": False})
        with _DATA_LOCK:
            empty_snapshot = dict(EMPTY_CONVERSATIONS)
        for key, info in empty_snapshot.items():
            if key in grouped or key in blocked:
                continue
            number_raw = str(info.get("number") or key)
            name = str(info.get("name") or self._contact_name_cache.get(key, number_raw))
            result.append({"number": number_raw, "name": name, "last": {"body": "", "time": 0, "type": "received"}, "empty": True})
        result.sort(key=lambda c: int(c["last"].get("time", 0) or 0), reverse=True)
        return result

    def contact_name(self, number):
        target = canonical_phone(number)
        return self._contact_name_cache.get(target, number)

    def refresh_conversations(self, *_):
        if not hasattr(self, "conversation_list"):
            return
        self._conversations_dirty = False
        self.conversation_list.clear_widgets()
        self._cancel_batched_render("_conversation_render_event")
        query = self.conversation_search.text.strip().lower() if hasattr(self, "conversation_search") else ""
        conversations = self.all_conversations()
        if query:
            conversations = [c for c in conversations if query in c["name"].lower() or query in c["number"].lower()]
        if not conversations:
            self.conversation_list.add_widget(EmptyState("هنوز گفتگویی ندارید", "از دکمه پیام جدید، مخاطب یا شماره‌ای را انتخاب کنید.", size_hint_y=None, height=dp(260)))
            return
        def make_card(conv):
            last = conv["last"]
            body = str(last.get("body", ""))
            direction = "شما: " if last.get("type") == "sent" else ""
            preview = "پیام‌ها تخلیه شده‌اند" if conv.get("empty") else (direction + body)
            card = ConversationCard(
                on_tap=lambda n=conv["number"], nm=conv["name"]: self.open_chat(n, nm),
                on_long_press=lambda n=conv["number"], nm=conv["name"]: self.show_conversation_menu(n, nm),
                orientation="horizontal", size_hint_y=None, height=dp(78),
                padding=[dp(12), dp(8)], spacing=dp(10), bg=SURFACE
            )
            avatar = RoundedPanel(orientation="vertical", size_hint_x=None, width=dp(48), bg=PALE_BLUE, radius=dp(24))
            avatar.add_widget(Txt((conv["name"][:1] or "؟"), size=sp(18), bold=True, color=PRIMARY, align="center", shorten=False))
            card.add_widget(avatar)
            info = BoxLayout(orientation="vertical", spacing=dp(3))
            info.add_widget(Txt(conv["name"], size=sp(14), bold=True))
            info.add_widget(Txt(preview, size=sp(11), color=MUTED))
            card.add_widget(info)
            card.add_widget(Txt(format_time(last.get("time", 0)), size=sp(10), color=MUTED, align="center", shorten=False, size_hint_x=None, width=dp(44)))
            return card
        self._render_items_in_batches(self.conversation_list, conversations, make_card, "_conversation_render_event")

    def show_conversation_menu(self, number, name):
        menu = ConversationMenu(number, name, self.handle_conversation_action)
        menu.open()

    def handle_conversation_action(self, action, number, name):
        key = canonical_phone(number) or str(number).strip()
        if not key:
            self.set_status("شماره گفتگو معتبر نیست.")
            return
        if action == "delete":
            # Delete the entire local thread and do not alter the blocked-number list.
            with _DATA_LOCK:
                removed = [m for m in MESSAGES if (canonical_phone(m.get("sender") or m.get("address")) or str(m.get("sender") or m.get("address") or "").strip()) == key]
                for old_item in removed:
                    DELETED_SPAM_IDS.add(message_id(old_item))
                MESSAGES[:] = [m for m in MESSAGES if m not in removed]
                EMPTY_CONVERSATIONS.pop(key, None)
            save_data()
            self.set_status("گفتگو حذف شد؛ شماره از فهرست بلاک تغییر نکرد.")
        elif action == "clear":
            # Remove its messages but preserve an empty conversation row.
            with _DATA_LOCK:
                removed = [m for m in MESSAGES if (canonical_phone(m.get("sender") or m.get("address")) or str(m.get("sender") or m.get("address") or "").strip()) == key]
                for old_item in removed:
                    DELETED_SPAM_IDS.add(message_id(old_item))
                MESSAGES[:] = [m for m in MESSAGES if m not in removed]
                EMPTY_CONVERSATIONS[key] = {"number": str(number), "name": str(name or number)}
            save_data()
            self.set_status("پیام‌های گفتگو تخلیه شدند؛ خود گفتگو باقی ماند.")
        self._conversations_dirty = True
        if canonical_phone(self.current_number) == canonical_phone(number):
            self.refresh_chat_messages()
        self.refresh_conversations()

    def open_chat(self, number, name=None):
        self.chat_loaded_limit = 100
        self.current_number = str(number)
        self.current_name = name or self.contact_name(number)
        self.recipient_bar.height = 0
        self.chat_recipient.text = ""
        self.chat_input.hint_text = fa("نوشتن پیام…")
        self.chat_title.text = fa(self.current_name)
        self.chat_subtitle.text = fa(self.current_number)
        self.chat_input.text = ""
        self.refresh_chat_messages()
        self.screen_manager.current = "chat"

    def refresh_chat_messages(self):
        if not hasattr(self, "chat_messages"):
            return
        if hasattr(self, "chat_more_button"):
            self.chat_more_button.height = 0
        self.chat_messages.clear_widgets()
        target = canonical_phone(self.current_number)
        if is_number_blocked(target):
            self.chat_messages.add_widget(EmptyState("این گفتگو در دسترس نیست", "این شماره مسدود شده است.", size_hint_y=None, height=dp(220)))
            return
        items = []
        with _DATA_LOCK:
            blocked = set(BLOCKED_NUMBERS)
            deleted = set(DELETED_SPAM_IDS)
            for msg in MESSAGES:
                number = canonical_phone(msg.get("sender") or msg.get("address"))
                if number != target or number in blocked:
                    continue
                if msg.get("spam", False) or message_id(msg) in deleted:
                    continue
                items.append(msg)
        items.sort(key=lambda item: int(item.get("time", 0) or 0))
        total_items = len(items)
        limit = max(100, int(getattr(self, "chat_loaded_limit", 100)))
        if total_items > limit:
            items = items[-limit:]
            self.chat_more_button.height = dp(38)
            self.chat_more_button.text = fa(f"نمایش {min(100, total_items - limit)} پیام قدیمی‌تر")
        else:
            self.chat_more_button.height = 0
        if not items:
            self.chat_messages.add_widget(EmptyState("شروع گفتگو", "اولین پیام این گفتگو را بنویسید.", size_hint_y=None, height=dp(220)))
            return
        for item in items:
            outgoing = item.get("type") == "sent"
            body_text = str(item.get("body", ""))
            line_count = max(1, (len(body_text) // 38) + 1)
            bubble_height = dp(20) + min(line_count, 6) * dp(20)
            row = BoxLayout(orientation="horizontal", size_hint_y=None, height=bubble_height + dp(12), padding=[dp(2), dp(2)])
            bubble = MessageBubble(orientation="vertical", size_hint=(0.82, None), height=bubble_height, padding=[dp(12), dp(6)], bg=PALE_BLUE if outgoing else SURFACE, radius=dp(16), on_long_press=lambda item=item: self.show_message_menu(item))
            if item.get("starred", False):
                bubble.add_widget(Txt("⭐ ستاره‌دار", size=sp(9), color=PRIMARY, shorten=False, size_hint_y=None, height=dp(15)))
            bubble.add_widget(Txt(body_text, size=sp(13), color=INK, shorten=False, size_hint_y=1))
            bubble.add_widget(Txt(format_time(item.get("time", 0)), size=sp(9), color=MUTED, align="left" if outgoing else "right", shorten=False, size_hint_y=None, height=dp(15)))
            if outgoing:
                row.add_widget(Widget(size_hint_x=0.18))
                row.add_widget(bubble)
            else:
                row.add_widget(bubble)
                row.add_widget(Widget(size_hint_x=0.18))
            self.chat_messages.add_widget(row)
        Clock.schedule_once(lambda dt: setattr(self.chat_scroll, "scroll_y", 0), 0)

    def load_older_chat_messages(self, *_):
        self.chat_loaded_limit = int(getattr(self, "chat_loaded_limit", 100)) + 100
        self.refresh_chat_messages()

    def show_message_menu(self, item):
        phone = item.get("sender") or item.get("address", "")
        menu = MessageMenu(item, phone, self.handle_menu_action)
        menu.open()

    def handle_menu_action(self, action, item, phone):
        if action == "copy":
            Clipboard.copy(str(item.get("body", "")))
            self.set_status("کپی شد.")
        elif action == "star":
            item["starred"] = not item.get("starred", False)
            save_data()
            self.refresh_chat_messages()
            self.set_status("ستاره پیام به‌روزرسانی شد." if item["starred"] else "ستاره پیام برداشته شد.")
        elif action == "block":
            canon = canonical_phone(phone)
            if not canon:
                self.set_status("این فرستنده شماره تلفن معتبر ندارد و از فهرست بلاک شماره‌ها پشتیبانی نمی‌کند.")
                return
            with _DATA_LOCK:
                if canon in BLOCKED_NUMBERS:
                    BLOCKED_NUMBERS.remove(canon)
                    status = "مسدودی شماره برداشته شد."
                else:
                    BLOCKED_NUMBERS.add(canon)
                    status = "شماره به فهرست مسدودها اضافه شد."
            save_data()
            self._conversations_dirty = True
            self._spam_dirty = True
            self.refresh_chat_messages()
            self.refresh_conversations()
            self.set_status(status)
        elif action == "delete":
            with _DATA_LOCK:
                MESSAGES[:] = [m for m in MESSAGES if m is not item]
            save_data()
            self._conversations_dirty = True
            self._spam_dirty = True
            self.refresh_chat_messages()
        elif action == "info":
            self.set_status(f"فرستنده: {phone} | زمان: {format_time(item.get('time', 0))}")

    def open_contacts(self, *_):
        self.go("contacts")

    def refresh_contacts(self, *_):
        if not hasattr(self, "contacts_list"):
            return
        self.contacts_list.clear_widgets()
        self._cancel_batched_render("_contact_render_event")
        query = self.contact_search.text.strip().lower() if hasattr(self, "contact_search") else ""
        contacts = list(CONTACTS)
        if query:
            contacts = [c for c in contacts if query in c.get("name", "").lower() or query in c.get("number", "").lower()]
        if not contacts:
            self.contacts_list.add_widget(EmptyState("مخاطبی پیدا نشد", "مجوز مخاطبین را بررسی کنید یا شماره را دستی وارد کنید.", size_hint_y=None, height=dp(240)))
            self.contacts_list.add_widget(ModernActionButton("ارسال به شماره دلخواه", self.manual_number_dialog, primary=True))
            return
        def make_contact(contact):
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
            return row
        self._render_items_in_batches(
            self.contacts_list, contacts, make_contact, "_contact_render_event",
            after=lambda: self.contacts_list.add_widget(ModernActionButton("ارسال به شماره دلخواه", self.manual_number_dialog, primary=False))
        )

    def manual_number_dialog(self, *_):
        self.chat_loaded_limit = 100
        self.current_number = ""; self.current_name = "شماره جدید"
        self.recipient_bar.height = dp(50); self.chat_recipient.text = ""
        self.chat_title.text = fa("شماره جدید"); self.chat_subtitle.text = ""
        self.chat_messages.clear_widgets()
        if hasattr(self, "chat_more_button"):
            self.chat_more_button.height = 0
        self.chat_messages.add_widget(EmptyState("شروع گفتگو", "شماره تلفن را در کادر بالا وارد کنید.", size_hint_y=None, height=dp(220)))
        self.screen_manager.current = "chat"
        self.chat_input.hint_text = fa("شماره تلفن را وارد کنید و پیام خود را بنویسید")

    def refresh_settings_view(self):
        if not hasattr(self, "settings_content"): return
        self.settings_content.clear_widgets()
        self.settings_status = Txt("", size=sp(11), color=GREEN, size_hint_y=None, height=dp(26))
        self.settings_content.add_widget(self.settings_status)
        self.settings_content.add_widget(ModernActionButton("انتخاب به‌عنوان پیامک پیش‌فرض اندروید", self.request_default_sms_role, primary=True))
        if not self.settings_unlocked:
            self.settings_content.add_widget(Txt("برای مدیریت فیلتر پیامک، رمز عبور را وارد کنید.", size=sp(13), color=MUTED, size_hint_y=None, height=dp(42)))
            self.password_input = Field("رمز عبور", height=dp(48))
            self.password_input.password = True
            self.settings_content.add_widget(self.password_input)
            self.settings_content.add_widget(ModernActionButton("ورود به تنظیمات", self.unlock_settings, primary=True))
            self.settings_content.add_widget(Widget())
            self.settings_content.add_widget(Txt("نسخه ۲٫۰  •  پیام‌رسان هوشمند", size=sp(10), color=MUTED, align="center", shorten=False, size_hint_y=None, height=dp(28)))
            return
        self.settings_content.add_widget(Txt("محافظت امنیتی پیامک", size=sp(16), bold=True, size_hint_y=None, height=dp(34)))
        self.security_status = Txt("تشخیص پیام‌های پرتعداد و لینک‌های مشکوک فعال است.", size=sp(11), color=MUTED, size_hint_y=None, height=dp(34))
        self.settings_content.add_widget(self.security_status)
        auto_block_label = "خاموش کردن مسدودسازی خودکار موج پیام" if SECURITY_AUTO_BLOCK_FLOOD else "فعال‌کردن مسدودسازی خودکار موج پیام"
        self.security_auto_block_button = ModernActionButton(auto_block_label, self.toggle_security_auto_block)
        self.settings_content.add_widget(self.security_auto_block_button)
        lock_label = "خاموش کردن قفل خودکار هنگام موج پیام" if SECURITY_AUTO_LOCK_FLOOD else "فعال‌کردن قفل خودکار هنگام موج پیام"
        self.security_auto_lock_button = ModernActionButton(lock_label, self.toggle_security_auto_lock)
        self.settings_content.add_widget(self.security_auto_lock_button)
        self.settings_content.add_widget(ModernActionButton("پیام‌های تبلیغاتی و مشکوک", self.open_spam_screen, primary=True))
        self.settings_content.add_widget(ModernActionButton("مدیریت شماره‌های مسدود", self.open_blocked_numbers))
        self.settings_content.add_widget(Txt("مدیریت کلمات تبلیغاتی", size=sp(16), bold=True, size_hint_y=None, height=dp(34)))
        self.keyword_input = Field("کلمه یا عبارت جدید", height=dp(46))
        self.settings_content.add_widget(self.keyword_input)
        self.settings_content.add_widget(ModernActionButton("＋ افزودن کلمه", self.add_keyword, primary=True))
        scroll, self.keyword_list = self.make_scroll_list()
        self.settings_content.add_widget(scroll)
        self.settings_content.add_widget(ModernActionButton("تغییر رمز عبور", self.open_change_password))
        self.settings_content.add_widget(ModernActionButton("قفل کردن تنظیمات", self.lock_settings))
        self.refresh_keywords()

    def toggle_security_auto_block(self, *_):
        global SECURITY_AUTO_BLOCK_FLOOD
        SECURITY_AUTO_BLOCK_FLOOD = not SECURITY_AUTO_BLOCK_FLOOD
        save_data()
        if hasattr(self, "security_auto_block_button"):
            self.security_auto_block_button.text = fa(
                "خاموش کردن مسدودسازی خودکار موج پیام" if SECURITY_AUTO_BLOCK_FLOOD
                else "فعال‌کردن مسدودسازی خودکار موج پیام"
            )
        if hasattr(self, "security_status"):
            self.security_status.text = fa(
                "فرستنده‌های دارای موج پیام، به‌صورت محلی مسدود می‌شوند؛ پیامک شبکه متوقف نمی‌شود."
                if SECURITY_AUTO_BLOCK_FLOOD else
                "موج پیام شناسایی و علامت‌گذاری می‌شود؛ مسدودسازی خودکار خاموش است."
            )
        self.set_status("تنظیم محافظت در برابر موج پیام ذخیره شد.")

    def toggle_security_auto_lock(self, *_):
        global SECURITY_AUTO_LOCK_FLOOD
        SECURITY_AUTO_LOCK_FLOOD = not SECURITY_AUTO_LOCK_FLOOD
        save_data()
        if hasattr(self, "security_auto_lock_button"):
            self.security_auto_lock_button.text = fa(
                "خاموش کردن قفل خودکار هنگام موج پیام" if SECURITY_AUTO_LOCK_FLOOD
                else "فعال‌کردن قفل خودکار هنگام موج پیام"
            )
        self.set_status("تنظیم قفل اضطراری ذخیره شد.")

    def open_blocked_numbers(self, *_):
        if not self.settings_unlocked:
            self.set_status("ابتدا وارد تنظیمات شوید.")
            return
        panel = ModalView(size_hint=(0.92, 0.82), auto_dismiss=True)
        layout = RoundedPanel(orientation="vertical", padding=dp(14), spacing=dp(8), bg=SURFACE)
        layout.add_widget(Txt("شماره‌های مسدود", size=sp(18), bold=True, size_hint_y=None, height=dp(36)))
        scroll, content = self.make_scroll_list()
        layout.add_widget(scroll)
        def redraw():
            content.clear_widgets()
            with _DATA_LOCK:
                numbers = sorted(BLOCKED_NUMBERS)
            if not numbers:
                content.add_widget(EmptyState("فهرست خالی است", "هنوز شماره‌ای مسدود نشده است.", size_hint_y=None, height=dp(150)))
                return
            for number in numbers:
                row = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(52), padding=[dp(10), dp(5)], spacing=dp(8), bg=PALE_BLUE)
                row.add_widget(Txt(number, size=sp(13), shorten=False))
                row.add_widget(ModernActionButton("رفع بلاک", lambda *_args, n=number: unblock(n), height=dp(38), size_hint_x=None, width=dp(92)))
                content.add_widget(row)
        def unblock(number):
            with _DATA_LOCK:
                BLOCKED_NUMBERS.discard(number)
            save_data()
            self._conversations_dirty = True
            self._spam_dirty = True
            if self.screen_manager.current == "home":
                self.refresh_conversations()
            redraw()
            self.set_status("مسدودی شماره برداشته شد.")
        layout.add_widget(ModernActionButton("بستن", lambda *_: panel.dismiss(), height=dp(42)))
        panel.add_widget(layout)
        redraw()
        panel.open()

    def unlock_settings(self, *_):
        if self.password_input.text != APP_PASSWORD:
            self.set_status("رمز عبور اشتباه است.")
            self.password_input.text = ""
            return
        self.settings_unlocked = True
        self.refresh_settings_view()

    def refresh_keywords(self):
        if not hasattr(self, "keyword_list"): return
        self.keyword_list.clear_widgets()
        for word in SPAM_KEYWORDS:
            row = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(46), padding=[dp(10), dp(4)], spacing=dp(8), bg=SURFACE)
            row.add_widget(Txt(word, size=sp(12)))
            row.add_widget(ModernActionButton("حذف", lambda *_args, w=word: self.remove_keyword(w), height=dp(34), size_hint_x=None, width=dp(62)))
            self.keyword_list.add_widget(row)

    def add_keyword(self, *_):
        if not hasattr(self, "keyword_input"): return
        word = self.keyword_input.text.strip()
        if not word: self.set_status("ابتدا یک کلمه وارد کنید."); return
        if word in SPAM_KEYWORDS: self.set_status("این کلمه قبلاً ثبت شده است."); return
        SPAM_KEYWORDS.append(word)
        if not save_data(): SPAM_KEYWORDS.remove(word); self.set_status("ذخیره کلمه ناموفق بود."); return
        self.keyword_input.text = ""; self.refresh_keywords(); self.set_status("کلمه با موفقیت اضافه شد.")

    def remove_keyword(self, word):
        if word not in SPAM_KEYWORDS: return
        index = SPAM_KEYWORDS.index(word)
        SPAM_KEYWORDS.pop(index)
        if not save_data(): SPAM_KEYWORDS.insert(index, word); self.refresh_keywords(); self.set_status("حذف کلمه ذخیره نشد."); return
        self.refresh_keywords(); self.set_status("کلمه با موفقیت حذف شد.")

    def open_change_password(self, *_):
        if not self.settings_unlocked:
            self.set_status("ابتدا وارد تنظیمات شوید.")
            return
        panel = ModalView(size_hint=(0.9, None), height=dp(330), auto_dismiss=True)
        layout = RoundedPanel(orientation="vertical", padding=dp(16), spacing=dp(10), bg=SURFACE)
        layout.add_widget(Txt("تغییر رمز عبور", size=sp(18), bold=True, size_hint_y=None, height=dp(34)))
        old_field = Field("رمز فعلی", height=dp(44)); old_field.password = True
        new_field = Field("رمز جدید", height=dp(44)); new_field.password = True
        confirm_field = Field("تکرار رمز جدید", height=dp(44)); confirm_field.password = True
        layout.add_widget(old_field); layout.add_widget(new_field); layout.add_widget(confirm_field)
        status = Txt("", size=sp(11), color=RED, size_hint_y=None, height=dp(22))
        layout.add_widget(status)
        def save_password(*_):
            global APP_PASSWORD
            if old_field.text != APP_PASSWORD:
                status.text = fa("رمز فعلی صحیح نیست.")
                return
            if len(new_field.text) < 4:
                status.text = fa("رمز جدید باید حداقل ۴ نویسه باشد.")
                return
            if new_field.text != confirm_field.text:
                status.text = fa("تکرار رمز با رمز جدید یکسان نیست.")
                return
            previous = APP_PASSWORD
            APP_PASSWORD = new_field.text
            if not save_data():
                APP_PASSWORD = previous
                status.text = fa("ذخیره رمز انجام نشد.")
                return
            panel.dismiss()
            self.set_status("رمز عبور با موفقیت تغییر کرد.")
        buttons = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        buttons.add_widget(ModernActionButton("ذخیره رمز", save_password, primary=True))
        buttons.add_widget(ModernActionButton("انصراف", lambda *_: panel.dismiss()))
        layout.add_widget(buttons)
        panel.add_widget(layout)
        panel.open()

    def lock_settings(self, *_):
        self.settings_unlocked = False
        self.refresh_settings_view()

    def insert_sent_sms_provider(self, number, body, timestamp_ms):
        """Store outgoing SMS in Android's provider when this app is the default handler."""
        try:
            if not self.check_default_sms_role():
                return False
            ContentValues = autoclass("android.content.ContentValues")
            Uri = autoclass("android.net.Uri")
            values = ContentValues()
            values.put("address", str(number))
            values.put("body", str(body))
            values.put("date", int(timestamp_ms))
            values.put("read", 1)
            values.put("seen", 1)
            values.put("type", 2)  # Telephony.Sms.MESSAGE_TYPE_SENT
            values.put("status", -1)
            mActivity.getContentResolver().insert(Uri.parse("content://sms/sent"), values)
            return True
        except Exception as exc:
            print("Sent SMS provider insert failed:", exc)
            return False

    def send_from_chat(self, *_):
        if SECURITY_LOCK_ACTIVE:
            self.set_status("قفل امنیتی فعال است؛ تا بازکردن قفل امکان ارسال پیام وجود ندارد.")
            return
        message = self.chat_input.text.strip()
        raw_number = self.current_number.strip() or self.chat_recipient.text.strip()
        if not raw_number: self.set_status("شماره گیرنده را وارد کنید."); self.chat_recipient.focus = True; return
        if not message: self.set_status("متن پیام را بنویسید."); return
        if platform != "android" or not ANDROID_READY: self.set_status("ارسال پیامک فقط در نسخه اندروید فعال است."); return
        
        number = canonical_phone(raw_number) or raw_number
        new_item = {"sender": number, "body": message, "time": int(time.time() * 1000), "type": "sent"}
        with _DATA_LOCK:
            MESSAGES.append(new_item)
            EMPTY_CONVERSATIONS.pop(canonical_phone(number) or str(number), None)
        self._conversations_dirty = True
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
            self.insert_sent_sms_provider(number, message, int(new_item["time"]))
            
            self.current_number = number; self.current_name = self.contact_name(number)
            self.recipient_bar.height = 0; self.chat_title.text = fa(self.current_name)
            self.chat_subtitle.text = fa(number); self.chat_recipient.text = ""
            self.chat_input.text = ""; self.chat_input.hint_text = fa("نوشتن پیام…")
            self.refresh_chat_messages(); self.set_status("پیام ارسال شد.")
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
        self._conversations_dirty = True
        self.refresh_contacts()
        if self.screen_manager.current == "home": self.refresh_conversations()

    def load_sms_android(self):
        """Initial full import, then incremental SMS sync on resume."""
        global SMS_SYNC_TIME
        cursor = None
        try:
            from jnius import autoclass
            Uri = autoclass("android.net.Uri")
            uri = Uri.parse("content://sms")
            resolver = mActivity.getContentResolver()
            with _DATA_LOCK:
                sync_before = int(SMS_SYNC_TIME or 0)
                existing_messages = list(MESSAGES)
                deleted_snapshot = set(DELETED_SPAM_IDS)
                blocked_snapshot = set(BLOCKED_NUMBERS)
                keywords_lower = [str(w).lower() for w in SPAM_KEYWORDS if w]
            # Keep a small overlap so messages written at the sync boundary are not missed.
            if sync_before > 0:
                selection = "date > %d" % max(0, sync_before - 5000)
            else:
                selection = None
            cursor = resolver.query(uri, ["address", "body", "date", "type"], selection, None, "date ASC")
            existing_keys = set()
            for item in existing_messages:
                existing_keys.add((canonical_phone(item.get("sender") or item.get("address")), str(item.get("body", "")), int(item.get("time", 0) or 0)))
            additions = []
            max_seen = sync_before
            provider_flood_detected = False
            if cursor:
                address_col = cursor.getColumnIndex("address")
                body_col = cursor.getColumnIndex("body")
                date_col = cursor.getColumnIndex("date")
                type_col = cursor.getColumnIndex("type")
                while cursor.moveToNext():
                    address_raw = cursor.getString(address_col) if address_col >= 0 else None
                    body_raw = cursor.getString(body_col) if body_col >= 0 else None
                    if address_raw is None or body_raw is None:
                        continue
                    address = str(address_raw).strip()
                    body = str(body_raw).strip()
                    if not address or not body:
                        continue
                    date = int(cursor.getLong(date_col)) if date_col >= 0 else 0
                    max_seen = max(max_seen, date)
                    kind = int(cursor.getInt(type_col)) if type_col >= 0 else 1
                    canon_addr = canonical_phone(address) or address
                    if canon_addr in blocked_snapshot:
                        continue
                    key = (canon_addr, body, date)
                    if key in existing_keys:
                        continue
                    is_sent = kind in (2, 4, 5, 6)
                    item = {"sender": canon_addr, "body": body, "time": date, "type": "sent" if is_sent else "received"}
                    item["spam"] = False
                    item["security_reason"] = []
                    if kind == 1:
                        risk_history = existing_messages + additions
                        flagged, reasons, _flood = analyze_sms_security(canon_addr, body, date, risk_history, keywords_lower)
                        provider_flood_detected = provider_flood_detected or bool(_flood)
                        if SECURITY_LOCK_ACTIVE:
                            flagged = True
                            reasons = list(reasons) + ["دریافت در دوره قفل امنیتی"]
                        item["spam"] = bool(flagged)
                        item["security_reason"] = reasons
                    if message_id(item) in deleted_snapshot:
                        continue
                    additions.append(item)
                    existing_keys.add(key)
            if additions:
                with _DATA_LOCK:
                    current_ids = set(message_id(m) for m in MESSAGES)
                    for item in additions:
                        mid = message_id(item)
                        if mid not in current_ids:
                            MESSAGES.append(item)
                            current_ids.add(mid)
                        thread_key = canonical_phone(item.get("sender") or item.get("address")) or str(item.get("sender") or item.get("address") or "").strip()
                        EMPTY_CONVERSATIONS.pop(thread_key, None)
            with _DATA_LOCK:
                if max_seen > SMS_SYNC_TIME:
                    SMS_SYNC_TIME = max_seen
                MESSAGES.sort(key=lambda x: int(x.get("time", 0) or 0))
            if additions or max_seen > sync_before:
                save_data()
            if additions:
                self._conversations_dirty = True
                if any(item.get("spam", False) for item in additions):
                    self._spam_dirty = True
                if self.screen_manager.current == "home":
                    Clock.schedule_once(lambda dt: self.refresh_conversations(), 0)
                if self.screen_manager.current == "spam" and self._spam_dirty:
                    Clock.schedule_once(lambda dt: self.refresh_spam_view(), 0)
                if self.screen_manager.current == "chat" and self.current_number:
                    Clock.schedule_once(lambda dt: self.refresh_chat_messages(), 0)
            if provider_flood_detected and SECURITY_AUTO_LOCK_FLOOD:
                Clock.schedule_once(lambda dt: self.activate_security_lock(), 0)
        except Exception as exc:
            print("SMS provider query error:", exc)
            Clock.schedule_once(lambda dt, e=str(exc): self.set_status("همگام‌سازی پیامک ناموفق بود: " + e), 0)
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
                if hasattr(Permission, "POST_NOTIFICATIONS"): required.append(Permission.POST_NOTIFICATIONS)
            except Exception: pass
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
        if self.check_default_sms_role():
            self.set_status("مجوزها تأیید شدند؛ برنامه پیامک پیش‌فرض است. در حال همگام‌سازی…")
        else:
            self.set_status("مجوزها تأیید شدند؛ برای انتخاب پیش‌فرض به تنظیمات بروید.")
        
        threading.Thread(target=self.load_contacts_android, daemon=True).start()
        self._last_sms_sync_wall = time.time()
        threading.Thread(target=self.load_sms_android, daemon=True).start()
        
        Clock.schedule_once(lambda dt: self.start_receiver(), 2.0)

    def start_receiver(self):
        if not ANDROID_READY or self.receiver_started: return
        try:
            self.receiver = BroadcastReceiver(self.on_sms_received, actions=[
                "android.provider.Telephony.SMS_RECEIVED",
                "ir.mostafa.smsmessenger.SMS_RECEIVED_LOCAL",
            ])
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
            try:
                action = str(intent.getAction() or "")
            except Exception:
                action = ""
            if action == "ir.mostafa.smsmessenger.SMS_RECEIVED_LOCAL":
                sender = str(extras.getString("sender") or "").strip()
                body = str(extras.getString("body") or "").strip()
                timestamp = int(extras.getLong("timestamp"))
                if sender and body:
                    self._handle_incoming_sms([(sender, body, timestamp)])
                return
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
                    body = str(sms.getMessageBody() or "").strip()
                    sender = str(sms.getOriginatingAddress() or "ناشناس").strip()
                    if not body: continue
                    timestamp = int(sms.getTimestampMillis())
                    parsed.append((sender, body, timestamp))
                except Exception as exc: print("SMS PDU parse error:", exc)
            if parsed: Clock.schedule_once(lambda dt, items=parsed: self._handle_incoming_sms(items), 0)
        except Exception as exc: print("SMS receiver error:", exc)

    def _handle_incoming_sms(self, parsed_items):
        global SECURITY_AUTO_BLOCK_FLOOD
        auto_blocked = set()
        with _DATA_LOCK:
            keywords_lower = [_security_normalize_text(w) for w in SPAM_KEYWORDS if w]
            blocked_snapshot = set(BLOCKED_NUMBERS)
            existing_ids = set(message_id(existing) for existing in MESSAGES)
            security_history = list(MESSAGES)
            changed = False
            any_flagged = False
            any_flood = False
            any_normal_incoming = False
            for sender, body, timestamp in sorted(parsed_items, key=lambda x: int(x[2] or 0)):
                canon_sender = canonical_phone(sender) or sender
                if canon_sender in blocked_snapshot:
                    continue
                flagged, reasons, flood = analyze_sms_security(
                    canon_sender, body, timestamp, security_history, keywords_lower
                )
                if SECURITY_LOCK_ACTIVE:
                    flagged = True
                    reasons = list(reasons) + ["دریافت در دوره قفل امنیتی"]
                new_message = {
                    "sender": canon_sender,
                    "body": body,
                    "time": timestamp,
                    "type": "received",
                    "spam": bool(flagged),
                    "security_reason": reasons,
                }
                new_id = message_id(new_message)
                if new_id in existing_ids:
                    continue
                MESSAGES.append(new_message)
                security_history.append(new_message)
                existing_ids.add(new_id)
                changed = True
                any_flagged = any_flagged or flagged
                any_flood = any_flood or flood
                if not flagged and not SECURITY_LOCK_ACTIVE:
                    any_normal_incoming = True
                if flood and SECURITY_AUTO_BLOCK_FLOOD:
                    auto_blocked.add(canon_sender)
            if auto_blocked:
                BLOCKED_NUMBERS.update(auto_blocked)
            if not changed and not auto_blocked:
                return
        if not save_data():
            self.set_status("ذخیره پیامک جدید ناموفق بود.")
            return
        self._conversations_dirty = True
        if any_flagged:
            self._spam_dirty = True
        if any_flood and SECURITY_AUTO_LOCK_FLOOD:
            self.activate_security_lock()
        elif any_normal_incoming and not SECURITY_LOCK_ACTIVE:
            self.play_ding()
        if auto_blocked:
            self.set_status("موج پیام شناسایی شد؛ فرستنده در برنامه مسدود شد. توجه: دریافت شبکه‌ای متوقف نشده است.")
        elif any_flood:
            self.set_status("هشدار: موج پیام از یک فرستنده شناسایی و در بخش مشکوک ذخیره شد.")
        elif any_flagged:
            self.set_status("پیام مشکوک یا تبلیغاتی در بخش پیام‌های فیلترشده ذخیره شد.")
        if any_flagged and self.screen_manager.current == "spam":
            self.refresh_spam_view()
        if self.screen_manager.current == "home":
            self.refresh_conversations()
        elif self.screen_manager.current == "chat":
            for sender, _, _ in parsed_items:
                if canonical_phone(sender) == canonical_phone(self.current_number):
                    self.refresh_chat_messages()
                    break

    def on_pause(self):
        self.stop_receiver()
        return True

    def on_resume(self):
        if SECURITY_LOCK_ACTIVE:
            Clock.schedule_once(lambda dt: self.show_security_lock(), 0.2)
        if platform == "android" and self.permission_ready:
            if self.check_default_sms_role():
                self.set_status("این برنامه پیامک پیش‌فرض دستگاه است.")
            self.start_receiver()
            now = time.time()
            if now - self._last_sms_sync_wall >= 30:
                self._last_sms_sync_wall = now
                Clock.schedule_once(lambda dt: threading.Thread(target=self.load_sms_android, daemon=True).start(), 0.3)

    def on_stop(self):
        self.stop_receiver()
        self._stop_ding()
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
