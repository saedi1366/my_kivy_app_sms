# -*- coding: utf-8 -*-
"""SmsMessenger - Kivy Android SMS client."""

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

_DATA_LOCK = threading.RLock()


def load_data():
    global SPAM_KEYWORDS, MESSAGES, APP_PASSWORD
    global BLOCKED_NUMBERS, DELETED_SPAM_IDS

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        keywords = data.get("keywords", list(DEFAULT_KEYWORDS))
        messages = data.get("messages", [])
        password = data.get("password", DEFAULT_PASSWORD)
        blocked = data.get("blocked_numbers", [])
        deleted = data.get("deleted_spam_ids", [])

        if not isinstance(keywords, list):
            keywords = list(DEFAULT_KEYWORDS)
        if not isinstance(messages, list):
            messages = []
        if not isinstance(password, str) or not password:
            password = DEFAULT_PASSWORD
        if not isinstance(blocked, list):
            blocked = []
        if not isinstance(deleted, list):
            deleted = []

        blocked_set = set()
        for n in blocked:
            norm = _normalize_number(n)
            if norm:
                blocked_set.add(norm)

        deleted_set = set()
        for d in deleted:
            if isinstance(d, str) and d:
                deleted_set.add(d)

        with _DATA_LOCK:
            SPAM_KEYWORDS = keywords
            MESSAGES = messages
            APP_PASSWORD = password
            BLOCKED_NUMBERS = blocked_set
            DELETED_SPAM_IDS = deleted_set

    except FileNotFoundError:
        with _DATA_LOCK:
            SPAM_KEYWORDS = list(DEFAULT_KEYWORDS)
            MESSAGES = []
            APP_PASSWORD = DEFAULT_PASSWORD
            BLOCKED_NUMBERS = set()
            DELETED_SPAM_IDS = set()

    except Exception as exc:
        print("Load error:", exc)
        with _DATA_LOCK:
            SPAM_KEYWORDS = list(DEFAULT_KEYWORDS)
            MESSAGES = []
            APP_PASSWORD = DEFAULT_PASSWORD
            BLOCKED_NUMBERS = set()
            DELETED_SPAM_IDS = set()


def save_data():
    temp = DATA_FILE + ".tmp"

    try:
        os.makedirs(DATA_DIR, exist_ok=True)

        with _DATA_LOCK:
            payload = {
                "keywords": list(SPAM_KEYWORDS),
                "messages": list(MESSAGES),
                "password": APP_PASSWORD,
                "blocked_numbers": sorted(BLOCKED_NUMBERS),
                "deleted_spam_ids": sorted(DELETED_SPAM_IDS),
            }

            with open(temp, "w", encoding="utf-8") as file:
                json.dump(
                    payload,
                    file,
                    ensure_ascii=False,
                    separators=(",", ":")
                )

            os.replace(temp, DATA_FILE)

        return True

    except Exception as exc:
        print("Save error:", exc)

        try:
            if os.path.exists(temp):
                os.remove(temp)
        except Exception:
            pass

        return False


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
        print("Android initialization error:", exc)


# -------------------- Reusable UI widgets --------------------
class RoundedPanel(BoxLayout):
    def __init__(self, bg=SURFACE, radius=dp(18), **kwargs):
        super().__init__(**kwargs)
        self._bg = bg
        self._radius = radius
        with self.canvas.before:
            self._color = Color(*bg)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[radius])
        self.bind(pos=self._sync_bg, size=self._sync_bg)

    def _sync_bg(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size


class MessageBubble(RoundedPanel):
    def __init__(self, on_long_press=None, on_tap=None, **kwargs):
        super().__init__(**kwargs)

        self.on_long_press = on_long_press
        self.on_tap = on_tap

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

            self._hold_event = Clock.schedule_once(
                self._fire_long_press,
                0.65
            )

        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if self._touch_uid == touch.uid and self._touch_start_pos:
            dx = abs(touch.x - self._touch_start_pos[0])
            dy = abs(touch.y - self._touch_start_pos[1])

            if dx > dp(12) or dy > dp(12):
                self._cancel_hold()
                self._touch_uid = None

        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if self._touch_uid == touch.uid:
            self._cancel_hold()

            if (
                not self._hold_triggered
                and self.collide_point(*touch.pos)
                and self.on_tap
            ):
                self.on_tap()

            self._touch_uid = None
            self._touch_start_pos = None
            self._hold_triggered = False

        return super().on_touch_up(touch)


class Txt(Label):
    def __init__(self, text="", size=sp(14), color=INK, bold=False,
                 align="right", shorten=True, **kwargs):
        super().__init__(**kwargs)
        self.text = fa(text)
        self.font_name = FONT
        self.font_size = size
        self.color = color
        self.bold = bold
        self.halign = align
        self.valign = "middle"
        self.shorten = shorten
        self.shorten_from = "left" if align == "right" else "right"
        self.bind(size=self._fit)

    def _fit(self, *_):
        self.text_size = (max(0, self.width - dp(2)), self.height)


class ModernActionButton(Label):
    def __init__(self, text, callback=None, primary=False,
                 height=dp(46), **kwargs):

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
            self.bg_rect = RoundedRectangle(
                pos=self.pos,
                size=self.size,
                radius=[dp(12)]
            )

        self.bind(pos=self.update_background)
        self.bind(size=self.update_background)

        if callback:
            self.bind(on_release=callback)

    def update_background(self, *_):
        self.bg_rect.pos = self.pos
        self.bg_rect.size = self.size

    def on_release(self, *args):
        pass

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

            if self.collide_point(*touch.pos):
                self.dispatch("on_release")

            return True

        return super().on_touch_up(touch)


class Field(TextInput):
    def __init__(self, hint="", multiline=False, height=dp(48),
                 rtl=True, **kwargs):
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
        self.halign = "right" if rtl else "left"
        if rtl:
            self.base_direction = "rtl"
        self.write_tab = False


class EmptyState(BoxLayout):
    def __init__(self, title, detail="", **kwargs):
        super().__init__(orientation="vertical", padding=dp(24), spacing=dp(8), **kwargs)
        self.add_widget(Widget(size_hint_y=0.35))
        self.add_widget(Txt("✉", size=sp(42), color=PRIMARY, align="center",
                            shorten=False, size_hint_y=None, height=dp(60)))
        self.add_widget(Txt(title, size=sp(17), bold=True, align="center",
                            shorten=False, size_hint_y=None, height=dp(34)))
        if detail:
            self.add_widget(Txt(detail, size=sp(12), color=MUTED, align="center",
                                shorten=False, size_hint_y=None, height=dp(48)))
        self.add_widget(Widget(size_hint_y=0.65))


# -------------------- helpers --------------------
@functools.lru_cache(maxsize=8192)
def _normalize_number_cached(number):
    return re.sub(r"[^0-9+]", "", str(number or ""))


def _normalize_number(number):
    if number is None:
        return ""
    try:
        return _normalize_number_cached(number)
    except TypeError:
        return re.sub(r"[^0-9+]", "", str(number or ""))


def normalize_number(number):
    return _normalize_number(number)


def _message_id_raw(number, timestamp, body):
    raw = f"{number}|{int(timestamp)}|{body}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def message_id(item):
    cached = item.get("_id")
    if cached:
        return cached

    number = _normalize_number(
        item.get("sender") or item.get("address", "")
    )
    body = str(item.get("body", ""))
    timestamp = int(item.get("time", 0))

    mid = _message_id_raw(number, timestamp, body)
    try:
        item["_id"] = mid
    except Exception:
        pass
    return mid


def is_number_blocked(number):
    number = _normalize_number(number)
    if not number:
        return False
    return number in BLOCKED_NUMBERS


def is_message_hidden(item):
    number = item.get("sender") or item.get("address", "")

    if is_number_blocked(number):
        return True

    if item.get("spam", False):
        return True

    if message_id(item) in DELETED_SPAM_IDS:
        return True

    return False


def format_time(timestamp):
    try:
        value = float(timestamp)
        if value > 10**11:
            value = value / 1000.0
        return datetime.fromtimestamp(value).strftime("%H:%M")
    except Exception:
        return ""


def is_spam_body(body, keywords_lower=None):
    body_lower = str(body or "").lower()
    if not body_lower:
        return False
    if keywords_lower is None:
        keywords_lower = [str(w).lower() for w in SPAM_KEYWORDS if w]
    return any(w and w in body_lower for w in keywords_lower)


# -------------------- Screens --------------------
class HomeScreen(Screen):
    pass


class ChatScreen(Screen):
    pass


class ContactsScreen(Screen):
    pass


class SettingsScreen(Screen):
    pass


class SpamScreen(Screen):
    pass


class SmsApp(App):
    def build(self):
        self.title = "پیام‌رسان"
        Window.clearcolor = BG
        try:
            Window.softinput_mode = "below_target"
        except Exception:
            pass
        self.receiver = None
        self.receiver_started = False
        self.settings_unlocked = False
        self.current_number = ""
        self.current_name = ""
        self.permission_ready = False
        self.contacts_loaded = False
        self.sms_loaded = False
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
        self._build_contact_name_cache()
        self.build_home()
        self.build_chat()
        self.build_contacts()
        self.build_settings()
        self.build_spam_screen()
        Window.bind(on_request_close=self.on_request_close)
        Window.bind(on_keyboard=self.on_keyboard)
        return self.screen_manager

    def _build_contact_name_cache(self):
        cache = {}
        for contact in CONTACTS:
            num = _normalize_number(contact.get("number"))
            if num and contact.get("name"):
                cache[num] = contact["name"]
        self._contact_name_cache = cache

    def _invalidate_contact_cache(self):
        self._build_contact_name_cache()

    # -------- shared helpers --------
    def set_status(self, message):
        """Safe from any thread — always dispatches to main thread."""
        try:
            Clock.schedule_once(
                lambda dt, m=message: self._set_status_ui(m), 0
            )
        except Exception as exc:
            print("set_status dispatch error:", exc)
        print("STATUS:", message)

    def _set_status_ui(self, message):
        if hasattr(self, "status_text"):
            self.status_text.text = fa(message)

        if hasattr(self, "chat_status"):
            self.chat_status.text = fa(message)

        if hasattr(self, "settings_status"):
            self.settings_status.text = fa(message)

    def open_change_password(self, *_):
        from kivy.uix.popup import Popup

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=dp(14)
        )

        current = Field("رمز فعلی", height=dp(45))
        current.password = True

        new_password = Field("رمز جدید", height=dp(45))
        new_password.password = True

        confirm = Field("تکرار رمز جدید", height=dp(45))
        confirm.password = True

        status = Txt(
            "",
            size=sp(11),
            color=RED,
            size_hint_y=None,
            height=dp(25)
        )

        content.add_widget(current)
        content.add_widget(new_password)
        content.add_widget(confirm)
        content.add_widget(status)

        popup = Popup(
            title="تغییر رمز عبور",
            content=content,
            size_hint=(0.9, None),
            height=dp(390),
            auto_dismiss=False
        )

        def save_new_password(*_):
            global APP_PASSWORD

            old = current.text.strip()
            new = new_password.text.strip()
            repeated = confirm.text.strip()

            if old != APP_PASSWORD:
                status.text = fa("رمز فعلی اشتباه است.")
                return

            if not new:
                status.text = fa("رمز جدید را وارد کنید.")
                return

            if len(new) < 4:
                status.text = fa("رمز باید حداقل ۴ کاراکتر باشد.")
                return

            if new != repeated:
                status.text = fa("رمزهای جدید مطابقت ندارند.")
                return

            previous_password = APP_PASSWORD
            APP_PASSWORD = new

            if not save_data():
                APP_PASSWORD = previous_password
                status.text = fa("ذخیره رمز ناموفق بود.")
                return

            popup.dismiss()
            self.set_status("رمز عبور با موفقیت تغییر کرد.")

        content.add_widget(
            ModernActionButton(
                "ذخیره رمز جدید",
                save_new_password,
                primary=True
            )
        )

        content.add_widget(
            ModernActionButton(
                "انصراف",
                lambda *_: popup.dismiss()
            )
        )

        popup.open()

    def make_topbar(self, title, subtitle=""):
        bar = BoxLayout(orientation="vertical", size_hint_y=None,
                        height=dp(76), spacing=dp(2), padding=[dp(4), dp(2)])
        bar.add_widget(Txt(title, size=sp(22), bold=True, color=INK,
                           size_hint_y=None, height=dp(40)))
        if subtitle:
            bar.add_widget(Txt(subtitle, size=sp(11), color=MUTED,
                               size_hint_y=None, height=dp(24)))
        return bar

    def make_scroll_list(self):
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3),
                            scroll_type=["bars", "content"])
        content = BoxLayout(orientation="vertical", size_hint_y=None,
                            spacing=dp(9), padding=[dp(2), dp(4), dp(2), dp(12)])
        content.bind(minimum_height=content.setter("height"))
        scroll.add_widget(content)
        return scroll, content

    def nav_button(self, label, icon, target, active=False):
        btn = ModernActionButton(
            icon + "\n" + label,
            callback=lambda *_: self.go(target),
            primary=False,
            height=dp(60)
        )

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
            self.refresh_conversations()
        elif screen == "contacts":
            self.refresh_contacts()
        elif screen == "settings":
            self.refresh_settings_view()

    def on_keyboard(self, window, key, scancode, codepoint, modifiers):
        if key == 27:
            if not hasattr(self, "screen_manager"):
                return False

            current = self.screen_manager.current

            if current == "home":
                return False

            if current == "settings":
                self.settings_unlocked = False

            if current == "chat":
                self.current_number = ""
                self.current_name = ""

            self.go("home")
            return True

        return False

    def on_request_close(self, *args, **kwargs):
        if not hasattr(self, "screen_manager"):
            return False

        current = self.screen_manager.current

        if current != "home":
            if current == "settings":
                self.settings_unlocked = False

            if current == "chat":
                self.current_number = ""
                self.current_name = ""

            self.go("home")
            return True

        return False

    # -------- search debounce --------
    def _schedule_conv_search(self, *_):
        if self._conv_search_event:
            self._conv_search_event.cancel()
        self._conv_search_event = Clock.schedule_once(
            lambda dt: self.refresh_conversations(), 0.22
        )

    def _schedule_contact_search(self, *_):
        if self._contact_search_event:
            self._contact_search_event.cancel()
        self._contact_search_event = Clock.schedule_once(
            lambda dt: self.refresh_contacts(), 0.22
        )

    def build_home(self):
        root = BoxLayout(orientation="vertical",
                         padding=[dp(16), dp(12), dp(16), dp(6)],
                         spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(8))
        header.add_widget(Txt("پیام‌رسان", size=sp(23), bold=True))
        new_btn = ModernActionButton("＋ پیام جدید", self.open_contacts,
                                     primary=True, height=dp(42),
                                     size_hint_x=None, width=dp(116))
        header.add_widget(new_btn)
        root.add_widget(header)
        self.status_text = Txt("در حال آماده‌سازی…", size=sp(11), color=MUTED,
                               size_hint_y=None, height=dp(22))
        root.add_widget(self.status_text)
        search_panel = RoundedPanel(orientation="horizontal",
                                    size_hint_y=None, height=dp(48),
                                    padding=[dp(12), dp(2)], spacing=dp(8),
                                    bg=SURFACE)
        search_panel.add_widget(Txt("⌕", size=sp(22), color=MUTED,
                                    align="center", shorten=False,
                                    size_hint_x=None, width=dp(24)))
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
        root = BoxLayout(orientation="vertical",
                         padding=[dp(12), dp(8), dp(12), dp(8)],
                         spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(8))
        back = ModernActionButton(
            "‹ بازگشت",
            lambda *_: self.go("home"),
            height=dp(42),
            size_hint_x=None,
            width=dp(100)
        )
        back.font_size = sp(25)
        header.add_widget(back)
        title_box = BoxLayout(orientation="vertical", spacing=0)
        self.chat_title = Txt("گفتگو", size=sp(17), bold=True)
        self.chat_subtitle = Txt("", size=sp(11), color=MUTED)
        title_box.add_widget(self.chat_title)
        title_box.add_widget(self.chat_subtitle)
        header.add_widget(title_box)
        root.add_widget(header)
        self.recipient_bar = BoxLayout(orientation="vertical",
                                       size_hint_y=None, height=0)
        self.chat_recipient = Field("شماره گیرنده", multiline=False,
                                    height=dp(44), rtl=False)
        self.recipient_bar.add_widget(self.chat_recipient)
        root.add_widget(self.recipient_bar)
        self.chat_scroll, self.chat_messages = self.make_scroll_list()
        self.chat_scroll.scroll_y = 0
        root.add_widget(self.chat_scroll)
        self.chat_status = Txt("", size=sp(10), color=MUTED,
                               size_hint_y=None, height=dp(18))
        root.add_widget(self.chat_status)
        composer = RoundedPanel(orientation="horizontal", size_hint_y=None,
                                height=dp(62), padding=[dp(8), dp(7)],
                                spacing=dp(7), bg=SURFACE)
        self.chat_input = Field("نوشتن پیام…", multiline=False, height=dp(46))
        self.chat_input.size_hint_x = 1
        composer.add_widget(self.chat_input)
        send_btn = ModernActionButton("ارسال", self.send_from_chat,
                                      primary=True, height=dp(46),
                                      size_hint_x=None, width=dp(70))
        composer.add_widget(send_btn)
        root.add_widget(composer)
        self.chat.add_widget(root)

    def build_contacts(self):
        root = BoxLayout(orientation="vertical",
                         padding=[dp(16), dp(12), dp(16), dp(8)],
                         spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("مخاطبین", size=sp(22), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("home"),
                                             height=dp(40),
                                             size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        self.contact_search = Field("جست‌وجوی مخاطب یا شماره", height=dp(48))
        self.contact_search.bind(text=self._schedule_contact_search)
        root.add_widget(self.contact_search)
        self.contacts_scroll, self.contacts_list = self.make_scroll_list()
        root.add_widget(self.contacts_scroll)
        self.contacts_screen.add_widget(root)

    def build_settings(self):
        root = BoxLayout(orientation="vertical",
                         padding=[dp(16), dp(12), dp(16), dp(10)],
                         spacing=dp(9))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("تنظیمات", size=sp(22), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("home"),
                                             height=dp(40),
                                             size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        self.settings_content = BoxLayout(orientation="vertical", spacing=dp(9))
        root.add_widget(self.settings_content)
        self.settings_screen.add_widget(root)
        self.refresh_settings_view()

    def build_spam_screen(self):
        root = BoxLayout(
            orientation="vertical",
            padding=[dp(16), dp(12), dp(16), dp(10)],
            spacing=dp(9)
        )

        header = BoxLayout(
            size_hint_y=None,
            height=dp(48)
        )

        header.add_widget(
            Txt("پیام‌های تبلیغاتی", size=sp(20), bold=True)
        )

        header.add_widget(
            ModernActionButton(
                "بازگشت",
                lambda *_: self.go("settings"),
                height=dp(40),
                size_hint_x=None,
                width=dp(82)
            )
        )

        root.add_widget(header)

        self.spam_status = Txt(
            "",
            size=sp(11),
            color=MUTED,
            size_hint_y=None,
            height=dp(26)
        )
        root.add_widget(self.spam_status)

        actions = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(6)
        )

        actions.add_widget(
            ModernActionButton(
                "انتخاب",
                self.toggle_spam_selection
            )
        )

        actions.add_widget(
            ModernActionButton(
                "حذف",
                self.delete_selected_spam
            )
        )

        actions.add_widget(
            ModernActionButton(
                "ذخیره",
                self.save_spam_changes,
                primary=True
            )
        )

        root.add_widget(actions)

        scroll, self.spam_list = self.make_scroll_list()
        root.add_widget(scroll)

        self.spam_screen.add_widget(root)

    def refresh_spam_view(self):
        if not hasattr(self, "spam_list"):
            return

        self.spam_list.clear_widgets()

        with _DATA_LOCK:
            messages_snapshot = list(MESSAGES)
            blocked_snapshot = set(BLOCKED_NUMBERS)
            deleted_snapshot = set(DELETED_SPAM_IDS)

        spam_messages = []
        for item in messages_snapshot:
            if not item.get("spam", False):
                continue
            num = _normalize_number(
                item.get("sender") or item.get("address", "")
            )
            if num in blocked_snapshot:
                continue
            if message_id(item) in deleted_snapshot:
                continue
            spam_messages.append(item)

        spam_messages.sort(
            key=lambda x: int(x.get("time", 0)),
            reverse=True
        )

        if not spam_messages:
            self.spam_status.text = "پیام تبلیغاتی جدیدی وجود ندارد."
            self.spam_list.add_widget(
                EmptyState(
                    "صندوق تبلیغات خالی است",
                    "پیام‌های شناسایی‌شده در این قسمت نمایش داده می‌شوند.",
                    size_hint_y=None,
                    height=dp(180)
                )
            )
            return

        self.spam_status.text = (
            f"{len(spam_messages)} پیام تبلیغاتی"
        )

        for item in spam_messages:
            mid = message_id(item)
            selected = mid in self.spam_selected_ids

            row = RoundedPanel(
                orientation="vertical",
                size_hint_y=None,
                height=dp(94),
                padding=[dp(12), dp(8)],
                spacing=dp(4),
                bg=PALE_BLUE if selected else SURFACE
            )

            sender = str(
                item.get("sender") or item.get("address", "")
            )

            marker = "☑ " if selected else "☐ "

            row.add_widget(
                Txt(
                    marker + sender,
                    size=sp(13),
                    bold=True,
                    color=PRIMARY
                )
            )

            row.add_widget(
                Txt(
                    str(item.get("body", "")),
                    size=sp(12),
                    color=INK
                )
            )

            row.add_widget(
                Txt(
                    format_time(item.get("time", 0)),
                    size=sp(9),
                    color=MUTED
                )
            )

            row.bind(
                on_touch_up=lambda obj, touch, msg_id=mid:
                self._spam_row_touched(obj, touch, msg_id)
            )

            self.spam_list.add_widget(row)

    def _spam_row_touched(self, obj, touch, msg_id):
        if not obj.collide_point(*touch.pos):
            return False

        if self.spam_selection_mode:
            if msg_id in self.spam_selected_ids:
                self.spam_selected_ids.remove(msg_id)
            else:
                self.spam_selected_ids.add(msg_id)

            self.refresh_spam_view()
            return True

        return False

    def toggle_spam_selection(self, *_):
        self.spam_selection_mode = not self.spam_selection_mode

        if not self.spam_selection_mode:
            self.spam_selected_ids.clear()

        self.refresh_spam_view()

    def delete_selected_spam(self, *_):
        if not self.spam_selected_ids:
            self.spam_status.text = "ابتدا پیام‌ها را انتخاب کنید."
            return

        to_delete = set(self.spam_selected_ids)

        with _DATA_LOCK:
            for item in MESSAGES:
                if (
                    item.get("spam", False)
                    and message_id(item) in to_delete
                ):
                    DELETED_SPAM_IDS.add(message_id(item))

            MESSAGES[:] = [
                item for item in MESSAGES
                if message_id(item) not in to_delete
            ]

        self.spam_selected_ids.clear()
        self.refresh_spam_view()
        self.spam_status.text = "پیام‌های انتخاب‌شده حذف شدند؛ ذخیره را بزنید."

    def block_selected_senders(self, *_):
        if not self.spam_selected_ids:
            self.spam_status.text = "ابتدا پیام‌ها را انتخاب کنید."
            return

        with _DATA_LOCK:
            for item in MESSAGES:
                if message_id(item) not in self.spam_selected_ids:
                    continue

                number = _normalize_number(
                    item.get("sender") or item.get("address", "")
                )

                if number:
                    BLOCKED_NUMBERS.add(number)

        self.spam_selected_ids.clear()
        self.spam_selection_mode = False

        self.refresh_spam_view()
        self.spam_status.text = "فرستنده‌های انتخاب‌شده بلاک شدند؛ ذخیره را بزنید."

    def save_spam_changes(self, *_):
        if save_data():
            self.spam_status.text = "تغییرات با موفقیت ذخیره شدند."
            self.refresh_spam_view()
        else:
            self.spam_status.text = "ذخیره اطلاعات ناموفق بود."

    # -------- conversation rendering --------
    def all_conversations(self):
        grouped = {}

        with _DATA_LOCK:
            messages_snapshot = list(MESSAGES)
            blocked_snapshot = set(BLOCKED_NUMBERS)
            deleted_snapshot = set(DELETED_SPAM_IDS)

        name_cache = self._contact_name_cache

        for item in messages_snapshot:
            number_raw = str(
                item.get("sender") or item.get("address") or ""
            ).strip()

            if not number_raw:
                continue

            key = _normalize_number(number_raw) or number_raw

            if key in blocked_snapshot:
                continue
            if item.get("spam", False):
                continue
            if message_id(item) in deleted_snapshot:
                continue

            if key not in grouped:
                name = name_cache.get(key, number_raw)
                grouped[key] = {
                    "number": number_raw,
                    "name": name,
                    "items": []
                }

            grouped[key]["items"].append(item)

        for conv in grouped.values():
            conv["items"].sort(
                key=lambda x: int(x.get("time", 0))
            )
            conv["last"] = conv["items"][-1]

        return sorted(
            grouped.values(),
            key=lambda c: int(c.get("last", {}).get("time", 0)),
            reverse=True
        )

    def contact_name(self, number):
        target = _normalize_number(number)
        cached = self._contact_name_cache.get(target)
        if cached:
            return cached
        for contact in CONTACTS:
            if _normalize_number(contact.get("number")) == target and contact.get("name"):
                self._contact_name_cache[target] = contact["name"]
                return contact["name"]
        return number

    def refresh_conversations(self, *_):
        if not hasattr(self, "conversation_list"):
            return
        self.conversation_list.clear_widgets()
        query = self.conversation_search.text.strip().lower() if hasattr(self, "conversation_search") else ""
        conversations = self.all_conversations()
        if query:
            conversations = [
                c for c in conversations
                if query in c["name"].lower() or query in c["number"].lower()
            ]
        if not conversations:
            self.conversation_list.add_widget(
                EmptyState("هنوز گفتگویی ندارید",
                           "از دکمه پیام جدید، مخاطب یا شماره‌ای را انتخاب کنید.",
                           size_hint_y=None, height=dp(260))
            )
            return
        for conv in conversations:
            last = conv["last"]
            body = str(last.get("body", ""))
            direction = "شما: " if last.get("type") == "sent" else ""
            card = RoundedPanel(orientation="horizontal", size_hint_y=None,
                                height=dp(78),
                                padding=[dp(12), dp(8)], spacing=dp(10),
                                bg=SURFACE)
            avatar = RoundedPanel(orientation="vertical",
                                  size_hint_x=None, width=dp(48),
                                  bg=PALE_BLUE, radius=dp(24))
            avatar.add_widget(Txt((conv["name"][:1] or "؟"), size=sp(18),
                                  bold=True, color=PRIMARY, align="center",
                                  shorten=False))
            card.add_widget(avatar)
            info = BoxLayout(orientation="vertical", spacing=dp(3))
            info.add_widget(Txt(conv["name"], size=sp(14), bold=True))
            info.add_widget(Txt(direction + body, size=sp(11), color=MUTED))
            card.add_widget(info)
            time_label = Txt(format_time(last.get("time", 0)), size=sp(10),
                             color=MUTED, align="center", shorten=False,
                             size_hint_x=None, width=dp(44))
            card.add_widget(time_label)
            card.bind(on_touch_up=lambda obj, touch, n=conv["number"],
                      nm=conv["name"]: self._open_card(obj, touch, n, nm))
            self.conversation_list.add_widget(card)

    def _open_card(self, widget, touch, number, name):
        if not widget.collide_point(*touch.pos):
            return False
        self.open_chat(number, name)
        return True

    def open_chat(self, number, name=None):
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
        self.chat_messages.clear_widgets()

        target = _normalize_number(self.current_number)

        if is_number_blocked(target):
            self.chat_messages.add_widget(
                EmptyState(
                    "این گفتگو در دسترس نیست",
                    "این شماره مسدود شده است.",
                    size_hint_y=None,
                    height=dp(220)
                )
            )
            return

        with _DATA_LOCK:
            messages_snapshot = list(MESSAGES)
            deleted_snapshot = set(DELETED_SPAM_IDS)
            blocked_snapshot = set(BLOCKED_NUMBERS)

        items = []
        for m in messages_snapshot:
            num = _normalize_number(m.get("sender") or m.get("address"))
            if num != target:
                continue
            if num in blocked_snapshot:
                continue
            if m.get("spam", False):
                continue
            if message_id(m) in deleted_snapshot:
                continue
            items.append(m)

        items.sort(
            key=lambda x: int(x.get("time", 0))
        )

        if not items:
            self.chat_messages.add_widget(
                EmptyState(
                    "شروع گفتگو",
                    "اولین پیام این گفتگو را بنویسید.",
                    size_hint_y=None,
                    height=dp(220)
                )
            )
            return

        for item in items:
            outgoing = item.get("type") == "sent"

            body_text = str(item.get("body", ""))

            line_count = max(1, (len(body_text) // 38) + 1)
            bubble_height = dp(20) + min(line_count, 6) * dp(20)

            row = BoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=bubble_height + dp(12),
                padding=[dp(2), dp(2)]
            )

            bubble = MessageBubble(
                orientation="vertical",
                size_hint=(0.82, None),
                height=bubble_height,
                padding=[dp(12), dp(6)],
                bg=PALE_BLUE if outgoing else SURFACE,
                radius=dp(16),
                on_long_press=lambda item=item: self.show_message_menu(item)
            )

            bubble.add_widget(
                Txt(
                    body_text,
                    size=sp(13),
                    color=INK,
                    shorten=False,
                    size_hint_y=1
                )
            )

            bubble.add_widget(
                Txt(
                    format_time(item.get("time", 0)),
                    size=sp(9),
                    color=MUTED,
                    align="left" if outgoing else "right",
                    shorten=False,
                    size_hint_y=None,
                    height=dp(15)
                )
            )

            if outgoing:
                row.add_widget(Widget(size_hint_x=0.18))
                row.add_widget(bubble)
            else:
                row.add_widget(bubble)
                row.add_widget(Widget(size_hint_x=0.18))

            self.chat_messages.add_widget(row)

        Clock.schedule_once(
            lambda dt: setattr(self.chat_scroll, "scroll_y", 0),
            0.1
        )

    def show_message_menu(self, item):
        from kivy.uix.popup import Popup

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(5),
            padding=dp(10)
        )

        popup = Popup(
            title="امکانات پیام",
            content=content,
            size_hint=(0.82, None),
            height=dp(480)
        )

        def add_action(label, callback):
            btn = ModernActionButton(
                label,
                lambda *_: (
                    popup.dismiss(),
                    callback()
                ),
                height=dp(48)
            )
            content.add_widget(btn)

        add_action("ارسال مجدد", lambda: self.forward_message(item))
        add_action("کپی", lambda: self.copy_message(item))
        add_action("ستاره", lambda: self.toggle_message_star(item))
        add_action("حذف", lambda: self.delete_message(item))
        add_action("انتخاب بیشتر", lambda: self.start_message_selection(item))
        add_action("اطلاعات", lambda: self.message_info(item))
        add_action("ویرایش", lambda: self.edit_message(item))
        add_action("بازخورد", lambda: self.feedback_message(item))

        if getattr(self, "_select_mode", False):
            add_action(
                "حذف انتخاب‌شده‌ها",
                self.delete_selected_messages
            )
            add_action(
                "پایان انتخاب",
                self.finish_message_selection
            )

        popup.open()

    def start_message_selection(self, item):
        self._select_mode = True
        self._selected_messages = [item]
        self.refresh_chat_messages()
        self.set_status("حالت انتخاب پیام فعال شد. پیام‌های دیگر را لمس کنید.")

    def toggle_message_selection(self, item):
        if not getattr(self, "_select_mode", False):
            return

        found = any(x is item for x in self._selected_messages)

        if found:
            self._selected_messages = [
                x for x in self._selected_messages if x is not item
            ]
        else:
            self._selected_messages.append(item)

        self.refresh_chat_messages()

        self.set_status(
            "تعداد پیام‌های انتخاب‌شده: "
            + str(len(self._selected_messages))
        )

    def finish_message_selection(self):
        self._select_mode = False
        self._selected_messages = []
        self.refresh_chat_messages()
        self.set_status("انتخاب پیام‌ها پایان یافت.")

    def copy_message(self, item):
        from kivy.core.clipboard import Clipboard

        Clipboard.copy(str(item.get("body", "")))
        self.set_status("متن پیام کپی شد.")

    def toggle_message_star(self, item):
        old_value = item.get("starred", False)

        item["starred"] = not old_value

        if not save_data():
            item["starred"] = old_value
            self.set_status("ذخیره تغییرات انجام نشد.")
            return

        self.set_status(
            "پیام ستاره‌دار شد."
            if item["starred"]
            else "ستاره پیام برداشته شد."
        )

    def delete_message(self, item):
        from kivy.uix.popup import Popup

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(12),
            padding=dp(12)
        )

        content.add_widget(
            Txt("آیا از حذف این پیام از برنامه مطمئن هستید؟")
        )

        popup = Popup(
            title="حذف پیام",
            content=content,
            size_hint=(0.85, None),
            height=dp(190)
        )

        def confirm(*_):
            with _DATA_LOCK:
                original = list(MESSAGES)
                MESSAGES[:] = [
                    m for m in MESSAGES if m is not item
                ]

            if not save_data():
                with _DATA_LOCK:
                    MESSAGES[:] = original
                self.set_status("حذف پیام ذخیره نشد.")
            else:
                self.set_status("پیام حذف شد.")
                self.refresh_chat_messages()

            popup.dismiss()

        content.add_widget(
            ModernActionButton(
                "حذف",
                confirm,
                height=dp(45)
            )
        )

        content.add_widget(
            ModernActionButton(
                "انصراف",
                lambda *_: popup.dismiss(),
                height=dp(40)
            )
        )

        popup.open()

    def delete_selected_messages(self):
        from kivy.uix.popup import Popup

        if not getattr(self, "_selected_messages", None):
            self.set_status("هیچ پیامی انتخاب نشده است.")
            return

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=dp(12)
        )

        content.add_widget(
            Txt("پیام‌های انتخاب‌شده حذف شوند؟")
        )

        popup = Popup(
            title="حذف پیام‌ها",
            content=content,
            size_hint=(0.85, None),
            height=dp(180)
        )

        def confirm(*_):
            selected_snapshot = list(self._selected_messages)

            with _DATA_LOCK:
                original = list(MESSAGES)
                MESSAGES[:] = [
                    m for m in MESSAGES
                    if not any(m is selected for selected in selected_snapshot)
                ]

            if not save_data():
                with _DATA_LOCK:
                    MESSAGES[:] = original
                self.set_status("ذخیره حذف پیام‌ها ناموفق بود.")
            else:
                self.set_status("پیام‌های انتخاب‌شده حذف شدند.")

            popup.dismiss()
            self.finish_message_selection()

        content.add_widget(
            ModernActionButton("تأیید حذف", confirm, height=dp(45))
        )

        content.add_widget(
            ModernActionButton(
                "انصراف",
                lambda *_: popup.dismiss(),
                height=dp(40)
            )
        )

        popup.open()

    def edit_message(self, item):
        from kivy.uix.popup import Popup

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=dp(12)
        )

        editor = Field("متن پیام", multiline=True, height=dp(120))
        editor.text = str(item.get("body", ""))

        content.add_widget(editor)

        popup = Popup(
            title="ویرایش پیام",
            content=content,
            size_hint=(0.9, None),
            height=dp(290)
        )

        def save_edit(*_):
            new_text = editor.text.strip()

            if not new_text:
                self.set_status("متن پیام نمی‌تواند خالی باشد.")
                return

            old_text = item.get("body", "")
            item["body"] = new_text
            item.pop("_id", None)

            if not save_data():
                item["body"] = old_text
                item.pop("_id", None)
                self.set_status("ذخیره ویرایش انجام نشد.")
            else:
                self.set_status("پیام ویرایش شد.")
                self.refresh_chat_messages()

            popup.dismiss()

        content.add_widget(
            ModernActionButton(
                "ذخیره",
                save_edit,
                height=dp(45)
            )
        )

        popup.open()

    def message_info(self, item):
        from kivy.uix.popup import Popup

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=dp(12)
        )

        content.add_widget(
            Txt("نوع پیام: " + str(item.get("type", "نامشخص")))
        )

        content.add_widget(
            Txt("شماره: " + str(
                item.get("sender") or item.get("address", "")
            ))
        )

        content.add_widget(
            Txt("زمان: " + format_time(item.get("time", 0)))
        )

        content.add_widget(
            Txt(
                "وضعیت ستاره: "
                + ("دارد" if item.get("starred") else "ندارد")
            )
        )

        popup = Popup(
            title="اطلاعات پیام",
            content=content,
            size_hint=(0.9, None),
            height=dp(230)
        )

        popup.open()

    def feedback_message(self, item):
        from kivy.uix.popup import Popup

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=dp(12)
        )

        editor = Field("بازخورد خود را بنویسید", multiline=True, height=dp(100))
        editor.text = str(item.get("feedback", ""))

        content.add_widget(editor)

        popup = Popup(
            title="بازخورد پیام",
            content=content,
            size_hint=(0.9, None),
            height=dp(270)
        )

        def save_feedback(*_):
            old_value = item.get("feedback", None)
            item["feedback"] = editor.text.strip()

            if not save_data():
                if old_value is None:
                    item.pop("feedback", None)
                else:
                    item["feedback"] = old_value

                self.set_status("ذخیره بازخورد انجام نشد.")
            else:
                self.set_status("بازخورد ذخیره شد.")

            popup.dismiss()

        content.add_widget(
            ModernActionButton(
                "ذخیره بازخورد",
                save_feedback,
                height=dp(45)
            )
        )

        popup.open()

    def forward_message(self, item):
        from kivy.uix.popup import Popup

        content = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=dp(12)
        )

        number_field = Field(
            "شماره مقصد",
            multiline=False,
            height=dp(45),
            rtl=False
        )

        content.add_widget(number_field)

        popup = Popup(
            title="ارسال مجدد پیام",
            content=content,
            size_hint=(0.9, None),
            height=dp(200)
        )

        def send_forward(*_):
            number = number_field.text.strip()
            message = str(item.get("body", "")).strip()

            if not number:
                self.set_status("شماره مقصد را وارد کنید.")
                return

            if not message:
                self.set_status("متن پیام برای ارسال خالی است.")
                return

            if platform != "android" or not ANDROID_READY:
                self.set_status("ارسال فقط در اندروید فعال است.")
                return

            new_item = {
                "sender": number,
                "body": message,
                "time": int(time.time() * 1000),
                "type": "sent",
                "forwarded": True
            }

            with _DATA_LOCK:
                MESSAGES.append(new_item)

            if not save_data():
                with _DATA_LOCK:
                    try:
                        MESSAGES.remove(new_item)
                    except ValueError:
                        pass
                self.set_status("ذخیره پیام انجام نشد؛ پیام ارسال نشد.")
                return

            try:
                from jnius import autoclass

                SmsManager = autoclass("android.telephony.SmsManager")
                manager = SmsManager.getDefault()
                parts = manager.divideMessage(message)

                if parts is not None and parts.size() > 1:
                    manager.sendMultipartTextMessage(
                        number, None, parts, None, None
                    )
                else:
                    manager.sendTextMessage(
                        number, None, message, None, None
                    )

                popup.dismiss()

                self.set_status(
                    "درخواست ارسال مجدد ثبت شد؛ تحویل مقصد هنوز تأیید نشده است."
                )

            except Exception as exc:
                with _DATA_LOCK:
                    try:
                        MESSAGES.remove(new_item)
                    except ValueError:
                        pass

                rollback_ok = save_data()

                if rollback_ok:
                    self.set_status("ارسال انجام نشد: " + str(exc))
                else:
                    self.set_status(
                        "ارسال ناموفق بود و بازگردانی تاریخچه هم با خطا مواجه شد."
                    )

        content.add_widget(
            ModernActionButton(
                "ارسال",
                send_forward,
                height=dp(45)
            )
        )

        popup.open()

    # -------- contacts --------
    def open_contacts(self, *_):
        self.go("contacts")

    def refresh_contacts(self, *_):
        if not hasattr(self, "contacts_list"):
            return
        self.contacts_list.clear_widgets()
        query = self.contact_search.text.strip().lower() if hasattr(self, "contact_search") else ""
        contacts = CONTACTS[:]
        if query:
            contacts = [
                c for c in contacts
                if query in c.get("name", "").lower()
                or query in c.get("number", "").lower()
            ]
        if not contacts:
            self.contacts_list.add_widget(
                EmptyState("مخاطبی پیدا نشد",
                           "مجوز مخاطبین را بررسی کنید یا شماره را دستی وارد کنید.",
                           size_hint_y=None, height=dp(240))
            )
            self.contacts_list.add_widget(
                ModernActionButton("ارسال به شماره دلخواه",
                                   self.manual_number_dialog, primary=True)
            )
            return
        for contact in contacts:
            row = RoundedPanel(orientation="horizontal", size_hint_y=None,
                               height=dp(64), padding=[dp(12), dp(7)],
                               spacing=dp(10), bg=SURFACE)
            avatar = RoundedPanel(orientation="vertical",
                                  size_hint_x=None, width=dp(42),
                                  bg=PALE_BLUE, radius=dp(21))
            avatar.add_widget(Txt(contact.get("name", "؟")[:1], size=sp(17),
                                  color=PRIMARY, bold=True, align="center",
                                  shorten=False))
            row.add_widget(avatar)
            info = BoxLayout(orientation="vertical", spacing=dp(1))
            info.add_widget(Txt(contact.get("name", "بدون نام"),
                                size=sp(13), bold=True))
            info.add_widget(Txt(contact.get("number", ""), size=sp(11),
                                color=MUTED, shorten=False))
            row.add_widget(info)
            row.add_widget(Txt("›", size=sp(22), color=PRIMARY,
                               align="center", shorten=False,
                               size_hint_x=None, width=dp(24)))
            row.bind(on_touch_up=lambda obj, touch,
                     n=contact.get("number"), nm=contact.get("name"):
                     self._open_card(obj, touch, n, nm))
            self.contacts_list.add_widget(row)
        self.contacts_list.add_widget(
            ModernActionButton("ارسال به شماره دلخواه",
                               self.manual_number_dialog, primary=False)
        )

    def manual_number_dialog(self, *_):
        self.current_number = ""
        self.current_name = "شماره جدید"
        self.recipient_bar.height = dp(50)
        self.chat_recipient.text = ""
        self.chat_title.text = fa("شماره جدید")
        self.chat_subtitle.text = ""
        self.chat_messages.clear_widgets()
        self.chat_messages.add_widget(
            EmptyState("شروع گفتگو",
                       "شماره تلفن را در کادر بالا وارد کنید.",
                       size_hint_y=None, height=dp(220))
        )
        self.screen_manager.current = "chat"
        self.chat_input.hint_text = fa("شماره تلفن را وارد کنید و پیام خود را بنویسید")

    # -------- settings and spam keywords --------
    def refresh_settings_view(self):
        if not hasattr(self, "settings_content"):
            return
        self.settings_content.clear_widgets()
        self.settings_status = Txt(
            "",
            size=sp(11),
            color=GREEN,
            size_hint_y=None,
            height=dp(26)
        )
        self.settings_content.add_widget(self.settings_status)
        if not self.settings_unlocked:
            self.settings_content.add_widget(
                Txt("برای مدیریت فیلتر پیامک، رمز عبور را وارد کنید.",
                    size=sp(13), color=MUTED, size_hint_y=None, height=dp(42))
            )
            self.password_input = Field("رمز عبور", height=dp(48))
            self.password_input.password = True
            self.settings_content.add_widget(self.password_input)
            self.settings_content.add_widget(
                ModernActionButton("ورود به تنظیمات",
                                   self.unlock_settings, primary=True)
            )
            self.settings_content.add_widget(Widget())
            self.settings_content.add_widget(
                Txt("نسخه ۲٫۰  •  پیام‌رسان هوشمند", size=sp(10),
                    color=MUTED, align="center", shorten=False,
                    size_hint_y=None, height=dp(28))
            )
            return
        self.settings_content.add_widget(
            Txt("مدیریت کلمات تبلیغاتی", size=sp(16), bold=True,
                size_hint_y=None, height=dp(34))
        )
        self.settings_content.add_widget(
            ModernActionButton(
                "پیام‌های تبلیغاتی",
                self.open_spam_screen,
                primary=True
            )
        )
        self.keyword_input = Field("کلمه یا عبارت جدید", height=dp(46))
        self.settings_content.add_widget(self.keyword_input)
        self.settings_content.add_widget(
            ModernActionButton("＋ افزودن کلمه", self.add_keyword, primary=True)
        )
        scroll, self.keyword_list = self.make_scroll_list()
        self.settings_content.add_widget(scroll)
        self.settings_content.add_widget(
            ModernActionButton("تغییر رمز عبور", self.open_change_password)
        )
        self.settings_content.add_widget(
            ModernActionButton("قفل کردن تنظیمات", self.lock_settings)
        )
        self.refresh_keywords()

    def unlock_settings(self, *_):
        if self.password_input.text != APP_PASSWORD:
            self.set_status("رمز عبور اشتباه است.")
            self.password_input.text = ""
            return
        self.settings_unlocked = True
        self.refresh_settings_view()

    def refresh_keywords(self):
        if not hasattr(self, "keyword_list"):
            return
        self.keyword_list.clear_widgets()
        for word in SPAM_KEYWORDS:
            row = RoundedPanel(orientation="horizontal", size_hint_y=None,
                               height=dp(46), padding=[dp(10), dp(4)],
                               spacing=dp(8), bg=SURFACE)
            row.add_widget(Txt(word, size=sp(12)))
            row.add_widget(
                ModernActionButton("حذف",
                                   lambda *_args, w=word: self.remove_keyword(w),
                                   height=dp(34), size_hint_x=None, width=dp(62))
            )
            self.keyword_list.add_widget(row)

    def add_keyword(self, *_):
        if not hasattr(self, "keyword_input"):
            return

        word = self.keyword_input.text.strip()

        if not word:
            self.set_status("ابتدا یک کلمه وارد کنید.")
            return

        if word in SPAM_KEYWORDS:
            self.set_status("این کلمه قبلاً ثبت شده است.")
            return

        SPAM_KEYWORDS.append(word)

        if not save_data():
            SPAM_KEYWORDS.remove(word)
            self.set_status("ذخیره کلمه ناموفق بود.")
            return

        self.keyword_input.text = ""
        self.refresh_keywords()
        self.set_status("کلمه با موفقیت اضافه شد.")

    def remove_keyword(self, word):
        if word not in SPAM_KEYWORDS:
            return

        index = SPAM_KEYWORDS.index(word)
        SPAM_KEYWORDS.pop(index)

        if not save_data():
            SPAM_KEYWORDS.insert(index, word)
            self.refresh_keywords()
            self.set_status("حذف کلمه ذخیره نشد.")
            return

        self.refresh_keywords()
        self.set_status("کلمه با موفقیت حذف شد.")

    def lock_settings(self, *_):
        self.settings_unlocked = False
        self.refresh_settings_view()

    # -------- SMS sending / loading --------
    def send_from_chat(self, *_):
        message = self.chat_input.text.strip()
        number = self.current_number.strip() or self.chat_recipient.text.strip()

        if not number:
            self.set_status("شماره گیرنده را وارد کنید.")
            self.chat_recipient.focus = True
            return

        if not message:
            self.set_status("متن پیام را بنویسید.")
            return

        if platform != "android" or not ANDROID_READY:
            self.set_status("ارسال پیامک فقط در نسخه اندروید فعال است.")
            return

        new_item = {
            "sender": number,
            "body": message,
            "time": int(time.time() * 1000),
            "type": "sent"
        }

        with _DATA_LOCK:
            MESSAGES.append(new_item)

        if not save_data():
            with _DATA_LOCK:
                try:
                    MESSAGES.remove(new_item)
                except ValueError:
                    pass
            self.set_status("ذخیره پیام انجام نشد؛ پیام ارسال نشد.")
            return

        try:
            from jnius import autoclass

            SmsManager = autoclass("android.telephony.SmsManager")
            manager = SmsManager.getDefault()
            parts = manager.divideMessage(message)

            if parts is not None and parts.size() > 1:
                manager.sendMultipartTextMessage(
                    number, None, parts, None, None
                )
            else:
                manager.sendTextMessage(
                    number, None, message, None, None
                )

            self.current_number = number
            self.current_name = self.contact_name(number)

            self.recipient_bar.height = 0
            self.chat_title.text = fa(self.current_name)
            self.chat_subtitle.text = fa(number)

            self.chat_recipient.text = ""
            self.chat_input.text = ""
            self.chat_input.hint_text = fa("نوشتن پیام…")

            self.refresh_chat_messages()

            self.set_status(
                "درخواست ارسال به اندروید سپرده شد؛ تحویل مقصد هنوز تأیید نشده است."
            )

        except Exception as exc:
            with _DATA_LOCK:
                try:
                    MESSAGES.remove(new_item)
                except ValueError:
                    pass

            rollback_ok = save_data()

            self.refresh_chat_messages()

            if rollback_ok:
                self.set_status("ارسال انجام نشد: " + str(exc))
            else:
                self.set_status(
                    "ارسال ناموفق بود و بازگردانی تاریخچه هم با خطا مواجه شد."
                )

    # -------- contact loading (background thread) --------
    def load_contacts_android(self):
        global CONTACTS
        try:
            from jnius import autoclass
            ContactsContract = autoclass(
                "android.provider.ContactsContract$CommonDataKinds$Phone"
            )
            resolver = mActivity.getContentResolver()
            cursor = resolver.query(
                ContactsContract.CONTENT_URI, None, None, None,
                "display_name COLLATE LOCALIZED ASC"
            )
            results = []
            if cursor:
                name_col = cursor.getColumnIndex("display_name")
                number_col = cursor.getColumnIndex("data1")
                while cursor.moveToNext():
                    name = cursor.getString(name_col) if name_col >= 0 else ""
                    number = cursor.getString(number_col) if number_col >= 0 else ""
                    if number and str(number).strip():
                        results.append({
                            "name": str(name or number),
                            "number": str(number)
                        })
                cursor.close()
            unique = {}
            for item in results:
                unique[_normalize_number(item["number"])] = item
            sorted_contacts = sorted(
                unique.values(), key=lambda x: x["name"].lower()
            )
            with _DATA_LOCK:
                CONTACTS = sorted_contacts
            self.contacts_loaded = True
            print("Contacts loaded:", len(CONTACTS))
            Clock.schedule_once(self._after_contacts_loaded, 0)
        except Exception as exc:
            details = traceback.format_exc()
            print("Contacts query error:", exc)
            print(details)
            self.set_status("خواندن مخاطبین ناموفق بود: " + str(exc))

    def _after_contacts_loaded(self, *_):
        self._invalidate_contact_cache()
        self.refresh_contacts()
        # اگر در صفحه اصلی هستیم، نام‌ها رو تازه کنیم
        if self.screen_manager.current == "home":
            self.refresh_conversations()

    # -------- SMS loading (background thread) --------
    def load_sms_android(self):
        cursor = None

        try:
            from jnius import autoclass

            Uri = autoclass("android.net.Uri")
            uri = Uri.parse("content://sms")
            resolver = mActivity.getContentResolver()

            print("SMS: querying content://sms ...")
            cursor = resolver.query(
                uri,
                ["address", "body", "date", "type"],
                None,
                None,
                "date DESC"
            )
            print("SMS: cursor =", cursor)

            with _DATA_LOCK:
                existing_messages = list(MESSAGES)
                deleted_snapshot = set(DELETED_SPAM_IDS)
                keywords_lower = [str(w).lower() for w in SPAM_KEYWORDS if w]

            loaded = []
            existing = {}

            for item in existing_messages:
                key = (
                    _normalize_number(
                        item.get("sender") or item.get("address")
                    ),
                    str(item.get("body", "")),
                    int(item.get("time", 0))
                )
                existing.setdefault(key, []).append(item)

            if cursor:
                address_col = cursor.getColumnIndex("address")
                body_col = cursor.getColumnIndex("body")
                date_col = cursor.getColumnIndex("date")
                type_col = cursor.getColumnIndex("type")

                while cursor.moveToNext():
                    address_raw = cursor.getString(address_col)
                    body_raw = cursor.getString(body_col)
                    date = cursor.getLong(date_col)
                    kind = cursor.getInt(type_col)

                    # اصلاح باگ: چک None قبل از str
                    if address_raw is None or body_raw is None:
                        continue

                    address = str(address_raw).strip()
                    body = str(body_raw).strip()

                    if not address or not body:
                        continue

                    date = int(date)

                    key = (
                        _normalize_number(address),
                        body,
                        date
                    )

                    previous = existing.get(key)

                    if previous:
                        item = previous.pop(0)
                        item["sender"] = address
                        item["body"] = body
                        item["time"] = date
                        item["type"] = (
                            "sent" if kind == 2 else "received"
                        )
                        item.pop("_id", None)
                    else:
                        item = {
                            "sender": address,
                            "body": body,
                            "time": date,
                            "type": "sent" if kind == 2 else "received"
                        }

                    body_lower = body.lower()
                    item["spam"] = (
                        kind == 1
                        and any(w and w in body_lower for w in keywords_lower)
                    )

                    if message_id(item) in deleted_snapshot:
                        continue

                    loaded.append(item)

            for remaining in existing.values():
                for item in remaining:
                    if message_id(item) not in deleted_snapshot:
                        loaded.append(item)

            loaded.sort(
                key=lambda x: int(x.get("time", 0))
            )

            with _DATA_LOCK:
                MESSAGES[:] = loaded

            print("SMS: loaded", len(loaded), "messages")

            if not save_data():
                self.set_status(
                    "پیام‌ها خوانده شدند، اما ذخیره اطلاعات ناموفق بود."
                )
                return

            self.sms_loaded = True

            Clock.schedule_once(
                lambda dt: self.refresh_conversations(),
                0
            )
            # اگر در چت هستیم، رفرش کنیم
            if self.screen_manager.current == "chat" and self.current_number:
                Clock.schedule_once(
                    lambda dt: self.refresh_chat_messages(),
                    0
                )

        except Exception as exc:
            details = traceback.format_exc()
            print("SMS provider query error:", exc)
            print(details)
            self.set_status(
                "خواندن صندوق پیامک ممکن نشد: " + str(exc)
            )

        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass

    # -------- runtime permissions and SMS receiver --------
    def on_start(self):
        if platform != "android":
            self.set_status("پیش‌نمایش آماده است؛ امکانات پیامک در اندروید فعال می‌شوند.")
            return
        if not ANDROID_READY:
            self.set_status("اتصال اندروید آماده نشد: " + android_import_error)
            return
        try:
            required = [
                Permission.READ_SMS,
                Permission.RECEIVE_SMS,
                Permission.SEND_SMS,
                Permission.READ_CONTACTS,
            ]
            try:
                if hasattr(Permission, "POST_NOTIFICATIONS"):
                    required.append(Permission.POST_NOTIFICATIONS)
            except Exception:
                pass
            print("Requesting permissions:", required)
            request_permissions(required, self.permission_result)
        except Exception as exc:
            details = traceback.format_exc()
            print("Permission request error:", exc)
            print(details)
            self.set_status("خطای درخواست مجوز: " + str(exc))

    def permission_result(self, permissions, grants):
        print("permission_result:", permissions, grants)

        try:
            grant_list = list(grants)
        except Exception:
            grant_list = []

        if not grant_list and grants:
            try:
                grant_list = [grants.get(p, False) for p in permissions]
            except Exception:
                grant_list = []

        if len(grant_list) < len(permissions):
            grant_list = list(grant_list) + [False] * (
                len(permissions) - len(grant_list)
            )

        denied = [
            p for p, granted in zip(permissions, grant_list)
            if not granted
        ]
        if denied:
            print("Denied permissions:", denied)
            self.set_status(
                "برای استفاده کامل، مجوز پیامک و مخاطبین باید تأیید شود."
            )
            return

        self.permission_ready = True
        self.set_status("مجوزها تأیید شدند؛ در حال خواندن پیام‌ها و مخاطبین…")

        # اجرای لود در رشته‌های جدا — set_status خودش thread-safe است
        threading.Thread(
            target=self.load_contacts_android, daemon=True
        ).start()
        threading.Thread(
            target=self.load_sms_android, daemon=True
        ).start()

        Clock.schedule_once(lambda dt: self.start_receiver(), 2.0)

    def start_receiver(self):
        if not ANDROID_READY or self.receiver_started:
            return
        try:
            self.receiver = BroadcastReceiver(
                self.on_sms_received,
                actions=["android.provider.Telephony.SMS_RECEIVED"]
            )
            self.receiver.start()
            self.receiver_started = True
            self.set_status("دریافت پیامک جدید فعال است.")
        except Exception as exc:
            details = traceback.format_exc()
            print("Receiver start error:", exc)
            print(details)
            self.set_status("فعال‌سازی دریافت پیامک ناموفق بود: " + str(exc))

    def stop_receiver(self):
        if self.receiver and self.receiver_started:
            try:
                self.receiver.stop()
            except Exception as exc:
                print("Receiver stop error:", exc)
            self.receiver_started = False

    def on_sms_received(self, context, intent):
        """از رشته‌ی بومی اندروید — همه چیز به رشته اصلی منتقل می‌شود."""
        try:
            extras = intent.getExtras()
            if extras is None:
                return

            pdus = extras.get("pdus")
            if not pdus:
                return

            fmt = None
            try:
                if extras.containsKey("format"):
                    fmt = extras.getString("format")
            except Exception:
                fmt = None

            pdu_list = []
            try:
                size = pdus.size()
                for i in range(size):
                    pdu_list.append(pdus.get(i))
            except Exception:
                try:
                    pdu_list = list(pdus)
                except Exception:
                    pdu_list = []

            parsed = []
            for pdu in pdu_list:
                try:
                    try:
                        sms = (SmsMessage.createFromPdu(pdu, fmt)
                               if fmt else SmsMessage.createFromPdu(pdu))
                    except Exception:
                        sms = SmsMessage.createFromPdu(pdu)

                    body = str(sms.getMessageBody() or "").strip()
                    sender = str(sms.getOriginatingAddress() or "ناشناس").strip()

                    if not body:
                        continue

                    timestamp = int(sms.getTimestampMillis())
                    parsed.append((sender, body, timestamp))
                except Exception as exc:
                    print("SMS PDU parse error:", exc)

            if parsed:
                Clock.schedule_once(
                    lambda dt, items=parsed: self._handle_incoming_sms(items),
                    0
                )

        except Exception as exc:
            details = traceback.format_exc()
            print("SMS receiver error:", exc)
            print(details)

    def _handle_incoming_sms(self, parsed_items):
        # این متد روی رشته اصلی اجرا می‌شود (از طریق Clock)
        with _DATA_LOCK:
            keywords_lower = [str(w).lower() for w in SPAM_KEYWORDS if w]
            existing_ids = set()
            for existing in MESSAGES:
                existing_ids.add(message_id(existing))

            changed = False
            any_spam = False
            for sender, body, timestamp in parsed_items:
                spam = is_spam_body(body, keywords_lower)
                if spam:
                    any_spam = True

                new_message = {
                    "sender": sender,
                    "body": body,
                    "time": timestamp,
                    "type": "received",
                    "spam": spam
                }

                new_id = message_id(new_message)
                if new_id in existing_ids:
                    continue

                MESSAGES.append(new_message)
                existing_ids.add(new_id)
                changed = True

            if not changed:
                return

        if not save_data():
            self.set_status("ذخیره پیامک جدید ناموفق بود.")
            return

        if any_spam:
            self.set_status(
                "یک پیام تبلیغاتی در بخش پیام‌های فیلترشده ذخیره شد."
            )
            if self.screen_manager.current == "spam":
                self.refresh_spam_view()
            # صفحه اصلی هم رفرش نمی‌شود چون تبلیغاتی است
        else:
            self.refresh_conversations()
            if self.screen_manager.current == "chat":
                for sender, _, _ in parsed_items:
                    if _normalize_number(sender) == _normalize_number(self.current_number):
                        self.refresh_chat_messages()
                        break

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
        except Exception:
            pass
        save_data()

    def open_spam_screen(self, *_):
        self.refresh_spam_view()
        self.go("spam")


# ==========================================
# ابزار تشخیص خطای شروع برنامه
# ==========================================

def diagnostic_error_widget(app, stage, exc, details):
    error_text = (
        "STARTUP ERROR\n\n"
        "Stage: " + str(stage) + "\n\n"
        "Error: " + str(exc) + "\n\n"
        "Full details:\n" + str(details)
    )

    try:
        log_dir = app.user_data_dir
        os.makedirs(log_dir, exist_ok=True)

        log_path = os.path.join(log_dir, "startup_error.txt")

        with open(log_path, "w", encoding="utf-8") as file:
            file.write(error_text)

    except Exception:
        pass

    layout = BoxLayout(
        orientation="vertical",
        padding=dp(15),
        spacing=dp(10)
    )

    title = Label(
        text="PROGRAM STARTUP ERROR",
        size_hint_y=None,
        height=dp(45),
        font_size=sp(17),
        bold=True,
        color=(0.05, 0.12, 0.25, 1)
    )

    layout.add_widget(title)

    scroll = ScrollView()

    error_label = Label(
        text=error_text,
        size_hint_y=None,
        halign="left",
        valign="top",
        font_size=sp(12),
        color=(0.05, 0.12, 0.25, 1)
    )

    error_label.text_size = (
        max(100, Window.width - dp(55)),
        None
    )

    error_label.bind(
        texture_size=lambda instance, size:
        setattr(instance, "height", size[1] + dp(20))
    )

    scroll.add_widget(error_label)
    layout.add_widget(scroll)

    return layout


def diagnostic_show_error(app, stage, exc, details):
    widget = diagnostic_error_widget(
        app, stage, exc, details
    )

    try:
        root = app.root

        if isinstance(root, ScreenManager):
            root.clear_widgets()

            error_screen = Screen(
                name="diagnostic_error"
            )

            error_screen.add_widget(widget)
            root.add_widget(error_screen)
            root.current = "diagnostic_error"

        elif root is not None:
            root.clear_widgets()
            root.add_widget(widget)

    except Exception:
        pass


_original_build = SmsApp.build

def diagnostic_build(self):
    try:
        return _original_build(self)

    except Exception as exc:
        details = traceback.format_exc()

        return diagnostic_error_widget(
            self,
            "SmsApp.build()",
            exc,
            details
        )


SmsApp.build = diagnostic_build


_original_on_start = SmsApp.on_start

def diagnostic_on_start(self):
    try:
        return _original_on_start(self)

    except Exception as exc:
        details = traceback.format_exc()

        diagnostic_show_error(
            self,
            "SmsApp.on_start()",
            exc,
            details
        )


SmsApp.on_start = diagnostic_on_start


_original_permission_result = SmsApp.permission_result

def diagnostic_permission_result(self, *args, **kwargs):
    try:
        return _original_permission_result(
            self, *args, **kwargs
        )

    except Exception as exc:
        details = traceback.format_exc()

        diagnostic_show_error(
            self,
            "permission_result()",
            exc,
            details
        )


SmsApp.permission_result = diagnostic_permission_result


if __name__ == "__main__":
    SmsApp.run()
