# -*- coding: utf-8 -*-
"""SmsMessenger - Kivy Android SMS client (fixed, optimized)."""
import os, json, time, re, functools, threading, traceback, hashlib, secrets
import hmac
from datetime import datetime
from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.core.clipboard import Clipboard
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

try:
    from kivy.uix.actionbar import ActionButton
    if not hasattr(ActionButton, 'inside_group'):
        ActionButton.inside_group = False
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(BASE_DIR, 'Vazirmatn-Regular.ttf')
FONT = 'Roboto'

try:
    if os.path.isfile(FONT_PATH):
        LabelBase.register(name='Vazirmatn', fn_regular=FONT_PATH)
        FONT = 'Vazirmatn'
except Exception as exc:
    print('Font registration:', exc)

try:
    import arabic_reshaper
    from bidi.algorithm import get_display

    def fa(value):
        value = str(value or '')
        try:
            return get_display(arabic_reshaper.reshape(value))
        except Exception:
            return value
except Exception:
    def fa(value):
        return str(value or '')

BG = (.957, .969, .984, 1)
SURFACE = (1, 1, 1, 1)
INK = (.10, .15, .23, 1)
MUTED = (.43, .49, .58, 1)
PRIMARY = (.22, .35, .91, 1)
PRIMARY_DARK = (.15, .25, .73, 1)
PALE_BLUE = (.91, .93, 1, 1)
GREEN = (.08, .58, .40, 1)
RED = (.78, .22, .25, 1)
BORDER = (.89, .91, .94, 1)

DEFAULT_KEYWORDS = [
    'تبلیغ', 'تخفیف', 'فروش', 'حراج', 'کد تخفیف',
    'لغو ۱۱', 'لغو11', 'هدیه', 'جشنواره', 'برنده',
    'قرعه‌کشی', 'شارژ رایگان', 'اینترنت رایگان',
    'وام', 'سود', 'سرمایه‌گذاری', 'ثبت‌نام', 'فرصت شغلی'
]


def app_data_dir():
    if platform == 'android':
        try:
            from android.storage import app_storage_path
            return app_storage_path()
        except Exception:
            pass
    return BASE_DIR


DATA_DIR = app_data_dir()
DATA_FILE = os.path.join(DATA_DIR, 'sms_data.json')

SPAM_KEYWORDS = list(DEFAULT_KEYWORDS)
MESSAGES = []
CONTACTS = []
BLOCKED_NUMBERS = set()

DELETED_SPAM_IDS = set()
DELETED_MESSAGE_IDS = set()
HIDDEN_CONVERSATIONS = set()
CLEARED_CONVERSATIONS = {}

# نگهداری گفتگو حتی پس از تخلیه تمام پیام‌ها
KNOWN_CONVERSATIONS = {}

_DATA_LOCK = threading.RLock()

PASSWORD_HASH = None
PASSWORD_SALT = None
NEED_SET_PASSWORD = False


@functools.lru_cache(maxsize=16384)
def _normalize_number_cached(number):
    return re.sub(r'[^0-9+]', '', str(number or ''))


def _normalize_number(number):
    if number is None:
        return ''
    value = str(number or '').translate(
        str.maketrans(
            '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩',
            '01234567890123456789'
        )
    )
    try:
        return _normalize_number_cached(value)
    except TypeError:
        return re.sub(r'[^0-9+]', '', value)


def canonical_phone(number):
    n = _normalize_number(number)
    if not n:
        return ''

    if n.startswith('+'):
        n = n[1:]

    if n.startswith('00'):
        n = n[2:]

    if n.startswith('98') and len(n) >= 11:
        n = '0' + n[2:]
    elif n.startswith('9') and len(n) == 10:
        n = '0' + n

    return n


def safe_timestamp(value):
    try:
        v = float(value or 0)
        return int(v) if v == v and abs(v) != float('inf') else 0
    except (ValueError, TypeError, OverflowError):
        return 0


def _message_id_raw(number, timestamp, body):
    raw = f'{canonical_phone(number)}|{safe_timestamp(timestamp)}|{body}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def message_id(item):
    cached = item.get('_id')
    if cached:
        return cached

    mid = _message_id_raw(
        item.get('sender') or item.get('address', ''),
        item.get('time', 0),
        str(item.get('body', ''))
    )

    try:
        item['_id'] = mid
    except Exception:
        pass

    return mid


def is_number_blocked(number):
    return bool(canonical_phone(number) in BLOCKED_NUMBERS)


def format_time(timestamp, full=False):
    try:
        v = float(timestamp or 0)
        if v > 10**11:
            v /= 1000
        return datetime.fromtimestamp(v).strftime(
            '%Y/%m/%d  %H:%M' if full else '%H:%M'
        )
    except Exception:
        return ''


def is_spam_body(body, keywords_lower=None):
    s = str(body or '').lower()

    if keywords_lower is None:
        keywords_lower = [
            str(w).lower()
            for w in SPAM_KEYWORDS if w
        ]

    return bool(s) and any(w and w in s for w in keywords_lower)


def is_message_spam(item, keywords_lower=None):
    if not isinstance(item, dict):
        return False

    if item.get('spam'):
        return True

    return is_spam_body(item.get('body', ''), keywords_lower)


def _valid_string_set(value):
    return set(
        x for x in value
        if isinstance(x, str) and x
    ) if isinstance(value, list) else set()


def _hash_password(password, salt):
    return hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        120000
    ).hex()


def set_password(password):
    global PASSWORD_HASH, PASSWORD_SALT, NEED_SET_PASSWORD
    PASSWORD_SALT = secrets.token_hex(16)
    PASSWORD_HASH = _hash_password(password, PASSWORD_SALT)
    NEED_SET_PASSWORD = False


def verify_password(password):
    if not PASSWORD_HASH or not PASSWORD_SALT:
        return False

    try:
        calculated = _hash_password(str(password), PASSWORD_SALT)
        return hmac.compare_digest(calculated, PASSWORD_HASH)
    except Exception:
        return False


def load_data():
    global SPAM_KEYWORDS, MESSAGES, BLOCKED_NUMBERS
    global DELETED_SPAM_IDS, DELETED_MESSAGE_IDS
    global HIDDEN_CONVERSATIONS, CLEARED_CONVERSATIONS
    global KNOWN_CONVERSATIONS
    global PASSWORD_HASH, PASSWORD_SALT, NEED_SET_PASSWORD

    try:
        if not os.path.isfile(DATA_FILE):
            with _DATA_LOCK:
                PASSWORD_HASH = None
                PASSWORD_SALT = None
                NEED_SET_PASSWORD = True
            return

        with open(DATA_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)

        if not isinstance(data, dict):
            raise ValueError('Invalid data file')

        words = data.get('keywords', DEFAULT_KEYWORDS)
        msgs = data.get('messages', [])

        if not isinstance(words, list):
            words = list(DEFAULT_KEYWORDS)

        words = [
            str(x).strip()
            for x in words
            if isinstance(x, (str, int, float)) and str(x).strip()
        ]

        if not isinstance(msgs, list):
            msgs = []

        msgs = [
            m for m in msgs
            if isinstance(m, dict)
            and (m.get('sender') or m.get('address'))
            and isinstance(m.get('body', ''), str)
        ]

        for m in msgs:
            m.pop('_id', None)

        ph = data.get('password_hash')
        ps = data.get('password_salt')
        legacy = data.get('password')

        cleared_raw = data.get('cleared_conversations', {})
        cleared = {}

        if isinstance(cleared_raw, dict):
            for k, v in cleared_raw.items():
                ck = canonical_phone(k)
                if ck:
                    cleared[ck] = safe_timestamp(v)

        elif isinstance(cleared_raw, list):
            for x in cleared_raw:
                ck = canonical_phone(x)
                if ck:
                    cleared[ck] = 0

        blocked_raw = data.get('blocked_numbers', [])
        hidden_raw = data.get('hidden_conversations', [])

        if not isinstance(blocked_raw, list):
            blocked_raw = []

        if not isinstance(hidden_raw, list):
            hidden_raw = []

        blocked = {
            canonical_phone(x)
            for x in blocked_raw
            if canonical_phone(x)
        }

        hidden = {
            canonical_phone(x)
            for x in hidden_raw
            if canonical_phone(x)
        }

        deleted_spam = _valid_string_set(
            data.get('deleted_spam_ids', [])
        )

        deleted_messages = _valid_string_set(
            data.get('deleted_message_ids', [])
        )

        # بازیابی فهرست گفتگوهای ثبت‌شده
        known_raw = data.get('known_conversations', {})
        known = {}

        if isinstance(known_raw, dict):
            for raw_key, value in known_raw.items():
                key = canonical_phone(raw_key)

                if not key:
                    continue

                if isinstance(value, dict):
                    number = str(value.get('number') or raw_key)
                    name = str(value.get('name') or number)
                else:
                    number = str(raw_key)
                    name = number

                known[key] = {
                    'number': number,
                    'name': name
                }

        # گفتگوهای موجود در پیام‌ها نیز ثبت شوند
        for item in msgs:
            raw = str(
                item.get('sender') or item.get('address') or ''
            ).strip()
            key = canonical_phone(raw)

            if key and key not in known:
                known[key] = {
                    'number': raw,
                    'name': raw
                }

        migrate_password = False

        with _DATA_LOCK:
            SPAM_KEYWORDS = words
            MESSAGES = msgs
            BLOCKED_NUMBERS = blocked
            DELETED_SPAM_IDS = deleted_spam
            DELETED_MESSAGE_IDS = deleted_messages
            HIDDEN_CONVERSATIONS = hidden
            CLEARED_CONVERSATIONS = cleared
            KNOWN_CONVERSATIONS = known

            if isinstance(ph, str) and ph and isinstance(ps, str) and ps:
                PASSWORD_HASH = ph
                PASSWORD_SALT = ps
                NEED_SET_PASSWORD = False

            elif isinstance(legacy, str) and legacy:
                PASSWORD_SALT = secrets.token_hex(16)
                PASSWORD_HASH = _hash_password(legacy, PASSWORD_SALT)
                NEED_SET_PASSWORD = False
                migrate_password = True

            else:
                PASSWORD_HASH = None
                PASSWORD_SALT = None
                NEED_SET_PASSWORD = True

        if migrate_password:
            if not save_data():
                print('Warning: Password migration save failed')

    except Exception as exc:
        print('Load error:', exc)

        with _DATA_LOCK:
            PASSWORD_HASH = None
            PASSWORD_SALT = None
            NEED_SET_PASSWORD = True


def save_data():
    temp = DATA_FILE + '.tmp'

    try:
        os.makedirs(DATA_DIR, exist_ok=True)

        with _DATA_LOCK:
            payload = {
                'keywords': list(SPAM_KEYWORDS),
                'messages': [
                    {k: v for k, v in m.items() if k != '_id'}
                    for m in MESSAGES if isinstance(m, dict)
                ],
                'password_hash': PASSWORD_HASH,
                'password_salt': PASSWORD_SALT,
                'blocked_numbers': sorted(BLOCKED_NUMBERS),
                'deleted_spam_ids': sorted(DELETED_SPAM_IDS),
                'deleted_message_ids': sorted(DELETED_MESSAGE_IDS),
                'hidden_conversations': sorted(HIDDEN_CONVERSATIONS),
                'cleared_conversations': dict(CLEARED_CONVERSATIONS),
                'known_conversations': {
                    k: dict(v)
                    for k, v in KNOWN_CONVERSATIONS.items()
                }
            }

            with open(temp, 'w', encoding='utf-8') as f:
                json.dump(
                    payload,
                    f,
                    ensure_ascii=False,
                    separators=(',', ':')
                )
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp, DATA_FILE)

        return True

    except Exception as exc:
        print('Save error:', exc)

        try:
            if os.path.exists(temp):
                os.remove(temp)
        except Exception:
            pass

        return False


ANDROID_READY = False
BroadcastReceiver = None
SmsMessage = None
PythonActivity = None
mActivity = None
android_import_error = ''

if platform == 'android':
    try:
        from android.permissions import request_permissions, Permission
        from android.broadcast import BroadcastReceiver as _BroadcastReceiver
        from jnius import autoclass

        BroadcastReceiver = _BroadcastReceiver
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        mActivity = PythonActivity.mActivity
        SmsMessage = autoclass('android.telephony.SmsMessage')
        ANDROID_READY = True

    except Exception as exc:
        android_import_error = str(exc)


class RoundedPanel(BoxLayout):
    def __init__(self, bg=SURFACE, radius=dp(18), **kwargs):
        super().__init__(**kwargs)
        self._bg = bg

        with self.canvas.before:
            self._color = Color(*bg)
            self._rect = RoundedRectangle(
                pos=self.pos,
                size=self.size,
                radius=[radius]
            )

        self.bind(pos=self._sync_bg, size=self._sync_bg)

    def _sync_bg(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size


# ردیف قابل لمس؛ برای انتخاب پیام تبلیغاتی و بازکردن گفتگو
class InteractivePanel(RoundedPanel):
    def __init__(
        self,
        on_tap=None,
        on_long_press=None,
        long_press_time=.65,
        **kwargs
    ):
        super().__init__(**kwargs)

        self.on_tap_callback = on_tap
        self.on_long_press_callback = on_long_press
        self.long_press_time = long_press_time

        self._touch_uid = None
        self._touch_start = None
        self._long_event = None
        self._long_fired = False
        self._moved = False

    def _cancel_long_press(self):
        if self._long_event:
            self._long_event.cancel()
            self._long_event = None

    def _fire_long_press(self, *_):
        self._long_event = None

        if self._touch_uid is None or self._moved:
            return

        self._long_fired = True

        if self.on_long_press_callback:
            self.on_long_press_callback()

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self._cancel_long_press()
            self._touch_uid = touch.uid
            self._touch_start = touch.pos
            self._long_fired = False
            self._moved = False

            if self.on_long_press_callback:
                self._long_event = Clock.schedule_once(
                    self._fire_long_press,
                    self.long_press_time
                )

        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if self._touch_uid == touch.uid and self._touch_start:
            dx = abs(touch.x - self._touch_start[0])
            dy = abs(touch.y - self._touch_start[1])

            if dx > dp(12) or dy > dp(12):
                self._moved = True
                self._cancel_long_press()

        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if self._touch_uid == touch.uid:
            self._cancel_long_press()

            should_tap = (
                not self._moved
                and not self._long_fired
                and self.collide_point(*touch.pos)
            )

            self._touch_uid = None
            self._touch_start = None

            if should_tap and self.on_tap_callback:
                self.on_tap_callback()
                return True

            return True

        return super().on_touch_up(touch)


class MessageBubble(RoundedPanel):
    def __init__(self, on_long_press=None, **kwargs):
        super().__init__(**kwargs)
        self.on_long_press = on_long_press
        self._hold_event = None
        self._touch_uid = None
        self._touch_start_pos = None
        self._hold_triggered = False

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
                .65
            )

        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if self._touch_uid == touch.uid and self._touch_start_pos:
            if (
                abs(touch.x - self._touch_start_pos[0]) > dp(12)
                or abs(touch.y - self._touch_start_pos[1]) > dp(12)
            ):
                self._cancel_hold()
                self._touch_uid = None

        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if self._touch_uid == touch.uid:
            self._cancel_hold()
            self._touch_uid = None

        return super().on_touch_up(touch)


class Txt(Label):
    def __init__(
        self,
        text='',
        size=sp(14),
        color=INK,
        bold=False,
        align='right',
        shorten=True,
        **kwargs
    ):
        super().__init__(**kwargs)
        self.text = fa(text)
        self.font_name = FONT
        self.font_size = size
        self.color = color
        self.bold = bold
        self.halign = align
        self.valign = 'middle'
        self.shorten = shorten
        self.bind(size=self._fit)

    def _fit(self, *_):
        self.text_size = (
            max(0, self.width - dp(2)),
            None if getattr(self, '_unbounded_text_height', False)
            else self.height
        )


class ModernActionButton(Label):
    def __init__(
        self,
        text,
        callback=None,
        primary=False,
        height=dp(46),
        **kwargs
    ):
        super().__init__(**kwargs)

        self.register_event_type('on_release')
        self._pressed = False

        self.text = fa(text)
        self.font_name = FONT
        self.font_size = sp(14)
        self.bold = True
        self.halign = 'center'
        self.valign = 'middle'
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

        self.bind(
            pos=self.update_background,
            size=self.update_background
        )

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

            try:
                touch.grab(self)
            except Exception:
                pass

            return True

        return super().on_touch_down(touch)

    def on_touch_up(self, touch):
        grabbed = getattr(touch, 'grab_current', None) is self

        if self._pressed and (
            grabbed or self.collide_point(*touch.pos)
        ):
            self._pressed = False
            self.bg_color.rgba = self.normal_color

            if grabbed:
                try:
                    touch.ungrab(self)
                except Exception:
                    pass

            if self.collide_point(*touch.pos):
                self.dispatch('on_release')

            return True

        return super().on_touch_up(touch)


class Field(TextInput):
    def __init__(
        self,
        hint='',
        multiline=False,
        height=dp(48),
        rtl=True,
        **kwargs
    ):
        super().__init__(**kwargs)

        self.hint_text = fa(hint)
        self.font_name = FONT
        self.font_size = sp(15)
        self.foreground_color = INK
        self.cursor_color = PRIMARY
        self.hint_text_color = MUTED

        self.background_normal = ''
        self.background_active = ''
        self.background_color = (.96, .97, .99, 1)
        self.padding = [
            dp(14), dp(12), dp(14), dp(12)
        ]

        self.multiline = multiline
        self.size_hint_y = None
        self.height = height
        self.halign = 'right' if rtl else 'left'

        try:
            self.base_direction = 'rtl' if rtl else 'ltr'
        except Exception:
            pass

        self.write_tab = False


class EmptyState(BoxLayout):
    def __init__(self, title, detail='', **kwargs):
        super().__init__(
            orientation='vertical',
            padding=dp(24),
            spacing=dp(8),
            **kwargs
        )

        self.add_widget(Widget(size_hint_y=.35))
        self.add_widget(Txt(
            '✉',
            size=sp(42),
            color=PRIMARY,
            align='center',
            shorten=False,
            size_hint_y=None,
            height=dp(60)
        ))
        self.add_widget(Txt(
            title,
            size=sp(17),
            bold=True,
            align='center',
            shorten=False,
            size_hint_y=None,
            height=dp(34)
        ))

        if detail:
            self.add_widget(Txt(
                detail,
                size=sp(12),
                color=MUTED,
                align='center',
                shorten=False,
                size_hint_y=None,
                height=dp(54)
            ))

        self.add_widget(Widget(size_hint_y=.65))


def get_time_group(timestamp):
    try:
        v = float(timestamp)
        v = v / 1000 if v > 10**11 else v
        diff = (
            datetime.now().date()
            - datetime.fromtimestamp(v).date()
        ).days

        if diff == 0:
            return 'امروز'
        if diff == 1:
            return 'دیروز'
        if diff < 7:
            return 'این هفته'
        if diff < 30:
            return 'این ماه'

        return 'قدیمی‌تر'

    except Exception:
        return 'نامشخص'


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


class BlockedScreen(Screen):
    pass


ANDROID_READY = False
BroadcastReceiver = None
SmsMessage = None
PythonActivity = None
mActivity = None
android_import_error = ''

if platform == 'android':
    try:
        from android.permissions import request_permissions, Permission
        from android.broadcast import BroadcastReceiver as _BroadcastReceiver
        from jnius import autoclass

        BroadcastReceiver = _BroadcastReceiver
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        mActivity = PythonActivity.mActivity
        SmsMessage = autoclass('android.telephony.SmsMessage')
        ANDROID_READY = True

    except Exception as exc:
        android_import_error = str(exc)


class SmsApp(App):
    EMOJIS = [
        '😀', '😂', '😊', '😍', '🥰', '😘', '😉', '😎',
        '😭', '😅', '❤️', '💕', '👍', '🙏', '👏', '🎉',
        '🔥', '✨', '🌹', '🌸', '☀️', '🌙', '💯', '🤔',
        '🙌', '💚', '💙', '😴', '🥳', '🤝'
    ]

    def _is_default_sms_app(self):
        if platform != 'android' or not ANDROID_READY:
            return False

        try:
            from jnius import autoclass

            activity = autoclass(
                'org.kivy.android.PythonActivity'
            ).mActivity

            sdk = int(
                autoclass('android.os.Build$VERSION').SDK_INT
            )

            if sdk >= 29:
                rm = activity.getSystemService('role')
                RoleManager = autoclass(
                    'android.app.role.RoleManager'
                )

                return bool(
                    rm
                    and rm.isRoleAvailable(RoleManager.ROLE_SMS)
                    and rm.isRoleHeld(RoleManager.ROLE_SMS)
                )

            return str(
                autoclass(
                    'android.provider.Telephony$Sms'
                ).getDefaultSmsPackage(activity) or ''
            ) == str(activity.getPackageName())

        except Exception as exc:
            print('SMS role check:', exc)
            return False

    def _insert_sent_sms_provider(self, number, body, timestamp):
        if not self._is_default_sms_app():
            return True

        try:
            from jnius import autoclass

            activity = autoclass(
                'org.kivy.android.PythonActivity'
            ).mActivity

            values = autoclass(
                'android.content.ContentValues'
            )()

            values.put('address', str(number))
            values.put('body', str(body))
            values.put('date', int(timestamp))
            values.put('date_sent', int(timestamp))
            values.put('read', 1)
            values.put('seen', 1)
            values.put('type', 2)

            return activity.getContentResolver().insert(
                autoclass('android.net.Uri').parse(
                    'content://sms/sent'
                ),
                values
            ) is not None

        except Exception as exc:
            print('Provider insert:', exc)
            return False

    def start_java_sms_bridge(self):
        try:
            from jnius import autoclass

            a = autoclass(
                'org.kivy.android.PythonActivity'
            ).mActivity

            prefs = a.getSharedPreferences('sms_bridge', 0)
            pending = str(prefs.getString('pending', '') or '')

            if not pending:
                return

            parsed = []

            for line in pending.splitlines():
                p = line.split('|||', 2)

                if len(p) == 3 and p[0].strip() and p[2].strip():
                    parsed.append((
                        p[0].strip(),
                        p[2].replace('\r', ' ').strip(),
                        safe_timestamp(p[1])
                    ))

            if parsed:
                Clock.schedule_once(
                    lambda dt, x=parsed: self._handle_incoming_sms(x),
                    0
                )

            prefs.edit().putString('pending', '').apply()

        except Exception:
            print('Java bridge:', traceback.format_exc())

    def build(self):
        self.title = 'پیام‌رسان'
        Window.clearcolor = BG

        try:
            Window.softinput_mode = 'below_target'
        except Exception:
            pass

        load_data()

        self.receiver = None
        self.receiver_started = False
        self.settings_unlocked = False
        self.current_number = ''
        self.current_name = ''
        self.permission_ready = False
        self.sms_timestamps = []

        # جلوگیری از ارسال دوباره با لمس سریع
        self._send_in_progress = False
        self._last_send_signature = None
        self._last_send_time = 0

        self.screen_manager = ScreenManager(
            transition=SlideTransition(duration=.12)
        )

        self.home = HomeScreen(name='home')
        self.chat = ChatScreen(name='chat')
        self.contacts_screen = ContactsScreen(name='contacts')
        self.settings_screen = SettingsScreen(name='settings')
        self.spam_screen = SpamScreen(name='spam')
        self.blocked_screen = BlockedScreen(name='blocked')

        for screen in (
            self.home,
            self.chat,
            self.contacts_screen,
            self.settings_screen,
            self.spam_screen,
            self.blocked_screen
        ):
            self.screen_manager.add_widget(screen)

        self.spam_selected_ids = set()
        self.spam_selection_mode = False

        self._conv_search_event = None
        self._contact_search_event = None

        self._contact_name_cache = {}
        self._build_contact_name_cache()

        self.build_home()
        self.build_chat()
        self.build_contacts()
        self.build_settings()
        self.build_spam_screen()
        self.build_blocked_screen()

        Window.bind(
            on_request_close=self.on_request_close,
            on_keyboard=self.on_keyboard
        )

        Clock.schedule_once(
            lambda dt: self.refresh_conversations(),
            .1
        )

        Clock.schedule_once(
            lambda dt: self.start_java_sms_bridge(),
            1.0
        )

        if NEED_SET_PASSWORD:
            Clock.schedule_once(
                lambda dt: self.force_set_password(),
                .2
            )

        return self.screen_manager

    def force_set_password(self, *_):
        c = BoxLayout(
            orientation='vertical',
            spacing=dp(10),
            padding=dp(14)
        )

        c.add_widget(Txt(
            'برای امنیت، یک رمز عبور تعیین کنید.',
            size=sp(13),
            color=INK,
            shorten=False,
            size_hint_y=None,
            height=dp(32)
        ))

        f1 = Field('رمز جدید', height=dp(46))
        f1.password = True

        f2 = Field('تکرار رمز جدید', height=dp(46))
        f2.password = True

        st = Txt(
            '',
            size=sp(11),
            color=RED,
            size_hint_y=None,
            height=dp(24)
        )

        c.add_widget(f1)
        c.add_widget(f2)
        c.add_widget(st)

        p = Popup(
            title='تعیین رمز عبور',
            content=c,
            size_hint=(.9, None),
            height=dp(300),
            auto_dismiss=False
        )

        def save(*_):
            global PASSWORD_HASH, PASSWORD_SALT, NEED_SET_PASSWORD

            new_password = f1.text.strip()
            confirm_password = f2.text.strip()

            if len(new_password) < 4:
                st.text = fa('رمز باید حداقل ۴ کاراکتر باشد.')
                return

            if new_password != confirm_password:
                st.text = fa('رمزها مطابقت ندارند.')
                return

            with _DATA_LOCK:
                old_hash = PASSWORD_HASH
                old_salt = PASSWORD_SALT
                old_need_set = NEED_SET_PASSWORD

                try:
                    set_password(new_password)

                    if not save_data():
                        PASSWORD_HASH = old_hash
                        PASSWORD_SALT = old_salt
                        NEED_SET_PASSWORD = old_need_set
                        st.text = fa(
                            'ذخیره رمز ناموفق بود. دوباره تلاش کنید.'
                        )
                        return

                except Exception:
                    PASSWORD_HASH = old_hash
                    PASSWORD_SALT = old_salt
                    NEED_SET_PASSWORD = old_need_set

                    print(
                        'Password save error:',
                        traceback.format_exc()
                    )

                    st.text = fa('خطا در تنظیم رمز عبور.')
                    return

            p.dismiss()
            self.set_status('رمز عبور تنظیم شد.')

        c.add_widget(
            ModernActionButton(
                'ذخیره رمز',
                save,
                primary=True
            )
        )

        c.add_widget(
            ModernActionButton(
                'انصراف',
                lambda *_: p.dismiss()
            )
        )

        p.open()

    def _build_contact_name_cache(self):
        self._contact_name_cache = {
            canonical_phone(c.get('number')): c.get('name')
            for c in CONTACTS
            if canonical_phone(c.get('number')) and c.get('name')
        }

    def _invalidate_contact_cache(self):
        self._build_contact_name_cache()

    def set_status(self, message):
        Clock.schedule_once(
            lambda dt, m=message: self._set_status_ui(m),
            0
        )
        print('STATUS:', message)

    def _set_status_ui(self, message):
        for name in (
            'status_text',
            'chat_status',
            'settings_status',
            'spam_status',
            'blocked_status'
        ):
            obj = getattr(self, name, None)

            if obj:
                try:
                    obj.text = fa(message)
                except Exception:
                    pass

    def make_scroll_list(self):
        scroll = ScrollView(
            do_scroll_x=False,
            bar_width=dp(3),
            scroll_type=['bars', 'content']
        )

        content = BoxLayout(
            orientation='vertical',
            size_hint_y=None,
            spacing=dp(9),
            padding=[dp(2), dp(4), dp(2), dp(12)]
        )

        content.bind(
            minimum_height=content.setter('height')
        )

        scroll.add_widget(content)
        return scroll, content

    def nav_button(self, label, icon, target, active=False):
        b = ModernActionButton(
            icon + '\n' + label,
            lambda *_: self.go(target),
            height=dp(60)
        )

        b.size_hint_x = 1
        b.font_size = sp(11)
        b.normal_color = (0, 0, 0, 0)
        b.down_color = BORDER
        b.bg_color.rgba = b.normal_color
        b.color = PRIMARY if active else MUTED

        return b

    def go(self, screen):
        self.screen_manager.current = screen

        if screen == 'home':
            self.refresh_conversations()

        elif screen == 'contacts':
            self.refresh_contacts()

        elif screen == 'settings':
            self.refresh_settings_view()

        elif screen == 'spam':
            self.refresh_spam_view()

        elif screen == 'blocked':
            self.refresh_blocked_view()

    def on_keyboard(
        self,
        window,
        key,
        scancode,
        codepoint,
        modifiers
    ):
        if key == 27:
            if self.screen_manager.current == 'home':
                return False

            if self.screen_manager.current == 'settings':
                self.settings_unlocked = False

            if self.screen_manager.current == 'chat':
                self.current_number = ''
                self.current_name = ''

            self.go('home')
            return True

        return False

    def on_request_close(self, *args, **kwargs):
        if self.screen_manager.current != 'home':
            if self.screen_manager.current == 'settings':
                self.settings_unlocked = False

            if self.screen_manager.current == 'chat':
                self.current_number = ''
                self.current_name = ''

            self.go('home')
            return True

        return False

    def _schedule_conv_search(self, *_):
        if self._conv_search_event:
            self._conv_search_event.cancel()

        self._conv_search_event = Clock.schedule_once(
            lambda dt: self.refresh_conversations(),
            .22
        )

    def _schedule_contact_search(self, *_):
        if self._contact_search_event:
            self._contact_search_event.cancel()

        self._contact_search_event = Clock.schedule_once(
            lambda dt: self.refresh_contacts(),
            .22
        )

    def build_home(self):
        root = BoxLayout(
            orientation='vertical',
            padding=[dp(16), dp(12), dp(16), dp(6)],
            spacing=dp(8)
        )

        header = BoxLayout(
            size_hint_y=None,
            height=dp(54),
            spacing=dp(8)
        )

        header.add_widget(
            Txt('پیام‌رسان', size=sp(23), bold=True)
        )

        header.add_widget(
            ModernActionButton(
                '＋ پیام جدید',
                self.open_contacts,
                primary=True,
                height=dp(42),
                size_hint_x=None,
                width=dp(116)
            )
        )

        root.add_widget(header)

        self.status_text = Txt(
            'در حال آماده‌سازی…',
            size=sp(11),
            color=MUTED,
            size_hint_y=None,
            height=dp(22)
        )

        root.add_widget(self.status_text)

        panel = RoundedPanel(
            orientation='horizontal',
            size_hint_y=None,
            height=dp(48),
            padding=[dp(12), dp(2)],
            spacing=dp(8)
        )

        panel.add_widget(
            Txt(
                '⌕',
                size=sp(22),
                color=MUTED,
                align='center',
                size_hint_x=None,
                width=dp(24)
            )
        )

        self.conversation_search = Field(
            'جست‌وجوی نام یا شماره',
            height=dp(42)
        )

        self.conversation_search.background_color = (0, 0, 0, 0)
        self.conversation_search.bind(
            text=self._schedule_conv_search
        )

        panel.add_widget(self.conversation_search)
        root.add_widget(panel)

        self.conversation_scroll, self.conversation_list = (
            self.make_scroll_list()
        )

        root.add_widget(self.conversation_scroll)

        nav = BoxLayout(
            size_hint_y=None,
            height=dp(60),
            spacing=dp(4)
        )

        nav.add_widget(
            self.nav_button('گفتگوها', '▤', 'home', True)
        )
        nav.add_widget(
            self.nav_button('مخاطبین', '♙', 'contacts')
        )
        nav.add_widget(
            self.nav_button('تنظیمات', '⚙', 'settings')
        )

        root.add_widget(nav)
        self.home.add_widget(root)

    def build_chat(self):
        root = BoxLayout(
            orientation='vertical',
            padding=[dp(12), dp(8), dp(12), dp(8)],
            spacing=dp(8)
        )

        header = BoxLayout(
            size_hint_y=None,
            height=dp(54),
            spacing=dp(8)
        )

        header.add_widget(
            ModernActionButton(
                '‹ بازگشت',
                lambda *_: self.go('home'),
                height=dp(42),
                size_hint_x=None,
                width=dp(94)
            )
        )

        self.chat_title = Txt(
            'گفتگو',
            size=sp(17),
            bold=True,
            shorten=False
        )

        header.add_widget(self.chat_title)

        self.chat_block_button = ModernActionButton(
            'مسدودسازی',
            self.toggle_current_block,
            height=dp(42),
            size_hint_x=None,
            width=dp(94)
        )

        header.add_widget(self.chat_block_button)
        root.add_widget(header)

        self.recipient_bar = BoxLayout(
            orientation='vertical',
            size_hint_y=None,
            height=0
        )

        self.chat_recipient = Field(
            'شماره گیرنده',
            height=dp(44),
            rtl=False
        )

        self.recipient_bar.add_widget(self.chat_recipient)
        root.add_widget(self.recipient_bar)

        self.chat_scroll, self.chat_messages = self.make_scroll_list()
        self.chat_scroll.scroll_y = 0
        root.add_widget(self.chat_scroll)

        self.chat_status = Txt(
            '',
            size=sp(10),
            color=MUTED,
            size_hint_y=None,
            height=dp(18)
        )

        root.add_widget(self.chat_status)

        composer = RoundedPanel(
            orientation='horizontal',
            size_hint_y=None,
            height=dp(62),
            padding=[dp(7), dp(7)],
            spacing=dp(5)
        )

        self.chat_input = Field(
            'نوشتن پیام…',
            height=dp(46)
        )

        composer.add_widget(self.chat_input)

        # دکمه‌ها دارای عنوان واضح هستند
        composer.add_widget(
            ModernActionButton(
                'چسباندن',
                self.paste_into_message,
                height=dp(46),
                size_hint_x=None,
                width=dp(76)
            )
        )

        composer.add_widget(
            ModernActionButton(
                'شکلک',
                self.open_emoji_picker,
                height=dp(46),
                size_hint_x=None,
                width=dp(64)
            )
        )

        composer.add_widget(
            ModernActionButton(
                'ارسال',
                self.send_from_chat,
                primary=True,
                height=dp(46),
                size_hint_x=None,
                width=dp(68)
            )
        )

        root.add_widget(composer)
        self.chat.add_widget(root)

    def build_contacts(self):
        root = BoxLayout(
            orientation='vertical',
            padding=[dp(16), dp(12), dp(16), dp(8)],
            spacing=dp(8)
        )

        h = BoxLayout(
            size_hint_y=None,
            height=dp(48)
        )

        h.add_widget(
            Txt('مخاطبین', size=sp(22), bold=True)
        )

        h.add_widget(
            ModernActionButton(
                'بازگشت',
                lambda *_: self.go('home'),
                height=dp(40),
                size_hint_x=None,
                width=dp(82)
            )
        )

        root.add_widget(h)

        self.contact_search = Field(
            'جست‌وجوی مخاطب یا شماره',
            height=dp(48)
        )

        self.contact_search.bind(
            text=self._schedule_contact_search
        )

        root.add_widget(self.contact_search)

        self.contacts_scroll, self.contacts_list = self.make_scroll_list()
        root.add_widget(self.contacts_scroll)

        self.contacts_screen.add_widget(root)

    def build_settings(self):
        root = BoxLayout(
            orientation='vertical',
            padding=[dp(16), dp(12), dp(16), dp(10)],
            spacing=dp(9)
        )

        h = BoxLayout(
            size_hint_y=None,
            height=dp(48)
        )

        h.add_widget(
            Txt('تنظیمات', size=sp(22), bold=True)
        )

        h.add_widget(
            ModernActionButton(
                'بازگشت',
                lambda *_: self.go('home'),
                height=dp(40),
                size_hint_x=None,
                width=dp(82)
            )
        )

        root.add_widget(h)

        # فقط یک ScrollView اصلی؛ بدون اسکرول تو در تو
        self.settings_scroll = ScrollView(
            do_scroll_x=False,
            do_scroll_y=True,
            bar_width=dp(5),
            scroll_type=['bars', 'content']
        )

        self.settings_content = BoxLayout(
            orientation='vertical',
            spacing=dp(9),
            size_hint_y=None
        )

        self.settings_content.bind(
            minimum_height=self.settings_content.setter('height')
        )

        self.settings_scroll.add_widget(self.settings_content)
        root.add_widget(self.settings_scroll)

        self.settings_screen.add_widget(root)
        self.refresh_settings_view()

    def build_spam_screen(self):
        root = BoxLayout(
            orientation='vertical',
            padding=[dp(16), dp(12), dp(16), dp(10)],
            spacing=dp(9)
        )

        h = BoxLayout(
            size_hint_y=None,
            height=dp(48)
        )

        h.add_widget(
            Txt('پیام‌های تبلیغاتی', size=sp(20), bold=True)
        )

        h.add_widget(
            ModernActionButton(
                'بازگشت',
                lambda *_: self.go('settings'),
                height=dp(40),
                size_hint_x=None,
                width=dp(82)
            )
        )

        root.add_widget(h)

        self.spam_status = Txt(
            '',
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
            ModernActionButton('انتخاب', self.toggle_spam_selection)
        )

        actions.add_widget(
            ModernActionButton('حذف', self.delete_selected_spam)
        )

        actions.add_widget(
            ModernActionButton(
                'ذخیره',
                self.save_spam_changes,
                primary=True
            )
        )

        root.add_widget(actions)

        # نگهداری مستقیم مرجع ScrollView
        self.spam_scroll, self.spam_list = self.make_scroll_list()
        root.add_widget(self.spam_scroll)

        self.spam_screen.add_widget(root)

    def build_blocked_screen(self):
        root = BoxLayout(
            orientation='vertical',
            padding=[dp(16), dp(12), dp(16), dp(10)],
            spacing=dp(9)
        )

        h = BoxLayout(
            size_hint_y=None,
            height=dp(48)
        )

        h.add_widget(
            Txt('شماره‌های مسدودشده', size=sp(19), bold=True)
        )

        h.add_widget(
            ModernActionButton(
                'بازگشت',
                lambda *_: self.go('settings'),
                height=dp(40),
                size_hint_x=None,
                width=dp(82)
            )
        )

        root.add_widget(h)

        self.blocked_status = Txt(
            '',
            size=sp(11),
            color=MUTED,
            size_hint_y=None,
            height=dp(24)
        )

        root.add_widget(self.blocked_status)

        self.blocked_scroll, self.blocked_list = self.make_scroll_list()
        root.add_widget(self.blocked_scroll)

        self.blocked_screen.add_widget(root)
