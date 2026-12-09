
[app]

title = SmsMessenger
package.name = smsmessenger
package.domain = org.example

source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,ttf

version = 1.0

requirements = python3,kivy,pyjnius,plyer

orientation = portrait
fullscreen = 0

android.permissions = READ_SMS, RECEIVE_SMS, SEND_SMS, WRITE_SMS, BROADCAST_SMS, POST_NOTIFICATIONS

android.api = 35
android.minapi = 21
android.ndk = 25b

android.archs = arm64-v8a, armeabi-v7a

android.allow_backup = True
android.accept_sdk_license = True

[buildozer]

log_level = 2
warn_on_root = 1

[buildozer]

log_level = 2
warn_on_root = 0
