package app.rccar.camera;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Base64;

import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * Finds the laptop on the local network and decides whether to trust it.
 *
 * The laptop signs its https certificate with its own private authority (rccar/certs.py). This app
 * only ever talks to a server whose certificate was signed by an authority it knows: the one built
 * into the app, or one the user accepted with the "Use this laptop" button.
 */
final class Laptop {
    static final int PORT = 8443;
    private static final String CA_NAME = "CN=RC FPV local CA";
    private static final int CONNECT_MS = 700, TLS_MS = 2500;

    private final SharedPreferences prefs;
    private final List<X509Certificate> trusted = new ArrayList<>();

    /** Result of a search: a trusted host, or a laptop running the app that we don't know yet. */
    static final class Found {
        final String host;
        final X509Certificate newAuthority;   // null = already trusted
        Found(String host, X509Certificate newAuthority) { this.host = host; this.newAuthority = newAuthority; }
    }

    Laptop(Context c) {
        prefs = c.getSharedPreferences("laptop", Context.MODE_PRIVATE);
        try (InputStream in = c.getResources().openRawResource(R.raw.rc_ca)) {
            trusted.add(parse(in));
        } catch (Exception ignored) { }
        String saved = prefs.getString("authority", null);
        if (saved != null) {
            try { trusted.add(parse(new ByteArrayInputStream(Base64.decode(saved, Base64.DEFAULT)))); }
            catch (Exception ignored) { }
        }
    }

    private static X509Certificate parse(InputStream in) throws CertificateException {
        return (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(in);
    }

    synchronized void trust(X509Certificate authority) {
        try {
            prefs.edit().putString("authority",
                    Base64.encodeToString(authority.getEncoded(), Base64.DEFAULT)).apply();
            trusted.add(authority);
        } catch (CertificateException ignored) { }
    }

    void remember(String host) { prefs.edit().putString("host", host).apply(); }

    synchronized boolean trusts(X509Certificate cert, String host) {
        if (cert == null) return false;
        for (X509Certificate ca : trusted) if (signedBy(cert, ca, host)) return true;
        return false;
    }

    private static boolean signedBy(X509Certificate cert, X509Certificate ca, String host) {
        try {
            cert.checkValidity();
            cert.verify(ca.getPublicKey());
            Collection<List<?>> names = cert.getSubjectAlternativeNames();
            if (names != null) for (List<?> n : names) if (host.equals(n.get(1))) return true;
        } catch (Exception ignored) { }
        return false;
    }

    /** Is the laptop's app answering on this address? null = no. */
    private Found check(String host) {
        try (Socket raw = new Socket()) {
            raw.connect(new InetSocketAddress(host, PORT), CONNECT_MS);
            raw.setSoTimeout(TLS_MS);
            // Accept anything here just to read the certificate; signedBy() makes the decision,
            // and nothing is sent over this connection.
            SSLContext ctx = SSLContext.getInstance("TLS");
            ctx.init(null, new TrustManager[]{ new X509TrustManager() {
                public void checkClientTrusted(X509Certificate[] c, String a) throws CertificateException {
                    throw new CertificateException();
                }
                public void checkServerTrusted(X509Certificate[] c, String a) { }
                public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            } }, null);
            try (SSLSocket s = (SSLSocket) ctx.getSocketFactory().createSocket(raw, host, PORT, true)) {
                s.startHandshake();
                X509Certificate[] chain = (X509Certificate[]) s.getSession().getPeerCertificates();
                if (trusts(chain[0], host)) return new Found(host, null);
                if (chain.length > 1 && chain[1].getSubjectX500Principal().getName().contains(CA_NAME)
                        && signedBy(chain[0], chain[1], host)) return new Found(host, chain[1]);
            }
        } catch (Exception ignored) { }
        return null;
    }

    /** Last known address first, then everyone on this network. Takes a few seconds at most. */
    Found find() {
        String last = prefs.getString("host", null);
        Found stranger = null;
        if (last != null) {
            Found f = check(last);
            if (f != null && f.newAuthority == null) return f;
            stranger = f;
        }
        List<Found> hits = Collections.synchronizedList(new ArrayList<>());
        ExecutorService pool = Executors.newFixedThreadPool(64);
        for (String ip : neighbours()) pool.execute(() -> {
            for (Found f : hits.toArray(new Found[0])) if (f.newAuthority == null) return;   // done already
            Found f = check(ip);
            if (f != null) hits.add(f);
        });
        pool.shutdown();
        try { pool.awaitTermination(15, TimeUnit.SECONDS); } catch (InterruptedException e) { return null; }
        finally { pool.shutdownNow(); }
        for (Found f : hits.toArray(new Found[0])) {
            if (f.newAuthority == null) return f;
            if (stranger == null) stranger = f;
        }
        return stranger;
    }

    /** Every address in the /24 around each of the phone's own local addresses (WiFi or hotspot). */
    private static Set<String> neighbours() {
        Set<String> all = new LinkedHashSet<>();
        try {
            for (NetworkInterface nif : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!nif.isUp() || nif.isLoopback() || nif.isPointToPoint()
                        || nif.getName().matches("(rmnet|ccmni|tun|dummy|v4-).*")) continue;
                for (InterfaceAddress a : nif.getInterfaceAddresses()) {
                    InetAddress ip = a.getAddress();
                    if (!(ip instanceof Inet4Address) || !ip.isSiteLocalAddress()) continue;
                    String own = ip.getHostAddress(), base = own.substring(0, own.lastIndexOf('.') + 1);
                    for (int i = 1; i < 255; i++) if (!own.equals(base + i)) all.add(base + i);
                }
            }
        } catch (Exception ignored) { }
        return all;
    }
}
