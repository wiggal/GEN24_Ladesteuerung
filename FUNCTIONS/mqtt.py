# MQTT für die Gen24_Ladesteuerung: Prognose, Planung und Status senden, Befehle der Weboberfläche empfangen
# (Zusammenführung der früheren Addons ADDONS/mqtt_prognose.py und ADDONS/mqtt_steuerung.py)
#
# Ein Schalter in CONFIG/default.ini (bzw. default_priv.ini), Sektion [mqtt]:
#   mqttsteuerung = 0   MQTT aus (paho-mqtt wird dann nicht einmal importiert)
#                   1   senden     Prognose/Planung und Status der Batteriesteuerung
#                   2   empfangen  Befehle unter Topic_Base/set/... (Rückmeldung unter Topic_Base/ack/...)
#                   3   senden und empfangen
# Broker, Topics und Retain stehen in CONFIG/mqtt.ini bzw. CONFIG/mqtt_priv.ini.
#
# Aufrufe aus dem Programm (keine eigenen Cronjobs nötig, alle Methoden werfen keine Ausnahme):
#   EnergyController.py:  MQTT().empfangen()           ganz am Anfang, vor dem Lesen der Steuerdaten
#                         MQTT().senden(werte)         Status der Batteriesteuerung nach dem Schreiben in den WR
#   WeatherData.py:       MQTT().prognose_senden()     am Ende von store_forecast_result(), nach dem Speichern
#
# Aufruf von Hand aus dem Hauptverzeichnis (der Schalter mqttsteuerung wird dabei ignoriert):
#   ./start_PythonScript.sh FUNCTIONS/mqtt.py                    Prognose und Planung senden
#   ./start_PythonScript.sh FUNCTIONS/mqtt.py test               Testlauf ohne Senden, die Topics werden ausgegeben
#   ./start_PythonScript.sh FUNCTIONS/mqtt.py test heute=2026-10-19    anderes Datum für "heute" (Test)
#   ./start_PythonScript.sh FUNCTIONS/mqtt.py empfangen [test]   Befehle vom Broker holen (test = nichts schreiben)
#   ./start_PythonScript.sh FUNCTIONS/mqtt.py aufraeumen         alte Einzel-Topics (erste Version) am Broker löschen
#
# Voraussetzung: python-Paket paho-mqtt (pip install paho-mqtt)
#
# 1. Prognose und Planung
#   Quellen:
#     Prognose:  weatherData.sqlite im Hauptverzeichnis, Quelle 'Prognose' (wie API_forecast.php, ganze Watt je Stunde)
#     Planung:   CONFIG/Prog_Steuerung.sqlite, Tabelle steuercodes, Schluessel 'Reservierung'
#                Res_Feld1 = einmal, Res_Feld2 = laufend (jeweils in Watt)
#   Regeln:
#     Rest (diff) = Prognose - einmal - laufend
#     einmal gilt nur für Datum und Stunde der Zeile
#     laufend gilt jeden Tag zur gleichen Uhrzeit, wie in FUNCTIONS/SQLall.py (getSQLsteuerdaten, ab 0.43.7):
#     Wert der Zeile selbst, wenn <> 0, sonst der <> 0 Wert der letzten früheren Zeile zur gleichen Uhrzeit
#   Topics (Werte in kW mit 3 Nachkommastellen, Summen in kWh):
#     Topic_Base/stunden/<tag>   JSON mit datum und forecast_00h, diff_00h, geplant_00h, laufend_00h ... bis 23h
#     Topic_Base/<serie>/<tag>/sum/wert   Tagessummen, serie = prognose, planung_einmal, planung_laufend, differenz
#     tag = heute, morgen, uebermorgen
#   Hinweis: Die Tabelle der Weboberfläche zeigt nur Stunden mit Prognose > 30 W und rundet
#     jede Zeile auf 0,1 kW, hier wird ungerundet summiert, daher kleine Abweichungen bei den Summen.
#
# 2. Status der Batteriesteuerung: Topic_Base/status/<name>, siehe STATUS_NAMEN
#
# 3. Befehle (retained senden), alle unterhalb von Topic_Base/set/ :
#   Geplanter Verbrauch (Werte in kW, 0 löscht den Eintrag):
#     geplant/<tag>/<HH>h       einmal, <tag> = heute, morgen, uebermorgen oder ein Datum YYYY-MM-DD
#     laufend/<HH>h             laufend, gilt ab heute jeden Tag zur gleichen Uhrzeit
#   TAB LadeStrg (wie die Eingabefelder der Seite):
#     modus                     auto | autooptions | ladeleistung
#     stunden                   "Stunden bis Auto" 0 bis 100, 0 = keine Übersteuerung der Config-Werte
#     akkuschonung              0 | 1 | 2   (wirkt nur bei autooptions und ladeleistung)
#     ladeleistung              Ladeleistung in W, -1 bis MaxLadung (wirkt nur bei modus ladeleistung)
#     autooptions/<Schlüssel>   Wert eines Feldes aus [AutoOptionsFelder] (html/config.ini), z.B. autooptions/MindBattLad
#   TAB Settings:
#     betrieb                   webui_aus | aus_loeschen | aus_belassen | analyse | ladesteuerung  (auch 0 bis 4)
#     betrieb_optionen          bei betrieb ladesteuerung: logging,laden,entladen,optimierung,notstrom,dynamicprice
# Rückmeldung je Befehl: Topic_Base/ack/<gleicher Pfad wie der Befehl>
#
# Funktionsweise des Empfangs:
#   Der letzte gesehene Wert jedes Befehls-Topics wird in CONFIG/Prog_Steuerung.sqlite, Tabelle steuercodes,
#   mit Schluessel 'mqtt_topics' gespeichert (ID und Zeit = Pfad nach Topic_Base/set/, Options = Wert).
#   Nur wenn sich der Wert am Broker gegenüber dem gespeicherten Wert geändert hat, wird er übernommen,
#   und nur wenn er sich vom Wert in CONFIG/Prog_Steuerung.sqlite unterscheidet, wird geschrieben.
#   So kann die Weboberfläche parallel bedient werden, der zuletzt geänderte Wert gilt.
#   Geschrieben wird in die Tabelle steuercodes, nur einzelne Zeilen
#   (die Weboberfläche löscht beim Speichern alle Zeilen des Schluessels und schreibt sie neu).
#   Die Werte für LadeStrg werden wie beim Speichern auf der Seite LadeStrg in die Zeilen des Schluessels
#   'ChargeOption' geschrieben (ManuelleSteuerung, Akkuschonung, FesteLadeleistung, Felder aus [AutoOptionsFelder]).
import sys
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.dirname(SCRIPT_DIR))

from sys import argv
from datetime import datetime, date, timedelta
import configparser
import json
import re
import sqlite3
import time
import threading
import FUNCTIONS.functions

basics = FUNCTIONS.functions.basics()

SQL_Datei = 'CONFIG/Prog_Steuerung.sqlite'
Wetter_Datei = 'weatherData.sqlite'


# Name im Topic, Einheit (nur zur Dokumentation) und Name der Variable in EnergyController.py
STATUS_NAMEN = [
    ('zeit',                     '',     'Zeitpunkt des Laufs (YYYY-MM-DD HH:MM:SS)'),
    ('pv_produktion',            'W',    'aktuellePVProduktion'),
    ('einspeisung',              'W',    'aktuelleEinspeisung (positiv = Einspeisung)'),
    ('batterie_power',           'W',    'aktuelleBatteriePower'),
    ('verbrauch_haus',           'W',    'GesamtverbrauchHaus'),
    ('batterie_soc',             '%',    'BattStatusProz'),
    ('batterie_freie_kapazitaet', 'Wh',  'BattKapaWatt_akt (im Log "aktuelleBattKapazität")'),
    ('ladewert_alt',             'W',    'alterLadewert (Bisheriger Ladewert)'),
    ('ladewert_neu',             'W',    'aktuellerLadewert (Neuer Ladewert)'),
    ('ladewert_grund',           'Text', 'LadewertGrund'),
    ('batt_voll_um',             'Uhr',  'BattVollUm'),
    ('prognose_aktuell',         'W',    'aktuelleVorhersage (aktuellePrognose)'),
    ('prognose_tag',             'Wh',   'TagesPrognoseGesamt (TagesPrognose)'),
    ('grundlast_summe',          'Wh',   'Grundlast_Summe'),
]



def Planung_holen():
    # Reservierungen (einmal, laufend) aus CONFIG/Prog_Steuerung.sqlite lesen
    # Rückgabe: einmal und laufend_roh je (Datum, Stunde), Res_Feld2 ist hier noch der Wert der Zeile selbst
    einmal = {}
    laufend_roh = {}
    SQL_Datei = 'CONFIG/Prog_Steuerung.sqlite'
    if not os.path.exists(SQL_Datei):
        raise FileNotFoundError(f"{SQL_Datei} nicht gefunden")
    con = sqlite3.connect('file:' + SQL_Datei + '?mode=ro', uri=True)
    try:
        zeilen = con.execute("SELECT Zeit, Res_Feld1, Res_Feld2 FROM steuercodes "
                             "WHERE Schluessel = 'Reservierung'").fetchall()
    finally:
        con.close()

    def Zahl(wert):
        try:
            return float(wert)
        except (TypeError, ValueError):
            return 0.0

    for Zeit, Feld1, Feld2 in zeilen:
        try:
            zeit = datetime.strptime(Zeit, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            continue
        einmal[(zeit.date(), zeit.hour)] = Zahl(Feld1)
        laufend_roh[(zeit.date(), zeit.hour)] = Zahl(Feld2)
    return einmal, laufend_roh


def laufend_ermitteln(laufend_roh, Tag, Stunde):
    # wie getSQLsteuerdaten() in FUNCTIONS/SQLall.py: Wert der Zeile selbst, wenn <> 0,
    # sonst der <> 0 Wert der letzten früheren Zeile zur gleichen Uhrzeit (laufend wird jeden Tag wiederholt)
    Wert = laufend_roh.get((Tag, Stunde), 0.0)
    if Wert != 0:
        return Wert
    fruehere = [d for (d, h), w in laufend_roh.items() if h == Stunde and d < Tag and w != 0]
    if fruehere:
        return laufend_roh[(max(fruehere), Stunde)]
    return 0.0


def kW(Watt):
    return f"{Watt / 1000:.3f}"


def Nachrichten_bauen(Topic_Base, Prognose, einmal, laufend_roh, heute):
    # Liste aus (Topic, Wert) erzeugen: je Tag ein JSON mit allen Stundenwerten und die Tagessummen einzeln
    # Stunden ohne Wert = 0
    Topic_Base = Topic_Base.strip('/')
    Nachrichten = []
    for Tagname, Offset in [('heute', 0), ('morgen', 1), ('uebermorgen', 2)]:
        Tag = heute + timedelta(days=Offset)
        Serien = {'prognose': {}, 'planung_einmal': {}, 'planung_laufend': {}, 'differenz': {}}
        JSON_Daten = {'datum': Tag.isoformat()}
        for Stunde in range(24):
            k = (Tag, Stunde)
            Prog = Prognose.get(k, 0.0)
            Einm = einmal.get(k, 0.0)
            Lauf = laufend_ermitteln(laufend_roh, Tag, Stunde)
            Serien['prognose'][Stunde] = Prog
            Serien['planung_einmal'][Stunde] = Einm
            Serien['planung_laufend'][Stunde] = Lauf
            Serien['differenz'][Stunde] = Prog - Einm - Lauf
            JSON_Daten[f"forecast_{Stunde:02d}h"] = kW(Prog)
            JSON_Daten[f"diff_{Stunde:02d}h"] = kW(Prog - Einm - Lauf)
            JSON_Daten[f"geplant_{Stunde:02d}h"] = kW(Einm)
            JSON_Daten[f"laufend_{Stunde:02d}h"] = kW(Lauf)
        # Zahlen statt Text im JSON
        for key in JSON_Daten:
            if key != 'datum':
                JSON_Daten[key] = float(JSON_Daten[key])
        Nachrichten.append((f"{Topic_Base}/stunden/{Tagname}", json.dumps(JSON_Daten)))
        for Serie, Stunden in Serien.items():
            Nachrichten.append((f"{Topic_Base}/{Serie}/{Tagname}/sum/wert", kW(sum(Stunden.values()))))
    return Nachrichten


def alte_Topics(Topic_Base):
    # Einzel-Topics der ersten Version (je Stunde ein Topic), werden mit "aufraeumen" gelöscht
    Topic_Base = Topic_Base.strip('/')
    Topics = []
    for Tagname in ['heute', 'morgen', 'uebermorgen']:
        for Serie in ['prognose', 'planung_einmal', 'planung_laufend', 'differenz']:
            Topics.append(f"{Topic_Base}/{Serie}/{Tagname}/datum")
            for Stunde in range(24):
                Topics.append(f"{Topic_Base}/{Serie}/{Tagname}/{Stunde:02d}/wert")
    return Topics


def Befehl_pruefen(Pfad, Wert, heute, Max_kW):
    # Befehl prüfen und zerlegen, Rückgabe = (Art, Datum oder None, Stunde, Watt), bei Fehler ValueError
    Teile = Pfad.split('/')
    if len(Teile) == 3 and Teile[0] == 'geplant':
        Art, Tag, Std = 'geplant', Teile[1], Teile[2]
    elif len(Teile) == 2 and Teile[0] == 'laufend':
        Art, Tag, Std = 'laufend', None, Teile[1]
    else:
        raise ValueError("unbekanntes Topic")
    Treffer = re.fullmatch(r'(\d{1,2})h', Std)
    if not Treffer or int(Treffer.group(1)) > 23:
        raise ValueError("Stunde muss 00h bis 23h sein")
    Stunde = int(Treffer.group(1))
    Datum = None
    if Art == 'geplant':
        if Tag in ('heute', 'morgen', 'uebermorgen'):
            Datum = heute + timedelta(days=['heute', 'morgen', 'uebermorgen'].index(Tag))
        else:
            try:
                Datum = date.fromisoformat(Tag)
            except ValueError:
                raise ValueError("Tag muss heute, morgen, uebermorgen oder YYYY-MM-DD sein")
            if Datum < heute or Datum > heute + timedelta(days=2):
                raise ValueError("Datum muss zwischen heute und übermorgen liegen")
    try:
        kW = float(Wert.replace(',', '.'))
    except ValueError:
        raise ValueError("Wert ist keine Zahl")
    if kW < 0 or kW > Max_kW:
        raise ValueError(f"Wert muss zwischen 0 und {Max_kW} kW liegen")
    return Art, Datum, Stunde, int(round(kW * 1000))


def geplant_schreiben(con, Datum, Stunde, Watt, heute):
    # einmal (Res_Feld1) für Datum und Stunde setzen, Rückgabe = True wenn geschrieben
    Zeit = f"{Datum.isoformat()} {Stunde:02d}:00:00"
    Zeile = con.execute("SELECT Res_Feld1 FROM steuercodes WHERE Schluessel = 'Reservierung' AND Zeit = ?", (Zeit,)).fetchone()
    if Zeile is not None:
        if int(float(Zeile[0] or 0)) == Watt:
            return False
        con.execute("UPDATE steuercodes SET Res_Feld1 = ? WHERE Schluessel = 'Reservierung' AND Zeit = ?", (Watt, Zeit))
        return True
    if Watt == 0:
        return False
    # neue Zeile, ID wie in der Weboberfläche: Tageszähler (heute = 1) und Uhrzeit
    ID = f"{(Datum - heute).days + 1}-{Stunde:02d}:00"
    con.execute("REPLACE INTO steuercodes (ID, Schluessel, Zeit, Res_Feld1, Res_Feld2, Options) VALUES (?, 'Reservierung', ?, ?, 0, '')",
                (ID, Zeit, Watt))
    return True


def laufend_schreiben(con, Stunde, Watt, heute):
    # laufend (Res_Feld2) ab heute setzen: Zeile von heute bekommt den Wert, alle anderen Zeilen dieser Stunde 0,
    # damit nur dieser Wert gilt, Rückgabe = True wenn geschrieben
    geaendert = False
    Zeilen = con.execute("SELECT Zeit, Res_Feld2 FROM steuercodes WHERE Schluessel = 'Reservierung' "
                         "AND strftime('%H', Zeit) = ?", (f"{Stunde:02d}",)).fetchall()
    Zeit_heute = f"{heute.isoformat()} {Stunde:02d}:00:00"
    vorhanden = False
    for Zeit, Feld2 in Zeilen:
        Ziel = Watt if Zeit == Zeit_heute else 0
        vorhanden = vorhanden or Zeit == Zeit_heute
        if int(float(Feld2 or 0)) != Ziel:
            con.execute("UPDATE steuercodes SET Res_Feld2 = ? WHERE Schluessel = 'Reservierung' AND Zeit = ?", (Ziel, Zeit))
            geaendert = True
    if not vorhanden and Watt != 0:
        con.execute("REPLACE INTO steuercodes (ID, Schluessel, Zeit, Res_Feld1, Res_Feld2, Options) VALUES (?, 'Reservierung', ?, 0, ?, '')",
                    (f"1-{Stunde:02d}:00", Zeit_heute, Watt))
        geaendert = True
    return geaendert


# Modus-Kennung in der Zeile ManuelleSteuerung (wie 1_tab_LadeSteuerung.php)
MODI = {'auto': -1, 'autooptions': -4, 'ladeleistung': -3}
# Betriebsart der Seite Settings (Zeile ProgrammStrg, Res_Feld1)
BETRIEB = {'webui_aus': 0, 'aus_loeschen': 1, 'aus_belassen': 2, 'analyse': 3, 'ladesteuerung': 4}
BETRIEB_OPTIONEN = ['logging', 'laden', 'entladen', 'optimierung', 'notstrom', 'dynamicprice']
CHARGE_PFADE = ('modus', 'stunden', 'akkuschonung', 'ladeleistung')
BETRIEB_PFADE = ('betrieb', 'betrieb_optionen')


def AutoOptionsFelder_lesen():
    # Felder des Auto-Options-Panels aus [AutoOptionsFelder] in html/config.ini und html/config_priv.ini lesen
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    for Datei in ('html/config.ini', 'html/config_priv.ini'):
        try:
            cp.read(Datei, encoding='utf-8')
        except configparser.Error:
            pass  # bis zur fehlerhaften Zeile wurde bereits gelesen
    Felder = {}
    if cp.has_section('AutoOptionsFelder'):
        Block = cp['AutoOptionsFelder']
        for Nr in sorted({k.split('.')[0] for k in Block if '.' in k}):
            Key = Block.get(f'{Nr}.key')
            if not Key or Block.get(f'{Nr}.sichtbar', 'ein') != 'ein':
                continue
            Optionen = [o.split(':')[0].strip() for o in Block.get(f'{Nr}.optionen', '').split(',') if o.strip()]
            Felder[Key] = {'typ': Block.get(f'{Nr}.typ', 'prozent'), 'db_id': Block.get(f'{Nr}.db_id'),
                           'section': Block.get(f'{Nr}.section', 'Ladeberechnung'), 'optionen': Optionen}
    return Felder


def Charge_Zustand_lesen(con, jetzt, cfg, Felder):
    # Zustand wie ihn die Seite LadeStrg anzeigt: DB-Wert, wenn der Eintrag noch gültig ist, sonst der Config-Wert
    Zeilen = {Zeit: (R1, R2, O) for Zeit, R1, R2, O in con.execute(
        "SELECT Zeit, Res_Feld1, Res_Feld2, Options FROM steuercodes WHERE Schluessel = 'ChargeOption'")}

    def Ablauf(Zeit):
        try:
            return int(float(Zeilen[Zeit][2]))
        except (KeyError, TypeError, ValueError):
            return 0

    def Wert(Zeit, Config_Wert):
        if Zeit in Zeilen and Ablauf(Zeit) >= jetzt and str(Zeilen[Zeit][1]) != '':
            return str(int(float(Zeilen[Zeit][1])))
        return str(Config_Wert)

    Z = {}
    aktiv = Ablauf('ManuelleSteuerung') >= jetzt
    Modus_Nr = int(float(Zeilen['ManuelleSteuerung'][0])) if 'ManuelleSteuerung' in Zeilen else -1
    Z['modus'] = 'auto' if not aktiv else ('autooptions' if Modus_Nr == -4 else ('auto' if Modus_Nr == -1 else 'ladeleistung'))
    Z['ablauf'] = Ablauf('ManuelleSteuerung') if aktiv else 0
    Z['rest_stunden'] = max(0.0, (Z['ablauf'] - jetzt) / 3600)
    Z['akkuschonung'] = Wert('Akkuschonung', cfg('Ladeberechnung', 'Akkuschonung'))
    Z['ladeleistung'] = Wert('FesteLadeleistung', cfg('Ladeberechnung', 'FesteLadeleistung'))
    Z['felder'] = {Key: Wert(Key, cfg(F['section'], Key)) for Key, F in Felder.items()}
    return Z


def Feld_pruefen(Typ, Optionen, Wert):
    # Wert eines Auto-Options-Feldes prüfen, Rückgabe = Wert als Text
    if Typ in ('liste', 'radio'):
        if Wert not in Optionen:
            raise ValueError("erlaubt: " + ", ".join(Optionen))
        return Wert
    try:
        Zahl = int(float(Wert.replace(',', '.')))
    except ValueError:
        raise ValueError("Wert ist keine Zahl")
    if Typ == 'prozent' and not 0 <= Zahl <= 100:
        raise ValueError("Wert muss zwischen 0 und 100 liegen")
    return str(Zahl)


def zeile_schreiben(con, ID, Schluessel, Zeit, Feld1, Feld2, Options):
    # eine Zeile ersetzen, wenn sie sich geändert hat, Rückgabe = True wenn geschrieben
    alt = con.execute("SELECT Res_Feld1, Res_Feld2, Options FROM steuercodes WHERE ID = ? AND Schluessel = ?",
                      (ID, Schluessel)).fetchone()
    if alt is not None and str(alt[0]) == str(Feld1) and str(alt[1]) == str(Feld2) and str(alt[2]) == str(Options):
        return False
    con.execute("REPLACE INTO steuercodes (ID, Schluessel, Zeit, Res_Feld1, Res_Feld2, Options) VALUES (?, ?, ?, ?, ?, ?)",
                (ID, Schluessel, Zeit, Feld1, Feld2, Options))
    return True


def Charge_anwenden(con, Befehle, geaendert, jetzt):
    # Befehle der Gruppe LadeStrg übernehmen, schreibt die Zeilen des Schluessels ChargeOption wie die Seite LadeStrg
    # Rückgabe = ({Pfad: Rückmeldung}, geschrieben)
    cfg_obj = basics.loadConfig(['default', 'charge'])

    def cfg(Block, Key):
        return cfg_obj.get(Block, Key, fallback='0').strip()

    # Felder ohne Config-Wert in charge.ini werden wie auf der Seite LadeStrg übersprungen
    Felder = {K: F for K, F in AutoOptionsFelder_lesen().items() if cfg_obj.has_option(F['section'], K)}
    Z = Charge_Zustand_lesen(con, jetzt, cfg, Felder)
    Max_Ladung = int(float(cfg('Ladeberechnung', 'MaxLadung')))
    Meldung = {}
    modus_vorher = Z['modus']
    stunden_neu = None
    # Beim Wechsel von auto auf einen aktiven Modus gelten auch die am Broker stehenden Werte von akkuschonung,
    # ladeleistung und autooptions/..., wie wenn man sie auf der Seite LadeStrg vor dem Speichern eingetragen hat
    Pfade = sorted(geaendert)
    if modus_vorher == 'auto' and Befehle.get('modus', '').lower() in ('autooptions', 'ladeleistung') and 'modus' in geaendert:
        Pfade = sorted(set(geaendert) | {p for p in Befehle if p in ('akkuschonung', 'ladeleistung') or p.startswith('autooptions/')})
    for Pfad in Pfade:
        Wert = Befehle[Pfad]
        try:
            if Pfad == 'modus':
                if Wert.lower() not in MODI:
                    raise ValueError("erlaubt: auto, autooptions, ladeleistung")
                Z['modus'] = Wert.lower()
            elif Pfad == 'stunden':
                Stunden = float(Wert.replace(',', '.'))
                if not 0 <= Stunden <= 100:
                    raise ValueError("Wert muss zwischen 0 und 100 liegen")
                stunden_neu = Stunden
            elif Pfad == 'akkuschonung':
                if Wert not in ('0', '1', '2'):
                    raise ValueError("erlaubt: 0, 1, 2")
                Z['akkuschonung'] = Wert
            elif Pfad == 'ladeleistung':
                Watt = int(float(Wert.replace(',', '.')))
                if not -1 <= Watt <= Max_Ladung:
                    raise ValueError(f"Wert muss zwischen -1 und {Max_Ladung} W liegen")
                Z['ladeleistung'] = str(Watt)
            elif Pfad.startswith('autooptions/'):
                Key = Pfad.split('/', 1)[1]
                if Key not in Felder or not Felder[Key]['db_id']:
                    raise ValueError("Feld nicht in [AutoOptionsFelder] definiert")
                Z['felder'][Key] = Feld_pruefen(Felder[Key]['typ'], Felder[Key]['optionen'], Wert)
            Meldung[Pfad] = "ok"
        except ValueError as e:
            Meldung[Pfad] = f"fehler {e}"
    if all(M.startswith('fehler') for M in Meldung.values()):
        return Meldung, 0
    # zusätzlich übernommene Werte (nicht geändert) bekommen keine eigene Rückmeldung
    Meldung = {P: M for P, M in Meldung.items() if P in geaendert}

    # Gültigkeit (Zeitstempel): neu berechnen bei neuen Stunden oder beim Wechsel von auto auf einen aktiven Modus,
    # sonst bleibt der bisherige Zeitstempel erhalten
    modus = Z['modus']
    Stunden_Topic = None
    try:
        Stunden_Topic = float(Befehle['stunden'].replace(',', '.')) if 'stunden' in Befehle else None
    except ValueError:
        Stunden_Topic = None
    if Stunden_Topic is not None and not 0 <= Stunden_Topic <= 100:
        Stunden_Topic = None
    if modus == 'auto':
        Ablauf = 0
    elif stunden_neu is not None or modus_vorher == 'auto':
        Stunden = stunden_neu if stunden_neu is not None else (Stunden_Topic if Stunden_Topic is not None else Z['rest_stunden'])
        Ablauf = 0 if Stunden == 0 else int(jetzt + Stunden * 3600)
    else:
        Ablauf = Z['ablauf']
    Allgemein = ""
    if modus != 'auto' and Ablauf == 0:
        Allgemein = ", keine Wirkung, da stunden = 0 (stunden setzen)"
    Pfad_Hinweis = ", wirkt erst bei modus autooptions bzw. ladeleistung" if modus == 'auto' else ""

    geschrieben = 0
    geschrieben += zeile_schreiben(con, '23:59', 'ChargeOption', 'ManuelleSteuerung', MODI[modus],
                                   -1 if modus in ('auto', 'autooptions') else 0, Ablauf)
    geschrieben += zeile_schreiben(con, '23:58', 'ChargeOption', 'Akkuschonung', 0,
                                   int(Z['akkuschonung']) if modus != 'auto' else 0, Ablauf)
    for Key, F in Felder.items():
        if not F['db_id']:
            continue
        Config_Wert = cfg(F['section'], Key)
        geschrieben += zeile_schreiben(con, F['db_id'], 'ChargeOption', Key, 0, Z['felder'][Key],
                                       Ablauf if modus == 'autooptions' and Z['felder'][Key] != Config_Wert else 0)
    geschrieben += zeile_schreiben(con, '23:56', 'ChargeOption', 'FesteLadeleistung', 0, int(Z['ladeleistung']),
                                   Ablauf if modus == 'ladeleistung' and Z['ladeleistung'] != cfg('Ladeberechnung', 'FesteLadeleistung') else 0)
    for Pfad in Meldung:
        if Meldung[Pfad] == 'ok':
            Meldung[Pfad] += Allgemein
            if Pfad in ('stunden', 'akkuschonung', 'ladeleistung') or Pfad.startswith('autooptions/'):
                Meldung[Pfad] += Pfad_Hinweis
    if geschrieben == 0:
        for P in Meldung:
            if Meldung[P].startswith('ok'):
                Meldung[P] += " (unverändert)"
    return Meldung, geschrieben


def Betrieb_anwenden(con, Befehle, geaendert):
    # Betriebsart der Seite Settings übernehmen (Zeile ProgrammStrg, ID 23:09), Rückgabe = ({Pfad: Rückmeldung}, geschrieben)
    Meldung = {}
    alt = con.execute("SELECT Res_Feld1, Options FROM steuercodes WHERE Schluessel = 'ProgrammStrg' AND ID = '23:09'").fetchone()
    Code = int(float(alt[0])) if alt else None
    Optionen = [o for o in (alt[1] if alt and alt[1] else '').split(':') if o]
    Pfade = sorted(geaendert)
    if 'betrieb' in geaendert and 'betrieb_optionen' in Befehle and 'betrieb_optionen' not in geaendert:
        Pfade.append('betrieb_optionen')  # am Broker stehende Optionen mit übernehmen
    for Pfad in Pfade:
        Wert = Befehle[Pfad].strip()
        try:
            if Pfad == 'betrieb':
                if Wert.lower() in BETRIEB:
                    Code = BETRIEB[Wert.lower()]
                elif Wert in ('0', '1', '2', '3', '4'):
                    Code = int(Wert)
                else:
                    raise ValueError("erlaubt: " + ", ".join(BETRIEB) + " (oder 0 bis 4)")
            else:
                Liste = [o.strip().lower() for o in Wert.replace(':', ',').split(',') if o.strip()]
                falsch = [o for o in Liste if o not in BETRIEB_OPTIONEN]
                if falsch:
                    raise ValueError("unbekannt: " + ", ".join(falsch) + "; erlaubt: " + ", ".join(BETRIEB_OPTIONEN))
                Optionen = [o for o in BETRIEB_OPTIONEN if o in Liste]
            Meldung[Pfad] = "ok"
        except ValueError as e:
            Meldung[Pfad] = f"fehler {e}"
    if all(M.startswith('fehler') for M in Meldung.values()):
        return Meldung, 0
    Meldung = {P: M for P, M in Meldung.items() if P in geaendert}
    if Code is None:
        for P in Meldung:
            Meldung[P] = "fehler betrieb muss zuerst gesetzt werden"
        return Meldung, 0
    # wie die Seite Settings: Optionen nur bei Betriebsart 4 (Ladesteuerung nach Optionen)
    Options = ':'.join(Optionen) if Code == 4 else ''
    geschrieben = zeile_schreiben(con, '23:09', 'ProgrammStrg', '23:09', Code, 0, Options)
    if not geschrieben:
        for P in Meldung:
            if Meldung[P].startswith('ok'):
                Meldung[P] += " (unverändert)"
    return Meldung, geschrieben


def letzte_lesen(con):
    # zuletzt gesehene Werte der Befehls-Topics, Rückgabe = {Pfad: Wert}
    return dict(con.execute("SELECT ID, Options FROM steuercodes WHERE Schluessel = 'mqtt_topics'").fetchall())


def Befehle_anwenden(Befehle, heute, Max_kW, nur_Test=False):
    # Geänderte Befehle prüfen und in die Datenbank schreiben
    # Rückgabe = (Rückmeldungen {Pfad: Text}, Anzahl geschriebener Befehle)
    Rueckmeldungen = {}
    geschrieben = 0
    if not Befehle:
        return Rueckmeldungen, 0
    jetzt = time.time()
    # bei gesperrter DB höchstens 5 Sekunden warten, der Befehl wird dann im nächsten Lauf übernommen
    con = sqlite3.connect(SQL_Datei, timeout=5)
    try:
        letzte = letzte_lesen(con)
        neue = {Pfad: Wert for Pfad, Wert in sorted(Befehle.items()) if letzte.get(Pfad) != Wert}
        if not neue:
            return Rueckmeldungen, 0
        charge = [p for p in neue if p in CHARGE_PFADE or p.startswith('autooptions/')]
        betrieb = [p for p in neue if p in BETRIEB_PFADE]
        for Pfad, Wert in neue.items():
            if Pfad in charge or Pfad in betrieb:
                continue
            try:
                Art, Datum, Stunde, Watt = Befehl_pruefen(Pfad, Wert, heute, Max_kW)
                if Art == 'geplant':
                    gesetzt = geplant_schreiben(con, Datum, Stunde, Watt, heute)
                else:
                    gesetzt = laufend_schreiben(con, Stunde, Watt, heute)
                Rueckmeldungen[Pfad] = f"ok {Watt / 1000:.3f} kW" + ("" if gesetzt else " (unverändert)")
                geschrieben += 1 if gesetzt else 0
            except ValueError as e:
                Rueckmeldungen[Pfad] = f"fehler {e}"
        if charge:
            Meldung, n = Charge_anwenden(con, Befehle, charge, jetzt)
            Rueckmeldungen.update(Meldung)
            geschrieben += n
        if betrieb:
            Meldung, n = Betrieb_anwenden(con, Befehle, betrieb)
            Rueckmeldungen.update(Meldung)
            geschrieben += n
        # gesehene Werte in derselben Transaktion wie die Befehle speichern
        for Pfad, Wert in neue.items():
            zeile_schreiben(con, Pfad, 'mqtt_topics', Pfad, 0, 0, Wert)
        if nur_Test:
            con.rollback()
        else:
            con.commit()
    finally:
        con.close()
    return Rueckmeldungen, geschrieben


def Prognose_lesen(heute):
    # Prognose ab Beginn des Tages aus weatherData.sqlite lesen, wie API_forecast.php (Quelle 'Prognose', ganze Watt)
    # Rückgabe: Watt je (Datum, Stunde)
    if not os.path.exists(Wetter_Datei):
        raise FileNotFoundError(f"{Wetter_Datei} nicht gefunden")
    con = sqlite3.connect('file:' + Wetter_Datei + '?mode=ro', uri=True)
    try:
        zeilen = con.execute("SELECT Zeitpunkt, Prognose_W FROM weatherData WHERE Quelle = 'Prognose' "
                             "AND Zeitpunkt >= ? ORDER BY Zeitpunkt", (heute.isoformat() + ' 00:00:00',)).fetchall()
    finally:
        con.close()
    Prognose = {}
    for Zeit, Watt in zeilen:
        try:
            zeit = datetime.fromisoformat(Zeit)
            Prognose[(zeit.date(), zeit.hour)] = float(int(Watt or 0))
        except (TypeError, ValueError):
            continue
    if not Prognose:
        # sonst würden lauter Nullen die retained Werte am Broker überschreiben
        raise ValueError("keine Prognosedaten ab heute in " + Wetter_Datei)
    return Prognose


class MQTT:
    # Schalter mqttsteuerung (CONFIG/default.ini, [mqtt]): 0 = aus, 1 = senden, 2 = empfangen, 3 = beides
    # modus=... überschreibt den Schalter (für den Aufruf von Hand)

    def __init__(self, modus=None):
        # Bereits geladene Config verwenden (loadConfig([]) liefert die globale Config), sonst default.ini lesen.
        # Alle Werte werden mit fallback gelesen, eine fehlende Variable beendet also nie das Programm.
        self.cfg = basics.loadConfig([])
        if modus is None:
            if not self.cfg.has_option('mqtt', 'mqttsteuerung'):
                self.cfg = basics.loadConfig(['default'])
            modus = self._int('mqttsteuerung', 0)
        self.modus = modus
        self.senden_an = bool(modus & 1)
        self.empfangen_an = bool(modus & 2)
        if modus & 3:
            # mqtt.ini/mqtt_priv.ini nur lesen (und mqtt_priv.ini anlegen), wenn MQTT eingeschaltet ist
            self.cfg = basics.loadConfig(['mqtt'])
        self.topic_base = self._get('Topic_Base', 'gen24').strip('/')
        self.print_level = self._int('mqtt_print_level', 1)
        # Nach einem Verbindungsfehler gilt der Broker für den Rest des Laufs als nicht erreichbar (kein erneutes Warten)
        self._offline = False

    def _get(self, Name, Standard=''):
        # raw=True, damit ein % im Passwort nicht als Interpolation gilt
        return self.cfg.get('mqtt', Name, fallback=Standard, raw=True).strip()

    def _int(self, Name, Standard=0):
        try:
            return int(float(self._get(Name, str(Standard)).replace(',', '.')))
        except ValueError:
            return Standard

    def _float(self, Name, Standard):
        try:
            return float(self._get(Name, str(Standard)).replace(',', '.'))
        except ValueError:
            return Standard

    def _client(self):
        # MQTT-Client mit den Daten aus der Config erzeugen (noch nicht verbunden), paho wird erst hier importiert
        import paho.mqtt.client as mqtt
        # Prozessnummer anhängen: Controller und Wetterskripte können gleichzeitig laufen,
        # mit gleicher Client-ID würde der Broker die ältere Verbindung trennen
        Client_ID = f"{self._get('Client_ID', 'gen24')}-{os.getpid()}"
        # paho-mqtt 2.x braucht die Callback-API-Version, 1.x kennt sie nicht
        API_Version = getattr(mqtt, 'CallbackAPIVersion', None)
        if API_Version is not None:
            client = mqtt.Client(API_Version.VERSION2, client_id=Client_ID)
        else:
            client = mqtt.Client(client_id=Client_ID)
        Broker_User = self._get('Broker_User')
        if Broker_User != '':
            client.username_pw_set(Broker_User, self._get('Broker_Password') or None)
        if self._int('Broker_TLS', 0) == 1:
            client.tls_set()
        return client

    def _verbinden(self, client):
        Broker_Address = self._get('Broker_Address')
        if Broker_Address == '':
            raise ValueError("Broker_Address ist in der mqtt_priv.ini nicht gesetzt")
        if self._offline:
            raise ConnectionError("Broker nicht erreichbar, weitere Versuche in diesem Lauf übersprungen")
        Port = self._int('Broker_Port', 1883)
        # Verbindungstimeout in Sekunden (mqtt.ini: Broker_Timeout, Standard 2), paho selbst wartet sonst 5 Sekunden
        try:
            Timeout = float(self._get('Broker_Timeout', '2').replace(',', '.'))
        except ValueError:
            Timeout = 2.0
        client._connect_timeout = max(0.5, Timeout)
        try:
            client.connect(Broker_Address, Port, 60)
        except OSError as e:
            self._offline = True
            raise ConnectionError(f"Broker {Broker_Address}:{Port} nicht erreichbar ({e})") from e

    def _senden(self, Nachrichten, loeschen=False, Wartezeit=5):
        # Alle Nachrichten (Topic, Wert) in einer Verbindung senden, Rückgabe = Anzahl nicht bestätigter Nachrichten
        # loeschen=True: leerer Wert mit Retain löscht ein retained Topic am Broker
        # Wartezeit = Obergrenze in Sekunden für alle Bestätigungen zusammen
        if not Nachrichten:
            return 0
        Retain = self._int('Retain', 1) == 1 or loeschen
        client = self._client()
        self._verbinden(client)
        client.loop_start()
        try:
            infos = [client.publish(Topic, Wert, qos=1, retain=Retain) for Topic, Wert in Nachrichten]
            Ende = time.time() + Wartezeit
            for info in infos:
                info.wait_for_publish(timeout=max(0.1, Ende - time.time()))
            nicht_gesendet = sum(1 for info in infos if not info.is_published())
            if nicht_gesendet == len(infos):
                # gar nichts bestätigt (z.B. falsche Anmeldedaten): weitere Versuche in diesem Lauf überspringen
                self._offline = True
            return nicht_gesendet
        finally:
            # erst trennen, dann den Thread beenden: sonst wartet loop_stop() bis zu 1 Sekunde auf den Netzwerk-Takt
            client.disconnect()
            client.loop_stop()

    def _befehle_holen(self, Wartezeit=3, Ruhezeit=None):
        # Befehls-Topics vom Broker lesen, Rückgabe = Dictionary {Pfad nach Topic_Base/set/: Wert}
        # Die retained Nachrichten kommen unmittelbar nach der Bestätigung des Abonnierens. Fertig ist es, sobald
        # abonniert ist und Ruhezeit Sekunden nichts Neues kam, Wartezeit = Obergrenze für das Abonnieren
        # Ruhezeit: mqtt.ini Empfang_Ruhezeit (Standard 0.6), bei einem Broker, der retained Nachrichten verzögert
        # ausliefert, höher setzen, sonst bleiben die Befehle unbemerkt
        if Ruhezeit is None:
            Ruhezeit = max(0.1, self._float('Empfang_Ruhezeit', 0.6))
        Befehle = {}
        Vorsilbe = self.topic_base + '/set/'
        abonniert = threading.Event()
        letzte = [time.monotonic()]

        def on_connect(client, userdata, flags, rc, *args):
            client.subscribe(Vorsilbe + '#', qos=1)

        def on_subscribe(client, userdata, mid, *args):
            letzte[0] = time.monotonic()
            abonniert.set()

        def on_message(client, userdata, msg):
            if msg.topic.startswith(Vorsilbe):
                Befehle[msg.topic[len(Vorsilbe):]] = msg.payload.decode('utf-8', errors='replace').strip()
            letzte[0] = time.monotonic()

        client = self._client()
        client.on_connect = on_connect
        client.on_subscribe = on_subscribe
        client.on_message = on_message
        self._verbinden(client)
        client.loop_start()
        try:
            Ende = time.monotonic() + Wartezeit
            if not abonniert.wait(timeout=Wartezeit):
                # weitere Versuche in diesem Lauf überspringen, sonst wartet auch das Senden noch einmal
                self._offline = True
                raise TimeoutError("keine Bestätigung vom Broker (Anmeldedaten oder Abonnement prüfen)")
            while time.monotonic() < Ende and time.monotonic() - letzte[0] < Ruhezeit:
                time.sleep(0.05)
        finally:
            # erst trennen, dann den Thread beenden: sonst wartet loop_stop() bis zu 1 Sekunde auf den Netzwerk-Takt
            client.disconnect()
            client.loop_stop()
        return Befehle

    def _nachrichten_prognose(self, heute):
        Prognose = Prognose_lesen(heute)
        einmal, laufend_roh = Planung_holen()
        return Nachrichten_bauen(self.topic_base, Prognose, einmal, laufend_roh, heute)

    def _ausliefern(self, Nachrichten, nur_Test, Art):
        # Nachrichten ausgeben (Test oder mqtt_print_level >= 2) und senden, Rückgabe = Anzahl nicht bestätigter
        if nur_Test or self.print_level >= 2:
            for Topic, Wert in Nachrichten:
                print(Topic, Wert)
        if nur_Test:
            return 0
        nicht_gesendet = self._senden(Nachrichten)
        if nicht_gesendet:
            print("ERROR MQTT: ", nicht_gesendet, " von ", len(Nachrichten), " Nachrichten (", Art, ") nicht bestätigt")
        elif self.print_level >= 1:
            print("MQTT: ", len(Nachrichten), " Nachrichten (", Art, ") gesendet")
        return nicht_gesendet

    def prognose_senden(self, heute=None, nur_Test=False):
        # Prognose und Planung neu lesen und alle Prognose-Topics senden (nur bei mqttsteuerung 1 oder 3)
        # Rückgabe = Anzahl nicht bestätigter Nachrichten, ein Fehler wird nur gemeldet
        if not self.senden_an:
            return 0
        try:
            Nachrichten = self._nachrichten_prognose(heute or date.today())
            return self._ausliefern(Nachrichten, nur_Test, 'Prognose')
        except Exception as e:
            print("ERROR MQTT: Prognose konnte nicht gesendet werden: ", e)
            return 1

    def senden(self, werte, mit_prognose=False):
        # Statuswerte der Batteriesteuerung senden (nur bei mqttsteuerung 1 oder 3), werte = Dictionary mit den Namen
        # aus STATUS_NAMEN. mit_prognose=True sendet die Prognose-Topics in derselben Verbindung mit.
        # Rückgabe = Anzahl nicht bestätigter Nachrichten, ein Fehler wird nur gemeldet
        if not self.senden_an:
            return 0
        try:
            Nachrichten = [(f"{self.topic_base}/status/{Name}", str(werte[Name]))
                           for Name, Einheit, Quelle in STATUS_NAMEN if Name in werte]
            if mit_prognose:
                try:
                    Nachrichten += self._nachrichten_prognose(date.today())
                except Exception as e:
                    print("ERROR MQTT: Prognose konnte nicht gelesen werden: ", e)
            return self._ausliefern(Nachrichten, False, 'Status')
        except Exception as e:
            print("ERROR MQTT: Statuswerte konnten nicht gesendet werden: ", e)
            return 1

    def empfangen(self, heute=None, nur_Test=False):
        # Befehle unter Topic_Base/set/ holen, geänderte Befehle in die Datenbank schreiben und die Rückmeldung
        # unter Topic_Base/ack/ senden (nur bei mqttsteuerung 2 oder 3), nur_Test = nichts schreiben und nichts senden
        # Rückgabe = Anzahl nicht bestätigter Nachrichten, ein Fehler wird nur gemeldet
        if not self.empfangen_an:
            return 0
        heute = heute or date.today()
        try:
            Max_kW = float(self._get('Geplant_Max_kW', '20').replace(',', '.'))
            Befehle = self._befehle_holen()
            Rueckmeldungen, geschrieben = Befehle_anwenden(Befehle, heute, Max_kW, nur_Test)
            if not Rueckmeldungen:
                # Meldungen nur ausgeben, wenn es Änderungen gab
                if self.print_level >= 2:
                    print("MQTT: keine neuen Befehle")
                return 0
            print("*** MQTT Befehle: ", datetime.strftime(datetime.now(), "%Y-%m-%d %H:%M:%S"), "***")
            for Pfad, Text in Rueckmeldungen.items():
                print(Pfad, "=", Befehle[Pfad], "->", Text)
            if nur_Test:
                return 0
            nicht_gesendet = self._senden([(f"{self.topic_base}/ack/{Pfad}", Text) for Pfad, Text in Rueckmeldungen.items()])
            if geschrieben:
                # Prognose-Topics sofort aktualisieren
                nicht_gesendet += self.prognose_senden(heute)
            if nicht_gesendet:
                print("ERROR MQTT: ", nicht_gesendet, " Nachrichten nicht bestätigt")
            return nicht_gesendet
        except Exception as e:
            print("ERROR MQTT: Befehle konnten nicht verarbeitet werden: ", e)
            return 1

    def aufraeumen(self):
        # Retained Einzel-Topics der ersten Version am Broker löschen (leerer Wert), Rückgabe = Anzahl nicht bestätigter
        Nachrichten = [(Topic, '') for Topic in alte_Topics(self.topic_base)]
        nicht_gesendet = self._senden(Nachrichten, loeschen=True)
        print("MQTT: ", len(Nachrichten) - nicht_gesendet, " von ", len(Nachrichten), " alten Topics gelöscht")
        return nicht_gesendet


if __name__ == '__main__':
    # Aufruf von Hand, siehe Kopf der Datei: der Schalter mqttsteuerung gilt hier nicht
    nur_Test = 'test' in argv
    heute = date.today()
    for arg in argv[1:]:
        if arg.startswith('heute='):
            heute = date.fromisoformat(arg[6:])
    mqtt_cli = MQTT(modus=3)
    if 'aufraeumen' in argv:
        try:
            Fehler = mqtt_cli.aufraeumen()
        except Exception as e:
            print("ERROR MQTT: Senden an den Broker fehlgeschlagen: ", e)
            Fehler = 1
    elif 'empfangen' in argv:
        Fehler = mqtt_cli.empfangen(heute, nur_Test)
    else:
        Fehler = mqtt_cli.prognose_senden(heute, nur_Test)
    sys.exit(1 if Fehler else 0)
