from datetime import datetime, timedelta
import json
import FUNCTIONS.functions

class progladewert:
    def __init__(self, data, WR_Kapazitaet, reservierungdata_tmp, MaxLadung, Einspeisegrenze, aktuelleBatteriePower, Eigen_Opt_Std_arry, basics_instance):
        self.now = datetime.now()
        self.data = data
        self.WR_Kapazitaet = WR_Kapazitaet
        self.reservierungdata_tmp = reservierungdata_tmp
        self.MaxLadung = MaxLadung
        self.Einspeisegrenze = Einspeisegrenze
        self.aktuelleBatteriePower = aktuelleBatteriePower
        self.Eigen_Opt_Std_arry = Eigen_Opt_Std_arry
        self.DEBUG_Ausgabe = ''
        # Bereits existierende basics-Instanz speichern
        self.basics = basics_instance

    def getPrognose(self, Stunde):
            # Spalte 1 und 2 von self.reservierungdata_tmp aufaddieren
            reservierungdata = dict()
            for key in self.reservierungdata_tmp:
                # hier nur die Reservierungsdaten der Stunden aufaddieren
                # 'ManuelleSteuerung' enthält nur Steuercode
                if (key != 'ManuelleSteuerung'):
                    Res_Feld = 0
                    i = 0
                    for key2 in self.reservierungdata_tmp[key]:
                        if(i<2):
                            try:
                                Res_Feld += int(float(self.reservierungdata_tmp[key][key2]))
                            except (ValueError, TypeError, OverflowError):
                                Res_Feld += 0
                        i += 1
                    reservierungdata[key] = Res_Feld
            if self.data['result']['watts'].get(Stunde):
                data_fun = self.data['result']['watts'][Stunde]
                # Prognose ohne Abzug der Reservierung fürs Logging
                getPrognose_Logging = data_fun
                # Prognose auf PVPower des GEN24 begrenzen
                if (self.WR_Kapazitaet * 1.14 < data_fun): data_fun = int(self.WR_Kapazitaet * 1.14 )
                # Wenn Reservierung eingeschaltet und Reservierungswert vorhanden von Prognose abziehen.
                # NUR für berechnung Ladewert, nicht fürs Logging
                if (reservierungdata.get(Stunde)):
                    data_fun = data_fun - reservierungdata[Stunde]
                    # Minuswerte verhindern
                    if ( data_fun< 0): data_fun = 0
                getPrognose = data_fun
            else:
                getPrognose = 0
                getPrognose_Logging = 0
            return getPrognose, getPrognose_Logging
    
    def getLadewertinGrenzen(self, Ladewert):
            # aktuellerLadewert zwischen 0 und MaxLadung halten
            if Ladewert < 0: Ladewert = 0
            if (Ladewert > self.MaxLadung): Ladewert = self.MaxLadung
    
            return Ladewert
    
    def get_FesteEntladegrenze(self, FesteEntladegrenze_string):
        values = FesteEntladegrenze_string.split(";")
        num_values = len(values)
        # Aktuelle Minute innerhalb der Stunde (0-59)
        current_minute = datetime.now().minute
        # Intervallgröße in Minuten
        interval_size = 60 / num_values
        # Index berechnen (z.B. bei 4 Werten: 0 für 0-14 Min, 1 für 15-29 Min, usw.)
        index = int(current_minute // interval_size)
        # Entsprechenden Wert zurückgeben
        self.DEBUG_Ausgabe += "\nDEBUG FesteEntladegrenze index " + str(index) + " = " + str(values[index])
        # Auch '500.0' und leere/ungültige Werte (= 0) vertragen, wie in get_Verbrauchsgrenze
        try:
            wert = int(float(values[index]))
        except (ValueError, OverflowError):
            wert = 0
        return wert, self.DEBUG_Ausgabe

    def get_Verbrauchsgrenze(self, Verbrauchsgrenze_string):
        # Wie get_FesteEntladegrenze, aber für die Spalte "Verbrauchsgrenze Entladung" (Res_Feld1):
        # positiver Wert = Verbrauchsgrenze, negativer Wert = Einspeisung (minimale Entladung in W).
        # Evtl. viertelstündliche Werte "a;b;c;d" (4 Werte = Viertelstunden, 2 Werte = halbe Stunden).
        values = Verbrauchsgrenze_string.split(";")
        num_values = len(values)
        current_minute = datetime.now().minute
        interval_size = 60 / num_values
        index = int(current_minute // interval_size)
        # Auch "-3000.0" (Zahl aus der DB) und leere/ungültige Werte (= 0) vertragen
        try:
            wert = int(float(values[index]))
        except (ValueError, OverflowError):
            wert = 0
        # Nur die eigene Debug-Zeile zurückgeben (nicht self.DEBUG_Ausgabe), sonst steht der frühere Text im Controller doppelt im Log
        return wert, "\nDEBUG Verbrauchsgrenze index " + str(index) + " = " + str(values[index])

    def getEinspeiseschwelle(self, surplus_liste, kapa_Wh, max_ladung):
            # Schwelle L (Watt) bestimmen, so dass die Summe der Ladeleistung oberhalb von L
            # (je Stunde min(Ueberschuss - L, max_ladung) * Dauer in h) genau kapa_Wh entspricht.
            # Alles was die Prognose ueber L liegt, geht in den Akku (exaktes Peakshaving),
            # die Ladeleistung ist dabei nie groesser als max_ladung.
            # surplus_liste: [(Ueberschuss_W, Dauer_h), ...] - ausschliesslich aus der Prognose berechnet.
            if not surplus_liste:
                return 0.0

            def geladen(L):
                return sum(min(max_ladung, max(0, s - L)) * h for s, h in surplus_liste)

            hoechster = float(max(s for s, _ in surplus_liste))
            # Akku voll: nichts laden
            if kapa_Wh <= 0:
                return hoechster
            # Reicht der Ueberschuss (mit Begrenzung auf max_ladung) nicht fuer die Kapazitaet: alles laden
            if geladen(0.0) <= kapa_Wh:
                return 0.0
            lo, hi = 0.0, hoechster
            for _ in range(40):
                mid = (lo + hi) / 2
                if geladen(mid) > kapa_Wh:
                    lo = mid
                else:
                    hi = mid
            return hi

    def getLadewert(self, BattVollUm, Grundlast, alterLadewert, BattKapaWatt_akt, MaxLadung, BattKapaWatt_akt_voll=None):
            # BattKapaWatt_akt_voll: freie Kapazität OHNE Kürzung durch SOC-Begrenzung (PrognoseLimit_SOC),
            # damit nur ein wirklich voller Akku MaxLadung ergibt und die SOC-Begrenzung (Ladewert 0) erhalten bleibt.
            if BattKapaWatt_akt_voll is None: BattKapaWatt_akt_voll = BattKapaWatt_akt
            # alle Prognosewerte zwischen aktueller Stunde und 22:00 lesen
            format_Tag = "%Y-%m-%d"
            # aktuelle Stunde und aktuelle Minute
            Akt_Std = int(datetime.strftime(self.now, "%H"))
            Akt_Minute = int(datetime.strftime(self.now, "%M"))
            BatSparFaktor = self.basics.getVarConf('Ladeberechnung','BatSparFaktor','eval')
            strompreis_einspeisegrenze = self.basics.getVarConf('Ladeberechnung','strompreis_einspeisegrenze','eval')
    
            # Gesamte Tagesprognose, Tagesüberschuß aus Prognose ermitteln
            i = Akt_Std
            Pro_Ertrag_Tag = 0
            Grundlast_Sum = 0
            groestePrognose = 0
            Stunden_sum = 0.0001
            Zwangs_Ladung = 0
            # Prognose-Ueberschuesse je (Rest-)Stunde fuer die Einspeiseschwelle (BatSparFaktor < 0)
            surplus_liste = []
            ueberschuss_jetzt_W = 0
            self.DEBUG_Ausgabe += "\nDEBUG *************** Berechnung Abzugswert: \n"
    
            # in Schleife Prognosewerte bis BattVollUm durchlaufen
            while i < BattVollUm:
                Std = datetime.strftime(self.now, format_Tag)+" "+ str('%0.2d' %(i)) +":00:00"
                Prognose_arr = self.getPrognose(Std)
                # Prognose - Reserverung
                Prognose = Prognose_arr[0]
                # Prognose gesamt
                Prognose_all = Prognose_arr[1]
                Grundlast_fun = Grundlast
                Einspeisegrenze_fun = self.Einspeisegrenze
                Prognose_fun = Prognose
                BattKapaWatt_akt_fun = BattKapaWatt_akt
                Stunden_fun = 1
    
                # wenn nicht zur vollen Stunde, Wert anteilsmaessig
                if i == Akt_Std:
                    Prognose_fun = int((Prognose / 60 * (60 - Akt_Minute)))
                    Grundlast_fun = int((Grundlast / 60 * (60 - Akt_Minute)))
                    Einspeisegrenze_fun = int((self.Einspeisegrenze / 60 * (60 - Akt_Minute)))
                    Stunden_fun = (60-Akt_Minute)/60
    
                # Ueberschuss als Leistung (W) und Dauer (h) nur aus der Prognose
                ueberschuss_W = max(0, Prognose - Grundlast)
                surplus_liste.append((ueberschuss_W, Stunden_fun))
                if i == Akt_Std:
                    ueberschuss_jetzt_W = ueberschuss_W

                Pro_Ertrag_Tag += Prognose_fun
                # Groesste Prognose ermitteln
                if groestePrognose < Prognose_fun:
                    groestePrognose = Prognose_fun
    
                # Alles über WR_Kapazitaet bzw. Einspeisegrenze von BattKapaWatt_akt abziehen,
                # da dies nicht für die Prognoseberechnung zur Verfügung steht.
                # Prognose wird in Funktion getPrognose auf WR_Kapazitaet * 1.1 begrenzt
                Zwangs_Ladung_fun = 0
                if (Prognose > self.WR_Kapazitaet):
                    Zwangs_Ladung_fun = Prognose - self.WR_Kapazitaet

                Zwangs_Ladung_fun2 = (Prognose - self.Einspeisegrenze - Grundlast)
                if (Zwangs_Ladung_fun2 > Zwangs_Ladung_fun):
                    Zwangs_Ladung_fun = Zwangs_Ladung_fun2

                # KORREKTUR: Den Wert auf die verbleibende Zeit der Stunde skalieren!
                if Zwangs_Ladung_fun < 0: Zwangs_Ladung_fun = 0
                Zwangs_Ladung_fun = Zwangs_Ladung_fun * Stunden_fun

                Zwangs_Ladung += Zwangs_Ladung_fun
                Stunden_sum += Stunden_fun
                Grundlast_Sum += Grundlast_fun
    
                self.DEBUG_Ausgabe += "DEBUG ##Schleife## Stunden_sum: " + str(round(Stunden_sum, 3)) + ", Prognose: " + str(round(Prognose,2)) + ", Pro_Ertrag_Tag: " + str(round(Pro_Ertrag_Tag,2)) + "\n"
    
                i += 1
    
            Std = datetime.strftime(self.now, format_Tag)+" "+ str('%0.2d' %(i)) +":00:00"
            Prognose_Std_nach_BattVollUm = self.getPrognose(Std)
            BattKapaWatt_akt_fun = BattKapaWatt_akt - Zwangs_Ladung
            if Stunden_sum < 0.1: Stunden_sum = 0.1

            # Wenn BatSparFaktor <= 0: exaktes Peakshaving nach Prognose mit 10% Puffer.
            # Der Wert des Faktors spielt keine Rolle, nur das Vorzeichen.
            # Einspeiseschwelle L aus der Prognose bestimmen, nur der Anteil ueber L geht in den Akku,
            # die Ladeleistung ist nie groesser als MaxLadung.
            if (BatSparFaktor <= 0):
                PEAK_PUFFER = 0.10
                Kapa_Peak = max(0, BattKapaWatt_akt) * (1 + PEAK_PUFFER)
                if not surplus_liste:
                    # keine Prognosestunden mehr bis BattVollUm -> volle Ladung (wie bisher)
                    Einspeiseschwelle = 0.0
                    aktuellerLadewert = self.MaxLadung
                else:
                    # Zwangs_Ladung nicht abziehen, die Spitzen sind in surplus_liste bereits enthalten
                    Einspeiseschwelle = self.getEinspeiseschwelle(surplus_liste, Kapa_Peak, self.MaxLadung)
                    aktuellerLadewert = int(min(self.MaxLadung, max(0, ueberschuss_jetzt_W - Einspeiseschwelle)))

                self.DEBUG_Ausgabe += "DEBUG >>>>Peakshaving >> Einspeiseschwelle L, Ueberschuss jetzt: " + str(round(Einspeiseschwelle)) + " " + str(round(ueberschuss_jetzt_W)) + "\n"
                self.DEBUG_Ausgabe += "DEBUG >>>>Peakshaving >> Kapazitaet inkl. Puffer, aktuellerLadewert: " + str(round(Kapa_Peak)) + " " + str(aktuellerLadewert) + "\n"
                LadewertGrund = "Prognoseberechnung Peakshaving (Einspeiseschwelle " + str(round(Einspeiseschwelle)) + " W)"

            # Wenn BatSparFaktor > 0 Ladeberechnung durch BatSparFaktor
            else:
                if (BattKapaWatt_akt_fun < 0): BattKapaWatt_akt_fun = 0
    
                # Wenn Ladewert ohne BatSparFaktor größer MaxLadung = MaxLadung, damit der Akku auch voll wird
                aktuellerLadewert_1 = int(BattKapaWatt_akt_fun / Stunden_sum)
                if(aktuellerLadewert_1 > self.MaxLadung):
                    aktuellerLadewert = self.MaxLadung
                else:
                    aktuellerLadewert = int(aktuellerLadewert_1 * BatSparFaktor)
                LadewertGrund = "Prognoseberechnung BatSparFaktor"

                # Um morgens auf Null zu stellen
                org_WRSchreibGrenze_nachOben = self.basics.getVarConf('Ladeberechnung','WRSchreibGrenze_nachOben','eval')
                if (aktuellerLadewert < org_WRSchreibGrenze_nachOben*0.7 and BatSparFaktor < 1):
                    LadewertGrund = "Ladewert " + str(aktuellerLadewert) + " < Grenze_nachOben * 0.7"
                    aktuellerLadewert = 0
    
            # Akku voll (keine freie Kapazität mehr): immer MaxLadung, für beide Berechnungsmethoden
            Akku_voll = (BattKapaWatt_akt_voll <= 0)
            if Akku_voll:
                aktuellerLadewert = self.MaxLadung
                LadewertGrund = "Akku voll (freie Kapazität <= 0), MaxLadung"

            # Prüfungen auf Grenzwerte für beide Berechnungsmethoden
            # Wenn größter Prognosewert je Stunde ist kleiner als GrenzwertGroestePrognose volle Ladung
            aktuellerLadewert = self.getLadewertinGrenzen(aktuellerLadewert)
            GrenzwertGroestePrognose = self.basics.getVarConf('Ladeberechnung','GrenzwertGroestePrognose','eval')
            ZeitbisBattVollUm = BattVollUm - datetime.now().hour
            # Nur bis 2 Stunden vor BattVollUm auf GrenzwertGroestePrognose pruefen
            if GrenzwertGroestePrognose > groestePrognose and ZeitbisBattVollUm > 2:
                aktuellerLadewert = self.MaxLadung
                LadewertGrund = "Größter Prognosewert " + str(groestePrognose) + " ist kleiner als GrenzwertGroestePrognose " + str(GrenzwertGroestePrognose)

            aktuellerLadewert_Prognose = aktuellerLadewert
            # Hier noch pruefen ob gesamte Prognose minus Grundlastsumme noch für Akkuladung reicht.
            # Schaltverzögerung (Hysterse)
            if (alterLadewert == self.MaxLadung):
                Pro_Ertrag_Tag_tmp = Pro_Ertrag_Tag * 0.7
            else:
                Pro_Ertrag_Tag_tmp = Pro_Ertrag_Tag + Prognose_Std_nach_BattVollUm[0]
            if((Pro_Ertrag_Tag_tmp - Grundlast_Sum) < BattKapaWatt_akt):
                aktuellerLadewert = self.MaxLadung
                LadewertGrund = "TagesPrognose - Grundlast_Summe < aktuelleBattKapazität"

            # Damit nicht noch knapp vor MaxLadung ein Wert geschrieben wird
            # Wenn aktuellerLadewert > 95% von MaxLadung dann MaxLadung
            if (aktuellerLadewert > (MaxLadung * 0.95)):
                aktuellerLadewert = MaxLadung

            # Wenn strompreis_einspeisegrenze != -999 Strompreise lesen und prüfen
            if strompreis_einspeisegrenze > -9:
                self.DEBUG_Ausgabe += f"DEBUG\nDEBUG *************** Auf negative oder niedrige Strompreise prüfen:\n"
                aktuellerLadewert, LadewertGrund = self.getLadungEinspeisegrenzeVerguetung(
                    aktuellerLadewert,
                    LadewertGrund,
                    BattVollUm,
                    strompreis_einspeisegrenze,
                    MaxLadung
                )
    
            # Voller Akku ergibt immer MaxLadung, auch nach der Strompreisprüfung
            if Akku_voll:
                aktuellerLadewert = self.MaxLadung
                LadewertGrund = "Akku voll (freie Kapazität <= 0), MaxLadung"

            return int(Pro_Ertrag_Tag), Grundlast_Sum, aktuellerLadewert, LadewertGrund, aktuellerLadewert_Prognose
    
    def getLadungEinspeisegrenzeVerguetung(self, aktuellerLadewert, LadewertGrund, BattVollUm, strompreis_einspeisegrenze, MaxLadung):

        verbindung = None
        try:
            # Strompreise bis BattVollUm aus DB lesen
            import sqlite3
            database = 'PV_Daten.sqlite'
            verbindung = sqlite3.connect(database)
            cursor = verbindung.cursor()
            now = datetime.now()

            # 1. Aktuelle Viertelstunde berechnen (abgerundet, z. B. 08:03 Uhr -> 08:00:00)
            start_viertelstunde = now.replace(
                minute=(now.minute // 15) * 15, 
                second=0, 
                microsecond=0
            )

            # 2. Zielzeitpunkt für BattVollUm (z. B. 14:00:00 Uhr)
            end_zeitpunkt = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=BattVollUm)
            if end_zeitpunkt < start_viertelstunde:
                end_zeitpunkt += timedelta(days=1)

            # 3. Preis der AKTUELLEN Viertelstunde abfragen
            cursor.execute(
                "SELECT Boersenpreis FROM strompreise WHERE Zeitpunkt = ?;", 
                (start_viertelstunde.strftime("%Y-%m-%d %H:%M:%S"),)
            )
            aktueller_preis = cursor.fetchone()
            aktueller_preis = aktueller_preis[0] if aktueller_preis else None
        
            # 4. NIEDRIGSTEN Preis von jetzt bis BattVollUm abfragen
            sql_min = """
                SELECT Boersenpreis, Zeitpunkt 
                FROM strompreise 
                WHERE Zeitpunkt >= ? AND Zeitpunkt <= ?
                ORDER BY Boersenpreis ASC 
                LIMIT 1;
            """
            cursor.execute(sql_min, (
                start_viertelstunde.strftime("%Y-%m-%d %H:%M:%S"),
                end_zeitpunkt.strftime("%Y-%m-%d %H:%M:%S")
            ))
            min_eintrag = cursor.fetchone()
        
            # Ergibt: (niedrigster_preis, zeitpunkt)
            niedrigster_preis, min_zeitpunkt = min_eintrag if min_eintrag else (None, None)

            if niedrigster_preis is None:
                raise ValueError('keine Strompreise für den Zeitraum in der Datenbank')

            # Ausgabe / Weiterverarbeitung
            if niedrigster_preis < strompreis_einspeisegrenze:
                self.DEBUG_Ausgabe += f"DEBUG >>>> Niedrigster Preis bis {BattVollUm}:00 Uhr: {niedrigster_preis} am {min_zeitpunkt}\n"
                aktuellerLadewert = 0
                LadewertGrund = f"Strompreis < {niedrigster_preis} erwartet!"
                if aktueller_preis is not None and aktueller_preis < strompreis_einspeisegrenze:
                    aktuellerLadewert = MaxLadung
                    LadewertGrund = f"Aktueller Strompreis < {niedrigster_preis}!"
                    self.DEBUG_Ausgabe += f"DEBUG >>>> Aktueller Preis angewendet: {start_viertelstunde.strftime('%H:%M')}: {aktueller_preis} < {strompreis_einspeisegrenze}\n"
                else:
                    self.DEBUG_Ausgabe += f"DEBUG >>>> Aktueller Preis NICHT angewendet: {start_viertelstunde.strftime('%H:%M')}: {aktueller_preis} > {strompreis_einspeisegrenze}\n"
            else:
                self.DEBUG_Ausgabe += f"DEBUG >>>> Kein Preis unter {strompreis_einspeisegrenze} gefunden. Niedrigster Preis {niedrigster_preis} am {min_zeitpunkt}\n"
                return aktuellerLadewert, LadewertGrund
                
        except Exception as e:
            print(f"ERROR: Es konnte kein Strompreis ermittelt werden, eventuell DynamicPriceCheck im Scheduler aktvieren!! ({type(e).__name__}: {e})")
        finally:
            if verbindung is not None:
                verbindung.close()

        return aktuellerLadewert, LadewertGrund

    def getLoggingPrognose(self, BattKapaWatt_akt):
    
            format_Tag = "%Y-%m-%d"
            Akt_Std = int(datetime.strftime(self.now, "%H"))
            Akt_Minute = int(datetime.strftime(self.now, "%M"))
            Pro_Akt_Log = 0
            i = Akt_Std
            loop = 0
            self.DEBUG_Ausgabe += "DEBUG"
            while i <= Akt_Std + 1:
                Std = datetime.strftime(self.now, format_Tag)+" "+ str('%0.2d' %(i)) +":00:00"
                Prognose_tmp = self.getPrognose(Std)
                # Prognose_Log = ohne Abzug der Reservierung
                Prognose_Log = Prognose_tmp[1]
                Pro_Akt_fun_Log = Prognose_Log
                self.DEBUG_Ausgabe += "\nDEBUG *************** Prognosemittel LOOP: " + str(loop)
                if loop == 0:
                    Pro_Akt_fun_Log = Prognose_Log * (60 - Akt_Minute) / 60
                    self.DEBUG_Ausgabe += "\nDEBUG ########### Pro_Akt: " + str(int(Pro_Akt_fun_Log)) + " REST_Akt_Minute: " + str(round(((60 - Akt_Minute) / 60),2))
                if loop == 1:
                    Pro_Akt_fun_Log = Prognose_Log * (Akt_Minute) / 60
                    self.DEBUG_Ausgabe += "\nDEBUG ########### Pro_Akt: " + str(int(Pro_Akt_fun_Log)) + " Akt_Minute: " + str(round(((Akt_Minute) / 60),2))
                Pro_Akt_Log += Pro_Akt_fun_Log
                loop += 1
                i += 1
            self.DEBUG_Ausgabe += "\nDEBUG  " + str(Std) + " Pro_Akt: " + str(int(Pro_Akt_fun_Log)) + " Prognose_gesamt: " + str(int(Pro_Akt_Log)) + "\n"
    
            return  int(Pro_Akt_Log), self.DEBUG_Ausgabe
    
    
    def setLadewert(self, fun_Ladewert, WRSchreibGrenze_nachOben, WRSchreibGrenze_nachUnten, alterLadewert):
            # Wegen ManuelleSteuerung nicht begrenzen auf MaxLadewert
            #fun_Ladewert = self.getLadewertinGrenzen(fun_Ladewert)
    
            # Schaltvezögerung
            # mit altem Ladewert vergleichen
            diffLadewert_nachOben = int(fun_Ladewert - alterLadewert)
            diffLadewert_nachUnten = int(alterLadewert - fun_Ladewert)
    
            # Wenn die Differenz in hundertstel Prozent kleiner als die Schreibgrenze nix schreiben
            ladewert_schreiben = 0
            if ( diffLadewert_nachOben > WRSchreibGrenze_nachOben ):
                ladewert_schreiben = 1
            if ( diffLadewert_nachUnten > WRSchreibGrenze_nachUnten ):
                ladewert_schreiben = 1
    
            # Wenn MaxLadung erstmals erreicht ist immer schreiben
            if (fun_Ladewert == self.MaxLadung) and (abs(diffLadewert_nachOben) > 3):
                ladewert_schreiben = 1
    
            return(ladewert_schreiben)
    
    def getSonnenuntergang(self, PV_Leistung_Watt):
        heute_str = datetime.strftime(self.now, "%Y-%m-%d")
        Sonnenuntergang = 25
        for stunde in range(15, 24):
            Std_heute = f"{heute_str} {stunde:02d}:00:00"
            Prognose = self.getPrognose(Std_heute)[1]
            if Prognose <= PV_Leistung_Watt / 50:
                Sonnenuntergang = stunde
                break
        return Sonnenuntergang

    def getSonnenaufgang(self, PV_Leistung_Watt):
        # Analog zu getSonnenuntergang: erste Stunde (vor 12 Uhr) mit Prognose > PV_Leistung_Watt/50
        i = 0
        Sonnenaufgang = 8
        gefunden = 25
        while i < 24:
            Std_morgen = datetime.strftime(self.now + timedelta(hours=i), "%Y-%m-%d %H:00:00")
            Std_morgen_only = int(datetime.strftime(self.now + timedelta(hours=i), "%H"))
            Prognose = self.getPrognose(Std_morgen)[1]
            if Std_morgen_only < 12 and Prognose > PV_Leistung_Watt / 50:
                if Std_morgen_only < gefunden:
                    gefunden = Std_morgen_only
            i  += 1
        # Ohne Prognosewerte Standardwert (8 Uhr) verwenden
        if gefunden < 25:
            Sonnenaufgang = gefunden
        return(Sonnenaufgang)

    def getPrognoseMorgen(self, MaxEinspeisung=0, i=0):
        Prognose_Summe = 0
        Ende_Nacht_Std = 0
        Stunde_bis = 24+i
        while i < Stunde_bis:
            # ab aktueller Stunde die nächsten 24 Stunden aufaddieren, da ab 24 Uhr sonst keine Morgenprognose
            Std_morgen = datetime.strftime(self.now + timedelta(hours=i), "%Y-%m-%d %H:00:00")
            akt_Std_Ende_Nacht = datetime.strftime(self.now + timedelta(hours=i-1), "%Y-%m-%d %H:00:00")
            Prognose_Summe += self.getPrognose(Std_morgen)[0]
            # Wenn Prognosesumme > 50W, dann beginnt die Produktion am nächsten TAG,
            # da erst Abends gestartet wird (Produktion < 10W)
            if Prognose_Summe > MaxEinspeisung and Ende_Nacht_Std == 0:
                Ende_Nacht_Std = akt_Std_Ende_Nacht
            i  += 1
        return(Prognose_Summe, Ende_Nacht_Std)
        
    def getEigenverbrauchOpt(self, host_ip, user, password, BattStatusProz, BattganzeKapazWatt, EigenverbOpt_steuern, MaxEinspeisung=0):
        DEBUG_Eig_opt ="\nDEBUG\nDEBUG <<<<<<<< Eigenverbrauchs-Optimierung  >>>>>>>>>>>>>"
        GrundlastNacht = self.basics.getVarConf('EigenverbOptimum','GrundlastNacht','eval')
        AkkuZielProz = self.basics.getVarConf('EigenverbOptimum','AkkuZielProz','eval')
        MindBattLad = self.basics.getVarConf('Ladeberechnung','MindBattLad','eval')
        RundungEinspeisewert = self.basics.getVarConf('EigenverbOptimum','RundungEinspeisewert','eval')
        PrognoseGrenzeMorgen = self.basics.getVarConf('EigenverbOptimum','PrognoseGrenzeMorgen','eval')
        PrognoseMorgen_arr = self.getPrognoseMorgen(MaxEinspeisung)
        PrognoseMorgen = PrognoseMorgen_arr[0]/1000
        Ende_Nacht_Std = PrognoseMorgen_arr[1]
        Eigen_Opt_Std = self.Eigen_Opt_Std_arry['HYB_EM_POWER']
        Eigen_Opt_auto = self.Eigen_Opt_Std_arry['HYB_EM_MODE']
        Backup_Reserve = self.Eigen_Opt_Std_arry['HYB_BACKUP_RESERVED']
        if Eigen_Opt_Std is None: Eigen_Opt_Std = 0
        # Wenn  Eigen_Opt_auto = 0, Eigen_Opt_Std 0 setzen, da der GEN24 noch den alten Wert liefert
        if Eigen_Opt_auto == 0: Eigen_Opt_Std = 0
    
        if Ende_Nacht_Std == 0 : Ende_Nacht_Std = datetime.strftime(self.now, "%Y-%m-%d %H:%M:%S")
        Dauer_Nacht = (datetime.strptime(Ende_Nacht_Std, '%Y-%m-%d %H:%M:%S') - (self.now  - timedelta(hours=1)))
        Dauer_Nacht_Std = Dauer_Nacht.total_seconds()/3600
        if Dauer_Nacht_Std == 0: Dauer_Nacht_Std = 0.01 # sonst Divison durch Null 
        # fast eine Stunde weniger, da dann schon Nacht vorbei ist
        Akku_Rest_Watt = ((BattStatusProz - AkkuZielProz) * BattganzeKapazWatt/100) - ((Dauer_Nacht_Std - 0.8) * GrundlastNacht)
        if(Dauer_Nacht_Std < 1.8):
            Eigen_Opt_Std_neu = int(Akku_Rest_Watt)
        else:
            Eigen_Opt_Std_neu = int(Akku_Rest_Watt/(Dauer_Nacht_Std - 0.8))
        # Schaltverzögerung (hysterese)
        if (abs(Eigen_Opt_Std) < Eigen_Opt_Std_neu): 
            #Eigen_Opt_Std_neu = int(Eigen_Opt_Std_neu * 0.8)
            Eigen_Opt_Std_neu = int(Eigen_Opt_Std_neu - RundungEinspeisewert/2)
        if (abs(Eigen_Opt_Std) > Eigen_Opt_Std_neu): 
            Eigen_Opt_Std_neu = int(Eigen_Opt_Std_neu + RundungEinspeisewert/2)

        # Eigen_Opt_Std_neu runden
        if MaxEinspeisung < RundungEinspeisewert: RundungEinspeisewert = MaxEinspeisung
        if RundungEinspeisewert == 0: RundungEinspeisewert = 0.1
        Eigen_Opt_Std_neu = int(round(Eigen_Opt_Std_neu / RundungEinspeisewert) * RundungEinspeisewert)
        if Akku_Rest_Watt < 0 or Eigen_Opt_Std_neu < 0: Eigen_Opt_Std_neu = 0
        # Hier auf MaxEinspeisung begrenzen.
        if Eigen_Opt_Std_neu > MaxEinspeisung : Eigen_Opt_Std_neu = MaxEinspeisung
        # PrognoseGrenzeMorgen pruefen
        if (PrognoseMorgen < PrognoseGrenzeMorgen and PrognoseMorgen != 0):
            Eigen_Opt_Std_neu = 0
        # In der letzten Stunde vor dem Morgengrauen und wenn AkkuZielProz nicht unterschritten, Eigen_Opt_Std für Tag stellen
        if Dauer_Nacht_Std < 1:
            # Die aktuelle Einspeisung nicht mehr verändern
            Eigen_Opt_Std_neu = Eigen_Opt_Std
            if Eigen_Opt_Std_neu <= RundungEinspeisewert:
                if ((PrognoseMorgen < PrognoseGrenzeMorgen / 2) or (BattStatusProz < MindBattLad * 0.85 )):
                    DEBUG_Eig_opt_tmp = "\nDEBUG ## >>> Bei PrognoseMorgen < PrognoseGrenzeMorgen / 2, keine Einspeisung während des Tages"
                    DEBUG_Eig_opt_tmp += "\nDEBUG ## >>> Prognose 24H+: " + str(PrognoseMorgen) + ", PrognoseGrenzeMorgen: " + str(PrognoseGrenzeMorgen) 
                    Eigen_Opt_Std_neu = 0
                elif (PrognoseMorgen < PrognoseGrenzeMorgen):
                    DEBUG_Eig_opt_tmp = "\nDEBUG ## >>> Bei PrognoseMorgen < PrognoseGrenzeMorgen, RundungEinspeisewert = Einspeisewert während des Tages"
                    DEBUG_Eig_opt_tmp += "\nDEBUG ## >>> Prognose 24H+: " + str(PrognoseMorgen) + ", PrognoseGrenzeMorgen: " + str(PrognoseGrenzeMorgen) 
                    Eigen_Opt_Std_neu = RundungEinspeisewert
                else:
                    DEBUG_Eig_opt_tmp = "\nDEBUG ## >>> Bei Prognose 24H+ > PrognoseGrenzeMorgen MaxEinspeisung während des Tages"
                    DEBUG_Eig_opt_tmp += "\nDEBUG ## >>> Prognose 24H+: " + str(PrognoseMorgen) + ", PrognoseGrenzeMorgen: " + str(PrognoseGrenzeMorgen) 
                    Eigen_Opt_Std_neu = MaxEinspeisung 
                DEBUG_Eig_opt += DEBUG_Eig_opt_tmp

            # Wenn EigenverbOpt_steuern 2 Optimierung ueber Tags = 0
            if (EigenverbOpt_steuern == 2):
                Eigen_Opt_Std_neu = 0
                DEBUG_Eig_opt += "\nDEBUG ## >>> EigenverbOpt_steuern == 2, keine Einspeisung während des Tages"

    
        DEBUG_Eig_opt += "\nDEBUG ## Dauer_Nacht_Std: " + str(round(Dauer_Nacht_Std, 2)) + ", Akku_Rest_Watt: " + str(int(Akku_Rest_Watt)) +  \
                    "\nDEBUG ## Eigen_Opt_genau: " + str(int(Akku_Rest_Watt/Dauer_Nacht_Std)) + ", Eigen_Opt_Std_neu: " + str(Eigen_Opt_Std_neu)
        # Wenn  Eigen_Opt_auto = 0, Eigenverbrauchs-Optimierung = Automatisch = 0, Manuell = 1
        if Eigen_Opt_auto == 0: Eigen_Opt_Std = 0
    
        # Einspeisung ist immer Minus, Bezug ist immer Plus!!
        Eigen_Opt_Std_neu = abs(Eigen_Opt_Std_neu) * -1
    
        return PrognoseMorgen, Eigen_Opt_Std, int(Eigen_Opt_Std_neu), Dauer_Nacht_Std, AkkuZielProz, DEBUG_Eig_opt, Backup_Reserve
    
    def getNotstromreserve(self, Akt_Std, Sonnenuntergang, Sonnenaufgang, Notstromreserve_steuern, BattStatusProz, HYB_BACKUP_RESERVED=None, print_level=0):
        """
        Ermittelt die neue Notstromreserve (Entladebegrenzung) inkl. aller Konfig-, Prognose- und Hysterese-Logik.
        Das Schreiben in den Wechselrichter bleibt im Aufrufer (inverter_interface).

        Rueckgabe: (aktiv, Neu_HYB_BACKUP_RESERVED, HYB_BACKUP_RESERVED, DEBUG_Ausgabe)
          aktiv == False: Heute keine Notstrompruefung (Steuerung aus oder weder Abend- noch Morgenfenster).
        """
        # Notstrompruefung nur abends (Stunde vor Sonnenuntergang, wie bisher)
        # und morgens in der Stunde 5 Std. vor Sonnenaufgang (nur zum Freigeben der Reserve)
        Notstrom_Abend = (Akt_Std == Sonnenuntergang-1)
        Notstrom_Morgen = (Akt_Std == Sonnenaufgang-5)
        if not (Notstromreserve_steuern >= 1 and (Notstrom_Abend or Notstrom_Morgen)):
            return False, HYB_BACKUP_RESERVED, HYB_BACKUP_RESERVED, ""

        DEBUG_Ausgabe = "\nDEBUG <<<<<<<< Notstromreserve >>>>>>>>>>>>>"

        Notstrom_Werte_tmp = json.loads(self.basics.getVarConf('Notstrom','Notstrom_Werte','str'))
        Notstrom_Werte = dict(sorted(Notstrom_Werte_tmp.items(), key=lambda item: int(item[0]), reverse=True))
        Notstromreserve_Min = self.basics.getVarConf('Notstrom','Notstromreserve_Min','eval')
        # Notstromreserve_Min kann nicht kleiner 5% sein
        if Notstromreserve_Min < 5:
            Notstromreserve_Min = 5
        # Hysterese in kWh (fester Aufschlag auf die Prognosegrenze der aktuellen Stufe)
        Notstrom_Hysterese_kWh = 2
        # Hysterese in % (Notstromreserve_steuern = 2: nur neu schreiben, wenn Akkustand >= 3% ueber/unter der Reserve)
        Notstrom_Hysterese_Proz = 3
        Prognose_24H = self.getPrognoseMorgen()[0]/1000
        if HYB_BACKUP_RESERVED is None:
            HYB_BACKUP_RESERVED = self.Eigen_Opt_Std_arry['HYB_BACKUP_RESERVED']
        # Aktuelle EntladeGrenze_Max und ProgGrenzeMorgen aus Notstrom_Werte ermitteln
        EntladeGrenze_Max = Notstromreserve_Min
        ProgGrenzeMorgen = 0
        ProgGrenze_Info = "(0+0Hyst)"
        for Notstrom_item in Notstrom_Werte:
            Grenze_Basis = int(Notstrom_item)
            # Hysterese: Die Stufe, in der die Reserve bereits steht, wird um feste 2 kWh grosszuegiger gehalten,
            # damit kleine Aenderungen der Prognose (Neuanforderung) nicht staendig umschalten
            Hysterese = 0
            if HYB_BACKUP_RESERVED == int(Notstrom_Werte[Notstrom_item]):
                Hysterese = Notstrom_Hysterese_kWh
            Grenze_tmp = Grenze_Basis + Hysterese
            if Prognose_24H < Grenze_tmp:
                EntladeGrenze_Max = int(Notstrom_Werte[Notstrom_item])
                ProgGrenzeMorgen = Grenze_tmp
                ProgGrenze_Info = f"({Grenze_Basis}+{Hysterese}Hyst)"
        Neu_HYB_BACKUP_RESERVED = Notstromreserve_Min
        if (Prognose_24H < ProgGrenzeMorgen and Prognose_24H != 0):
            Neu_HYB_BACKUP_RESERVED = EntladeGrenze_Max
        # Abends wird die Reserve nie freigegeben (nur nach Prognose einschalten bzw. Stufe aendern).
        # Die Freigabe (Notstromreserve_Min) erfolgt erst morgens, und nur vor einem Tag mit hoher Prognose.
        if Notstrom_Abend and Neu_HYB_BACKUP_RESERVED == Notstromreserve_Min:
            Neu_HYB_BACKUP_RESERVED = HYB_BACKUP_RESERVED
        if Notstrom_Morgen and Neu_HYB_BACKUP_RESERVED != Notstromreserve_Min:
            Neu_HYB_BACKUP_RESERVED = HYB_BACKUP_RESERVED
        # TEST Notstrom ohne Zwangsladung aus dem Netz
        if Prognose_24H == 0:
            Neu_HYB_BACKUP_RESERVED = HYB_BACKUP_RESERVED        
        if Notstrom_Abend and Notstromreserve_steuern > 1 and BattStatusProz < Neu_HYB_BACKUP_RESERVED:
            print ("Notstrom ohne Zwangsladung aus dem Netz")
            Neu_HYB_BACKUP_RESERVED = int(BattStatusProz)
            # aber nicht kleiner Notstromreserve_Min (ist oben bereits auf mindestens 5% begrenzt)
            if Neu_HYB_BACKUP_RESERVED < Notstromreserve_Min: Neu_HYB_BACKUP_RESERVED = Notstromreserve_Min
            # Hysterese: Notstromreserve nur neu schreiben, wenn der neue Wert (Akkustand)
            # mindestens 3% ueber oder unter der aktuell gesetzten Reserve liegt
            if abs(Neu_HYB_BACKUP_RESERVED - HYB_BACKUP_RESERVED) < Notstrom_Hysterese_Proz:
                Neu_HYB_BACKUP_RESERVED = HYB_BACKUP_RESERVED
        if print_level >= 1:
            Label = f"ProgGrenze/kWh {ProgGrenze_Info}".strip() + ":"
            print("## NOTSTROMRESERVE ##")
            print(f"Prognose nächste 24Std/kWh:  {int(Prognose_24H)}")
            print(f"{Label:<29}{ProgGrenzeMorgen}")
            print(f"Batteriereserve/%:           {HYB_BACKUP_RESERVED}")
            print(f"Neu_Batteriereserve/%:       {Neu_HYB_BACKUP_RESERVED}")
            print()

        return True, Neu_HYB_BACKUP_RESERVED, HYB_BACKUP_RESERVED, DEBUG_Ausgabe

    def getAkkuschonWert(self, BattStatusProz, BattganzeLadeKapazWatt, alterLadewert, aktuellerLadewert):
        HysteProdFakt = 3
        Ladefaktor = 1
        BattStatusProz_Grenze = 100
        DEBUG_Ausgabe = ""
        AkkuSchonGrund = ""
        Schaltverzoegerung_Diff = 2
        if BattStatusProz > 90: Schaltverzoegerung_Diff = 1
        Akkuschonung_Werte_tmp = json.loads(self.basics.getVarConf('Ladeberechnung','Akkuschonung_Werte','str'))
        Akkuschonung_Werte = dict(sorted(Akkuschonung_Werte_tmp.items(), key=lambda item: int(item[0])))
        DEBUG_Ausgabe += "DEBUG\nDEBUG <<<<<< Meldungen von Akkuschonung >>>>>>> "
        DEBUG_Ausgabe += "\nDEBUG Akkuschonung_Werte: " + str(Akkuschonung_Werte) + "\n"
        for Akkuschon_Proz in Akkuschonung_Werte: 
            # Schaltverzoegerung neu 
            if (BattStatusProz >= int(Akkuschon_Proz) - Schaltverzoegerung_Diff and ( abs((BattganzeLadeKapazWatt * float(Akkuschonung_Werte[Akkuschon_Proz])) - alterLadewert) < 3 )) or BattStatusProz >= int(Akkuschon_Proz):
                Ladefaktor = float(Akkuschonung_Werte[Akkuschon_Proz])
                AkkuSchonGrund = str(Akkuschon_Proz) + '%, Ladewert = ' + str(Akkuschonung_Werte[Akkuschon_Proz]) + 'C'
                BattStatusProz_Grenze = int(Akkuschon_Proz)

        AkkuschonungLadewert = int(BattganzeLadeKapazWatt * Ladefaktor)
        # Bei Akkuschonung Schaltverzögerung (hysterese), wenn Ladewert ist bereits der Akkuschonwert (+/- 3W) BattStatusProz_Grenze 5% runter
        if ( abs(AkkuschonungLadewert - alterLadewert) < 3 ):
            BattStatusProz_Grenze = BattStatusProz_Grenze * 0.95
            HysteProdFakt = 6

        if BattStatusProz >= BattStatusProz_Grenze:
            DEBUG_Ausgabe += "DEBUG BattStatusProz_Grenze: " + str(BattStatusProz_Grenze)
            DEBUG_Ausgabe += "\nDEBUG AkkuschonungLadewert: " + str(AkkuschonungLadewert) + "\n"
            DEBUG_Ausgabe += "DEBUG aktuellerLadewert: " + str(aktuellerLadewert) + "\n"
        return AkkuschonungLadewert, HysteProdFakt, BattStatusProz_Grenze, AkkuSchonGrund, DEBUG_Ausgabe 


    def ladeanpassung_akkuschonung(self, Akkuschonung, Batterieentlandung_steuern, BattStatusProz, BattganzeLadeKapazWatt_Akku,
                                   alterLadewert, aktuellerLadewert, aktuellePVProduktion,
                                   SOC_Proz_Grenze, PrognoseLimit_SOC, PrognoseMorgen, BattKapaWatt_akt_SOC, BattKapaWatt_akt,
                                   WRSchreibGrenze_nachOben, WRSchreibGrenze_nachUnten,
                                   DEBUG_Ausgabe, LadewertGrund, WR_schreiben, maxvolt):

        AkkuschonungLadewert = 0
        # Wenn Akkuschonung > 0 ab XX% Batterieladung mit Ladewert runter fahren, Werte auch für Zwangsladung bestimmen
        if Akkuschonung > 0 or Batterieentlandung_steuern > 1:
            # Aufruf mit self.
            Akkuschonung_dict = self.getAkkuschonWert(BattStatusProz, BattganzeLadeKapazWatt_Akku, alterLadewert, aktuellerLadewert)
            AkkuschonungLadewert = Akkuschonung_dict[0]
            HysteProdFakt = Akkuschonung_dict[1]
            BattStatusProz_Grenze_AkkuSchon = Akkuschonung_dict[2] # Umbenannt, um Verwechslung mit SOC_Proz_Grenze zu vermeiden
            AkkuSchonGrund = Akkuschonung_dict[3]
            DEBUG_Ausgabe += Akkuschonung_dict[4]

            if BattStatusProz >= BattStatusProz_Grenze_AkkuSchon:
                # Um das setzen der Akkuschonung zu verhindern, wenn aktuellePVProduktion zu wenig oder der Akku wieder entladen wird.
                if (AkkuschonungLadewert < aktuellerLadewert) and (aktuellePVProduktion * HysteProdFakt > AkkuschonungLadewert):
                    aktuellerLadewert = AkkuschonungLadewert
                    WRSchreibGrenze_nachUnten = aktuellerLadewert / 5
                    WRSchreibGrenze_nachOben = aktuellerLadewert / 5
                    # Aufruf mit self.
                    WR_schreiben = self.setLadewert(aktuellerLadewert, WRSchreibGrenze_nachOben, WRSchreibGrenze_nachUnten, alterLadewert)
                    LadewertGrund = "Akkuschonung: Ladestand >= " + AkkuSchonGrund

        # Ladung des Akku auf XX% (SOC_Proz_Grenze) begrenzen, wenn bestimmte Prognose für die nächsten 24 Std. überschritten
        # Hysterese anwenden
        # ACHTUNG: SOC_Proz_Grenze wird hier in der Methode geändert!
        SOC_Proz_Grenze_org = SOC_Proz_Grenze
        if (alterLadewert == 0):
            SOC_Proz_Grenze = SOC_Proz_Grenze - 5

        # Wenn DEBUG eingeschaltet
        if PrognoseLimit_SOC >= 0:
            DEBUG_Ausgabe+="DEBUG\nDEBUG <<<<<<<< Ladebegrenzung auf "+str(SOC_Proz_Grenze_org)+"% SOC >>>>>>>>>>>>>"
            DEBUG_Ausgabe += "\nDEBUG PrognoseMorgen: " + str(PrognoseMorgen)
            DEBUG_Ausgabe += ", PrognoseLimit_SOC: " + str(PrognoseLimit_SOC)
            DEBUG_Ausgabe += ", BattStatusProz_Grenze: " + str(SOC_Proz_Grenze_org)

        # Begrenzung auf PrognoseLimit_SOC
        if BattStatusProz >= SOC_Proz_Grenze and PrognoseLimit_SOC >= 0 and PrognoseMorgen > PrognoseLimit_SOC:
            aktuellerLadewert = 0
            # Aufruf mit self.
            WR_schreiben = self.setLadewert(aktuellerLadewert, WRSchreibGrenze_nachOben, 0, alterLadewert)
            LadewertGrund = "Akkuschonung: Ladebegrenzung auf "+str(SOC_Proz_Grenze_org)+"% SOC"

        if BattKapaWatt_akt_SOC != BattKapaWatt_akt:
            DEBUG_Ausgabe += "\nDEBUG BattKapaWatt_akt orginal: " + str(BattKapaWatt_akt)
            DEBUG_Ausgabe += ", BattKapaWatt_akt um 20% gekürzt: " + str(BattKapaWatt_akt_SOC)
            DEBUG_Ausgabe+="\nDEBUG <<<< SOC "+str(SOC_Proz_Grenze_org)+"% für Ladeberechnung AKTIV!!! >>>>"

        # Wenn Akkuschonung == 2, Ladewert bei hoher Zellspannung reduzieren
        if Akkuschonung == 2:
            Zellspannungs_Werte = self.basics.getVarConf('Ladeberechnung','Zellspannungs_Werte','str')
            Zellspannung_ein, LadewertC, Zellspannung_aus = map(float, Zellspannungs_Werte.split(",")) # ACHTUNG Strigs
            Volt_ladewert = int(BattganzeLadeKapazWatt_Akku * LadewertC)
            if((alterLadewert != Volt_ladewert) and maxvolt >= Zellspannung_ein) or ((alterLadewert == Volt_ladewert) and (maxvolt >= Zellspannung_aus or (maxvolt == 0 and BattStatusProz > 80))): 
                # or (maxvolt == 0 and BattStatusProz > 80) ==>> wenn Akku nicht erreichbar und BattStatusProz > 80, sonnst geht er nicht mehr runter
                aktuellerLadewert = Volt_ladewert
                WR_schreiben = self.setLadewert(aktuellerLadewert, WRSchreibGrenze_nachOben, 0, alterLadewert)
                LadewertGrund = f"Akkuschonung: Zellspannung zu hoch {maxvolt}"
        
        # Rückgabe der geänderten Variablen als Tupel
        return (aktuellerLadewert, WR_schreiben, LadewertGrund, DEBUG_Ausgabe, WRSchreibGrenze_nachOben, WRSchreibGrenze_nachUnten, SOC_Proz_Grenze, AkkuschonungLadewert)

    def akkuschonung_verzoegerung(self, kapazitaet_wh, stufen_dict, MaxLadung):
        """
        Berechnet die reine Verzögerung im Vergleich zur Ladung mit MaxLadung.
        """
        verlaengerung_h = 0.0
        # Ohne gültige MaxLadung keine Berechnung möglich (Division durch 0)
        if MaxLadung <= 0:
            return 0

        # Schlüssel einheitlich als int (z.B. auch "080" oder "80.0" vertragen)
        stufen_dict = {int(float(k)): v for k, v in stufen_dict.items()}

        # 1. Schwellenwerte sortieren
        schwellen = sorted(stufen_dict.keys())
        stufen_mit_ende = schwellen + [100]

        for i in range(len(schwellen)):
            start = stufen_mit_ende[i]
            ende = stufen_mit_ende[i+1]

            # Energiegehalt dieses Abschnitts (Wh)
            energie_phase = kapazitaet_wh * (ende - start) / 100

            # Leistung dieser Stufe (Faktor * Kapazität)
            faktor = float(stufen_dict[start])
            p_red = kapazitaet_wh * faktor

            # Vergleich: Wie lange dauert es mit P_red vs. Hardware-Limit?
            if p_red > 0:
                zeit_gedrosselt = energie_phase / p_red
                zeit_hardware = energie_phase / MaxLadung

                # Nur positive Differenzen (Verzögerungen) addieren
                if zeit_gedrosselt > zeit_hardware:
                    verlaengerung_h += (zeit_gedrosselt - zeit_hardware)

        # 2. Rundungslogik (Ganze Stunden, ab 0.75 aufrunden)
        if (verlaengerung_h % 1) >= 0.75:
            return int(verlaengerung_h) + 1
        else:
            return int(verlaengerung_h)
