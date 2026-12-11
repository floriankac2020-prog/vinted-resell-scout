# Vinted Resell Scout

Ein Hintergrundprogramm, das neue Angebote zu deinen gespeicherten Suchfiltern abgleicht und bei mindestens 20 € geschätztem Abstand zwischen Verkaufspreis und Kaufpreis eine Push-Mitteilung aufs iPhone sendet. Der Kauf erfolgt ausschließlich manuell. Es gibt keine automatische Echtheitsprüfung und keine Garantie für Gewinn oder Benachrichtigung in Echtzeit.

## Wichtige Grenze

Vinted untersagt in seinen [AGB](https://www.vinted.de/terms-and-conditions) externe Bots und automatisierte Abrufe ohne Genehmigung. Der Scout liest die normale HTML-Suchseite. Verwende den Live-Abruf nur, wenn dir Vinted die Nutzung erlaubt hat. Deshalb ist `VINTED_ACCESS_ALLOWED=1` bewusst erforderlich. Das Programm umgeht weder Login noch Sperren: Bei 401, 403, 429 oder unerwarteten Antworten hält es an.

Die [Vinted-Pro-API](https://pro-docs.svc.vinted.com/) deckt laut ihrer Dokumentation eigene Artikel und Bestellungen zugelassener Pro-Unternehmen ab; sie ersetzt den hier benötigten Käufer-Katalogzugriff nicht. Ein Push-Kanal allein schafft keinen Vinted-Datenzugang.

## Einrichtung auf einem dauerhaft laufenden Rechner

Python 3.11+ genügt, es sind keine weiteren Pakete nötig.

1. Für einen lokalen Betrieb `config.example.json` nach `config.json` kopieren. In Vinted die gewünschten Suchen mit Marken-, Modell-, Größen- und Preisfiltern aufbauen und die jeweilige URL unter `search_url` einsetzen. Die Suchlinks sind **nicht als profitabel verifiziert**. `brand_aliases` enthält die akzeptierten Schreibweisen der Marke; `model_terms` und `item_type_any` schränken Modell und Artikelart ein. `config.example.json` enthält keinen privaten Kanal.
2. Auf dem iPhone die [ntfy-App](https://docs.ntfy.sh/subscribe/phone/) installieren und einen privaten, zufällig erzeugten Kanal abonnieren. Diesen Kanal in `config.json` unter `push_topic` eintragen und iOS-Mitteilungen erlauben. Auf `ntfy.sh` ist ein Kanal für jeden zugänglich, der seinen Namen kennt. Beim Tippen auf eine Push-Mitteilung öffnet sich der Angebotslink. Einen neuen Kanal generierst du mit `python3 -c 'import secrets; print("resell_" + secrets.token_hex(18))'`.
3. Nur mit zulässigem Vinted-Zugang die folgenden Variablen setzen und starten:

```bash
export VINTED_ACCESS_ALLOWED=1
python3 scout.py --config config.json
```

Zum einmaligen lokalen Test der Logik mit Mock-Daten: `python3 -m unittest discover -s tests -v`. Ein Live-Test ohne Push: `python3 scout.py --config config.json --once --dry-run --notify-existing` (auch dafür ist zulässiger Vinted-Zugang erforderlich). Ein bereits gesehener Treffer wird danach nicht erneut gemeldet. Ein dauerhaft laufender Computer oder Server ist nötig; das iPhone empfängt nur die Mitteilungen.

## Wie die Schätzung entsteht

- Der GitHub-Zeitplan versucht alle fünf Minuten einen Lauf zu starten; GitHub kann Läufe verzögern oder auslassen. Pro automatischem Lauf wird ein Suchprofil geprüft. Die 27 Profile rotieren anhand der GitHub-Laufnummer, sodass jedes Profil bei lückenloser Ausführung etwa alle 135 Minuten an der Reihe ist. Nur neue IDs werden bewertet; beim ersten Durchlauf einer neuen Suche werden vorhandene IDs als Startbestand erfasst.
- Marke, Modell und Artikelart werden genauer abgeglichen. Eine Suche kann ein konkretes Modell (`model_terms`) oder eine Kleidungsart (`item_type_any`) festlegen. Poloshirts, T-Shirts, Hoodies, Hosen und Jacken werden über eigene Suchprofile bewertet; Synchilla-Fleece und Westen bleiben getrennt. Die Titelähnlichkeit für aktive Vergleiche beträgt mindestens 30 %, Größe und Zustand müssen übereinstimmen. Hinweise auf Löcher, Flecken, Risse, Reparaturen und Fälschungen im **Titel** werden aussortiert. Beschreibungen und Fotos prüft das Programm nicht zuverlässig.
- Wenn mindestens drei passende, höchstens 90 Tage alte Verkäufe in `sold_comps` hinterlegt sind, nutzt der Scout deren unteres Preisviertel mit 10 % Abschlag. Sonst nutzt er mindestens drei **aktive Angebotspreise** und zieht 20 % ab. Aktive Angebotspreise sind keine erzielten Verkaufspreise. Es werden keine Verkaufsdaten erfunden oder automatisch von eBay abgerufen.
- Aus der vorsichtigen Verkaufsschätzung minus mindestens 20 € entsteht ein **modellbezogener maximaler Kaufpreis**. Ein Push erfolgt nur, wenn der Artikel darunter liegt und auch die grobe Suchobergrenze `max_buy` einhält. Beispiel: 60 € Schätzung minus 20 € Mindestabstand = höchstens 40 € Kaufpreis. Versand, Käuferschutz, Verkaufsgebühren und Steuern gehören **nicht** zu dieser 20-€-Grenze; `estimated_other_costs` wird zusätzlich angezeigt.
- Die iPhone-Push-Mitteilung nennt die Preisbasis, den maximalen Kaufpreis, den Angebotslink und bis zu drei Vergleichslinks. Du prüfst Echtheit, Zustand und Preis selbst und kaufst gegebenenfalls direkt in der Vinted-App.

### Verkaufspreise als Referenz hinterlegen

Die [eBay-Produktrecherche](https://www.ebay.de/help/selling/selling-tools/produktrecherche?id=4853) zeigt tatsächlich erzielte Verkaufspreise, auch nach angenommenen Preisvorschlägen. eBays Marketplace-Insights-API für diese Daten ist eingeschränkt und steht neuen Nutzern derzeit nicht offen. Deshalb kann der Scout diese Preise nicht selbst zuverlässig einlesen. Für eine Suche können geprüfte Einzelverkäufe als `sold_comps` eingetragen werden, zum Beispiel:

```json
"sold_comps": [
  {"price": "75.00", "size": "L", "condition": "Sehr gut", "sold_at": "2026-12-01", "source_url": "https://www.ebay.de/itm/BEISPIEL-ID"}
]
```

Das Beispiel ist **kein echter Verkaufsbeleg**. Trage nur überprüfte, vergleichbare Verkäufe mit funktionierendem eBay-Link ein. Mindestens drei passende Einträge sind nötig; sonst bleibt die gekennzeichnete Schätzung aus aktiven Angeboten aktiv. Neue Marktdaten sollten regelmäßig geprüft werden.

Das Programm prüft nur die ersten Ergebnisse jeder Suche. Bei sehr vielen neuen Artikeln zwischen zwei Läufen können Treffer fehlen. Für mehr Suchbereiche eigene `watches` anlegen. Änderungen am HTML der Suchseite können den Abruf jederzeit stoppen. `scout.sqlite` enthält bereits gesehene IDs und versendete Meldungen; vor dem Teilen eines Projekts diese Datei entfernen. Erstelle keine öffentliche Kopie deiner Zugangsdaten.

## Öffentliche GitHub-Actions-Variante

Im Paket liegt der automatische Workflow unter `.github/workflows/resell-scout-auto.yml`; `.github/workflows/resell-scout.yml` dient zum manuellen Start. In einem **separaten öffentlichen Repository** dürfen `scout.py`, `state_sync.py`, `config.example.json`, `state/seen.json`, Tests, README und Workflows liegen. **`config.json` mit dem privaten Push-Kanal darf nicht hochgeladen werden.** Der Kanal wird stattdessen in den Repository-Einstellungen unter **Settings → Secrets and variables → Actions → New repository secret** als `NTFY_TOPIC` hinterlegt. Repository-Workflows erhalten ihn nur während eines Laufs. Stelle sicher, dass Actions für das Repository aktiviert sind und der Workflow Schreibrechte auf Repository-Inhalte nutzen darf; die Workflow-Datei fordert `contents: write` an.

Der automatische Workflow speichert bereits gesehene Angebots-IDs in `state/seen.json`. Ein manueller Lauf ist über **Actions → Resell Scout → Run workflow** möglich. GitHub kann geplante Läufe verzögern oder auslassen. Der öffentliche Status enthält Angebots-IDs, aber keinen Push-Kanal. Die ersten Läufe neuer Suchen können bereits bekannte Angebote still als Ausgangsbestand markieren. Veränderte HTML-Strukturen oder Serverblockaden stoppen den Abruf; kontrolliere deshalb regelmäßig die Actions-Protokolle.

Die 27 voreingestellten Suchen stehen in `config.example.json`. Wegen der HTTP-429-Antworten von Vinted wird pro Lauf nur ein Suchprofil geprüft; ein einzelner Lauf deckt also nicht alle Marken gleichzeitig ab. Polo Ralph Lauren deckt Oxford- und Rugby-Modelle sowie Poloshirts, T-Shirts, Sweatshirts, Hoodies, Strick, Jacken, Hosen, Shorts, Kleider, Röcke und weitere Hemden ab. Dazu kommen gezielte und allgemeine Kleidungssuchen für Carhartt, Patagonia und The North Face. Jede Suche bewertet nur neue Angebote ihrer eigenen Kleidungsart; beim ersten Lauf wird ihr vorhandener Bestand still erfasst. Der Scout prüft pro Suche nur die erste Suchergebnisseite, daher ist die Abdeckung nicht vollständig. Wenn ein Lauf fehlschlägt, sendet `notify_failure.py` eine Push-Mitteilung mit dem Link zum GitHub-Protokoll.

## Betrieb auf einem Ubuntu-Server

Im Repository liegen ein Installationsskript und systemd-Dateien unter `deploy/`. Ein eigener Linux-Server mit SSH-Zugang ist erforderlich; ein GitHub-Repository allein ist kein dauerhaft laufender Server.

1. Auf dem Server einloggen und das Repository klonen: `git clone https://github.com/floriankac2020-prog/vinted-resell-scout.git && cd vinted-resell-scout`.
2. `bash deploy/install-ubuntu.sh` ausführen. Das Skript installiert Python und Git, richtet den Nutzer `resellscout`, den systemd-Dienst und einen Timer ein. Es fragt den bereits in der iPhone-ntfy-App abonnierten Kanal verdeckt ab und speichert ihn nur auf dem Server in `/etc/resell-scout.env`.
3. Mit `systemctl status resell-scout.timer` und `journalctl -u resell-scout.service -n 50 --no-pager` kontrollieren, ob ein Lauf erfolgreich war. Der erste Lauf kann vorhandene Angebote nur als Startbestand erfassen und ohne Kandidaten-Push enden.
4. Erst nach einem erfolgreichen Serverlauf den GitHub-Workflow `Resell Scout Auto` deaktivieren, damit nicht zwei Scouts unabhängig voneinander dieselben Angebote melden. Der manuelle GitHub-Workflow kann für Tests bleiben.

Der Timer startet nach dem Booten und etwa fünf Minuten nach Ende des letzten Durchlaufs erneut. Pro Durchlauf wird eine der 27 Suchen geprüft; ein vollständiger Umlauf dauert damit mindestens etwa 135 Minuten. Bei HTTP 401, 403 oder 429 hält der Server den Vinted-Abruf für eine Stunde an und schickt höchstens eine Fehler-Pushmeldung pro Stunde. Ein erfolgreicher Programmlauf ohne Treffer bedeutet nur, dass für das geprüfte Suchprofil kein passender neuer Kandidat gefunden wurde. Der Server kann Vinted-Sperren oder fehlende Zugriffserlaubnis nicht beheben.
