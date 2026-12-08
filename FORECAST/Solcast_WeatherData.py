import sys
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.dirname(SCRIPT_DIR))

import requests
import json
import time
import calendar
from datetime import datetime, timedelta
import FUNCTIONS.functions
import FUNCTIONS.WeatherData

def _maskiere(text):
    """Entfernt API-Key und Resource-IDs (Site-IDs) aus Texten (URL, Fehlermeldungen, Debug), damit sie nicht im Log landen."""
    text = str(text)
    for geheim in ('api_key', 'resource_id', 'resource_id2'):
        try:
            wert = globals()[geheim]
            if wert and wert != 'kein':
                text = text.replace(str(wert), '***')
        except KeyError:
            pass
    return text


def _debug(text):
    """Alle Ausgaben mit DEBUG-Prefix, API-Key und Resource-IDs werden maskiert."""
    print("DEBUG " + _maskiere(text))


def _fetch_solcast(url, label, max_versuche=2, wartezeit=30):
    """
    Ruft eine Solcast-Forecast-URL ab.
    Bei 429 (Server überlastet) wird nach `wartezeit` Sekunden ein
    weiterer Versuch unternommen. Der Fehler wird erst zurückgegeben,
    wenn auch der letzte Versuch fehlschlägt.
    Rückgabe: (json_daten, None) bei Erfolg, (None, Fehlermeldung) bei Fehler.
    Die Fehlermeldung wird im Hauptteil in einer DEBUG-Zeile ausgegeben.
    """
    _debug("Wetter URL ("+label+"): "+url)
    for versuch in range(1, max_versuche + 1):
        try:
            apiResponse = requests.get(url, timeout=99.50)
            if apiResponse.status_code == 200:
                return dict(json.loads(apiResponse.text)), None
            body = _maskiere(apiResponse.text)[:200]
            if apiResponse.status_code == 429:
                if versuch < max_versuche:
                    _debug("WARNUNG 429: Limit verbraucht oder Solcast-Server überlastet ("+label+"), Versuch "+str(versuch)+"/"+str(max_versuche)+", Response Body: "+body+". Warte "+str(wartezeit)+"s und versuche es erneut...")
                    time.sleep(wartezeit)
                    continue
                return None, "429: Limit verbraucht oder Solcast-Server überlastet ("+label+") - auch nach "+str(max_versuche)+" Versuchen, Response Body: "+body
            return None, "Fehler "+str(apiResponse.status_code)+" von api.solcast.com.au ("+label+", keine forecasts-Daten), Response Body: "+body
        except requests.exceptions.Timeout:
            return None, "Timeout von api.solcast.com.au ("+label+")"
        except requests.exceptions.RequestException as e:
            return None, "Verbindungsfehler zu api.solcast.com.au ("+label+"): "+_maskiere(e)
        except (ValueError, TypeError):
            return None, "Ungültige Antwort von api.solcast.com.au ("+label+"), Response Body: "+_maskiere(apiResponse.text)[:200]
    return None, "Unbekannter Fehler ("+label+")"


def _sommerzeit_utc(zeit_utc_str, fmt):
    """1, wenn zum jeweiligen UTC-Zeitpunkt auf dem System Sommerzeit gilt, sonst 0.
    Pro Zeitstempel berechnet (nicht nur fuer 'heute'), damit Zeitumstellungstage stimmen."""
    ts = calendar.timegm(datetime.strptime(zeit_utc_str, fmt).timetuple())
    return 1 if time.localtime(ts).tm_isdst > 0 else 0


def _stundenwerte(forecasts, faktor, tage):
    """
    Bildet aus den 30-Minuten-Werten von Solcast Stundenwerte in Ortszeit.
    Der Zeitstempel H steht (wie die 'Produktion' in WeatherData.py) fuer die
    Zeit von H-30min bis H+30min. Gemittelt werden also die Werte mit
    period_end H:00 und H:30. Unvollstaendige Stunden werden ausgelassen.
    """
    fmt = "%Y-%m-%d %H:%M:%S"
    stunden = {}
    for wert in forecasts:
        ende = datetime.strptime(wert['period_end'][:19], "%Y-%m-%dT%H:%M:%S")
        stunden.setdefault(ende.replace(minute=0), {})[ende.minute] = wert['pv_estimate']

    ergebnis = {}
    for mitte_utc, werte in sorted(stunden.items()):
        if len(werte) != 2:
            continue
        utc = mitte_utc.strftime(fmt)
        lokal = (mitte_utc + timedelta(hours=Zeitzone + _sommerzeit_utc(utc, fmt))).strftime(fmt)
        if lokal[:10] in tage:
            ergebnis[lokal] = int(sum(werte.values()) / 2 * 1000 * faktor)
    return ergebnis


def loadLatestWeatherData(Quelle, Gewicht):
    # Varablen definieren
    dict_watts = {}
    SQL_watts = []
    heute = datetime.strftime(now, "%Y-%m-%d")
    morgen = datetime.strftime(now + timedelta(days=1), "%Y-%m-%d")



    try:
        url = 'https://api.solcast.com.au/rooftop_sites/{}/{}?format=json&api_key={}'.format(resource_id, 'forecasts', api_key)
        json_data1, fehler1 = _fetch_solcast(url, "String1")
        if json_data1 is None:
            return (None, fehler1)

        if Strings == 2:
            url = 'https://api.solcast.com.au/rooftop_sites/{}/{}?format=json&api_key={}'.format(resource_id2, 'forecasts', api_key)
            json_data2, fehler2 = _fetch_solcast(url, "String2")
            if json_data2 is None:
                return (None, fehler2)

        try:
            # wenn zuviele Zugriffe
            istda = json_data1['response_status']['error_code']
            return(dict_watts, json_data1)
        except (KeyError, TypeError):
            try:
                dict_watts = _stundenwerte(json_data1['forecasts'], KW_Faktor, (heute, morgen))
            except (KeyError, TypeError, ValueError):
                _debug("Keine Daten für String1 von solcast.com.au")

            if Strings == 2:
                try:
                    werte2 = _stundenwerte(json_data2['forecasts'], KW_Faktor2, (heute, morgen))
                    for key, value in werte2.items():
                        dict_watts[key] = dict_watts.get(key, 0) + value
                except (KeyError, TypeError, ValueError):
                    _debug("Keine Daten für String2 von solcast.com.au")

        #solcast_2.json Nun wieder nach Datum und Stunden sortieren
        dict_watts = dict(sorted(dict_watts.items()))

        # Daten für SQL erzeugen
        SQL_watts = []
        for key, value in dict_watts.items():
            if (value > 10):
                SQL_watts.append((key, Quelle, int(value), Gewicht, ''))

    except requests.exceptions.RequestException as error:
        return(None, _maskiere(error))

    return(SQL_watts, json_data1)


if __name__ == '__main__':
    basics = FUNCTIONS.functions.basics()
    config = basics.loadConfig(['default', 'weather'])
    ForecastCalcMethod = basics.getVarConf('env','ForecastCalcMethod','str')
    weatherdata = FUNCTIONS.WeatherData.WeatherData()
    # Benoetigte Variablen definieren und prüfen
    Strings = basics.getVarConf('pv.strings', 'anzahl', 'eval')
    Zeitzone = basics.getVarConf('solcast.com', 'Zeitzone', 'eval')
    offset_minuten = int(basics.getVarConf('solcast.com', 'offset_minuten', 'eval'))
    KW_Faktor = basics.getVarConf('solcast.com', 'KW_Faktor', 'eval')
    KW_Faktor2 = basics.getVarConf('solcast.com', 'KW_Faktor2', 'eval')
    api_key = basics.getVarConf('solcast.com', 'api_key', 'str')
    resource_id = basics.getVarConf('solcast.com', 'resource_id', 'str')
    resource_id2 = basics.getVarConf('solcast.com', 'resource_id2', 'str')
    Gewicht = basics.getVarConf('solcast.com','Gewicht','eval')
    Quelle = 'solcast.com'
    
    format = "%H:%M:%S"    
    now = datetime.now()    
    
    data_all = loadLatestWeatherData(Quelle, Gewicht)
    data = data_all[0]
    data_err = data_all[1]
    if isinstance(data, list):
        weatherdata.storeWeatherData_SQL(data, Quelle, Gewicht, '', offset_minuten)
        # Ergebnis mit ForecastCalcMethod berechnen und in DB speichern
        weatherdata.store_forecast_result()
        print(f'{Quelle} OK: Prognosedaten und Ergebnisse ({ForecastCalcMethod}) {now.strftime(format)} gespeichert.\n')
    else:
        _debug("Fehler bei Datenanforderung " + Quelle + ": " + _maskiere(data_err)[:200])
        sys.exit(1)
