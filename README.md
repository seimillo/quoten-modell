# NBA-Quoten-Modell

Ein Lern- und Analyseprojekt: Ein Python-Programm holt jeden Tag Quoten, Statistiken und Prognosemarkt-Daten,
rechnet für jedes NBA-Spiel eine eigene Wahrscheinlichkeit aus und vergleicht sie mit den
Buchmacher-Quoten (Erwartungswert). Eine Trefferliste prüft im Nachhinein, ob das Modell genauer war als der Markt.

**Keine Wettempfehlung. Wetten ist erst ab 18 erlaubt. Hilfe: check-dein-spiel.de · 0800 1 37 27 00**

## Was automatisch passiert
Jeden Tag um 12:17 Uhr (Winterzeit) läuft `.github/workflows/daily.yml`:
1. Quoten nur von Anbietern mit deutscher Lizenz (Tipico, Winamax, Betano, Betway, LeoVegas, 888sport), dazu Pinnacle und Betfair als Vergleich (bet365 gibt es bei der Schnittstelle nicht) über **The Odds API**
2. Team-Ratings, Spielerwerte und Tempo von **Basketball-Reference**, Verletzungen aus dem offiziellen NBA-Bericht und von **ESPN**, Spielplan von ESPN
3. Preise von **Kalshi** und **Polymarket**, dazu Großeinsätze ab 1.000 $ auf Polymarket („Großes Geld“)
4. Modelle rechnen, Prognosen speichern, vergangene Spiele auswerten
5. Ergebnisse landen in `docs/data/` – die Website `docs/index.html` zeigt sie an

## Einrichtung (einmalig)
1. **API-Schlüssel eintragen:** Repository → *Settings* → *Secrets and variables* → *Actions* → *New repository secret*.
   Name: `ODDS_API_KEY`, Wert: dein Schlüssel von the-odds-api.com.
2. **Website einschalten:** *Settings* → *Pages* → bei *Source* „Deploy from a branch“, Branch `main`, Ordner `/docs` → *Save*.
   Die Adresse ist dann `https://seimillo.github.io/quoten-modell/`.
3. **Erster Lauf:** Reiter *Actions* → „Tägliches Update“ → *Run workflow*.

## Lokal testen
```bash
pip install -r requirements.txt
python -m pipeline.selftest          # Offline-Test mit Beispieldaten
ODDS_API_KEY=... python -m pipeline.run
```

## Aufbau
| Datei | Aufgabe |
|---|---|
| `pipeline/sources.py` | alle Datenquellen (fällt eine aus, läuft der Rest weiter) |
| `pipeline/nba.py` | NBA-Modell (Ratings, Tempo, Heimvorteil, Ruhe & Reise, Markt-Anker) |
| `pipeline/markets.py` | Kalshi/Polymarket zuordnen, Großeinsätze finden |
| `pipeline/tracker.py` | Trefferliste und Auswertung |
| `pipeline/run.py` | Ablauf der täglichen Pipeline |

## API-Credits
Der Gratis-Plan von The Odds API hat 500 Credits pro Monat. Ein Lauf braucht etwa 10–15 Credits
(NBA mit drei Märkten, mittags und abends je etwa 3 Credits). Der Stand steht oben auf der Website.
Sinkt das Guthaben unter 15, überspringt die Pipeline weitere Quoten-Abfragen.

## Darts-WM 2026/27 (11.12.–3.1.)
Läuft im Mittagslauf mit (Seite `docs/darts.html`, Link „🎯 Darts-WM“), morgens werden die Ergebnisse ausgewertet.
Manuell nur Darts: *Actions* → „Tägliches Update“ → Modus `darts`.

| Datei | Aufgabe |
|---|---|
| `pipeline/darts_sim.py` | Simulation: Leg → Satz → Match im WM-Format (Entscheidungssatz mit 2 Legs Vorsprung, Sudden Death), Tagesform, 180er |
| `pipeline/darts.py` | Quoten (OddsPapi: bet365.de, fair: Pinnacle/Betfair-Börse), Averages und Ergebnisse (Wikipedia), Tipps, Darts-Tagesschein |

Kostet 1–2 OddsPapi-Abfragen am Tag (selten 3). Die NBA hat Vorrang: ab 220 Abfragen im Monat entfällt der faire Maßstab,
ab 226 Darts ganz. Über/Unter 180er bietet keine erreichbare Schnittstelle an – die Seite zeigt dafür faire Quoten.

## Grenzen
- NBA-Verletzungen werden über den BPM-Wert der Spieler grob eingerechnet; Kaderwechsel und Minutenverteilung kennt das Modell nicht.
- Die Gewichte im Modell sind begründete Schätzungen und noch nicht an alten Spielen getestet.
