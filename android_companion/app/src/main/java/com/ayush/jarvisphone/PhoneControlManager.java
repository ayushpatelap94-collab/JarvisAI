package com.ayush.jarvisphone;

import android.app.KeyguardManager;
import android.app.NotificationManager;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.media.AudioManager;
import android.provider.Settings;

import org.json.JSONObject;

/**
 * Owner-authorized direct phone controls used by the Jarvis bridge.
 *
 * Every supported setting write returns a fresh readback. The desktop must
 * compare the requested value with this actual value before claiming success.
 * Only public Android APIs are used.
 */
public final class PhoneControlManager {
    private PhoneControlManager() {}

    public static final class Result {
        public final boolean ok;
        public final String error;
        public final JSONObject data;

        private Result(boolean ok, String error, JSONObject data) {
            this.ok = ok;
            this.error = error == null ? "" : error;
            this.data = data;
        }

        public static Result ok() { return new Result(true, "", null); }
        public static Result ok(JSONObject data) { return new Result(true, "", data); }
        public static Result error(String error) { return new Result(false, error, null); }
    }

    public static boolean supports(String action) {
        if (action == null) return false;
        switch (action) {
            case "control_status":
            case "set_brightness":
            case "brightness_step":
            case "auto_brightness":
            case "volume_set":
            case "volume_step":
            case "media_mute":
            case "ringer_mode":
            case "auto_rotate":
            case "screen_timeout":
            case "dnd":
            case "lock_device":
                return true;
            default:
                return false;
        }
    }

    public static Result execute(Context context, String action, JSONObject payload) {
        if (context == null || action == null) return Result.error("invalid_request");
        if (payload == null) payload = new JSONObject();
        try {
            switch (action) {
                case "control_status": return Result.ok(status(context));
                case "set_brightness": return setBrightness(context, payload.optInt("percent", -1));
                case "brightness_step": return stepBrightness(context, payload.optInt("delta_percent", 0));
                case "auto_brightness": return setAutoBrightness(context, payload.optBoolean("enabled", false));
                case "volume_set": return setVolume(context, payload.optString("stream", "media"), payload.optInt("percent", -1));
                case "volume_step": return stepVolume(context, payload.optString("stream", "media"), payload.optInt("delta_percent", 0));
                case "media_mute": return muteMedia(context, payload.optBoolean("muted", true));
                case "ringer_mode": return setRingerMode(context, payload.optString("mode", ""));
                case "auto_rotate": return setAutoRotate(context, payload.optBoolean("enabled", false));
                case "screen_timeout": return setScreenTimeout(context, payload.optInt("seconds", -1));
                case "dnd": return setDnd(context, payload.optBoolean("enabled", false));
                case "lock_device": return lockDevice(context);
                default: return Result.error("unsupported_action");
            }
        } catch (SecurityException e) {
            return Result.error("permission_denied");
        } catch (Exception e) {
            return Result.error("action_failed:" + e.getClass().getSimpleName());
        }
    }

    public static JSONObject capabilities(Context context) {
        JSONObject out = new JSONObject();
        try {
            out.put("brightness", true);
            out.put("media_volume", true);
            out.put("ring_volume", true);
            out.put("alarm_volume", true);
            out.put("ringer_mode", true);
            out.put("auto_rotate", true);
            out.put("screen_timeout", true);
            out.put("dnd", true);
            out.put("remote_lock", true);
            out.put("read_after_write", true);
            out.put("can_write_settings", Settings.System.canWrite(context));
            NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
            out.put("notification_policy_access", nm != null && nm.isNotificationPolicyAccessGranted());
            out.put("device_admin_active", isDeviceAdminActive(context));
        } catch (Exception ignored) {}
        return out;
    }

    public static JSONObject status(Context context) throws Exception {
        JSONObject out = capabilities(context);
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);

        int brightnessRaw = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 128);
        out.put("brightness_percent", brightnessPercent(brightnessRaw));
        int brightnessMode = Settings.System.getInt(
                context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS_MODE,
                Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL
        );
        out.put("auto_brightness", brightnessMode == Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC);
        out.put("auto_rotate", Settings.System.getInt(context.getContentResolver(), Settings.System.ACCELEROMETER_ROTATION, 1) == 1);
        out.put("screen_timeout_seconds", Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_OFF_TIMEOUT, 30000) / 1000);

        if (audio != null) {
            out.put("media_volume_percent", volumePercent(audio, AudioManager.STREAM_MUSIC));
            out.put("ring_volume_percent", volumePercent(audio, AudioManager.STREAM_RING));
            out.put("alarm_volume_percent", volumePercent(audio, AudioManager.STREAM_ALARM));
            out.put("media_muted", audio.isStreamMute(AudioManager.STREAM_MUSIC));
            out.put("ringer_mode", ringerModeName(audio.getRingerMode()));
            out.put("volume_fixed", audio.isVolumeFixed());
        }
        if (nm != null) out.put("dnd_mode", interruptionFilterName(nm.getCurrentInterruptionFilter()));
        out.put("build_identity", BuildIdentity.collect(context));
        return out;
    }

    private static Result setBrightness(Context context, int percent) throws Exception {
        if (percent < 0 || percent > 100) return Result.error("invalid_value");
        if (!Settings.System.canWrite(context)) return Result.error("write_settings_required");
        int beforeRaw = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 128);
        int value = clamp(Math.round(percent * 255f / 100f), 1, 255);
        boolean a = Settings.System.putInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS_MODE, Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL);
        boolean b = Settings.System.putInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, value);
        if (!a || !b) return Result.error("setting_write_failed");
        settle();
        int actualRaw = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, beforeRaw);
        JSONObject data = new JSONObject();
        data.put("requested", percent);
        data.put("previous_brightness_percent", brightnessPercent(beforeRaw));
        data.put("brightness_percent", brightnessPercent(actualRaw));
        data.put("brightness_raw", actualRaw);
        return Result.ok(data);
    }

    private static Result stepBrightness(Context context, int deltaPercent) throws Exception {
        if (deltaPercent == 0) return Result.error("invalid_value");
        int current = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 128);
        int currentPercent = brightnessPercent(current);
        Result result = setBrightness(context, clamp(currentPercent + deltaPercent, 0, 100));
        if (result.ok && result.data != null) {
            result.data.put("previous_brightness_percent", currentPercent);
            result.data.put("delta_percent", deltaPercent);
        }
        return result;
    }

    private static Result setAutoBrightness(Context context, boolean enabled) throws Exception {
        if (!Settings.System.canWrite(context)) return Result.error("write_settings_required");
        int before = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS_MODE, Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL);
        int requestedMode = enabled ? Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC : Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL;
        boolean ok = Settings.System.putInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS_MODE, requestedMode);
        if (!ok) return Result.error("setting_write_failed");
        settle();
        int actual = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS_MODE, before);
        JSONObject data = new JSONObject();
        data.put("requested", enabled);
        data.put("previous", before == Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC);
        data.put("auto_brightness", actual == Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC);
        return Result.ok(data);
    }

    private static Result setVolume(Context context, String streamName, int percent) throws Exception {
        if (percent < 0 || percent > 100) return Result.error("invalid_value");
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) return Result.error("audio_service_unavailable");
        if (audio.isVolumeFixed()) return Result.error("volume_fixed");
        int stream = streamFromName(streamName);
        if (stream < 0) return Result.error("invalid_value");
        int min = audio.getStreamMinVolume(stream);
        int max = audio.getStreamMaxVolume(stream);
        int previousCurrent = audio.getStreamVolume(stream);
        int previousPercent = volumePercent(audio, stream);
        int requestedRaw = min + Math.round((max - min) * percent / 100f);
        try {
            audio.setStreamVolume(stream, clamp(requestedRaw, min, max), 0);
        } catch (SecurityException e) {
            if (stream == AudioManager.STREAM_RING) return Result.error("notification_policy_access_required");
            return Result.error("permission_denied");
        }
        settle();
        int current = audio.getStreamVolume(stream);
        JSONObject data = new JSONObject();
        data.put("stream", normalizeStreamName(streamName));
        data.put("requested_percent", percent);
        data.put("previous_percent", previousPercent);
        data.put("volume_percent", volumePercent(audio, stream));
        data.put("stream_min", min);
        data.put("stream_max", max);
        data.put("stream_previous", previousCurrent);
        data.put("stream_requested", clamp(requestedRaw, min, max));
        data.put("stream_current", current);
        data.put("volume_fixed", audio.isVolumeFixed());
        return Result.ok(data);
    }

    private static Result stepVolume(Context context, String streamName, int deltaPercent) throws Exception {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) return Result.error("audio_service_unavailable");
        if (audio.isVolumeFixed()) return Result.error("volume_fixed");
        int stream = streamFromName(streamName);
        if (stream < 0 || deltaPercent == 0) return Result.error("invalid_value");
        int current = volumePercent(audio, stream);
        Result result = setVolume(context, streamName, clamp(current + deltaPercent, 0, 100));
        if (result.ok && result.data != null) {
            result.data.put("previous_percent", current);
            result.data.put("delta_percent", deltaPercent);
        }
        return result;
    }

    private static Result muteMedia(Context context, boolean muted) throws Exception {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) return Result.error("audio_service_unavailable");
        if (audio.isVolumeFixed()) return Result.error("volume_fixed");
        boolean before = audio.isStreamMute(AudioManager.STREAM_MUSIC);
        audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, muted ? AudioManager.ADJUST_MUTE : AudioManager.ADJUST_UNMUTE, 0);
        settle();
        JSONObject data = new JSONObject();
        data.put("requested", muted);
        data.put("previous", before);
        data.put("media_muted", audio.isStreamMute(AudioManager.STREAM_MUSIC));
        return Result.ok(data);
    }

    private static Result setRingerMode(Context context, String mode) throws Exception {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) return Result.error("audio_service_unavailable");
        if (audio.isVolumeFixed()) return Result.error("volume_fixed");
        int value;
        switch (mode == null ? "" : mode.toLowerCase()) {
            case "normal": value = AudioManager.RINGER_MODE_NORMAL; break;
            case "vibrate": value = AudioManager.RINGER_MODE_VIBRATE; break;
            case "silent": value = AudioManager.RINGER_MODE_SILENT; break;
            default: return Result.error("invalid_value");
        }
        int before = audio.getRingerMode();
        try { audio.setRingerMode(value); }
        catch (SecurityException e) { return Result.error("notification_policy_access_required"); }
        settle();
        JSONObject data = new JSONObject();
        data.put("requested", mode);
        data.put("previous", ringerModeName(before));
        data.put("ringer_mode", ringerModeName(audio.getRingerMode()));
        return Result.ok(data);
    }

    private static Result setAutoRotate(Context context, boolean enabled) throws Exception {
        if (!Settings.System.canWrite(context)) return Result.error("write_settings_required");
        boolean before = Settings.System.getInt(context.getContentResolver(), Settings.System.ACCELEROMETER_ROTATION, 1) == 1;
        boolean ok = Settings.System.putInt(context.getContentResolver(), Settings.System.ACCELEROMETER_ROTATION, enabled ? 1 : 0);
        if (!ok) return Result.error("setting_write_failed");
        settle();
        boolean actual = Settings.System.getInt(context.getContentResolver(), Settings.System.ACCELEROMETER_ROTATION, before ? 1 : 0) == 1;
        JSONObject data = new JSONObject();
        data.put("requested", enabled);
        data.put("previous", before);
        data.put("auto_rotate", actual);
        return Result.ok(data);
    }

    private static Result setScreenTimeout(Context context, int seconds) throws Exception {
        if (seconds < 5 || seconds > 3600) return Result.error("invalid_value");
        if (!Settings.System.canWrite(context)) return Result.error("write_settings_required");
        int before = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_OFF_TIMEOUT, 30000) / 1000;
        boolean ok = Settings.System.putInt(context.getContentResolver(), Settings.System.SCREEN_OFF_TIMEOUT, seconds * 1000);
        if (!ok) return Result.error("setting_write_failed");
        settle();
        int actual = Settings.System.getInt(context.getContentResolver(), Settings.System.SCREEN_OFF_TIMEOUT, before * 1000) / 1000;
        JSONObject data = new JSONObject();
        data.put("requested", seconds);
        data.put("previous", before);
        data.put("screen_timeout_seconds", actual);
        return Result.ok(data);
    }

    private static Result setDnd(Context context, boolean enabled) throws Exception {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return Result.error("notification_service_unavailable");
        if (!nm.isNotificationPolicyAccessGranted()) return Result.error("notification_policy_access_required");
        String before = interruptionFilterName(nm.getCurrentInterruptionFilter());
        nm.setInterruptionFilter(enabled ? NotificationManager.INTERRUPTION_FILTER_PRIORITY : NotificationManager.INTERRUPTION_FILTER_ALL);
        settle();
        JSONObject data = new JSONObject();
        data.put("requested", enabled);
        data.put("previous", before);
        data.put("dnd_mode", interruptionFilterName(nm.getCurrentInterruptionFilter()));
        return Result.ok(data);
    }

    private static Result lockDevice(Context context) throws Exception {
        DevicePolicyManager dpm = (DevicePolicyManager) context.getSystemService(Context.DEVICE_POLICY_SERVICE);
        ComponentName admin = new ComponentName(context, JarvisDeviceAdminReceiver.class);
        if (dpm == null || !dpm.isAdminActive(admin)) return Result.error("device_admin_required");
        dpm.lockNow();
        try { Thread.sleep(250); } catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
        KeyguardManager keyguard = (KeyguardManager) context.getSystemService(Context.KEYGUARD_SERVICE);
        JSONObject data = new JSONObject();
        data.put("device_admin_active", dpm.isAdminActive(admin));
        if (keyguard != null) data.put("device_locked", keyguard.isDeviceLocked());
        return Result.ok(data);
    }

    public static boolean isDeviceAdminActive(Context context) {
        try {
            DevicePolicyManager dpm = (DevicePolicyManager) context.getSystemService(Context.DEVICE_POLICY_SERVICE);
            return dpm != null && dpm.isAdminActive(new ComponentName(context, JarvisDeviceAdminReceiver.class));
        } catch (Exception ignored) { return false; }
    }

    private static int streamFromName(String name) {
        switch (normalizeStreamName(name)) {
            case "media": return AudioManager.STREAM_MUSIC;
            case "ring": return AudioManager.STREAM_RING;
            case "alarm": return AudioManager.STREAM_ALARM;
            default: return -1;
        }
    }

    private static String normalizeStreamName(String name) {
        String value = name == null ? "media" : name.toLowerCase().trim();
        if (value.equals("ringer")) return "ring";
        return value;
    }

    private static int brightnessPercent(int raw) {
        return clamp(Math.round(raw * 100f / 255f), 0, 100);
    }

    private static int volumePercent(AudioManager audio, int stream) {
        int min = audio.getStreamMinVolume(stream);
        int max = audio.getStreamMaxVolume(stream);
        int current = audio.getStreamVolume(stream);
        if (max <= min) return current > min ? 100 : 0;
        return clamp(Math.round((current - min) * 100f / (max - min)), 0, 100);
    }

    private static String ringerModeName(int mode) {
        switch (mode) {
            case AudioManager.RINGER_MODE_SILENT: return "silent";
            case AudioManager.RINGER_MODE_VIBRATE: return "vibrate";
            case AudioManager.RINGER_MODE_NORMAL: return "normal";
            default: return "unknown";
        }
    }

    private static String interruptionFilterName(int filter) {
        switch (filter) {
            case NotificationManager.INTERRUPTION_FILTER_ALL: return "off";
            case NotificationManager.INTERRUPTION_FILTER_PRIORITY: return "priority";
            case NotificationManager.INTERRUPTION_FILTER_ALARMS: return "alarms";
            case NotificationManager.INTERRUPTION_FILTER_NONE: return "none";
            default: return "unknown";
        }
    }

    private static void settle() {
        try { Thread.sleep(120); }
        catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
    }

    private static int clamp(int value, int min, int max) {
        return Math.max(min, Math.min(max, value));
    }
}
