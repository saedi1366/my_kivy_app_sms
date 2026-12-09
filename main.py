import platform
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
from kivy.clock import Clock
from kivy.utils import platform

if platform == 'android':
    from android.permissions import request_permissions, Permission
    from android.broadcast import BroadcastReceiver
    from jnius import autoclass
    from android import mActivity

    Telephony = autoclass('android.provider.Telephony')
    SmsMessage = autoclass('android.telephony.SmsMessage')
    ContentValues = autoclass('android.content.ContentValues')

# ========== کلمات کلیدی اسپم (قابل ویرایش از داخل برنامه) ==========
SPAM_KEYWORDS = [
    'تبلیغ', 'تخفیف', 'فروش', 'حراج', 'کد تخفیف', 'لغو ۱۱', 'لغو11',
    'هدیه', 'جشنواره', 'برنده', 'قرعه‌کشی', 'شارژ رایگان', 'اینترنت رایگان',
    'وام', 'سود', 'سرمایه‌گذاری', 'ثبت‌نام', 'فرصت شغلی'
]

# ========== ذخیره‌سازی پیام‌های عادی ==========
received_messages = []  # لیست تاپل‌های (فرستنده، متن، زمان)

class SmsApp(App):
    def build(self):
        self.title = 'پیام‌رسان هوشمند'
        self.layout = BoxLayout(orientation='vertical', padding=10, spacing=5)

        # ========== نوار وضعیت ==========
        self.status_label = Label(
            text='در حال راه‌اندازی...',
            size_hint_y=None, height=50, halign='center'
        )
        self.layout.add_widget(self.status_label)

        # ========== تب‌ها ==========
        self.tabs = TabbedPanel(do_default_tab=False)
        self.tabs.tab_width = 150

        # تب پیام‌ها
        tab_inbox = TabbedPanelItem(text='📥 پیام‌ها')
        self._build_inbox_tab(tab_inbox)
        self.tabs.add_widget(tab_inbox)

        # تب ارسال
        tab_send = TabbedPanelItem(text='✉️ ارسال')
        self._build_send_tab(tab_send)
        self.tabs.add_widget(tab_send)

        self.layout.add_widget(self.tabs)

        self.receiver = None
        return self.layout

    def _build_inbox_tab(self, tab):
        layout = BoxLayout(orientation='vertical', padding=5, spacing=5)

        # لیست پیام‌ها
        scroll = ScrollView(size_hint=(1, 1))
        self.msg_list = BoxLayout(orientation='vertical', size_hint_y=None, spacing=5)
        self.msg_list.bind(minimum_height=self.msg_list.setter('height'))
        scroll.add_widget(self.msg_list)
        layout.add_widget(scroll)

        # دکمه بازخوانی
        refresh_btn = Button(text='🔄 بازخوانی لیست', size_hint_y=None, height=45)
        refresh_btn.bind(on_release=self.refresh_inbox)
        layout.add_widget(refresh_btn)

        tab.add_widget(layout)

    def _build_send_tab(self, tab):
        layout = BoxLayout(orientation='vertical', padding=10, spacing=10)

        self.recipient_input = TextInput(hint_text='شماره گیرنده', multiline=False, size_hint_y=None, height=45)
        self.message_input = TextInput(hint_text='متن پیامک', multiline=True, size_hint_y=None, height=100)

        send_btn = Button(text='📤 ارسال پیامک', size_hint_y=None, height=55)
        send_btn.bind(on_release=self.send_sms)

        layout.add_widget(Label(text='ارسال پیامک جدید:', size_hint_y=None, height=30))
        layout.add_widget(self.recipient_input)
        layout.add_widget(self.message_input)
        layout.add_widget(send_btn)

        tab.add_widget(layout)

    def on_start(self):
        if platform == 'android':
            perms = [
                Permission.READ_SMS, Permission.RECEIVE_SMS,
                Permission.SEND_SMS, Permission.WRITE_SMS,
                Permission.POST_NOTIFICATIONS
            ]
            request_permissions(perms, self._on_permission_result)

    def _on_permission_result(self, permissions, grants):
        if all(grants):
            self.status_label.text = '✅ مجوزها تأیید شد'
            Clock.schedule_once(lambda dt: self._start_receiver(), 0.5)
        else:
            denied = [p for p, g in zip(permissions, grants) if not g]
            self.status_label.text = f'❌ مجوز رد شد:\n{denied}'

    def _start_receiver(self):
        try:
            self.receiver = BroadcastReceiver(
                self._on_sms_received,
                actions=['sms_deliver', 'sms_received']
            )
            self.receiver.start()
            self.status_label.text = '✅ فیلتر فعال | برنامه را پیامک پیش‌فرض کنید'
        except Exception as e:
            self.status_label.text = f'خطا: {e}'

    def _on_sms_received(self, context, intent):
        pdus = intent.getExtras().get('pdus')
        if not pdus:
            return

        for pdu in pdus:
            sms = SmsMessage.createFromPdu(pdu)
            body = sms.getMessageBody()
            sender = sms.getOriginatingAddress()
            timestamp = sms.getTimestampMillis()

            is_spam = any(kw in body for kw in SPAM_KEYWORDS)

            if is_spam:
                # اسپم: ذخیره نمی‌شود (مسدود می‌شود)
                Clock.schedule_once(lambda dt: self._add_status_update(f'🚫 اسپم مسدود شد از {sender}'), 0)
            else:
                # پیام عادی: در دیتابیس سیستم ذخیره می‌شود و در لیست برنامه نمایش داده می‌شود
                self._save_to_inbox(sender, body, timestamp)
                received_messages.append((sender, body))
                Clock.schedule_once(lambda dt: self.refresh_inbox(), 0)

    def _save_to_inbox(self, address, body, timestamp):
        try:
            resolver = mActivity.getContentResolver()
            values = ContentValues()
            values.put('address', address)
            values.put('body', body)
            values.put('date', timestamp)
            values.put('read', 0)
            values.put('seen', 0)
            values.put('type', 1)
            resolver.insert(Telephony.Sms.Inbox.CONTENT_URI, values)
        except Exception as e:
            print(f'خطا در ذخیره: {e}')

    def _add_status_update(self, text):
        self.status_label.text = text

    def refresh_inbox(self, *args):
        self.msg_list.clear_widgets()
        if not received_messages:
            self.msg_list.add_widget(Label(text='هیچ پیام عادی دریافت نشده.', size_hint_y=None, height=40, color=(0.5, 0.5, 0.5, 1)))
            return

        for sender, body in reversed(received_messages[-50:]):  # آخرین ۵۰ پیام
            msg_label = Label(
                text=f'📞 {sender}\n{body[:80]}...' if len(body) > 80 else f'📞 {sender}\n{body}',
                size_hint_y=None, height=70, halign='right', valign='middle'
            )
            msg_label.bind(size=msg_label.setter('text_size'))
            self.msg_list.add_widget(msg_label)

    def send_sms(self, instance):
        if platform != 'android':
            return
        recipient = self.recipient_input.text.strip()
        message = self.message_input.text.strip()
        if not recipient or not message:
            self.status_label.text = '❌ شماره و متن را وارد کنید'
            return
        try:
            from plyer import sms
            sms.send(recipient=recipient, message=message)
            self.status_label.text = '✅ پیامک ارسال شد'
        except Exception as e:
            self.status_label.text = f'❌ خطا در ارسال: {e}'

    def on_pause(self):
        if self.receiver:
            self.receiver.stop()
        return True

    def on_resume(self):
        if self.receiver:
            self.receiver.start()

    def on_stop(self):
        if self.receiver:
            self.receiver.stop()

if __name__ == '__main__':
    SmsApp().run()