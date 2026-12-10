[app]

# نامی که زیر آیکون برنامه در اندروید نمایش داده می‌شود
title = پیام‌رسان

# شناسه برنامه؛ قبل از انتشار نهایی در صورت نیاز تغییر بده.
# package.name باید یک کلمه و فقط شامل حروف کوچک انگلیسی و عدد باشد.
package.name = smsmessenger
package.domain = ir.mostafa

# پوشه‌ای که main.py در آن قرار دارد
source.dir = .

# فایل‌های موردنیاز برنامه؛ ttf برای فونت وزیر و json برای داده‌ها ضروری است.
source.include_exts = py,png,jpg,kv,atlas,ttf,json

# نسخه برنامه مطابق نسخه درج‌شده در رابط کاربری
version = 2.0

# وابستگی‌های پایتون استفاده‌شده در main.py
# pyjnius و کتابخانه‌های android.* توسط python-for-android فراهم می‌شوند.
requirements = python3,kivy,pyjnius,plyer,arabic-reshaper,python-bidi

# جهت نمایش برنامه
orientation = portrait
fullscreen = 0

# مجوزهای موردنیاز دقیقاً بر اساس کد فعلی برنامه:
# خواندن/دریافت/ارسال پیامک و خواندن مخاطبین
android.permissions = READ_SMS,RECEIVE_SMS,SEND_SMS,READ_CONTACTS

# تنظیمات ساخت اندروید
android.api = 36
android.minapi = 24
android.ndk = 28c
android.ndk_api = 24
android.archs = arm64-v8a
android.accept_sdk_license = True
android.release_artifact = apk
android.debug_artifact = apk

# تنظیمات پایتون‌فوراندروید
p4a.bootstrap = sdl2


[buildozer]

# سطح گزارش‌دهی Buildozer
log_level = 2

# در صورت اجرای Buildozer با دسترسی root هشدار بده
warn_on_root = 1
