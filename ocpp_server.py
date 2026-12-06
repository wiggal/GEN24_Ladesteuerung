#!/usr/bin/env python3
"""
ocpp_server.py 
Startet den OCPPManager FUNCTIONS/ocpp.py

OCPP-Server (kompatibel mit websockets >=12 und <=11)
Features:
 - WebSocket OCPP listener (WS port 8887)
 - HTTP-API (Port 8886) mit /list, /meter_values, /reset_counter
 - Interne DB-basierte Steuerung: apply_wallbox_settings(cp_id)
 - Automatische Sync nach BootNotification und periodisch (AUTO_SYNC_INTERVAL)
 - Sendet SetChargingProfile NUR wenn sich Werte ändern (Ampere ODER Phasen)
 - Führt Phasenumschaltung über ZWEI SetChargingProfile Calls durch (0A Limit -> Warten -> Ampere Limit + neue Phase)
 - Auffälliges ANSI-Farben-Logging (Console)
 - Stabilitäts-Guards für Phase Change (MIN_PHASE_DURATION_S) und Stop (MIN_CHARGE_DURATION_S)
 - **PV-Quellen-Guard**: Phasenumschaltung und Ladestopp (Limit 0A) erfolgen nur, 
   wenn die Steuerung aus dem PV-Überschuss-Modus (pv_mode 1 oder 2) stammt.
 - Logging beim Start /tmp/ocpp.log und Logrotation
 
 ==> Einstellungen in der Fronius-Wattpilot-APP
 Modus: Eco Mode AUS
 Einstellungen, Fahrzeug PHASENUMSCHALTUNG: Automatisch
 Internet, OCPP => aktiviert
 Füge SN (seriennummer) zur URL
 WS =< Host: IP:8887

"""

import asyncio
import os
import signal
import sys

# Arbeitsverzeichnis auf das Verzeichnis dieses Skripts setzen,
# damit relative Pfade (CONFIG/, FUNCTIONS/, *.sqlite) immer korrekt aufgelöst werden –
# unabhängig davon, aus welchem Verzeichnis das Skript gestartet wird.
# (identisches Verhalten wie EnergyController.py)
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from FUNCTIONS.ocpp import OCPPManager

PID_FILE = "/tmp/ocpp_server.pid"
LOG_FILE = "/tmp/ocpp.log"
LOG_MAX_BYTES = 3 * 1024 * 1024  # 3MB
LOG_BACKUP    = "/tmp/ocpp.log.1"

class RotatingStream:
    """
    Datei-Stream-Wrapper der bei print() automatisch rotiert.
    Sobald die Log-Datei > LOG_MAX_BYTES ist, wird sie nach ocpp.log.1
    kopiert und geleert (copytruncate – kein Neustart nötig).
    """
    def __init__(self, path: str):
        self.path = path
        self._f = open(path, "a", buffering=1, encoding="utf-8")

    def _rotate_if_needed(self):
        try:
            if os.path.getsize(self.path) > LOG_MAX_BYTES:
                self._f.flush()
                import shutil
                shutil.copy2(self.path, LOG_BACKUP)
                self._f.seek(0)
                self._f.truncate()
        except Exception:
            pass  # Rotation nie abstürzen lassen

    def write(self, data: str):
        self._rotate_if_needed()
        self._f.write(data)

    def flush(self):
        self._f.flush()

    def fileno(self):
        return self._f.fileno()

def setup_logging():
    """Leitet stdout/stderr auf den rotierenden Stream um."""
    stream = RotatingStream(LOG_FILE)
    sys.stdout = stream
    sys.stderr = stream

    # Externe Bibliotheken (websockets, urllib3) ebenfalls in die Log-Datei
    # umleiten und PING/PONG / HTTP-Connection-Spam auf WARNING-Level filtern
    import logging
    logging.basicConfig(stream=stream, level=logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

def read_pid():
    try:
        with open(PID_FILE) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None

def write_pid(pid=None):
    with open(PID_FILE, "w") as f:
        f.write(str(pid if pid is not None else os.getpid()))

def remove_pid():
    """PID-Datei nur entfernen, wenn sie die EIGENE PID enthält (eine gescheiterte Zweitinstanz
    darf die PID-Datei des laufenden Servers nicht löschen)."""
    if read_pid() == os.getpid():
        try:
            os.remove(PID_FILE)
        except OSError:
            pass

def find_other_instance_pid():
    """PID eines bereits laufenden ocpp_server.py (nicht dieser Prozess) oder None. Nutzt /proc (Linux)."""
    me = os.getpid()
    try:
        eintraege = os.listdir("/proc")
    except OSError:
        return None
    for name in eintraege:
        if not name.isdigit() or int(name) == me:
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        if args and b"python" in os.path.basename(args[0]) and any(a.endswith(b"ocpp_server.py") for a in args[1:]):
            return int(name)
    return None

def _handle_sigterm(signum, frame):
    # SIGTERM wie Strg+C behandeln, damit das finally unten (Freigabe der Hausakkusperre, PID-Datei) läuft
    raise KeyboardInterrupt

if __name__ == "__main__":
    # Läuft schon ein Server? Dann keinen zweiten starten und die PID-Datei bei Bedarf reparieren
    # (start_PythonScript.sh startet bei fehlender PID-Datei sonst bei jedem Cron-Lauf eine neue Instanz).
    andere_pid = find_other_instance_pid()
    if andere_pid is not None:
        if read_pid() != andere_pid:
            try:
                write_pid(andere_pid)
            except OSError:
                pass
        print(f"ocpp_server.py läuft bereits (PID {andere_pid}) - kein zweiter Start.")
        sys.exit(0)

    setup_logging()
    write_pid()
    signal.signal(signal.SIGTERM, _handle_sigterm)
    manager = None
    exit_code = 0
    try:
        manager = OCPPManager()
        asyncio.run(manager.start())
    except KeyboardInterrupt:
        print("Server wird beendet (KeyboardInterrupt/SIGTERM).")
    except Exception as e:
        import traceback
        print(f"Uncaught exception: {e}")
        traceback.print_exc()
        exit_code = 1
    finally:
        if manager is not None:
            manager.release_hausakku_sperre_on_exit()
        remove_pid()
    sys.exit(exit_code)
