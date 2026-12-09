[app]
title = SmsMessenger
package.name = smsmessenger
package.domain = org.example

source.dir = .
source.include_exts = py,png,jpg,kv,atlas,ttf
version = 1.0

requirements = python3,kivy,pyjnius,plyer,android

android.permissions = READ_SMS, RECEIVE_SMS, SEND_SMS, WRITE_SMS, BROADCAST_SMS, POST_NOTIFICATIONS

android.api = 30
android.minapi = 21
android.ndk = 25b

android.archs = arm64-v8a, armeabi-v7a
android.allow_backup = True
android.accept_sdk_license = True