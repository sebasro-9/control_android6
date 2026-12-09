package com.sebasro.adbalarranque;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Al encender la TV, lanza el servicio que se asegura de que ADB por red quede abierto. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        Intent servicio = new Intent(context, AdbService.class);
        servicio.putExtra(AdbService.EXTRA_MOTIVO, "al encender");
        context.startService(servicio);
    }
}
