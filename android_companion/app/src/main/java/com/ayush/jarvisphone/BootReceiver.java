package com.ayush.jarvisphone;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Restarts only the connected-device bridge for phones that were paired once. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent == null ? "" : intent.getAction();
        if (Intent.ACTION_BOOT_COMPLETED.equals(action) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)) {
            AutoConnectManager.startBridgeIfConfigured(context, action);
        }
    }
}
