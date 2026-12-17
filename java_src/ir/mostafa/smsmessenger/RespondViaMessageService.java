
package ir.mostafa.smsmessenger;

import android.app.IntentService;
import android.content.Intent;
import android.net.Uri;
import android.provider.Telephony;
import android.telephony.SmsManager;
import android.util.Log;

import java.util.ArrayList;

public class RespondViaMessageService extends IntentService {

    private static final String TAG = "RespondViaMessage";

    public RespondViaMessageService() {
        super("RespondViaMessageService");
    }

    @Override
    protected void onHandleIntent(Intent intent) {

        if (intent == null) {
            return;
        }

        try {
            // فقط برنامه پیامک پیش‌فرض اجازه اجرای این مسیر را دارد.
            String defaultPackage =
                    Telephony.Sms.getDefaultSmsPackage(this);

            if (defaultPackage == null ||
                    !getPackageName().equals(defaultPackage)) {
                Log.w(TAG, "App is not the default SMS application.");
                return;
            }

            Uri data = intent.getData();

            if (data == null) {
                Log.e(TAG, "SMS destination is missing.");
                return;
            }

            String scheme = data.getScheme();

            if (scheme == null ||
                    (!scheme.equalsIgnoreCase("sms") &&
                     !scheme.equalsIgnoreCase("smsto"))) {
                Log.e(TAG, "Unsupported URI scheme.");
                return;
            }

            String number = data.getSchemeSpecificPart();

            // حذف قسمت query احتمالی از شماره
            if (number != null) {
                int queryIndex = number.indexOf('?');

                if (queryIndex >= 0) {
                    number = number.substring(0, queryIndex);
                }
            }

            String message =
                    intent.getStringExtra(Intent.EXTRA_TEXT);

            if (number == null || number.trim().isEmpty()) {
                Log.e(TAG, "Invalid phone number.");
                return;
            }

            if (message == null || message.trim().isEmpty()) {
                Log.e(TAG, "Message is empty.");
                return;
            }

            // شماره و متن اصلی پیام حفظ می‌شوند.
            number = number.trim();

            SmsManager manager = SmsManager.getDefault();

            if (manager == null) {
                Log.e(TAG, "SmsManager is unavailable.");
                return;
            }

            ArrayList<String> parts =
                    manager.divideMessage(message);

            if (parts == null || parts.isEmpty()) {
                Log.e(TAG, "Message could not be divided.");
                return;
            }

            if (parts.size() > 1) {
                manager.sendMultipartTextMessage(
                        number,
                        null,
                        parts,
                        null,
                        null
                );
            } else {
                manager.sendTextMessage(
                        number,
                        null,
                        message,
                        null,
                        null
                );
            }

            Log.i(TAG, "SMS send request submitted.");

        } catch (SecurityException e) {
            Log.e(TAG, "SMS permission error.", e);

        } catch (Exception e) {
            Log.e(TAG, "Respond via message failed.", e);
        }
    }
}
