# Vinted Resell Scout

Ein Hintergrundprogramm, das neue Angebote zu deinen gespeicherten Suchfiltern abgleicht, einen vorsichtigen Wiederverkaufspreis aus ähnlichen **aktiven Angebotspreisen** schätzt und bei mindestens 20 € Abstand zum Kaufpreis eine Push-Mitteilung aufs iPhone sendet. Der Kauf erfolgt ausschließlich manuell. Es gibt keine automatische Echtheitsprüfung und keine Garantie für Gewinn oder Benachrichtigung in Echtzeit.

## Wichtige Grenze

Vinted untersagt in seinen [AGB](https://www.vinted.de/terms-and-conditions) externe Bots und automatisierte Abrufe ohne Genehmigung. Der Scout liest die normale HTML-Suchseite. Verwende den Live-Abruf nur, wenn dir Vinted die Nutzung erlaubt hat. Deshalb ist `VINTED_ACCESS_ALLOWED=1` bewusst erforderlich. Das Programm umgeht weder Login noch Sperren: Bei 401, 403, 429 oder unerwarteten Antworten hält es an.

Die [Vinted-Pro-API](https://pro-docs.svc.vinted.com/) deckt laut ihrer Dokumentation eigene Artikel und Bestellungen zugelassener Pro-Unternehmen ab; sie ersetzt den hier benötigten Käufer-Katalogzugriff nicht. Ein Push-Kanal allein schafft keinen Vinted-Datenzugang.

## Einrichtung auf einem dauerhaft laufenden Rechner

Python 3.11+ genügt, es sind keine weiteren Pakete nötig.

1. Für einen lokalen Betrieb `config.example.json` nach `config.json` kopieren. In Vinted die gewünschten Suchen mit Marken-, Modell-, Größen- und Preisfiltern aufbauen und die jeweilige URL unter `search_url` einsetzen. Die Suchlinks sind **nicht als profitabel verifiziert**. `brand` muss dem angezeigten Markennamen entsprechen; `model_terms` beschreibt die passende Artikelart. `config.example.json` enthält keinen privaten Kanal.
2. Auf dem iPhone die [ntfy-App](https://docs.ntfy.sh/subscribe/phone/) installieren und einen privaten, zufällig erzeugten Kanal abonnieren. Diesen Kanal in `config.json` unter `push_topic` eintragen und iOS-Mitteilungen erlauben. Auf `ntfy.sh` ist ein Kanal für jeden zugänglich, der seinen Namen kennt. Beim Tippen auf eine Push-Mitteilung öffnet sich der Angebotslink. Einen neuen Kanal generierst du mit `python3 -c 'import secrets; print("resell_" + secrets.token_hex(18))'`.
3. Nur mit zulässigem Vinted-Zugang die folgenden Variablen setzen und starten:

```bash
export VINTED_ACCESS_ALLOWED=1
python3 scout.py --config config.json
```

Zum einmaligen lokalen Test der Logik mit Mock-Daten: `python3 -m unittest discover -s tests -v`. Ein Live-Test ohne Push: `python3 scout.py --config config.json --once --dry-run --notify-existing` (auch dafür ist zulässiger Vinted-Zugang erforderlich). Ein bereits gesehener Treffer wird danach nicht erneut gemeldet. Ein dauerhaft laufender Computer oder Server ist nötig; das iPhone empfängt nur die Mitteilungen.

## Wie die Schätzung entsteht

- Alle 5 Minuten wird pro Suche einmal die neueste Katalogseite geprüft. Nur neue IDs werden bewertet; beim ersten normalen Durchlauf werden bereits vorhandene IDs als Startbestand erfasst.
- Marke, Modellbegriffe, Größe und Zustand werden verglichen. Als Referenz dienen mindestens drei **andere aktive Angebote** derselben Marke, Größe und ähnlicher Beschreibung. Diese Preise sind noch **keine erzielten Verkäufe**.
- Das untere Preisviertel der Vergleichsangebote wird um 10 % reduziert. Nur wenn diese Schätzung mindestens 20 € über dem Einkaufspreis liegt, erfolgt eine Meldung. Beispiel: 60 € vorsichtige Verkaufsschätzung minus 39 € Kaufpreis = 21 € geschätzter Preisabstand. Versand, Käuferschutz, Verkaufsgebühren und Steuern gehören **nicht** zu dieser 20-€-Grenze; `estimated_other_costs` wird zusätzlich angezeigt.
- Fehlende Vergleichsangebote führen zu **keiner** Benachrichtigung. Schlüsselwörter wie „Replica“ werden aussortiert; daraus lässt sich die Echtheit aber nicht sicher ableiten. Vor dem Kauf Fotos, Etikett, Produktcode, Verkäufer und tatsächliche Nachfrage prüfen.
- Die iPhone-Push-Mitteilung zeigt den Link zum Angebot und drei Vergleichslinks. Du prüfst selbst und kaufst gegebenenfalls direkt in der Vinted-App.

Das Programm prüft nur die ersten Ergebnisse jeder Suche. Bei sehr vielen neuen Artikeln zwischen zwei Läufen können Treffer fehlen. Für mehr Suchbereiche eigene `watches` anlegen. Änderungen am HTML der Suchseite können den Abruf jederzeit stoppen. `scout.sqlite` enthält bereits gesehene IDs und versendete Meldungen; vor dem Teilen eines Projekts diese Datei entfernen. Erstelle keine öffentliche Kopie deiner Zugangsdaten.

## Öffentliche GitHub-Actions-Variante

Im Paket liegt ein Workflow unter `.github/workflows/resell-scout.yml`. In einem **separaten öffentlichen Repository** dürfen `scout.py`, `state_sync.py`, `config.example.json`, `state/seen.json`, Tests, README und Workflow liegen. **`config.json` mit dem privaten Push-Kanal darf nicht hochgeladen werden.** Der Kanal wird stattdessen in den Repository-Einstellungen unter **Settings → Secrets and variables → Actions → New repository secret** als `NTFY_TOPIC` hinterlegt. Repository-Workflows erhalten ihn nur während eines Laufs. Stelle sicher, dass Actions für das Repository aktiviert sind und der Workflow Schreibrechte auf Repository-Inhalte nutzen darf; die Workflow-Datei fordert `contents: write` an.

Der Workflow fragt ungefähr alle fünf Minuten ab, speichert bereits gesehene Angebots-IDs in `state/seen.json` und kann auch manuell über **Actions → Resell Scout → Run workflow** gestartet werden. GitHub kann geplante Läufe verzögern oder auslassen. Der öffentliche Status enthält Angebots-IDs, aber keinen Push-Kanal. Die ersten Läufe können bereits bekannte Angebote still als Ausgangsbestand markieren. Veränderte HTML-Strukturen oder Serverblockaden stoppen den Abruf; kontrolliere deshalb regelmäßig die Actions-Protokolle.

Die sieben voreingestellten Suchen stehen in `config.example.json`: Ralph Lauren Oxford-Hemden und Rugby-Shirts, Patagonia Synchilla, Carhartt WIP Detroit-Jacken sowie The North Face Nuptse 700, The North Face Himalayan Parka und Patagonia Down Sweater als Winterjacken. Westen, Kinderartikel und erkennbare Defekte sind bei den neuen Jackensuchen ausgeschlossen. Wenn ein Lauf fehlschlägt, sendet `notify_failure.py` eine Push-Mitteilung mit dem Link zum GitHub-Protokoll.
