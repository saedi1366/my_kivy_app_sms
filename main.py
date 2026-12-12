# -*- coding: utf-8 -*-
"""SmsMessenger - Kivy Android SMS client.

Notes:
- SMS/contact access requires Android runtime permissions.
- Sending is submitted through Android SmsManager; carrier delivery is not guaranteed.
- This app filters messages in its own interface; it does not block them at system level.
"""
import os
import json
import time
import re
from datetime import datetime
import traceback


from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.utils import platform
from kivy.graphics import Color, RoundedRectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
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


def load_data():
    global SPAM_KEYWORDS, MESSAGES, APP_PASSWORD

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        SPAM_KEYWORDS = data.get("keywords", list(DEFAULT_KEYWORDS))
        MESSAGES = data.get("messages", [])
        APP_PASSWORD = data.get("password", DEFAULT_PASSWORD)

        if not isinstance(SPAM_KEYWORDS, list):
            SPAM_KEYWORDS = list(DEFAULT_KEYWORDS)

        if not isinstance(MESSAGES, list):
            MESSAGES = []

        if not isinstance(APP_PASSWORD, str) or not APP_PASSWORD:
            APP_PASSWORD = DEFAULT_PASSWORD

    except Exception:
        SPAM_KEYWORDS = list(DEFAULT_KEYWORDS)
        MESSAGES = []
        APP_PASSWORD = DEFAULT_PASSWORD


def save_data():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)

        payload = {
            "keywords": SPAM_KEYWORDS,
            "messages": MESSAGES[-1000:],
            "password": APP_PASSWORD
        }

        temp = DATA_FILE + ".tmp"

        with open(temp, "w", encoding="utf-8") as file:
            json.dump(
                payload,
                file,
                ensure_ascii=False,
                indent=2
            )

        os.replace(temp, DATA_FILE)
        return True

    except Exception as exc:
        print("Save error:", exc)
        return False
load_data()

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


class Txt(Label):
    def __init__(self, text="", size=sp(14), color=INK, bold=False, align="right", **kwargs):
        super().__init__(**kwargs)
        self.text = fa(text)
        self.font_name = FONT
        self.font_size = size
        self.color = color
        self.bold = bold
        self.halign = align
        self.valign = "middle"
        self.shorten = True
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
    def __init__(self, hint="", multiline=False, height=dp(48), **kwargs):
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
        self.halign = "right"
        self.write_tab = False


class EmptyState(BoxLayout):
    def __init__(self, title, detail="", **kwargs):
        super().__init__(orientation="vertical", padding=dp(24), spacing=dp(8), **kwargs)
        self.add_widget(Widget(size_hint_y=0.35))
        self.add_widget(Txt("✉", size=sp(42), color=PRIMARY, align="center", size_hint_y=None, height=dp(60)))
        self.add_widget(Txt(title, size=sp(17), bold=True, align="center", size_hint_y=None, height=dp(34)))
        if detail:
            self.add_widget(Txt(detail, size=sp(12), color=MUTED, align="center", size_hint_y=None, height=dp(48)))
        self.add_widget(Widget(size_hint_y=0.65))


def normalize_number(number):
    return re.sub(r"[^0-9+]", "", str(number or ""))


def format_time(timestamp):
    try:
        return datetime.fromtimestamp(float(timestamp) / 1000 if float(timestamp) > 10**11 else float(timestamp)).strftime("%H:%M")
    except Exception:
        return ""


# -------------------- Screens --------------------
class HomeScreen(Screen):
    pass


class ChatScreen(Screen):
    pass


class ContactsScreen(Screen):
    pass

class SettingsScreen(Screen):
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
        self.screen_manager.add_widget(self.home)
        self.screen_manager.add_widget(self.chat)
        self.screen_manager.add_widget(self.contacts_screen)
        self.screen_manager.add_widget(self.settings_screen)
        self.build_home()
        self.build_chat()
        self.build_contacts()
        self.build_settings()
        Window.bind(on_keyboard=self.on_keyboard)
        return self.screen_manager

    # -------- shared helpers --------
    def set_status(self, message):
        if hasattr(self, "status_text"):
            self.status_text.text = fa(message)
    
        if hasattr(self, "chat_status"):
            self.chat_status.text = fa(message)
    
        if hasattr(self, "settings_status"):
            self.settings_status.text = fa(message)

        print("STATUS:", message)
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
            height=dp(370),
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
        bar = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(76), spacing=dp(2), padding=[dp(4), dp(2)])
        bar.add_widget(Txt(title, size=sp(22), bold=True, color=INK, size_hint_y=None, height=dp(40)))
        if subtitle:
            bar.add_widget(Txt(subtitle, size=sp(11), color=MUTED, size_hint_y=None, height=dp(24)))
        return bar

    def make_scroll_list(self):
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3), scroll_type=["bars", "content"])
        content = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(9), padding=[dp(2), dp(4), dp(2), dp(12)])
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
            current = self.screen_manager.current
    
            if current != "home":
                if current == "settings":
                    self.settings_unlocked = False
    
                self.go("home")
                return True
    
        return False

    def build_home(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(6)], spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(8))
        header.add_widget(Txt("پیام‌رسان", size=sp(23), bold=True))
        new_btn = ModernActionButton("＋ پیام جدید", self.open_contacts, primary=True, height=dp(42), size_hint_x=None, width=dp(116))
        header.add_widget(new_btn)
        root.add_widget(header)
        self.status_text = Txt("در حال آماده‌سازی…", size=sp(11), color=MUTED, size_hint_y=None, height=dp(22))
        root.add_widget(self.status_text)
        search_panel = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(48), padding=[dp(12), dp(2)], spacing=dp(8), bg=SURFACE)
        search_panel.add_widget(Txt("⌕", size=sp(22), color=MUTED, align="center", size_hint_x=None, width=dp(24)))
        self.conversation_search = Field("جست‌وجوی نام یا شماره", height=dp(42))
        self.conversation_search.background_color = (0, 0, 0, 0)
        self.conversation_search.bind(text=lambda *_: self.refresh_conversations())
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
        back = ModernActionButton("‹", lambda *_: self.go("home"), height=dp(42), size_hint_x=None, width=dp(46))
        back.font_size = sp(25)
        header.add_widget(back)
        title_box = BoxLayout(orientation="vertical", spacing=0)
        self.chat_title = Txt("گفتگو", size=sp(17), bold=True)
        self.chat_subtitle = Txt("", size=sp(11), color=MUTED)
        title_box.add_widget(self.chat_title)
        title_box.add_widget(self.chat_subtitle)
        header.add_widget(title_box)
        root.add_widget(header)
        self.recipient_bar = BoxLayout(orientation="vertical", size_hint_y=None, height=0)
        self.chat_recipient = Field("شماره گیرنده", multiline=False, height=dp(44))
        self.recipient_bar.add_widget(self.chat_recipient)
        root.add_widget(self.recipient_bar)
        self.chat_scroll, self.chat_messages = self.make_scroll_list()
        self.chat_scroll.scroll_y = 0
        root.add_widget(self.chat_scroll)
        self.chat_status = Txt("", size=sp(10), color=MUTED, size_hint_y=None, height=dp(18))
        root.add_widget(self.chat_status)
        composer = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(62), padding=[dp(8), dp(7)], spacing=dp(7), bg=SURFACE)
        self.chat_input = Field("نوشتن پیام…", multiline=True, height=dp(46))
        self.chat_input.size_hint_x = 1
        composer.add_widget(self.chat_input)
        send_btn = ModernActionButton("ارسال", self.send_from_chat, primary=True, height=dp(46), size_hint_x=None, width=dp(70))
        composer.add_widget(send_btn)
        root.add_widget(composer)
        self.chat.add_widget(root)

    def build_contacts(self):
        root = BoxLayout(orientation="vertical", padding=[dp(16), dp(12), dp(16), dp(8)], spacing=dp(8))
        header = BoxLayout(size_hint_y=None, height=dp(48))
        header.add_widget(Txt("مخاطبین", size=sp(22), bold=True))
        header.add_widget(ModernActionButton("بازگشت", lambda *_: self.go("home"), height=dp(40), size_hint_x=None, width=dp(82)))
        root.add_widget(header)
        self.contact_search = Field("جست‌وجوی مخاطب یا شماره", height=dp(48))
        self.contact_search.bind(text=lambda *_: self.refresh_contacts())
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

    # -------- conversation rendering --------
    def all_conversations(self):
        grouped = {}
        for item in MESSAGES:
            number = str(item.get("sender") or item.get("address") or "").strip()
            if not number:
                continue
            key = normalize_number(number) or number
            if key not in grouped:
                grouped[key] = {"number": number, "name": self.contact_name(number), "items": []}
            grouped[key]["items"].append(item)
        for conv in grouped.values():
            conv["items"].sort(key=lambda x: int(x.get("time", 0)))
            conv["last"] = conv["items"][-1]
        return sorted(grouped.values(), key=lambda c: int(c.get("last", {}).get("time", 0)), reverse=True)

    def contact_name(self, number):
        target = normalize_number(number)
        for contact in CONTACTS:
            if normalize_number(contact.get("number")) == target and contact.get("name"):
                return contact["name"]
        return number

    def refresh_conversations(self, *_):
        if not hasattr(self, "conversation_list"):
            return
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
            avatar.add_widget(Txt((conv["name"][:1] or "؟"), size=sp(18), bold=True, color=PRIMARY, align="center"))
            card.add_widget(avatar)
            info = BoxLayout(orientation="vertical", spacing=dp(3))
            info.add_widget(Txt(conv["name"], size=sp(14), bold=True))
            info.add_widget(Txt(direction + body, size=sp(11), color=MUTED))
            card.add_widget(info)
            time_label = Txt(format_time(last.get("time", 0)), size=sp(10), color=MUTED, align="center", size_hint_x=None, width=dp(44))
            card.add_widget(time_label)
            card.bind(on_touch_up=lambda obj, touch, n=conv["number"], nm=conv["name"]: self._open_card(obj, touch, n, nm))
            self.conversation_list.add_widget(card)

    def _open_card(self, widget, touch, number, name):
        if widget.collide_point(*touch.pos):
            self.open_chat(number, name)
            return True
        return False

    def open_chat(self, number, name=None):
        self.current_number = str(number)
        self.current_name = name or self.contact_name(number)
        self.recipient_bar.height = 0
        self.chat_recipient.text = ""
        self.chat_title.text = fa(self.current_name)
        self.chat_subtitle.text = fa(self.current_number)
        self.chat_input.text = ""
        self.refresh_chat_messages()
        self.screen_manager.current = "chat"

    def refresh_chat_messages(self):
        self.chat_messages.clear_widgets()
        target = normalize_number(self.current_number)
        items = [m for m in MESSAGES if normalize_number(m.get("sender") or m.get("address")) == target]
        items.sort(key=lambda x: int(x.get("time", 0)))
        if not items:
            self.chat_messages.add_widget(EmptyState("شروع گفتگو", "اولین پیام این گفتگو را بنویسید.", size_hint_y=None, height=dp(220)))
            return
        for item in items:
            outgoing = item.get("type") == "sent"
            row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(78), padding=[dp(2), dp(2)])
            bubble = RoundedPanel(orientation="vertical", size_hint=(0.82, None), height=dp(62), padding=[dp(12), dp(6)], bg=PALE_BLUE if outgoing else SURFACE, radius=dp(16))
            bubble.add_widget(Txt(item.get("body", ""), size=sp(13), color=INK))
            bubble.add_widget(Txt(format_time(item.get("time", 0)), size=sp(9), color=MUTED, align="left" if outgoing else "right", size_hint_y=None, height=dp(15)))
            row.add_widget(Widget(size_hint_x=0.18) if outgoing else bubble)
            if outgoing:
                row.add_widget(bubble)
            else:
                row.add_widget(Widget(size_hint_x=0.18))
            self.chat_messages.add_widget(row)
        Clock.schedule_once(lambda dt: setattr(self.chat_scroll, "scroll_y", 0), 0.1)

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
            contacts = [c for c in contacts if query in c.get("name", "").lower() or query in c.get("number", "").lower()]
        if not contacts:
            self.contacts_list.add_widget(EmptyState("مخاطبی پیدا نشد", "مجوز مخاطبین را بررسی کنید یا شماره را دستی وارد کنید.", size_hint_y=None, height=dp(240)))
            self.contacts_list.add_widget(ModernActionButton("ارسال به شماره دلخواه", self.manual_number_dialog, primary=True))
            return
        for contact in contacts:
            row = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(64), padding=[dp(12), dp(7)], spacing=dp(10), bg=SURFACE)
            avatar = RoundedPanel(orientation="vertical", size_hint_x=None, width=dp(42), bg=PALE_BLUE, radius=dp(21))
            avatar.add_widget(Txt(contact.get("name", "؟")[:1], size=sp(17), color=PRIMARY, bold=True, align="center"))
            row.add_widget(avatar)
            info = BoxLayout(orientation="vertical", spacing=dp(1))
            info.add_widget(Txt(contact.get("name", "بدون نام"), size=sp(13), bold=True))
            info.add_widget(Txt(contact.get("number", ""), size=sp(11), color=MUTED))
            row.add_widget(info)
            row.add_widget(Txt("›", size=sp(22), color=PRIMARY, align="center", size_hint_x=None, width=dp(24)))
            row.bind(on_touch_up=lambda obj, touch, n=contact.get("number"), nm=contact.get("name"): self._open_card(obj, touch, n, nm))
            self.contacts_list.add_widget(row)
        self.contacts_list.add_widget(ModernActionButton("ارسال به شماره دلخواه", self.manual_number_dialog, primary=False))

    def manual_number_dialog(self, *_):
        self.current_number = ""
        self.current_name = "شماره جدید"
        self.recipient_bar.height = dp(50)
        self.chat_recipient.text = ""
        self.chat_title.text = fa("شماره جدید")
        self.chat_subtitle.text = ""
        self.chat_messages.clear_widgets()
        self.chat_messages.add_widget(EmptyState("شماره گیرنده", "برای شروع گفتگو، شماره را در کادر زیر وارد کنید.", size_hint_y=None, height=dp(220)))
        self.screen_manager.current = "chat"
        self.chat_input.hint_text = fa("ابتدا شماره را وارد کنید؛ سپس پیام را بنویسید")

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
            self.settings_content.add_widget(Txt("برای مدیریت فیلتر پیامک، رمز عبور را وارد کنید.", size=sp(13), color=MUTED, size_hint_y=None, height=dp(42)))
            self.password_input = Field("رمز عبور", height=dp(48))
            self.password_input.password = True
            self.settings_content.add_widget(self.password_input)
            self.settings_content.add_widget(ModernActionButton("ورود به تنظیمات", self.unlock_settings, primary=True))
            self.settings_content.add_widget(Widget())
            self.settings_content.add_widget(Txt("نسخه ۲٫۰  •  پیام‌رسان هوشمند", size=sp(10), color=MUTED, align="center", size_hint_y=None, height=dp(28)))
            return
        self.settings_content.add_widget(Txt("مدیریت کلمات تبلیغاتی", size=sp(16), bold=True, size_hint_y=None, height=dp(34)))
        self.keyword_input = Field("کلمه یا عبارت جدید", height=dp(46))
        self.settings_content.add_widget(self.keyword_input)
        self.settings_content.add_widget(ModernActionButton("＋ افزودن کلمه", self.add_keyword, primary=True))
        scroll, self.keyword_list = self.make_scroll_list()
        self.settings_content.add_widget(scroll)
        self.settings_content.add_widget(
            ModernActionButton("تغییر رمز عبور", self.open_change_password)
        )
        self.settings_content.add_widget(ModernActionButton("قفل کردن تنظیمات", self.lock_settings))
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
            row = RoundedPanel(orientation="horizontal", size_hint_y=None, height=dp(46), padding=[dp(10), dp(4)], spacing=dp(8), bg=SURFACE)
            row.add_widget(Txt(word, size=sp(12)))
            row.add_widget(ModernActionButton("حذف", lambda *_args, w=word: self.remove_keyword(w), height=dp(34), size_hint_x=None, width=dp(62)))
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
        try:
            from jnius import autoclass
            SmsManager = autoclass("android.telephony.SmsManager")
            manager = SmsManager.getDefault()
            parts = manager.divideMessage(message)
            if parts is not None and parts.size() > 1:
                manager.sendMultipartTextMessage(number, None, parts, None, None)
            else:
                manager.sendTextMessage(number, None, message, None, None)
            MESSAGES.append({"sender": number, "body": message, "time": int(time.time() * 1000), "type": "sent"})
            save_data()
            self.current_number = number
            self.current_name = self.contact_name(number)
            self.recipient_bar.height = 0
            self.chat_title.text = fa(self.current_name)
            self.chat_subtitle.text = fa(number)
            self.chat_recipient.text = ""
            self.chat_input.text = ""
            self.chat_input.hint_text = fa("نوشتن پیام…")
            self.refresh_chat_messages()
            self.set_status("درخواست ارسال به اندروید سپرده شد؛ تحویل مقصد هنوز تأیید نشده است.")
        except Exception as exc:
            self.set_status("ارسال انجام نشد: " + str(exc))

    def load_contacts_android(self):
        global CONTACTS
        try:
            from jnius import autoclass
            ContactsContract = autoclass("android.provider.ContactsContract$CommonDataKinds$Phone")
            resolver = mActivity.getContentResolver()
            cursor = resolver.query(ContactsContract.CONTENT_URI, None, None, None, "display_name COLLATE LOCALIZED ASC")
            results = []
            if cursor:
                name_col = cursor.getColumnIndex("display_name")
                number_col = cursor.getColumnIndex("data1")
                while cursor.moveToNext():
                    name = cursor.getString(name_col) if name_col >= 0 else ""
                    number = cursor.getString(number_col) if number_col >= 0 else ""
                    if number:
                        results.append({"name": str(name or number), "number": str(number)})
                cursor.close()
            unique = {}
            for item in results:
                unique[normalize_number(item["number"])] = item
            CONTACTS = sorted(unique.values(), key=lambda x: x["name"].lower())
            self.contacts_loaded = True
            Clock.schedule_once(lambda dt: self.refresh_contacts(), 0)
        except Exception as exc:
            print("Contacts query error:", exc)
            self.set_status("خواندن مخاطبین ناموفق بود: " + str(exc))

    def load_sms_android(self):
        try:
            from jnius import autoclass
            Uri = autoclass("android.net.Uri")
            uri = Uri.parse("content://sms")
            resolver = mActivity.getContentResolver()
            cursor = resolver.query(uri, ["address", "body", "date", "type"], None, None, "date DESC")
            loaded = []
            if cursor:
                while cursor.moveToNext():
                    address = cursor.getString(cursor.getColumnIndex("address"))
                    body = cursor.getString(cursor.getColumnIndex("body"))
                    date = cursor.getLong(cursor.getColumnIndex("date"))
                    kind = cursor.getInt(cursor.getColumnIndex("type"))
                    if not address or not body:
                        continue
                    if kind == 1 and any(word and word.lower() in str(body).lower() for word in SPAM_KEYWORDS):
                        continue
                    loaded.append({"sender": str(address), "body": str(body), "time": int(date), "type": "sent" if kind == 2 else "received"})
                cursor.close()
            # Keep app-captured messages not present in the system provider.
            seen = {(normalize_number(x["sender"]), x["body"], int(x["time"])) for x in loaded}
            for item in MESSAGES:
                key = (normalize_number(item.get("sender")), item.get("body", ""), int(item.get("time", 0)))
                if key not in seen:
                    loaded.append(item)
            loaded.sort(key=lambda x: int(x.get("time", 0)))
            MESSAGES[:] = loaded[-1000:]
            save_data()
            self.sms_loaded = True
            Clock.schedule_once(lambda dt: self.refresh_conversations(), 0)
        except Exception as exc:
            print("SMS provider query error:", exc)
            self.set_status("خواندن صندوق پیامک ممکن نشد: " + str(exc))

    # -------- runtime permissions and SMS receiver --------
    def on_start(self):
        if platform != "android":
            self.set_status("پیش‌نمایش آماده است؛ امکانات پیامک در اندروید فعال می‌شوند.")
            return
        if not ANDROID_READY:
            self.set_status("اتصال اندروید آماده نشد: " + android_import_error)
            return
        try:
            required = [Permission.READ_SMS, Permission.RECEIVE_SMS, Permission.SEND_SMS, Permission.READ_CONTACTS]
            request_permissions(required, self.permission_result)
        except Exception as exc:
            self.set_status("خطای درخواست مجوز: " + str(exc))
            
    def permission_result(self, permissions, grants):
        denied = [p for p, granted in zip(permissions, grants) if not granted]
        if denied:
            self.set_status("برای استفاده کامل، مجوز پیامک و مخاطبین باید تأیید شود.")
            return
        self.permission_ready = True
        self.set_status("مجوزها تأیید شدند؛ در حال خواندن پیام‌ها و مخاطبین…")
        import threading
        threading.Thread(target=self.load_contacts_android, daemon=True).start()
        threading.Thread(target=self.load_sms_android, daemon=True).start()
        Clock.schedule_once(lambda dt: self.start_receiver(), 2.0)
        
    def start_receiver(self):
        if not ANDROID_READY or self.receiver_started:
            return
        try:
            self.receiver = BroadcastReceiver(self.on_sms_received, actions=["android.provider.Telephony.SMS_RECEIVED"])
            self.receiver.start()
            self.receiver_started = True
            self.set_status("دریافت پیامک جدید فعال است.")
        except Exception as exc:
            self.set_status("فعال‌سازی دریافت پیامک ناموفق بود: " + str(exc))

    def stop_receiver(self):
        if self.receiver and self.receiver_started:
            try:
                self.receiver.stop()
            except Exception as exc:
                print("Receiver stop error:", exc)
            self.receiver_started = False

    def on_sms_received(self, context, intent):
        try:
            extras = intent.getExtras()
            if extras is None:
                return
            pdus = extras.get("pdus")
            if not pdus:
                return
            fmt = extras.getString("format") if extras.containsKey("format") else None
            for pdu in pdus:
                try:
                    try:
                        sms = SmsMessage.createFromPdu(pdu, fmt)
                    except Exception:
                        sms = SmsMessage.createFromPdu(pdu)
                    body = str(sms.getMessageBody() or "")
                    sender = str(sms.getOriginatingAddress() or "ناشناس")
                    if not body:
                        continue
                    spam = any(word and word.lower() in body.lower() for word in SPAM_KEYWORDS)
                    if spam:
                        Clock.schedule_once(lambda dt: self.set_status("یک پیام تبلیغاتی در فیلتر داخلی شناسایی شد."), 0)
                        continue
                    timestamp = int(sms.getTimestampMillis())
                    MESSAGES.append({"sender": sender, "body": body, "time": timestamp, "type": "received"})
                    save_data()
                    Clock.schedule_once(lambda dt: self.refresh_conversations(), 0)
                    if self.screen_manager.current == "chat" and normalize_number(sender) == normalize_number(self.current_number):
                        Clock.schedule_once(lambda dt: self.refresh_chat_messages(), 0)
                except Exception as exc:
                    print("SMS PDU error:", exc)
        except Exception as exc:
            print("SMS receiver error:", exc)

    def on_pause(self):
        self.stop_receiver()
        return True

    def on_resume(self):
        if platform == "android" and self.permission_ready:
            self.start_receiver()
            Clock.schedule_once(lambda dt: self.load_sms_android(), 0.3)

    def on_stop(self):
        self.stop_receiver()
        save_data()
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


# تشخیص خطاهای هنگام ساخت صفحات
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


# تشخیص خطاهای هنگام شروع برنامه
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


# تشخیص خطاهای دریافت مجوزها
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
    SmsApp().run()
