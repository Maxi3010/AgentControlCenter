# Agent Control Center

[English](README.md)

Lokales Dashboard für die Zusammenarbeit verschiedener KI-Agenten: Dot koordiniert, Claude Code entwickelt, Codex prüft unabhängig und Hermes ist optional. Eigenständiges, KI-unterstütztes Portfolio-Projekt, inspiriert von CCAM.

## Start

Unter Linux/WSL mit Python 3.11+:

```bash
python3 agent-control-center.py serve --port 8766
```

Die im Terminal ausgegebene lokale Zugriffs-URL im Browser öffnen. Die Übersicht funktioniert ohne API-Key oder zusätzliche Modell-Abos.

## Telemetrie

Mit `--claude-log`, `--codex-log` und `--hermes-db` einzelne lokale Logquellen auswählen. Claude-Tokenwerte werden nach Message-ID dedupliziert, Codex über den letzten kumulativen Zähler ausgewertet; Hermes liefert Session-Summen über lesenden SQLite-Zugriff. Eingabe-, Ausgabe- und Cache-Token werden getrennt angezeigt. Keine Prompts, Argumente, Befehlsausgaben oder Zugangsdaten im Dashboard oder Git. Hermes wird nicht automatisch installiert.

## Workflow und Tests

`record` meldet Status; `run` zeichnet Start und Exit-Code eines ausdrücklich gestarteten Agenten auf. Die lokalen Daten bleiben außerhalb des Repositories. Dot-interne Agenten werden nicht automatisch ausgelesen; seine Arbeit wird ausdrücklich gemeldet. Quoten und tatsächliche Abokosten sind nicht gleich Tokenverbrauch.

```bash
python3 -m unittest -v
```

Die Weboberfläche lauscht nur lokal und nimmt keine Schreibbefehle an. Nur künstliche Testdaten im Repository. Details und Beispiele in der [englischen Dokumentation](README.md).

### Automatische Sitzungserkennung

Optional `serve --discover-workspace /pfad/zum/projekt` verwenden. Nur exakt passende cwd-Metadaten werden berücksichtigt. `--claude-root` und `--codex-root` ändern die lokalen Suchordner. Die Suche ist begrenzt; keine Prompts, Rohpfade oder Uploads.

### Token-Ansicht und optionale USD-Schätzung

Claude zählt Cache-Buckets separat; bei Codex ist Cache-Read im Input enthalten und wird subtrahiert. Hermes hat ungeklärte Cache-Überlappung, daher keine vergleichbare Input-Gesamtsumme oder Kostenschätzung. Fehlende Werte bleiben unbekannt. Die Summen umfassen nur ausgewählte Sessions; überlappende Exporte können Werte doppelt zählen. Begrenzte Logfenster werden markiert, Schätzungen unterdrückt. Keine historischen Zeitreihen aus kumulativen Snapshots.

`serve --rates /pfad/zu/rates.json` aktiviert optional selbst konfigurierte USD-Tarife pro Million Tokens (Beispiel mit fiktiven Preisen siehe englische README). Keine Standardpreise, keine Netzanfrage, kein API-Zugriff. Die Schätzung ist ein hypothetisches Listenpreis-Äquivalent, keine tatsächliche Rechnung, Abokosten oder Quote. Sie ist nur bei vollständigen, eindeutigen Daten und Tarifen verfügbar; gemischte Modelle benötigen gegebenenfalls getrennte Auswertungen.
