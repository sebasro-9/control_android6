package com.sebasro.adbalarranque;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.provider.Settings;
import android.util.Log;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Hace lo mismo que el usuario a mano en Opciones de desarrollador:
 * desactiva y vuelve a activar "Depuración USB". En esta TV (MStar, Android 6)
 * eso reinicia adbd, que entonces vuelve a escuchar en el puerto 5555
 * (persist.adb.tcp.port ya viene en 5555 de fábrica).
 */
final class AdbToggler {
    static final String TAG = "AdbAlArrancar";
    private static final String PREFS = "estado";
    private static final long PAUSA_MS = 3000;

    private AdbToggler() {}

    static boolean tienePermiso(Context ctx) {
        return ctx.checkSelfPermission("android.permission.WRITE_SECURE_SETTINGS")
                == PackageManager.PERMISSION_GRANTED;
    }

    /** Bloquea unos segundos: llamar siempre desde un hilo secundario. */
    static String reactivar(Context ctx, String motivo) {
        String resultado;
        if (!tienePermiso(ctx)) {
            resultado = "Falta el permiso WRITE_SECURE_SETTINGS (se concede una vez desde la PC).";
        } else {
            try {
                Settings.Global.putInt(ctx.getContentResolver(), Settings.Global.ADB_ENABLED, 0);
                Thread.sleep(PAUSA_MS);
                Settings.Global.putInt(ctx.getContentResolver(), Settings.Global.ADB_ENABLED, 1);
                resultado = "ADB reactivado (" + motivo + ").";
            } catch (Exception e) {
                // Si algo falla a mitad, que la depuración nunca quede apagada.
                try {
                    Settings.Global.putInt(ctx.getContentResolver(), Settings.Global.ADB_ENABLED, 1);
                } catch (Exception ignorada) {
                    Log.e(TAG, "No se pudo dejar ADB activado", ignorada);
                }
                resultado = "Error: " + e;
            }
        }
        Log.i(TAG, resultado);
        guardar(ctx, resultado);
        return resultado;
    }

    static String ultimoResultado(Context ctx) {
        return ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString("ultimo", "Todavía no se ha ejecutado.");
    }

    private static void guardar(Context ctx, String resultado) {
        String hora = new SimpleDateFormat("dd/MM HH:mm:ss", Locale.getDefault()).format(new Date());
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString("ultimo", hora + " — " + resultado).apply();
    }
}
