[app]
title = SmsMessenger
package.name = smsmessenger
package.domain = org.example

android.skip_update = False
source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,ttf,json

version = 2.0

requirements = python3==3.12.9, hostpython3==3.12.9, kivy, pyjnius, arabic-reshaper, python-bidi, plyer, android

orientation = portrait
fullscreen = 0

android.permissions = READ_SMS, RECEIVE_SMS, SEND_SMS, WRITE_SMS, BROADCAST_SMS, POST_NOTIFICATIONS, READ_CONTACTS, READ_PHONE_STATE

android.api = 35
android.minapi = 21
android.ndk = 25b

android.archs = arm64-v8a, armeabi-v7a

android.allow_backup = True
android.accept_sdk_license = True

[buildozer]
log_level = 2
warn_on_root = 0
