package app.rccar.camera;

import android.Manifest;
import android.app.ActivityManager;
import android.content.ContentResolver;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.net.wifi.WifiManager;
import android.provider.Settings;
import android.util.Log;

/**
 * While the camera is on: stop the phone's background work that drains the battery, heats the phone
 * and makes the video stutter. Everything is put back when the app closes (or, after a crash, the
 * next time it opens and closes). Picture quality is never touched.
 *
 * The settings need the same one-time permission as WirelessDebugging; without it only the parts
 * any app may do are used.
 */
final class Saver {
    /** Global settings switched off meanwhile: searching for WiFi and Bluetooth in the background, animations. */
    private static final String[] OFF = {"wifi_scan_always_enabled", "ble_scan_always_enabled",
            "window_animation_scale", "transition_animation_scale", "animator_duration_scale"};
    private static final String NONE = "(none)";

    private final Context c;
    private final SharedPreferences before;
    private WifiManager.WifiLock lock;

    Saver(Context c) {
        this.c = c;
        before = c.getSharedPreferences("saver", Context.MODE_PRIVATE);
    }

    void on() {
        if (lock == null) {        // no WiFi searches or naps while streaming: smoother video
            lock = c.getApplicationContext().getSystemService(WifiManager.class)
                    .createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "rccar");
            lock.setReferenceCounted(false);
        }
        lock.acquire();
        if (allowed()) {
            ContentResolver r = c.getContentResolver();
            SharedPreferences.Editor e = before.edit();
            for (String key : OFF) {
                String now = Settings.Global.getString(r, key);
                if (!before.contains(key)) e.putString(key, now == null ? NONE : now);
            }
            e.commit();            // remember first, change after
            for (String key : OFF) Settings.Global.putString(r, key, "0");
        }
        new Thread(this::quietOthers).start();
    }

    void off() {
        if (lock != null && lock.isHeld()) lock.release();
        if (!allowed()) return;
        ContentResolver r = c.getContentResolver();
        for (String key : OFF) {
            String was = before.getString(key, null);
            if (was != null) Settings.Global.putString(r, key, NONE.equals(was) ? null : was);
        }
        before.edit().clear().commit();
    }

    private boolean allowed() {
        return c.checkSelfPermission(Manifest.permission.WRITE_SECURE_SETTINGS) == PackageManager.PERMISSION_GRANTED;
    }

    /** Ask Android to end other apps' idle background work, like "close all" does. They start again when used. */
    private void quietOthers() {
        try {
            ActivityManager am = c.getSystemService(ActivityManager.class);
            for (ApplicationInfo a : c.getPackageManager().getInstalledApplications(0))
                if ((a.flags & ApplicationInfo.FLAG_PERSISTENT) == 0 && !a.packageName.equals(c.getPackageName()))
                    am.killBackgroundProcesses(a.packageName);
        } catch (RuntimeException e) { Log.i("RcCar", "background apps: " + e); }
    }
}
