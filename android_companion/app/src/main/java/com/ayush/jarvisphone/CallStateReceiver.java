package com.ayush.jarvisphone;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.telephony.TelephonyManager;

import java.util.HashMap;
import java.util.Map;

public class CallStateReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (!TelephonyManager.ACTION_PHONE_STATE_CHANGED.equals(intent.getAction())) return;
        try {
            String state = intent.getStringExtra(TelephonyManager.EXTRA_STATE);
            String number = intent.getStringExtra(TelephonyManager.EXTRA_INCOMING_NUMBER);
            String normalized = "unknown";
            if (TelephonyManager.EXTRA_STATE_RINGING.equals(state)) normalized = "ringing";
            else if (TelephonyManager.EXTRA_STATE_OFFHOOK.equals(state)) normalized = "offhook";
            else if (TelephonyManager.EXTRA_STATE_IDLE.equals(state)) normalized = "idle";
            Map<String, Object> values = new HashMap<>();
            values.put("state", normalized);
            values.put("number", number == null ? "" : number);
            PhoneBridgeService.emitReliableEvent(context, "call", values);
        } catch (Exception ignored) {}
    }
}
