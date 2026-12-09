package com.sebasro.adbalarranque;

import android.content.Context;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.NetworkInfo;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Log;

import java.net.InetSocketAddress;
import java.net.Socket;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Hace lo mismo que el usuario a mano en Opciones de desarrollador:
 * desactiva y vuelve a activar "Depuración USB". En esta TV (MStar, Android 6)
 * eso reinicia adbd, que vuelve a escuchar en el puerto 5555
 * (persist.adb.tcp.port ya viene en 5555 de fábrica).
 *
 * Probado en la TV: un solo intento 40 s después de arrancar, antes de que
 * hubiera WiFi, NO abrió el puerto; el mismo cambio hecho minutos después sí.
 * Por eso ahora se espera a tener red y se comprueba el puerto, reintentando.
 */
final class AdbToggler {
    static final String TAG = "AdbAlArrancar";
    private static final String PREFS = "estado";
    private static final int PUERTO_ADB = 5555;
    private static final long PAUSA_TOGGLE_MS = 3000;
    private static final long ESPERA_TRAS_TOGGLE_MS = 8000;
    private static final long ESPERA_ENTRE_INTENTOS_MS = 20000;
    private static final int MAX_INTENTOS = 6;

    private AdbToggler() {}

    static boolean tienePermiso(Context ctx) {
        return ctx.checkSelfPermission("android.permission.WRITE_SECURE_SETTINGS")
                == PackageManager.PERMISSION_GRANTED;
    }

    /** ¿adbd escucha ya en el puerto 5555? (se conecta a sí misma) */
    static boolean puertoAbierto() {
        Socket s = new Socket();
        try {
            s.connect(new InetSocketAddress("127.0.0.1", PUERTO_ADB), 1500);
            return true;
        } catch (Exception e) {
            return false;
        } finally {
            try {
                s.close();
            } catch (Exception ignorada) {
                // nada
            }
        }
    }

    static boolean hayRed(Context ctx) {
        ConnectivityManager cm = (ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
        if (cm == null) return false;
        NetworkInfo info = cm.getActiveNetworkInfo();
        return info != null && info.isConnected();
    }

    /** Espera hasta tener red (máx. maxMs). Devuelve si hay red. */
    static boolean esperarRed(Context ctx, long maxMs) {
        long fin = SystemClock.elapsedRealtime() + maxMs;
        while (SystemClock.elapsedRealtime() < fin) {
            if (hayRed(ctx)) return true;
            SystemClock.sleep(2000);
        }
        return hayRed(ctx);
    }

    /** Un solo apagar/encender de "Depuración USB". Bloquea unos segundos. */
    static void alternar(Context ctx) throws Exception {
        try {
            Settings.Global.putInt(ctx.getContentResolver(), Settings.Global.ADB_ENABLED, 0);
            Thread.sleep(PAUSA_TOGGLE_MS);
        } finally {
            // Pase lo que pase, la depuración nunca queda apagada.
            Settings.Global.putInt(ctx.getContentResolver(), Settings.Global.ADB_ENABLED, 1);
        }
    }

    /**
     * Asegura que el puerto 5555 quede abierto: si ya lo está no hace nada;
     * si no, alterna Depuración USB y comprueba, hasta MAX_INTENTOS veces.
     * Bloquea (hasta unos minutos): llamar siempre desde un hilo secundario.
     */
    static String asegurarAdb(Context ctx, String motivo, boolean forzar) {
        String resultado;
        if (!tienePermiso(ctx)) {
            resultado = "Falta el permiso WRITE_SECURE_SETTINGS (se concede una vez desde la PC).";
        } else if (!forzar && puertoAbierto()) {
            resultado = "El puerto 5555 ya estaba abierto (" + motivo + ").";
        } else {
            resultado = "No se pudo abrir el puerto 5555 tras " + MAX_INTENTOS + " intentos (" + motivo + ").";
            try {
                for (int i = 1; i <= MAX_INTENTOS; i++) {
                    boolean red = esperarRed(ctx, 120000);
                    alternar(ctx);
                    Thread.sleep(ESPERA_TRAS_TOGGLE_MS);
                    boolean abierto = puertoAbierto();
                    Log.i(TAG, "Intento " + i + ": red=" + red + " puerto=" + (abierto ? "abierto" : "cerrado"));
                    if (abierto) {
                        resultado = "Puerto 5555 abierto (" + motivo + ", intento " + i + ").";
                        break;
                    }
                    Thread.sleep(ESPERA_ENTRE_INTENTOS_MS);
                }
            } catch (Exception e) {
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
