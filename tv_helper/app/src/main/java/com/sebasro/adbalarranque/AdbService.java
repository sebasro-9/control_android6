package com.sebasro.adbalarranque;

import android.app.Service;
import android.content.Intent;
import android.os.IBinder;
import android.os.SystemClock;

/**
 * Corre la reactivación fuera del BroadcastReceiver: puede tardar varios
 * minutos (esperar WiFi, reintentos) y un receiver sólo dispone de segundos.
 */
public class AdbService extends Service {
    static final String EXTRA_MOTIVO = "motivo";
    private static final long ESPERA_INICIAL_MS = 20000;
    private volatile boolean trabajando = false;

    @Override
    public int onStartCommand(Intent intent, int flags, final int startId) {
        if (trabajando) {
            return START_NOT_STICKY;
        }
        trabajando = true;
        final String motivo = intent != null && intent.getStringExtra(EXTRA_MOTIVO) != null
                ? intent.getStringExtra(EXTRA_MOTIVO) : "al encender";
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    SystemClock.sleep(ESPERA_INICIAL_MS);
                    AdbToggler.asegurarAdb(getApplicationContext(), motivo, false);
                } finally {
                    trabajando = false;
                    stopSelf(startId);
                }
            }
        }, "asegurar-adb").start();
        return START_NOT_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
