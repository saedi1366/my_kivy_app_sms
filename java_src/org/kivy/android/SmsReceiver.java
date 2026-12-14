package org.kivy.android;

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
            StringBuilder bodyBuilder = new StringBuilder();
            String sender = "ناشناس";
            long timestamp = System.currentTimeMillis();

            for (Object pdu : pdus) {
                SmsMessage sms;
                if (format != null) {
                    sms = SmsMessage.createFromPdu((byte[]) pdu, format);
                } else {
                    sms = SmsMessage.createFromPdu((byte[]) pdu);
                }
                if (sms == null) continue;
                if (sms.getOriginatingAddress() != null) {
                    sender = sms.getOriginatingAddress();
                }
                bodyBuilder.append(sms.getMessageBody());
                timestamp = sms.getTimestampMillis();
            }

            String body = bodyBuilder.toString();
            if (body.isEmpty()) return;

            Log.d(TAG, "SMS from " + sender + ": " + body);

            // ارسال به پایتون از طریق PythonActivity
            PythonActivity activity = PythonActivity.mActivity;
            if (activity != null) {
                activity.onSmsReceived(sender, body, timestamp);
            }
        } catch (Exception e) {
            Log.e(TAG, "SMS receive error", e);
        }
    }
}
