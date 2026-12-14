package com.harpreet.strategyc;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import androidx.swiperefreshlayout.widget.SwipeRefreshLayout;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity {
    private WebView web;
    private SwipeRefreshLayout swipe;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.parseColor("#4fb3e8"));

        swipe = new SwipeRefreshLayout(this);
        web = new WebView(this);
        swipe.addView(web);
        setContentView(swipe);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (u.toString().startsWith(BuildConfig.APP_URL)) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (Exception ignored) { }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                swipe.setRefreshing(false);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) {
                    swipe.setRefreshing(false);
                    view.loadDataWithBaseURL(null,
                        "<html><body style='font-family:sans-serif;padding:32px;text-align:center;color:#10223a'>"
                        + "<h2>ਇੰਟਰਨੈੱਟ ਨਹੀਂ ਮਿਲਿਆ</h2><p>ਇੰਟਰਨੈੱਟ ਚਾਲੂ ਕਰਕੇ ਸਕ੍ਰੀਨ ਹੇਠਾਂ ਖਿੱਚੋ।</p></body></html>",
                        "text/html", "utf-8", null);
                }
            }
        });

        swipe.setColorSchemeColors(Color.parseColor("#ff7a1a"));
        swipe.setOnChildScrollUpCallback((parent, child) -> web.getScrollY() > 0);
        swipe.setOnRefreshListener(() -> web.loadUrl(BuildConfig.APP_URL));

        web.addJavascriptInterface(new LiveBridge(), "SCNative");
        web.addJavascriptInterface(new TranslateBridge(), "SCTranslate");
        web.loadUrl(BuildConfig.APP_URL);

        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
        AlertWorker.schedule(this);
    }

    /** Live quotes for the page: fetches only Yahoo Finance chart data for a plain ticker symbol. */
    private final ExecutorService pool = Executors.newFixedThreadPool(4);

    private class LiveBridge {
        @JavascriptInterface
        public void quote(String ticker) {
            if (ticker == null || !ticker.matches("[A-Z][A-Z.\\-]{0,9}")) return;
            final String tk = ticker;
            pool.execute(() -> {
                try {
                    HttpURLConnection c = (HttpURLConnection) new URL(
                            "https://query1.finance.yahoo.com/v8/finance/chart/" + tk + "?range=1d&interval=1d").openConnection();
                    c.setConnectTimeout(10000);
                    c.setReadTimeout(15000);
                    c.setRequestProperty("User-Agent", "Mozilla/5.0");
                    StringBuilder sb = new StringBuilder();
                    try (BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = r.readLine()) != null) sb.append(line);
                    } finally {
                        c.disconnect();
                    }
                    JSONObject meta = new JSONObject(sb.toString()).getJSONObject("chart")
                            .getJSONArray("result").getJSONObject(0).getJSONObject("meta");
                    double price = meta.getDouble("regularMarketPrice");
                    double prev = meta.optDouble("chartPreviousClose", meta.optDouble("previousClose", 0));
                    final String js = "window.scLive&&window.scLive(" + JSONObject.quote(tk) + "," + price + "," + prev + ")";
                    runOnUiThread(() -> web.evaluateJavascript(js, null));
                } catch (Exception ignored) { }
            });
        }
    }

    /** Punjabi translation of news headlines, done from the phone (Google's free endpoint blocks cloud servers). */
    private class TranslateBridge {
        @JavascriptInterface
        public void translate(String id, String text) {
            if (id == null || !id.matches("[a-z0-9_]{1,40}") || text == null || text.length() > 3000) return;
            final String rid = id, src = text;
            pool.execute(() -> {
                try {
                    String u = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=pa&dt=t&q="
                            + java.net.URLEncoder.encode(src, "UTF-8");
                    HttpURLConnection c = (HttpURLConnection) new URL(u).openConnection();
                    c.setConnectTimeout(10000);
                    c.setReadTimeout(15000);
                    c.setRequestProperty("User-Agent", "Mozilla/5.0");
                    StringBuilder sb = new StringBuilder();
                    try (BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = r.readLine()) != null) sb.append(line);
                    } finally {
                        c.disconnect();
                    }
                    org.json.JSONArray segs = new org.json.JSONArray(sb.toString()).getJSONArray(0);
                    StringBuilder out = new StringBuilder();
                    for (int i = 0; i < segs.length(); i++) out.append(segs.getJSONArray(i).optString(0, ""));
                    final String js = "window.scTr&&window.scTr(" + JSONObject.quote(rid) + "," + JSONObject.quote(out.toString()) + ")";
                    runOnUiThread(() -> web.evaluateJavascript(js, null));
                } catch (Exception ignored) { }
            });
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        web.loadUrl(BuildConfig.APP_URL);
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }
}
