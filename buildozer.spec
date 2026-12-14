[app]

title = پیام‌رسان
package.name = smsmessenger
package.domain = ir.mostafa

source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,ttf,json

version = 2.0

requirements = python3==3.10.14,hostpython3==3.10.14,kivy==2.3.0,arabic-reshaper,python-bidi,cryptography
orientation = portrait
fullscreen = 0

# ⬇️ مجوزها اصلاح شد: READ_PHONE_STATE اضافه شد و POST_NOTIFICATIONS برای اندروید ۱۳+
android.permissions = READ_SMS, RECEIVE_SMS, SEND_SMS, READ_CONTACTS, READ_PHONE_STATE, POST_NOTIFICATIONS

android.api = 35
android.minapi = 21
android.ndk = 25b

android.archs = arm64-v8a, armeabi-v7a

android.allow_backup = True
android.accept_sdk_license = True

[buildozer]

log_level = 2
warn_on_root = 0
