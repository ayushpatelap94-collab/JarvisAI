package com.ayush.jarvisphone;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.media.Image;
import android.media.ImageReader;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.util.Base64;

import java.nio.ByteBuffer;
import java.io.ByteArrayOutputStream;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

public class CameraRemoteService extends Service {
    private static final String CHANNEL = "jarvis_camera";
    private static final int NOTIFICATION_ID = 1702;
    private static volatile CameraRemoteService instance;

    private HandlerThread thread;
    private Handler handler;
    private CameraDevice camera;
    private CameraCaptureSession session;
    private ImageReader reader;
    private String cameraId;

    public static boolean isRunning() { return instance != null; }

    public static void captureOnce() {
        CameraRemoteService service = instance;
        if (service != null) service.capture();
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        createChannel();
        startForeground(NOTIFICATION_ID, buildNotification("Camera Remote Mode active"));
        thread = new HandlerThread("JarvisCameraRemote");
        thread.start();
        handler = new Handler(thread.getLooper());
        openCamera();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        instance = null;
        try { if (session != null) session.close(); } catch (Exception ignored) {}
        try { if (camera != null) camera.close(); } catch (Exception ignored) {}
        try { if (reader != null) reader.close(); } catch (Exception ignored) {}
        if (thread != null) thread.quitSafely();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }

    private void openCamera() {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            stopSelf();
            return;
        }
        try {
            CameraManager manager = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
            for (String id : manager.getCameraIdList()) {
                Integer facing = manager.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING);
                if (facing != null && facing == CameraCharacteristics.LENS_FACING_BACK) {
                    cameraId = id;
                    break;
                }
            }
            if (cameraId == null && manager.getCameraIdList().length > 0) cameraId = manager.getCameraIdList()[0];
            if (cameraId == null) { stopSelf(); return; }

            reader = ImageReader.newInstance(1280, 720, ImageFormat.JPEG, 2);
            reader.setOnImageAvailableListener(this::onImageAvailable, handler);
            manager.openCamera(cameraId, new CameraDevice.StateCallback() {
                @Override public void onOpened(CameraDevice device) {
                    camera = device;
                    try {
                        device.createCaptureSession(Collections.singletonList(reader.getSurface()), new CameraCaptureSession.StateCallback() {
                            @Override public void onConfigured(CameraCaptureSession captureSession) {
                                session = captureSession;
                                emitModeState(true, "ready");
                                scheduleNextCapture();
                            }
                            @Override public void onConfigureFailed(CameraCaptureSession captureSession) {
                                emitModeState(false, "capture_session_failed");
                            }
                        }, handler);
                    } catch (Exception e) {
                        emitModeState(false, "capture_session_error");
                    }
                }
                @Override public void onDisconnected(CameraDevice device) { device.close(); camera = null; }
                @Override public void onError(CameraDevice device, int error) { device.close(); camera = null; emitModeState(false, "camera_error_" + error); }
            }, handler);
        } catch (Exception e) {
            emitModeState(false, "camera_open_failed");
            stopSelf();
        }
    }

    private void scheduleNextCapture() {
        if (handler == null) return;
        handler.postDelayed(() -> {
            if (instance == this && session != null && camera != null) {
                capture();
                scheduleNextCapture();
            }
        }, 1500);
    }

    private void capture() {
        if (camera == null || session == null || reader == null) {
            emitModeState(false, "camera_not_ready");
            return;
        }
        handler.post(() -> {
            try {
                CaptureRequest.Builder request = camera.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                request.addTarget(reader.getSurface());
                request.set(CaptureRequest.JPEG_QUALITY, (byte) 75);
                session.capture(request.build(), null, handler);
            } catch (Exception e) {
                emitModeState(false, "capture_failed");
            }
        });
    }

    private void onImageAvailable(ImageReader imageReader) {
        Image image = null;
        try {
            image = imageReader.acquireLatestImage();
            if (image == null) return;
            ByteBuffer buffer = image.getPlanes()[0].getBuffer();
            byte[] bytes = new byte[buffer.remaining()];
            buffer.get(bytes);
            Bitmap bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
            if (bitmap != null) {
                int targetWidth = Math.min(960, bitmap.getWidth());
                int targetHeight = Math.max(1, Math.round(bitmap.getHeight() * (targetWidth / (float) bitmap.getWidth())));
                Bitmap scaled = targetWidth == bitmap.getWidth() ? bitmap : Bitmap.createScaledBitmap(bitmap, targetWidth, targetHeight, true);
                ByteArrayOutputStream output = new ByteArrayOutputStream();
                scaled.compress(Bitmap.CompressFormat.PNG, 100, output);
                PhoneBridgeService.emitFrame("camera_frame", Base64.encodeToString(output.toByteArray(), Base64.NO_WRAP));
                if (scaled != bitmap) scaled.recycle();
                bitmap.recycle();
            }
        } catch (Exception ignored) {
        } finally {
            if (image != null) image.close();
        }
    }

    private void emitModeState(boolean ready, String state) {
        Map<String, Object> values = new HashMap<>();
        values.put("ready", ready);
        values.put("state", state);
        PhoneBridgeService.emitEvent("camera_mode", values);
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager manager = getSystemService(NotificationManager.class);
            manager.createNotificationChannel(new NotificationChannel(CHANNEL, "Jarvis Camera Remote Mode", NotificationManager.IMPORTANCE_LOW));
        }
    }

    private Notification buildNotification(String text) {
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, CHANNEL) : new Notification.Builder(this);
        return builder.setContentTitle("Jarvis Camera Remote Mode")
                .setContentText(text)
                .setSmallIcon(android.R.drawable.ic_menu_camera)
                .setOngoing(true)
                .build();
    }
}
