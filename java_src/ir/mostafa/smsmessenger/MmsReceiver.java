
package ir.mostafa.smsmessenger;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

public class MmsReceiver extends BroadcastReceiver {

    private static final String TAG = "MmsReceiver";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null) return;

        if (!"android.provider.Telephony.WAP_PUSH_DELIVER"
                .equals(intent.getAction())) {
            return;
        }

        // دریافت واقعی و نمایش MMS هنوز در برنامه پیاده‌سازی نشده است.
        Log.i(TAG, "MMS delivery received; MMS processing is not implemented.");
    }
}
