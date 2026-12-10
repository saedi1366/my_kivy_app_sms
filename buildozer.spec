
[app]

title = SmsMessenger
package.name = smsmessenger
package.domain = org.example

source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,ttf,json

version = 2.0

requirements = python3,kivy,pyjnius,arabic-reshaper,python-bidi,plyer,android

orientation = portrait
fullscreen = 0

android.permissions = READ_SMS,RECEIVE_SMS,SEND_SMS,READ_CONTACTS

android.api = 35
android.minapi = 21
android.ndk = 25b
android.build_tools_version = 35.0.0

android.archs = arm64-v8a

android.allow_backup = True
android.accept_sdk_license = True

[buildozer]

log_level = 2
warn_on_root = 0
