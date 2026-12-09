
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
from kivy.clock import Clock
from kivy.utils import platform

# ================= تنظیمات =================

SPAM_KEYWORDS = [
    'تبلیغ', 'تخفیف', 'فروش', 'حراج', 'کد تخفیف',
    'لغو ۱۱', 'لغو11', 'هدیه', 'جشنواره', 'برنده',
    'قرعه‌کشی', 'شارژ رایگان', 'اینترنت رایگان',
    'وام', 'سود', 'سرمایه‌گذاری', 'ثبت‌نام',
    'فرصت شغلی'
]

received_messages = []

# ================= اجزای اندروید =================

ANDROID_READY = False

if platform == 'android':
    try:
        from android.permissions import request_permissions, Permission
        from android.broadcast import BroadcastReceiver
        from jnius import autoclass

        PythonActivity = autoclass(
            'org.kivy.android.PythonActivity'
        )

        mActivity = PythonActivity.mActivity

        SmsMessage = autoclass(
            'android.telephony.SmsMessage'
        )

        ContentValues = autoclass(
            'android.content.ContentValues'
        )

        Telephony = autoclass(
            'android.provider.Telephony'
        )

        ANDROID_READY = True

    except Exception as e:
        print("Android initialization error:", e)


# ================= برنامه اصلی =================

class SmsApp(App):

    def build(self):

        self.title = 'پیام‌رسان هوشمند'

        self.receiver = None
        self.receiver_started = False

        self.layout = BoxLayout(
            orientation='vertical',
            padding=10,
            spacing=5
        )

        self.status_label = Label(
            text='در حال راه‌اندازی...',
            size_hint_y=None,
            height=55,
            halign='center'
        )

        self.layout.add_widget(self.status_label)

        self.tabs = TabbedPanel(
            do_default_tab=False
        )

        self.tabs.tab_width = 150

        # تب پیام‌ها
        inbox_tab = TabbedPanelItem(
            text='📥 پیام‌ها'
        )

        self._build_inbox_tab(inbox_tab)
        self.tabs.add_widget(inbox_tab)

        # تب ارسال
        send_tab = TabbedPanelItem(
            text='✉️ ارسال'
        )

        self._build_send_tab(send_tab)
        self.tabs.add_widget(send_tab)

        self.layout.add_widget(self.tabs)

        return self.layout

    # ================= تب پیام‌ها =================

    def _build_inbox_tab(self, tab):

        layout = BoxLayout(
            orientation='vertical',
            padding=5,
            spacing=5
        )

        scroll = ScrollView()

        self.msg_list = BoxLayout(
            orientation='vertical',
            size_hint_y=None,
            spacing=5
        )

        self.msg_list.bind(
            minimum_height=self.msg_list.setter('height')
        )

        scroll.add_widget(self.msg_list)
        layout.add_widget(scroll)

        refresh_btn = Button(
            text='🔄 بازخوانی لیست',
            size_hint_y=None,
            height=45
        )

        refresh_btn.bind(
            on_release=self.refresh_inbox
        )

        layout.add_widget(refresh_btn)

        tab.add_widget(layout)

        self.refresh_inbox()

    # ================= تب ارسال =================

    def _build_send_tab(self, tab):

        layout = BoxLayout(
            orientation='vertical',
            padding=10,
            spacing=10
        )

        self.recipient_input = TextInput(
            hint_text='شماره گیرنده',
            multiline=False,
            size_hint_y=None,
            height=45
        )

        self.message_input = TextInput(
            hint_text='متن پیامک',
            multiline=True,
            size_hint_y=None,
            height=120
        )

        send_btn = Button(
            text='📤 ارسال پیامک',
            size_hint_y=None,
            height=55
        )

        send_btn.bind(
            on_release=self.send_sms
        )

        layout.add_widget(
            Label(
                text='ارسال پیامک جدید:',
                size_hint_y=None,
                height=30
            )
        )

        layout.add_widget(self.recipient_input)
        layout.add_widget(self.message_input)
        layout.add_widget(send_btn)

        tab.add_widget(layout)

    # ================= شروع برنامه =================

    def on_start(self):

        if platform != 'android':
            self.status_label.text = 'برنامه در محیط غیراندروید اجرا شده است.'
            return

        if not ANDROID_READY:
            self.status_label.text = 'خطا در راه‌اندازی بخش اندروید'
            return

        try:
            permissions = [
                Permission.READ_SMS,
                Permission.RECEIVE_SMS,
                Permission.SEND_SMS
            ]

            request_permissions(
                permissions,
                self._on_permission_result
            )

        except Exception as e:
            self.status_label.text = f'خطای مجوزها: {e}'

    # ================= نتیجه مجوزها =================

    def _on_permission_result(self, permissions, grants):

        try:
            denied = [
                p for p, granted in zip(permissions, grants)
                if not granted
            ]

            if denied:
                self.status_label.text = (
                    'مجوزهای لازم تأیید نشدند:\n'
                    + ', '.join(denied)
                )
                return

            self.status_label.text = '✅ مجوزها تأیید شدند'

            Clock.schedule_once(
                lambda dt: self._start_receiver(),
                1
            )

        except Exception as e:
            self.status_label.text = f'خطای بررسی مجوز: {e}'

    # ================= دریافت پیامک =================

    def _start_receiver(self):

        if platform != 'android' or not ANDROID_READY:
            return

        if self.receiver_started:
            return

        try:
            self.receiver = BroadcastReceiver(
                self._on_sms_received,
                actions=[
                    'android.provider.Telephony.SMS_RECEIVED'
                ]
            )

            self.receiver.start()
            self.receiver_started = True

            self.status_label.text = (
                '✅ دریافت پیامک فعال است'
            )

        except Exception as e:
            self.status_label.text = (
                f'خطا در فعال‌سازی دریافت پیامک: {e}'
            )

    # ================= توقف دریافت =================

    def _stop_receiver(self):

        if self.receiver is not None and self.receiver_started:
            try:
                self.receiver.stop()
            except Exception as e:
                print("Receiver stop error:", e)

            self.receiver_started = False

    # ================= پردازش پیام دریافتی =================

    def _on_sms_received(self, context, intent):

        try:
            extras = intent.getExtras()

            if extras is None:
                return

            pdus = extras.get('pdus')

            if not pdus:
                return

            for pdu in pdus:

                try:
                    sms = SmsMessage.createFromPdu(pdu)

                    body = sms.getMessageBody()
                    sender = sms.getOriginatingAddress()
                    timestamp = sms.getTimestampMillis()

                    if not body:
                        continue

                    is_spam = any(
                        keyword in body
                        for keyword in SPAM_KEYWORDS
                    )

                    if is_spam:

                        Clock.schedule_once(
                            lambda dt, s=sender:
                            self._add_status_update(
                                f'🚫 پیام مشکوک از {s}'
                            ),
                            0
                        )

                    else:

                        received_messages.append(
                            (sender, body)
                        )

                        Clock.schedule_once(
                            lambda dt: self.refresh_inbox(),
                            0
                        )

                except Exception as e:
                    print("SMS processing error:", e)

        except Exception as e:
            print("SMS receiver error:", e)

    # ================= ذخیره پیام در صندوق سیستم =================

    def _save_to_inbox(self, address, body, timestamp):

        if platform != 'android' or not ANDROID_READY:
            return False

        try:
            resolver = mActivity.getContentResolver()

            values = ContentValues()

            values.put('address', str(address))
            values.put('body', str(body))
            values.put('date', int(timestamp))
            values.put('read', 0)
            values.put('seen', 0)
            values.put('type', 1)

            resolver.insert(
                Telephony.Sms.Inbox.CONTENT_URI,
                values
            )

            return True

        except Exception as e:
            print("SMS database error:", e)
            return False

    # ================= نمایش وضعیت =================

    def _add_status_update(self, text):

        self.status_label.text = text

    # ================= بازخوانی پیام‌ها =================

    def refresh_inbox(self, *args):

        self.msg_list.clear_widgets()

        if not received_messages:

            self.msg_list.add_widget(
                Label(
                    text='هنوز پیام عادی دریافت نشده است.',
                    size_hint_y=None,
                    height=50,
                    color=(0.5, 0.5, 0.5, 1)
                )
            )

            return

        for sender, body in reversed(received_messages[-50:]):

            text = f'📞 {sender}\n{body}'

            msg_label = Label(
                text=text,
                size_hint_y=None,
                height=80,
                halign='right',
                valign='middle'
            )

            msg_label.bind(
                size=msg_label.setter('text_size')
            )

            self.msg_list.add_widget(msg_label)

    # ================= ارسال پیامک =================

    def send_sms(self, instance):

        if platform != 'android':
            self.status_label.text = 'ارسال فقط در اندروید امکان‌پذیر است.'
            return

        recipient = self.recipient_input.text.strip()
        message = self.message_input.text.strip()

        if not recipient or not message:
            self.status_label.text = (
                '❌ شماره و متن پیام را وارد کنید'
            )
            return

        try:
            from plyer import sms

            sms.send(
                recipient=recipient,
                message=message
            )

            self.status_label.text = '✅ درخواست ارسال پیامک انجام شد'

        except Exception as e:
            self.status_label.text = f'❌ خطای ارسال: {e}'

    # ================= مدیریت وضعیت برنامه =================

    def on_pause(self):

        self._stop_receiver()
        return True

    def on_resume(self):

        if platform == 'android' and ANDROID_READY:
            self._start_receiver()

    def on_stop(self):

        self._stop_receiver()


# ================= اجرای برنامه =================

if __name__ == '__main__':

    try:
        SmsApp().run()

    except Exception as e:
        print("Application fatal error:", e)
        raise
