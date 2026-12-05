package com.ayush.jarvisphone;

import android.app.Notification;
import android.content.ComponentName;
import android.content.pm.ApplicationInfo;
import android.os.Build;
import android.os.Bundle;
import android.os.Parcelable;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import android.util.Log;

import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;

public class NotificationRelayService extends NotificationListenerService {
    private static final String TAG = "JarvisNotifRelay";
    private static final int MAX_TEXT = 4000;
    private static final int MAX_LINES = 12;

    private static volatile boolean listenerConnected = false;
    private static volatile long lastCaptureAt = 0L;
    private static volatile String lastCapturePackage = "";

    private String lastFingerprint = "";
    private long lastFingerprintAt = 0L;

    public static boolean isListenerConnected() {
        return listenerConnected;
    }

    public static long getLastCaptureAt() {
        return lastCaptureAt;
    }

    public static String getLastCapturePackage() {
        return lastCapturePackage;
    }

    @Override
    public void onListenerConnected() {
        super.onListenerConnected();
        listenerConnected = true;
        Log.i(TAG, "Notification listener connected");
    }

    @Override
    public void onListenerDisconnected() {
        listenerConnected = false;
        Log.w(TAG, "Notification listener disconnected");
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                requestRebind(new ComponentName(this, NotificationRelayService.class));
            }
        } catch (Exception e) {
            Log.w(TAG, "Notification listener rebind request failed", e);
        }
        super.onListenerDisconnected();
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        if (sbn == null) return;

        try {
            Notification notification = sbn.getNotification();
            if (notification == null) return;

            String packageName = safe(sbn.getPackageName());

            // Avoid relaying Jarvis' own permanent bridge/camera/screen notifications.
            // A dedicated self-test notification can still be relayed by using id 1799.
            if (getPackageName().equals(packageName) && sbn.getId() != 1799) {
                return;
            }

            Bundle extras = notification.extras;
            String appLabel = resolveAppLabel(packageName);
            String title = extraText(extras, Notification.EXTRA_TITLE);
            String text = extraText(extras, Notification.EXTRA_TEXT);
            String bigText = extraText(extras, Notification.EXTRA_BIG_TEXT);
            String subText = extraText(extras, Notification.EXTRA_SUB_TEXT);
            String summary = extraText(extras, Notification.EXTRA_SUMMARY_TEXT);
            String textLines = extractTextLines(extras);
            String messages = extractMessagingStyle(extras);

            String bestText = firstNonEmpty(bigText, messages, textLines, text);
            if (bestText.isEmpty()) bestText = firstNonEmpty(subText, summary);

            String fingerprint = packageName + "|" + safe(sbn.getKey()) + "|" + title + "|" + bestText;
            long now = System.currentTimeMillis();
            if (fingerprint.equals(lastFingerprint) && now - lastFingerprintAt < 1500L) {
                return;
            }
            lastFingerprint = fingerprint;
            lastFingerprintAt = now;

            Map<String, Object> values = new HashMap<>();
            values.put("package", packageName);
            values.put("app", appLabel.isEmpty() ? packageName : appLabel);
            values.put("app_label", appLabel);
            values.put("title", title);
            values.put("text", bestText);
            values.put("raw_text", text);
            values.put("big_text", bigText);
            values.put("sub_text", subText);
            values.put("summary", summary);
            values.put("text_lines", textLines);
            values.put("messages", messages);
            values.put("category", safe(notification.category));
            values.put("notification_key", safe(sbn.getKey()));
            values.put("group_key", safe(sbn.getGroupKey()));
            values.put("notification_id", sbn.getId());
            values.put("tag", safe(sbn.getTag()));
            values.put("ongoing", sbn.isOngoing());
            values.put("clearable", sbn.isClearable());
            values.put("post_time", sbn.getPostTime() / 1000.0);
            values.put("captured_at", now / 1000.0);

            lastCaptureAt = now;
            lastCapturePackage = packageName;

            String eventId = PhoneBridgeService.emitReliableEvent(this, "notification", values);
            Log.i(TAG, "Captured notification from " + packageName + " event=" + eventId);
        } catch (Throwable e) {
            Log.e(TAG, "Failed to capture/relay notification", e);
        }
    }

    private String resolveAppLabel(String packageName) {
        if (packageName == null || packageName.isEmpty()) return "";
        try {
            ApplicationInfo info = getPackageManager().getApplicationInfo(packageName, 0);
            CharSequence label = getPackageManager().getApplicationLabel(info);
            return trim(label == null ? "" : label.toString());
        } catch (Exception ignored) {
            return packageName;
        }
    }

    private static String extraText(Bundle extras, String key) {
        if (extras == null || key == null) return "";
        try {
            CharSequence value = extras.getCharSequence(key);
            return trim(value == null ? "" : value.toString());
        } catch (Exception ignored) {
            return "";
        }
    }

    private static String extractTextLines(Bundle extras) {
        if (extras == null) return "";
        try {
            CharSequence[] lines = extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES);
            if (lines == null || lines.length == 0) return "";
            Set<String> unique = new LinkedHashSet<>();
            for (CharSequence line : lines) {
                String text = trim(line == null ? "" : line.toString());
                if (!text.isEmpty()) unique.add(text);
                if (unique.size() >= MAX_LINES) break;
            }
            return trim(String.join("\n", unique));
        } catch (Exception ignored) {
            return "";
        }
    }

    private static String extractMessagingStyle(Bundle extras) {
        if (extras == null) return "";
        try {
            Parcelable[] raw = extras.getParcelableArray(Notification.EXTRA_MESSAGES);
            if (raw == null || raw.length == 0) return "";
            Set<String> unique = new LinkedHashSet<>();
            for (Parcelable item : raw) {
                if (!(item instanceof Bundle)) continue;
                Bundle message = (Bundle) item;
                CharSequence senderCs = message.getCharSequence("sender");
                CharSequence textCs = message.getCharSequence("text");
                String sender = trim(senderCs == null ? "" : senderCs.toString());
                String body = trim(textCs == null ? "" : textCs.toString());
                if (body.isEmpty()) continue;
                String combined = sender.isEmpty() ? body : sender + ": " + body;
                unique.add(combined);
                if (unique.size() >= MAX_LINES) break;
            }
            return trim(String.join("\n", unique));
        } catch (Exception ignored) {
            return "";
        }
    }

    private static String firstNonEmpty(String... values) {
        if (values == null) return "";
        for (String value : values) {
            String clean = trim(value);
            if (!clean.isEmpty()) return clean;
        }
        return "";
    }

    private static String safe(String value) {
        return value == null ? "" : trim(value);
    }

    private static String trim(String value) {
        if (value == null) return "";
        String clean = value.replace('\u0000', ' ').trim();
        if (clean.length() > MAX_TEXT) clean = clean.substring(0, MAX_TEXT);
        return clean;
    }
}
