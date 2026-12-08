package com.sebasro.adbalarranque;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Al encender la TV, espera a que el sistema se asiente y reactiva ADB. */
public class BootReceiver extends BroadcastReceiver {
    private static final long ESPERA_INICIAL_MS = 15000;

    @Override
    public void onReceive(Context context, Intent intent) {
        final Context app = context.getApplicationContext();
        final PendingResult pendiente = goAsync();
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    Thread.sleep(ESPERA_INICIAL_MS);
                    AdbToggler.reactivar(app, "al encender");
                } catch (InterruptedException ignorada) {
                    // nada
                } finally {
                    pendiente.finish();
                }
            }
        }, "reactivar-adb").start();
    }
}
