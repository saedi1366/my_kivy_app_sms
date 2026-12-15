
package ir.mostafa.smsmessenger;

import android.content.BroadcastReceiver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.provider.Telephony;
import android.telephony.SmsMessage;
import android.util.Log;

import java.util.ArrayList;
import java.util.List;

public class SmsReceiver extends BroadcastReceiver {

    private static final String TAG = "SmsReceiver";
    private static final int MAX_PENDING = 100;

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null ||
            !Telephony.Sms.Intents.SMS_DELIVER_ACTION.equals(intent.getAction())) {
            return;
        }

        try {
            String defaultPackage =
                Telephony.Sms.getDefaultSmsPackage(context);

            if (defaultPackage == null ||
                !defaultPackage.equals(context.getPackageName())) {
                return;
            }

            SmsMessage[] messages =
                Telephony.Sms.Intents.getMessagesFromIntent(intent);

            if (messages == null || messages.length == 0) {
                return;
            }

            StringBuilder bodyBuilder = new StringBuilder();
            String sender = null;
            long timestamp = 0;

            for (SmsMessage sms : messages) {
                if (sms == null) continue;

                if (sender == null) {
                    sender = sms.getOriginatingAddress();
                    timestamp = sms.getTimestampMillis();
                }

                String part = sms.getMessageBody();
                if (part != null) {
                    bodyBuilder.append(part);
                }
            }

            String body = bodyBuilder.toString().trim();

            if (sender == null || sender.trim().isEmpty() ||
                body.isEmpty()) {
                return;
            }

            // ثبت پیام دریافتی در SMS Provider
            try {
                ContentValues values = new ContentValues();
                values.put("address", sender);
                values.put("body", body);
                values.put("date", timestamp);
                values.put("date_sent", 0);
                values.put("read", 0);
                values.put("seen", 0);
                values.put("type", Telephony.Sms.MESSAGE_TYPE_INBOX);

                Uri inbox = Telephony.Sms.Inbox.CONTENT_URI;
                context.getContentResolver().insert(inbox, values);

            } catch (Exception providerError) {
                Log.e(TAG, "SMS provider insert failed", providerError);
            }

            // انتقال محدودشده پیام به پایتون
            SharedPreferences prefs =
                context.getSharedPreferences(
                    "sms_bridge", Context.MODE_PRIVATE
                );

            String pending = prefs.getString("pending", "");

            List<String> lines = new ArrayList<>();
            if (pending != null && !pending.isEmpty()) {
                for (String line : pending.split("\n")) {
                    if (!line.trim().isEmpty()) {
                        lines.add(line);
                    }
                }
            }

            String safeSender = sender
                .replace("|||", " ")
                .replace("\n", " ")
                .replace("\r", " ");

            String safeBody = body
                .replace("|||", " ")
                .replace("\n", " ")
                .replace("\r", " ");

            String entry = safeSender + "|||" +
                timestamp + "|||" + safeBody;

            lines.add(entry);

            while (lines.size() > MAX_PENDING) {
                lines.remove(0);
            }

            StringBuilder queue = new StringBuilder();
            for (String line : lines) {
                queue.append(line).append('\n');
            }

            prefs.edit()
                .putString("pending", queue.toString())
                .apply();

        } catch (Exception e) {
            Log.e(TAG, "SMS receive error", e);
        }
    }
}
