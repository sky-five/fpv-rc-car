package app.rccar.camera;

import android.Manifest;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;

/**
 * Optional: Android turns wireless debugging off at every restart and every WiFi drop; this turns it
 * back on after a restart, and whenever the app is open and WiFi returns. Does nothing unless the owner allowed it once from a computer:
 *   adb shell pm grant app.rccar.camera android.permission.WRITE_SECURE_SETTINGS
 * (tools/build_android.py --install --keep-debugging). Undo: the same with "revoke".
 */
public class WirelessDebugging extends JobService {
    private static final String KEY = "adb_wifi_enabled";
    private static final int TRIES = 6;
    private final Handler ui = new Handler(Looper.getMainLooper());

    public static class Boot extends BroadcastReceiver {
        @Override public void onReceive(Context c, Intent i) {
            if (Intent.ACTION_BOOT_COMPLETED.equals(i.getAction())) schedule(c);
        }
    }

    static void schedule(Context c) {
        if (c.checkSelfPermission(Manifest.permission.WRITE_SECURE_SETTINGS) != PackageManager.PERMISSION_GRANTED)
            return;
        c.getSystemService(JobScheduler.class).schedule(
                new JobInfo.Builder(1, new ComponentName(c, WirelessDebugging.class))
                        .setRequiredNetwork(new NetworkRequest.Builder()
                                .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                                .removeCapability(NetworkCapabilities.NET_CAPABILITY_TRUSTED).build())
                        .build());
    }

    @Override public boolean onStartJob(JobParameters p) { turnOn(p, 0); return true; }

    /** WiFi may still be settling after a restart, and Android then switches it off again: recheck. */
    private void turnOn(JobParameters p, int n) {
        try {
            boolean on = Settings.Global.getInt(getContentResolver(), KEY, 0) == 1;
            if (!on) Settings.Global.putInt(getContentResolver(), KEY, 1);
            Log.i("RcCar", "wireless debugging " + (on ? "is on" : "switched on"));
        } catch (SecurityException e) { jobFinished(p, false); return; }
        if (n + 1 < TRIES) ui.postDelayed(() -> turnOn(p, n + 1), 5000);
        else jobFinished(p, false);
    }

    @Override public boolean onStopJob(JobParameters p) { ui.removeCallbacksAndMessages(null); return true; }
}
