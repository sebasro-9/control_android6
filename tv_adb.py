"""Lógica ADB del control remoto (sin nada de interfaz).

- Rutas con permiso de escritura (FLET_APP_STORAGE_DATA en Android).
- Llaves RSA y configuración (última IP).
- TvController: un solo hilo dueño de la conexión ADB que procesa una cola de
  comandos (nunca hay dos comandos ADB a la vez), vigila la conexión con un
  "latido" y reconecta sola si la tele se apaga o se corta el WiFi.
- Escáner de red en paralelo para encontrar teles con el puerto 5555 abierto.
"""

from __future__ import annotations

import ipaddress
import json
import os
import queue
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

ADB_PORT = 5555

# --- Códigos de tecla de Android (input keyevent) ---
KEY = {
    "arriba": 19,
    "abajo": 20,
    "izquierda": 21,
    "derecha": 22,
    "ok": 23,
    "atras": 4,
    "home": 3,
    "menu": 82,
    "power": 26,
    "fuente": 178,
    "canal_mas": 166,
    "canal_menos": 167,
    "play_pausa": 85,
    "vol_mas": 24,
    "vol_menos": 25,
    "mute": 164,
    "borrar": 67,
    "enter": 66,
}


# ---------------------------------------------------------------------------
# Almacenamiento
# ---------------------------------------------------------------------------
def carpeta_datos() -> Path:
    """Carpeta con permiso de escritura para la llave y la configuración.

    Flet (>= 0.25, incluido 1.x) define FLET_APP_STORAGE_DATA tanto en el APK
    como con "flet run". Si no existe (p. ej. "python control.py"), se usa una
    carpeta en el directorio del usuario.
    """
    base = os.environ.get("FLET_APP_STORAGE_DATA")
    ruta = Path(base) if base else Path.home() / ".control_tv_hyundai"
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


class Config:
    """Guarda la última IP en un JSON dentro de la carpeta de datos."""

    def __init__(self, carpeta: Path):
        self.archivo = carpeta / "config.json"
        self.datos: dict = {}
        try:
            self.datos = json.loads(self.archivo.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            print(f"[config] No se pudo leer {self.archivo}: {e}")

    @property
    def ultima_ip(self) -> str:
        return str(self.datos.get("ultima_ip", "")).strip()

    def guardar_ip(self, ip: str) -> None:
        self.datos["ultima_ip"] = ip
        try:
            tmp = self.archivo.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.datos), encoding="utf-8")
            os.replace(tmp, self.archivo)
        except OSError as e:
            print(f"[config] No se pudo guardar la IP: {e}")


def cargar_firmador(carpeta: Path):
    """Crea (si hace falta) y carga la llave RSA que la tele debe autorizar."""
    from adb_shell.auth.keygen import keygen
    from adb_shell.auth.sign_pythonrsa import PythonRSASigner

    llave = carpeta / "adbkey"
    if not llave.exists() or not llave.with_suffix(".pub").exists():
        keygen(str(llave))
    priv = llave.read_text()
    pub = (carpeta / "adbkey.pub").read_text()
    return PythonRSASigner(pub, priv)


# ---------------------------------------------------------------------------
# Utilidades de comandos
# ---------------------------------------------------------------------------
def comando_tecla(nombre_o_codigo) -> str:
    codigo = KEY.get(nombre_o_codigo, nombre_o_codigo)
    return f"input keyevent {int(codigo)}"


def comando_texto(texto: str) -> str:
    """Arma un 'input text' seguro.

    'input text' usa %s para los espacios. Además se envuelve en comillas
    simples para que el shell de la tele no interprete & ; | $ ( ) etc.
    """
    # El % literal no tiene escape en 'input text'; se reemplaza para que no
    # se confunda con %s.
    t = texto.replace("%", " por ciento ")
    t = t.replace(" ", "%s")
    t = t.replace("'", "'\\''")
    return f"input text '{t}'"


_RE_VOL = re.compile(r"volume is (\d+) in range \[(\d+)\.\.(\d+)\]")


_RE_PARCEL = re.compile(r"Result: Parcel\(([0-9a-fA-F]{8}) ([0-9a-fA-F]{8})")


def parsear_volumen_service(salida: str) -> Optional[tuple[int, int, int]]:
    """Lee la salida de CMD_LEER_VOL (dos 'service call') → (actual, 0, máximo)."""
    partes = (salida or "").split("---")
    if len(partes) != 2:
        return None
    vals = []
    for parte in partes:
        m = _RE_PARCEL.search(parte)
        if not m or int(m.group(1), 16) != 0:  # 1.ª palabra != 0 → excepción
            return None
        vals.append(int(m.group(2), 16))
    actual, maximo = vals
    if maximo <= 0 or actual > maximo:
        return None
    return actual, 0, maximo


def parsear_volumen(salida: str) -> Optional[tuple[int, int, int]]:
    """Lee la salida de 'media volume --get' → (actual, mínimo, máximo)."""
    m = _RE_VOL.search(salida or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


# ---------------------------------------------------------------------------
# Controlador de la TV
# ---------------------------------------------------------------------------
class Estado:
    DESCONECTADO = "desconectado"
    CONECTANDO = "conectando"
    CONECTADO = "conectado"
    RECONECTANDO = "reconectando"


@dataclass
class _Tarea:
    comando: str
    etiqueta: str
    respuesta: Optional[Callable[[str], None]] = None
    creada: float = 0.0


def _mensaje_error(e: BaseException) -> str:
    """Traduce las excepciones típicas a un mensaje entendible."""
    nombre = type(e).__name__
    if isinstance(e, ConnectionRefusedError):
        # Pasa tras un corte de luz o desenchufar la TV: el ADB por red no
        # arranca solo; se reactiva apagando y encendiendo Depuración USB.
        return ("La TV rechazó la conexión (pasa tras un corte de luz). En la TV abre "
                "Developer y desactiva y vuelve a activar «Depuración USB».")
    if nombre == "DeviceAuthError":
        return "La TV no autorizó la conexión. Acepta el aviso «¿Permitir depuración?» en la TV."
    if isinstance(e, (socket.timeout, TimeoutError)) or "Timeout" in nombre:
        # Esta TV sólo acepta UNA conexión ADB a la vez: si otro equipo está
        # conectado, la nueva conexión se queda esperando sin respuesta.
        return ("La TV no responde. Recuerda que sólo acepta un control a la vez: "
                "cierra la app en el otro equipo (PC o celular). Si sigue igual, "
                "desactiva y activa «Depuración USB» en la TV.")
    if isinstance(e, socket.gaierror):
        return "IP no válida."
    if isinstance(e, OSError):
        return f"Error de red: {e.strerror or e}"
    return f"{nombre}: {e}"


class TvController:
    """Dueño único de la conexión ADB.

    on_estado(estado, mensaje) se llama desde un hilo secundario cada vez que
    cambia el estado o hay un aviso; la interfaz debe actualizarse de forma
    segura (page.schedule_update en Flet).
    """

    LATIDO_S = 5.0          # cada cuánto se comprueba la conexión si no hay uso
    CMD_TIMEOUT_S = 6.0     # tiempo máximo de un comando
    CADUCIDAD_CMD_S = 3.0   # un toque más viejo que esto ya no se envía
    BACKOFF = (1, 2, 3, 5, 8, 10)
    FALLOS_PARA_BUSCAR = 2   # tras cuántos fallos seguidos se busca la TV en la red
    PAUSA_BUSQUEDA_S = 60.0  # no escanear la red más de una vez por minuto

    def __init__(
        self,
        firmador,
        on_estado: Callable[[str, str], None],
        fabrica_dispositivo: Optional[Callable[[str, int], object]] = None,
        puerto: int = ADB_PORT,
        buscador: Optional[Callable[[str], list[str]]] = None,
    ):
        self._firmador = firmador
        self._on_estado = on_estado
        self._puerto = puerto
        if fabrica_dispositivo is None:
            from adb_shell.adb_device import AdbDeviceTcp

            def fabrica_dispositivo(ip, puerto):
                return AdbDeviceTcp(ip, puerto, default_transport_timeout_s=4)

        self._fabrica = fabrica_dispositivo
        # buscador(ip_actual) -> IPs con el puerto ADB abierto (inyectable en pruebas)
        self._buscador = buscador or (
            lambda ip: escanear(redes_a_escanear(ip)[0], puerto, propias=set(ips_locales()))
        )
        self._ultima_busqueda = -1e9

        self._cola: "queue.Queue[_Tarea]" = queue.Queue(maxsize=30)
        self._lock = threading.Lock()          # protege ip/estado
        self._despertar = threading.Event()    # pide reconectar ya
        self._parar = threading.Event()
        self._dispositivo = None
        self._ip = ""
        self._generacion = 0                   # cambia con cada conectar()
        self.estado = Estado.DESCONECTADO
        self.ultimo_error = ""
        self.on_conectado: Optional[Callable[[], None]] = None
        # Se llama (desde el hilo ADB) cuando la TV aparece en otra IP
        self.on_ip_cambiada: Optional[Callable[[str], None]] = None

        self._hilo = threading.Thread(target=self._bucle, name="adb-worker", daemon=True)
        self._hilo.start()

    # --- API pública (se puede llamar desde cualquier hilo) ---
    @property
    def ip(self) -> str:
        return self._ip

    @property
    def conectado(self) -> bool:
        return self.estado == Estado.CONECTADO

    def conectar(self, ip: str) -> None:
        ip = ip.strip()
        with self._lock:
            self._ip = ip
            self._generacion += 1
        self._vaciar_cola()
        self._despertar_hilo()

    def desconectar(self) -> None:
        with self._lock:
            self._ip = ""
            self._generacion += 1
        self._vaciar_cola()
        self._despertar_hilo()

    def pausar(self) -> None:
        """Suelta la conexión (app en segundo plano) recordando la IP.

        La TV sólo admite una conexión ADB a la vez, así que no conviene
        acapararla mientras la app no se está usando.
        """
        if self._ip:
            self._ip_pausada = self._ip
            self.desconectar()

    def reanudar(self) -> None:
        """Vuelve a conectar a la IP que había antes de pausar."""
        ip = getattr(self, "_ip_pausada", "")
        self._ip_pausada = ""
        if ip and not self._ip:
            self.conectar(ip)

    def enviar(self, comando: str, etiqueta: str = "", respuesta=None) -> bool:
        """Pone un comando en la cola. Devuelve False si no se pudo."""
        if not self._ip:
            self._avisar("Primero conecta con la TV.")
            return False
        if self.estado != Estado.CONECTADO:
            self._avisar("Sin conexión con la TV, reintentando…")
            self._despertar.set()
            return False
        try:
            self._cola.put_nowait(_Tarea(comando, etiqueta or comando, respuesta, time.monotonic()))
            return True
        except queue.Full:
            self._avisar("Demasiados toques seguidos; espera un momento.")
            return False

    def detener(self) -> None:
        self._parar.set()
        self._despertar_hilo()
        self._hilo.join(timeout=3)

    # --- Volumen ---
    # En Android 6 (IAudioService): 3 = setStreamVolume, 9 = getStreamVolume,
    # 11 = getStreamMaxVolume. Comprobado en la TV Hyundai (TV348_ISDB), cuyo
    # volumen de música va de 0 a 100. 'media volume' no existe hasta Android 7,
    # así que sólo se usa como respaldo para equipos más nuevos.
    CMD_LEER_VOL = "service call audio 9 i32 3; echo ---; service call audio 11 i32 3"

    def leer_volumen(self, callback: Callable[[tuple[int, int, int]], None]) -> None:
        """Pide a la TV el volumen de música (stream 3) y su rango real."""
        def procesar(salida: str):
            datos = parsear_volumen_service(salida)
            if datos:
                callback(datos)
                return
            # Respaldo para Android 7+
            def procesar_media(salida2: str):
                datos2 = parsear_volumen(salida2)
                if datos2:
                    callback(datos2)
                else:
                    print(f"[tv] No se pudo leer el volumen: {salida!r} / {salida2!r}")
            self.enviar("media volume --stream 3 --get", "leer volumen (media)", procesar_media)
        self.enviar(self.CMD_LEER_VOL, "leer volumen", procesar)

    def fijar_volumen(self, nivel: int) -> None:
        """Fija el volumen exacto (flag 1 = muestra la barra de volumen en la TV).

        El comando original no mandaba el String del paquete que espera
        setStreamVolume; aquí se agrega. Si fallara, se prueba 'media volume'.
        """
        nivel = max(0, int(nivel))

        def comprobar(salida: str):
            s = salida.lower()
            if "exception" in s or "error" in s or "not found" in s:
                print(f"[tv] service call falló ({salida.strip()!r}); pruebo 'media volume'")
                self.enviar(f"media volume --show --stream 3 --set {nivel}", "volumen (media)")
        self.enviar(
            f"service call audio 3 i32 3 i32 {nivel} i32 1 s16 com.android.shell",
            f"volumen {nivel}", comprobar,
        )

    # --- Internos ---
    def _avisar(self, mensaje: str) -> None:
        try:
            self._on_estado(self.estado, mensaje)
        except Exception as e:  # nunca dejar morir el hilo por la UI
            print(f"[tv] Error en callback de estado: {e}")

    def _poner_estado(self, estado: str, mensaje: str = "") -> None:
        self.estado = estado
        self._avisar(mensaje)

    def _despertar_hilo(self) -> None:
        """Saca al hilo de cualquier espera (reconexión o cola)."""
        self._despertar.set()
        try:
            self._cola.put_nowait(_Tarea("", "despertar"))
        except queue.Full:
            pass

    def _vaciar_cola(self) -> None:
        try:
            while True:
                self._cola.get_nowait()
        except queue.Empty:
            pass

    def _cerrar(self) -> None:
        d, self._dispositivo = self._dispositivo, None
        if d is not None:
            try:
                d.close()
            except Exception as e:
                print(f"[tv] Error al cerrar: {e}")

    def _intentar_conexion(self, ip: str, primera: bool) -> bool:
        self._poner_estado(
            Estado.CONECTANDO if primera else Estado.RECONECTANDO,
            f"Conectando a {ip}… (si la TV muestra un aviso, acéptalo)" if primera
            else f"Reconectando con {ip}…",
        )
        self._cerrar()
        try:
            d = self._fabrica(ip, self._puerto)
            # 25 s para que dé tiempo a aceptar el aviso de la TV la 1.ª vez.
            d.connect(rsa_keys=[self._firmador], auth_timeout_s=25, read_timeout_s=8)
            d.shell("echo ok", timeout_s=self.CMD_TIMEOUT_S)
        except Exception as e:
            self.ultimo_error = _mensaje_error(e)
            print(f"[tv] Fallo al conectar con {ip}: {e!r}")
            return False
        self._dispositivo = d
        self.ultimo_error = ""
        self._poner_estado(Estado.CONECTADO, f"Conectado a {ip}")
        if self.on_conectado:
            try:
                self.on_conectado()
            except Exception as e:
                print(f"[tv] Error en on_conectado: {e}")
        return True

    def _buscar_tv(self, ip_actual: str) -> Optional[str]:
        """La TV no responde en su IP: puede que el router le haya dado otra.

        Escanea la red y, si hay UN SOLO equipo con el puerto 5555 abierto y no
        es la IP actual, devuelve esa IP. Con varios no adivina.
        """
        ahora = time.monotonic()
        if ahora - self._ultima_busqueda < self.PAUSA_BUSQUEDA_S:
            return None
        self._ultima_busqueda = ahora
        self._avisar(f"No encuentro la TV en {ip_actual}; buscándola en la red…")
        try:
            encontradas = [x for x in self._buscador(ip_actual) if x != ip_actual]
        except Exception as e:
            print(f"[tv] Error al buscar la TV: {e!r}")
            return None
        if len(encontradas) == 1:
            return encontradas[0]
        if len(encontradas) > 1:
            self._avisar(f"Hay varios equipos con ADB ({', '.join(encontradas)}); elige la TV con 🔍.")
        return None

    def _bucle(self) -> None:
        intento = 0
        fallos_seguidos = 0
        gen_actual = -1
        while not self._parar.is_set():
            with self._lock:
                ip, gen = self._ip, self._generacion

            # Cambió la IP o se pidió desconectar
            if gen != gen_actual:
                gen_actual = gen
                intento = 0
                fallos_seguidos = 0
                self._cerrar()
                if not ip:
                    self._poner_estado(Estado.DESCONECTADO, "Desconectado")

            if not ip:
                self._despertar.wait()
                self._despertar.clear()
                continue

            # --- Sin conexión: intentar con espera creciente ---
            if self._dispositivo is None:
                self._despertar.clear()
                if self._intentar_conexion(ip, primera=(intento == 0)):
                    intento = 0
                    fallos_seguidos = 0
                    continue
                fallos_seguidos += 1
                if fallos_seguidos >= self.FALLOS_PARA_BUSCAR:
                    nueva = self._buscar_tv(ip)
                    if nueva:
                        print(f"[tv] La TV cambió de IP: {ip} -> {nueva}")
                        with self._lock:
                            if self._generacion == gen_actual:  # nadie la cambió entretanto
                                self._ip = nueva
                        if self.on_ip_cambiada:
                            try:
                                self.on_ip_cambiada(nueva)
                            except Exception as e:
                                print(f"[tv] Error en on_ip_cambiada: {e}")
                        intento = 0
                        fallos_seguidos = 0
                        continue
                espera = self.BACKOFF[min(intento, len(self.BACKOFF) - 1)]
                intento += 1
                self._poner_estado(
                    Estado.RECONECTANDO,
                    f"{self.ultimo_error} Reintento en {espera} s…",
                )
                self._despertar.wait(espera)
                continue

            # --- Conectado: procesar cola o mandar latido ---
            try:
                tarea = self._cola.get(timeout=self.LATIDO_S)
            except queue.Empty:
                tarea = None
            if self._parar.is_set():
                break
            with self._lock:
                if self._generacion != gen_actual:
                    continue

            if tarea is not None and not tarea.comando:
                continue  # sólo era para despertar el hilo
            try:
                if tarea is None:
                    self._dispositivo.shell("echo ok", timeout_s=self.CMD_TIMEOUT_S)
                elif time.monotonic() - tarea.creada > self.CADUCIDAD_CMD_S:
                    print(f"[tv] Comando caducado, no se envía: {tarea.etiqueta}")
                else:
                    salida = self._dispositivo.shell(tarea.comando, timeout_s=self.CMD_TIMEOUT_S)
                    if tarea.respuesta:
                        try:
                            tarea.respuesta(salida or "")
                        except Exception as e:
                            print(f"[tv] Error procesando respuesta: {e}")
            except Exception as e:
                print(f"[tv] Conexión perdida: {e!r}")
                self.ultimo_error = _mensaje_error(e)
                self._cerrar()
                self._vaciar_cola()
                intento = 1  # siguiente intento ya es "reconectando"
                self._poner_estado(Estado.RECONECTANDO, f"Se perdió la conexión. {self.ultimo_error}")
        self._cerrar()


# ---------------------------------------------------------------------------
# Escáner de red
# ---------------------------------------------------------------------------
REDES_COMUNES = ["192.168.1.0/24", "192.168.0.0/24", "192.168.100.0/24", "10.0.0.0/24", "192.168.2.0/24"]


def ips_locales() -> list[str]:
    """IPs IPv4 privadas de este equipo (sin depender de Internet)."""
    encontradas: set[str] = set()
    # Truco UDP: no envía nada, sólo pregunta qué interfaz se usaría.
    for destino in ("10.255.255.255", "192.168.255.255", "8.8.8.8"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((destino, 1))
            encontradas.add(s.getsockname()[0])
        except OSError:
            pass
        finally:
            s.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            encontradas.add(info[4][0])
    except OSError:
        pass
    validas = []
    for ip in encontradas:
        try:
            a = ipaddress.IPv4Address(ip)
        except ValueError:
            continue
        if a.is_private and not a.is_loopback and not a.is_link_local:
            validas.append(ip)
    return sorted(validas)


def redes_a_escanear(pista: str = "") -> tuple[list[ipaddress.IPv4Network], bool]:
    """Decide qué redes /24 revisar.

    pista: lo que haya escrito el usuario (p. ej. "192.168.5." o una IP) para
    forzar esa red. Devuelve (redes, detectada_automaticamente).
    """
    redes: list[ipaddress.IPv4Network] = []

    def agregar(ip_o_red: str):
        try:
            red = ipaddress.IPv4Network(ip_o_red if "/" in ip_o_red else f"{ip_o_red}/24", strict=False)
        except ValueError:
            return
        if red not in redes:
            redes.append(red)

    pista = pista.strip().rstrip(".")
    if pista:
        partes = pista.split(".")
        if len(partes) == 3:
            pista += ".0"
        agregar(pista)
    for ip in ips_locales():
        agregar(ip)
    if redes:
        return redes, True
    for r in REDES_COMUNES:
        agregar(r)
    return redes, False


def puerto_abierto(ip: str, puerto: int = ADB_PORT, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((ip, puerto), timeout=timeout):
            return True
    except OSError:
        return False


def escanear(redes: list[ipaddress.IPv4Network], puerto: int = ADB_PORT,
             timeout: float = 0.4, propias: Optional[set[str]] = None) -> list[str]:
    """Devuelve las IPs con el puerto ADB abierto, en orden."""
    propias = propias or set()
    candidatos = [str(h) for red in redes for h in red.hosts() if str(h) not in propias]
    with ThreadPoolExecutor(max_workers=64) as ex:
        resultados = ex.map(lambda ip: (ip, puerto_abierto(ip, puerto, timeout)), candidatos)
        encontradas = [ip for ip, ok in resultados if ok]
    return sorted(set(encontradas), key=lambda s: tuple(int(x) for x in s.split(".")))
