"""Instala "ADB al arrancar" en la TV por ADB y le concede el permiso.

Uso (desde la carpeta del repo, con la app del control CERRADA, porque la TV
sólo acepta una conexión ADB a la vez):

    python tv_helper/instalar_en_tv.py RUTA\\app-debug.apk [IP]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tv_adb  # noqa: E402
from adb_shell.adb_device import AdbDeviceTcp  # noqa: E402

PAQUETE = "com.sebasro.adbalarranque"
REMOTO = "/data/local/tmp/adb_al_arrancar.apk"


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    apk = Path(sys.argv[1])
    ip = sys.argv[2] if len(sys.argv) > 2 else (tv_adb.Config(tv_adb.carpeta_datos()).ultima_ip or "192.168.1.3")
    if not apk.is_file():
        sys.exit(f"No existe el archivo {apk}")

    d = AdbDeviceTcp(ip, tv_adb.ADB_PORT, default_transport_timeout_s=15)
    d.connect(rsa_keys=[tv_adb.cargar_firmador(tv_adb.carpeta_datos())], auth_timeout_s=30, read_timeout_s=15)
    try:
        def sh(cmd, t=60):
            out = (d.shell(cmd, timeout_s=t) or "").strip()
            print(f"$ {cmd}\n{out}")
            return out

        print(f"Copiando {apk.name} a la TV ({ip})…")
        d.push(str(apk), REMOTO)
        res = sh(f"pm install -r {REMOTO}", 120)
        if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in res or "signatures do not match" in res.lower():
            # Cada compilación de GitHub firma con otra llave de depuración
            sh(f"pm uninstall {PAQUETE}")
            res = sh(f"pm install {REMOTO}", 120)
        sh(f"rm {REMOTO}")
        if "Success" not in res:
            sys.exit("La instalación falló.")
        sh(f"pm grant {PAQUETE} android.permission.WRITE_SECURE_SETTINGS")
        # El grep de la TV (toybox) no entiende "\|": se usan varios -e
        permisos = sh(f"dumpsys package {PAQUETE} | grep -e versionName -e granted=")
        # Abrirla una vez: Android no entrega BOOT_COMPLETED a apps nunca abiertas
        sh(f"am start -n {PAQUETE}/.MainActivity")
        ok = "WRITE_SECURE_SETTINGS: granted=true" in permisos
        print("\nLISTO: permiso concedido ✓" if ok else "\nOJO: no se ve el permiso concedido; revisa la salida.")
    finally:
        d.close()


if __name__ == "__main__":
    main()
