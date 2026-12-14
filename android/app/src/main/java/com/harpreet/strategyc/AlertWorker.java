package com.harpreet.strategyc;

import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import androidx.annotation.NonNull;
import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;
import androidx.work.Constraints;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.ExistingWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.OneTimeWorkRequest;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.TimeUnit;

/** Checks the published scan every few hours and posts a notification when a new day's scan appears. */
public class AlertWorker extends Worker {
    private static final String CHANNEL = "signals";

    public AlertWorker(@NonNull Context ctx, @NonNull WorkerParameters params) {
        super(ctx, params);
    }

    public static void schedule(Context ctx) {
        Constraints net = new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build();
        PeriodicWorkRequest periodic = new PeriodicWorkRequest.Builder(AlertWorker.class, 3, TimeUnit.HOURS)
                .setConstraints(net).build();
        WorkManager wm = WorkManager.getInstance(ctx);
        wm.enqueueUniquePeriodicWork("scan-check", ExistingPeriodicWorkPolicy.KEEP, periodic);
        wm.enqueueUniqueWork("scan-now", ExistingWorkPolicy.REPLACE,
                new OneTimeWorkRequest.Builder(AlertWorker.class).setConstraints(net).build());
    }

    @NonNull
    @Override
    public Result doWork() {
        try {
            Context ctx = getApplicationContext();
            JSONObject d = new JSONObject(get(BuildConfig.APP_URL + "scan.json?t=" + System.currentTimeMillis()));
            String date = d.getString("date");
            SharedPreferences sp = ctx.getSharedPreferences("sc", Context.MODE_PRIVATE);
            if (date.equals(sp.getString("last", ""))) return Result.success();

            List<String> fresh = new ArrayList<>();
            JSONArray rows = d.getJSONArray("rows");
            for (int i = 0; i < rows.length(); i++) {
                JSONObject r = rows.getJSONObject(i);
                if (r.optBoolean("f")) fresh.add(r.getString("t"));
            }
            List<String> hot = new ArrayList<>();
            JSONArray al = d.optJSONArray("alerts");
            if (al != null) for (int i = 0; i < al.length(); i++) {
                JSONObject a = al.getJSONObject(i);
                if (a.optDouble("need", -9) > -1) hot.add(a.getString("t"));
            }

            String title = fresh.isEmpty() ? "ਅੱਜ ਕੋਈ ਨਵਾਂ ਸਿਗਨਲ ਨਹੀਂ" : fresh.size() + " ਨਵੇਂ ਸਿਗਨਲ";
            if (!hot.isEmpty()) title += " · " + hot.size() + " ਹਾਈ ਅਲਰਟ";
            StringBuilder body = new StringBuilder();
            if (!fresh.isEmpty()) body.append("ਨਵੇਂ: ").append(join(fresh, 8));
            if (!hot.isEmpty()) {
                if (body.length() > 0) body.append("\n");
                body.append("ਹਾਈ ਅਲਰਟ: ").append(join(hot, 8));
            }
            if (body.length() == 0) body.append("ਸਕੈਨ ").append(date).append(" ਪੂਰਾ ਹੋਇਆ।");

            notify(ctx, title, body.toString());
            sp.edit().putString("last", date).apply();
            return Result.success();
        } catch (Exception e) {
            return Result.retry();
        }
    }

    private static String join(List<String> l, int max) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < l.size() && i < max; i++) {
            if (i > 0) b.append(", ");
            b.append(l.get(i));
        }
        if (l.size() > max) b.append(" +").append(l.size() - max);
        return b.toString();
    }

    private static void notify(Context ctx, String title, String body) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "ਸਿਗਨਲ ਤੇ ਅਲਰਟ",
                NotificationManager.IMPORTANCE_HIGH));
        if (!NotificationManagerCompat.from(ctx).areNotificationsEnabled()) return;
        Intent open = new Intent(ctx, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(ctx, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        NotificationCompat.Builder n = new NotificationCompat.Builder(ctx, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setColor(0xFF4FB3E8)
                .setContentTitle("ਸਟ੍ਰੈਟਜੀ C: " + title)
                .setContentText(body)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(body))
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(pi)
                .setAutoCancel(true);
        try {
            NotificationManagerCompat.from(ctx).notify(1, n.build());
        } catch (SecurityException ignored) { }
    }

    private static String get(String u) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(u).openConnection();
        c.setConnectTimeout(20000);
        c.setReadTimeout(30000);
        c.setUseCaches(false);
        try (InputStream in = c.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return out.toString(StandardCharsets.UTF_8.name());
        } finally {
            c.disconnect();
        }
    }
}
