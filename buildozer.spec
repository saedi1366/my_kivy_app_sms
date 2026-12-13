[app]

# مشخصات برنامه
title = پیام‌رسان
package.name = smsmessenger
package.domain = ir.mostafa
version = 2.0

p4a.branch = develop
android.ndk = 29

# مسیر فایل‌های پروژه
source.dir = .
source.include_exts = py,kv,png,jpg,jpeg,ttf,json
source.exclude_dirs = .git,.venv,venv,__pycache__,.buildozer,bin

# کتابخانه‌های موردنیاز
# requirements = python3,kivy,arabic-reshaper,python-bidi
requirements = python3,kivy,pyjnius,arabic-reshaper,python-bidi,android-notify

# تنظیمات نمایش
orientation = portrait
fullscreen = 0

# تنظیمات اندروید
android.minapi = 24
android.api = 36
android.archs = arm64-v8a

# مجوزهای برنامه
android.permissions = READ_SMS,RECEIVE_SMS,SEND_SMS,READ_CONTACTS,POST_NOTIFICATIONS

# تنظیمات امنیت و ساخت
android.accept_sdk_license = True
android.allow_backup = False
