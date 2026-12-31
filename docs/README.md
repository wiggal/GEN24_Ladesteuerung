![Logo](pics/Logo.png)

![License](https://img.shields.io/github/license/wiggal/GEN24_Ladesteuerung)
![Debian](https://img.shields.io/badge/Debian-supported-A81D33?logo=debian)
![Alpine Linux](https://img.shields.io/badge/Alpine%20Linux-3.x-0D597F?logo=alpinelinux)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python)
![PHP](https://img.shields.io/badge/PHP-8.x-777BB4?logo=php)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite)
![Chart.js](https://img.shields.io/badge/Chart.js-4.x-FF6384?logo=chartdotjs)<br>
![Raspberry Pi](https://img.shields.io/badge/Raspberry%20Pi-compatible-C51A4A?logo=raspberrypi)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker)
![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2023.1%2B-41BDF5?logo=homeassistant)
![Fronius](https://img.shields.io/badge/Fronius-GEN24-E2001A?logo=data:image/svg+xml;base64,...)
![Wattpilot](https://img.shields.io/badge/Fronius-Wattpilot-E2001A)
![OCPP](https://img.shields.io/badge/OCPP-1.6J-00A651)
## ⚡☀️ EnergyWIGGAL🔋🚘
## [📚 Wiki 📚](https://wiggal.github.io/GEN24_Ladesteuerung/)

**Programmfunktionen:**  
- Prognose basierte Ladesteuerung für Fronius Symo GEN24 Plus und Verto, um eine Einspeisebegrenzung (bei mir 70%) zu umgehen und den Akku schonend zu laden, oder eine Ladung nur bei negativen Strompreisen.
- Über die Tabelle [Ladesteuerung](#batterieladesteuerung) können große, geplante Verbräuche bei der Ladeplanung berücksichtigt und Ladeleistungen manuell eingestellt werden.
- Über die Tabelle [Entladesteuerung](#batterieentladesteuerung) kann die Entladung bzw. Zwangsladung des Akkus gesteuert werden. Auch automatisch über dynamische Strompreise.
- [Logging](#-logging) und grafische Darstellung von Prognoseberechnung, Strompreise und QZ-Bilanz (Produktion und Verbrauch).
- Akkuschonung: Um einen LFP-Akku zu schonen, kann die Ladeleistung z.B. ab 80% auf 0,2C und ab 90% auf 0,1C beschränkt werden. Es ist auch eine Reduzierung der Ladeleistung in Abhängigkeit der höchsten Zellspannung möglich.  
- [Dynamischen Strompreis](#-dynamicpricecheckpy) nutzen um bei niedrigen Preisen den Akku zu laden, mit grafischer Darstellung.  
- MQTT-Schnittstelle für den Datenaustausch mit externer Software und die Fernsteuerung des Programms (ab Version 0.44.2) ([siehe Wiki](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/MQTT.html)).  
- [Ladesteuerung des Wattpiloten](#-wallboxsteuerung), für E-Autos 🚘 über OCPP (Nach Überschuß oder Strompreis).
- [GEN24 Ladesteuerung – Home Assistant Wrapper](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/HA_README.md)
- 🔴 [Wetter](#wetter) Wetterhistorie für die geografischen Koordinaten aus CONFIG/weather.ini.
- [Grafana](#grafana-beispiele) Beschreibung zu Auswertungen mit Grafana inklusive fertige Dashboards von [@Manniene](https://github.com/Manniene).  

![new](pics/new.png)  
Ab Version: **0.44.4**
- Wetter_TAB zum Anzeigen von historischen, aktuellen und vorhergesagten Wetterdaten. 

Ab Version: **0.44.2**
- MQTT-Anbindung (BETA)

Ab Version: **0.44.1**
- Neues Prognoseskripte PVNode_WeatherData.py für https://pvnode.com/

Ab Version: **0.44.0**
- DynamicPriceCheck.py: Nun auch Netzeinspeisung aus Akku möglich.
- Prognoseberechnung berücksichtigt die Produktion der letzten drei Stunden, und passt die Prognose darauf an. Dadurch werden Situationen, wie z.B. Schnee auf den Modulen, oder örtlicher Nebel besser abgebildet.  

Ab Version: **0.43.7**
- 🚘🔒🔋 Wattpilot-Steuerung: Hausakku Entladesperre.

Ab Version: **0.43.3**
- 🚘 Wattpilot-Steuerung im NextTrip nun auch nach Strompreis.

Ab Version: **0.43.0**
- Ladesteuerung abhängig vom Strompreis, z.B. nur bei negativen Strompreisen laden.  
- Darstellung der Verbräuche von Wattpilot und Ohmpilot.  
- Strompreisquelle www.energyforecast.de eingebaut.  

![new](pics/new2.png)  

Die Ladung des Hausakkus erfolgt prognosebasiert und kann mit der Variablen „BatSparFaktor“ in der „CONFIG/charge_priv.ini“ gesteuert werden.  
Hier eine schematische Darstellung um die Auswirkung des „BatSparFaktor“ zu verdeutlichen:  
![Auswirkung des BatSparFaktor](pics/Ladewertverteilung.png)

## 💾 Installationshinweise:

Die Installation bzw. das Update kann mit dem Sktript install_gen24.sh nach dessen Download automatisch durchgeführt werden. 
Für eine manuelle Installation, bzw. genauere Installationshinweise siehe [Wiki](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/Inst_RaspPi.html).   
![new](pics/new.png)
Cronjobs werden nun unter Settings => Scheduler konfiguriert:
![Settings=>Scheduler](pics/scheduler.png)

### 🌦️ Prognoseskripte in FORECAST

Holen von den jeweiligen API-Urls die Prognosedaten, bereiten sie auf für EnergyController24, und speichern Mittelwerte in weatherData.sqlite. 

Besonderheiten:
- Bei forecast.solar kann mit einem Account die Prognose mit den Werten der Produktion aus der DB angepasst werden.  
- Bei solcast.com.au ist ein "Home User" Account erforderlich. Leider kann nur 10x am Tag angefordert werden.  
- Bei api.akkudoktor.net können Abschattungen und weitere Parameter angegeben werden.  
- Bei open-meteo.com können verschiedene Wetterdienste konfiguriert werden, kein Account nötig.  
- Bei DWD_mosmix_forecast wird aus den mosmix-Daten des DWD eine Prognose berechnet, kein Account nötig.  
- Bei pvnode.com ist ein Account notwendig, ein Abruf pro Tag ist kostenlos.  

### 📉 EnergyController.py

Berechnet den aktuell besten Ladewert aufgrund der Prognose in weatherData.sqlite und dem Akkustand und gibt sie aus. 
Mit dem Parameter "schreiben" aufgerufen (start_PythonScript.sh EnergyController.py **schreiben**) setzt es die `Maximale Ladeleistung` **per HTTP-Request** 
im Batteriemanagement des Wechselrichters. 
Die **Einspeisebegrenzung** und die **AC-Kapazität der Wechselrichters** muss hier nicht berücksichtigt werden,
da dies das Batteriemanagement des GEN24 selber regelt (auch über der definierten `Maximale Ladeleistung`!),
wenn unter Batteriemanagement - Zeitabhängige Steuerung - die Option "Erlaube Ladung bei Leistungsreduzierung" aktiviert ist.

### 💲🔌 DynamicPriceCheck.py
Es werden die günstigsten Stunden zum Laden des Akkus aus dem Netz, bzw. eines Akku Entladestopps ermittelt. 
Der Aufruf von DynamicPriceCheck.py sollte einmal stündlich am besten zwei Minuten vor der vollen Stunde erfolgen.  
Siehe hierzu Settings => Scheduler.

Die Werte werden in die Tabelle EntladeSteuerung eingetragen, und beim nächsten Aufruf von EnergyController.py auf den GEN24 geschrieben.  
Hier das Diagramm zu den dynamischen Strompreisen:
![Beispiel einer Zwangsladeberechnung](pics/Dyn_Strompreis.png)
*Einzelne Linien und Balken im Diagramm können durch Anklicken des entsprechenden Legendeneintrags ein- oder ausgeblendet werden.* 

## Webserver Installation (WebUI):  

**PHP installieren:**
```
sudo apt update && sudo apt upgrade
sudo apt install php php-sqlite3
```
Wenn PHP installiert ist, wird durch die Variable `Einfacher_PHP_Webserver = 1` (Standard) in der CONFIG/default_priv.ini beim nächsten Aufruf von `start_PythonScript.sh`
automatisch der einfache PHP-Webserver gestartet werden. Die Webseite ist dann auf Port: 2424 erreichbar (z.B.: raspberrypi:2424).  

### 📊 Logging

Beim Aufruf von `EnergyController.py schreiben` wird die Ladesteuerung und das Logging ausgeführt. 
Beim Aufruf mit dem Parameter `logging` wird nur das Logging ausgeführt, es erfolgt keine Ladesteuerung. 
Beim `logging` werden Zählerstände und ermittelte Werte in die SQLite-Datei `PV_Daten.sqlite` gespeichert, 
aus der wird dann durch html/8_tab_Diagram.php das Diagramm **QZ**-Bilanz nach **Q**uelle (wo kommt die Energie her) und **Z**iel (wo geht die Energie hin) erzeugt. 
![Grafik zur Quelle/Ziel](pics/QZ_Tag.png)
*Einzelne Linien und Balken im Diagramm können durch Anklicken des entsprechenden Legendeneintrags ein- oder ausgeblendet werden.*

### Batterieladesteuerung

![Tabelle zur Ladesteuerung](pics/Ladesteuerung.png)

Modul zur manuellen Ladesteuerung und Reservierung von größeren Mengen PV-Leistung (z.B. E-Autos).   
Alle eingetragenen Werte werden in die DB-Datei CONFIG/Prog_Steuerung.sqlite geschrieben.  

Die Einstellungen sind gültig, bis `Stunden bis "Auto":` abgelaufen ist, `Ladegrenze mit Akkuschonung` wird in dieser Zeit berücksichtigt.  

Ist **AUTO** eingestellt, wird die Reservierung von EnergyController.py berücksichtigt und die Ladesteuerung nach Prognose, und Einstellungen aus `CONFIG/charge.ini/_priv.ini` berechnet.  
Bei Einstellung **AutoOptions**, werden alle in der `html/config_priv.ini` unter [AutoOptionsFelder] eingetragenen Variablen der `CONFIG/charge.ini/_priv.ini` angezeigt, und können zeitabhängig verändert werden.  
Bei **Ladeleistung** kann eine Feste Ladeleistung in Watt für die eingestellten Stunden definiert werden. Mit dem Button `MaxLadung` kann die definierte MaxLadung aus CONFIG/charge.ini/_priv.ini eingestellt werden.   

### ForecastMgr
Im ForecastMgr können die gespeicherten Prognosedaten mit der Prognosestatistik analysiert, und evtl. gelöscht werden. Sie werden grafisch und als Tabelle dargestellt.   
![ForecastMgr](pics/ForecastMgr.png)

Die berechnete Prognose kann per API aus der Datenbank ausgelesen werden, um sie in einer anderen Anwendung (z.B. HA) einbinden zu können.  
Der Aufruf IP-raspberrypi:2424/API_forecast.php liefert ein JSON-Format wie von api.forecast.solar.  
Weitere Erklärungen stehen in der verlinkten Hilfe oder im [Wiki](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/LadeStrg.html#weatherDataManager).  

### BatterieENTladesteuerung
![Tabelle zur Entladesteuerung](pics/Entladesteuerung.png)

Unter "Feste Entladegrenze" kann die maximale Entladeleistung in Prozent der WR-Entladeleistung fest eingestellt werden.

In der Entladetabelle können Leistungen in kW zur Steuerung der Akkuentladung, bzw. zum Laden des Akkus aus dem Netz bei niedrigen Strompreisen, eingetragen werden. 
Durch einen negativen Wert in "Feste Entladegrenze" erfolgt die Zwangsladung des Akkus.  
Hier werden auch die Werte für Zwangsladungen aus dem Netz, oder Ladestopps von DynamicPriceCheck.py eingetragen.  

Weitere Erklärungen stehen in der verlinkten Hilfe oder im [Wiki](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/ENTLadeStrg.html)  

### 🚘 Wallboxsteuerung
Das Tool startet einen OCPP-Server, zu dem eine Wallbox (aktuell getestet: Fronius Wattpilot) eine Verbindung als Client herstellen kann.  
Der TAB `Wallbox` ist standardmäßig ausgeblendet, und kann in der html/config_priv.ini eingeblendet werden.  
Weitere Erklärungen stehen in der verlinkten Hilfe oder im [Wiki](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/Wallbox.html)  

![Tabelle zur Wallbox](pics/Wallbox.png)

### Settings
![Tabelle zu den Settings](pics/Settings.png)
Programmfunktionen:  
Unter Settings kann das Programm zusätzlich gesteuert werden.  

Weitere Erklärungen stehen in der verlinkten Hilfe oder im [Wiki](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/Settings.html)    

### Wetter
![Tabelle zu den Settings](pics/wetter.png)
Im TAB wird eine Wetterhistorie für die geografischen Koordinaten aus CONFIG/weather.ini angezeigt.

### Grafana Beispiele  
![Beispiele](pics/Grafana.png)

Eine [Beschreibung](../GRAFANA/Grafana_Installation_readme.pdf) und Dashboarddateien liegen im Verzeichnis GRAFANA.

----------

**News History:**  
Ab Version: **0.42.8**  
Neuer Prognosedienst DWD_mosmix_forecast.py 
Im ForecastMgr kann nun eine statistische Auswertung über die Treffsicherheit der Dienste erfolgen.  
Ab Version: **0.42.5**  
[GEN24 Ladesteuerung – Home Assistant Wrapper](https://wiggal.github.io/GEN24_Ladesteuerung/index.html?page=WIKI/HA_README.md)  
Ab Version: **0.42.4**  
Grafische CronJob-Verwaltung in der WebUI unter Settings => Scheduler, dadurch einfachere Installation und Pflege der CronJob's.  
Ab Version: **0.42.0**  
🚘 Steuerung des Wattpiloten, nun auch mit NextTrip.  
Ab Version: **0.41.7**  
Es ist nun auch eine Reduzierung der Ladeleistung in Abhängigkeit der höchsten Zellspannung möglich.  
Ab Version: **0.41.0**  
🚘 Steuerung des Wattpiloten, über OCPP.  
Ab Version: **0.40.2**  
🔄 Updatefunktion im TAB `config`, wenn das Quellverzeichnis ein Git-Repository ist.  
Ab Version: **0.40.0**  
Programm von GEN24 auf Generic Inverter angepasst, um später auch andere Inverter steuern zu können.  
Es ändert sich der Skriptname `http_SymoGen24Controller2.py` in `EnergyController.py`.  
⚠️ Die **Cronjobs** und die **default_priv.ini** müssen angepasst werden!!  
[WikiExtension_Gen24_Ladesteuerung von @killwack](https://github.com/killwack/WikiExtension_Gen24_Ladesteuerung/wiki)  
Ab Version: **0.38.1**  
Mit eigenem Skript ADDONS/Fremd_API_priv.py können Produktionswerte von fremden Erzeugern geholt und an die EnergyController24 übergeben werden.  
Ab Version: **0.38.0**  
Update auf Firmware 1.38.6-1.  
Ab Version: **0.31.0**  
 Updatefunktion im config-TAB, damit können `_priv.ini` Files mit den original ini-Files abgeglichen und upgedatet werden.  
Installationsskript install_gen24.sh für eine automatische Installation bzw. Updating.  
Ab Version: **0.30.4**  
Neues Prognoseskripte OpenMeteo_WeatherData.py für https://open-meteo.com.  
Ab Version: **0.30.2**  
Konsolidierung der Dokumentation, Hilfen und [Wiki](https://wiggal.github.io/GEN24_Ladesteuerung/) nach GitHub/Pages übernommen.  
Ab Version: **0.30.0**  
Speicherung der Prognosedaten in `weatherData.sqlite`, Berechnung der Prognose mit gespeicherten Werten.  
Mit dem verlinkten  `ForecastMgr` können die Prognosedaten gesichtet und gelöscht werden.  
