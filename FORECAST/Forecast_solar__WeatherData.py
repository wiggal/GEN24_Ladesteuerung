import sys
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.dirname(SCRIPT_DIR))

from datetime import datetime
import requests
import json
import FUNCTIONS.functions
import FUNCTIONS.WeatherData

def loadLatestWeatherData(Quelle, Gewicht):
    api_key = basics.getVarConf('forecast.solar','api_key','str')
    forecastactual = basics.getVarConf('forecast.solar','forecastactual','str')
    forecastdamping = basics.getVarConf('forecast.solar','forecastdamping','str')
    api_pers_plus = basics.getVarConf('forecast.solar','api_pers_plus','str')
    horizon = basics.getVarConf('pv.strings','horizon','str')
    lat = basics.getVarConf('pv.strings','lat','eval')
    lon = basics.getVarConf('pv.strings','lon','eval')
    dec = basics.getVarConf('pv.strings','dec','eval')
    az = basics.getVarConf('pv.strings','az','eval')
    kwp = basics.getVarConf('pv.strings','wp','eval') / 1000
    anzahl_strings = basics.getVarConf('pv.strings','anzahl','eval')
    anzahl_cfg = anzahl_strings   # konfigurierte Stringanzahl (anzahl_strings wird unten evtl. auf 1 gesetzt)
    # String 2 nur lesen, wenn er konfiguriert ist (sonst kann wp2/1000 bei fehlendem Eintrag abstuerzen)
    if anzahl_cfg == 2:
        horizon2 = basics.getVarConf('pv.strings','horizon2','str')
        dec2 = basics.getVarConf('pv.strings','dec2','eval')
        az2 = basics.getVarConf('pv.strings','az2','eval')
        kwp2 = basics.getVarConf('pv.strings','wp2','eval') / 1000
    else:
        horizon2 = dec2 = az2 = kwp2 = None

    # API-Key (steht bei Personal-Abos im Pfad der URL) nicht im Log ausgeben
    def maske(text):
        text = str(text)
        return text.replace(api_key, '***') if api_key not in ('kein', '') else text

    # Alle Ausgaben mit DEBUG-Prefix, API-Key wird maskiert
    def debug(text):
        print("DEBUG " + maske(text))

    # Unterscheidung zwischen Free, Personal und Personal Plus
    url_anfang ='https://api.forecast.solar'
    url = url_anfang+'/estimate/watts/{}/{}/{}/{}/{}'.format(lat, lon, dec, az, kwp)
    url2 = url_anfang+'/estimate/watts/{}/{}/{}/{}/{}'.format(lat, lon, dec2, az2, kwp2)
    if api_key != 'kein':
        url_anfang = 'https://api.forecast.solar/'+api_key
        url = url_anfang+'/estimate/watts/{}/{}/{}/{}/{}'.format(lat, lon, dec, az, kwp)
        url2 = url_anfang+'/estimate/watts/{}/{}/{}/{}/{}'.format(lat, lon, dec2, az2, kwp2)
        if anzahl_strings == 2 and api_pers_plus == 'ja':
            url = url_anfang+'/estimate/watts/{}/{}/{}/{}/{}/{}/{}/{}'.format(lat, lon, dec, az, kwp, dec2, az2, kwp2)
            anzahl_strings = 1

    # resolution auf 60 Minuten, horizon und damping an die URL anhängen:
    if api_key != 'kein' and api_pers_plus == 'ja' and anzahl_cfg == 2:
        # hier gibt es nur noch eine URL zu veraendern
        url = url+'?resolution=60&horizon1={}&horizon2={}&damping={}'.format(horizon, horizon2, forecastdamping)
    else:
        # hier muessen beide URLs angepasst werden
        url = url+'?resolution=60&horizon={}&damping={}'.format(horizon, forecastdamping)
        url2 = url2+'?resolution=60&horizon={}&damping={}'.format(horizon2, forecastdamping)

    # actual nur wenn ein API key vorhanden ist
    # Achtung: wenn durch eine Personal Subscription ein API Key vorhanden ist, aber keine Personal _PLUS_ Subscription, 
    # kann actual nicht bei beiden Abfragen genutzt werden, sonst verfälscht es die Werte, daher immer nur bei der ersten URL
    # diese Behandlung deckt auch Personal Plus API Kunden ab, da dann nur noch eine URL aufgerufen wird, url2 wird dort ignoriert
    if api_key != 'kein' and forecastactual == 'ja':
        currentDayProduction = weatherdata.getSQLcurrentDayProduction('PV_Daten.sqlite')
        url = url+'&actual=' +"{:.1f}".format(currentDayProduction)

    try:
        try:
            debug("Wetter URL: "+url)
            apiResponse = requests.get(url, timeout=52.50)
            if apiResponse.status_code == 200:
                json_data1 = dict(json.loads(apiResponse.text))
            else:
                debug("Fehler "+str(apiResponse.status_code)+" von api.forecast.solar (keine forecasts-Daten), Response Body: "+apiResponse.text[:200])
                sys.exit(1)
        except requests.exceptions.Timeout:
            debug("Timeout von api.forecast.solar")
            sys.exit(1)
        except requests.exceptions.RequestException as e:
            debug("Verbindungsfehler zu api.forecast.solar: "+str(e))
            sys.exit(1)
        except (ValueError, TypeError):
            debug("Ungültige Antwort von api.forecast.solar, Response Body: "+apiResponse.text[:200])
            sys.exit(1)

        if not isinstance(json_data1.get('result'), dict):
            debug("Unerwartete Antwort von api.forecast.solar (kein 'result'): "+str(json_data1)[:200])
            sys.exit(1)
        dict_watts = {}
        if isinstance(json_data1['result'], dict):
            dict_watts = {}
            for key, value in json_data1.get('result',{}).items():
                dict_watts[key]=value

        # Hier werden fuer ein evtl. zweites Feld mit anderer Ausrichtung die Prognosewerte eingearbeitet
        # Koordinaten müssen gleich sein, wegen zeitgleichem Sonnenauf- bzw. untergang 
        if anzahl_strings == 2:
            dict_watts = {}

            try:
                debug("Wetter URL2: "+url2)
                apiResponse2 = requests.get(url2, timeout=52.50)
                if apiResponse2.status_code == 200:
                    json_data2 = dict(json.loads(apiResponse2.text))
                else:
                    debug("Fehler "+str(apiResponse2.status_code)+" von api.forecast.solar (keine forecasts-Daten String 2), Response Body: "+apiResponse2.text[:200])
                    sys.exit(1)
            except requests.exceptions.Timeout:
                debug("Timeout von api.forecast.solar (String 2)")
                sys.exit(1)
            except requests.exceptions.RequestException as e:
                debug("Fehler bei String 2 von api.forecast.solar: "+str(e))
                sys.exit(1)
            except (ValueError, TypeError):
                debug("Ungültige Antwort (String 2) von api.forecast.solar, Response Body: "+apiResponse2.text[:200])
                sys.exit(1)

            if not isinstance(json_data2.get('result'), dict):
                debug("Unerwartete Antwort von api.forecast.solar (String 2, kein 'result'): "+str(json_data2)[:200])
                sys.exit(1)
            if isinstance(json_data1['result'], dict):
                for key, value in json_data1.get('result',{}).items():
                    dict_watts[key]=value
                for key, value in json_data2.get('result',{}).items():
                    if( key in dict_watts):
                        dict_watts[key]=dict_watts[key]+value

        # Daten für SQL erzeugen
        SQL_watts = []
        for key, value in dict_watts.items():
            if (value > 10):
                SQL_watts.append((key, Quelle, value, Gewicht, ''))

        return(SQL_watts)
    except OSError as e:
        debug("Fehler bei der Abfrage von api.forecast.solar: "+str(e))
        sys.exit(1)
        
    
if __name__ == '__main__':
    basics = FUNCTIONS.functions.basics()
    weatherdata = FUNCTIONS.WeatherData.WeatherData()
    config = basics.loadConfig(['default', 'weather'])
    offset_minuten = basics.getVarConf('forecast.solar','offset_minuten','eval')
    ForecastCalcMethod = basics.getVarConf('env','ForecastCalcMethod','str')
    Gewicht = basics.getVarConf('forecast.solar','Gewicht','eval')
    Quelle = 'forecast.solar'
    
    format = "%H:%M:%S"    
    now = datetime.now()    
    data = loadLatestWeatherData(Quelle, Gewicht)
    if isinstance(data, list):
        weatherdata.storeWeatherData_SQL(data, Quelle, Gewicht, '', offset_minuten)
        # Ergebnis mit ForecastCalcMethod berechnen und in DB speichern
        weatherdata.store_forecast_result()
        print(f'{Quelle} OK: Prognosedaten und Ergebnisse ({ForecastCalcMethod}) {now.strftime(format)} gespeichert.\n')
    else:
        print("DEBUG Fehler bei Datenanforderung "+Quelle+": "+str(data))
        sys.exit(1)
