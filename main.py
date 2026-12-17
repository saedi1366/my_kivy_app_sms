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
    if not hasattr(ActionButton, 'inside_group'): ActionButton.inside_group = False
except Exception: pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(BASE_DIR, 'Vazirmatn-Regular.ttf')
FONT = 'Roboto'
try:
    if os.path.isfile(FONT_PATH):
        LabelBase.register(name='Vazirmatn', fn_regular=FONT_PATH); FONT = 'Vazirmatn'
except Exception as exc: print('Font registration:', exc)
try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    def fa(value):
        value = str(value or '')
        try: return get_display(arabic_reshaper.reshape(value))
        except Exception: return value
except Exception:
    def fa(value): return str(value or '')

BG=(.957,.969,.984,1); SURFACE=(1,1,1,1); INK=(.10,.15,.23,1); MUTED=(.43,.49,.58,1)
PRIMARY=(.22,.35,.91,1); PRIMARY_DARK=(.15,.25,.73,1); PALE_BLUE=(.91,.93,1,1)
GREEN=(.08,.58,.40,1); RED=(.78,.22,.25,1); BORDER=(.89,.91,.94,1)
DEFAULT_KEYWORDS=['تبلیغ','تخفیف','فروش','حراج','کد تخفیف','لغو ۱۱','لغو11','هدیه','جشنواره','برنده','قرعه‌کشی','شارژ رایگان','اینترنت رایگان','وام','سود','سرمایه‌گذاری','ثبت‌نام','فرصت شغلی']

def app_data_dir():
    if platform == 'android':
        try:
            from android.storage import app_storage_path
            return app_storage_path()
        except Exception: pass
    return BASE_DIR
DATA_DIR=app_data_dir(); DATA_FILE=os.path.join(DATA_DIR,'sms_data.json')
SPAM_KEYWORDS=list(DEFAULT_KEYWORDS); MESSAGES=[]; CONTACTS=[]; BLOCKED_NUMBERS=set()
DELETED_SPAM_IDS=set(); DELETED_MESSAGE_IDS=set(); HIDDEN_CONVERSATIONS=set()
UNREAD_MESSAGE_IDS=set()
# آخرین زمان همگام‌سازی موفق با صندوق پیامک اندروید (میلی‌ثانیه)
LAST_SMS_SYNC=0
CLEARED_CONVERSATIONS={}
_DATA_LOCK=threading.RLock()
PASSWORD_HASH=None; PASSWORD_SALT=None; NEED_SET_PASSWORD=False

@functools.lru_cache(maxsize=16384)
def _normalize_number_cached(number): return re.sub(r'[^0-9+]','',str(number or ''))
def _normalize_number(number):
    if number is None: return ''
    value=str(number or '').translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
    try: return _normalize_number_cached(value)
    except TypeError: return re.sub(r'[^0-9+]','',value)
def canonical_phone(number):
    n=_normalize_number(number)
    if not n: return ''
    if n.startswith('+'): n=n[1:]
    if n.startswith('00'): n=n[2:]
    if n.startswith('98') and len(n)>=11: n='0'+n[2:]
    elif n.startswith('9') and len(n)==10: n='0'+n
    return n

def canonical_address(value):
    """Normalize phone numbers while keeping alphanumeric SMS sender IDs distinct."""
    raw = str(value or '').strip()
    phone_like = bool(raw) and re.fullmatch(r'[0-9۰-۹٠-٩+()\- .]+', raw) is not None
    phone = canonical_phone(raw) if phone_like else ''
    return phone if phone else re.sub(r'\s+', ' ', raw).casefold()

def safe_timestamp(value):
    try:
        v=float(value or 0)
        return int(v) if v==v and abs(v)!=float('inf') else 0
    except (ValueError,TypeError,OverflowError): return 0

# تبلیغات فقط در حافظه داخلی برنامه ۷۲ ساعت نگهداری می‌شوند.
SPAM_RETENTION_SECONDS = 72 * 60 * 60

def timestamp_seconds(value):
    try:
        stamp = float(value or 0)
        if stamp != stamp or abs(stamp) == float('inf') or stamp <= 0:
            return 0
        # تاریخ‌های ContentResolver و SmsMessage معمولاً میلی‌ثانیه‌ای هستند.
        if stamp > 10**11:
            stamp /= 1000.0
        return int(stamp)
    except (TypeError, ValueError, OverflowError):
        return 0

def is_expired_spam(item, now=None, keywords_lower=None):
    if not is_message_spam(item, keywords_lower):
        return False
    stamp = timestamp_seconds(item.get('time'))
    if not stamp:
        # زمان نامعتبر را حذف نمی‌کنیم تا پیام سالم اشتباهی از دست نرود.
        return False
    current = int(time.time()) if now is None else int(now)
    return stamp <= current - SPAM_RETENTION_SECONDS

def prune_expired_spam(items, now=None, keywords_lower=None):
    kept = []
    removed_ids = set()
    removed_count = 0
    for item in items:
        if isinstance(item, dict) and is_expired_spam(item, now, keywords_lower):
            try:
                removed_ids.add(message_id(item))
            except Exception:
                pass
            removed_count += 1
        else:
            kept.append(item)
    return kept, removed_ids, removed_count
def _message_id_raw(number,timestamp,body):
    raw=f'{canonical_address(number)}|{safe_timestamp(timestamp)}|{body}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()
def message_id(item):
    cached=item.get('_id')
    if cached: return cached
    mid=_message_id_raw(item.get('sender') or item.get('address',''),item.get('time',0),str(item.get('body','')))
    try: item['_id']=mid
    except Exception: pass
    return mid
def is_number_blocked(number): return bool(canonical_address(number) in BLOCKED_NUMBERS)
def format_time(timestamp,full=False):
    try:
        v=float(timestamp or 0)
        if v>10**11: v/=1000
        return datetime.fromtimestamp(v).strftime('%Y/%m/%d  %H:%M' if full else '%H:%M')
    except Exception: return ''
def is_spam_body(body,keywords_lower=None):
    s=str(body or '').lower()
    if keywords_lower is None: keywords_lower=[str(w).lower() for w in SPAM_KEYWORDS if w]
    return bool(s) and any(w and w in s for w in keywords_lower)
def is_message_spam(item, keywords_lower=None):
    if not isinstance(item, dict):
        return False
    # پیام‌های ارسالی کاربر نباید صرفاً به‌خاطر داشتن واژه تبلیغاتی حذف شوند.
    if item.get('type') == 'sent':
        return False
    if item.get('spam'):
        return True
    return is_spam_body(item.get('body', ''), keywords_lower)
def _valid_string_set(value): return set(x for x in value if isinstance(x,str) and x) if isinstance(value,list) else set()
def _hash_password(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), 120000).hex()
def set_password(password):
    global PASSWORD_HASH,PASSWORD_SALT,NEED_SET_PASSWORD
    PASSWORD_SALT=secrets.token_hex(16); PASSWORD_HASH=_hash_password(password,PASSWORD_SALT); NEED_SET_PASSWORD=False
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
    global HIDDEN_CONVERSATIONS, CLEARED_CONVERSATIONS, UNREAD_MESSAGE_IDS, LAST_SMS_SYNC
    global PASSWORD_HASH, PASSWORD_SALT, NEED_SET_PASSWORD

    try:
        if not os.path.isfile(DATA_FILE):
            with _DATA_LOCK:
                UNREAD_MESSAGE_IDS = set()
                LAST_SMS_SYNC = 0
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

        # پاک‌سازی هنگام شروع؛ پیامک‌های عادی و پیام‌های با زمان نامعتبر حفظ می‌شوند.
        keywords_for_cleanup = [str(w).lower() for w in words if w]
        msgs, expired_spam_ids, expired_spam_count = prune_expired_spam(
            msgs, keywords_lower=keywords_for_cleanup
        )

        ph = data.get('password_hash')
        ps = data.get('password_salt')
        legacy = data.get('password')

        cleared_raw = data.get('cleared_conversations', {})
        cleared = {}

        if isinstance(cleared_raw, dict):
            for k, v in cleared_raw.items():
                ck = canonical_address(k)
                if ck:
                    cleared[ck] = safe_timestamp(v)

        elif isinstance(cleared_raw, list):
            for x in cleared_raw:
                ck = canonical_address(x)
                if ck:
                    cleared[ck] = 0

        blocked_raw = data.get('blocked_numbers', [])
        hidden_raw = data.get('hidden_conversations', [])

        if not isinstance(blocked_raw, list):
            blocked_raw = []

        if not isinstance(hidden_raw, list):
            hidden_raw = []

        blocked = set(
            canonical_address(x)
            for x in blocked_raw
            if canonical_address(x)
        )

        hidden = set(
            canonical_address(x)
            for x in hidden_raw
            if canonical_address(x)
        )

        deleted_spam = _valid_string_set(
            data.get('deleted_spam_ids', [])
        )

        deleted_messages = _valid_string_set(
            data.get('deleted_message_ids', [])
        )
        unread_messages = _valid_string_set(
            data.get('unread_message_ids', [])
        )
        last_sms_sync = safe_timestamp(data.get('last_sms_sync', 0))
        valid_message_ids = {message_id(m) for m in msgs}
        unread_messages.intersection_update(valid_message_ids)
        # شناسه‌های حذف‌شده را حتی پس از پایان دوره نگهداری حفظ می‌کنیم؛
        # همگام‌سازی بعدی نباید هیچ پیام حذف‌شده‌ای را دوباره وارد برنامه کند.

        migrate_password = False

        with _DATA_LOCK:
            SPAM_KEYWORDS = words
            MESSAGES = msgs
            BLOCKED_NUMBERS = blocked
            DELETED_SPAM_IDS = deleted_spam
            DELETED_MESSAGE_IDS = deleted_messages
            HIDDEN_CONVERSATIONS = hidden
            CLEARED_CONVERSATIONS = cleared
            UNREAD_MESSAGE_IDS = unread_messages
            LAST_SMS_SYNC = last_sms_sync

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

        if migrate_password or expired_spam_count:
            if not save_data():
                print('Warning: Startup data cleanup/save failed')

    except Exception as exc:
        print('Load error:', exc)

        with _DATA_LOCK:
            PASSWORD_HASH = None
            PASSWORD_SALT = None
            NEED_SET_PASSWORD = True

def save_data():
    temp=DATA_FILE+'.tmp'
    try:
        os.makedirs(DATA_DIR,exist_ok=True)
        with _DATA_LOCK:
            payload={'keywords':list(SPAM_KEYWORDS),
                'messages':[{k:v for k,v in m.items() if k!='_id'} for m in MESSAGES if isinstance(m,dict)],
                'password_hash':PASSWORD_HASH,'password_salt':PASSWORD_SALT,
                'blocked_numbers':sorted(BLOCKED_NUMBERS),
                'deleted_spam_ids':sorted(DELETED_SPAM_IDS),
                'deleted_message_ids':sorted(DELETED_MESSAGE_IDS),
                'unread_message_ids':sorted(UNREAD_MESSAGE_IDS),
                'last_sms_sync':int(LAST_SMS_SYNC or 0),
                'hidden_conversations':sorted(HIDDEN_CONVERSATIONS),
                'cleared_conversations':dict(CLEARED_CONVERSATIONS)}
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
        print('Save error:',exc)
        try:
            if os.path.exists(temp): os.remove(temp)
        except Exception: pass
        return False

ANDROID_READY=False; BroadcastReceiver=None; SmsMessage=None; PythonActivity=None; mActivity=None; android_import_error=''
if platform=='android':
    try:
        from android.permissions import request_permissions,Permission,check_permission
        from android.broadcast import BroadcastReceiver as _BroadcastReceiver
        from jnius import autoclass
        BroadcastReceiver=_BroadcastReceiver; PythonActivity=autoclass('org.kivy.android.PythonActivity'); mActivity=PythonActivity.mActivity
        SmsMessage=autoclass('android.telephony.SmsMessage'); ANDROID_READY=True
    except Exception as exc: android_import_error=str(exc)

class RoundedPanel(BoxLayout):
    def __init__(self,bg=SURFACE,radius=dp(18),**kwargs):
        super().__init__(**kwargs); self._bg=bg
        with self.canvas.before:
            self._color=Color(*bg); self._rect=RoundedRectangle(pos=self.pos,size=self.size,radius=[radius])
        self.bind(pos=self._sync_bg,size=self._sync_bg)
    def _sync_bg(self,*_): self._rect.pos=self.pos; self._rect.size=self.size

class MessageBubble(RoundedPanel):
    def __init__(self,on_long_press=None,**kwargs):
        super().__init__(**kwargs); self.on_long_press=on_long_press; self._hold_event=None; self._touch_uid=None; self._touch_start_pos=None; self._active_touch=None; self._hold_triggered=False
    def _cancel_hold(self):
        if self._hold_event: self._hold_event.cancel(); self._hold_event=None
    def _fire_long_press(self,*_):
        touch=self._active_touch; start=self._touch_start_pos
        self._hold_event=None
        if touch is None or start is None or touch.uid!=self._touch_uid:
            return
        if abs(touch.x-start[0])>dp(12) or abs(touch.y-start[1])>dp(12):
            self._touch_uid=None; self._active_touch=None; self._touch_start_pos=None
            return
        self._hold_triggered=True
        if self.on_long_press: self.on_long_press()
    def on_touch_down(self,touch):
        if self.collide_point(*touch.pos):
            self._cancel_hold(); self._hold_triggered=False; self._touch_uid=touch.uid; self._touch_start_pos=touch.pos; self._active_touch=touch
            try: touch.grab(self)
            except Exception: pass
            self._hold_event=Clock.schedule_once(self._fire_long_press,.55)
        return super().on_touch_down(touch)
    def on_touch_move(self,touch):
        if self._touch_uid==touch.uid and self._touch_start_pos and (abs(touch.x-self._touch_start_pos[0])>dp(12) or abs(touch.y-self._touch_start_pos[1])>dp(12)):
            self._cancel_hold(); self._touch_uid=None; self._active_touch=None; self._touch_start_pos=None
        return super().on_touch_move(touch)
    def on_touch_up(self,touch):
        if self._touch_uid==touch.uid:
            self._cancel_hold(); self._touch_uid=None; self._active_touch=None; self._touch_start_pos=None
            if getattr(touch,'grab_current',None) is self:
                try: touch.ungrab(self)
                except Exception: pass
        return super().on_touch_up(touch)

class Txt(Label):
    def __init__(self,text='',size=sp(14),color=INK,bold=False,align='right',shorten=True,**kwargs):
        super().__init__(**kwargs); self.text=fa(text); self.font_name=FONT; self.font_size=size; self.color=color; self.bold=bold; self.halign=align; self.valign='middle'; self.shorten=shorten
        self.bind(size=self._fit)
    def _fit(self,*_): self.text_size=(max(0,self.width-dp(2)),None if getattr(self,'_unbounded_text_height',False) else self.height)

class ModernActionButton(Label):
    def __init__(self,text,callback=None,primary=False,height=dp(46),**kwargs):
        super().__init__(**kwargs); self.register_event_type('on_release'); self._pressed=False; self.text=fa(text); self.font_name=FONT; self.font_size=sp(14); self.bold=True; self.halign='center'; self.valign='middle'; self.size_hint_y=None; self.height=height
        self.normal_color=PRIMARY if primary else PALE_BLUE; self.down_color=PRIMARY_DARK if primary else BORDER; self.color=SURFACE if primary else PRIMARY_DARK
        with self.canvas.before: self.bg_color=Color(*self.normal_color); self.bg_rect=RoundedRectangle(pos=self.pos,size=self.size,radius=[dp(12)])
        self.bind(pos=self.update_background,size=self.update_background)
        if callback: self.bind(on_release=callback)
    def update_background(self,*_): self.bg_rect.pos=self.pos; self.bg_rect.size=self.size
    def on_release(self,*args): pass
    def on_touch_down(self,touch):
        if self.collide_point(*touch.pos):
            self._pressed=True; self.bg_color.rgba=self.down_color
            try: touch.grab(self)
            except Exception: pass
            return True
        return super().on_touch_down(touch)
    def on_touch_up(self,touch):
        grabbed=getattr(touch,'grab_current',None) is self
        if self._pressed and (grabbed or self.collide_point(*touch.pos)):
            self._pressed=False; self.bg_color.rgba=self.normal_color
            if grabbed:
                try: touch.ungrab(self)
                except Exception: pass
            if self.collide_point(*touch.pos): self.dispatch('on_release')
            return True
        return super().on_touch_up(touch)

class Field(TextInput):
    def __init__(self,hint='',multiline=False,height=dp(48),rtl=True,**kwargs):
        super().__init__(**kwargs); self.hint_text=fa(hint); self.font_name=FONT; self.font_size=sp(15); self.foreground_color=INK; self.cursor_color=PRIMARY; self.hint_text_color=MUTED
        self.background_normal=''; self.background_active=''; self.background_color=(.96,.97,.99,1); self.padding=[dp(14),dp(12),dp(14),dp(12)]
        self.multiline=multiline; self.size_hint_y=None; self.height=height; self.halign='right' if rtl else 'left'
        try: self.base_direction='rtl' if rtl else 'ltr'
        except Exception: pass
        self.write_tab=False

class EmptyState(BoxLayout):
    def __init__(self,title,detail='',**kwargs):
        super().__init__(orientation='vertical',padding=dp(24),spacing=dp(8),**kwargs)
        self.add_widget(Widget(size_hint_y=.35)); self.add_widget(Txt('پیامک',size=sp(24),color=PRIMARY,align='center',shorten=False,size_hint_y=None,height=dp(60)))
        self.add_widget(Txt(title,size=sp(17),bold=True,align='center',shorten=False,size_hint_y=None,height=dp(34)))
        if detail: self.add_widget(Txt(detail,size=sp(12),color=MUTED,align='center',shorten=False,size_hint_y=None,height=dp(54)))
        self.add_widget(Widget(size_hint_y=.65))

def get_time_group(timestamp):
    try:
        v=float(timestamp); v=v/1000 if v>10**11 else v; diff=(datetime.now().date()-datetime.fromtimestamp(v).date()).days
        if diff==0:return 'امروز'
        if diff==1:return 'دیروز'
        if diff<7:return 'این هفته'
        if diff<30:return 'این ماه'
        return 'قدیمی‌تر'
    except Exception:return 'نامشخص'

class HomeScreen(Screen): pass
class ChatScreen(Screen): pass
class ContactsScreen(Screen): pass
class SettingsScreen(Screen): pass
class SpamScreen(Screen): pass
class BlockedScreen(Screen): pass

class SmsApp(App):
    def _is_default_sms_app(self):
        if platform!='android' or not ANDROID_READY:return False
        try:
            from jnius import autoclass
            activity=autoclass('org.kivy.android.PythonActivity').mActivity; sdk=int(autoclass('android.os.Build$VERSION').SDK_INT)
            if sdk>=29:
                rm=activity.getSystemService('role'); RoleManager=autoclass('android.app.role.RoleManager')
                return bool(rm and rm.isRoleAvailable(RoleManager.ROLE_SMS) and rm.isRoleHeld(RoleManager.ROLE_SMS))
            return str(autoclass('android.provider.Telephony$Sms').getDefaultSmsPackage(activity) or '')==str(activity.getPackageName())
        except Exception as exc: print('SMS role check:',exc); return False
    def _insert_sent_sms_provider(self,number,body,timestamp):
        if not self._is_default_sms_app():return True
        try:
            from jnius import autoclass
            activity=autoclass('org.kivy.android.PythonActivity').mActivity; values=autoclass('android.content.ContentValues')(); values.put('address',str(number)); values.put('body',str(body)); values.put('date',int(timestamp)); values.put('date_sent',int(timestamp)); values.put('read',1); values.put('seen',1); values.put('type',2)
            return activity.getContentResolver().insert(autoclass('android.net.Uri').parse('content://sms/sent'),values) is not None
        except Exception as exc: print('Provider insert:',exc); return False

    def request_default_sms(self):
        # مسیر قدیمی برای سازگاری؛ همه درخواست‌ها از یک تابع عبور می‌کنند.
        self.request_default_sms_role()

    def _request_sms_permissions(self):
        if self.permission_ready or getattr(self, '_permission_request_in_progress', False):
            return
        try:
            required = [Permission.READ_SMS, Permission.RECEIVE_SMS,
                        Permission.SEND_SMS, Permission.READ_CONTACTS]
            try:
                sdk = int(__import__('jnius').autoclass('android.os.Build$VERSION').SDK_INT)
                if sdk >= 33 and hasattr(Permission, 'POST_NOTIFICATIONS'):
                    required.append(Permission.POST_NOTIFICATIONS)
            except Exception:
                pass
            self._permission_request_in_progress = True
            request_permissions(required, self.permission_result)
        except Exception as exc:
            self._permission_request_in_progress = False
            self.set_status('خطای درخواست مجوزها: ' + str(exc))
    def start_java_sms_bridge(self):
        try:
            from jnius import autoclass

            a = autoclass('org.kivy.android.PythonActivity').mActivity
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

            if not parsed:
                return

            def process_pending(_dt, batch=parsed, snapshot=pending):
                try:
                    processed = self._handle_incoming_sms(batch)
                    if processed is False:
                        return
                    # فقط وقتی صف از زمان خواندن تغییر نکرده باشد پاکش کن؛
                    # پیام تازه‌ای که هم‌زمان رسیده نباید از بین برود.
                    current = str(prefs.getString('pending', '') or '')
                    if current == snapshot:
                        prefs.edit().putString('pending', '').commit()
                except Exception:
                    print('Java bridge processing:', traceback.format_exc())

            Clock.schedule_once(process_pending, 0)

        except Exception:
            print('Java bridge:', traceback.format_exc())
    def build(self):
        self.title='پیام‌رسان'; Window.clearcolor=BG
        try:Window.softinput_mode='below_target'
        except Exception:pass
        load_data(); self.receiver=None; self.receiver_started=False; self.settings_unlocked=False; self.current_number=''; self.current_name=''; self.permission_ready=False; self._permission_request_in_progress=False; self.sms_timestamps=[]
        self.screen_manager=ScreenManager(transition=SlideTransition(duration=.12))
        self.home=HomeScreen(name='home'); self.chat=ChatScreen(name='chat'); self.contacts_screen=ContactsScreen(name='contacts'); self.settings_screen=SettingsScreen(name='settings'); self.spam_screen=SpamScreen(name='spam'); self.blocked_screen=BlockedScreen(name='blocked')
        for s in (self.home,self.chat,self.contacts_screen,self.settings_screen,self.spam_screen,self.blocked_screen):self.screen_manager.add_widget(s)
        self.spam_selected_ids=set(); self.spam_selection_mode=False; self._send_in_progress=False; self._last_send_signature=''; self._last_send_time=0.0; self._conv_search_event=None; self._contact_search_event=None; self._contact_name_cache={}; self._build_contact_name_cache()
        self._spam_cleanup_running = False
        self.build_home()
        self.build_chat()
        self.build_contacts()
        self.build_settings()
        self.build_spam_screen()
        self.build_blocked_screen()
        Window.bind(on_request_close=self.on_request_close,on_keyboard=self.on_keyboard)
        Clock.schedule_once(lambda dt:self.refresh_conversations(),.1)
        Clock.schedule_once(lambda dt:self.start_java_sms_bridge(),1.0)
        # در زمان اجرای طولانی برنامه نیز هر ساعت تبلیغات منقضی پاک می‌شوند.
        Clock.schedule_once(self._schedule_spam_cleanup, 5)
        Clock.schedule_interval(self._schedule_spam_cleanup, 600)
        if NEED_SET_PASSWORD:
            Clock.schedule_once(lambda dt:self.force_set_password(),0.2)
        return self.screen_manager

    def _schedule_spam_cleanup(self, *_):
        if getattr(self, '_spam_cleanup_running', False):
            return
        self._spam_cleanup_running = True
        threading.Thread(target=self._spam_cleanup_worker, daemon=True).start()

    def _spam_cleanup_worker(self):
        changed = False
        try:
            with _DATA_LOCK:
                old_messages = list(MESSAGES)
                words = [str(w).lower() for w in SPAM_KEYWORDS if w]
                kept, expired_ids, removed_count = prune_expired_spam(
                    MESSAGES, keywords_lower=words
                )
                if removed_count:
                    old_deleted_spam = set(DELETED_SPAM_IDS)
                    MESSAGES[:] = kept
                    # شناسه‌های این تبلیغات دیگر لازم نیستند؛ Provider هم موارد
                    # قدیمی را در load_sms_android دوباره وارد نمی‌کند.
                    DELETED_SPAM_IDS.difference_update(expired_ids)
                    if not save_data():
                        MESSAGES[:] = old_messages
                        DELETED_SPAM_IDS.clear()
                        DELETED_SPAM_IDS.update(old_deleted_spam)
                    else:
                        changed = True
            if changed:
                def update_views(_dt):
                    self.spam_selected_ids.difference_update(expired_ids)
                    if self.screen_manager.current == 'spam':
                        self.refresh_spam_view()
                    self.refresh_conversations()
                Clock.schedule_once(update_views, 0)
        except Exception:
            print('Spam cleanup error:', traceback.format_exc())
        finally:
            self._spam_cleanup_running = False

    def force_set_password(self, *_):
        c = BoxLayout(orientation='vertical', spacing=dp(10), padding=dp(14))
        c.add_widget(Txt('برای امنیت، یک رمز عبور تعیین کنید.', size=sp(13), color=INK, shorten=False, size_hint_y=None, height=dp(32)))
        f1 = Field('رمز جدید', height=dp(46)); f1.password = True
        f2 = Field('تکرار رمز جدید', height=dp(46)); f2.password = True
        st = Txt('', size=sp(11), color=RED, size_hint_y=None, height=dp(24))
        c.add_widget(f1); c.add_widget(f2); c.add_widget(st)
        p = Popup(title='تعیین رمز عبور', content=c, size_hint=(.9, None), height=dp(300), auto_dismiss=False)
        def save(*_):
            global PASSWORD_HASH, PASSWORD_SALT, NEED_SET_PASSWORD
            new_password = f1.text.strip(); confirm_password = f2.text.strip()
            if len(new_password) < 4: st.text = fa('رمز باید حداقل ۴ کاراکتر باشد.'); return
            if new_password != confirm_password: st.text = fa('رمزها مطابقت ندارند.'); return
            with _DATA_LOCK:
                old_hash = PASSWORD_HASH; old_salt = PASSWORD_SALT; old_need_set = NEED_SET_PASSWORD
                try:
                    set_password(new_password)
                    if not save_data():
                        PASSWORD_HASH = old_hash; PASSWORD_SALT = old_salt; NEED_SET_PASSWORD = old_need_set
                        st.text = fa('ذخیره رمز ناموفق بود. دوباره تلاش کنید.'); return
                except Exception:
                    PASSWORD_HASH = old_hash; PASSWORD_SALT = old_salt; NEED_SET_PASSWORD = old_need_set
                    print('Password save error:', traceback.format_exc()); st.text = fa('خطا در تنظیم رمز عبور.'); return
            p.dismiss(); self.set_status('رمز عبور تنظیم شد.')
        c.add_widget(ModernActionButton('ذخیره رمز', save, primary=True))
        c.add_widget(ModernActionButton('انصراف', lambda *_: p.dismiss()))
        p.open()

    def _build_contact_name_cache(self):
        self._contact_name_cache={canonical_phone(c.get('number')):c.get('name') for c in CONTACTS if canonical_phone(c.get('number')) and c.get('name')}
    def _invalidate_contact_cache(self):self._build_contact_name_cache()
    def set_status(self,message):Clock.schedule_once(lambda dt,m=message:self._set_status_ui(m),0); print('STATUS:',message)
    def _set_status_ui(self,message):
        for name in ('status_text','chat_status','settings_status','spam_status','blocked_status'):
            obj=getattr(self,name,None)
            if obj:
                try:obj.text=fa(message)
                except Exception:pass
    def make_scroll_list(self):
        scroll=ScrollView(do_scroll_x=False,bar_width=dp(3),scroll_type=['bars','content']); content=BoxLayout(orientation='vertical',size_hint_y=None,spacing=dp(9),padding=[dp(2),dp(4),dp(2),dp(12)]); content.bind(minimum_height=content.setter('height')); scroll.add_widget(content); return scroll,content
    def nav_button(self,label,icon,target,active=False):
        b=ModernActionButton(icon+'\n'+label,lambda *_:self.go(target),height=dp(60)); b.size_hint_x=1; b.font_size=sp(11); b.normal_color=(0,0,0,0); b.down_color=BORDER; b.bg_color.rgba=b.normal_color; b.color=PRIMARY if active else MUTED; return b
    def go(self,screen):
        self.screen_manager.current=screen
        if screen=='home':self.refresh_conversations()
        elif screen=='contacts':self.refresh_contacts()
        elif screen=='settings':self.refresh_settings_view()
        elif screen=='spam':self.refresh_spam_view()
        elif screen=='blocked':self.refresh_blocked_view()
    def on_keyboard(self,window,key,scancode,codepoint,modifiers):
        if key==27:
            if self.screen_manager.current=='home':return False
            if self.screen_manager.current=='settings':self.settings_unlocked=False
            if self.screen_manager.current=='chat':self.current_number=''; self.current_name=''
            self.go('home'); return True
        return False
    def on_request_close(self,*args,**kwargs):
        if self.screen_manager.current!='home':
            if self.screen_manager.current=='settings':self.settings_unlocked=False
            if self.screen_manager.current=='chat':self.current_number=''; self.current_name=''
            self.go('home'); return True
        return False
    def _schedule_conv_search(self,*_):
        if self._conv_search_event:self._conv_search_event.cancel()
        self._conv_search_event=Clock.schedule_once(lambda dt:self.refresh_conversations(),.22)
    def _schedule_contact_search(self,*_):
        if self._contact_search_event:self._contact_search_event.cancel()
        self._contact_search_event=Clock.schedule_once(lambda dt:self.refresh_contacts(),.22)
    def build_home(self):
        root=BoxLayout(orientation='vertical',padding=[dp(16),dp(12),dp(16),dp(6)],spacing=dp(8)); header=BoxLayout(size_hint_y=None,height=dp(54),spacing=dp(8))
        header.add_widget(Txt('پیام‌رسان',size=sp(23),bold=True)); header.add_widget(ModernActionButton('＋ پیام جدید',self.open_contacts,primary=True,height=dp(42),size_hint_x=None,width=dp(116))); root.add_widget(header)
        self.status_text=Txt('در حال آماده‌سازی…',size=sp(11),color=MUTED,size_hint_y=None,height=dp(22)); root.add_widget(self.status_text)
        self.unread_text=Txt('',size=sp(12),color=PRIMARY,bold=True,size_hint_y=None,height=dp(0),opacity=0,shorten=False); root.add_widget(self.unread_text)
        panel=RoundedPanel(orientation='horizontal',size_hint_y=None,height=dp(48),padding=[dp(12),dp(2)],spacing=dp(8)); panel.add_widget(Txt('⌕',size=sp(22),color=MUTED,align='center',size_hint_x=None,width=dp(24)))
        self.conversation_search=Field('جست‌وجوی نام یا شماره',height=dp(42)); self.conversation_search.background_color=(0,0,0,0); self.conversation_search.bind(text=self._schedule_conv_search); panel.add_widget(self.conversation_search); root.add_widget(panel)
        self.conversation_scroll,self.conversation_list=self.make_scroll_list(); root.add_widget(self.conversation_scroll)
        nav=BoxLayout(size_hint_y=None,height=dp(60),spacing=dp(4)); nav.add_widget(self.nav_button('گفتگوها','▤','home',True)); nav.add_widget(self.nav_button('مخاطبین','♙','contacts')); nav.add_widget(self.nav_button('تنظیمات','⚙','settings')); root.add_widget(nav); self.home.add_widget(root)
    def build_chat(self):
        root=BoxLayout(orientation='vertical',padding=[dp(12),dp(8),dp(12),dp(8)],spacing=dp(8)); header=BoxLayout(size_hint_y=None,height=dp(54),spacing=dp(8))
        header.add_widget(ModernActionButton('‹ بازگشت',lambda *_:self.go('home'),height=dp(42),size_hint_x=None,width=dp(94)))
        self.chat_title=Txt('گفتگو',size=sp(17),bold=True,shorten=False); header.add_widget(self.chat_title)
        self.chat_block_button=ModernActionButton('مسدودسازی',self.toggle_current_block,height=dp(42),size_hint_x=None,width=dp(94)); header.add_widget(self.chat_block_button); root.add_widget(header)
        self.recipient_bar=BoxLayout(orientation='vertical',size_hint_y=None,height=0); self.chat_recipient=Field('شماره گیرنده',height=dp(44),rtl=False); self.recipient_bar.add_widget(self.chat_recipient); root.add_widget(self.recipient_bar)
        self.chat_scroll,self.chat_messages=self.make_scroll_list(); self.chat_scroll.scroll_y=0; root.add_widget(self.chat_scroll)
        self.chat_status=Txt('',size=sp(10),color=MUTED,size_hint_y=None,height=dp(18)); root.add_widget(self.chat_status)
        composer=RoundedPanel(orientation='horizontal',size_hint_y=None,height=dp(62),padding=[dp(7),dp(7)],spacing=dp(5))
        self.chat_input=Field('نوشتن پیام…',height=dp(46)); composer.add_widget(self.chat_input)
        composer.add_widget(ModernActionButton('چسباندن',self.paste_into_message,height=dp(46),size_hint_x=None,width=dp(76)))
        composer.add_widget(ModernActionButton('ارسال',self.send_from_chat,primary=True,height=dp(46),size_hint_x=None,width=dp(68))); root.add_widget(composer); self.chat.add_widget(root)
    def build_contacts(self):
        root=BoxLayout(orientation='vertical',padding=[dp(16),dp(12),dp(16),dp(8)],spacing=dp(8)); h=BoxLayout(size_hint_y=None,height=dp(48)); h.add_widget(Txt('مخاطبین',size=sp(22),bold=True)); h.add_widget(ModernActionButton('بازگشت',lambda *_:self.go('home'),height=dp(40),size_hint_x=None,width=dp(82))); root.add_widget(h)
        self.contact_search=Field('جست‌وجوی مخاطب یا شماره',height=dp(48)); self.contact_search.bind(text=self._schedule_contact_search); root.add_widget(self.contact_search); self.contacts_scroll,self.contacts_list=self.make_scroll_list(); root.add_widget(self.contacts_scroll); self.contacts_screen.add_widget(root)
    def build_settings(self):
        root = BoxLayout(orientation='vertical',padding=[dp(16), dp(12), dp(16), dp(10)],spacing=dp(9))
        h = BoxLayout(size_hint_y=None,height=dp(48))
        h.add_widget(Txt('تنظیمات', size=sp(22), bold=True))
        h.add_widget(ModernActionButton('بازگشت',lambda *_: self.go('home'),height=dp(40),size_hint_x=None,width=dp(82)))
        root.add_widget(h)
        settings_scroll = ScrollView(do_scroll_x=False,do_scroll_y=True,bar_width=dp(5),scroll_type=['bars', 'content'])
        self.settings_content = BoxLayout(orientation='vertical',spacing=dp(9),size_hint_y=None)
        self.settings_content.bind(minimum_height=self.settings_content.setter('height'))
        settings_scroll.add_widget(self.settings_content)
        root.add_widget(settings_scroll)
        self.settings_screen.add_widget(root)
        self.refresh_settings_view()
    def build_spam_screen(self):
        root=BoxLayout(orientation='vertical',padding=[dp(16),dp(12),dp(16),dp(10)],spacing=dp(9)); h=BoxLayout(size_hint_y=None,height=dp(48)); h.add_widget(Txt('پیام‌های تبلیغاتی',size=sp(20),bold=True)); h.add_widget(ModernActionButton('بازگشت',lambda *_:self.go('settings'),height=dp(40),size_hint_x=None,width=dp(82))); root.add_widget(h)
        self.spam_status=Txt('',size=sp(11),color=MUTED,size_hint_y=None,height=dp(26)); root.add_widget(self.spam_status)
        actions=BoxLayout(size_hint_y=None,height=dp(46),spacing=dp(6)); actions.add_widget(ModernActionButton('انتخاب',self.toggle_spam_selection)); actions.add_widget(ModernActionButton('حذف',self.delete_selected_spam)); actions.add_widget(ModernActionButton('ذخیره',self.save_spam_changes,primary=True)); root.add_widget(actions)
        self.spam_scroll,self.spam_list=self.make_scroll_list(); root.add_widget(self.spam_scroll); self.spam_screen.add_widget(root)
    def build_blocked_screen(self):
        root=BoxLayout(orientation='vertical',padding=[dp(16),dp(12),dp(16),dp(10)],spacing=dp(9)); h=BoxLayout(size_hint_y=None,height=dp(48)); h.add_widget(Txt('شماره‌های مسدودشده',size=sp(19),bold=True)); h.add_widget(ModernActionButton('بازگشت',lambda *_:self.go('settings'),height=dp(40),size_hint_x=None,width=dp(82))); root.add_widget(h)
        self.blocked_status=Txt('',size=sp(11),color=MUTED,size_hint_y=None,height=dp(24)); root.add_widget(self.blocked_status); self.blocked_scroll,self.blocked_list=self.make_scroll_list(); root.add_widget(self.blocked_scroll); self.blocked_screen.add_widget(root)
    def open_change_password(self,*_):
        if NEED_SET_PASSWORD:
            self.force_set_password();return
        c=BoxLayout(orientation='vertical',spacing=dp(10),padding=dp(14)); old=Field('رمز فعلی'); old.password=True; new=Field('رمز جدید'); new.password=True; confirm=Field('تکرار رمز جدید'); confirm.password=True; status=Txt('',color=RED,size_hint_y=None,height=dp(25))
        for x in (old,new,confirm,status):c.add_widget(x)
        p=Popup(title='تغییر رمز عبور',content=c,size_hint=(.9,None),height=dp(390),auto_dismiss=False)
        def save(*_):
            if not verify_password(old.text):status.text=fa('رمز فعلی اشتباه است.');return
            if len(new.text.strip())<4:status.text=fa('رمز جدید باید حداقل ۴ کاراکتر باشد.');return
            if new.text!=confirm.text:status.text=fa('رمزهای جدید مطابقت ندارند.');return
            old_hash,old_salt=PASSWORD_HASH,PASSWORD_SALT
            set_password(new.text.strip())
            if not save_data():
                globals()['PASSWORD_HASH']=old_hash; globals()['PASSWORD_SALT']=old_salt
                status.text=fa('ذخیره رمز ناموفق بود.');return
            p.dismiss();self.set_status('رمز عبور تغییر کرد.')
        c.add_widget(ModernActionButton('ذخیره رمز جدید',save,primary=True));c.add_widget(ModernActionButton('انصراف',lambda *_:p.dismiss()));p.open()

    def refresh_spam_view(self):
        if not hasattr(self,'spam_list'):return
        # ذخیره وضعیت اسکرول برای جلوگیری از پرش
        old_scroll = self.spam_scroll.scroll_y if hasattr(self, 'spam_scroll') else 1
        self.spam_list.clear_widgets()
        with _DATA_LOCK:
            words=[str(w).lower() for w in SPAM_KEYWORDS if w]
            rows = [
                m for m in MESSAGES
                if is_message_spam(m, words)
                and not is_expired_spam(m, keywords_lower=words)
                and not is_number_blocked(m.get('sender') or m.get('address'))
                and message_id(m) not in DELETED_SPAM_IDS
                and message_id(m) not in DELETED_MESSAGE_IDS
            ]
        rows.sort(key=lambda m:safe_timestamp(m.get('time')),reverse=True)
        visible_ids = {message_id(m) for m in rows}
        self.spam_selected_ids.intersection_update(visible_ids)
        self.spam_status.text=fa(f'{len(rows)} پیام تبلیغاتی')
        if not rows:
            self.spam_list.add_widget(EmptyState('صندوق تبلیغات خالی است','پیام‌های شناسایی‌شده در این قسمت نمایش داده می‌شوند.',size_hint_y=None,height=dp(180)))
            return
        for item in rows:
            mid=message_id(item); selected=mid in self.spam_selected_ids
            row=RoundedPanel(orientation='vertical',size_hint_y=None,height=dp(94),padding=[dp(12),dp(8)],spacing=dp(4),bg=PALE_BLUE if selected else SURFACE)
            row.add_widget(Txt(('[انتخاب‌شده] ' if selected else '[انتخاب] ')+str(item.get('sender') or item.get('address','')),size=sp(13),bold=True,color=PRIMARY,shorten=False))
            body=str(item.get('body','')); row.add_widget(Txt(body[:100]+('…' if len(body)>100 else ''),size=sp(12),color=INK,shorten=False)); row.add_widget(Txt(format_time(item.get('time'),True),size=sp(9),color=MUTED,shorten=False))
            row._spam_item = item; row._spam_id = mid
            row.bind(on_touch_down=self._spam_row_touch_down, on_touch_move=self._spam_row_touch_move, on_touch_up=self._spam_row_touch_up)
            self.spam_list.add_widget(row)
        # بازگردانی وضعیت اسکرول
        Clock.schedule_once(lambda dt: setattr(self.spam_scroll, 'scroll_y', old_scroll), 0)
    def _spam_row_touch_down(self, widget, touch):
        if not widget.collide_point(*touch.pos):
            return False
        # فقط ثبت زمان شروع برای تشخیص تاپ (بدون بلوک کردن اسکرول)
        widget._spam_down_pos = touch.pos
        widget._spam_down_uid = touch.uid
        widget._spam_moved = False
        widget._spam_down_time = time.time()
        return False  # اجازه بده اسکرول هم کار کند
    def _spam_row_touch_move(self, widget, touch):
        if getattr(widget, '_spam_down_uid', None) != touch.uid:
            return False
        down_pos = getattr(widget, '_spam_down_pos', None)
        if down_pos and (abs(touch.x - down_pos[0]) > dp(10) or abs(touch.y - down_pos[1]) > dp(10)):
            widget._spam_moved = True
        return False

    def _spam_row_touch_up(self, widget, touch):
        if not widget.collide_point(*touch.pos):
            return False
        down_pos = getattr(widget, '_spam_down_pos', None)
        same_touch = getattr(widget, '_spam_down_uid', None) == touch.uid
        moved = getattr(widget, '_spam_moved', False)
        widget._spam_down_pos = None
        widget._spam_down_uid = None
        if down_pos is None or not same_touch:
            return False
        # اگر حرکت زیاد بود = اسکرول، نه تاپ
        if moved or abs(touch.x - down_pos[0]) > dp(10) or abs(touch.y - down_pos[1]) > dp(10):
            return False
        ident = getattr(widget, '_spam_id', None)
        item = getattr(widget, '_spam_item', None)
        if ident is None or item is None:
            return False
        if self.spam_selection_mode:
            if ident in self.spam_selected_ids:
                self.spam_selected_ids.remove(ident)
                # به‌روزرسانی فقط همین ردیف برای سرعت
                widget._bg = SURFACE
                widget._color.rgba = SURFACE
            else:
                self.spam_selected_ids.add(ident)
                widget._bg = PALE_BLUE
                widget._color.rgba = PALE_BLUE
            # به‌روزرسانی متن چک‌باکس
            try:
                widget.children[-1].text = fa(('[انتخاب‌شده] ' if ident in self.spam_selected_ids else '[انتخاب] ') + str(item.get('sender') or item.get('address','')))
            except Exception:
                pass
        else:
            self.show_full_spam_message(item)
        return True
    def show_full_spam_message(self,item):
        c=BoxLayout(orientation='vertical',spacing=dp(8),padding=dp(12));c.add_widget(Txt('فرستنده: '+str(item.get('sender') or item.get('address','')),size=sp(12),bold=True,color=PRIMARY,shorten=False));c.add_widget(Txt('زمان: '+format_time(item.get('time'),True),size=sp(10),color=MUTED,shorten=False))
        sc=ScrollView(do_scroll_x=False); label=Txt(str(item.get('body','')),size=sp(14),color=INK,shorten=False,size_hint_y=None); label._unbounded_text_height=True
        def fit(*_):label.text_size=(max(dp(100),sc.width-dp(24)),None);label.height=max(dp(24),label.texture_size[1]+dp(12))
        sc.bind(width=lambda *_:fit());label.bind(texture_size=lambda *_:fit());sc.add_widget(label);c.add_widget(sc);p=Popup(title='متن کامل پیام',content=c,size_hint=(.92,.82));p.open()
    def toggle_spam_selection(self,*_):
        self.spam_selection_mode=not self.spam_selection_mode
        if not self.spam_selection_mode:self.spam_selected_ids.clear()
        self.refresh_spam_view()
    def delete_selected_spam(self,*_):
        selected=set(self.spam_selected_ids)
        if not selected:
            self.spam_status.text=fa('ابتدا پیام‌ها را انتخاب کنید.')
            return
        with _DATA_LOCK:
            words=[str(w).lower() for w in SPAM_KEYWORDS if w]
            # فقط شناسه‌هایی حذف می‌شوند که هنوز واقعاً در صندوق تبلیغات هستند.
            valid_ids={message_id(m) for m in MESSAGES
                if is_message_spam(m,words)
                and not is_expired_spam(m,keywords_lower=words)
                and not is_number_blocked(m.get('sender') or m.get('address'))
                and message_id(m) not in DELETED_SPAM_IDS
                and message_id(m) not in DELETED_MESSAGE_IDS}
            ids=selected.intersection(valid_ids)
            if not ids:
                self.spam_selected_ids.clear()
                self.spam_status.text=fa('پیام انتخاب‌شده دیگر در صندوق تبلیغات نیست.')
                self.refresh_spam_view()
                return
            old_messages=list(MESSAGES)
            old_deleted_spam=set(DELETED_SPAM_IDS)
            old_deleted_messages=set(DELETED_MESSAGE_IDS)
            # دو نشانگر حذف باعث می‌شوند پیام حتی با تغییر تشخیص تبلیغاتی نیز برنگردد.
            DELETED_SPAM_IDS.update(ids)
            DELETED_MESSAGE_IDS.update(ids)
            MESSAGES[:]=[m for m in MESSAGES if message_id(m) not in ids]
        if not save_data():
            with _DATA_LOCK:
                MESSAGES[:]=old_messages
                DELETED_SPAM_IDS.clear(); DELETED_SPAM_IDS.update(old_deleted_spam)
                DELETED_MESSAGE_IDS.clear(); DELETED_MESSAGE_IDS.update(old_deleted_messages)
            self.spam_status.text=fa('ذخیره اطلاعات ناموفق بود؛ پیام‌ها حذف نشدند.')
        else:
            self.spam_selected_ids.difference_update(ids)
            self.spam_status.text=fa(f'{len(ids)} پیام تبلیغاتی حذف شد.')
        self.refresh_spam_view()
    def save_spam_changes(self,*_):
        self.spam_status.text=fa('تغییرات ذخیره شدند.' if save_data() else 'ذخیره اطلاعات ناموفق بود.');self.refresh_spam_view()
    def all_conversations(self):
        grouped={}
        with _DATA_LOCK:
            for m in MESSAGES:
                raw=str(m.get('sender') or m.get('address') or '').strip();key=canonical_address(raw)
                if (not key or is_number_blocked(key) or is_message_spam(m) or message_id(m) in DELETED_SPAM_IDS or message_id(m) in DELETED_MESSAGE_IDS):
                    continue
                cleared_ts=CLEARED_CONVERSATIONS.get(key)
                if cleared_ts is not None and safe_timestamp(m.get('time'))<=cleared_ts:continue
                if key not in grouped:grouped[key]={'number':raw,'name':self._contact_name_cache.get(key,raw),'items':[]}
                grouped[key]['items'].append(m)
        result=[]
        for key,c in grouped.items():
            c['items'].sort(key=lambda m:safe_timestamp(m.get('time')));c['last']=c['items'][-1]
            if key not in HIDDEN_CONVERSATIONS:result.append(c)
        return sorted(result,key=lambda c:safe_timestamp(c['last'].get('time')),reverse=True)
    def contact_name(self,number):return self._contact_name_cache.get(canonical_phone(number),number)
    def update_unread_indicator(self):
        if not hasattr(self, 'unread_text'):
            return
        with _DATA_LOCK:
            valid_unread = {
                message_id(m) for m in MESSAGES
                if m.get('type') != 'sent'
                and not is_message_spam(m)
                and not is_number_blocked(m.get('sender') or m.get('address'))
                and message_id(m) not in DELETED_MESSAGE_IDS
                and message_id(m) not in DELETED_SPAM_IDS
                and message_id(m) in UNREAD_MESSAGE_IDS
            }
            UNREAD_MESSAGE_IDS.intersection_update(valid_unread)
            count = len(valid_unread)
        if count:
            self.unread_text.text = fa(f'{count} پیام جدید دارید')
            self.unread_text.height = dp(26)
            self.unread_text.opacity = 1
        else:
            self.unread_text.text = ''
            self.unread_text.height = 0
            self.unread_text.opacity = 0

    def mark_conversation_read(self, number):
        key = canonical_address(number)
        if not key:
            return
        with _DATA_LOCK:
            old_unread = set(UNREAD_MESSAGE_IDS)
            ids = {
                message_id(m) for m in MESSAGES
                if canonical_address(m.get('sender') or m.get('address')) == key
                and m.get('type') != 'sent'
            }
            UNREAD_MESSAGE_IDS.difference_update(ids)
        if old_unread != UNREAD_MESSAGE_IDS and not save_data():
            with _DATA_LOCK:
                UNREAD_MESSAGE_IDS.clear()
                UNREAD_MESSAGE_IDS.update(old_unread)
        self.update_unread_indicator()

    def refresh_conversations(self,*_):
        self.update_unread_indicator()
        if not hasattr(self,'conversation_list'):return
        self.conversation_list.clear_widgets();query=self.conversation_search.text.strip().lower();convs=self.all_conversations()
        if query:convs=[c for c in convs if query in str(c['name']).lower() or query in str(c['number']).lower()]
        if not convs:self.conversation_list.add_widget(EmptyState('هنوز گفتگویی ندارید','از دکمه پیام جدید، مخاطب یا شماره‌ای را انتخاب کنید.',size_hint_y=None,height=dp(250)));return
        for conv in convs:
            last=conv['last'];body=str(last.get('body',''));card=RoundedPanel(orientation='horizontal',size_hint_y=None,height=dp(78),padding=[dp(12),dp(8)],spacing=dp(10))
            avatar=RoundedPanel(orientation='vertical',size_hint_x=None,width=dp(48),bg=PALE_BLUE,radius=dp(24));avatar.add_widget(Txt(str(conv['name'])[:1] or '؟',size=sp(18),bold=True,color=PRIMARY,align='center',shorten=False));card.add_widget(avatar)
            info=BoxLayout(orientation='vertical',spacing=dp(3));info.add_widget(Txt(conv['name'],size=sp(14),bold=True,shorten=False));info.add_widget(Txt(('شما: ' if last.get('type')=='sent' else '')+body,size=sp(11),color=MUTED));card.add_widget(info);card.add_widget(Txt(format_time(last.get('time')),size=sp(10),color=MUTED,align='center',shorten=False,size_hint_x=None,width=dp(48)))
            card.bind(on_touch_up=lambda obj,t,n=conv['number'],nm=conv['name']:self._open_card(obj,t,n,nm));card.bind(on_touch_down=lambda obj,t,n=conv['number']:self._conversation_touch_down(obj,t,n));card.bind(on_touch_move=self._conversation_touch_move);self.conversation_list.add_widget(card)
    def _conversation_touch_down(self,obj,touch,number):
        if obj.collide_point(*touch.pos):
            if getattr(obj,'_long_event',None):obj._long_event.cancel()
            obj._long_fired=False;obj._touch_start=touch.pos;obj._touch_uid=touch.uid;obj._touch_obj=touch;obj._touch_moved=False;obj._touch_active=True
            try: touch.grab(obj)
            except Exception: pass
            obj._long_event=Clock.schedule_once(lambda dt,o=obj,n=number:self._conversation_long_press(o,n),.55)
        return False
    def _conversation_touch_move(self,obj,touch):
        start=getattr(obj,'_touch_start',None)
        if start and getattr(obj,'_touch_uid',None)==touch.uid and (abs(touch.x-start[0])>dp(12) or abs(touch.y-start[1])>dp(12)):
            if hasattr(obj,'_long_event') and obj._long_event:obj._long_event.cancel();obj._long_event=None
            obj._touch_start=None;obj._touch_moved=True
        return False
    def _conversation_long_press(self,obj,number):
        obj._long_event=None
        touch=getattr(obj,'_touch_obj',None);start=getattr(obj,'_touch_start',None)
        if not getattr(obj,'_touch_active',False) or touch is None or start is None or getattr(obj,'_touch_uid',None)!=touch.uid:
            return
        if abs(touch.x-start[0])>dp(12) or abs(touch.y-start[1])>dp(12):
            obj._touch_moved=True;obj._touch_start=None
            return
        obj._long_fired=True
        self.show_conversation_menu(number)
    def _open_card(self,widget,touch,number,name):
        if getattr(touch,'grab_current',None) is widget:
            try: touch.ungrab(widget)
            except Exception: pass
        widget._touch_active=False
        if not widget.collide_point(*touch.pos):return False
        if getattr(widget,'_long_fired',False):widget._long_fired=False;widget._touch_uid=None;widget._touch_obj=None;widget._touch_start=None;return True
        start = getattr(widget, '_touch_start', None)
        same_touch = getattr(widget, '_touch_uid', None) == touch.uid
        moved = getattr(widget, '_touch_moved', False)
        if same_touch and (moved or (start and (abs(touch.x-start[0])>dp(12) or abs(touch.y-start[1])>dp(12)))):
            widget._touch_uid=None;widget._touch_obj=None;widget._touch_start=None;widget._touch_moved=False
            return True
        if getattr(widget,'_long_event',None):widget._long_event.cancel();widget._long_event=None
        widget._touch_uid=None;widget._touch_obj=None;widget._touch_start=None
        self.open_chat(number,name);return True
    def show_conversation_menu(self, number):
        c = BoxLayout(orientation='vertical', spacing=dp(8), padding=dp(12))
        p = Popup(title='مدیریت گفتگو', content=c, size_hint=(.86, None),
                  height=dp(280), auto_dismiss=True)
        c.add_widget(ModernActionButton(
            'حذف گفتگو',
            lambda *_: (p.dismiss(), self.hide_conversation(number)),
            height=dp(48)))
        c.add_widget(ModernActionButton(
            'مسدود کردن شماره',
            lambda *_: (p.dismiss(), self.block_number(number)),
            height=dp(48)))
        c.add_widget(ModernActionButton(
            'تخلیه پیام‌ها',
            lambda *_: (p.dismiss(), self.clear_conversation(number)),
            height=dp(48)))
        c.add_widget(ModernActionButton(
            'انصراف',
            lambda *_: p.dismiss(),
            height=dp(44)))
        p.open()
    def hide_conversation(self,number):
        key=canonical_address(number)
        if not key:
            self.set_status('شماره معتبر نیست.'); return
        with _DATA_LOCK:
            old = set(HIDDEN_CONVERSATIONS)
            HIDDEN_CONVERSATIONS.add(key)
            # اگر قبلاً cleared شده بود، آن را پاک نکن (hide مستقل است)
        if not save_data():
            with _DATA_LOCK:
                HIDDEN_CONVERSATIONS.clear(); HIDDEN_CONVERSATIONS.update(old)
            self.set_status('حذف گفتگو ذخیره نشد.'); return
        self.set_status('گفتگو از فهرست برنامه پنهان شد؛ شماره مسدود نشد.')
        self.refresh_conversations()
    def clear_conversation(self,number):
        key=canonical_address(number)
        if not key:
            self.set_status('شماره معتبر نیست.'); return
        now_ms=int(time.time()*1000)
        with _DATA_LOCK:
            old=list(MESSAGES);old_ids=set(DELETED_MESSAGE_IDS);old_clear=dict(CLEARED_CONVERSATIONS);old_hidden=set(HIDDEN_CONVERSATIONS)
            for m in MESSAGES:
                if canonical_address(m.get('sender') or m.get('address'))==key:DELETED_MESSAGE_IDS.add(message_id(m))
            MESSAGES[:]=[m for m in MESSAGES if canonical_address(m.get('sender') or m.get('address'))!=key]
            CLEARED_CONVERSATIONS[key]=now_ms
            # تخلیه، گفتگو را پنهان نمی‌کند؛ فقط پیام‌ها پاک می‌شوند
        if not save_data():
            with _DATA_LOCK:MESSAGES[:]=old;DELETED_MESSAGE_IDS.clear();DELETED_MESSAGE_IDS.update(old_ids);CLEARED_CONVERSATIONS.clear();CLEARED_CONVERSATIONS.update(old_clear);HIDDEN_CONVERSATIONS.clear();HIDDEN_CONVERSATIONS.update(old_hidden)
            self.set_status('تخلیه پیام‌ها ذخیره نشد.');return
        self.set_status('پیام‌های این گفتگو از برنامه پاک شدند؛ پیامک‌های صندوق گوشی حذف نشدند.')
        self.refresh_conversations()
        if self.current_number and canonical_address(self.current_number)==key:
            self.refresh_chat_messages()
    def open_chat(self,number,name=None):
        self.current_number=str(number);self.current_name=name or self.contact_name(number);key=canonical_address(number)
        self.mark_conversation_read(key)
        if key in HIDDEN_CONVERSATIONS:
            HIDDEN_CONVERSATIONS.discard(key)
            if not save_data():
                HIDDEN_CONVERSATIONS.add(key)
                self.set_status('نمایش گفتگو ذخیره نشد.')
        self.recipient_bar.height=0;self.chat_recipient.text='';self.chat_input.hint_text=fa('نوشتن پیام…');self.chat_title.text=fa(self.current_name);self.chat_input.text=''
        self.chat_block_button.text=fa('رفع مسدودی' if is_number_blocked(key) else 'مسدودسازی');self.refresh_chat_messages();self.screen_manager.current='chat'
    def refresh_chat_messages(self):
        self.chat_messages.clear_widgets();target=canonical_address(self.current_number)
        if is_number_blocked(target):self.chat_messages.add_widget(EmptyState('این گفتگو مسدود است','برای مشاهده پیام‌ها ابتدا شماره را رفع مسدودی کنید.',size_hint_y=None,height=dp(220)));return
        cleared_ts=CLEARED_CONVERSATIONS.get(target)
        with _DATA_LOCK:items=[m for m in MESSAGES if canonical_address(m.get('sender') or m.get('address'))==target and not is_message_spam(m) and message_id(m) not in DELETED_SPAM_IDS and message_id(m) not in DELETED_MESSAGE_IDS and (cleared_ts is None or safe_timestamp(m.get('time'))>cleared_ts)]
        items.sort(key=lambda m:safe_timestamp(m.get('time')))
        if not items:self.chat_messages.add_widget(EmptyState('شروع گفتگو','اولین پیام این گفتگو را بنویسید.',size_hint_y=None,height=dp(220)));return
        last_group=None
        for item in items:
            group=get_time_group(item.get('time'))
            if group!=last_group:self.chat_messages.add_widget(Txt(group,size=sp(11),color=MUTED,align='center',shorten=False,size_hint_y=None,height=dp(28)));last_group=group
            outgoing=item.get('type')=='sent';row=BoxLayout(orientation='horizontal',size_hint_y=None,height=dp(24),padding=[dp(2),dp(2)])
            bubble=MessageBubble(orientation='vertical',size_hint=(.82,None),height=dp(40),padding=[dp(12),dp(6)],bg=PALE_BLUE if outgoing else SURFACE,radius=dp(16),on_long_press=lambda it=item:self.show_message_menu(it))
            label=Txt(str(item.get('body','')),size=sp(13),color=INK,shorten=False,size_hint_y=None,height=dp(22));label._unbounded_text_height=True
            def fit_label(*_,b=bubble,r=row,l=label):
                l.text_size=(max(dp(60),b.width-dp(24)),None);l.height=max(dp(22),l.texture_size[1]+dp(4));b.height=l.height+dp(28);r.height=b.height+dp(4)
            label.bind(texture_size=lambda *_:fit_label())
            bubble.bind(width=lambda *_:fit_label())
            bubble.add_widget(label)
            bubble.add_widget(Txt(format_time(item.get('time')),size=sp(9),color=MUTED,align='left' if outgoing else 'right',shorten=False,size_hint_y=None,height=dp(16)))
            if outgoing:row.add_widget(Widget(size_hint_x=.18));row.add_widget(bubble)
            else:row.add_widget(bubble);row.add_widget(Widget(size_hint_x=.18))
            self.chat_messages.add_widget(row);Clock.schedule_once(lambda dt,f=fit_label:f(),0)
        Clock.schedule_once(lambda dt:setattr(self.chat_scroll,'scroll_y',0),.08)
    def show_message_menu(self, item):
        c = BoxLayout(orientation='vertical', spacing=dp(8), padding=dp(12))
        p = Popup(title='مدیریت پیام', content=c, size_hint=(.84, None),
                  height=dp(205), auto_dismiss=True)
        c.add_widget(ModernActionButton(
            'حذف',
            lambda *_: (p.dismiss(), self.delete_message(item)),
            height=dp(48)))
        c.add_widget(ModernActionButton(
            'کپی',
            lambda *_: (p.dismiss(), self.copy_message(item)),
            height=dp(48)))
        c.add_widget(ModernActionButton(
            'انصراف',
            lambda *_: p.dismiss(),
            height=dp(44)))
        p.open()
    def copy_message(self,item):Clipboard.copy(str(item.get('body','')));self.set_status('متن پیام کپی شد.')
    def paste_into_message(self,*_):
        try:self.chat_input.insert_text(Clipboard.paste() or '')
        except Exception as exc:self.set_status('چسباندن متن انجام نشد: '+str(exc))
    def toggle_current_block(self,*_):
        if is_number_blocked(self.current_number):self.unblock_number(self.current_number)
        else:self.block_number(self.current_number)
    def block_number(self,number):
        key=canonical_address(number)
        if not key:return
        with _DATA_LOCK:old=set(BLOCKED_NUMBERS);BLOCKED_NUMBERS.add(key)
        if not save_data():
            with _DATA_LOCK:BLOCKED_NUMBERS.clear();BLOCKED_NUMBERS.update(old)
            self.set_status('مسدودسازی ذخیره نشد.');return
        self.set_status('شماره مسدود شد.');self.refresh_conversations();self.refresh_chat_messages();self.refresh_blocked_view()
        if hasattr(self,'chat_block_button'):self.chat_block_button.text=fa('رفع مسدودی')
    def unblock_number(self,number):
        key=canonical_address(number)
        with _DATA_LOCK:old=set(BLOCKED_NUMBERS);BLOCKED_NUMBERS.discard(key)
        if not save_data():
            with _DATA_LOCK:BLOCKED_NUMBERS.clear();BLOCKED_NUMBERS.update(old)
            self.set_status('رفع مسدودی ذخیره نشد.');return
        self.set_status('شماره از فهرست مسدودشده‌ها خارج شد.');self.refresh_blocked_view();self.refresh_conversations();self.refresh_chat_messages()
        if hasattr(self,'chat_block_button'):self.chat_block_button.text=fa('مسدودسازی')
    def refresh_blocked_view(self):
        if not hasattr(self,'blocked_list'):return
        self.blocked_list.clear_widgets();numbers=sorted(BLOCKED_NUMBERS);self.blocked_status.text=fa(f'{len(numbers)} شماره مسدودشده')
        if not numbers:self.blocked_list.add_widget(EmptyState('فهرست خالی است','شماره‌ای مسدود نشده است.',size_hint_y=None,height=dp(180)));return
        for n in numbers:
            row=RoundedPanel(orientation='horizontal',size_hint_y=None,height=dp(58),padding=dp(8),spacing=dp(8));row.add_widget(Txt(n,shorten=False));row.add_widget(ModernActionButton('رفع مسدودی',lambda *_ ,x=n:self.unblock_number(x),height=dp(40),size_hint_x=None,width=dp(104)));self.blocked_list.add_widget(row)
    def toggle_message_star(self,item):
        old=item.get('starred',False);item['starred']=not old
        if not save_data():item['starred']=old;self.set_status('ذخیره تغییرات انجام نشد.')
        else:self.set_status('وضعیت ستاره تغییر کرد.')
    def delete_message(self,item):
        c=BoxLayout(orientation='vertical',spacing=dp(12),padding=dp(12));c.add_widget(Txt('آیا از حذف این پیام از برنامه مطمئن هستید؟'));p=Popup(title='حذف پیام',content=c,size_hint=(.85,None),height=dp(190))
        def confirm(*_):
            with _DATA_LOCK:old=list(MESSAGES);old_ids=set(DELETED_MESSAGE_IDS);mid=message_id(item);MESSAGES[:]=[m for m in MESSAGES if m is not item];DELETED_MESSAGE_IDS.add(mid)
            if not save_data():
                with _DATA_LOCK:MESSAGES[:]=old;DELETED_MESSAGE_IDS.clear();DELETED_MESSAGE_IDS.update(old_ids)
                self.set_status('حذف پیام ذخیره نشد.')
            else:self.set_status('پیام از برنامه حذف شد.');self.refresh_chat_messages();self.refresh_conversations()
            p.dismiss()
        c.add_widget(ModernActionButton('حذف',confirm));c.add_widget(ModernActionButton('انصراف',lambda *_:p.dismiss()));p.open()
    def edit_message(self, item):
        c = BoxLayout(orientation='vertical', spacing=dp(10), padding=dp(12))
        e = Field('متن پیام', multiline=True, height=dp(120)); e.text = str(item.get('body', '')); c.add_widget(e)
        p = Popup(title='ویرایش پیام', content=c, size_hint=(.9, None), height=dp(290))
        def save(*_):
            new = e.text.strip()
            if not new:
                self.set_status('متن پیام نمی‌تواند خالی باشد.'); return
            with _DATA_LOCK:
                old_body = item.get('body', ''); old_id = item.get('_id'); old_deleted_ids = set(DELETED_MESSAGE_IDS)
                old_mid = message_id(item); mark_old = True
                try:
                    item['body'] = new; item.pop('_id', None)
                    if mark_old: DELETED_MESSAGE_IDS.add(old_mid)
                    if not save_data():
                        item['body'] = old_body
                        if old_id is not None: item['_id'] = old_id
                        else: item.pop('_id', None)
                        DELETED_MESSAGE_IDS.clear(); DELETED_MESSAGE_IDS.update(old_deleted_ids)
                        self.set_status('ذخیره ویرایش انجام نشد.'); return
                except Exception:
                    item['body'] = old_body
                    if old_id is not None: item['_id'] = old_id
                    else: item.pop('_id', None)
                    DELETED_MESSAGE_IDS.clear(); DELETED_MESSAGE_IDS.update(old_deleted_ids)
                    print('Edit message error:', traceback.format_exc()); self.set_status('خطا هنگام ویرایش پیام.'); return
            p.dismiss(); self.set_status('پیام ویرایش شد.'); self.refresh_chat_messages(); self.refresh_conversations()
        c.add_widget(ModernActionButton('ذخیره', save)); c.add_widget(ModernActionButton('انصراف', lambda *_: p.dismiss())); p.open()
    def message_info(self,item):
        c=BoxLayout(orientation='vertical',spacing=dp(10),padding=dp(12));c.add_widget(Txt('نوع پیام: '+str(item.get('type','نامشخص'))));c.add_widget(Txt('شماره: '+str(item.get('sender') or item.get('address','')),shorten=False));c.add_widget(Txt('زمان: '+format_time(item.get('time'),True),shorten=False));Popup(title='اطلاعات پیام',content=c,size_hint=(.9,None),height=dp(230)).open()
    def feedback_message(self,item):
        c=BoxLayout(orientation='vertical',spacing=dp(10),padding=dp(12));e=Field('بازخورد خود را بنویسید',multiline=True,height=dp(100));e.text=str(item.get('feedback',''));c.add_widget(e);p=Popup(title='بازخورد پیام',content=c,size_hint=(.9,None),height=dp(270))
        def save(*_):
            old=item.get('feedback');item['feedback']=e.text.strip()
            if not save_data():
                if old is None:item.pop('feedback',None)
                else:item['feedback']=old
                self.set_status('ذخیره بازخورد انجام نشد.')
            else:self.set_status('بازخورد ذخیره شد.')
            p.dismiss()
        c.add_widget(ModernActionButton('ذخیره بازخورد',save));p.open()
    def forward_message(self,item):
        c=BoxLayout(orientation='vertical',spacing=dp(10),padding=dp(12));n=Field('شماره مقصد',rtl=False);c.add_widget(n);p=Popup(title='ارسال مجدد پیام',content=c,size_hint=(.9,None),height=dp(200))
        def send(*_):
            number=canonical_phone(n.text);body=str(item.get('body','')).strip()
            if not number or not 7<=len(re.sub(r'\D','',number))<=15 or not body:self.set_status('شماره مقصد یا متن پیام معتبر نیست.');return
            if platform!='android' or not ANDROID_READY:self.set_status('ارسال فقط در اندروید فعال است.');return
            signature = number + '|' + body
            now = time.monotonic()
            if self._send_in_progress:
                self.set_status('درخواست ارسال قبلی هنوز در حال ثبت است.'); return
            if signature == self._last_send_signature and now - self._last_send_time < 1.2:
                self.set_status('این پیام همین الان ثبت شد؛ برای جلوگیری از ارسال تکراری کمی صبر کنید.'); return
            self._send_in_progress = True
            now_ms=int(time.time()*1000)
            old_clear=CLEARED_CONVERSATIONS.get(number)
            with _DATA_LOCK:
                if number in CLEARED_CONVERSATIONS:CLEARED_CONVERSATIONS.pop(number,None)
                new={'sender':number,'body':body,'time':now_ms,'type':'sent','forwarded':True,'local_only':True}
                MESSAGES.append(new)
            if not save_data():
                with _DATA_LOCK:
                    if new in MESSAGES:MESSAGES.remove(new)
                    if old_clear is not None:CLEARED_CONVERSATIONS[number]=old_clear
                self._send_in_progress = False
                self.set_status('ذخیره پیام انجام نشد؛ ارسال لغو شد.');return
            try:
                from jnius import autoclass
                mgr=autoclass('android.telephony.SmsManager').getDefault();parts=mgr.divideMessage(body)
                if parts is not None and parts.size()>1:
                    mgr.sendMultipartTextMessage(number,None,parts,None,None)
                else:
                    mgr.sendTextMessage(number,None,body,None,None)
                provider_saved = self._insert_sent_sms_provider(number,body,now_ms)
                self._last_send_signature = signature; self._last_send_time = time.monotonic()
                p.dismiss()
                self.refresh_conversations()
                self.set_status('درخواست ارسال پیامک ثبت شد.' if provider_saved else 'ارسال ثبت شد، اما ثبت در صندوق گوشی کامل نشد.')
            except Exception as exc:
                with _DATA_LOCK:
                    if new in MESSAGES:MESSAGES.remove(new)
                    if old_clear is not None:CLEARED_CONVERSATIONS[number]=old_clear
                save_data();self.set_status('ارسال انجام نشد: '+str(exc))
            finally:
                self._send_in_progress = False
        c.add_widget(ModernActionButton('ارسال',send));p.open()
    def open_contacts(self,*_):self.go('contacts')
    def refresh_contacts(self,*_):
        if not hasattr(self,'contacts_list'):return
        self.contacts_list.clear_widgets();q=self.contact_search.text.strip().lower();rows=[c for c in CONTACTS if not q or q in str(c.get('name','')).lower() or q in str(c.get('number','')).lower()]
        if not rows:self.contacts_list.add_widget(EmptyState('مخاطبی پیدا نشد','مجوز مخاطبین را بررسی کنید یا شماره را دستی وارد کنید.',size_hint_y=None,height=dp(210)));self.contacts_list.add_widget(ModernActionButton('ارسال به شماره دلخواه',self.manual_number_dialog,primary=True));return
        for c in rows:
            row=RoundedPanel(orientation='horizontal',size_hint_y=None,height=dp(64),padding=[dp(12),dp(7)],spacing=dp(10));av=RoundedPanel(orientation='vertical',size_hint_x=None,width=dp(42),bg=PALE_BLUE,radius=dp(21));av.add_widget(Txt(str(c.get('name','؟'))[:1],size=sp(17),color=PRIMARY,bold=True,align='center',shorten=False));row.add_widget(av)
            info=BoxLayout(orientation='vertical');info.add_widget(Txt(c.get('name','بدون نام'),size=sp(13),bold=True));info.add_widget(Txt(c.get('number',''),size=sp(11),color=MUTED,shorten=False));row.add_widget(info)
            row.bind(on_touch_up=lambda o,t,n=c.get('number'),nm=c.get('name'):self._open_card(o,t,n,nm));self.contacts_list.add_widget(row)
        self.contacts_list.add_widget(ModernActionButton('ارسال به شماره دلخواه',self.manual_number_dialog))
    def manual_number_dialog(self,*_):
        self.current_number='';self.current_name='شماره جدید';self.recipient_bar.height=dp(50);self.chat_recipient.text='';self.chat_title.text=fa('شماره جدید');self.chat_messages.clear_widgets();self.chat_messages.add_widget(EmptyState('شروع گفتگو','شماره تلفن را در کادر بالا وارد کنید.',size_hint_y=None,height=dp(220)));self.screen_manager.current='chat';self.chat_input.hint_text=fa('شماره تلفن را وارد کنید و پیام خود را بنویسید')
    def refresh_settings_view(self):
        if not hasattr(self, 'settings_content'):
            return
        self.settings_content.clear_widgets()
        self.settings_status = Txt('',size=sp(11),color=GREEN,size_hint_y=None,height=dp(26))
        self.settings_content.add_widget(self.settings_status)
        if not self.settings_unlocked:
            self.settings_content.add_widget(Txt('برای مدیریت فیلتر پیامک، رمز عبور را وارد کنید.',size=sp(13),color=MUTED,size_hint_y=None,height=dp(42)))
            self.password_input = Field('رمز عبور'); self.password_input.password = True
            self.settings_content.add_widget(self.password_input)
            self.settings_content.add_widget(ModernActionButton('ورود به تنظیمات',self.unlock_settings,primary=True))
            return
        self.settings_content.add_widget(Txt('مدیریت کلمات تبلیغاتی',size=sp(16),bold=True,size_hint_y=None,height=dp(34)))
        self.settings_content.add_widget(ModernActionButton('پیام‌های تبلیغاتی',self.open_spam_screen,primary=True))
        self.settings_content.add_widget(ModernActionButton('شماره‌های مسدودشده',lambda *_: self.go('blocked')))
        self.keyword_input = Field('کلمه یا عبارت جدید')
        self.settings_content.add_widget(self.keyword_input)
        self.settings_content.add_widget(ModernActionButton('＋ افزودن کلمه',self.add_keyword,primary=True))
        sc, self.keyword_list = self.make_scroll_list()
        # ارتفاع اسکرول را بر اساس محتوا تنظیم می‌کنیم اما داخل اسکرول اصلی settings_scroll قرار می‌گیرد
        sc.size_hint_y = None
        sc.height = dp(150)  # ارتفاع محدود تا اسکرول داخلی داشته باشیم
        # ارتفاع فهرست محتوا در make_scroll_list مدیریت می‌شود؛ ارتفاع ScrollView ثابت می‌ماند.
        self.settings_content.add_widget(sc)
        self.settings_content.add_widget(ModernActionButton('تغییر رمز عبور',self.open_change_password))
        self.settings_content.add_widget(ModernActionButton('تنظیم به عنوان پیامک پیش‌فرض',self.request_default_sms_role,primary=True))
        self.settings_content.add_widget(ModernActionButton('قفل کردن تنظیمات',self.lock_settings))
        self.refresh_keywords()
    def unlock_settings(self,*_):
        if NEED_SET_PASSWORD:self.force_set_password();return
        if not self.password_input.text.strip():self.set_status('رمز عبور را وارد کنید.');return
        if not verify_password(self.password_input.text):self.set_status('رمز عبور اشتباه است.');self.password_input.text='';return
        self.settings_unlocked=True;self.refresh_settings_view()
    def refresh_keywords(self):
        if not hasattr(self,'keyword_list'):return
        self.keyword_list.clear_widgets()
        for w in SPAM_KEYWORDS:
            row=RoundedPanel(orientation='horizontal',size_hint_y=None,height=dp(46),padding=[dp(10),dp(4)],spacing=dp(8));row.add_widget(Txt(w,shorten=False));row.add_widget(ModernActionButton('حذف',lambda *_ ,word=w:self.remove_keyword(word),height=dp(34),size_hint_x=None,width=dp(62)));self.keyword_list.add_widget(row)
    def add_keyword(self,*_):
        word=self.keyword_input.text.strip()
        if not word:self.set_status('ابتدا یک کلمه وارد کنید.');return
        if word in SPAM_KEYWORDS:self.set_status('این کلمه قبلاً ثبت شده است.');return
        SPAM_KEYWORDS.append(word)
        if not save_data():SPAM_KEYWORDS.remove(word);self.set_status('ذخیره کلمه ناموفق بود.');return
        self.keyword_input.text='';self.refresh_keywords();self.set_status('کلمه اضافه شد.')
    def remove_keyword(self,word):
        if word not in SPAM_KEYWORDS:return
        i=SPAM_KEYWORDS.index(word);SPAM_KEYWORDS.pop(i)
        if not save_data():SPAM_KEYWORDS.insert(i,word);self.set_status('حذف کلمه ذخیره نشد.')
        self.refresh_keywords()
    def lock_settings(self,*_):self.settings_unlocked=False;self.refresh_settings_view()
    def send_from_chat(self,*_):
        body=self.chat_input.text.strip();raw=self.current_number.strip() or self.chat_recipient.text.strip()
        if not raw:self.set_status('شماره گیرنده را وارد کنید.');self.chat_recipient.focus=True;return
        if not body:self.set_status('متن پیام را بنویسید.');return
        if platform!='android' or not ANDROID_READY:self.set_status('ارسال پیامک فقط در اندروید فعال است.');return
        number=canonical_phone(raw)
        if not number or not 7<=len(re.sub(r'\D','',number))<=15:self.set_status('شماره گیرنده معتبر نیست.');return
        signature = number + '|' + body
        now = time.monotonic()
        if self._send_in_progress:
            self.set_status('درخواست ارسال قبلی هنوز در حال ثبت است.'); return
        if signature == self._last_send_signature and now - self._last_send_time < 1.2:
            self.set_status('این پیام همین الان ثبت شد؛ برای جلوگیری از ارسال تکراری کمی صبر کنید.'); return
        self._send_in_progress = True
        now_ms=int(time.time()*1000)
        old_clear=CLEARED_CONVERSATIONS.get(number)
        with _DATA_LOCK:
            if number in CLEARED_CONVERSATIONS:CLEARED_CONVERSATIONS.pop(number,None)
            # جلوگیری از ارسال تکراری: بررسی وجود پیام با همان شماره/متن/زمان
            new={'sender':number,'body':body,'time':now_ms,'type':'sent','local_only':True}
            # بررسی تکراری بودن در MESSAGES
            new_id = message_id(new)
            dup = False
            for m in MESSAGES:
                if message_id(m) == new_id:
                    dup = True
                    break
            if not dup:
                MESSAGES.append(new)
        if dup:
            if old_clear is not None:
                with _DATA_LOCK:CLEARED_CONVERSATIONS[number]=old_clear
            self._send_in_progress = False
            self.set_status('این پیام قبلاً ثبت شده است.');return
        if not save_data():
            with _DATA_LOCK:
                if new in MESSAGES:MESSAGES.remove(new)
                if old_clear is not None:CLEARED_CONVERSATIONS[number]=old_clear
            self._send_in_progress = False
            self.set_status('ذخیره پیام انجام نشد؛ پیام ارسال نشد.');return
        try:
            from jnius import autoclass
            mgr=autoclass('android.telephony.SmsManager').getDefault();parts=mgr.divideMessage(body)
            if parts is not None and parts.size()>1:mgr.sendMultipartTextMessage(number,None,parts,None,None)
            else:mgr.sendTextMessage(number,None,body,None,None)
            provider_saved = self._insert_sent_sms_provider(number,body,now_ms)
            self._last_send_signature = signature; self._last_send_time = time.monotonic()
            self.current_number=number;self.current_name=self.contact_name(number);self.recipient_bar.height=0;self.chat_title.text=fa(self.current_name);self.chat_recipient.text='';self.chat_input.text='';self.chat_input.hint_text=fa('نوشتن پیام…');self.refresh_chat_messages();self.refresh_conversations()
            self.set_status('درخواست ارسال پیامک ثبت شد؛ تحویل نهایی ممکن است کمی زمان ببرد.' if provider_saved else 'درخواست ارسال ثبت شد، اما ثبت آن در صندوق پیامک گوشی کامل نشد.')
        except Exception as exc:
            with _DATA_LOCK:
                if new in MESSAGES:MESSAGES.remove(new)
                if old_clear is not None:CLEARED_CONVERSATIONS[number]=old_clear
            save_data();self.refresh_chat_messages();self.set_status('ارسال انجام نشد: '+str(exc))
        finally:
            self._send_in_progress = False
    def load_contacts_android(self):
        global CONTACTS
        try:
            from jnius import autoclass
            contract=autoclass('android.provider.ContactsContract$CommonDataKinds$Phone');cur=mActivity.getContentResolver().query(contract.CONTENT_URI,None,None,None,'display_name COLLATE LOCALIZED ASC');rows=[]
            if cur:
                try:
                    ni=cur.getColumnIndex('display_name');pi=cur.getColumnIndex('data1')
                    while cur.moveToNext():
                        name=cur.getString(ni) if ni>=0 else '';num=cur.getString(pi) if pi>=0 else ''
                        if num and str(num).strip():rows.append({'name':str(name or num),'number':str(num)})
                finally:cur.close()
            unique={canonical_phone(x['number']):x for x in rows if canonical_phone(x['number'])}
            with _DATA_LOCK:CONTACTS=sorted(unique.values(),key=lambda x:x['name'].lower())
            Clock.schedule_once(self._after_contacts_loaded,0)
        except Exception as exc:print('Contacts query:',exc)
    def _after_contacts_loaded(self,*_):self._invalidate_contact_cache();self.refresh_contacts();self.refresh_conversations()
    def load_sms_android(self):
        """همگام‌سازی صندوق اندروید؛ پیام‌های حذف‌شده را فیلتر و پیام‌های تازه را unread می‌کند."""
        global LAST_SMS_SYNC
        cursor = None
        try:
            from jnius import autoclass
            uri = autoclass('android.net.Uri').parse('content://sms')
            resolver = mActivity.getContentResolver()
            cursor = resolver.query(uri, ['address', 'body', 'date', 'type'], None, None, 'date DESC')
            # اگر کوئری واقعاً انجام نشده باشد، زمان همگام‌سازی را جلو نمی‌بریم.
            if cursor is None:
                return

            sync_started_ms = int(time.time() * 1000)
            with _DATA_LOCK:
                existing_messages = [dict(m) for m in MESSAGES]
                initial_ids = {message_id(x) for x in existing_messages}
                deleted_spam = set(DELETED_SPAM_IDS)
                deleted_all = set(DELETED_MESSAGE_IDS)
                cleared = dict(CLEARED_CONVERSATIONS)
                keywords = [str(w).lower() for w in SPAM_KEYWORDS if w]
                old_last_sync = int(LAST_SMS_SYNC or 0)

            # مهاجرت از نسخه‌ای که زمان همگام‌سازی نداشت: از جدیدترین پیام
            # ذخیره‌شده شروع می‌کنیم تا پیامک‌های قدیمی صندوق «جدید» نشوند.
            if old_last_sync > 0:
                sync_since = old_last_sync
            elif existing_messages:
                sync_since = max(safe_timestamp(m.get('time')) for m in existing_messages)
            else:
                sync_since = sync_started_ms

            existing = {}
            for m in existing_messages:
                k = (canonical_address(m.get('sender') or m.get('address')), str(m.get('body', '')), safe_timestamp(m.get('time')))
                existing.setdefault(k, []).append(m)

            loaded = []
            loaded_ids = set()
            provider_keys = set()
            newly_unread = set()
            ai = cursor.getColumnIndex('address')
            bi = cursor.getColumnIndex('body')
            di = cursor.getColumnIndex('date')
            ti = cursor.getColumnIndex('type')
            count = 0
            while count < 500 and cursor.moveToNext():
                count += 1
                address = cursor.getString(ai) if ai >= 0 else None
                body = cursor.getString(bi) if bi >= 0 else None
                if address is None or body is None:
                    continue
                address = str(address).strip()
                body = str(body).strip()
                date = int(cursor.getLong(di)) if di >= 0 else 0
                kind = cursor.getInt(ti) if ti >= 0 else 1
                if not address or not body:
                    continue

                canon = canonical_address(address)
                k = (canon, body, safe_timestamp(date))
                sent = kind in (2, 4, 5, 6)
                prev = existing.get(k)
                if prev:
                    item = prev.pop(0)
                    item.update(sender=canon, body=body, time=date, type='sent' if sent else 'received')
                    item.pop('_id', None)
                else:
                    item = {'sender': canon, 'body': body, 'time': date, 'type': 'sent' if sent else 'received'}

                item['spam'] = (not sent and any(w and w in body.lower() for w in keywords))
                if is_expired_spam(item, keywords_lower=keywords):
                    continue

                ident = message_id(item)
                cleared_ts = cleared.get(canon)
                provider_keys.add(k)

                # tombstoneها قبل از واردکردن هر پیام از Provider بررسی می‌شوند.
                if ident in deleted_spam or ident in deleted_all:
                    continue
                if cleared_ts is not None and safe_timestamp(date) <= cleared_ts:
                    continue
                if ident in loaded_ids:
                    continue

                loaded_ids.add(ident)
                loaded.append(item)

                # پیام دریافتی بعد از آخرین همگام‌سازی موفق، unread است.
                if (not sent and ident not in initial_ids
                        and safe_timestamp(date) > sync_since
                        and not item.get('spam')
                        and not is_number_blocked(canon)):
                    newly_unread.add(ident)

            for m in existing_messages:
                k = (canonical_address(m.get('sender') or m.get('address')), str(m.get('body', '')), safe_timestamp(m.get('time')))
                ident = message_id(m)
                canon = canonical_address(m.get('sender') or m.get('address'))
                cleared_ts = cleared.get(canon)
                if is_expired_spam(m, keywords_lower=keywords):
                    continue
                if ident in deleted_spam or ident in deleted_all:
                    continue
                if cleared_ts is not None and safe_timestamp(m.get('time')) <= cleared_ts:
                    continue
                if k in provider_keys or ident in loaded_ids:
                    continue
                loaded_ids.add(ident)
                loaded.append(m)

            loaded.sort(key=lambda m: safe_timestamp(m.get('time')))
            with _DATA_LOCK:
                old_messages = [dict(m) for m in MESSAGES]
                old_clear = dict(CLEARED_CONVERSATIONS)
                old_ids = set(DELETED_MESSAGE_IDS)
                old_spam = set(DELETED_SPAM_IDS)
                old_unread_live = set(UNREAD_MESSAGE_IDS)
                old_last_sync_live = LAST_SMS_SYNC

                loaded_ids = {message_id(x) for x in loaded}
                for live in MESSAGES:
                    ident = message_id(live)
                    key = canonical_address(live.get('sender') or live.get('address'))
                    cleared_ts = CLEARED_CONVERSATIONS.get(key)
                    if (ident not in initial_ids and ident not in loaded_ids
                            and ident not in DELETED_SPAM_IDS
                            and ident not in DELETED_MESSAGE_IDS
                            and (cleared_ts is None or safe_timestamp(live.get('time')) > cleared_ts)):
                        loaded.append(dict(live))
                        loaded_ids.add(ident)

                MESSAGES[:] = loaded
                UNREAD_MESSAGE_IDS.update(newly_unread)
                # زمان فقط پس از اجرای موفق query ثبت می‌شود؛ save_data در ادامه
                # آن را همراه پیام‌ها و شناسه‌های unread به‌صورت اتمیک ذخیره می‌کند.
                LAST_SMS_SYNC = max(int(LAST_SMS_SYNC or 0), sync_started_ms)

            if not save_data():
                with _DATA_LOCK:
                    MESSAGES[:] = old_messages
                    CLEARED_CONVERSATIONS.clear()
                    CLEARED_CONVERSATIONS.update(old_clear)
                    DELETED_MESSAGE_IDS.clear()
                    DELETED_MESSAGE_IDS.update(old_ids)
                    DELETED_SPAM_IDS.clear()
                    DELETED_SPAM_IDS.update(old_spam)
                    UNREAD_MESSAGE_IDS.clear()
                    UNREAD_MESSAGE_IDS.update(old_unread_live)
                    LAST_SMS_SYNC = old_last_sync_live
                Clock.schedule_once(lambda dt: self.set_status('پیام‌ها خوانده شدند، اما ذخیره اطلاعات ناموفق بود.'), 0)
                return

            def finish_sms_sync(_dt):
                self.refresh_conversations()
                if self.screen_manager.current == 'chat':
                    self.refresh_chat_messages()
                    self.mark_conversation_read(self.current_number)
            Clock.schedule_once(finish_sms_sync, 0)

        except Exception as exc:
            print('SMS provider query:', traceback.format_exc())
        finally:
            if cursor:
                try:
                    cursor.close()
                except Exception:
                    pass
    def on_start(self):
        if platform != 'android':
            self.set_status('پیش‌نمایش آماده است؛ امکانات پیامک در اندروید فعال می‌شوند.')
            return
        if not ANDROID_READY:
            self.set_status('اتصال اندروید آماده نشد: ' + android_import_error)
            return
        # پیش‌فرض بودن اجباری نیست؛ فقط مجوزهای لازم را درخواست کن.
        self.set_status('در حال بررسی مجوزهای پیامک…')
        self._request_sms_permissions()

    def request_default_sms_role(self, *_):
        if platform != 'android' or not ANDROID_READY:
            self.set_status('این قابلیت فقط در اندروید فعال است.')
            return
        try:
            from jnius import autoclass
            activity = autoclass('org.kivy.android.PythonActivity').mActivity
            sdk = int(autoclass('android.os.Build$VERSION').SDK_INT)

            if sdk >= 29:
                RoleManager = autoclass('android.app.role.RoleManager')
                role_manager = activity.getSystemService('role')
                if role_manager is None or not role_manager.isRoleAvailable(RoleManager.ROLE_SMS):
                    self.set_status('نقش پیامک در این دستگاه در دسترس نیست.')
                    return
                if role_manager.isRoleHeld(RoleManager.ROLE_SMS):
                    self.set_status('این برنامه هم‌اکنون پیامک پیش‌فرض است؛ در حال بررسی مجوزها…')
                    self._request_sms_permissions()
                    return
                request_intent = role_manager.createRequestRoleIntent(RoleManager.ROLE_SMS)
                activity.startActivityForResult(request_intent, 7412)
                self.set_status('درخواست انتخاب پیامک پیش‌فرض باز شد؛ پس از تأیید، مجوزهای پیامک درخواست می‌شوند.')
            else:
                Intent = autoclass('android.content.Intent')
                Telephony = autoclass('android.provider.Telephony')
                request_intent = Intent(Telephony.Sms.Intents.ACTION_CHANGE_DEFAULT)
                request_intent.putExtra(Telephony.Sms.Intents.EXTRA_PACKAGE_NAME,
                                         activity.getPackageName())
                activity.startActivity(request_intent)
                self.set_status('صفحه انتخاب برنامه پیامک باز شد؛ پس از انتخاب، مجوزها درخواست می‌شوند.')
        except Exception as exc:
            self.set_status('خطا در درخواست پیامک پیش‌فرض: ' + str(exc))

    def permission_result(self,permissions,grants):
        self._permission_request_in_progress = False
        if isinstance(grants,dict):grant_list=[grants.get(p,grants.get(str(p),False)) for p in permissions]
        else:
            try:grant_list=list(grants)
            except Exception:grant_list=[]
        grant_list += ([False] * max(0, len(permissions) - len(grant_list)))
        granted_by_permission = {p: bool(g) for p, g in zip(permissions, grant_list)}

        # دریافت پیامک جدید به پیش‌فرض بودن برنامه وابسته نیست.
        receive_ok = bool(granted_by_permission.get(Permission.RECEIVE_SMS, False))
        read_ok = bool(granted_by_permission.get(Permission.READ_SMS, False))
        contact_ok = bool(granted_by_permission.get(Permission.READ_CONTACTS, False))
        self.permission_ready = receive_ok

        # مجوز خواندن صندوق مستقل از مجوز دریافت پیامک است؛ اگر READ_SMS
        # داده شده باشد، حتی بدون RECEIVE_SMS هم صندوق را همگام می‌کنیم.
        if contact_ok:
            threading.Thread(target=self.load_contacts_android,daemon=True).start()
        if read_ok:
            threading.Thread(target=self.load_sms_android,daemon=True).start()

        if not receive_ok:
            self.set_status('برای دریافت پیامک جدید، مجوز دریافت پیامک (RECEIVE_SMS) را فعال کنید.')
            return

        if read_ok:
            self.set_status('دریافت پیامک فعال شد؛ در حال بارگذاری صندوق پیامک…')
        else:
            self.set_status('دریافت پیامک جدید فعال شد؛ مجوز خواندن پیامک‌های قبلی داده نشده است.')

        Clock.schedule_once(lambda dt:self.start_receiver(),2)
        if self._is_default_sms_app():
            Clock.schedule_once(lambda dt:self.start_java_sms_bridge(),3)
    def start_receiver(self):
        if not ANDROID_READY or self.receiver_started:return
        if self._is_default_sms_app():
            self.stop_receiver();return
        try:
            if self.receiver:
                try:self.receiver.stop()
                except Exception:pass
            self.receiver=BroadcastReceiver(self.on_sms_received,actions=['android.provider.Telephony.SMS_RECEIVED'])
            self.receiver.start();self.receiver_started=True;self.set_status('دریافت پیامک جدید فعال است.')
        except Exception as exc:self.set_status('فعال‌سازی دریافت پیامک ناموفق بود: '+str(exc))
    def stop_receiver(self):
        if self.receiver and self.receiver_started:
            try:self.receiver.stop()
            except Exception as exc:print('Receiver stop:',exc)
            self.receiver_started=False
    def on_sms_received(self,context,intent):
        try:
            extras=intent.getExtras()
            if extras is None:return
            pdus=extras.get('pdus')
            if not pdus:return
            fmt=None
            try:
                if extras.containsKey('format'):fmt=extras.getString('format')
            except Exception:pass
            try:plist=[pdus.get(i) for i in range(pdus.size())]
            except Exception:
                try:plist=list(pdus)
                except Exception:plist=[]
            parsed=[]
            for pdu in plist:
                try:
                    sms=SmsMessage.createFromPdu(pdu,fmt) if fmt else SmsMessage.createFromPdu(pdu);body=str(sms.getMessageBody() or '').strip();sender=str(sms.getOriginatingAddress() or 'ناشناس').strip()
                    if body:parsed.append((sender,body,int(sms.getTimestampMillis())))
                except Exception as exc:print('PDU parse:',exc)
            grouped={};order=[]
            for sender,body,ts in parsed:
                k=(sender,ts)
                if k not in grouped:grouped[k]=[];order.append(k)
                grouped[k].append(body)
            merged=[(s,''.join(grouped[(s,t)]),t) for s,t in order]
            if merged:Clock.schedule_once(lambda dt,x=merged:self._handle_incoming_sms(x),0)
        except Exception as exc:print('SMS receiver:',exc)
    def _handle_incoming_sms(self, parsed_items):
        now = time.time()
        self.sms_timestamps = [t for t in self.sms_timestamps if now - t < 60]
        count = len(parsed_items)
        flood = (len(self.sms_timestamps) + count) > 30
        self.sms_timestamps.extend([now] * count)
        if flood:
            self.set_status('هشدار: تعداد پیامک‌های ورودی زیاد است؛ همه پیام‌ها پردازش می‌شوند.')
        with _DATA_LOCK:
            old_messages = [dict(m) for m in MESSAGES]; old_clear = dict(CLEARED_CONVERSATIONS); old_ids = set(DELETED_MESSAGE_IDS); old_spam = set(DELETED_SPAM_IDS); old_hidden = set(HIDDEN_CONVERSATIONS); old_unread = set(UNREAD_MESSAGE_IDS)
            keywords = [str(w).lower() for w in SPAM_KEYWORDS if w]
            existing = {message_id(m) for m in MESSAGES}
            changed = False; any_spam = False
            for sender, body, ts in parsed_items:
                canon = canonical_address(sender)
                spam = is_spam_body(body, keywords)
                item = {'sender': canon, 'body': body, 'time': safe_timestamp(ts), 'type': 'received', 'spam': spam}
                if is_expired_spam(item, keywords_lower=keywords):
                    continue
                ident = message_id(item)
                if (ident in existing or ident in DELETED_SPAM_IDS or ident in DELETED_MESSAGE_IDS): continue
                cleared_ts = CLEARED_CONVERSATIONS.get(canon)
                if cleared_ts is not None:
                    if safe_timestamp(ts) <= cleared_ts: continue
                    CLEARED_CONVERSATIONS.pop(canon, None)
                if canon in HIDDEN_CONVERSATIONS: HIDDEN_CONVERSATIONS.discard(canon)
                MESSAGES.append(item); existing.add(ident); changed = True; any_spam = any_spam or spam
                if not spam and not is_number_blocked(canon):
                    UNREAD_MESSAGE_IDS.add(ident)
            if not changed:
                return True
        if not save_data():
            with _DATA_LOCK:
                MESSAGES[:] = old_messages
                CLEARED_CONVERSATIONS.clear(); CLEARED_CONVERSATIONS.update(old_clear)
                DELETED_MESSAGE_IDS.clear(); DELETED_MESSAGE_IDS.update(old_ids)
                DELETED_SPAM_IDS.clear(); DELETED_SPAM_IDS.update(old_spam)
                HIDDEN_CONVERSATIONS.clear(); HIDDEN_CONVERSATIONS.update(old_hidden)
                UNREAD_MESSAGE_IDS.clear(); UNREAD_MESSAGE_IDS.update(old_unread)
            self.set_status('ذخیره پیامک جدید ناموفق بود.')
            return False
        if any_spam:
            self.set_status('پیام تبلیغاتی در بخش پیام‌های فیلترشده ذخیره شد.')
            if self.screen_manager.current == 'spam': self.refresh_spam_view()
        self.refresh_conversations()
        if (self.screen_manager.current == 'chat' and any(canonical_address(s) == canonical_address(self.current_number) for s, _, _ in parsed_items)):
            self.refresh_chat_messages()
            self.mark_conversation_read(self.current_number)
        return True
    def on_pause(self):return True
    def on_resume(self):
        if platform != 'android' or not ANDROID_READY:
            return True
        try:
            if not self._is_default_sms_app():
                # برنامه غیراپیش‌فرض هم می‌تواند با مجوز RECEIVE_SMS پیام جدید بگیرد.
                if not self.permission_ready:
                    self._request_sms_permissions()
                else:
                    self.start_receiver()
                    try:
                        if check_permission(Permission.READ_SMS):
                            threading.Thread(target=self.load_sms_android, daemon=True).start()
                    except Exception:
                        pass
                return True

            self.stop_receiver()
            if not self.permission_ready:
                self._request_sms_permissions()
                return True

            self.set_status('پیام‌رسان، برنامه پیامک پیش‌فرض است.')
            Clock.schedule_once(lambda dt: self.start_java_sms_bridge(), .5)
            # خواندن صندوق فقط در صورت داشتن مجوز READ_SMS انجام می‌شود.
            try:
                if check_permission(Permission.READ_SMS):
                    threading.Thread(target=self.load_sms_android, daemon=True).start()
            except Exception:
                pass
        except Exception as exc:
            self.set_status('خطا هنگام بازگشت به برنامه: ' + str(exc))
        return True
    def on_stop(self):
        self.stop_receiver()
        try:Window.unbind(on_request_close=self.on_request_close,on_keyboard=self.on_keyboard)
        except Exception:pass
        save_data()
    def open_spam_screen(self,*_):self.go('spam')

if __name__=='__main__':SmsApp().run()
