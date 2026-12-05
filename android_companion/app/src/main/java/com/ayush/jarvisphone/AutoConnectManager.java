package com.ayush.jarvisphone;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;

/** Owner-visible auto-connect policy. Initial pairing is never bypassed. */
public final class AutoConnectManager {
    public static final String PREFS = "jarvis_phone";
    public static final String KEY_AUTO_CONNECT = "auto_connect_enabled";

    private AutoConnectManager() {}

    public static boolean isPairedAndConfigured(Context context) {
        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String host = prefs.getString("host", "");
        String deviceId = prefs.getString("device_id", "");
        String token = SecurePrefs.loadToken(context);
        return prefs.getBoolean(KEY_AUTO_CONNECT, true)
                && host != null && !host.trim().isEmpty()
                && deviceId != null && !deviceId.trim().isEmpty()
                && token != null && !token.isEmpty();
    }

    public static boolean startBridgeIfConfigured(Context context, String reason) {
        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        if (!isPairedAndConfigured(context)) {
            setConnectionState(context, "OFFLINE", "Not auto-started: phone is not securely paired/configured.", 0);
            return false;
        }
        try {
            prefs.edit().putString("last_auto_start_reason", String.valueOf(reason)).apply();
            Intent intent = new Intent(context, PhoneBridgeService.class);
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent); else context.startService(intent);
            return true;
        } catch (Exception e) {
            setConnectionState(context, "OFFLINE", "Auto-start blocked: " + e.getClass().getSimpleName(), 0);
            return false;
        }
    }

    public static void setConnectionState(Context context, String state, String error, int retryCount) {
        SharedPreferences.Editor editor = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putString("connection_state", state == null ? "OFFLINE" : state)
                .putInt("retry_count", Math.max(0, retryCount))
                .putString("last_error", error == null ? "" : error);
        if ("CONNECTED".equals(state)) {
            editor.putLong("last_successful_connection_ms", System.currentTimeMillis());
        }
        editor.apply();
    }
}
