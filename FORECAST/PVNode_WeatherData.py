import sys
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.dirname(SCRIPT_DIR))

import requests
import sqlite3
import time
from datetime import datetime, timedelta
import FUNCTIONS.functions
import FUNCTIONS.WeatherData


def _maskiere(text):
    """Entfernt API-Key und Site-ID aus Texten (Fehlermeldungen, Debug), damit sie nicht im Log landen."""
    text = str(text)
    for geheim in ('api_key', 'site_id'):
        try:
            wert = globals()[geheim]
            if wert:
                text = text.replace(str(wert), '***')
        except KeyError:
            pass
    return text


def _debug(text):
    """DEBUG-Ausgabe, API-Key und Site-ID werden maskiert."""
    print("DEBUG " + _maskiere(text))


def _fetch_pvnode(max_versuche=2, wartezeit=30):
    """
    Ruft den Forecast von pvnode ab, bei 429 mit einem weiteren Versuch.
    Rueckgabe: (json_daten, None) bei Erfolg, (None, Fehlermeldung) bei Fehler.
    """
    url = "https://api.pvnode.com/v2/forecast/{}".format(site_id)
    headers = {"Authorization": "Bearer " + api_key, "Accept": "application/json"}
    _debug("Wetter URL: " + url)
    for versuch in range(1, max_versuche + 1):
        try:
            antwort = requests.get(url, headers=headers, timeout=30)
            if antwort.status_code == 200:
                return antwort.json(), None
            if antwort.status_code == 429 and versuch < max_versuche:
                _debug("WARNUNG 429 von pvnode.com, Response Body: " + antwort.text[:200] + ", warte " + str(wartezeit) + "s ...")
                time.sleep(wartezeit)
                continue
            return None, "Fehler " + str(antwort.status_code) + " von pvnode.com, Response Body: " + antwort.text[:200]
        except requests.exceptions.RequestException as e:
            return None, "Verbindungsfehler zu pvnode.com: " + _maskiere(e)
        except ValueError:
            return None, "Ungueltige Antwort von pvnode.com, Response Body: " + antwort.text[:200]
    return None, "Unbekannter Fehler"


def _stundenwerte(values):
    """
    Bildet aus den 15-Minuten-Werten (Watt, Ortszeit, Zeitstempel = Beginn des
    Intervalls) Stundenwerte. Der Zeitstempel H steht fuer H-30min bis H+30min,
    gemittelt werden also (H-1):30, (H-1):45, H:00 und H:15.
    Unvollstaendige Stunden werden ausgelassen.
    """
    stunden = {}
    for wert in values:
        if wert.get('pv_power') is None:
            continue
        beginn = datetime.strptime(wert['timestamp'][:19], "%Y-%m-%dT%H:%M:%S")
        mitte = (beginn + timedelta(minutes=30)).replace(minute=0)
        stunden.setdefault(mitte, {})[beginn.minute] = wert['pv_power']

    return {mitte: int(sum(w.values()) / 4)
            for mitte, w in sorted(stunden.items()) if len(w) == 4}


def loadLatestWeatherData(Quelle, Gewicht):
    """Rueckgabe: (SQL_Daten, Zeitpunkte_ohne_Ertrag) oder (None, Fehlermeldung)."""
    json_data, fehler = _fetch_pvnode()
    if json_data is None:
        return None, fehler

    try:
        werte = _stundenwerte(json_data['values'])
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return None, "Unerwartetes Datenformat von pvnode.com: " + str(e) + ", Daten: " + str(json_data)[:200]

    # Vergangene Stunden nicht nachtraeglich ueberschreiben
    ab = now.replace(minute=0, second=0, microsecond=0)
    SQL_watts = []
    ohne_ertrag = []
    for zeit, watt in werte.items():
        if zeit < ab:
            continue
        key = zeit.strftime("%Y-%m-%d %H:%M:%S")
        if watt > 10:
            SQL_watts.append((key, Quelle, watt, Gewicht, ''))
        else:
            ohne_ertrag.append((key, Quelle))

    if not SQL_watts and not ohne_ertrag:
        return None, "Keine aktuellen Daten von pvnode.com"
    return SQL_watts, ohne_ertrag


def loesche_veraltete(zeilen):
    """Entfernt alte Werte fuer Stunden, die jetzt ohne Ertrag prognostiziert sind."""
    if not os.path.exists('weatherData.sqlite'):
        return
    verbindung = sqlite3.connect('weatherData.sqlite')
    try:
        with verbindung:
            verbindung.executemany(
                "DELETE FROM weatherData WHERE Zeitpunkt = ? AND Quelle = ?", zeilen)
    finally:
        verbindung.close()


if __name__ == '__main__':
    basics = FUNCTIONS.functions.basics()
    config = basics.loadConfig(['default', 'weather'])
    ForecastCalcMethod = basics.getVarConf('env', 'ForecastCalcMethod', 'str')
    weatherdata = FUNCTIONS.WeatherData.WeatherData()
    # Benoetigte Variablen
    api_key = basics.getVarConf('pvnode.com', 'api_key', 'str')
    site_id = basics.getVarConf('pvnode.com', 'site_id', 'str')
    Gewicht = basics.getVarConf('pvnode.com', 'Gewicht', 'eval')
    offset_minuten = int(basics.getVarConf('pvnode.com', 'offset_minuten', 'eval'))
    Quelle = 'pvnode.com'

    now = datetime.now()

    data, zusatz = loadLatestWeatherData(Quelle, Gewicht)
    if isinstance(data, list):
        weatherdata.storeWeatherData_SQL(data, Quelle, Gewicht, '', offset_minuten)
        loesche_veraltete(zusatz)
        # Ergebnis mit ForecastCalcMethod berechnen und in DB speichern
        weatherdata.store_forecast_result()
        print(f'{Quelle} OK: Prognosedaten und Ergebnisse ({ForecastCalcMethod}) {now.strftime("%H:%M:%S")} gespeichert.\n')
    else:
        _debug("Fehler bei Datenanforderung " + Quelle + ": " + str(zusatz))
        sys.exit(1)
