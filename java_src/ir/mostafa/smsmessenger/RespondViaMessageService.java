
package ir.mostafa.smsmessenger;

import android.app.IntentService;
import android.content.Intent;
import android.net.Uri;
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
        if (intent == null) return;

        try {
            Uri data = intent.getData();
            if (data == null) return;

            String number = data.getSchemeSpecificPart();
            String message = intent.getStringExtra(Intent.EXTRA_TEXT);

            if (number == null || number.trim().isEmpty() ||
                message == null || message.trim().isEmpty()) {
                return;
            }

            SmsManager manager = SmsManager.getDefault();
            ArrayList<String> parts = manager.divideMessage(message);

            if (parts != null && parts.size() > 1) {
                manager.sendMultipartTextMessage(
                    number, null, parts, null, null
                );
            } else {
                manager.sendTextMessage(
                    number, null, message, null, null
                );
            }

        } catch (Exception e) {
            Log.e(TAG, "Respond via message failed", e);
        }
    }
}
