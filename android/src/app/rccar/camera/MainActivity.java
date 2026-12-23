package app.rccar.camera;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.graphics.Color;
import android.graphics.drawable.Icon;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.os.BatteryManager;
import android.content.IntentFilter;
import android.util.SizeF;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.RenderProcessGoneDetail;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The phone in the car: finds the laptop, opens its camera page full screen and keeps it connected.
 * The camera and video code is the laptop's own page (rccar/web/phone.html), so it never goes stale.
 */
public class MainActivity extends Activity {
    private static final long CHECK_MS = 2000, RETRY_MS = 2000;
    private static final long DIM_MS = 30000;          // streaming untouched this long -> dark screen
    private static final int LOST_CHECKS = 4;          // ~8 s without the laptop -> search again

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Laptop laptop;
    private Saver saver;
    private Network wifi;                              // the WiFi this process is tied to
    private FrameLayout root;
    private WebView web;
    private View panel;
    private TextView title, text;
    private Button button;
    private String host;                               // the laptop we're showing, or null
    private boolean searching, visible, pageFailed;
    private int lost, checks;
    private long touchedAt;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        laptop = new Laptop(this);
        saver = new Saver(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(7, 9, 10));
        panel = makePanel();
        root.addView(panel);
        setContentView(root);
        preferWifi();
        offerIcon();
    }

    @Override protected void onStart() { super.onStart(); saver.on(); }
    @Override protected void onStop() { saver.off(); super.onStop(); }

    @Override protected void onResume() {
        super.onResume();
        visible = true;
        wake();
        hideBars();
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) begin();
        else if (!askedOnce) { askedOnce = true; requestPermissions(new String[]{Manifest.permission.CAMERA}, 1); }
        else needCamera();
    }
    private boolean askedOnce;

    @Override protected void onPause() {
        visible = false;
        ui.removeCallbacksAndMessages(null);
        super.onPause();
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        dropPage();
        super.onDestroy();
    }

    @Override public void onWindowFocusChanged(boolean focus) { if (focus) hideBars(); }

    private void needCamera() {
        show("Camera is off", "This app is the car's camera, so it needs camera permission.",
                "Open settings", () -> startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.fromParts("package", getPackageName(), null))));
    }

    private void begin() {
        ui.removeCallbacksAndMessages(null);
        if (host == null) search();
        ui.postDelayed(this::watch, CHECK_MS);
    }

    // --- finding the laptop -----------------------------------------------------------

    private void search() {
        if (searching) return;
        searching = true;
        if (host == null) waiting();
        worker.execute(() -> {
            Laptop.Found f = laptop.find();
            runOnUiThread(() -> { searching = false; if (visible) found(f); });
        });
    }

    private boolean wifiOn() { return getSystemService(android.net.wifi.WifiManager.class).isWifiEnabled(); }

    private void waiting() {
        if (wifiOn())
            show("Looking for your laptop…",
                    "Open RC Car on the laptop. This phone can be on your home WiFi or on the laptop's hotspot.", null, null);
        else show("WiFi is off", "The camera needs WiFi to reach your laptop.", "Turn on WiFi",
                () -> startActivity(new Intent(android.provider.Settings.Panel.ACTION_WIFI)));
    }

    private void found(Laptop.Found f) {
        if (f == null) {
            ui.postDelayed(this::search, RETRY_MS);
        } else if (f.newAuthority != null) {
            show("New laptop found", "RC Car is running at " + f.host + ". Is that your laptop?",
                    "Use this laptop", () -> { laptop.trust(f.newAuthority); open(f.host); });
        } else if (!f.host.equals(host) || pageFailed) {
            open(f.host);
        }
    }

    /** The page reconnects by itself; only step in when the laptop's address changed. */
    private void watch() {
        ui.postDelayed(this::watch, CHECK_MS);
        if (web == null || host == null) return;
        web.evaluateJavascript("typeof ws!=='undefined'&&!!ws&&ws.readyState===1?(videoStuck()?2:1):0", r -> {
            if ("2".equals(r)) restart("video keeps failing");
            else if ("1".equals(r)) {
                lost = 0;
                laptop.remember(host);
                if (checks++ % 8 == 0) tellBattery();
                if (android.os.SystemClock.uptimeMillis() - touchedAt > DIM_MS) dark(true);
            }
            else if (++lost >= LOST_CHECKS) { lost = 0; if (!wifiOn()) waiting(); search(); }
        });
    }

    /** Keep using WiFi even when it has no internet (a laptop hotspot, a field router). */
    private void preferWifi() {
        ConnectivityManager cm = getSystemService(ConnectivityManager.class);
        cm.registerNetworkCallback(new NetworkRequest.Builder()
                .addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build(),
                new ConnectivityManager.NetworkCallback() {
                    @Override public void onAvailable(Network n) {
                        cm.bindProcessToNetwork(n);
                        // Chromium's video code keeps using the WiFi it started with. A new start is
                        // the only cure, and it takes about two seconds.
                        if (wifi != null && !wifi.equals(n)) { runOnUiThread(() -> restart("new WiFi")); return; }
                        wifi = n;
                        WirelessDebugging.schedule(MainActivity.this);    // a WiFi drop switches it off
                    }
                    @Override public void onLost(Network n) {
                        if (n.equals(cm.getBoundNetworkForProcess())) cm.bindProcessToNetwork(null);
                    }
                });
    }

    /** Start the whole app again, camera included. Nobody has to touch the phone. */
    private void restart(String why) {
        if (!visible || web == null) return;
        long now = System.currentTimeMillis();
        android.content.SharedPreferences p = getPreferences(MODE_PRIVATE);
        if (now - p.getLong("restarted", 0) < 20000) return;        // never in a tight circle
        p.edit().putLong("restarted", now).commit();
        android.util.Log.i("RcCar", "starting again: " + why);
        startActivity(Intent.makeRestartActivityTask(getComponentName()));
        Runtime.getRuntime().exit(0);
    }

    /** Put the icon on the home screen (Android asks once). */
    private void offerIcon() {
        ShortcutManager sm = getSystemService(ShortcutManager.class);
        android.content.SharedPreferences p = getPreferences(MODE_PRIVATE);
        if (sm == null || !sm.isRequestPinShortcutSupported() || p.getBoolean("iconOffered", false)) return;
        p.edit().putBoolean("iconOffered", true).apply();
        sm.requestPinShortcut(new ShortcutInfo.Builder(this, "camera").setShortLabel("RC Car Camera")
                .setIcon(Icon.createWithResource(this, R.mipmap.icon))
                .setIntent(new Intent(Intent.ACTION_MAIN).setClass(this, MainActivity.class)).build(), null);
    }

    // --- keeping cool: a bright screen heats the phone and drains it while nobody looks -----

    /** Dark = lowest brightness and the page draws nothing. The camera carries on the same. */
    private void dark(boolean on) {
        isDark = on;
        brightness(lamp ? 1f : on ? 0.01f : WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE);
        if (web != null) web.evaluateJavascript("typeof dim==='function'&&dark!==" + on + "&&dim(" + on + ")", null);
    }

    private boolean isDark, lamp;

    /** What the laptop's page may ask for: the screen as a light, for reversing in the dark. The flash points forward. */
    private final class PhoneApi {
        @JavascriptInterface public void light(boolean on) {
            runOnUiThread(() -> { lamp = on && visible; dark(isDark); });
        }
    }

    private void brightness(float b) {
        WindowManager.LayoutParams p = getWindow().getAttributes();
        if (p.screenBrightness == b) return;
        p.screenBrightness = b;
        p.preferredRefreshRate = 60;       // a 120 Hz screen costs power and shows nothing extra here
        getWindow().setAttributes(p);
    }

    private void wake() {
        touchedAt = android.os.SystemClock.uptimeMillis();
        dark(false);
    }

    @Override public boolean dispatchTouchEvent(MotionEvent e) {
        boolean dark = isDark;
        wake();
        return dark || super.dispatchTouchEvent(e);    // the first touch only wakes the screen
    }

    /** Battery and heat go to the laptop, so the driver sees trouble coming. */
    private void tellBattery() {
        Intent b = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (b == null || web == null) return;
        PowerManager heat = getSystemService(PowerManager.class);
        int level = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) * 100 / Math.max(1, b.getIntExtra(BatteryManager.EXTRA_SCALE, 100));
        web.evaluateJavascript("typeof phoneInfo==='function'&&phoneInfo({battery:" + level
                + ",charging:" + (b.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0)
                + ",temp:" + b.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) / 10.0
                + ",heat:" + (heat == null ? 0 : heat.getCurrentThermalStatus())
                + ",hours:" + hoursLeft() + "})", null);
    }

    /** How long the battery lasts at the average drain since the app opened; 0 = not known yet. */
    private double hoursLeft() {
        BatteryManager b = getSystemService(BatteryManager.class);
        double now = Math.abs(b.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW));
        double mA = now > 20000 ? now / 1000 : now;                  // some phones report uA, Samsung mA
        if (mA > 20) drain = drain == 0 ? mA : drain * 0.9 + mA * 0.1;
        double left = b.getLongProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER) / 1000.0;   // mAh
        return drain == 0 || left <= 0 ? 0 : Math.round(left / drain * 10) / 10.0;
    }
    private double drain;

    /** "0:Normal,2:Wide": what each back camera is, from its real field of view. */
    private String lensNames() {
        StringBuilder out = new StringBuilder();
        try {
            CameraManager cm = getSystemService(CameraManager.class);
            for (String id : cm.getCameraIdList()) {
                CameraCharacteristics c = cm.getCameraCharacteristics(id);
                Integer facing = c.get(CameraCharacteristics.LENS_FACING);
                float[] f = c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS);
                SizeF size = c.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE);
                if (facing == null || facing != CameraCharacteristics.LENS_FACING_BACK
                        || f == null || f.length == 0 || size == null) continue;
                double view = Math.toDegrees(2 * Math.atan(size.getWidth() / (2 * f[0])));
                if (out.length() > 0) out.append(',');
                out.append(id).append(':').append(view > 85 ? "Wide" : view < 45 ? "Zoom" : "Normal");
            }
        } catch (Exception ignored) { }
        return out.toString();
    }

    // --- the camera page --------------------------------------------------------------

    private void dropPage() {
        lamp = false;
        if (web == null) return;
        root.removeView(web);
        web.destroy();
        web = null;
    }

    private void open(String newHost) {
        dropPage();
        host = newHost;
        pageFailed = false;
        lost = 0;
        web = new WebView(this);
        web.setBackgroundColor(Color.BLACK);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);
        web.addJavascriptInterface(new PhoneApi(), "rcPhone");     // only the laptop's own page ever loads here
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(PermissionRequest r) {
                boolean ours = isOurs(r.getOrigin());
                for (String what : r.getResources())
                    if (ours && PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(what)) {
                        r.grant(new String[]{what});
                        return;
                    }
                r.deny();
            }
        });
        root.addView(web, 0);
        web.loadUrl("https://" + host + ":" + Laptop.PORT + "/phone?app=1&lenses=" + Uri.encode(lensNames()));
    }

    private boolean isOurs(Uri u) {
        return "https".equals(u.getScheme()) && host != null && host.equals(u.getHost())
                && u.getPort() == Laptop.PORT;
    }

    private void failed() {
        pageFailed = true;
        waiting();
        ui.postDelayed(this::search, RETRY_MS);
    }

    private final class Client extends WebViewClient {
        @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            return !isOurs(r.getUrl());                 // nothing but the laptop's page
        }
        @Override public void onReceivedSslError(WebView v, SslErrorHandler h, SslError e) {
            if (isOurs(Uri.parse(e.getUrl())) && laptop.trusts(e.getCertificate().getX509Certificate(), host))
                h.proceed();
            else { h.cancel(); if (v == web) failed(); }
        }
        @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (r.isForMainFrame() && v == web) failed();
        }
        @Override public void onPageFinished(WebView v, String url) {
            if (v == web && !pageFailed) panel.setVisibility(View.GONE);
        }
        @Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
            if (v == web) { dropPage(); host = null; if (visible) search(); }
            return true;
        }
    }

    // --- the message screen -----------------------------------------------------------

    private void show(String t, String msg, String action, Runnable run) {
        title.setText(t);
        text.setText(msg);
        button.setVisibility(action == null ? View.GONE : View.VISIBLE);
        button.setText(action);
        button.setOnClickListener(v -> run.run());
        panel.setVisibility(View.VISIBLE);
    }

    private View makePanel() {
        LinearLayout p = new LinearLayout(this);
        p.setOrientation(LinearLayout.VERTICAL);
        p.setGravity(Gravity.CENTER);
        p.setBackgroundColor(Color.rgb(7, 9, 10));
        int pad = (int) (32 * getResources().getDisplayMetrics().density);
        p.setPadding(pad, pad, pad, pad);
        title = new TextView(this);
        title.setTextSize(24);
        title.setTextColor(Color.WHITE);
        title.setGravity(Gravity.CENTER);
        text = new TextView(this);
        text.setTextSize(17);
        text.setTextColor(Color.rgb(170, 185, 195));
        text.setGravity(Gravity.CENTER);
        text.setPadding(0, pad / 2, 0, pad);
        button = new Button(this);
        p.addView(title);
        p.addView(text);
        p.addView(button, new LinearLayout.LayoutParams(-2, -2));
        return p;
    }

    private void hideBars() {
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c == null) return;
            c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            c.hide(WindowInsets.Type.systemBars());
        } else {
            root.setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
        }
    }
}
