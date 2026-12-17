
[app]

title = پیام‌رسان
package.name = smsmessenger
package.domain = ir.mostafa

p4a.source_dir = .buildozer/android/platform/python-for-android

android.manifest.intent_filters = sms_intent_filters.xml
android.extra_manifest_xml = ./sms_manifest_application.xml

android.add_src = java_src

source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,ttf,json,java

version = 2.0

requirements = python3==3.10.14,hostpython3==3.10.14,kivy==2.3.0,pyjnius,arabic-reshaper,python-bidi

orientation = portrait
fullscreen = 0

android.permissions = READ_SMS, WRITE_SMS, RECEIVE_SMS, SEND_SMS, RECEIVE_MMS, RECEIVE_WAP_PUSH, READ_CONTACTS, POST_NOTIFICATIONS

android.api = 35
android.minapi = 24
android.ndk = 25b

android.archs = arm64-v8a

android.allow_backup = False
android.accept_sdk_license = True

[buildozer]

log_level = 2
warn_on_root = 0
