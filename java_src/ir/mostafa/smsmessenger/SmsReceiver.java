package ir.mostafa.smsmessenger;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.telephony.SmsMessage;
import android.util.Log;

public class SmsReceiver extends BroadcastReceiver {
    private static final String TAG = "SmsReceiver";

    @Override
    public void onReceive(Context context, Intent intent) {
        try {
            Bundle extras = intent.getExtras();
            if (extras == null) return;

            Object[] pdus = (Object[]) extras.get("pdus");
            if (pdus == null) return;

            String format = extras.getString("format");

            for (Object pdu : pdus) {
                SmsMessage sms;
                if (format != null) {
                    sms = SmsMessage.createFromPdu((byte[]) pdu, format);
                } else {
                    sms = SmsMessage.createFromPdu((byte[]) pdu);
                }
                if (sms == null) continue;

                String sender = sms.getOriginatingAddress();
                String body = sms.getMessageBody();
                long timestamp = sms.getTimestampMillis();

                if (sender == null) sender = "ناشناس";
                if (body == null || body.isEmpty()) continue;

                Log.d(TAG, "SMS from " + sender + ": " + body);

                // ذخیره در SharedPreferences تا پایتون بخواند
                android.content.SharedPreferences prefs =
                    context.getSharedPreferences("sms_bridge", Context.MODE_PRIVATE);
                String pending = prefs.getString("pending", "");
                String entry = sender + "|||" + timestamp + "|||" + body.replace("\n", " ") + "\n";
                prefs.edit().putString("pending", pending + entry).apply();

                // اطلاع به پایتون با Intent داخلی
                Intent pyIntent = new Intent("org.kivy.android.SMS_BRIDGE");
                pyIntent.putExtra("sender", sender);
                pyIntent.putExtra("body", body);
                pyIntent.putExtra("timestamp", timestamp);
                context.sendBroadcast(pyIntent);
            }
        } catch (Exception e) {
            Log.e(TAG, "SMS receive error", e);
        }
    }
}
