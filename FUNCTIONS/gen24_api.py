import FUNCTIONS.functions
import FUNCTIONS.SQLall
import FUNCTIONS.byd_status
import requests
import json
import re
import sqlite3

# Timeout in Sekunden für Abfragen der WR-/Wallbox-APIs, sonst kann ein hängender WR das Skript blockieren
HTTP_TIMEOUT = 10
        
basics = FUNCTIONS.functions.basics()
sqlall = FUNCTIONS.SQLall.sqlall()
byd = FUNCTIONS.byd_status.BYD_Status()

class InverterApi:
    def __init__(self):
        self.dummy = 'dummmy'

    def extract_API_values(self, obj, key_patterns):
        if isinstance(key_patterns, tuple):
            key_patterns = [key_patterns]

        results = {}
        aggregates = {}
        agg_configs = {} 
        
        # 1. Aggregationen vorbereiten (nur wenn mode ein String ist)
        for entry in key_patterns:
            pattern, mode, *maybe = entry
            if isinstance(mode, str):
                clean_p = re.sub(r'\[.*?\]|\(.*?\)', '', pattern).strip('_')
                agg_name = f"{mode.upper()}_{re.sub(r'[^A-Za-z0-9_]', '_', clean_p)}"
                
                initial_val = 0.0
                if mode == "max": initial_val = float('-inf')
                elif mode == "min": initial_val = float('inf')
                
                aggregates[agg_name] = initial_val
                agg_configs[pattern] = (mode, agg_name)

        def recurse(o, inherited_attrs=None, inherited_label=None):
            if isinstance(o, dict):
                attrs = o.get("attributes")
                if not isinstance(attrs, dict): attrs = {}   # null/Liste/Text in attributes ignorieren
                local_label = o.get("label") or attrs.get("label")
                active_label = local_label if local_label else inherited_label
                
                active_attrs = inherited_attrs.copy() if inherited_attrs else {}
                active_attrs.update(attrs)

                for k, v in o.items():
                    # Pattern-Matching
                    for entry in key_patterns:
                        pattern, mode, *maybe = entry
                        if re.fullmatch(pattern, k):
                            # Bedingungs-Check
                            condition = maybe[0] if maybe else None
                            if condition:
                                c_type, c_val = condition
                                if c_type == "label" and active_label != c_val: continue
                                if c_type != "label" and active_attrs.get(c_type) != c_val: continue

                            if isinstance(mode, str):
                                # AGGREGATION
                                m_type, name = agg_configs[pattern]
                                try:
                                    val = float(v)
                                    if m_type == "sum": aggregates[name] += val
                                    elif m_type == "max": aggregates[name] = max(aggregates[name], val)
                                    elif m_type == "min": aggregates[name] = min(aggregates[name], val)
                                except (ValueError, TypeError): pass
                            elif k not in results:
                                # EINZELWERT (mode ist False)
                                results[k] = v

                    if isinstance(v, (dict, list)):
                        recurse(v, active_attrs, active_label)

            elif isinstance(o, list):
                for item in o: recurse(item, inherited_attrs, inherited_label)

        recurse(obj)
        
        # Unendliche Werte korrigieren und Aggregationen mergen
        for name, val in aggregates.items():
            if val in (float('-inf'), float('inf')): val = 0.0
            results[name] = val
                
        return results

    # API-Werte lesen unabhängig von den Node-Nummern
    # Die maximalen Voltwert nur lesen wenn readvolt=1, aktuell in EnergyController.py
    # Bei fehlendem API-Wert: ausführliche Fehlerausgabe inkl. Pushmeldung nur mit show_error=True, sonst Kurzmeldung
    def get_API(self, readvolt=0, show_error=False):
        # Hier zum Testen, lesen aus readable.json True setzen.  #entWIGGlung
        test_aus_file = False
        if test_aus_file:
            # Lokale Datei öffnen und JSON laden
            with open("readable.json", "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            IP = basics.getVarConf('inverter','hostNameOrIp','str')
            gen24url = "http://"+IP+"/components/readable"
            url = requests.get(gen24url, timeout=HTTP_TIMEOUT)
            url.raise_for_status()
            data = json.loads(url.text)
        API = {}
        # relevante API-Schlüssel definieren: 
        # schluessel [1-3] bei mehrfachschlussel, "sum" für Summenbildung
        # als Aggregation kann "sum", "max" oder "min" angegeben werden
        # ("label", "<primary>") = attributes.key, Value zur Identifizierung des SM am Stromzähler, bei mehreren SM
        GEN24_API_schluessel = [
            ("nameplate", False),                                                           #BYD
            ("BAT_VALUE_STATE_OF_HEALTH_RELATIVE_U16", False),                              #BYD
            ("BAT_VALUE_STATE_OF_CHARGE_RELATIVE_(U16|F32)", False),                        #BYD  Nur vorhanden, wenn Akku an/standby
            ("SMARTMETER_POWERACTIVE_MEAN_SUM_F64", False, ("label", "<primary>")),         #SM <primary>
            ("SMARTMETER_ENERGYACTIVE_CONSUMED_SUM_F64", False, ("label", "<primary>")),    #SM <primary>
            ("SMARTMETER_ENERGYACTIVE_PRODUCED_SUM_F64", False, ("label", "<primary>")),    #SM <primary>
            ("BAT_POWERACTIVE_MEAN_F32", False),                                            #WR   Nur vorhanden, wenn Akku an/standby
            ("BAT_ENERGYACTIVE_ACTIVECHARGE_SUM_01_U64", False),                            #WR
            ("BAT_ENERGYACTIVE_ACTIVEDISCHARGE_SUM_01_U64", False),                         #WR
            ("OHMPILOT_ENERGYACTIVE_CONSUMED_SUM_F64", False),                              #Ohmpilot
            ("PV_POWERACTIVE_MEAN_0[1-2]_F32", "sum"),                                       #WR
            ("ACBRIDGE_ENERGYACTIVE_PRODUCED_SUM_0[1-3]_U64", "sum"),                        #WR
            ("PV_ENERGYACTIVE_ACTIVE_SUM_0[1-2]_U64", "sum"),                                #WR
            ("ACBRIDGE_ENERGYACTIVE_ACTIVECONSUMED_SUM_0[1-3]_U64", "sum"),                  #WR
            ("PS2.rev-sw", False)                                                           #WR
        ]
        API_result = self.extract_API_values(data, GEN24_API_schluessel)

        # Hier Schluessel, die nicht zwingend vorhanden sein müssen
        try:
            API['Ohmpilot']  =  int(API_result['OHMPILOT_ENERGYACTIVE_CONSUMED_SUM_F64']/3600)
        except (KeyError, ValueError, TypeError):
            API['Ohmpilot']  =  None

        try:
            API['Version'] = API_result['PS2.rev-sw']
            # Benötigte Werte mit den geholten API-Werten errechnen und API zuweisen
            # Aktuelle Werte für Prognoseberechung
            # Folgende Werte sind nur vorhanden, wenn Akku an/standby
            try:
                # 1. Versuch: F32 (ab FW 1.39.5-1)
                API['BattStatusProz'] = round(API_result['BAT_VALUE_STATE_OF_CHARGE_RELATIVE_F32'], 1)
            except KeyError:
                try:
                    # 2. Versuch: U16 (bis FW 1.39.5-1)
                    API['BattStatusProz'] = round(API_result['BAT_VALUE_STATE_OF_CHARGE_RELATIVE_U16'], 1)
                except KeyError:
                    # 3. Fallback, wenn Akku komplett offline
                    API['BattStatusProz'] = 5
                    print("*********** Batterie ist evtl. offline, aktueller Ladestand wird auf 5% gesetzt!!! *********")

            try:
                API['aktuelleBatteriePower'] = int(API_result['BAT_POWERACTIVE_MEAN_F32'])
            except (KeyError, ValueError, TypeError):
                API['aktuelleBatteriePower'] = 0
                print("*********** Batterie ist evtl. offline, aktuelle BatteriePower wird auf 0 gesetzt!!! *********")
            attributes_nameplate = json.loads(API_result['nameplate'])
            # Batterikapazität / Zustand der Batterie
            API['BattganzeKapazWatt'] = int(attributes_nameplate['capacity_wh'] * API_result['BAT_VALUE_STATE_OF_HEALTH_RELATIVE_U16']/100)
            API['BattganzeLadeKapazWatt'] = attributes_nameplate['max_power_charge_w']
            API['udc_mittel'] = int((attributes_nameplate['max_udc'] + attributes_nameplate['min_udc'])/2)
            API['BattKapaWatt_akt'] = int((100 - API['BattStatusProz'])/100 * API['BattganzeKapazWatt']) 
            API['aktuelleEinspeisung'] = int(API_result['SMARTMETER_POWERACTIVE_MEAN_SUM_F64'])
            API['aktuellePVProduktion'] = int(API_result['SUM_PV_POWERACTIVE_MEAN_0_F32'])
            # Zählerstände fürs Logging
            API['AC_Produktion'] =  int(API_result['SUM_ACBRIDGE_ENERGYACTIVE_PRODUCED_SUM_0_U64']/3600)
            API['DC_Produktion'] =  int(API_result['SUM_PV_ENERGYACTIVE_ACTIVE_SUM_0_U64']/3600)
            API['AC_to_DC']      =  int(API_result['SUM_ACBRIDGE_ENERGYACTIVE_ACTIVECONSUMED_SUM_0_U64']/3600)
            API['Batterie_IN']   =  int(API_result['BAT_ENERGYACTIVE_ACTIVECHARGE_SUM_01_U64']/3600)
            API['Batterie_OUT']  =  int(API_result['BAT_ENERGYACTIVE_ACTIVEDISCHARGE_SUM_01_U64']/3600)
            API['Netzverbrauch'] =  int(API_result['SMARTMETER_ENERGYACTIVE_CONSUMED_SUM_F64'])
            API['Einspeisung']   =  int(API_result['SMARTMETER_ENERGYACTIVE_PRODUCED_SUM_F64'])
        except Exception as e:
            if show_error:
                print("\nERROR: Ein API-Wert konnte nicht gelesen werden, bitte prüfen!")
                print("Fehlerursache:", e)
                print("\nAPI_URL zur Fehlersuche: ", gen24url)
                print("\nBenötigte Werte:\n", GEN24_API_schluessel)
                print("\nVorhandene Werte:\n", API_result)
                # Wenn Pushmeldung aktiviert und Daten geschrieben an Dienst schicken
                ERROR_Push_Message_EIN = basics.getVarConf('messaging','ERROR_Push_Message_EIN','eval')
                if (ERROR_Push_Message_EIN == 1):
                    basics.sendPush('Anlage prüfen', 'ERROR: API-Wert fehlt', 'warning')
            else:
                print(f"ABBRUCH: API-Wert {e} vom GEN24 nicht lesbar ({gen24url}). Programm wird beendet.")
            exit(1)

        # Zellspannung von BYD oder Reserva lesen
        API['maxvolt'] = 0
        # Ob die Zellspannung gelesen werden soll, entscheidet der Aufrufer über readvolt
        # (EnergyController kennt den evtl. per WebUI überschriebenen Wert von Akkuschonung,
        #  die ini-Datei allein reicht dafür nicht)
        if(readvolt == 1):
            akkuIP = basics.getVarConf('inverter','akkuIP','str')
            if (akkuIP == "reserva"):
                print("#### Reserva: Akkuschonung mit MaxVolt noch nicht getestet!!!")  #entWIGGlung
                API_result = self.extract_API_values(data, [("BATMODULE_VOLTAGE_CELL_MAX_F32", "max")])
                API['maxvolt']   =  round(float(API_result['MAX_BATMODULE_VOLTAGE_CELL_MAX_F32']),3)
            else:
                API['maxvolt'] = byd.read(akkuIP, 8080)

        # Daten von weiteren GEN24 lesen
        IP_weitere_Gen24 = basics.getVarConf('inverter','IP_weitere_Gen24','str')
        if(IP_weitere_Gen24 != 'no'):
            IP_weitere_Gen24 = IP_weitere_Gen24.replace(" ", "")
            IP_weitere_Gen24 = IP_weitere_Gen24.split(",")
            for weitereIP in IP_weitere_Gen24:
                try:
                    gen24url = "http://"+weitereIP+"/components/readable"
                    url = requests.get(gen24url, timeout=HTTP_TIMEOUT)
                    url.raise_for_status()
                    data2 = json.loads(url.text)
                    API_result = self.extract_API_values(data2, GEN24_API_schluessel)
                    # Erst alle Werte lesen, dann addieren (sonst bleibt bei fehlendem Wert ein Teil schon addiert)
                    add_PV     = int(API_result['SUM_PV_POWERACTIVE_MEAN_0_F32'])
                    add_AC     = int(API_result['SUM_ACBRIDGE_ENERGYACTIVE_PRODUCED_SUM_0_U64']/3600)
                    add_DC     = int(API_result['SUM_PV_ENERGYACTIVE_ACTIVE_SUM_0_U64']/3600)
                    add_AC_DC  = int(API_result['SUM_ACBRIDGE_ENERGYACTIVE_ACTIVECONSUMED_SUM_0_U64']/3600)
                    API['aktuellePVProduktion'] += add_PV
                    API['AC_Produktion']        += add_AC
                    API['DC_Produktion']        += add_DC
                    API['AC_to_DC']             += add_AC_DC
                except Exception as e:
                    print("API von WR", weitereIP, "nicht erreichbar, oder fehlerhaft")
                    print("API_URL zur Fehlersuche: ", gen24url)
                    print("Fehlerursache:", e)

        # Daten von Symos lesen und addieren
        IP_weitere_Symo = basics.getVarConf('inverter','IP_weitere_Symo','str')
        if(IP_weitere_Symo != 'no'):
            IP_weitere_Symo = IP_weitere_Symo.replace(" ", "")
            IP_weitere_Symo = IP_weitere_Symo.split(",")
            SYMO_API_schluessel = [
                ("PowerReal_PAC_Sum", False),
                ("EnergyReal_WAC_Sum_EverSince", False)
            ]
            API_Sym = {}
            API_Sym['aktuellePVProduktion'] = 0
            API_Sym['AC_Produktion'] = 0
            API_Sym['DC_Produktion'] = 0
            for weitereIP in IP_weitere_Symo:
                try:
                    symo_url = "http://"+weitereIP+"/components/readable"
                    url = requests.get(symo_url, timeout=2)
                    data_Sy = json.loads(url.text)
                    API_result = self.extract_API_values(data_Sy, SYMO_API_schluessel)
                    # Benötigte Werte mit den geholten API-Werten API zuweisen (fehlende Werte oder None abgesichert)
                    API_Sym['aktuellePVProduktion'] += int(API_result.get('PowerReal_PAC_Sum') or 0)
                    API_Sym['AC_Produktion']        += int(API_result.get('EnergyReal_WAC_Sum_EverSince') or 0)
                    API_Sym['DC_Produktion']        += int(API_result.get('EnergyReal_WAC_Sum_EverSince') or 0)
                except Exception as e:
                    print("\nAPI von Symo-WR ", weitereIP, " nicht verfügbar, Ersatz-AC-Wert loggen!")
                    print("Fehlerursache:", e)
                    print("\nAPI_URL zur Fehlersuche: ", symo_url)
                    API['aktuellePVProduktion'] += 0
                    try:
                        Produktion_MAX_DB = sqlall.getSQLlastProduktion('PV_Daten.sqlite')
                    except sqlite3.Error as db_error:
                        # DB oder Tabelle noch nicht vorhanden (z.B. erster Start)
                        print("Letzte Produktionswerte aus PV_Daten.sqlite nicht lesbar:", db_error)
                        Produktion_MAX_DB = (0, 0)
                    # Leere DB liefert None, dann mit 0 rechnen statt mit TypeError abzustürzen
                    DB_AC = Produktion_MAX_DB[0] or 0
                    DB_DC = Produktion_MAX_DB[1] or 0
                    Offline_AC_DIFF = ((DB_DC - DB_AC) - (API['DC_Produktion'] - API['AC_Produktion']))
                    print("Offline_AC_DIFF: ", Offline_AC_DIFF)
                    if(Offline_AC_DIFF < 0): Offline_AC_DIFF = 0
                    print("Offline_AC_DIFF nicht kleiner 0: ", Offline_AC_DIFF, "\n")
                    Offline_AC = (DB_AC + Offline_AC_DIFF)
                    API['AC_Produktion'] = Offline_AC
                    API['DC_Produktion'] = DB_DC
                    return(API)

            API['aktuellePVProduktion'] += API_Sym['aktuellePVProduktion']
            API['AC_Produktion'] += API_Sym['AC_Produktion']
            API['DC_Produktion'] += API_Sym['DC_Produktion']


        # Hier individuelles Skript Fremd_API_priv.py aus ADDONS aufrufen und Werte addieren
        import traceback
        try:
            import ADDONS.Fremd_API_priv
            # mit data werden die API-Daten des erste GEN24 übergeben
            API_ADDDON = ADDONS.Fremd_API_priv.get_API(data)
            for key in API:
                # None-Werte (z.B. Ohmpilot nicht vorhanden) nicht addieren
                if key in API_ADDDON and API[key] is not None and API_ADDDON[key] is not None:
                    API[key] += API_ADDDON[key]
        except ModuleNotFoundError:
            # Wenn Modul/Datei fehlt still ignorieren
            pass
        except Exception:
            # Alle anderen Fehler mit Traceback zur Fehlersuche ausgeben
            print("\nERROR: Folgender Fehler ist in ADDONS.Fremd_API_priv.py aufgetreten!!")
            traceback.print_exc()
            print("\n")

        return(API)

    # Gesamt-Zählerstand (lebenslange geladene Energie) der Wattpilot-Wallbox über die
    # HTTP-API von ocpp.py abrufen, in Wh. Host/Port analog zum PHP-Frontend serverseitig
    # fest auf localhost:8886 (siehe $API im PHP-UI).
    # charge_point_id wird – ebenfalls analog zum PHP-Frontend (siehe $connected_list /
    # $selected_charge_point_id in 3_tab_wallbox.php) – dynamisch über /list ermittelt,
    # da es dafür keinen festen Config-Wert gibt. Optional kann eine bestimmte cp_id
    # übergeben werden, falls mehrere Wallboxen verbunden sind.
    #
    # ocpp.py liefert total_meter_wh nur, solange (a) ein Charge Point verbunden ist und
    # (b) mind. eine MeterValues-Nachricht mit Energiewert einging (z.B. während einer
    # laufenden Ladung). Ist beides nicht der Fall, wird – analog zum bestehenden
    # Produktion_MAX_DB-Fallback weiter oben – der bisher höchste in PV_Daten.sqlite
    # gespeicherte Wallbox-Wert (ebenfalls in Wh) als letzter bekannter Zählerstand
    # zurückgegeben, statt None bzw. 0 zu liefern.
    def get_wallbox_total_meter_wh(self, cp_id=None):
        wallbox_api = "http://localhost:8886"
        total_meter_wh = None

        if not cp_id:
            try:
                list_json = requests.get(wallbox_api + "/list", timeout=3).text
                connected_list = json.loads(list_json).get('connected', [])
                cp_id = connected_list[0] if connected_list else None
            except Exception:
                #print("*********** Wallbox-API (/list) nicht erreichbar oder fehlerhaft! *********")
                #print("Fehlerursache:", e)
                pass

        if cp_id:
            try:
                wallbox_url = wallbox_api + "/meter_values"
                resp = requests.get(wallbox_url, params={"charge_point_id": cp_id}, timeout=3)
                data = json.loads(resp.text)
                total_meter_wh = data.get('total_meter_wh')
            except Exception:
                #print("*********** Wallbox-API (Gesamt-Zählerstand) nicht erreichbar oder fehlerhaft! *********")
                #print("Fehlerursache:", e)
                #print("API_URL zur Fehlersuche: ", wallbox_url)
                pass

        # Ungültiger Zählerwert darf den Programmlauf nicht abbrechen
        try:
            return int(total_meter_wh) if total_meter_wh is not None else None
        except (ValueError, TypeError, OverflowError):
            return None

    # Liefert den höchsten bisher in PV_Daten.sqlite (Tabelle pv_daten) gespeicherten Wert
    # für eine oder mehrere Spalten zurück, z.B. als Fallback, wenn eine Live-API gerade
    # keinen aktuellen Wert liefert. keys: Liste von Spaltennamen, z.B. ["Wallbox"] oder
    # ["Wallbox", "Ohmpilot"]. Rückgabe: dict {spaltenname: max_wert_oder_None}.
    def get_last_DB_value(self, keys):
        max_values = {key: None for key in keys}
        verbindung = None
        try:
            verbindung = sqlite3.connect('PV_Daten.sqlite')
            zeiger = verbindung.cursor()
            for key in keys:
                zeiger.execute(f"SELECT MAX({key}) FROM pv_daten")
                row = zeiger.fetchone()
                if row and row[0] is not None:
                    max_values[key] = row[0]
        except Exception as e:
            print("*********** Letzte(r) DB-Wert(e) aus PV_Daten.sqlite nicht lesbar! *********")
            print("Fehlerursache:", e)
        finally:
            if verbindung is not None:
                verbindung.close()
        return max_values

if __name__ == "__main__":
    exit()
