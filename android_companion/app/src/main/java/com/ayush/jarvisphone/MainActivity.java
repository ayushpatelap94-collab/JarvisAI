package com.ayush.jarvisphone;

import android.Manifest;
import android.app.Activity;
import android.app.NotificationManager;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

public class MainActivity extends Activity {
    private static final int REQ_PERMS = 1001;
    private static final int REQ_SCREEN_CAPTURE = 1002;
    private static final String PREFS = "jarvis_phone";

    private EditText hostField;
    private EditText portField;
    private EditText nameField;
    private EditText codeField;
    private TextView status;
    private TextView connectionStatus;
    private final Handler statusHandler = new Handler(Looper.getMainLooper());
    private final Runnable statusRefresh = new Runnable() {
        @Override public void run() {
            refreshConnectionStatus();
            statusHandler.postDelayed(this, 1500);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildUi();
        requestNeededPermissions();
        loadSettings();
        if (AutoConnectManager.isPairedAndConfigured(this)) {
            AutoConnectManager.startBridgeIfConfigured(this, "app_open");
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        statusHandler.removeCallbacks(statusRefresh);
        statusHandler.post(statusRefresh);
    }

    @Override
    protected void onPause() {
        statusHandler.removeCallbacks(statusRefresh);
        super.onPause();
    }

    private TextView label(String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(14f);
        view.setTextColor(Color.rgb(30, 45, 50));
        view.setPadding(0, 18, 0, 5);
        return view;
    }

    private Button button(String text, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setText(text);
        button.setOnClickListener(listener);
        return button;
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(28, 30, 28, 40);
        scroll.addView(root);

        TextView title = new TextView(this);
        title.setText("JARVIS PHONE COMPANION");
        title.setTextSize(24f);
        title.setTextColor(Color.rgb(0, 110, 125));
        root.addView(title);

        TextView note = new TextView(this);
        note.setText("Visible, owner-authorized bridge. For remote use, enter the laptop's Tailscale IP. Do not expose the Jarvis bridge port directly to the Internet.");
        note.setTextSize(13f);
        note.setPadding(0, 8, 0, 15);
        root.addView(note);

        root.addView(label("Laptop address"));
        hostField = new EditText(this);
        hostField.setHint("192.168.1.10 or Tailscale IP");
        root.addView(hostField);

        root.addView(label("Port"));
        portField = new EditText(this);
        portField.setInputType(android.text.InputType.TYPE_CLASS_NUMBER);
        portField.setText("8765");
        root.addView(portField);

        root.addView(label("Phone name"));
        nameField = new EditText(this);
        nameField.setHint("Vivo Y02t / Realme C71");
        root.addView(nameField);

        root.addView(label("Pairing code (only needed first time)"));
        codeField = new EditText(this);
        codeField.setHint("6-digit code from Jarvis");
        codeField.setInputType(android.text.InputType.TYPE_CLASS_NUMBER);
        root.addView(codeField);

        root.addView(button("SAVE + CONNECT / PAIR", v -> connectBridge()));
        root.addView(button("STOP PHONE BRIDGE", v -> stopService(new Intent(this, PhoneBridgeService.class))));
        root.addView(button("BATTERY / BACKGROUND SETTINGS", v -> openBatterySettings()));

        connectionStatus = new TextView(this);
        connectionStatus.setTextSize(13f);
        connectionStatus.setPadding(0, 14, 0, 8);
        root.addView(connectionStatus);
        root.addView(button("OPEN NOTIFICATION ACCESS", v -> {
            try { startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)); }
            catch (Exception e) { toast("Could not open notification access settings."); }
        }));
        root.addView(label("Owner-authorized phone controls"));
        root.addView(button("ALLOW SYSTEM CONTROL", v -> openSystemControlAccess()));
        root.addView(button("ALLOW DND / RINGER CONTROL", v -> openDndControlAccess()));
        root.addView(button("ENABLE REMOTE LOCK", v -> requestRemoteLockAdmin()));
        root.addView(button("START CAMERA REMOTE MODE", v -> startCameraMode()));
        root.addView(button("STOP CAMERA REMOTE MODE", v -> stopService(new Intent(this, CameraRemoteService.class))));
        root.addView(button("START SCREEN SHARE", v -> requestScreenShare()));
        root.addView(button("STOP SCREEN SHARE", v -> stopService(new Intent(this, ScreenShareService.class))));
        root.addView(button("CLEAR PAIRING TOKEN", v -> {
            SecurePrefs.clearToken(this);
            getSharedPreferences(PREFS, MODE_PRIVATE).edit().putBoolean(AutoConnectManager.KEY_AUTO_CONNECT, false).apply();
            AutoConnectManager.setConnectionState(this, "OFFLINE", "Pairing token cleared by owner.", 0);
            toast("Pairing token cleared. Generate a new pairing code on Jarvis.");
        }));

        status = new TextView(this);
        status.setTextSize(13f);
        status.setPadding(0, 25, 0, 0);
        status.setText(
                "Privacy / Android limits:\n" +
                "• Notification access must be enabled manually.\n" +
                "• ALLOW SYSTEM CONTROL authorizes brightness, rotation and screen-timeout changes.\n" +
                "• ALLOW DND / RINGER CONTROL authorizes Do Not Disturb and ringer-mode changes where Android requires it.\n" +
                "• ENABLE REMOTE LOCK is optional and grants only the device-admin force-lock policy.\n" +
                "• Camera Remote Mode must be started by you while the app is visible.\n" +
                "• Screen Share requires Android's MediaProjection consent each session.\n" +
                "• After first secure pairing, the bridge auto-starts/reconnects while Android permits background work.\n" +
                "• Force-stop, OEM battery restrictions, or OS policy can prevent background restart; Jarvis reports this instead of faking a connection.\n" +
                "• Protected radio/network toggles are intentionally not bypassed in Stage 1.\n" +
                "• Call audio cannot be routed to the laptop by a normal Android app. Call alerts and best-effort accept are supported; reject may require default-dialer privileges."
        );
        root.addView(status);

        setContentView(scroll);
    }

    private void loadSettings() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        hostField.setText(prefs.getString("host", ""));
        portField.setText(String.valueOf(prefs.getInt("port", 8765)));
        nameField.setText(prefs.getString("name", Build.MANUFACTURER + " " + Build.MODEL));
    }

    private void connectBridge() {
        String host = hostField.getText().toString().trim();
        String name = nameField.getText().toString().trim();
        String code = codeField.getText().toString().trim();
        int port;
        try { port = Integer.parseInt(portField.getText().toString().trim()); }
        catch (Exception e) { port = 8765; }
        if (host.isEmpty()) { toast("Enter the laptop address first."); return; }
        if (port < 1 || port > 65535) { toast("Enter a valid port between 1 and 65535."); return; }
        if (name.isEmpty()) name = Build.MANUFACTURER + " " + Build.MODEL;

        String savedToken = SecurePrefs.loadToken(this);
        boolean alreadyPaired = savedToken != null && !savedToken.isEmpty();
        if (!alreadyPaired) {
            if (code.isEmpty()) {
                toast("Enter a fresh 6-digit pairing code from Jarvis first.");
                return;
            }
            if (!code.matches("\\d{6}")) {
                toast("Pairing code must be exactly 6 digits.");
                return;
            }
        }

        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String deviceId = prefs.getString("device_id", "");
        if (deviceId == null || deviceId.isEmpty()) deviceId = UUID.randomUUID().toString();
        prefs.edit()
                .putString("host", host)
                .putInt("port", port)
                .putString("name", name)
                .putString("device_id", deviceId)
                .putString("pairing_code", code)
                .putBoolean(AutoConnectManager.KEY_AUTO_CONNECT, true)
                .apply();

        if (alreadyPaired) {
            AutoConnectManager.startBridgeIfConfigured(this, "manual_reconnect");
        } else {
            Intent intent = new Intent(this, PhoneBridgeService.class);
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(intent); else startService(intent);
        }
        codeField.setText("");
        toast(alreadyPaired
                ? "Reconnecting to Jarvis with the saved secure pairing token."
                : "Pairing with Jarvis using the fresh 6-digit code.");
    }

    private void openSystemControlAccess() {
        try {
            if (Settings.System.canWrite(this)) {
                toast("System-control access is already enabled.");
                return;
            }
            Intent intent = new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS);
            intent.setData(Uri.parse("package:" + getPackageName()));
            startActivity(intent);
        } catch (Exception e) {
            toast("Could not open Modify system settings access.");
        }
    }

    private void openDndControlAccess() {
        try {
            NotificationManager manager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (manager != null && manager.isNotificationPolicyAccessGranted()) {
                toast("DND/ringer control access is already enabled.");
                return;
            }
            startActivity(new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS));
        } catch (Exception e) {
            toast("Could not open Do Not Disturb access settings.");
        }
    }

    private void requestRemoteLockAdmin() {
        try {
            DevicePolicyManager manager = (DevicePolicyManager) getSystemService(DEVICE_POLICY_SERVICE);
            ComponentName admin = new ComponentName(this, JarvisDeviceAdminReceiver.class);
            if (manager != null && manager.isAdminActive(admin)) {
                toast("Remote lock access is already enabled.");
                return;
            }
            Intent intent = new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN);
            intent.putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin);
            intent.putExtra(
                    DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                    "Jarvis uses this permission only for the owner-requested remote lock command."
            );
            startActivity(intent);
        } catch (Exception e) {
            toast("Could not open remote-lock authorization.");
        }
    }

    private void startCameraMode() {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestNeededPermissions();
            toast("Camera permission is required first.");
            return;
        }
        Intent intent = new Intent(this, CameraRemoteService.class);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(intent); else startService(intent);
        toast("Camera Remote Mode starting. A persistent notification will remain visible.");
    }

    private void requestScreenShare() {
        MediaProjectionManager manager = (MediaProjectionManager) getSystemService(Context.MEDIA_PROJECTION_SERVICE);
        startActivityForResult(manager.createScreenCaptureIntent(), REQ_SCREEN_CAPTURE);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_SCREEN_CAPTURE && resultCode == RESULT_OK && data != null) {
            Intent service = new Intent(this, ScreenShareService.class);
            service.putExtra("resultCode", resultCode);
            service.putExtra("resultData", data);
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(service); else startService(service);
            toast("Screen sharing started. Android's foreground notification remains visible.");
        }
    }

    private void openBatterySettings() {
        try {
            Intent intent = new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS);
            startActivity(intent);
        } catch (Exception e) {
            try { startActivity(new Intent(Settings.ACTION_SETTINGS)); }
            catch (Exception ignored) { toast("Could not open battery settings."); }
        }
    }

    private void refreshConnectionStatus() {
        if (connectionStatus == null) return;
        try {
            SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
            String state = prefs.getString("connection_state", "OFFLINE");
            String stage = prefs.getString("connection_stage", "UNKNOWN");
            String failureStage = prefs.getString("last_failure_stage", "");
            String lastException = prefs.getString("last_exception", "");
            int retries = prefs.getInt("retry_count", 0);
            String error = prefs.getString("last_error", "");
            long lastAttempt = prefs.getLong("last_attempt_ms", 0L);
            long lastTcp = prefs.getLong("last_tcp_connected_ms", 0L);
            long lastChallenge = prefs.getLong("last_challenge_ms", 0L);
            long lastAuthSent = prefs.getLong("last_auth_sent_ms", 0L);
            long lastAuthenticated = prefs.getLong("last_authenticated_ms", 0L);
            long lastSuccess = prefs.getLong("last_successful_connection_ms", 0L);
            PowerManager power = (PowerManager) getSystemService(POWER_SERVICE);
            boolean batteryExempt = power != null && power.isIgnoringBatteryOptimizations(getPackageName());
            JSONObject identity = BuildIdentity.collect(this);
            StringBuilder text = new StringBuilder();
            text.append("Connection: ").append(state)
                    .append(" | stage=").append(stage)
                    .append(" | retries=").append(retries)
                    .append("\nApp: ").append(identity.optString("app_version", "unknown"))
                    .append(" | build=").append(identity.optString("build_id", "unknown"))
                    .append("\nDevice: ").append(identity.optString("manufacturer", ""))
                    .append(" ").append(identity.optString("model", ""))
                    .append(" | Android ").append(identity.optString("android_release", "unknown"))
                    .append("\nBattery optimization exempt: ").append(batteryExempt ? "yes" : "no");
            if (lastAttempt > 0) text.append("\nLast attempt: ").append(new java.util.Date(lastAttempt));
            if (lastTcp > 0) text.append("\nTCP connected: ").append(new java.util.Date(lastTcp));
            if (lastChallenge > 0) text.append("\nChallenge received: ").append(new java.util.Date(lastChallenge));
            if (lastAuthSent > 0) text.append("\nAuth sent: ").append(new java.util.Date(lastAuthSent));
            if (lastAuthenticated > 0) text.append("\nAuthenticated: ").append(new java.util.Date(lastAuthenticated));
            if (lastSuccess > 0) text.append("\nLast connected: ").append(new java.util.Date(lastSuccess));
            if (failureStage != null && !failureStage.trim().isEmpty()) text.append("\nLast failure stage: ").append(failureStage);
            if (lastException != null && !lastException.trim().isEmpty()) text.append(" (").append(lastException).append(")");
            if (error != null && !error.trim().isEmpty()) text.append("\nLast error: ").append(error);
            String apkHash = identity.optString("apk_sha256", "");
            if (!apkHash.isEmpty()) text.append("\nAPK SHA-256: ").append(apkHash.substring(0, Math.min(16, apkHash.length()))).append("...");
            connectionStatus.setText(text.toString());
        } catch (Exception e) {
            connectionStatus.setText("Connection diagnostics unavailable: " + e.getClass().getSimpleName());
        }
    }

    private void requestNeededPermissions() {
        if (Build.VERSION.SDK_INT < 23) return;
        List<String> permissions = new ArrayList<>();
        addIfMissing(permissions, Manifest.permission.CAMERA);
        addIfMissing(permissions, Manifest.permission.RECEIVE_SMS);
        addIfMissing(permissions, Manifest.permission.SEND_SMS);
        addIfMissing(permissions, Manifest.permission.READ_PHONE_STATE);
        if (Build.VERSION.SDK_INT >= 26) addIfMissing(permissions, Manifest.permission.ANSWER_PHONE_CALLS);
        if (Build.VERSION.SDK_INT >= 33) addIfMissing(permissions, Manifest.permission.POST_NOTIFICATIONS);
        if (!permissions.isEmpty()) requestPermissions(permissions.toArray(new String[0]), REQ_PERMS);
    }

    private void addIfMissing(List<String> list, String permission) {
        if (checkSelfPermission(permission) != PackageManager.PERMISSION_GRANTED) list.add(permission);
    }

    private void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }
}
