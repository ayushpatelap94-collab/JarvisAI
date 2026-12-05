package com.ayush.jarvisphone;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.os.Build;

import org.json.JSONObject;

import java.io.FileInputStream;
import java.security.MessageDigest;

/** Reproducible build/device identity included in every real-device audit. */
public final class BuildIdentity {
    private static JSONObject cached;

    private BuildIdentity() {}

    public static synchronized JSONObject collect(Context context) {
        if (cached != null) return cloneJson(cached);
        JSONObject out = new JSONObject();
        try {
            PackageManager pm = context.getPackageManager();
            PackageInfo info = pm.getPackageInfo(context.getPackageName(), PackageManager.GET_SIGNING_CERTIFICATES);
            out.put("app_version", info.versionName == null ? "unknown" : info.versionName);
            out.put("version_code", info.getLongVersionCode());
            out.put("build_id", BuildConfig.JARVIS_BUILD_ID);
            out.put("package", context.getPackageName());
            out.put("manufacturer", Build.MANUFACTURER);
            out.put("model", Build.MODEL);
            out.put("device", Build.DEVICE);
            out.put("android_release", Build.VERSION.RELEASE);
            out.put("android_sdk", Build.VERSION.SDK_INT);
            out.put("installed_at_ms", info.firstInstallTime);
            out.put("updated_at_ms", info.lastUpdateTime);
            out.put("apk_sha256", sha256File(context.getApplicationInfo().sourceDir));
            if (info.signingInfo != null && info.signingInfo.getApkContentsSigners().length > 0) {
                out.put("signing_cert_sha256", sha256(info.signingInfo.getApkContentsSigners()[0].toByteArray()));
            }
        } catch (Exception e) {
            try { out.put("identity_error", e.getClass().getSimpleName()); } catch (Exception ignored) {}
        }
        cached = out;
        return cloneJson(out);
    }

    private static String sha256File(String path) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (FileInputStream in = new FileInputStream(path)) {
            byte[] buffer = new byte[64 * 1024];
            int read;
            while ((read = in.read(buffer)) > 0) digest.update(buffer, 0, read);
        }
        return hex(digest.digest());
    }

    private static String sha256(byte[] data) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        return hex(digest.digest(data));
    }

    private static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) out.append(String.format("%02x", b & 0xff));
        return out.toString();
    }

    private static JSONObject cloneJson(JSONObject source) {
        try { return new JSONObject(source.toString()); }
        catch (Exception ignored) { return new JSONObject(); }
    }
}
