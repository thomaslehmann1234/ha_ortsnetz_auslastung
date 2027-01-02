# Ortsnetz-Auslastung für Home-Assistant-Admins

Diese Anleitung richtet sich an Personen, die eine Home-Assistant-Instanz betreuen. Die Integration sendet die gemessenen Phasenspannungen und den Standort deiner Instanz an die Ortsnetz-Auslastung-API. Optional lassen sich unter anderem Minimum, Maximum und Durchschnitt der Phasenspannungen und der Netzfrequenz übertragen. Die erste Messung erfolgt nach dem vollständigen Start von Home Assistant, danach alle fünf Minuten.

## Inhalt

- [Voraussetzungen](#voraussetzungen)
- [Installation über den Marketplace](#1-stabile-integration-über-den-marketplace-installieren)
- [Ältere Home-Assistant-Versionen bis 2026.10 (HACS)](#2-ältere-home-assistant-versionen-bis-202610-hacs)
- [Integration einrichten](#3-integration-einrichten)
- [Notstrommeldungen](#notstrommeldungen)
- [Minimum, Maximum und Durchschnitt](#minimum-maximum-und-durchschnitt)
- [Veraltete Messwerte](#veraltete-messwerte)
- [Prüfung und Fehlerbehebung](#prüfung-und-fehlerbehebung)
- [API-Beschreibung](API.md)

## Ortsnetz-Auslastung

[Ortsnetz-Auslastung](https://www.ortsnetz-auslastung.de) visualisiert Spannungsmessungen, Netzfrequenzen und standortübergreifende Statistiken aus freiwillig teilnehmenden PV-Anlagen in Deutschland.

Für eine Karte der öffentlichen Messpunkte steht zusätzlich das Community-Projekt [Ortsnetz Map](https://github.com/BeGiBue/ha-ortsnetz-auslastung) bereit.

## Voraussetzungen

- Home Assistant. Ab Version 2026.11 ist der Marketplace integriert; für ältere Versionen bis 2026.10 wird [HACS](https://hacs.xyz/) benötigt.
- Mindestens eine numerische `sensor`-Entität für eine gemessene Phase; Spannungswerte mit kompatibler Einheit, z. B. `229.8 V` oder `229800 mV`. Nicht gemessene Phasen bleiben leer oder erhalten direkt `-1`.

Beim Einrichten legt die Integration zusätzlich die Entitäten **Netzspannungsstatus** und **Batteriespeicherempfehlung** an; ihre Werte erscheinen nach der ersten erfolgreichen Übertragung. Der Netzspannungsstatus ist der jeweils schlechteste Phasenstatus (`Normal`, `Warnung` oder `Kritisch`); die Attribute `L1`, `L2` und `L3` zeigen die Einzelbewertungen. Die Batteriespeicherempfehlung ist bei Überspannung `Laden`, bei Unterspannung `Entladen` und bei normaler Spannung `Keine Aktion`. Bei gleichzeitiger Über- und Unterspannung hat `Entladen` Vorrang. Beide Werte kommen in der Antwort der bestehenden Messübertragung zurück und erzeugen keinen zusätzlichen API-Aufruf. Schlägt eine Übertragung auch im zweiten Versuch fehl oder wird sie wegen eines fehlenden, veralteten oder unplausiblen Spannungswerts übersprungen, sind beide Entitäten nicht verfügbar, bis die API wieder einen gültigen Wert liefert.

- Optional: Eine numerische Forecast-Sensor-Entität mit dem erwarteten PV-Tagesertrag in kWh
- Optional: Eine numerische Sensor-Entität für die Netzfrequenz mit kompatibler Einheit, z. B. `50.01 Hz` oder `50010 mHz`
- Vom Server-Admin bereitgestellte öffentliche API-Adresse per HTTPS

Die Integration benötigt numerische Sensorwerte. Liefert ein ausgewählter Phasenspannungs-Sensor `unknown`, `unavailable` oder Text, wird die gesamte Übertragung übersprungen und protokolliert. Fehlende oder ungültige optionale Messwerte werden dagegen einzeln ausgelassen.

Gemessene Phasenspannungen müssen zwischen 150 und 300 V liegen. Liefert ein ausgewählter Sensor genau `-1`, wird diese Phase von der Bewertung ausgeschlossen. Mindestens eine Phase muss einen gültigen Spannungswert liefern; andere ungültige oder nicht verfügbare Werte verhindern weiterhin die Übertragung. Ausgeschlossene Phasen erscheinen in den Statusattributen `L1`, `L2` und `L3` als `unavailable`. Gesamtstatus und Batterieempfehlung bleiben für die gemessenen Phasen verfügbar.

Für jede Phase kannst du einen Spannungs-Sensor auswählen oder direkt `-1` eintragen. Ein geleertes Feld schließt die Phase ebenfalls aus; die Integration überträgt dafür `-1`. Mindestens eine Phase muss einem Sensor zugeordnet bleiben. Beispielsweise erfasst `sensor.spannung_l1` zusammen mit `-1` für L2 und L3 eine einphasige Messung. Bereits ausgewählte Sensoren lassen sich unter **Konfigurieren** wieder entfernen. Fällt ein weiterhin ausgewählter Sensor aus oder liefert einen ungültigen Wert, wird die gesamte Messung übersprungen und ein Fehler protokolliert; die Phase wird nicht automatisch ausgeschlossen.

> **Wichtig:** Wähle für L1, L2 und L3 immer die Spannungs-Sensoren des Smartmeters deiner PV-Anlage aus. Wähle auch die Netzfrequenz bevorzugt vom selben Smartmeter. Andere Spannungs- oder Frequenzwerte, etwa von Steckdosen, Wechselrichtern oder einzelnen Geräten, bilden die Netzqualität am Anschluss nicht zuverlässig ab und dürfen nicht verwendet werden.

## 1. Stabile Integration über den Marketplace installieren

Die stabile Integration ist für den regulären Einsatz empfohlen und im Katalog des Marketplace verfügbar. Ein benutzerdefiniertes Repository ist nicht erforderlich. Der [Marketplace](https://www.home-assistant.io/integrations/marketplace/) ist seit Version 2026.11 fester Bestandteil von Home Assistant; HACS muss dafür nicht mehr installiert werden.

[![Stabile Integration im Marketplace öffnen.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=thomaslehmann1234&repository=ha_ortsnetz_auslastung&category=integration)

Mit dem Button öffnest du die stabile Integration direkt im Marketplace. Alternativ manuell:

1. Öffne **Einstellungen → Marketplace**.
2. Suche nach **Ortsnetz-Auslastung**.
3. Öffne die Integration und wähle **Installieren**.

Beim ersten Öffnen zeigt der Marketplace einen Hinweis zu Inhalten aus der Community; bestätige ihn, um Inhalte installieren zu können. Danach öffnet Home Assistant direkt die Einrichtung der Integration. Ein Neustart ist für die erstmalige Installation nicht erforderlich. Nach einem Update der Integration musst du Home Assistant neu starten; Home Assistant weist dich darauf hin.

Bestehende Installationen werden beim Update von HACS auf Home Assistant 2026.11 automatisch übernommen. Konfiguration und Entitäten bleiben erhalten.

Das separate [Beta-Repository](https://github.com/thomaslehmann1234/ha_ortsnetz_auslastung_beta) dient ausschließlich zum Testen kommender Änderungen. Stable und Beta können nicht gleichzeitig in derselben Home-Assistant-Instanz installiert sein.

## 2. Ältere Home-Assistant-Versionen bis 2026.10 (HACS)

Home Assistant 2026.10 und älter enthalten den Marketplace noch nicht. Dort installierst du die stabile Integration weiterhin über [HACS](https://hacs.xyz/). Der Button aus Abschnitt 1 funktioniert auch dort.

1. Öffne **HACS** in Home Assistant.
2. Suche nach **Ortsnetz-Auslastung**.
3. Öffne die Integration und wähle **Herunterladen**.
4. Öffne **Einstellungen → System**, wähle oben rechts das Ein/Aus-Menü und dann **Home Assistant neu starten**. Bestätige den Neustart und warte, bis Home Assistant wieder vollständig erreichbar ist.
5. Fahre mit dem [Einrichten](#3-integration-einrichten) fort.

## 3. Integration einrichten

1. Öffne **Einstellungen → Geräte & Dienste**.
2. Klicke auf **Integration hinzufügen**.
3. Suche nach **Ortsnetz-Auslastung**.
4. Fülle die Felder aus:

   | Feld | Wert |
   | --- | --- |
   | API-Adresse | `https://www.ortsnetz-auslastung.de` oder `https://www.ortsnetz-auslastung.de/v1/measurements` |
   | Privater Messpunkt-Schreib-Token | Optional. Wird vom Server-Admin für einen bestehenden Messpunkt ausgestellt und schaltet gerundete Uploads frei. |
   | Sensor L1 | Sensor-Entität für Phase L1; alternativ `-1` oder leer zum Ausschließen |
   | Sensor L2 | Sensor-Entität für Phase L2; alternativ `-1` oder leer zum Ausschließen |
   | Sensor L3 | Sensor-Entität für Phase L3; alternativ `-1` oder leer zum Ausschließen |
   | Anlagengröße (kWp) | Optional, für die Forecast-Übertragung erforderlich. Tatsächlich installierte Nennleistung der PV-Anlage in Kilowatt-Peak, z. B. `9.8` mit Punkt als Trenner. |
   | PV-Forecast heute (kWh) | Optionaler Forecast-Sensor für den erwarteten PV-Ertrag des aktuellen Tages; wird nur mit konfigurierter Anlagengröße übertragen |
   | Smartmeter Hersteller / Typ | Optionales, durchsuchbares Dropdown mit freier Eingabe (maximal 120 Zeichen). Vorhandene eigene Einträge bleiben erhalten. Die Angabe wird nur im Adminbereich der Ortsnetz-Auslastung angezeigt. |
   | **Publish battery and grid power at the measurement point** | Off by default. See [Publish energy data](docs/energy-data-publication.md). |
   | Netzfrequenz (Hz) | Optionaler Frequenz-Sensor des Smartmeters; Hz, mHz und kHz werden automatisch in Hz umgerechnet |
   | [Höchstalter von Spannung und Netzfrequenz](#veraltete-messwerte) | Neue Einrichtung: 180 Minuten. Bei bestehenden Installationen ist die Prüfung zunächst aus (`0`). Einstellbar von 0 bis 1440 Minuten. |
   | [Notstromstatus übertragen](#notstrommeldungen) | Optionaler Schalter. Zum Senden einschalten. |
   | Notstrom-Statussensor und Zustände | Optionaler `sensor` oder `binary_sensor`. Bei einem Statussensor die aktiven und inaktiven Zustände zuordnen. Bei einem Binärsensor kann die Zuordnung umgekehrt werden. |
   | Batterie-Ladezustand / SOC (%) | Optionaler Sensor für den aktuellen Ladezustand, 0 bis 100 % |
   | Nutzbare Batteriekapazität (kWh) | Optional, 0 bis einschließlich 150 kWh; Dezimalwerte sind erlaubt. Tatsächliche nutzbare Kapazität eintragen, nicht den aktuellen Energieinhalt. Kein Wert ist vorbelegt. `0` ist ein gültiger Wert, ein leeres Feld entfernt die Angabe. |
   | Netzleistung gesamt (W) | Optionaler Sensor für die gesamte Wirkleistung am Hausanschluss: positiv = Netzbezug, negativ = Einspeisung |
   | Breitengrad / Längengrad | Standardmäßig der Home-Assistant-Standort; bei Bedarf überschreiben |

5. Bestätige die Einrichtung.

Die Smartmeter-Auswahl wird lokal mit der Integration ausgeliefert und benötigt keine Online-Abfrage. Grundlage ist die bereinigte Stromzähler-Liste der [Tasmota Smart Meter Descriptors](https://tasmota.github.io/docs/Smart-Meter-Interface/#smart-meter-descriptors), ergänzt um gängige PV-Smartmeter. Die Liste ist keine Kompatibilitätsgarantie: Entscheidend sind weiterhin die verfügbaren Spannungs-Sensoren am Hausanschluss. Nicht gelistete Modelle können direkt im selben Feld eingegeben werden; das Feld darf auch leer bleiben.

### Notstrommeldungen

Wähle unter **Konfigurieren** den passenden Statussensor und schalte **Notstromstatus übertragen** ein. Bei neuen Einträgen ist der Schalter zunächst aus. Beim Ausschalten bleiben Sensor und Zustandszuordnungen gespeichert.

- Ein `binary_sensor` meldet standardmäßig bei `on` aktiven Notstrom und bei `off` Netzbetrieb. Meldet dein Sensor dagegen `on` bei vorhandenem Netz, aktiviere **Zustand umkehren (nur Binärsensoren)**. Der Schalter ist standardmäßig aus.
- Für einen `sensor` ordnest du mindestens einen aktiven und einen inaktiven Zustand zu. Unbekannte, nicht verfügbare oder nicht zugeordnete Zustände gelten bei beiden Sensortypen als unbekannt.
- Die Integration sendet den Status im Fünf-Minuten-Takt und zusätzlich sofort bei einem Zustandswechsel. Eine Statusmeldung ist auch bei ausgefallenen Spannungssensoren möglich. Bei aktivem Notstrom setzt sie die drei Phasenwerte auf `-1` und lässt Netzfrequenz und Netzleistung weg.
- Bei fehlender Verbindung speichert Home Assistant bestätigte Notstromwechsel lokal über einen Neustart hinweg. Bei der nächsten erfolgreichen Übertragung sendet die Integration zuerst den aktuellen Zustand, dann die gespeicherten Wechsel mit ihrem ursprünglichen Zeitstempel und ohne Spannungswerte. Einträge werden nach 70 Stunden verworfen. Zwischenliegende Zeitfenster werden nicht nachträglich aufgefüllt. Wechsel, die Home Assistant während eines eigenen Ausfalls nicht beobachtet, können nicht nachgemeldet werden.
- Die öffentliche Karte zeigt aktive Notstrommeldungen mit einem durchgestrichenen Stecker. Das Symbol zeigt auch manuell ausgelösten Inselbetrieb an. **Jetzt** lädt die aktuellen Meldungen sofort. Home Assistant und die Internetverbindung müssen für die Übertragung verfügbar sein.

#### Beispiel für Sigenergy

Wähle **Grid connection status** und prüfe die tatsächlichen Werte unter **Entwicklerwerkzeuge → Zustände**. Die Schreibweise hängt von der installierten Sigenergy-Integration ab.

| Zuordnung | Mögliche Sensorwerte |
| --- | --- |
| Notstrom aktiv, manuell | `Off Grid (Manual)` oder `off_grid_manual` |
| Notstrom aktiv, automatisch | `Off Grid (Auto)` oder `off_grid_auto` |
| Notstrom nicht aktiv | `On grid` oder `on_grid` |

Beide Inselbetriebsarten melden denselben Status. Die [API-Beschreibung](API.md#notstrom-aktiv) erläutert die übertragenen Werte.

### Weitere Messfelder

SOC, Batteriekapazität und Netzleistung sind für alle Nutzer direkt sichtbar und ausdrücklich optional. Die übrigen neuen Angaben stehen im standardmäßig eingeklappten Bereich **Weitere Messfelder (optional)**. Dieser lässt sich bei der Einrichtung und später unter **Konfigurieren** aufklappen:

| Weitere Messfelder | Auswahl |
| --- | --- |
| Leistungsfaktor gesamt | Vorhandener Sensor mit einem Wert von 0 bis 1 oder in Prozent |
| Scheinleistung gesamt | Vorhandener Sensor in VA oder kVA |
| Stromstärke L1, L2, L3 | Je ein vorhandener Sensor in A oder mA |
| [Spannung L1, L2, L3: Minimum, Maximum, Durchschnitt](#minimum-maximum-und-durchschnitt) | Automatisch berechnen oder vorhandene 5-Minuten-Statistiksensoren mit kompatibler Spannungseinheit zuordnen |
| [Netzfrequenz: Minimum, Maximum, Durchschnitt](#minimum-maximum-und-durchschnitt) | Automatisch berechnen oder vorhandene 5-Minuten-Statistiksensoren in Hz, mHz oder kHz zuordnen |

Alle zusätzlichen Messfelder können leer bleiben. Die Integration nutzt nur die zugeordneten Sensoren und fragt keine zusätzlichen Geräte ab. Netzleistung darf nicht durch Wechselrichterleistung oder die Leistung nur einer Phase ersetzt werden. Sensoren mit umgekehrtem Vorzeichen müssen vor der Auswahl passend umgerechnet werden. kW werden nach W, kVA nach VA, mA nach A und ein Leistungsfaktor in Prozent nach 0 bis 1 umgerechnet.

### Minimum, Maximum und Durchschnitt

Für jede Phase L1, L2 und L3 sowie für die Netzfrequenz gibt es drei optionale Statistikfelder. **Durchschnitt**, **Mittelwert** und die englische Beschriftung **Mean** bezeichnen hier denselben Wert; das API-Feld endet auf `_avg`.

**Automatisch (ohne zusätzliche Statistik-Helfer):** Aktiviere unter **Konfigurieren** den Schalter **5-Minuten-Statistik automatisch berechnen** (auch bei der Einrichtung verfügbar, standardmäßig aus). Die Integration erfasst gemeldete Messwerte der bereits ausgewählten Spannungssensoren und der optionalen Netzfrequenz. Änderungen und erneute Meldungen eines unveränderten Werts zählen jeweils als eine Messung; der Mittelwert ist der arithmetische, nicht zeitgewichtete Mittelwert dieser Meldungen. Pro Messgröße wird nur ein Satz aus Minimum, Maximum und Mittelwert übermittelt. Sobald für eine Messgröße mindestens ein manueller Statistiksensor zugeordnet ist, hat diese gesamte manuelle Gruppe Vorrang; automatische und manuelle Werte werden nicht gemischt.

Die erste reguläre Übertragung nach fünf Minuten kann die automatische Statistik enthalten. Neustart, Neuladen und Notstrom unterbrechen die Erfassung; bei konfiguriertem Notstromstatus muss der Netzbetrieb während des ganzen Intervalls bestätigt sein. Ungültige Meldungen, nicht gemessene Phasen und Messgrößen ohne gültige Meldung werden ausgelassen. Eine aktuelle gültige Quellmessung ist weiterhin erforderlich. Die Auflösung hängt von den Meldungen des Smartmeters an Home Assistant ab; die Integration kann keine schnelleren, nicht gemeldeten Spannungsspitzen rekonstruieren. Es werden keine neuen Entitäten angelegt und keine zusätzlichen API-Aufrufe ausgeführt.

**Manuell (wie bisher):** Dieses Beispiel für die `configuration.yaml` berechnet Minimum, Maximum und Mittelwert für L1 über die letzten fünf Minuten. Ersetze `sensor.spannung_l1` durch deinen Spannungssensor.

```yaml
sensor:
  - platform: statistics
    name: "Spannung L1 Minimum 5 min"
    entity_id: sensor.spannung_l1
    state_characteristic: value_min
    max_age:
      minutes: 5

  - platform: statistics
    name: "Spannung L1 Maximum 5 min"
    entity_id: sensor.spannung_l1
    state_characteristic: value_max
    max_age:
      minutes: 5

  - platform: statistics
    name: "Spannung L1 Mittelwert 5 min"
    entity_id: sensor.spannung_l1
    state_characteristic: mean
    max_age:
      minutes: 5
```

Füge die drei Listeneinträge unter einem bestehenden `sensor:` ein. Bei `sensor: !include sensors.yaml` kommen die Einträge ab `- platform` in die `sensors.yaml`. Für L2, L3 und Netzfrequenz verwende jeweils eigene Namen und den passenden Quellsensor. [Issue #70](https://github.com/thomaslehmann1234/datenerfassung-ortsnetz-auslastung/issues/70)

1. Öffne bei der Einrichtung oder unter **Einstellungen → Geräte & Dienste → Ortsnetz-Auslastung → Konfigurieren** den Bereich **Weitere Messfelder (optional)**.
2. Ordne jedem gewünschten Minimum-, Maximum- und Mittelwert-Feld einen vorhandenen Statistiksensor zu.
3. Speichere die Konfiguration. Die Werte werden mit der nächsten gültigen Messung übertragen.

| Messgröße | Minimum: API-Feld | Maximum: API-Feld | Durchschnitt: API-Feld | Übertragene Einheit |
| --- | --- | --- | --- | --- |
| Spannung L1 | `l1_v_min` | `l1_v_max` | `l1_v_avg` | V |
| Spannung L2 | `l2_v_min` | `l2_v_max` | `l2_v_avg` | V |
| Spannung L3 | `l3_v_min` | `l3_v_max` | `l3_v_avg` | V |
| Netzfrequenz | `grid_frequency_hz_min` | `grid_frequency_hz_max` | `grid_frequency_hz_avg` | Hz |

Bei manueller Zuordnung müssen die ausgewählten Sensoren Minimum, Maximum und arithmetischen Durchschnitt über dasselbe **fünfminütige Messintervall** bereitstellen. Tageswerte oder Werte seit dem letzten Gerätestart passen nicht zu diesem Intervall. Die Sensoren für die aktuellen Phasenspannungen bleiben unabhängig davon erforderlich; Statistikwerte ersetzen sie nicht.

Du kannst auch nur einzelne Statistikfelder manuell zuordnen; die übrigen Felder dieser Messgröße bleiben dann leer. Alle verfügbaren Werte einer Messgröße müssen `Minimum <= Durchschnitt <= Maximum` erfüllen, auch wenn nur zwei Werte vorhanden sind. Bei einem Widerspruch lässt die Integration die Statistikfelder dieser Messgröße weg und schreibt einen Hinweis ins Protokoll; die übrige Messung wird weiterhin gesendet.

Die automatische Spannungsstatistik verwendet wie die aktuelle Phasenspannung Werte von 150 bis 300 V. Für manuell zugeordnete Spannungsstatistiken sind Werte größer 0 bis einschließlich 500 V zulässig; `-1` kennzeichnet einen nicht gemessenen Wert. Frequenzstatistiken müssen zwischen 45 und 55 Hz liegen; dort ist `-1` nicht zulässig. Fehlende Statistikwerte werden nicht durch `0` ersetzt. Die vollständige Feldbeschreibung steht in der [API-Dokumentation](API.md#dynamische-messwerte).

### Einheiten und Validierung

Spannung und Netzfrequenz werden anhand des Sensorattributs `unit_of_measurement` automatisch in V beziehungsweise Hz umgerechnet: beispielsweise `230000 mV → 230 V` und `50010 mHz → 50.01 Hz`. Auch kV und µV sowie kHz werden unterstützt. Das gilt ebenso für die optionalen Minimum-, Maximum- und Mittelwerte. Die Plausibilitätsprüfung erfolgt nach der Umrechnung. Numerische Sensorwerte ohne Einheit werden weiterhin als V beziehungsweise Hz behandelt; der Wert `-1` bleibt bei Spannungen der Marker für eine nicht gemessene Phase.

Fehlende oder ungültige optionale Werte werden mit einem Protokollhinweis ausgelassen, ohne die Spannungsübertragung zu verhindern. Das gilt auch für widersprüchliche Statistikwerte (`min <= avg <= max`); bei 0 VA wird der Leistungsfaktor weggelassen. Genau `-1` bleibt bei phasenbezogenen Spannungsstatistiken und Stromstärken der Marker für nicht gemessene Werte. Nicht verfügbare optionale Werte werden nicht durch `0` ersetzt; SOC und Netzleistung dürfen aber tatsächlich 0 sein.

Bei einer Basis-URL ergänzt die Integration automatisch `/v1/measurements`. Eine bereits vollständige Endpunkt-URL bleibt unverändert.

### Veraltete Messwerte

Fällt ein Messgerät aus, bleibt in Home Assistant je nach Integration der letzte Wert stehen. Damit er nicht weiter als aktuelle Messung gesendet wird, prüft die Integration das Alter der Phasenspannungen und der Netzfrequenz:

- Maßgeblich ist, wann der Sensor zuletzt gemeldet hat (`last_reported`), auch wenn der Wert dabei gleich geblieben ist.
- Manche Integrationen, zum Beispiel MQTT, melden unveränderte Werte nicht erneut. Ein gültiger Messwert desselben Geräts und derselben Integration, etwa die Leistung, gilt dann als Lebenszeichen. Diagnosewerte, unbekannte Zustände und nicht verfügbare Sensoren zählen nicht. Sensoren ohne Gerätezuordnung werden einzeln geprüft.
- Ändert sich dabei länger als das Höchstalter kein einziger dieser Messwerte, etwa bei einer MQTT-Steckdose ohne Last, pausiert die Übertragung bis zur nächsten Änderung. In diesem Fall das Höchstalter erhöhen oder die Prüfung mit `0` ausschalten.
- Ist eine ausgewählte Spannungsquelle veraltet, pausiert die Übertragung bis zum nächsten gültigen Bericht dieser Quelle. Das Protokoll nennt die betroffenen Sensoren. Ein eingerichteter Notstromstatus wird weiterhin ohne Spannungswerte gemeldet.
- Ist nur die Quelle der Netzfrequenz veraltet, fehlen die Frequenz und ihre Statistikwerte. Die Spannungen werden weiterhin gesendet.

Meldet dein Smartmeter laufend neue Werte, kannst du das Höchstalter unter **Konfigurieren** senken, zum Beispiel auf 15 Minuten. PV-Forecast, SOC, Leistung und die weiteren Messfelder werden nicht auf ihr Alter geprüft.

### Übertragung und Änderungen

Die Integration wartet beim HA-Neustart auf den vollständigen Start von Home Assistant. Danach sendet sie die erste Messung und startet den Fünf-Minuten-Timer. Ist Home Assistant bei der Einrichtung oder beim Neuladen der Integration bereits gestartet, wird sofort gesendet. Einzelne Sensoren können trotzdem noch nicht verfügbar sein; dafür gelten weiterhin die beschriebenen Prüfungen. Die Kartenansicht aktualisiert sich im Live-Modus alle 15 Minuten; ein manuelles Neuladen zeigt den neuen Standort sofort.

PV-Forecast und Anlagengröße können leer bleiben. Ohne konfigurierte Anlagengröße lässt die Integration einen ausgewählten Forecast weg und schreibt einen Hinweis ins Protokoll; die Spannungswerte werden weiterhin übertragen. Dasselbe gilt für Forecasts über dem API-Limit von 10 kWh je kWp pro Tag. Bei gültigen Angaben wird der spezifische Forecast-Ertrag als `Forecast (kWh) ÷ Anlagengröße (kWp) = kWh/kWp/Tag` berechnet. Die Integration verlässt sich nicht auf eine möglicherweise bereits serverseitig gespeicherte Anlagengröße, sondern sendet die konfigurierte Größe zusammen mit dem Forecast.

Wenn du unter **Konfigurieren** die Batteriekapazität, die PV-Anlagengröße oder
das Smartmeter-Modell leerst und speicherst, sendet die Integration mit der
nächsten gültigen Messung ausdrücklich JSON-`null`. Der gespeicherte Serverwert
wird dadurch gelöscht. Dafür ist der aktualisierte Server erforderlich; ältere
Server behalten den bisherigen Wert. Wird ein Feld im API-Request weggelassen,
bleibt sein gespeicherter Wert erhalten. Nach dem Leeren der PV-Anlagengröße
werden auch keine Forecasts mehr gesendet. Historische Messwerte und Forecasts
bleiben gespeichert.

## Prüfung und Fehlerbehebung

Bei HTTP `403` (Standortsperre) und `422` (abgelehnte Messung) erfolgt kein unmittelbarer Wiederholungsversuch. Beide Statussensoren werden sofort als nicht verfügbar markiert. Der nächste reguläre Sendeversuch erfolgt nach fünf Minuten. Bei anderen Übertragungsfehlern bleibt der zweite Versuch nach fünf Sekunden bestehen.

Nach der Einrichtung sollten die Daten nach spätestens fünf Minuten auf der Karte erscheinen. Home-Assistant-Protokolle findest du unter **Einstellungen → System → Protokolle**.

| Meldung | Ursache und Lösung |
| --- | --- |
| `403 Forbidden` | Dieser Standort wurde durch den Server-Admin gesperrt. Standortangaben prüfen oder den Server-Admin kontaktieren. |
| `422` / `Messung abgelehnt` | Die API hat die Messung abgelehnt. Sensorwerte und Konfiguration prüfen. |
| `Spannungssensor … ist nicht verfügbar` | Eine ausgewählte Sensor-Entität hat keinen numerischen Wert. Entität und Einheit prüfen. |
| `Netzfrequenz-Sensor … ist nicht verfügbar` | Der Frequenz-Sensor liefert keinen numerischen Hz-Wert. Entität und Einheit prüfen. |
| `sendet keine Spannungswerte` / `sendet keine Netzfrequenz` | Die genannten Sensoren haben länger als das [Höchstalter](#veraltete-messwerte) nichts gemeldet. Messgerät und dessen Verbindung prüfen; meldet es nur selten, das Höchstalter erhöhen. |
| `PV-Forecast wird nicht gesendet: Anlagengröße (kWp) fehlt` | Unter **Konfigurieren** die tatsächliche PV-Anlagengröße eintragen oder den Forecast-Sensor entfernen. Spannungswerte werden weiterhin gesendet. |
| Kein Standort auf der Karte | Mindestens fünf Minuten warten, Karte neu laden und die HA-Protokolle prüfen. Besteht das Problem weiter, Zeitpunkt und Fehlermeldung an den Server-Admin geben. |

API-Adresse, Sensoren, Koordinaten und PV-Angaben können nach der Einrichtung unter **Einstellungen → Geräte & Dienste → Ortsnetz-Auslastung → Konfigurieren** angezeigt und geändert werden. Der Standort wird beim ersten Messwert automatisch aus den Koordinaten erkannt.

## Sensorübersetzungen und bestehende Automationen

Die Sensornamen und die Zustandsanzeige stehen auf Deutsch und Englisch zur Verfügung. Intern verwenden beide Sensoren sprachunabhängige Zustandswerte; Home Assistant übersetzt diese für die Anzeige. Die API-Ampelfarben `green`, `yellow` und `red` werden dazu in `normal`, `warning` und `critical` umgewandelt.

Beim Update bleiben bestehende Entitäts-IDs und selbst vergebene Namen erhalten. Automationen, Skripte und Templates, die bisher deutsche Zustandswerte vergleichen, müssen auf die folgenden Werte umgestellt werden:

| Bisheriger Wert | Neuer interner Wert |
| --- | --- |
| `Normal` | `normal` |
| `Warnung` | `warning` |
| `Kritisch` | `critical` |
| `Laden` | `charge` |
| `Entladen` | `discharge` |
| `Keine Aktion` | `none` |

Auch die Phasenattribute `L1`, `L2` und `L3` liefern jetzt `normal`, `warning` oder `critical`. Ihre Attributnamen bleiben unverändert. Vergleiche in Automationen verwenden die internen Werte, auch wenn die Oberfläche weiterhin die deutschen Texte anzeigt.

## Datenschutz

Die Integration übermittelt Koordinaten, Zeitstempel, die drei Spannungswerte, Netzfrequenz sowie Angaben zu PV-Anlage und Forecast. Nur bei entsprechender Konfiguration kommen SOC, Batteriekapazität, Netzleistung und die weiteren Messfelder hinzu. Optional wird Hersteller und Typ des Smartmeters übertragen. Die öffentliche Karte zeigt Koordinaten nur gerastert mit etwa 100 Metern Genauigkeit. Für gerundete Uploads stellt der Server-Admin einen privaten Schreib-Token für den bestehenden Messpunkt aus. Trage ihn unter **Konfigurieren → Privater Messpunkt-Schreib-Token** ein. Beim Verknüpfen sendet Home Assistant einmal die gespeicherten Koordinaten. Anschließend verwendet die Integration die bestätigte öffentliche Kennung und Rasterposition zusammen mit dem privaten Token. Messpunkt und Historie bleiben erhalten. Ohne Token verwendet die Integration bis zur Umstellung des Messpunkts den bisherigen Uploadpfad.

Wenn du die Notstromübertragung einschaltest, wird der gemeldete Status am Messpunkt auf der öffentlichen Karte sichtbar.

## Projekt unterstützen

Du möchtest das Projekt unterstützen? [Sponsor werden über Ko-fi](https://ko-fi.com/thomaslehmann1234).

## Kontakt

Fragen zur Integration, zur Datenübermittlung oder zu einem Standort bitte an [thomas.lehmann@gmx.info](mailto:thomas.lehmann@gmx.info).
