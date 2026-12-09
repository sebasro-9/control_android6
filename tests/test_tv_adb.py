"""Pruebas de la lógica ADB con una TV simulada (no hace falta la tele).

Ejecutar desde la raíz del repo:  python -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tv_adb  # noqa: E402
from tv_adb import Estado, TvController  # noqa: E402


class TvFalsa:
    """Simula la tele: se puede 'apagar' y 'encender' durante la prueba."""

    def __init__(self):
        self.encendida = True
        self.comandos = []
        self.activos = 0
        self.max_simultaneos = 0
        self.conexiones = 0
        self.salida_media = ""
        self.salida_service = ""
        self._lock = threading.Lock()

    def fabrica(self, ip, puerto):
        tv = self

        class Dispositivo:
            def connect(self, **kw):
                if not tv.encendida:
                    raise ConnectionRefusedError(111, "Connection refused")
                tv.conexiones += 1

            def shell(self, comando, **kw):
                if not tv.encendida:
                    raise OSError(104, "Connection reset by peer")
                with tv._lock:
                    tv.activos += 1
                    tv.max_simultaneos = max(tv.max_simultaneos, tv.activos)
                time.sleep(0.01)  # da oportunidad a que se pisen si no hay lock
                with tv._lock:
                    tv.activos -= 1
                if comando != "echo ok":
                    tv.comandos.append(comando)
                if comando.startswith("media volume"):
                    return tv.salida_media
                if comando.startswith("service call audio 9"):
                    return tv.salida_service
                return "ok"

            def close(self):
                pass

        return Dispositivo()


def esperar(cond, timeout=5.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.02)
    return False


class TestController(unittest.TestCase):
    def setUp(self):
        self.tv = TvFalsa()
        self.eventos = []
        TvController.LATIDO_S = 0.1
        TvController.BACKOFF = (0.05, 0.1)
        self.ctrl = TvController(object(), lambda e, m: self.eventos.append((e, m)), self.tv.fabrica,
                                 buscador=lambda ip: [])

    def tearDown(self):
        self.ctrl.detener()

    def test_conecta(self):
        self.ctrl.conectar("192.168.1.50")
        self.assertTrue(esperar(lambda: self.ctrl.estado == Estado.CONECTADO))

    def test_sin_conexion_avisa(self):
        self.assertFalse(self.ctrl.enviar("input keyevent 3"))
        self.assertIn("Primero conecta", self.eventos[-1][1])

    def test_toques_simultaneos_no_se_pisan(self):
        self.ctrl.conectar("192.168.1.50")
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        hilos = [threading.Thread(target=self.ctrl.enviar, args=(f"input keyevent {i}",)) for i in range(15)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        self.assertTrue(esperar(lambda: len(self.tv.comandos) == 15))
        self.assertEqual(self.tv.max_simultaneos, 1)

    def test_reconecta_sola(self):
        self.ctrl.conectar("192.168.1.50")
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        self.tv.encendida = False               # se apaga la tele / cae el WiFi
        self.assertTrue(esperar(lambda: self.ctrl.estado == Estado.RECONECTANDO))
        self.assertFalse(self.ctrl.enviar("input keyevent 24"))
        self.tv.encendida = True                # vuelve
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        self.assertGreaterEqual(self.tv.conexiones, 2)
        self.assertTrue(self.ctrl.enviar("input keyevent 24"))
        self.assertTrue(esperar(lambda: "input keyevent 24" in self.tv.comandos))

    def test_desconectar(self):
        self.ctrl.conectar("192.168.1.50")
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        self.ctrl.desconectar()
        self.assertTrue(esperar(lambda: self.ctrl.estado == Estado.DESCONECTADO))

    def test_busca_la_tv_si_cambia_de_ip(self):
        # La TV estaba en .3 pero el router le dio la .5
        fabrica_original = self.tv.fabrica

        def fabrica(ip, puerto):
            if ip == "192.168.1.3":
                class Apagada:
                    def connect(self, **kw):
                        raise ConnectionRefusedError(111, "Connection refused")

                    def close(self):
                        pass
                return Apagada()
            return fabrica_original(ip, puerto)

        self.ctrl.detener()
        cambios = []
        self.ctrl = TvController(object(), lambda e, m: self.eventos.append((e, m)), fabrica,
                                 buscador=lambda ip: ["192.168.1.5"])
        self.ctrl.on_ip_cambiada = cambios.append
        self.ctrl.conectar("192.168.1.3")
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        self.assertEqual(self.ctrl.ip, "192.168.1.5")
        self.assertEqual(cambios, ["192.168.1.5"])

    def test_no_adivina_si_hay_varias(self):
        def fabrica(ip, puerto):
            class Apagada:
                def connect(self, **kw):
                    raise ConnectionRefusedError(111, "Connection refused")

                def close(self):
                    pass
            return Apagada()

        self.ctrl.detener()
        self.ctrl = TvController(object(), lambda e, m: self.eventos.append((e, m)), fabrica,
                                 buscador=lambda ip: ["192.168.1.5", "192.168.1.9"])
        self.ctrl.conectar("192.168.1.3")
        self.assertTrue(esperar(lambda: any("varios equipos" in m for _, m in self.eventos)))
        self.assertEqual(self.ctrl.ip, "192.168.1.3")
        self.assertFalse(self.ctrl.conectado)

    def test_pausar_y_reanudar(self):
        self.ctrl.conectar("192.168.1.50")
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        self.ctrl.pausar()
        self.assertTrue(esperar(lambda: self.ctrl.estado == Estado.DESCONECTADO))
        conexiones = self.tv.conexiones
        self.ctrl.reanudar()
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        self.assertEqual(self.ctrl.ip, "192.168.1.50")
        self.assertEqual(self.tv.conexiones, conexiones + 1)

    def test_volumen_android6(self):
        # Respuesta real de la TV Hyundai (TV348_ISDB): volumen 40 de 100
        self.tv.salida_service = (
            "Result: Parcel(00000000 00000028   '....(...')\n---\n"
            "Result: Parcel(00000000 00000064   '....d...')\n"
        )
        self.ctrl.conectar("192.168.1.50")
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        leido = []
        self.ctrl.leer_volumen(leido.append)
        self.assertTrue(esperar(lambda: leido == [(40, 0, 100)]))
        self.ctrl.fijar_volumen(55)
        self.assertTrue(esperar(
            lambda: "service call audio 3 i32 3 i32 55 i32 1 s16 com.android.shell" in self.tv.comandos))

    def test_volumen_respaldo_media(self):
        # Si service call no responde como se espera, prueba 'media volume' (Android 7+)
        self.tv.salida_service = "service: not found"
        self.tv.salida_media = "volume is 7 in range [0..15]\n"
        self.ctrl.conectar("192.168.1.50")
        self.assertTrue(esperar(lambda: self.ctrl.conectado))
        leido = []
        self.ctrl.leer_volumen(leido.append)
        self.assertTrue(esperar(lambda: leido == [(7, 0, 15)]))


class TestUtilidades(unittest.TestCase):
    def test_texto_escapado(self):
        self.assertEqual(tv_adb.comando_texto("hola mundo"), "input text 'hola%smundo'")
        self.assertEqual(tv_adb.comando_texto("it's & ok"), "input text 'it'\\''s%s&%sok'")

    def test_tecla(self):
        self.assertEqual(tv_adb.comando_tecla("home"), "input keyevent 3")
        self.assertEqual(tv_adb.comando_tecla("fuente"), "input keyevent 178")

    def test_carpeta_datos_usa_flet(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["FLET_APP_STORAGE_DATA"] = d
            try:
                self.assertEqual(tv_adb.carpeta_datos(), Path(d))
                cfg = tv_adb.Config(Path(d))
                cfg.guardar_ip("192.168.0.20")
                self.assertEqual(tv_adb.Config(Path(d)).ultima_ip, "192.168.0.20")
                tv_adb.cargar_firmador(Path(d))
                self.assertTrue((Path(d) / "adbkey").exists())
            finally:
                del os.environ["FLET_APP_STORAGE_DATA"]

    def test_redes(self):
        redes, _ = tv_adb.redes_a_escanear("192.168.5.")
        self.assertEqual(str(redes[0]), "192.168.5.0/24")

    def test_escaneo_encuentra_puerto(self):
        import socket
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        puerto = srv.getsockname()[1]
        try:
            import ipaddress
            r = tv_adb.escanear([ipaddress.IPv4Network("127.0.0.0/30")], puerto=puerto)
            self.assertEqual(r, ["127.0.0.1"])
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
