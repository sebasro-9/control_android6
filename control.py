"""Control TV Hyundai – interfaz (Flet 1.x).

Toda la lógica ADB vive en tv_adb.py; aquí sólo hay pantalla y eventos.
"""

import threading

import flet as ft

import tv_adb
from tv_adb import Estado, TvController, comando_tecla, comando_texto

# --- Paleta tipo control remoto ---
FONDO = "#121316"
CUERPO = "#1e2025"
TECLA = "#2c2f36"
TECLA_TEXTO = "#e8eaed"
ACENTO = "#2196f3"
ROJO = "#d32f2f"

COLOR_ESTADO = {
    Estado.DESCONECTADO: "#9e9e9e",
    Estado.CONECTANDO: "#ffb300",
    Estado.RECONECTANDO: "#ff7043",
    Estado.CONECTADO: "#43a047",
}
TEXTO_ESTADO = {
    Estado.DESCONECTADO: "Desconectado",
    Estado.CONECTANDO: "Conectando…",
    Estado.RECONECTANDO: "Reconectando…",
    Estado.CONECTADO: "Conectado",
}


def main(page: ft.Page):
    page.title = "Control TV Hyundai"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = FONDO
    page.padding = ft.Padding(12, 8, 12, 8)
    page.scroll = ft.ScrollMode.AUTO
    page.horizontal_alignment = ft.CrossAxisAlignment.STRETCH

    es_movil = page.platform in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS)
    vibrador = ft.HapticFeedback() if es_movil else None
    if not es_movil:
        # En la laptop, ventana con forma de celular vertical.
        page.window.width, page.window.height = 390, 860

    # ------------------------------------------------------------------
    # Datos: carpeta con permiso de escritura, llave y última IP
    # ------------------------------------------------------------------
    error_inicio = ""
    try:
        carpeta = tv_adb.carpeta_datos()
        config = tv_adb.Config(carpeta)
        firmador = tv_adb.cargar_firmador(carpeta)
    except Exception as e:  # la app debe abrir aunque falle esto
        print(f"[inicio] {e!r}")
        error_inicio = f"No se pudo preparar la llave ADB: {e}"
        config, firmador = None, None

    # ------------------------------------------------------------------
    # Avisos y estado
    # ------------------------------------------------------------------
    punto_estado = ft.Container(width=12, height=12, border_radius=6, bgcolor=COLOR_ESTADO[Estado.DESCONECTADO])
    texto_estado = ft.Text("Desconectado", size=14, weight=ft.FontWeight.BOLD)
    texto_detalle = ft.Text("", size=12, color="#b0b3b8", text_align=ft.TextAlign.CENTER)

    def avisar(mensaje: str, color: str = "#b0b3b8"):
        texto_detalle.value = mensaje
        texto_detalle.color = color
        page.schedule_update()

    def al_cambiar_estado(estado: str, mensaje: str):
        # Llamado desde el hilo ADB: sólo tocar propiedades y programar update.
        punto_estado.bgcolor = COLOR_ESTADO.get(estado, "#9e9e9e")
        texto_estado.value = TEXTO_ESTADO.get(estado, estado)
        if mensaje:
            texto_detalle.value = mensaje
            texto_detalle.color = "#ef9a9a" if estado == Estado.RECONECTANDO else "#b0b3b8"
        page.schedule_update()

    tv = TvController(firmador, al_cambiar_estado) if firmador else None

    # ------------------------------------------------------------------
    # Barra de conexión
    # ------------------------------------------------------------------
    campo_ip = ft.TextField(
        label="IP de la TV",
        hint_text="192.168.1.50",
        value=config.ultima_ip if config else "",
        dense=True,
        expand=True,
        keyboard_type=ft.KeyboardType.NUMBER,
    )
    lista_ips = ft.Dropdown(label="TVs encontradas", options=[], visible=False, expand=True, dense=True)
    progreso = ft.ProgressRing(width=18, height=18, stroke_width=2, visible=False)

    def conectar(_=None):
        if not tv:
            avisar(error_inicio, "#ef9a9a")
            return
        ip = (campo_ip.value or "").strip()
        try:
            tv_adb.ipaddress.IPv4Address(ip)
        except ValueError:
            avisar("Escribe una IP válida (ej. 192.168.1.50) o pulsa Buscar.", "#ef9a9a")
            page.update()
            return
        if config:
            config.guardar_ip(ip)
        tv.conectar(ip)

    def elegir_ip(e):
        campo_ip.value = lista_ips.value
        page.update()
        conectar()

    lista_ips.on_select = elegir_ip

    def escanear_en_hilo():
        try:
            redes, detectada = tv_adb.redes_a_escanear(campo_ip.value or "")
            if not detectada:
                avisar("No detecté tu red; pruebo las más comunes…", "#ffcc80")
            texto = ", ".join(str(r) for r in redes)
            avisar(f"Buscando TVs en {texto}…")
            encontradas = tv_adb.escanear(redes, propias=set(tv_adb.ips_locales()))
        except Exception as e:
            print(f"[escaneo] {e!r}")
            encontradas = []
            avisar(f"Error al buscar: {e}", "#ef9a9a")
        else:
            if not encontradas:
                avisar(
                    "No encontré ninguna TV con el puerto 5555 abierto. Revisa que la TV esté "
                    "encendida y en la misma WiFi, o escribe la red (ej. 192.168.5.) y vuelve a buscar.",
                    "#ef9a9a",
                )
            elif len(encontradas) == 1:
                campo_ip.value = encontradas[0]
                avisar(f"TV encontrada en {encontradas[0]}. Conectando…", "#a5d6a7")
                conectar()
            else:
                lista_ips.options = [ft.DropdownOption(ip) for ip in encontradas]
                lista_ips.value = None
                lista_ips.visible = True
                avisar(f"Encontré {len(encontradas)} dispositivos: elige uno en la lista.", "#a5d6a7")
        finally:
            boton_buscar.disabled = False
            progreso.visible = False
            page.schedule_update()

    def buscar(_):
        boton_buscar.disabled = True
        progreso.visible = True
        lista_ips.visible = False
        page.update()
        threading.Thread(target=escanear_en_hilo, name="escaneo", daemon=True).start()

    boton_buscar = ft.IconButton(ft.Icons.SEARCH, tooltip="Buscar TV en la red", on_click=buscar)
    boton_conectar = ft.IconButton(
        ft.Icons.LINK, tooltip="Conectar", on_click=conectar,
        style=ft.ButtonStyle(bgcolor=ACENTO, color="white"),
    )
    campo_ip.on_submit = conectar

    # ------------------------------------------------------------------
    # Envío de teclas
    # ------------------------------------------------------------------
    def vibrar():
        if vibrador:
            try:
                page.run_task(vibrador.vibrate)
            except Exception as e:
                print(f"[vibración] {e!r}")

    def tecla(nombre):
        def handler(_):
            vibrar()
            if tv:
                tv.enviar(comando_tecla(nombre), nombre)
            else:
                avisar(error_inicio, "#ef9a9a")
        return handler

    def boton(icono=None, texto=None, accion=None, color=TECLA, color_icono=TECLA_TEXTO,
              ancho=64, alto=52, radio=14, tooltip=None):
        contenido = (
            ft.Icon(icono, color=color_icono, size=24) if icono
            else ft.Text(texto, color=color_icono, weight=ft.FontWeight.BOLD, size=14)
        )
        return ft.Container(
            content=contenido, width=ancho, height=alto, bgcolor=color,
            border_radius=radio, alignment=ft.Alignment.CENTER,
            on_click=tecla(accion) if isinstance(accion, (str, int)) else accion,
            ink=True, tooltip=tooltip,
        )

    # --- Fila superior: Power / Fuente / Home / Menú ---
    fila_superior = ft.Row(
        [
            boton(ft.Icons.POWER_SETTINGS_NEW, accion="power", color=ROJO, color_icono="white", tooltip="Encender / apagar"),
            boton(ft.Icons.INPUT, accion="fuente", tooltip="Fuente / Input"),
            boton(ft.Icons.HOME, accion="home", tooltip="Inicio"),
            boton(ft.Icons.MENU, accion="menu", tooltip="Menú"),
        ],
        alignment=ft.MainAxisAlignment.SPACE_EVENLY,
    )

    # --- Cruceta circular ---
    def flecha(icono, accion):
        return ft.Container(
            content=ft.Icon(icono, size=34, color=TECLA_TEXTO), width=66, height=66,
            border_radius=33, alignment=ft.Alignment.CENTER, on_click=tecla(accion), ink=True,
        )

    cruceta = ft.Container(
        width=228, height=228, border_radius=114, bgcolor=TECLA,
        content=ft.Column(
            [
                flecha(ft.Icons.KEYBOARD_ARROW_UP, "arriba"),
                ft.Row(
                    [
                        flecha(ft.Icons.KEYBOARD_ARROW_LEFT, "izquierda"),
                        ft.Container(
                            content=ft.Text("OK", size=20, weight=ft.FontWeight.BOLD, color="white"),
                            width=84, height=84, border_radius=42, bgcolor=ACENTO,
                            alignment=ft.Alignment.CENTER, on_click=tecla("ok"), ink=True,
                        ),
                        flecha(ft.Icons.KEYBOARD_ARROW_RIGHT, "derecha"),
                    ],
                    alignment=ft.MainAxisAlignment.CENTER, spacing=0,
                ),
                flecha(ft.Icons.KEYBOARD_ARROW_DOWN, "abajo"),
            ],
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=0,
        ),
    )

    centro_inferior = ft.Column(
        [
            boton(ft.Icons.ARROW_BACK, accion="atras", tooltip="Atrás", ancho=72),
            boton(ft.Icons.PLAY_ARROW, accion="play_pausa", tooltip="Play / Pausa", ancho=72),
            boton(ft.Icons.VOLUME_OFF, accion="mute", tooltip="Silencio", ancho=72),
        ],
        horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8,
    )

    # --- Balancines VOL y CH ---
    def balancin(etiqueta, accion_mas, accion_menos):
        return ft.Container(
            width=74, bgcolor=TECLA, border_radius=37, padding=ft.Padding(0, 4, 0, 4),
            content=ft.Column(
                [
                    boton(ft.Icons.ADD, accion=accion_mas, color="transparent", ancho=70, alto=56, radio=30),
                    ft.Text(etiqueta, size=13, weight=ft.FontWeight.BOLD, color="#b0b3b8"),
                    boton(ft.Icons.REMOVE, accion=accion_menos, color="transparent", ancho=70, alto=56, radio=30),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2,
            ),
        )

    # --- Volumen exacto ---
    texto_vol = ft.Text("Vol –", size=12, color="#b0b3b8", width=48)

    def al_mover_slider(e):
        texto_vol.value = f"Vol {int(e.control.value)}"
        texto_vol.update()

    def al_soltar_slider(e):
        vibrar()
        if tv:
            tv.fijar_volumen(int(e.control.value))

    slider_vol = ft.Slider(
        min=0, max=100, divisions=100, value=0, label="{value}", expand=True,
        active_color=ACENTO, on_change=al_mover_slider, on_change_end=al_soltar_slider,
    )

    def al_leer_volumen(datos):
        actual, minimo, maximo = datos
        if maximo > minimo:
            slider_vol.min, slider_vol.max, slider_vol.divisions = minimo, maximo, maximo - minimo
        slider_vol.value = min(max(actual, minimo), maximo)
        texto_vol.value = f"Vol {actual}"
        page.schedule_update()

    if tv:
        tv.on_conectado = lambda: tv.leer_volumen(al_leer_volumen)

        def al_cambiar_ip(nueva: str):
            # Llamado desde el hilo ADB: el router le dio otra IP a la TV.
            campo_ip.value = nueva
            if config:
                config.guardar_ip(nueva)
            avisar(f"La TV cambió de IP: ahora es {nueva}. Conectando…", "#ffcc80")

        tv.on_ip_cambiada = al_cambiar_ip

    fila_balancines = ft.Row(
        [
            balancin("VOL", "vol_mas", "vol_menos"),
            centro_inferior,
            balancin("CH", "canal_mas", "canal_menos"),
        ],
        alignment=ft.MainAxisAlignment.SPACE_EVENLY,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    # --- Escribir texto en la TV ---
    campo_texto = ft.TextField(label="Escribir en la TV", dense=True, expand=True)

    def enviar_texto(_=None):
        texto = campo_texto.value or ""
        if not texto:
            return
        vibrar()
        if not tv:
            avisar(error_inicio, "#ef9a9a")
            return
        if not texto.isascii():
            avisar("Ojo: Android 6 no escribe tildes ni ñ con «input text»; se omitirán.", "#ffcc80")
            texto = "".join(c for c in texto if c.isascii())
        if tv.enviar(comando_texto(texto), "texto"):
            campo_texto.value = ""
            page.update()

    campo_texto.on_submit = enviar_texto
    fila_texto = ft.Row(
        [
            campo_texto,
            ft.IconButton(ft.Icons.SEND, tooltip="Enviar texto", on_click=enviar_texto),
            ft.IconButton(ft.Icons.BACKSPACE, tooltip="Borrar en la TV", on_click=tecla("borrar")),
            ft.IconButton(ft.Icons.KEYBOARD_RETURN, tooltip="Enter", on_click=tecla("enter")),
        ],
        spacing=2,
    )

    # ------------------------------------------------------------------
    # Composición
    # ------------------------------------------------------------------
    cabecera = ft.Row(
        [
            ft.Text("Control TV Hyundai", size=20, weight=ft.FontWeight.BOLD),
            ft.Row([punto_estado, texto_estado], spacing=6),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
    )

    cuerpo = ft.Container(
        bgcolor=CUERPO, border_radius=28, padding=16,
        content=ft.Column(
            [
                fila_superior,
                ft.Divider(height=6, color="transparent"),
                cruceta,
                ft.Divider(height=6, color="transparent"),
                fila_balancines,
                ft.Divider(height=4, color="transparent"),
                ft.Row([ft.Icon(ft.Icons.VOLUME_UP, size=18, color="#b0b3b8"), slider_vol, texto_vol]),
                fila_texto,
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8,
        ),
    )

    # Se estira al ancho del celular, con un máximo de 440 en la laptop.
    contenedor = ft.Container(
        max_width=440,
        content=ft.Column(
            [
                cabecera,
                ft.Row([campo_ip, progreso, boton_buscar, boton_conectar], spacing=4),
                lista_ips,
                texto_detalle,
                cuerpo,
            ],
            spacing=10,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )
    page.add(ft.Container(content=contenedor, alignment=ft.Alignment.TOP_CENTER))

    def al_cerrar(_):
        if tv:
            tv.detener()

    page.on_close = al_cerrar

    # La TV sólo acepta una conexión ADB a la vez: en el celular se suelta al
    # mandar la app a segundo plano y se recupera al volver.
    def al_cambiar_ciclo(e):
        if not tv:
            return
        if e.state in (ft.AppLifecycleState.PAUSE, ft.AppLifecycleState.DETACH):
            tv.pausar()
        elif e.state == ft.AppLifecycleState.RESUME:
            tv.reanudar()

    page.on_app_lifecycle_state_change = al_cambiar_ciclo

    # ------------------------------------------------------------------
    # Arranque: mostrar errores o conectar sola a la última IP
    # ------------------------------------------------------------------
    if error_inicio:
        avisar(error_inicio, "#ef9a9a")
    elif campo_ip.value:
        conectar()
    else:
        avisar("Pulsa 🔍 para buscar tu TV o escribe su IP.")


ft.run(main)
