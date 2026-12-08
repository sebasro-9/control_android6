package com.sebasro.adbalarranque;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Pantalla simple: estado, último resultado y botón para reactivar a mano. */
public class MainActivity extends Activity {
    private TextView estado;
    private Button boton;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout raiz = new LinearLayout(this);
        raiz.setOrientation(LinearLayout.VERTICAL);
        raiz.setGravity(Gravity.CENTER);
        raiz.setPadding(48, 48, 48, 48);
        raiz.setBackgroundColor(Color.rgb(18, 19, 22));

        TextView titulo = new TextView(this);
        titulo.setText("ADB al arrancar");
        titulo.setTextSize(32);
        titulo.setTextColor(Color.WHITE);
        titulo.setGravity(Gravity.CENTER);

        TextView ayuda = new TextView(this);
        ayuda.setText("Al encender la TV, esta app desactiva y vuelve a activar «Depuración USB» "
                + "para que el control remoto pueda conectarse por WiFi (puerto 5555).");
        ayuda.setTextSize(18);
        ayuda.setTextColor(Color.LTGRAY);
        ayuda.setGravity(Gravity.CENTER);
        ayuda.setPadding(0, 24, 0, 24);

        estado = new TextView(this);
        estado.setTextSize(18);
        estado.setGravity(Gravity.CENTER);
        estado.setPadding(0, 0, 0, 24);

        boton = new Button(this);
        boton.setText("Reactivar ADB ahora");
        boton.setTextSize(20);
        boton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                reactivarAhora();
            }
        });

        raiz.addView(titulo);
        raiz.addView(ayuda);
        raiz.addView(estado);
        raiz.addView(boton);
        setContentView(raiz);
        boton.requestFocus();
    }

    @Override
    protected void onResume() {
        super.onResume();
        mostrarEstado();
    }

    private void mostrarEstado() {
        boolean permiso = AdbToggler.tienePermiso(this);
        estado.setTextColor(permiso ? Color.rgb(165, 214, 167) : Color.rgb(239, 154, 154));
        estado.setText((permiso ? "Permiso concedido ✓" : "Falta el permiso: hay que concederlo desde la PC")
                + "\n\nÚltima vez: " + AdbToggler.ultimoResultado(this));
    }

    private void reactivarAhora() {
        boton.setEnabled(false);
        estado.setText("Reactivando…");
        new Thread(new Runnable() {
            @Override
            public void run() {
                AdbToggler.reactivar(getApplicationContext(), "a mano");
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        boton.setEnabled(true);
                        mostrarEstado();
                    }
                });
            }
        }).start();
    }
}
