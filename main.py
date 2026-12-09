
import os
import json
import time

from kivy.app import App
from kivy.lang import Builder
from kivy.clock import Clock
from kivy.utils import platform
from kivy.core.text import LabelBase
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem

# ================ فونت و فارسی‌سازی ================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(BASE_DIR, "Vazirmatn-Regular.ttf")

try:
    LabelBase.register(
        name="Vazirmatn",
        fn_regular=FONT_PATH
    )
    FONT_READY = os.path.exists(FONT_PATH)
except Exception:
    FONT_READY = False

try:
    import arabic_reshaper
    from bidi.algorithm import get_display

    def fa(text):
        text = str(text)
        return get_display(arabic_reshaper.reshape(text))

except Exception:
    def fa(text):
        return str(text)


FONT = "Vazirmatn" if FONT_READY else "Roboto"

# ================ تنظیمات ذخیره‌سازی ================

DEFAULT_KEYWORDS = [
    "تبلیغ", "تخفیف", "فروش", "حراج",
    "کد تخفیف", "لغو ۱۱", "لغو11",
    "هدیه", "جشنواره", "برنده",
    "قرعه‌کشی", "شارژ رایگان",
    "اینترنت رایگان", "وام", "سود",
    "سرمایه‌گذاری", "ثبت‌نام", "فرصت شغلی"
]

PASSWORD = "1234"

received_messages = []
spam_count = 0


def data_directory():
    if platform == "android":
        try:
            from android.storage import app_storage_path
            return app_storage_path()
        except Exception:
            pass
    return BASE_DIR


DATA_DIR = data_directory()
DATA_FILE = os.path.join(DATA_DIR, "sms_data.json")


def load_data():
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        keywords = data.get("keywords", DEFAULT_KEYWORDS)
        messages = data.get("messages", [])

        return keywords, messages

    except Exception:
        return list(DEFAULT_KEYWORDS), []


def save_data():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)

        data = {
            "keywords": SPAM_KEYWORDS,
            "messages": received_messages[-200:]
        }

        temp_file = DATA_FILE + ".tmp"

        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

        os.replace(temp_file, DATA_FILE)

    except Exception as e:
        print("Save error:", e)


SPAM_KEYWORDS, received_messages = load_data()

# ================ اندروید ================

ANDROID_READY = False
receiver = None
receiver_started = False
mActivity = None
SmsMessage = None

if platform == "android":
    try:
        from android.permissions import (
            request_permissions,
            Permission
        )
        from android.broadcast import BroadcastReceiver
        from jnius import autoclass

        PythonActivity = autoclass(
            "org.kivy.android.PythonActivity"
        )

        mActivity = PythonActivity.mActivity

        SmsMessage = autoclass(
            "android.telephony.SmsMessage"
        )

        ANDROID_READY = True

    except Exception as e:
        print("Android initialization error:", e)


# ================ ابزارهای رابط کاربری ================

def make_label(text, height=None, size=16, color=(0.12, 0.15, 0.2, 1)):
    widget = Label(
        text=fa(text),
        font_name=FONT,
        font_size=size,
        color=color,
        halign="right",
        valign="middle"
    )

    if height is not None:
        widget.size_hint_y = None
        widget.height = height

    widget.bind(size=lambda obj, value: setattr(obj, "text_size", value))
    return widget


def make_button(text, callback, height=48):
    btn = Button(
        text=fa(text),
        font_name=FONT,
        font_size=16,
        size_hint_y=None,
        height=height
    )
    btn.bind(on_release=callback)
    return btn


def make_input(hint, multiline=False, height=48):
    return TextInput(
        hint_text=fa(hint),
        font_name=FONT,
        font_size=16,
        multiline=multiline,
        halign="right",
        size_hint_y=None,
        height=height,
        padding=(10, 12)
    )


# ================ برنامه اصلی ================

class SmsApp(App):

    def build(self):
        self.title = "پیام‌رسان هوشمند"
        self.receiver = None
        self.settings_unlocked = False

        root = BoxLayout(
            orientation="vertical",
            padding=8,
            spacing=6
        )

        self.status_label = make_label(
            "در حال راه‌اندازی برنامه...",
            height=48,
            size=14
        )
        root.add_widget(self.status_label)

        self.tabs = TabbedPanel(
            do_default_tab=False,
            tab_width=120
        )

        inbox_tab = TabbedPanelItem(text=fa("پیام‌ها"))
        send_tab = TabbedPanelItem(text=fa("ارسال"))
        settings_tab = TabbedPanelItem(text=fa("تنظیمات"))

        self.build_inbox(inbox_tab)
        self.build_send(send_tab)
        self.build_settings(settings_tab)

        self.tabs.add_widget(inbox_tab)
        self.tabs.add_widget(send_tab)
        self.tabs.add_widget(settings_tab)

        root.add_widget(self.tabs)

        return root

    # ================ صندوق پیام‌ها ================

    def build_inbox(self, tab):
        layout = BoxLayout(
            orientation="vertical",
            padding=6,
            spacing=6
        )

        self.msg_list = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=5
        )

        self.msg_list.bind(
            minimum_height=self.msg_list.setter("height")
        )

        scroll = ScrollView()
        scroll.add_widget(self.msg_list)
        layout.add_widget(scroll)

        layout.add_widget(
            make_button("بازخوانی پیام‌ها", self.refresh_inbox)
        )

        tab.add_widget(layout)
        self.refresh_inbox()

    def refresh_inbox(self, *args):
        self.msg_list.clear_widgets()

        if not received_messages:
            self.msg_list.add_widget(
                make_label(
                    "هنوز پیام عادی دریافت نشده است.",
                    height=55
                )
            )
            return

        for item in reversed(received_messages[-50:]):
            sender = item.get("sender", "")
            body = item.get("body", "")

            card = BoxLayout(
                orientation="vertical",
                size_hint_y=None,
                height=100,
                padding=8,
                spacing=3
            )

            card.add_widget(
                make_label("فرستنده: " + sender, height=35, size=14)
            )

            card.add_widget(
                make_label(body, height=60, size=15)
            )

            self.msg_list.add_widget(card)

    # ================ ارسال پیامک ================

    def build_send(self, tab):
        layout = BoxLayout(
            orientation="vertical",
            padding=12,
            spacing=10
        )

        layout.add_widget(
            make_label("ارسال پیامک جدید", height=40, size=18)
        )

        self.recipient_input = make_input(
            "شماره گیرنده",
            multiline=False
        )

        self.message_input = make_input(
            "متن پیامک را بنویسید",
            multiline=True,
            height=150
        )

        layout.add_widget(self.recipient_input)
        layout.add_widget(self.message_input)

        layout.add_widget(
            make_button("ارسال پیامک", self.send_sms, 55)
        )

        tab.add_widget(layout)

    def send_sms(self, instance):
        if platform != "android":
            self.set_status("ارسال پیامک فقط در اندروید امکان‌پذیر است.")
            return

        recipient = self.recipient_input.text.strip()
        message = self.message_input.text.strip()

        if not recipient or not message:
            self.set_status("شماره و متن پیام را وارد کنید.")
            return

        try:
            from plyer import sms

            sms.send(
                recipient=recipient,
                message=message
            )

            self.set_status("درخواست ارسال پیامک ثبت شد.")
            self.message_input.text = ""

        except Exception as e:
            self.set_status("خطا در ارسال: " + str(e))

    # ================ تنظیمات ================

    def build_settings(self, tab):
        self.settings_layout = BoxLayout(
            orientation="vertical",
            padding=10,
            spacing=8
        )

        self.settings_layout.add_widget(
            make_label("تنظیمات برنامه", height=45, size=19)
        )

        self.settings_layout.add_widget(
            make_label(
                "برای ورود به تنظیمات، رمز عبور را وارد کنید.",
                height=45
            )
        )

        self.password_input = make_input(
            "رمز عبور",
            multiline=False
        )
        self.password_input.password = True

        self.settings_layout.add_widget(self.password_input)

        self.settings_layout.add_widget(
            make_button("ورود به تنظیمات", self.unlock_settings)
        )

        tab.add_widget(self.settings_layout)

    def unlock_settings(self, instance):
        if self.password_input.text != PASSWORD:
            self.set_status("رمز عبور اشتباه است.")
            self.password_input.text = ""
            return

        self.settings_unlocked = True
        self.password_input.text = ""
        self.show_keyword_settings()

    def show_keyword_settings(self):
        self.settings_layout.clear_widgets()

        self.settings_layout.add_widget(
            make_label("مدیریت کلمات تبلیغاتی", height=45, size=18)
        )

        self.keyword_input = make_input(
            "کلمه تبلیغاتی جدید",
            multiline=False
        )
        self.settings_layout.add_widget(self.keyword_input)

        self.settings_layout.add_widget(
            make_button("افزودن کلمه", self.add_keyword)
        )

        self.keyword_list = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=4
        )
        self.keyword_list.bind(
            minimum_height=self.keyword_list.setter("height")
        )

        scroll = ScrollView()
        scroll.add_widget(self.keyword_list)
        self.settings_layout.add_widget(scroll)

        self.settings_layout.add_widget(
            make_button("قفل کردن تنظیمات", self.lock_settings)
        )

        self.refresh_keywords()

    def refresh_keywords(self):
        self.keyword_list.clear_widgets()

        for keyword in SPAM_KEYWORDS:
            row = BoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=42,
                spacing=5
            )

            row.add_widget(
                make_label(keyword, size=14)
            )

            btn = Button(
                text=fa("حذف"),
                font_name=FONT,
                size_hint_x=None,
                width=70
            )

            btn.bind(
                on_release=lambda instance, word=keyword:
                self.remove_keyword(word)
            )

            row.add_widget(btn)
            self.keyword_list.add_widget(row)

    def add_keyword(self, instance):
        keyword = self.keyword_input.text.strip()

        if not keyword:
            self.set_status("ابتدا یک کلمه وارد کنید.")
            return

        if keyword in SPAM_KEYWORDS:
            self.set_status("این کلمه قبلاً ثبت شده است.")
            return

        SPAM_KEYWORDS.append(keyword)
        self.keyword_input.text = ""

        save_data()
        self.refresh_keywords()

        self.set_status("کلمه جدید اضافه شد.")

    def remove_keyword(self, keyword):
        if keyword in SPAM_KEYWORDS:
            SPAM_KEYWORDS.remove(keyword)

        save_data()
        self.refresh_keywords()

        self.set_status("کلمه حذف شد.")

    def lock_settings(self, instance):
        self.settings_unlocked = False
        self.settings_layout.clear_widgets()

        self.settings_layout.add_widget(
            make_label("تنظیمات قفل شد.", height=50)
        )

        self.password_input = make_input(
            "رمز عبور",
            multiline=False
        )
        self.password_input.password = True

        self.settings_layout.add_widget(self.password_input)

        self.settings_layout.add_widget(
            make_button("ورود به تنظیمات", self.unlock_settings)
        )

    # ================ دریافت پیامک ================

    def on_start(self):
        if platform != "android":
            self.set_status("برنامه در محیط اندروید اجرا نشده است.")
            return

        if not ANDROID_READY:
            self.set_status("راه‌اندازی بخش اندروید ناموفق بود.")
            return

        try:
            permissions = [
                Permission.READ_SMS,
                Permission.RECEIVE_SMS,
                Permission.SEND_SMS
            ]

            request_permissions(
                permissions,
                self.permission_result
            )

        except Exception as e:
            self.set_status("خطای مجوزها: " + str(e))

    def permission_result(self, permissions, grants):
        denied = [
            p for p, granted in zip(permissions, grants)
            if not granted
        ]

        if denied:
            self.set_status("مجوزهای لازم تأیید نشده‌اند.")
            return

        self.set_status("مجوزها تأیید شدند.")

        Clock.schedule_once(
            lambda dt: self.start_receiver(),
            1
        )

    def start_receiver(self):
        global receiver, receiver_started

        if not ANDROID_READY or receiver_started:
            return

        try:
            receiver = BroadcastReceiver(
                self.on_sms_received,
                actions=[
                    "android.provider.Telephony.SMS_RECEIVED"
                ]
            )

            receiver.start()
            receiver_started = True

            self.receiver = receiver

            self.set_status("دریافت پیامک فعال است.")

        except Exception as e:
            self.set_status("خطای دریافت پیامک: " + str(e))

    def stop_receiver(self):
        global receiver_started

        if self.receiver and receiver_started:
            try:
                self.receiver.stop()
            except Exception as e:
                print("Receiver stop error:", e)

            receiver_started = False

    def on_sms_received(self, context, intent):
        global spam_count

        try:
            extras = intent.getExtras()

            if extras is None:
                return

            pdus = extras.get("pdus")

            if not pdus:
                return

            for pdu in pdus:
                try:
                    sms = SmsMessage.createFromPdu(pdu)

                    body = sms.getMessageBody() or ""
                    sender = sms.getOriginatingAddress() or "ناشناس"

                    if not body:
                        continue

                    is_spam = any(
                        word.lower() in body.lower()
                        for word in SPAM_KEYWORDS
                    )

                    if is_spam:
                        spam_count += 1

                        Clock.schedule_once(
                            lambda dt:
                            self.set_status("یک پیام تبلیغاتی شناسایی شد."),
                            0
                        )

                        continue

                    received_messages.append({
                        "sender": str(sender),
                        "body": str(body),
                        "time": int(time.time())
                    })

                    save_data()

                    Clock.schedule_once(
                        lambda dt: self.refresh_inbox(),
                        0
                    )

                except Exception as e:
                    print("SMS item error:", e)

        except Exception as e:
            print("SMS receiver error:", e)

    # ================ وضعیت و چرخه برنامه ================

    def set_status(self, text):
        self.status_label.text = fa(text)

    def on_pause(self):
        self.stop_receiver()
        return True

    def on_resume(self):
        if platform == "android":
            self.start_receiver()

    def on_stop(self):
        self.stop_receiver()
        save_data()


if __name__ == "__main__":
    SmsApp().run()
