# Urbanears Connected für Home Assistant

Steuert den WLAN-Lautsprecher **Urbanears Baggen** lokal aus Home Assistant, ohne Cloud und ohne die Urbanears-App.

Entwickelt und getestet mit zwei Baggen (Firmware 1.3.26). Der **Stammen** gehört zur selben Reihe und wird bei der Suche ebenfalls erkannt, ist aber ungetestet.

*Inoffizielles Projekt, nicht mit Urbanears oder Zound Industries verbunden.*

## Funktionen

| App-Funktion | In Home Assistant |
| --- | --- |
| Ein/Aus, Lautstärke, Stumm | Mediaplayer |
| Quelle (AUX, Bluetooth, Internetradio, Spotify) | Mediaplayer → Quelle |
| Wiedergabe, Titel, Cover | Mediaplayer (je nach Quelle) |
| Equalizer-Presets (Jazz, Rock, Pop …) | Mediaplayer → Klangmodus |
| Bass und Höhen (−6 bis +6) | zwei Regler |
| Presets 1–7 abspielen | Auswahl „Preset“ oder Aktion |
| Presets speichern und löschen | Aktionen |
| Internetradio durchsuchen | Medienbrowser, inklusive Suche |
| Bluetooth-Kopplung | Taste |
| Lautsprecher umbenennen | Textfeld |
| Multiroom-Gruppe (Solo/Multi) | Mediaplayer → Gruppieren |
| Multiroom-Übertragung optimieren | Schalter |
| Neuen Lautsprecher ins WLAN bringen | Einrichtungsdialog, mit automatischer Erkennung |

### Was nicht enthalten ist

- **Links, Dateien und Sprachansagen:** Dafür gibt es den eingebauten Google-Cast-Empfänger, den Home Assistant als eigenen Mediaplayer einbindet.
- **Sleeptimer:** Die Firmware nimmt den Befehl an, ignoriert ihn aber. Eine Automation mit `media_player.turn_off` erfüllt denselben Zweck.

## Installation

Voraussetzung ist Home Assistant 2026.12 oder neuer.

**Über den Marketplace (früher HACS):** `https://github.com/NilsAla/ha-urbanears` als eigenes Repository der Kategorie *Integration* hinzufügen, herunterladen und Home Assistant neu starten.

**Von Hand:** Den Ordner `custom_components/urbanears_connected` nach `config/custom_components/` kopieren und Home Assistant neu starten.

Danach unter **Einstellungen → Geräte & Dienste** den gefundenen Lautsprecher bestätigen. Wird er nicht gefunden: **Integration hinzufügen → Urbanears Connected → Lautsprecher ist schon im Netzwerk** und die IP-Adresse eingeben. Die PIN ist normalerweise `1234`.

## Neuen Lautsprecher einrichten

Ein neuer oder zurückgesetzter Lautsprecher öffnet ein eigenes Einrichtungs-WLAN. Home Assistant kann ihn darüber ohne die Urbanears-App ins Heimnetz bringen.

**Voraussetzungen:**

- Home Assistant OS auf einem Gerät mit WLAN, das selbst am **Netzwerkkabel** hängt. Das WLAN muss unter *Einstellungen → System → Netzwerk* ausgeschaltet sein. Ein eingeschaltetes WLAN rührt die Integration nicht an.
- Der Lautsprecher steht in WLAN-Reichweite des Servers, und der Ring um den SOURCE-Knopf blinkt durchgehend. Falls nicht: SOURCE auf das Wolken-Symbol drehen und den Knopf gedrückt halten, bis der Ring blinkt.

**Automatisch:** Ist schon ein Lautsprecher eingerichtet, sucht Home Assistant alle fünf Minuten nach neuen und zeigt sie unter *Entdeckt* an.

**Von Hand:** *Integration hinzufügen → Urbanears Connected → Neuen Lautsprecher ins WLAN bringen*.

Home Assistant verbindet sich kurz mit dem Einrichtungs-WLAN, fragt nach Heimnetz, Passwort und Namen und schaltet das WLAN des Servers danach wieder aus. Das Passwort wird mit dem Schlüssel des Lautsprechers verschlüsselt übertragen und nicht gespeichert. Das Einrichtungs-WLAN selbst ist offen, das gibt der Lautsprecher so vor: Bestätige deshalb nur Lautsprecher, die du gerade selbst einrichtest.

## Multiroom

Mehrere Lautsprecher spielen in der *Multi*-Gruppe synchron dasselbe. Das ist dieselbe Gruppe, die ein Druck auf den VOLUME-Knopf (SOLO/MULTI) schaltet.

```yaml
action: media_player.join
target:
  entity_id: media_player.baggen_wohnzimmer # gibt die Musik vor
data:
  group_members:
    - media_player.baggen_kueche
```

`media_player.unjoin` nimmt einen Lautsprecher wieder heraus. Trifft es den, der die Musik vorgibt, löst sich die ganze Gruppe auf.

- Was ein Lautsprecher vorher gespielt hat, endet beim Beitritt. Nach dem Verlassen der Gruppe geht er kurz darauf in Standby.
- Es gibt nur **eine** Multi-Gruppe pro Netzwerk, mit höchstens fünf Lautsprechern. Wer eine neue mit einem anderen Lautsprecher an der Spitze bildet, löst die alte auf.
- Die Gruppe überträgt Internetradio, Spotify, AirPlay, Bluetooth und AUX, aber **kein Google Cast**. Dafür gibt es Lautsprechergruppen in der Google-Home-App.
- In Spotify und AirPlay heißt die Gruppe „Multi“. Bleibt nur ein Lautsprecher übrig, heißt er dort weiter so, bis auch er mit `media_player.unjoin` herausgenommen wird.
- Gruppieren lassen sich nur die Player dieser Integration, nicht die von Google Cast oder Music Assistant.

## Aktionen

Den laufenden Sender auf Platz 3 speichern (ein vorhandenes Preset wird ersetzt):

```yaml
action: urbanears_connected.save_preset
target:
  entity_id: media_player.baggen
data:
  slot: 3
```

`urbanears_connected.play_preset` und `urbanears_connected.delete_preset` funktionieren genauso.

Einen Radiosender nach Namen abspielen, der Lautsprecher schaltet sich dabei ein:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.baggen
data:
  media_content_type: station
  media_content_id: 1LIVE
```

## Gut zu wissen

- Das Radioverzeichnis ist nur mit der Quelle *Internet Radio* lesbar. Läuft gerade etwas anderes, bricht das Durchsuchen mit einem Hinweis ab, statt die Musik zu unterbrechen.
- Bass und Höhen gehören zum Preset *My EQ*. Wer einen Regler bewegt, wechselt automatisch dorthin.
- Lange Senderlisten werden nach 200 Einträgen abgeschnitten. Die Suche findet auch den Rest.
- Der Lautsprecher wird alle 5 Sekunden abgefragt.

## Technik

Der Baggen nutzt ein Modul von Frontier Silicon und dessen lokale HTTP-Schnittstelle (FSAPI). Hilfreich waren [fsapi-tools](https://github.com/MatrixEditor/fsapi-tools) und [python-afsapi](https://github.com/wlcrs/python-afsapi), für die WLAN-Einrichtung außerdem [RadioPult](https://github.com/CSchoch/RadioPult). Die Tests in `tests/` laufen gegen einen simulierten Lautsprecher.
