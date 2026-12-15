# Funktionen für die Gen24_Ladesteuerung
from datetime import datetime, timedelta
import os
import sys
import math
import json
import configparser
import sqlite3
from collections import defaultdict
import FUNCTIONS.functions

basics = FUNCTIONS.functions.basics()
    
class WeatherData:
    def __init__(self):
        self.now = datetime.now()

    def check_or_create_db(self, path):
        # Prüfen, ob Datei existiert und ob sie leer ist
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            print("DB existiert nicht oder ist leer. Wird neu erstellt.")
            return self.create_database(path)

        # Prüfen, ob Datei eine gültige SQLite-DB ist
        try:
            with sqlite3.connect(path) as conn:
                conn.execute("SELECT name FROM sqlite_master LIMIT 1;")
        except sqlite3.DatabaseError:
            print("DB beschädigt oder ungültig. Neu erstellen.")
            os.remove(path)
            self.create_database(path)

    def create_database(self, path):
        with sqlite3.connect(path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS weatherData (
                    Zeitpunkt TEXT,
                    Quelle TEXT,
                    Prognose_W INTEGER,
                    Gewicht REAL,
                    Options TEXT,
                    UNIQUE(Zeitpunkt, Quelle)
                );
            """)
        print("DB",path,"wurde erstellt.")
        # Hinweis: bei bereits bestehenden DBs mit "Gewicht INTEGER" ist keine
        # Migration noetig - SQLite erzwingt Spaltentypen nicht strikt (type
        # affinity), Fliesskommawerte wie 1.35 werden trotzdem korrekt als
        # REAL gespeichert und gelesen.


    def apply_minute_offset(self, data, offset_minutes):
        if offset_minutes == 0 or not data:
            return data

        dt_format = "%Y-%m-%d %H:%M:%S"
        time_map = {datetime.strptime(e[0], dt_format): e[2] for e in data}

        new_data = []

        for entry in data:
            target_dt = datetime.strptime(entry[0], dt_format)

            # Wenn der ursprüngliche Wert 0 war → bleibt 0
            if time_map.get(target_dt, 0) <= 50:
                new_value = time_map.get(target_dt, 0)
            else:
                source_dt = target_dt + timedelta(minutes=offset_minutes)
                hour_before_dt = source_dt.replace(minute=0, second=0, microsecond=0)
                hour_after_dt = hour_before_dt + timedelta(hours=1)

                val_before = time_map.get(hour_before_dt, 0)
                val_after = time_map.get(hour_after_dt, 0)

                frac = (source_dt - hour_before_dt).total_seconds() / 3600.0
                new_value = val_before + (val_after - val_before) * frac

            new_data.append((
                entry[0],
                entry[1],
                max(0, round(new_value)),
                entry[3],
                entry[4]
            ))

        return new_data

    def storeWeatherData_SQL(self, data, quelle, gewicht_neu=-1, loesche_quelle='', offset_minutes=0):
        self.check_or_create_db('weatherData.sqlite')
        verbindung = sqlite3.connect('weatherData.sqlite')
        zeiger = verbindung.cursor()
        print_level = basics.getVarConf('env','print_level','eval')
        # Alte Einträge löschen die älter 60 Tage sind
        # Auf 60 Tage erhoeht (vorher 35): gibt mehr Puffer fuer Schlechtwetterphasen
        # (min_samples in get_opt_prognose braucht genug valide Tage pro Uhrzeit).
        # Die exponentielle Gewichtung in get_opt_prognose sorgt dafuer, dass sehr alte
        # Tage trotzdem kaum noch Einfluss haben (bei halbwertszeit_tage=10 zaehlt ein
        # 35 Tage alter Tag nur noch ~11%, ein 60 Tage alter nur noch ~1.6%).
        loesche_bis = (datetime.today() - timedelta(days=60)).date().isoformat()

        # Minutenoffset anwenden
        if offset_minutes != 0 and gewicht_neu != -1:
            data = self.apply_minute_offset(data, offset_minutes)

        # Berechnete 'Prognose'/'Basis' unter 10W werden nicht gespeichert. Eine bereits
        # gespeicherte hoehere Zeile derselben Stunde wuerde dann veraltet stehen bleiben:
        # diese Zeilen muessen stattdessen aus der DB geloescht werden.
        veraltet = [(entry[0], entry[1]) for entry in data
                    if entry[1] in ("Prognose", "Basis") and entry[2] < 10]
        #Prognosen kleiner 10W löschen
        data = [entry for entry in data if entry[2] >= 10 or entry[1] == "Produktion"]
        # Alle Zeitpunkte der vorhandenen Prognose aufsammeln
        forecast_times = {entry[0] for entry in data if entry[1] == "Prognose"}
        # Alle Produktionseinträge behalten, die eine Prognose haben
        # und falls Produktion == 0 auf 0.1 setzen, wegen Darstellung im Diagramm
        data = [
            (
                entry[0],
                entry[1],
                0.1 if entry[1] == "Produktion" and entry[2] == 0 else entry[2],
                entry[3],
                entry[4],
            )
            for entry in data
            if (
                # Produktion nur wenn passende Prognosezeit existiert
                (entry[1] == "Produktion" and entry[0] in forecast_times)
                # Produktion bleibt immer, wenn > 10
                or (entry[1] == "Produktion" and entry[2] > 10)
                # alle Datensätze ausser Produktion unverändert lassen
                or entry[1] != "Produktion"
            )
        ]



        try:
            # Index auf Zeitpunkt anlegen, falls nicht vorhanden
            zeiger.execute("""
                CREATE INDEX IF NOT EXISTS idx_weatherData_Zeitpunkt ON weatherData(Zeitpunkt);
            """)
        
            # Alte Daten löschen
            zeiger.execute("""
                DELETE FROM weatherData
                WHERE datetime(Zeitpunkt) < datetime(?);
            """, (loesche_bis,))
        
            # Basis-Quellenliste
            loesche_quellen = ['Ergebnis', 'Median']
            if (loesche_quelle != ''):
                loesche_quellen.append(loesche_quelle)
            # SQL-Statement generieren
            platzhalter = ', '.join(['?'] * len(loesche_quellen))

            # Datensätze mit Quelle = 'Ergebnis, 'Median' usw' löschen, Historisch
            zeiger.execute(f"""
                DELETE FROM weatherData
                WHERE Quelle IN ({platzhalter});
            """, loesche_quellen)

            # Neue Prognosen speichern
            zeiger.executemany("""
            INSERT OR REPLACE INTO weatherData (Zeitpunkt, Quelle, Prognose_W, Gewicht, Options)
            VALUES (?, ?, ?, ?, ?);
            """, data)

            # Veraltete Prognose-/Basis-Zeilen (neuer Wert < 10W) entfernen
            if veraltet:
                zeiger.executemany("""
                DELETE FROM weatherData
                WHERE Zeitpunkt = ? AND Quelle = ?;
                """, veraltet)

        except Exception as e:
            print("Fehler:", e)
            import traceback
            traceback.print_exc()
            print("ERROR :", self.now, "Die Prognosedaten von ", quelle, "konnten NICHT gespeichert werden!")
            # Transaktion zuruecknehmen und Verbindung freigeben, sonst bleibt die DB gesperrt
            try:
                verbindung.rollback()
            except sqlite3.Error:
                pass
            verbindung.close()
            sys.exit(1)

        # Hier noch prüfen ob sich das gewicht_neu geändert hat und evtl. in DB ändern
        # Aber nur wenn gewicht_neu nicht -1, da es sonst nicht von einem Wetterdienst kommt
        if (gewicht_neu != -1):
            if print_level >= 3:
                print("DEBUG Gewichte überprüft für ", quelle)
            zeiger.execute("""
                UPDATE weatherData
                SET Gewicht = ?
                WHERE Quelle = ? AND Gewicht != ?
            """, (gewicht_neu, quelle, gewicht_neu))
        else:
            if print_level >= 3:
                print("DEBUG Gewichte !!NICHT!! überprüft für ", quelle)

        verbindung.commit()
        verbindung.close()

        return()
    
    def get_produktion_result(self, von_tag):
        conn = sqlite3.connect('PV_Daten.sqlite')
        verbindung = conn.cursor()
        heute = datetime.now().strftime('%Y-%m-%d 23:59:59')
        aktuelle_Std = datetime.now().strftime('%Y-%m-%d %H:00:00')
        config = basics.loadConfig(['charge'])
        Max_Leistung = basics.getVarConf('Ladeberechnung','PV_Leistung_Watt','eval')
        # Der offset soll die Stunde in die Mitte der Produktion verschieben
        offset = '+30 minutes'
        sql_anweisung = f"""
        WITH VerschobenePVDaten AS (
            SELECT
                datetime(Zeitpunkt, '{offset}') AS verschobenerZeitpunkt,
                DC_Produktion
            FROM pv_daten
            WHERE Zeitpunkt BETWEEN '{von_tag}' AND '{heute}'
        ),
        Alle_PVDaten AS (
            SELECT verschobenerZeitpunkt AS Zeitpunkt,
                DC_Produktion
            FROM VerschobenePVDaten
            GROUP BY STRFTIME('%Y%m%d%H', Zeitpunkt)
        ),
        ProduktionDiff AS (
            SELECT
                STRFTIME('%Y-%m-%d %H:00:00', Zeitpunkt) AS Zeitpunkt,
                (LEAD(DC_Produktion) OVER (ORDER BY Zeitpunkt) - DC_Produktion) AS Produktion
            FROM Alle_PVDaten
        )
        SELECT *
        FROM ProduktionDiff
        WHERE Produktion >= 0;
        """
        try:
            verbindung.execute(sql_anweisung)
            DB_data = verbindung.fetchall()
        except:
            print("\nDie Datei PV_Daten.sqlite fehlt oder ist leer!")
            print("Bitte 'python3 EnergyController.py logging' ausführen\n")
            DB_data = []
            DB_data.append((aktuelle_Std, 0),)
            # Schließe die Verbindung
            verbindung.close()

        Produktion = [] 
        Watt_zuvor = None
        for Stunde, Watt in DB_data:
            # Wenn Aufzeichnung länger ausgefallen ist, entstehen sonst grosse Produktionen
            if (Watt > Max_Leistung * 1.15 and Watt_zuvor != None):
                Watt = Watt_zuvor
            else:
                Watt_zuvor = Watt
            Produktion.extend([(Stunde, 'Produktion', Watt, '0', '')])

        return(Produktion)

    @staticmethod
    def _gewichteter_mittelwert(werte_gewichte):
        """Gewichteter Mittelwert aus einer Liste von (wert, gewicht)-Paaren.
        gewicht darf eine beliebige Fliesskommazahl >= 0 sein (anders als die
        fruehere Listen-Wiederholungs-Methode, die nur mit ganzzahligen
        Gewichten funktionierte)."""
        gesamt_gewicht = sum(g for _, g in werte_gewichte)
        if gesamt_gewicht <= 0:
            return None
        return sum(w * g for w, g in werte_gewichte) / gesamt_gewicht

    @staticmethod
    def _gewichteter_median(werte_gewichte):
        """Gewichteter Median aus einer Liste von (wert, gewicht)-Paaren.
        Werte nach Groesse sortieren, dann den Wert finden, bei dem die
        kumulierte Gewichtssumme die Haelfte des Gesamtgewichts erreicht."""
        werte_gewichte = sorted(werte_gewichte, key=lambda x: x[0])
        gesamt_gewicht = sum(g for _, g in werte_gewichte)
        if gesamt_gewicht <= 0:
            return None
        kumuliert = 0
        for wert, gewicht in werte_gewichte:
            kumuliert += gewicht
            if kumuliert >= gesamt_gewicht / 2:
                return wert
        return werte_gewichte[-1][0]

    def get_opt_prognose(self, Produktion, Basis, min_samples=3, faktor_min=0.2,
                          faktor_max=3.0, halbwertszeit_tage=10):
        """Ermittelt einen Korrekturfaktor je Uhrzeit (HH:MM:SS) aus dem Verhaeltnis
        Produktion/Basis ueber die gespeicherte Historie und wendet ihn auf die
        aktuelle Basis-Prognose an.

        Tuning-Parameter (Anpassung je nach Bedarf):
        - min_samples: Mindestanzahl valider Datenpunkte je Uhrzeit, bevor ueberhaupt
          ein Korrekturfaktor gebildet wird (sonst faktor=1.0, keine Korrektur).
          Bei wenig Historie (<2 Wochen) ggf. auf 2 senken; bei viel Historie (>1 Monat)
          eher auf 5 erhoehen fuer robustere Faktoren.
        - faktor_min/faktor_max: Kappt Ausreisser (z.B. durch Messfehler, Schnee auf
          Panel, kurzzeitige Verschattung). Falls die Anlage an manchen Stunden
          systematisch nur einen kleinen Bruchteil der Prognose erreicht (z.B. durch
          Teilverschattung), faktor_min ggf. auf 0.1 senken.
        - halbwertszeit_tage: Nach wie vielen Tagen ein historischer Datenpunkt nur
          noch halb so stark gewichtet wird (exponentielle Aktualitaets-Gewichtung).
          Kuerzer (z.B. 5) fuer schnellere Reaktion auf Aenderungen (Verschmutzung,
          Jahreszeitenwechsel); laenger (z.B. 20) fuer stabilere, rauschaermere Faktoren.
          Bei Erhoehung der DB-Aufbewahrung (siehe loesche_bis) auf deutlich mehr als
          60 Tage sollte halbwertszeit_tage eher verkuerzt werden, damit alte,
          saisonal nicht mehr passende Tage nicht zu viel Gewicht behalten.
        """
        prognose_dict = {zeit: watt for zeit, _, watt, *_ in Basis}
        produktion_dict = {zeit: watt for zeit, _, watt, *_ in Produktion}

        heute = max(
            (datetime.strptime(z, "%Y-%m-%d %H:%M:%S") for z in prognose_dict),
            default=self.now
        )

        # (faktor, gewicht) je Uhrzeit sammeln, statt nur faktor - fuer gewichteten Median
        faktoren_nach_stunde = defaultdict(list)

        for zeit in prognose_dict:
            if zeit not in produktion_dict:
                continue
            # Grenzwertige Punkte (<=100W) werden AUSGESCHLOSSEN statt mit faktor=1.0
            # verwaessert zu werden - gerade Uebergangsstunden (Sonnenauf-/-untergang)
            # sollen den Median nicht kuenstlich Richtung 1.0 ziehen
            if produktion_dict[zeit] <= 100 or prognose_dict[zeit] <= 100:
                continue

            faktor = produktion_dict[zeit] / prognose_dict[zeit]
            faktor = max(faktor_min, min(faktor_max, faktor))  # Ausreisser kappen

            zeit_dt = datetime.strptime(zeit, "%Y-%m-%d %H:%M:%S")
            alter_tage = (heute - zeit_dt).days
            gewicht = 0.5 ** (alter_tage / halbwertszeit_tage)

            uhrzeit = zeit[11:]  # z.B. '05:00:00'
            faktoren_nach_stunde[uhrzeit].append((faktor, gewicht))

        median_faktoren = {}
        for uhrzeit, werte_gewichte in faktoren_nach_stunde.items():
            # Mindestanzahl Datenpunkte fordern - sonst keine Korrektur (faktor=1.0)
            if len(werte_gewichte) < min_samples:
                continue
            median_faktoren[uhrzeit] = self._gewichteter_median(werte_gewichte)

        Opt_Prognose = []
        for zeit in prognose_dict:
            uhrzeit = zeit[11:]
            faktor = median_faktoren.get(uhrzeit, 1.0)
            neue_prognose = round(prognose_dict[zeit] * faktor)
            Opt_Prognose.append((zeit, "Prognose", neue_prognose, '0', ''))

        return(Opt_Prognose)



    def apply_tageskorrektur(self, Produktion, Prognose, min_werte=2, max_werte=3,
                             schwelle=5, faktor_min=0.1, neuer_faktor=3.0,
                             korrektur_unter=0.7, korrektur_bis=1.0,
                             trend_daempfung=0.5, rueckkehr_stunden=3.0, intensitaet=1.0,
                             staerke_oben=0.75, min_werte_oben=3):
        """Gleicht die Prognose jeder Stunde mit der davor erzielten Produktion desselben
        Tages ab - fuer ALLE Tage der Prognose (auch vergangene).

        Fuer Stunde t zaehlt nur die Produktion VOR t (Wissensstand der Ladeberechnung in
        dieser Stunde). Gleiche Eingabe -> gleiche Ausgabe, unabhaengig von der Uhrzeit.

        Faktor:
        - Es werden die letzten 2 bis 3 gueltigen Stunden (Produktion UND Prognose > schwelle)
          verwendet. Fehlen am Tagesbeginn Werte, wird mit den letzten Stunden des Vortages
          aufgefuellt.
        - Faktor = gewichtete Summe(Produktion) / gewichtete Summe(Prognose); die juengste
          Stunde zaehlt am staerksten (neuer_faktor=3.0 -> Gewichte 1, 3, 9).
        - Korrekturstaerke (in BEIDE Richtungen): Gemessen wird der Abstand zu 1.0 ueber
          fe = Faktor (Prognose zu hoch) bzw. 1/Faktor (Prognose zu niedrig). Bei
          fe <= korrektur_unter wird voll korrigiert, ab korrektur_bis gar nicht, dazwischen
          laeuft die Staerke linear von 1 auf 0 aus. So gibt es keinen Sprung, wenn der
          Faktor um die Schwelle schwankt. korrektur_bis <= korrektur_unter ergibt die
          harte Schwelle (an/aus). Standard 0.7 / 1.0: Faktor 0.7 bzw. 1.43 und
          weiter weg = volle Korrektur.
        - min_werte_oben (3): Eine Anhebung der Prognose gibt es erst, wenn mindestens
          so viele gueltige Stunden des Tages selbst vorliegen (Vortag zaehlt nicht mit).
        - staerke_oben (0.75): Anhebungen der Prognose werden nur zu diesem Anteil
          angewendet. Die Produktion einer Stunde ueberschaetzt oft den Folgewert
          (Wolkenluecke, Morgenanstieg); Absenkungen sind verlaesslicher.
        - intensitaet (aus weather.ini [env] Tageskorrektur): 0 = aus, 1 = voll, dazwischen
          wird die errechnete Korrektur nur anteilig angewendet.

        Trend (z.B. Schnee taut ab): Mit 3 Werten des Tages, deren Einzelfaktoren stetig
        steigen und noch unter 1.0 liegen, wird die Steigung je Stunde (gedaempft mit
        trend_daempfung) fortgeschrieben, maximal bis 1.0.

        Rueckkehr: Der Abstand des Faktors zu 1.0 klingt exponentiell ab (Zeitkonstante
        rueckkehr_stunden) - ab der letzten Messstunde, bzw. ab Tagesbeginn (erste Stunde mit
        Prognose > schwelle), wenn die Werte nur vom Vortag stammen.
        """
        if intensitaet <= 0:
            return list(Prognose)

        fmt = "%Y-%m-%d %H:%M:%S"
        prog = {z: w for z, _, w, *_ in Prognose}

        # Tagesbeginn je Tag: erste Stunde mit Prognose > schwelle (Bezug fuer Vortagswerte)
        tagesbeginn = {}
        for z in sorted(prog):
            if prog[z] > schwelle and z[:10] not in tagesbeginn:
                tagesbeginn[z[:10]] = datetime.strptime(z, fmt)

        # Gueltige (Zeit, Produktion, Prognose)-Stunden je Tag, zeitlich sortiert
        paare_tag = defaultdict(list)
        for zeit, _, watt, *_ in sorted(Produktion, key=lambda x: x[0]):
            p = prog.get(zeit)
            if p is None or watt <= schwelle or p <= schwelle:
                continue
            paare_tag[zeit[:10]].append((zeit, watt, p))

        print_level = basics.getVarConf('env', 'print_level', 'eval')
        akt_Std = self.now.strftime("%Y-%m-%d %H:00:00")

        Korrigiert = []
        for entry in Prognose:
            zeit = entry[0]
            tag = zeit[:10]
            paare = [x for x in paare_tag.get(tag, []) if x[0] < zeit]
            n_heute = len(paare)

            # Tagesbeginn: mit den letzten gueltigen Stunden des Vortages auffuellen
            if n_heute < min_werte:
                gestern = (datetime.strptime(tag, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
                paare = paare_tag.get(gestern, [])[-(max_werte - n_heute):] + paare

            if len(paare) < min_werte:
                Korrigiert.append(entry)
                continue

            paare = paare[-max_werte:]
            n_heute = min(n_heute, len(paare))
            zeiten = [datetime.strptime(z, fmt) for z, _, _ in paare]
            t_letzte = zeiten[-1]

            gewichte = [neuer_faktor ** i for i in range(len(paare))]
            summe_prod = sum(g * w for g, (_, w, _) in zip(gewichte, paare))
            summe_prog = sum(g * p for g, (_, _, p) in zip(gewichte, paare))
            faktor = max(faktor_min, summe_prod / summe_prog)
            # Anhebung erst ab min_werte_oben eigenen Stunden des Tages (zu 2 Werten im
            # Morgenanstieg ist der Faktor zu unsicher); Absenkung schon ab min_werte
            if faktor > 1.0 and n_heute < min_werte_oben:
                Korrigiert.append(entry)
                continue

            # Korrekturstaerke: voll unter korrektur_unter, linear auslaufend bis korrektur_bis;
            # symmetrisch fuer Prognose zu hoch (faktor < 1) und zu niedrig (faktor > 1)
            fe = faktor if faktor <= 1.0 else 1.0 / faktor
            if fe >= max(korrektur_bis, korrektur_unter):
                Korrigiert.append(entry)
                continue
            staerke = 1.0 if fe <= korrektur_unter else \
                (korrektur_bis - fe) / (korrektur_bis - korrektur_unter)

            # Zeitpunkt, auf den sich das Niveau (gewichteter Faktor) bezieht
            t_ref = t_letzte - timedelta(hours=sum(
                g * (t_letzte - t).total_seconds() / 3600 for g, t in zip(gewichte, zeiten)
            ) / sum(gewichte))

            # Trend: nur mit 3 Werten des Tages, stetig steigend und noch unter 1.0
            steigung = 0.0
            einzel = [w / p for _, w, p in paare]
            if (n_heute >= 3 and einzel[-1] < 1.0
                    and all(a < b for a, b in zip(einzel, einzel[1:]))):
                dauer = (zeiten[-1] - zeiten[0]).total_seconds() / 3600
                if dauer > 0:
                    steigung = trend_daempfung * (einzel[-1] - einzel[0]) / dauer

            t = datetime.strptime(zeit, fmt)
            f = faktor + steigung * (t - t_ref).total_seconds() / 3600
            if steigung:
                f = min(f, 1.0)

            # Rueckkehr zu 1.0: ab letzter Messstunde (heute) bzw. ab Tagesbeginn (nur Vortagswerte)
            ref = t_letzte if paare[-1][0].startswith(tag) else tagesbeginn.get(tag)
            if ref is not None:
                d = max(0.0, (t - ref).total_seconds() / 3600)
                f = 1.0 + (f - 1.0) * math.exp(-d / rueckkehr_stunden)
            if f > 1.0:
                staerke = staerke * staerke_oben   # Anhebung vorsichtiger als Absenkung
            f = 1.0 + (f - 1.0) * staerke * intensitaet

            if print_level >= 3 and zeit == akt_Std:
                print("DEBUG Tageskorrektur %s: %d Werte (%d vom Tag), Faktor %.3f, "
                      "Steigung/h %.3f, Staerke %.2f, angewendet %.3f"
                      % (zeit, len(paare), n_heute, faktor, steigung, staerke, f))

            Korrigiert.append((zeit, entry[1], round(entry[2] * f), entry[3], entry[4]))
        return Korrigiert

    def _get_tageskorrektur_intensitaet(self):
        """Liest weather.ini [env] Tageskorrektur: 0 = aus, 1 = voll, dazwischen anteilig.
        Fehlt der Eintrag oder ist er ungueltig, gilt 1 (voll = bisheriges Verhalten)."""
        try:
            wert = float(basics.getVarConf('env', 'Tageskorrektur', 'eval'))
        except Exception:
            # optionaler Eintrag: je nach Konfig-Implementierung fehlt er als KeyError,
            # None oder Text - in allen Faellen gilt der Standard
            return 1.0
        if wert != wert:  # NaN
            return 1.0
        return min(1.0, max(0.0, wert))

    def store_forecast_result(self):
        print_level = basics.getVarConf('env','print_level','eval')
        ForecastCalcMethod = basics.getVarConf('env','ForecastCalcMethod','str')
        tageskorrektur = self._get_tageskorrektur_intensitaet()
        conn = sqlite3.connect('weatherData.sqlite')
        cursor = conn.cursor()
    
        # 'Basis', 'Prognose', 'Median', 'Produktion' ausschließen, da sie nicht zur Mittelbildung verwendet werden
        query = f"""
            SELECT Zeitpunkt, Prognose_W, Gewicht
            FROM weatherData
            WHERE
                Prognose_W IS NOT NULL AND
                Gewicht > 0 AND
                Quelle NOT IN ('Basis', 'Prognose', 'Median', 'Produktion')
            ORDER BY Zeitpunkt ASC
        """
        cursor.execute(query)
        rows = cursor.fetchall()

        stundenwerte = defaultdict(list)
        akt_Std = self.now.strftime("%H:00:00")
        akt_tag_Std = self.now.strftime("%Y-%m-%d %H:00:00")
        von_tag = '2222-01-01'

        # DB-Prognosewerte aufbereiten: (wert, gewicht)-Paare je Stunde sammeln,
        # statt den Wert gewicht-mal in eine Liste zu kopieren - das erlaubt
        # Fliesskomma-Gewichte (z.B. 1.35), nicht nur ganzzahlige.
        for zeit_str, wert, gewicht in rows:
            zeit = datetime.fromisoformat(zeit_str)
            akt_tag = zeit.strftime("%Y-%m-%d")
            if akt_tag < von_tag: von_tag = akt_tag
            stunde = zeit.replace(minute=0, second=0, microsecond=0)
            if (wert > 10):
                try:
                    gewicht = float(gewicht)
                except (ValueError, TypeError):
                    gewicht = 0.0
                if gewicht > 0:
                    stundenwerte[stunde].append((wert, gewicht))

        result = {}
        result_basis = {}
        for stunde in sorted(stundenwerte):
            werte_gewichte = stundenwerte.get(stunde)
            if werte_gewichte:
                zeit_str = stunde.strftime("%Y-%m-%d %H:%M:%S")

                # Statistische Auswertungen nach ForecastCalcMethod
                if ( 'median' in ForecastCalcMethod):
                    result[zeit_str] = round(self._gewichteter_median(werte_gewichte))
                elif ( 'mittel' in ForecastCalcMethod):
                    result[zeit_str] = round(self._gewichteter_mittelwert(werte_gewichte))
                elif ( 'min' in ForecastCalcMethod):
                    result[zeit_str] = round(min(w for w, g in werte_gewichte))
                elif ( 'max' in ForecastCalcMethod):
                    result[zeit_str] = round(max(w for w, g in werte_gewichte))
                else:
                    print("ERROR: Es wurde keine zulässige ForecastCalcMethod gefunden!!!")
                    exit()

        DB_data = []
        Prognose = []
        # Produktion aus PV_Daten.sqlite holen
        Produktion = self.get_produktion_result(von_tag)
        DB_data.extend(Produktion)

        loesche_quelle=''
        if ( '+' in ForecastCalcMethod):
            # Ermittelte Prognosedaten als Basis
            Basis = []
            Basis.extend([(ts, 'Basis', val, '0', '') for ts, val in result.items()])
            # 1. Tagesanpassung: Basis jeder Stunde (auch vergangener Tage) mit der davor
            #    erzielten Produktion des jeweiligen Tages abgleichen
            #    (ab 2 Werten mit 2, ab 3 Werten mit 3 Werten).
            #    Die tagesangepasste Basis wird als 'Basis' gespeichert, sie entspricht damit
            #    dem Ergebnis ohne '+' (nur ohne die langfristige Optimierung).
            #    Die Rohwerte der Wetterdienste (z.B. 'solcast.com') bleiben unberuehrt:
            #    es wird nur die berechnete Basis (neue Liste, Quelle 'Basis') korrigiert.
            Basis_Tag = self.apply_tageskorrektur(Produktion, Basis, intensitaet=tageskorrektur)
            DB_data.extend(Basis_Tag)
            # 2. Langfristige Optimierung (Faktor je Uhrzeit aus der Historie) auf der
            #    tagesangepassten Basis: lernt nur die Abweichung, die die Tagesanpassung
            #    nicht schon ausgleicht.
            Prognose = self.get_opt_prognose(Produktion, Basis_Tag)
        else:
            # Ermittelte Prognosedaten direkt als Prognose speichern, mit Tagesanpassung
            # (ab 2 Werten mit 2, ab 3 Werten mit 3 Werten).
            Prognose.extend([(ts, 'Prognose', val, '0', '') for ts, val in result.items()])
            Prognose = self.apply_tageskorrektur(Produktion, Prognose, intensitaet=tageskorrektur)
            loesche_quelle='Basis'

        # Prognose immer in DB
        DB_data.extend(Prognose)
            
        # Speichern der Resultate  in DB
        self.storeWeatherData_SQL(DB_data, 'Basis, Prognose, Produktion', -1, loesche_quelle)
        conn.close()

        # Prognose per MQTT senden (Schalter mqttsteuerung in CONFIG/default.ini), ein Fehler stört das Speichern nicht
        try:
            import FUNCTIONS.mqtt
            FUNCTIONS.mqtt.MQTT().prognose_senden()
        except Exception as e:
            print("ERROR: MQTT nicht möglich: ", e)

        return()

    def getSQLcurrentDayProduction(self, database):
        verbindung = None
        try:
            verbindung = sqlite3.connect(database)
            zeiger = verbindung.cursor()
            sql_anweisung = "SELECT MAX(DC_Produktion)- MIN(DC_Produktion) AS DC_Produktion from pv_daten where Zeitpunkt LIKE '" + self.now.strftime("%Y-%m-%d")+"%';"
            zeiger.execute(sql_anweisung)
            row = zeiger.fetchall()
            currentDayProduction = round(row[0][0]/1000,1)
        except (sqlite3.Error, TypeError, IndexError):
            # DB/Tabelle fehlt (sqlite3.Error), keine Zeilen (IndexError) oder
            # keine Werte heute: MAX/MIN = NULL (TypeError)
            currentDayProduction = 0
        finally:
            if verbindung is not None:
                verbindung.close()

        return (currentDayProduction)

    def sum_pv_data(self, pvdaten_dict):
        # Prognosedaten für mehrere Strings addieren
        # 1. Daten aus allen Blöcken zusammenfassen und Werte addieren
        daten_dict = {}

        for block in pvdaten_dict:
            for zeit, quelle, wert, flag, kommentar in pvdaten_dict.get(block, []):
                key = (zeit, quelle)
                if key in daten_dict:
                    daten_dict[key]['wert'] += wert
                else:
                    daten_dict[key] = {'wert': wert, 'flag': flag, 'kommentar': kommentar}

        # 2. Ergebnisliste ohne Blöcke erzeugen
        dict_watts = []
        for (zeit, quelle), info in daten_dict.items():
            dict_watts.append((zeit, quelle, info['wert'], info['flag'], info['kommentar']))

        # Ergebnis nach Zeit sortieren
        dict_watts.sort(key=lambda x: x[0])

        return(dict_watts)
