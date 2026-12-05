package com.ayush.jarvisphone;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.os.BatteryManager;
import android.os.PowerManager;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;
import android.telecom.TelecomManager;
import android.telephony.SmsManager;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.net.ConnectException;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

public class PhoneBridgeService extends Service {
    private static final String CHANNEL = "jarvis_bridge";
    private static final int NOTIFICATION_ID = 1701;
    private static final String PREFS = "jarvis_phone";
    private static final String EVENT_QUEUE_PREFS = "jarvis_reliable_events";
    private static final String EVENT_QUEUE_KEY = "queue";
    private static final int RELIABLE_QUEUE_LIMIT = 120;
    private static final String TAG = "JarvisPhoneBridge";
    private static final String TEST_CHANNEL = "jarvis_relay_test";
    private static final int TEST_NOTIFICATION_ID = 1799;
    private static final int CONNECT_TIMEOUT_MS = 10000;
    private static final int AUTH_TIMEOUT_MS = 15000;
    private static final int STEADY_READ_TIMEOUT_MS = 1000;
    private static final long HEARTBEAT_INTERVAL_MS = 20000L;
    private static final long HEARTBEAT_STALE_MS = 70000L;
    private static final long INITIAL_RETRY_MS = 2000L;
    private static final long MAX_RETRY_MS = 30000L;
    private static final Object RELIABLE_QUEUE_LOCK = new Object();
    private static volatile PhoneBridgeService instance;

    private volatile boolean running = false;
    private volatile boolean authenticated = false;
    private volatile BufferedWriter writer;
    private final Object writerLock = new Object();
    private final Set<String> sentReliableIds = new HashSet<>();
    private final AtomicBoolean reliableFlushRunning = new AtomicBoolean(false);
    private final AtomicBoolean resetBackoffRequested = new AtomicBoolean(false);
    private final Object retrySignal = new Object();
    private Thread worker;
    private volatile Socket activeSocket;
    private volatile long lastHeartbeatAckMs = 0L;
    private volatile long lastSuccessfulConnectionMs = 0L;
    private volatile long lastAttemptMs = 0L;
    private volatile long lastTcpConnectedMs = 0L;
    private volatile long lastChallengeMs = 0L;
    private volatile long lastAuthSentMs = 0L;
    private volatile long lastAuthenticatedMs = 0L;
    private volatile long lastNetworkEventMs = 0L;
    private volatile int retryCount = 0;
    private volatile String connectionState = "OFFLINE";
    private volatile String connectionStage = "IDLE";
    private volatile String lastFailureStage = "";
    private volatile String lastException = "";
    private volatile String lastError = "";
    private ConnectivityManager connectivityManager;
    private ConnectivityManager.NetworkCallback networkCallback;

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        createChannel();
        setConnectionState("CONNECTING", "");
        startForeground(NOTIFICATION_ID, buildNotification("CONNECTING - Jarvis phone bridge"));
        registerNetworkCallback();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!running) {
            running = true;
            worker = new Thread(this::connectionLoop, "JarvisPhoneBridge");
            worker.start();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        authenticated = false;
        closeActiveSocket();
        unregisterNetworkCallback();
        setConnectionStage("IDLE");
        setConnectionState("OFFLINE", "Bridge service stopped.");
        synchronized (retrySignal) { retrySignal.notifyAll(); }
        instance = null;
        writer = null;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }

    private static JSONObject buildEvent(String kind, Map<String, Object> values, String eventId) throws Exception {
        JSONObject event = new JSONObject();
        event.put("type", "event");
        event.put("kind", kind);
        event.put("time", System.currentTimeMillis() / 1000.0);
        if (eventId != null && !eventId.isEmpty()) event.put("event_id", eventId);
        if (values != null) {
            for (Map.Entry<String, Object> entry : values.entrySet()) {
                event.put(entry.getKey(), entry.getValue());
            }
        }
        return event;
    }

    public static void emitEvent(String kind, Map<String, Object> values) {
        PhoneBridgeService service = instance;
        if (service == null) return;
        try {
            service.sendJson(buildEvent(kind, values, ""));
        } catch (Exception e) {
            Log.w(TAG, "Transient event send failed: " + kind, e);
        }
    }

    /**
     * Reliable path for notifications/SMS/call events. The event is saved first,
     * replayed after reconnect, and removed only after the desktop acknowledges it.
     */
    public static String emitReliableEvent(Context context, String kind, Map<String, Object> values) {
        String eventId = UUID.randomUUID().toString();
        try {
            JSONObject event = buildEvent(kind, values, eventId);
            storeReliableEvent(context, event);
            PhoneBridgeService service = instance;
            if (service != null) service.kickReliableFlush();
            return eventId;
        } catch (Exception e) {
            Log.e(TAG, "Could not queue reliable event: " + kind, e);
            return "queue-error";
        }
    }

    public static void emitFrame(String kind, String base64Png) {
        Map<String, Object> values = new HashMap<>();
        values.put("data", base64Png);
        emitEvent(kind, values);
    }

    private static void storeReliableEvent(Context context, JSONObject event) throws Exception {
        if (context == null || event == null) return;
        synchronized (RELIABLE_QUEUE_LOCK) {
            SharedPreferences prefs = context.getApplicationContext().getSharedPreferences(EVENT_QUEUE_PREFS, Context.MODE_PRIVATE);
            JSONArray current;
            try { current = new JSONArray(prefs.getString(EVENT_QUEUE_KEY, "[]")); }
            catch (Exception ignored) { current = new JSONArray(); }

            JSONArray next = new JSONArray();
            int start = Math.max(0, current.length() - (RELIABLE_QUEUE_LIMIT - 1));
            for (int i = start; i < current.length(); i++) {
                JSONObject item = current.optJSONObject(i);
                if (item != null) next.put(item);
            }
            next.put(event);
            prefs.edit().putString(EVENT_QUEUE_KEY, next.toString()).apply();
        }
    }

    private JSONArray loadReliableEvents() {
        synchronized (RELIABLE_QUEUE_LOCK) {
            SharedPreferences prefs = getSharedPreferences(EVENT_QUEUE_PREFS, MODE_PRIVATE);
            try { return new JSONArray(prefs.getString(EVENT_QUEUE_KEY, "[]")); }
            catch (Exception ignored) { return new JSONArray(); }
        }
    }

    private int reliableQueueSize() {
        return loadReliableEvents().length();
    }

    private void removeReliableEvent(String eventId) {
        if (eventId == null || eventId.isEmpty()) return;
        synchronized (RELIABLE_QUEUE_LOCK) {
            SharedPreferences prefs = getSharedPreferences(EVENT_QUEUE_PREFS, MODE_PRIVATE);
            JSONArray current;
            try { current = new JSONArray(prefs.getString(EVENT_QUEUE_KEY, "[]")); }
            catch (Exception ignored) { current = new JSONArray(); }
            JSONArray next = new JSONArray();
            for (int i = 0; i < current.length(); i++) {
                JSONObject item = current.optJSONObject(i);
                if (item == null) continue;
                if (!eventId.equals(item.optString("event_id", ""))) next.put(item);
            }
            prefs.edit().putString(EVENT_QUEUE_KEY, next.toString()).apply();
        }
        synchronized (sentReliableIds) { sentReliableIds.remove(eventId); }
        Log.i(TAG, "Reliable event acknowledged: " + eventId);
    }

    private void kickReliableFlush() {
        if (!authenticated || writer == null) return;
        if (!reliableFlushRunning.compareAndSet(false, true)) return;
        new Thread(() -> {
            try {
                flushReliableEvents();
            } finally {
                reliableFlushRunning.set(false);
                if (authenticated && writer != null && hasUnsentReliableEvents()) {
                    kickReliableFlush();
                }
            }
        }, "JarvisReliableEventFlush").start();
    }

    private boolean hasUnsentReliableEvents() {
        JSONArray queue = loadReliableEvents();
        for (int i = 0; i < queue.length(); i++) {
            JSONObject event = queue.optJSONObject(i);
            if (event == null) continue;
            String eventId = event.optString("event_id", "");
            if (eventId.isEmpty()) return true;
            synchronized (sentReliableIds) {
                if (!sentReliableIds.contains(eventId)) return true;
            }
        }
        return false;
    }

    private void flushReliableEvents() {
        if (!authenticated || writer == null) return;
        JSONArray queue = loadReliableEvents();
        for (int i = 0; i < queue.length(); i++) {
            if (!authenticated || writer == null) return;
            JSONObject event = queue.optJSONObject(i);
            if (event == null) continue;
            String eventId = event.optString("event_id", "");
            synchronized (sentReliableIds) {
                if (!eventId.isEmpty() && sentReliableIds.contains(eventId)) continue;
            }
            try {
                sendJson(event);
                if (!eventId.isEmpty()) {
                    synchronized (sentReliableIds) { sentReliableIds.add(eventId); }
                }
                Log.i(TAG, "Reliable event sent: " + event.optString("kind") + " " + eventId);
            } catch (Exception e) {
                Log.w(TAG, "Reliable event flush stopped", e);
                return;
            }
        }
    }

    private void connectionLoop() {
        long backoff = INITIAL_RETRY_MS;
        while (running) {
            SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
            String host = prefs.getString("host", "");
            int port = prefs.getInt("port", 8765);
            String deviceId = prefs.getString("device_id", "");
            String name = prefs.getString("name", Build.MANUFACTURER + " " + Build.MODEL);
            String pairingCode = prefs.getString("pairing_code", "");
            String token = SecurePrefs.loadToken(this);

            if (host == null || host.trim().isEmpty() || deviceId == null || deviceId.isEmpty()) {
                setConnectionStage("CONFIG");
                setConnectionState("OFFLINE", "Laptop address/device identity is not configured.");
                waitForRetry(5000);
                continue;
            }
            if (!hasUsableNetwork()) {
                setConnectionStage("WAIT_NETWORK");
                setConnectionState("RETRYING", "No usable network. Waiting for connectivity.");
                waitForRetry(15000);
                continue;
            }

            Socket socket = new Socket();
            activeSocket = socket;
            try {
                lastAttemptMs = System.currentTimeMillis();
                lastException = "";
                setConnectionStage("TCP_CONNECT");
                setConnectionState("CONNECTING", "");

                socket.connect(new InetSocketAddress(host.trim(), port), CONNECT_TIMEOUT_MS);
                lastTcpConnectedMs = System.currentTimeMillis();
                backoff = INITIAL_RETRY_MS;

                // Handshake traffic can legitimately take more than one second on
                // mobile/Tailscale paths. Use a dedicated authentication timeout,
                // then restore the one-second polling timeout only after auth passes.
                socket.setSoTimeout(AUTH_TIMEOUT_MS);
                BufferedReader reader = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8));
                BufferedWriter localWriter = new BufferedWriter(new OutputStreamWriter(socket.getOutputStream(), StandardCharsets.UTF_8));
                writer = localWriter;

                setConnectionStage("WAIT_CHALLENGE");
                String challengeLine = reader.readLine();
                if (challengeLine == null) throw new IllegalStateException("No challenge from desktop");
                JSONObject challenge = new JSONObject(challengeLine);
                if (!"challenge".equals(challenge.optString("type"))) throw new IllegalStateException("No challenge from desktop");
                String nonce = challenge.optString("nonce", "");
                if (nonce.isEmpty()) throw new IllegalStateException("Desktop challenge nonce missing");
                lastChallengeMs = System.currentTimeMillis();
                backoff = INITIAL_RETRY_MS;
                setConnectionState("AUTHENTICATING", "");

                setConnectionStage("SEND_AUTH");
                JSONObject hello = new JSONObject();
                hello.put("device_id", deviceId);
                hello.put("name", name);
                hello.put("capabilities", capabilitiesJson());
                hello.put("build_identity", BuildIdentity.collect(this));

                if (token != null && !token.isEmpty()) {
                    hello.put("type", "auth");
                    hello.put("mac", hmac(token, nonce + "|" + deviceId));
                } else {
                    if (pairingCode == null || pairingCode.trim().isEmpty()) throw new IllegalStateException("Pairing code required");
                    hello.put("type", "pair");
                    hello.put("code", pairingCode.trim());
                }
                sendJson(hello);
                lastAuthSentMs = System.currentTimeMillis();

                setConnectionStage("WAIT_AUTH_REPLY");
                String authLine = reader.readLine();
                if (authLine == null) throw new IllegalStateException("Desktop closed during authentication");
                JSONObject auth = new JSONObject(authLine);
                String type = auth.optString("type", "");
                if ("paired".equals(type)) {
                    String newToken = auth.optString("token", "");
                    if (newToken.isEmpty()) throw new IllegalStateException("No token in pairing response");
                    SecurePrefs.saveToken(this, newToken);
                    prefs.edit()
                            .putString("pairing_code", "")
                            .putBoolean(AutoConnectManager.KEY_AUTO_CONNECT, true)
                            .apply();
                    token = newToken;
                } else if (!"authenticated".equals(type)) {
                    String authError = auth.optString("error", type);
                    if ("error".equals(type) && "device_not_paired".equals(authError)) SecurePrefs.clearToken(this);
                    if ("error".equals(type) && "invalid_or_expired_pairing_code".equals(authError)) {
                        prefs.edit().putString("pairing_code", "").apply();
                    }
                    throw new IllegalStateException("Authentication failed: " + authError);
                }

                authenticated = true;
                resetBackoffRequested.set(false);
                retryCount = 0;
                lastError = "";
                lastException = "";
                lastFailureStage = "";
                lastSuccessfulConnectionMs = System.currentTimeMillis();
                lastAuthenticatedMs = lastSuccessfulConnectionMs;
                lastHeartbeatAckMs = lastSuccessfulConnectionMs;
                setConnectionStage("CONNECTED");
                setConnectionState("CONNECTED", "");
                socket.setSoTimeout(STEADY_READ_TIMEOUT_MS);
                synchronized (sentReliableIds) { sentReliableIds.clear(); }
                updateNotification("CONNECTED - Jarvis " + host + ":" + port);
                kickReliableFlush();
                backoff = INITIAL_RETRY_MS;
                long lastHeartbeatSent = 0L;

                while (running && socket.isConnected() && !socket.isClosed()) {
                    if (!hasUsableNetwork()) {
                        setConnectionStage("WAIT_NETWORK");
                        throw new IOException("network_lost");
                    }
                    long now = System.currentTimeMillis();
                    if (now - lastHeartbeatSent > HEARTBEAT_INTERVAL_MS) {
                        sendHeartbeat();
                        lastHeartbeatSent = now;
                    }
                    if (lastHeartbeatSent > 0 && now - lastHeartbeatAckMs > HEARTBEAT_STALE_MS) {
                        setConnectionStage("HEARTBEAT_STALE");
                        throw new SocketTimeoutException("heartbeat_ack_stale");
                    }
                    try {
                        String line = reader.readLine();
                        if (line == null) break;
                        handleDesktopMessage(new JSONObject(line));
                    } catch (SocketTimeoutException ignored) {
                        // Short timeout is only for the authenticated steady-state loop.
                        // It keeps heartbeat/stale-link checks responsive.
                    }
                }
            } catch (Exception e) {
                retryCount += 1;
                lastFailureStage = connectionStage;
                lastException = e.getClass().getSimpleName();
                lastError = friendlyConnectionError(e, lastFailureStage);
                persistConnectionDiagnostics();
                setConnectionState("RETRYING", lastError);
                updateNotification("RETRYING - " + lastError);
                Log.w(TAG, "Reconnect failed at stage=" + lastFailureStage + ": " + lastError, e);
            } finally {
                authenticated = false;
                writer = null;
                activeSocket = null;
                synchronized (sentReliableIds) { sentReliableIds.clear(); }
                try { socket.close(); } catch (Exception ignored) {}
            }
            if (running) {
                waitForRetry(backoff);
                if (resetBackoffRequested.getAndSet(false)) {
                    backoff = INITIAL_RETRY_MS;
                } else {
                    backoff = Math.min(MAX_RETRY_MS, backoff * 2);
                }
            }
        }
        setConnectionStage("IDLE");
        setConnectionState("OFFLINE", "Bridge worker stopped.");
    }

    private void setConnectionState(String state, String error) {
        connectionState = state == null ? "OFFLINE" : state;
        lastError = error == null ? "" : error;
        AutoConnectManager.setConnectionState(this, connectionState, lastError, retryCount);
        persistConnectionDiagnostics();
    }

    private void setConnectionStage(String stage) {
        connectionStage = stage == null || stage.trim().isEmpty() ? "UNKNOWN" : stage;
        persistConnectionDiagnostics();
        Log.i(TAG, "Connection stage=" + connectionStage);
    }

    private void persistConnectionDiagnostics() {
        try {
            getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                    .putString("connection_stage", connectionStage)
                    .putString("last_failure_stage", lastFailureStage)
                    .putString("last_exception", lastException)
                    .putLong("last_attempt_ms", lastAttemptMs)
                    .putLong("last_tcp_connected_ms", lastTcpConnectedMs)
                    .putLong("last_challenge_ms", lastChallengeMs)
                    .putLong("last_auth_sent_ms", lastAuthSentMs)
                    .putLong("last_authenticated_ms", lastAuthenticatedMs)
                    .putLong("last_network_event_ms", lastNetworkEventMs)
                    .apply();
        } catch (Exception ignored) {}
    }

    private boolean hasUsableNetwork() {
        try {
            ConnectivityManager cm = connectivityManager != null
                    ? connectivityManager
                    : (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) return false;
            Network active = cm.getActiveNetwork();
            if (active == null) return false;
            NetworkCapabilities caps = cm.getNetworkCapabilities(active);
            return caps != null && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
        } catch (Exception ignored) {
            return false;
        }
    }

    private void registerNetworkCallback() {
        try {
            connectivityManager = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            if (connectivityManager == null) return;
            networkCallback = new ConnectivityManager.NetworkCallback() {
                @Override public void onAvailable(Network network) {
                    lastNetworkEventMs = System.currentTimeMillis();
                    if (!authenticated) resetBackoffRequested.set(true);
                    persistConnectionDiagnostics();
                    synchronized (retrySignal) { retrySignal.notifyAll(); }
                }
                @Override public void onLost(Network network) {
                    lastNetworkEventMs = System.currentTimeMillis();
                    resetBackoffRequested.set(true);
                    persistConnectionDiagnostics();
                    if (!hasUsableNetwork()) {
                        setConnectionStage("WAIT_NETWORK");
                        setConnectionState("RETRYING", "Network lost. Waiting for connectivity.");
                        closeActiveSocket();
                    }
                }
            };
            connectivityManager.registerDefaultNetworkCallback(networkCallback);
        } catch (Exception e) {
            lastException = e.getClass().getSimpleName();
            lastError = "Network callback unavailable: " + lastException;
            persistConnectionDiagnostics();
        }
    }

    private void unregisterNetworkCallback() {
        try {
            if (connectivityManager != null && networkCallback != null) connectivityManager.unregisterNetworkCallback(networkCallback);
        } catch (Exception ignored) {}
        networkCallback = null;
    }

    private void closeActiveSocket() {
        Socket socket = activeSocket;
        if (socket != null) {
            try { socket.close(); } catch (Exception ignored) {}
        }
    }

    private void waitForRetry(long millis) {
        synchronized (retrySignal) {
            if (resetBackoffRequested.get()) return;
            try { retrySignal.wait(Math.max(500L, millis)); }
            catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
        }
    }

    private String friendlyConnectionError(Exception e, String stage) {
        String message = e.getMessage() == null ? "" : e.getMessage();
        String where = stage == null ? "UNKNOWN" : stage;
        if (e instanceof UnknownHostException) {
            return "Laptop address not found — check the saved IP/address. [stage=" + where + "]";
        }
        if (e instanceof ConnectException) {
            return "Laptop bridge refused the TCP connection — check Jarvis/firewall. [stage=" + where + "]";
        }
        if (e instanceof SocketTimeoutException) {
            if ("TCP_CONNECT".equals(where)) {
                return "TCP connect timed out after " + CONNECT_TIMEOUT_MS + " ms. [stage=TCP_CONNECT]";
            }
            if ("WAIT_CHALLENGE".equals(where)) {
                return "TCP connected, but Jarvis challenge was not received within " + AUTH_TIMEOUT_MS + " ms. [stage=WAIT_CHALLENGE]";
            }
            if ("WAIT_AUTH_REPLY".equals(where)) {
                return "Authentication reply timed out after " + AUTH_TIMEOUT_MS + " ms. [stage=WAIT_AUTH_REPLY]";
            }
            if ("HEARTBEAT_STALE".equals(where) || message.contains("heartbeat_ack_stale")) {
                return "Connected socket became stale because heartbeat ACKs stopped. [stage=HEARTBEAT_STALE]";
            }
            return "Jarvis bridge read timed out. [stage=" + where + "]";
        }
        if (message.contains("Pairing code required")) {
            return "Pairing code required — open the app and enter a fresh 6-digit code. [stage=" + where + "]";
        }
        if (message.contains("invalid_or_expired_pairing_code")) {
            return "Pairing code invalid or expired — generate a fresh code in Jarvis. [stage=" + where + "]";
        }
        if (message.contains("device_not_paired")) {
            return "Saved pairing is no longer valid — generate a fresh pairing code. [stage=" + where + "]";
        }
        if (message.toLowerCase().contains("authentication failed")) {
            return "Secure authentication failed. [stage=" + where + "]";
        }
        if (message.contains("pairing_secret_unavailable")) {
            return "Laptop pairing secret unavailable — unpair and pair again. [stage=" + where + "]";
        }
        if (message.contains("No challenge from desktop")) {
            return "Connected to the port, but it did not return a valid Jarvis challenge. [stage=" + where + "]";
        }
        if (message.contains("Desktop challenge nonce missing")) {
            return "Jarvis challenge was malformed because nonce was missing. [stage=" + where + "]";
        }
        if (message.contains("Desktop closed during authentication")) {
            return "Jarvis closed the socket during authentication. [stage=" + where + "]";
        }
        if (message.contains("network_lost")) {
            return "Network path disappeared; waiting to reconnect. [stage=" + where + "]";
        }
        String simple = e.getClass().getSimpleName();
        if (simple == null || simple.isEmpty()) simple = "connection error";
        return "Jarvis bridge offline — " + simple + ". Retrying. [stage=" + where + "]";
    }

    private JSONObject capabilitiesJson() throws Exception {
        JSONObject caps = new JSONObject();
        caps.put("notifications", true);
        caps.put("notification_listener_connected", NotificationRelayService.isListenerConnected());
        caps.put("sms_receive", checkSelfPermission(Manifest.permission.RECEIVE_SMS) == PackageManager.PERMISSION_GRANTED);
        caps.put("sms_send", checkSelfPermission(Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED);
        caps.put("call_state", checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED);
        caps.put("accept_call", Build.VERSION.SDK_INT >= 26 && checkSelfPermission(Manifest.permission.ANSWER_PHONE_CALLS) == PackageManager.PERMISSION_GRANTED);
        caps.put("reject_call", false);
        caps.put("flash", checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED);
        caps.put("camera_remote_mode", CameraRemoteService.isRunning());
        caps.put("screen_share", ScreenShareService.isRunning());
        caps.put("phone_controls", PhoneControlManager.capabilities(this));
        caps.put("call_audio_bridge", false);
        return caps;
    }

    private void sendHeartbeat() {
        try {
            BatteryManager manager = (BatteryManager) getSystemService(BATTERY_SERVICE);
            int battery = manager == null ? -1 : manager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
            PowerManager power = (PowerManager) getSystemService(POWER_SERVICE);
            JSONObject status = new JSONObject();
            status.put("battery_percent", battery);
            status.put("connection_state", connectionState);
            status.put("connection_stage", connectionStage);
            status.put("last_failure_stage", lastFailureStage);
            status.put("last_exception", lastException);
            status.put("retry_count", retryCount);
            status.put("last_error", lastError);
            status.put("last_attempt_ms", lastAttemptMs);
            status.put("last_tcp_connected_ms", lastTcpConnectedMs);
            status.put("last_challenge_ms", lastChallengeMs);
            status.put("last_auth_sent_ms", lastAuthSentMs);
            status.put("last_authenticated_ms", lastAuthenticatedMs);
            status.put("last_network_event_ms", lastNetworkEventMs);
            status.put("last_successful_connection_ms", lastSuccessfulConnectionMs);
            status.put("last_heartbeat_ack_ms", lastHeartbeatAckMs);
            status.put("battery_optimization_ignored", power != null && power.isIgnoringBatteryOptimizations(getPackageName()));
            status.put("camera_remote_mode", CameraRemoteService.isRunning());
            status.put("screen_share", ScreenShareService.isRunning());
            status.put("notification_listener_connected", NotificationRelayService.isListenerConnected());
            status.put("notification_last_capture_at", NotificationRelayService.getLastCaptureAt() / 1000.0);
            status.put("notification_last_package", NotificationRelayService.getLastCapturePackage());
            status.put("notification_queue_pending", reliableQueueSize());
            status.put("build_identity", BuildIdentity.collect(this));
            JSONObject msg = new JSONObject();
            msg.put("type", "heartbeat");
            msg.put("status", status);
            msg.put("capabilities", capabilitiesJson());
            sendJson(msg);
        } catch (Exception e) {
            Log.w(TAG, "Heartbeat send failed", e);
        }
    }

    private void handleDesktopMessage(JSONObject msg) {
        String messageType = msg.optString("type", "");
        if ("heartbeat_ack".equals(messageType)) {
            lastHeartbeatAckMs = System.currentTimeMillis();
            return;
        }
        if ("event_ack".equals(messageType)) {
            removeReliableEvent(msg.optString("event_id", ""));
            return;
        }
        if (!"command".equals(messageType)) return;
        String requestId = msg.optString("request_id", "");
        String action = msg.optString("action", "");
        JSONObject payload = msg.optJSONObject("payload");
        if (payload == null) payload = new JSONObject();

        boolean ok = false;
        String error = "unsupported_action";
        try {
            if (PhoneControlManager.supports(action)) {
                PhoneControlManager.Result result = PhoneControlManager.execute(this, action, payload);
                sendActionResult(requestId, result.ok, result.error, result.data);
                return;
            }
            switch (action) {
                case "flash":
                    boolean enabled = payload.optBoolean("enabled", false);
                    setTorch(enabled);
                    ok = true;
                    error = "";
                    break;
                case "send_sms":
                    sendSms(payload.optString("number", ""), payload.optString("message", ""));
                    ok = true;
                    error = "";
                    break;
                case "accept_call":
                    acceptCall();
                    ok = true;
                    error = "";
                    break;
                case "reject_call":
                    error = "reject_requires_default_dialer_privileges";
                    break;
                case "camera_snapshot":
                    if (!CameraRemoteService.isRunning()) {
                        error = "camera_remote_mode_not_running";
                    } else {
                        CameraRemoteService.captureOnce();
                        ok = true;
                        error = "";
                    }
                    break;
                case "notification_relay_test":
                    postNotificationRelaySelfTest();
                    ok = true;
                    error = "";
                    break;
                case "ping":
                    ok = true;
                    error = "";
                    break;
            }
        } catch (SecurityException e) {
            error = "permission_denied";
        } catch (Exception e) {
            error = "action_failed:" + e.getClass().getSimpleName();
        }
        sendActionResult(requestId, ok, error);
    }

    private void postNotificationRelaySelfTest() {
        NotificationManager manager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(new NotificationChannel(TEST_CHANNEL, "Jarvis Relay Test", NotificationManager.IMPORTANCE_DEFAULT));
        }
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, TEST_CHANNEL)
                : new Notification.Builder(this);
        Notification notification = builder
                .setContentTitle("Jarvis notification relay test")
                .setContentText("If this appears in phone notifications on the laptop, the full listener path works.")
                .setSmallIcon(android.R.drawable.stat_notify_chat)
                .setAutoCancel(true)
                .build();
        manager.notify(TEST_NOTIFICATION_ID, notification);
        new Thread(() -> {
            sleep(3500);
            try { manager.cancel(TEST_NOTIFICATION_ID); } catch (Exception ignored) {}
        }, "JarvisRelayTestCleanup").start();
    }

    private void setTorch(boolean enabled) throws Exception {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) throw new SecurityException();
        CameraManager manager = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
        String selected = null;
        for (String id : manager.getCameraIdList()) {
            Integer facing = manager.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING);
            Boolean flash = manager.getCameraCharacteristics(id).get(CameraCharacteristics.FLASH_INFO_AVAILABLE);
            if (Boolean.TRUE.equals(flash) && (facing == null || facing == CameraCharacteristics.LENS_FACING_BACK)) {
                selected = id;
                break;
            }
        }
        if (selected == null) throw new IllegalStateException("No flash camera");
        manager.setTorchMode(selected, enabled);
    }

    private void sendSms(String number, String message) {
        if (checkSelfPermission(Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED) throw new SecurityException();
        if (number == null || number.trim().length() < 7 || message == null || message.isEmpty()) throw new IllegalArgumentException();
        SmsManager.getDefault().sendTextMessage(number.trim(), null, message, null, null);
    }

    @SuppressWarnings("deprecation")
    private void acceptCall() {
        if (Build.VERSION.SDK_INT < 26 || checkSelfPermission(Manifest.permission.ANSWER_PHONE_CALLS) != PackageManager.PERMISSION_GRANTED) throw new SecurityException();
        TelecomManager manager = (TelecomManager) getSystemService(Context.TELECOM_SERVICE);
        manager.acceptRingingCall();
    }

    private void sendActionResult(String requestId, boolean ok, String error) {
        sendActionResult(requestId, ok, error, null);
    }

    private void sendActionResult(String requestId, boolean ok, String error, JSONObject data) {
        try {
            JSONObject result = new JSONObject();
            result.put("type", "action_result");
            result.put("request_id", requestId);
            result.put("ok", ok);
            if (!ok) result.put("error", error);
            if (data != null) result.put("data", data);
            sendJson(result);
        } catch (Exception ignored) {}
    }

    private void sendJson(JSONObject object) throws Exception {
        BufferedWriter local = writer;
        if (local == null) throw new IllegalStateException("not connected");
        synchronized (writerLock) {
            local.write(object.toString());
            local.newLine();
            local.flush();
        }
    }

    private static String hmac(String secret, String message) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        byte[] bytes = mac.doFinal(message.getBytes(StandardCharsets.UTF_8));
        StringBuilder out = new StringBuilder();
        for (byte b : bytes) out.append(String.format("%02x", b));
        return out.toString();
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager manager = getSystemService(NotificationManager.class);
            manager.createNotificationChannel(new NotificationChannel(CHANNEL, "Jarvis Phone Bridge", NotificationManager.IMPORTANCE_LOW));
        }
    }

    private Notification buildNotification(String text) {
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, CHANNEL) : new Notification.Builder(this);
        return builder.setContentTitle("Jarvis Phone Companion")
                .setContentText(text)
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .setOngoing(true)
                .build();
    }

    private void updateNotification(String text) {
        NotificationManager manager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        manager.notify(NOTIFICATION_ID, buildNotification(text));
    }

    private void sleep(long millis) {
        try { Thread.sleep(millis); } catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
    }
}
