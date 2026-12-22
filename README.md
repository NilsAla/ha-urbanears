# Urbanears Connected für Home Assistant

Steuert den WLAN-Lautsprecher **Urbanears Baggen** lokal aus Home Assistant, ohne Cloud und ohne die Urbanears-App.

Entwickelt und getestet mit einem Baggen (Firmware 1.3.26). Der **Stammen** gehört zur selben Reihe und wird bei der Suche ebenfalls erkannt, ist aber ungetestet.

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
| Multiroom-Übertragung optimieren | Schalter |

### Was nicht enthalten ist

- **Multiroom-Gruppen** (Solo/Multi): Zum Entwickeln stand nur ein Lautsprecher zur Verfügung.
- **Links, Dateien und Sprachansagen:** Dafür gibt es den eingebauten Google-Cast-Empfänger, den Home Assistant als eigenen Mediaplayer einbindet.
- **Sleeptimer:** Die Firmware nimmt den Befehl an, ignoriert ihn aber. Eine Automation mit `media_player.turn_off` erfüllt denselben Zweck.

## Installation

Voraussetzung ist Home Assistant 2026.12 oder neuer.

**Über den Marketplace (früher HACS):** `https://github.com/NilsAla/ha-urbanears` als eigenes Repository der Kategorie *Integration* hinzufügen, herunterladen und Home Assistant neu starten.

**Von Hand:** Den Ordner `custom_components/urbanears_connected` nach `config/custom_components/` kopieren und Home Assistant neu starten.

Danach unter **Einstellungen → Geräte & Dienste** den gefundenen Lautsprecher bestätigen. Wird er nicht gefunden: **Integration hinzufügen → Urbanears Connected** und die IP-Adresse eingeben. Die PIN ist normalerweise `1234`.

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

Der Baggen nutzt ein Modul von Frontier Silicon und dessen lokale HTTP-Schnittstelle (FSAPI). Hilfreich waren [fsapi-tools](https://github.com/MatrixEditor/fsapi-tools) und [python-afsapi](https://github.com/wlcrs/python-afsapi). Die Tests in `tests/` laufen gegen einen simulierten Lautsprecher.
