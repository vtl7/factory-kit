# Datensammlung und Dashboard – Konzept

Stand 26. Dezember 2026. Das Konzept ist abgeschlossen, gebaut sind davon die Scheiben 1 bis 3. Jede [Scheibe](#scheiben) braucht vor dem Bau ein Auftragsblatt. Bei Widerspruch gilt [`KONZEPT.md`](../KONZEPT.md).

## Ziel

Die Fabrik soll mit der Zeit besser werden, und das sieht nur, wer misst. Jedes neue Modell verändert das Verhalten von Bau und Prüfung, auch wenn am Kit nichts geändert wird. Deshalb sammelt das Kit Daten über seine eigenen Abläufe, in jedem Projekt, in das es eingebunden ist, und führt sie projektübergreifend zusammen. Ein Dashboard, das man einschalten kann, zeigt in einem Board, was gerade wo passiert, und was die gesammelten Daten sagen.

Gemessen werden Ergebnisse, nicht Ausstoß: ob eine Lieferung abgenommen wurde und Bestand hat, nicht Zeilen, PRs oder Tokens. Die Ideen stammen aus öffentlichen Vorträgen und Texten, siehe [Quellen](#quellen).

## Versprechen an alle Nutzer

Die Datensammlung ist eine Funktion für jeden, der das Kit nutzt. Jeder sammelt nur für sich.

1. **Nur in das eigene private Daten-Repo.** Nichts geht an die Maintainer des Kits oder an Dritte. Das Kit enthält keine Telemetrie.
2. **Erst nach Einrichtung.** Ohne `fabrik daten einrichten` wird nichts zentral gespeichert, der Puffer bleibt auf dem Rechner. Jedes Projekt kann die Sammlung in `.fabrik/fabrik.yml` mit `daten: aus` abschalten.
3. **Nur Zählwerte und Kennungen.** Keine Gesprächstexte, keine Prompts, keine Diffs, keine Dateiinhalte, keine Befehlszeilen, keine Pfade. Sitzungsverläufe werden verknüpft, nicht kopiert.
4. **Offenes Format.** Jedes Feld ist unten beschrieben. Ein Skript lehnt jedes Ereignis mit unbekanntem Feld oder Freitext ab.
5. **Privat erzwungen.** Ist das Daten-Repo nicht privat, verweigert das Kit das Schreiben.

## Welche Entscheidungen die Daten tragen

In dieser Reihenfolge:

1. **Modell und Stufe je Rolle:** Welche Kombination aus Hersteller, Modell und Stufe baut und prüft mit den wenigsten Runden und den wenigsten späteren Korrekturen?
2. **Prüfung allein oder über Kreuz:** Prüft Claude allein schlechter als über Kreuz? Verglichen werden nur Aufträge gleicher Größe und Stufe.
3. **Skill-Anweisungen nachschärfen,** wo Reibung gehäuft auftritt.
4. **Alte Krücken entfernen,** wenn ein neues Modell sie nicht mehr braucht.

## Kennzahlen

| Kennzahl | Bedeutung | Quelle |
| --- | --- | --- |
| Runden bis `APPROVE` | Qualität von Bau und Auftragsblatt | Prüfurteile |
| Anteil `CHANGES` je Prüfer | Strenge und blinde Flecken je Hersteller und Modell | Prüfurteile |
| Bestand nach 30 Tagen | Wird gelieferter Code binnen 30 Tagen zurückgenommen oder erneut geändert? | Git |
| Autonomie | Anteil der Aufträge ohne Eingriff des Product Owners | Issues |
| Reibungssignale | Runden ab zwei, `Festgefahren`, `Vorfall`, Halt am Nutzungslimit, Eingriff, ungewöhnlich lange Dauer | alle |
| Dauer | Zeit je Scheibe, je Prüfung und vom Auftragsblatt bis zur Abnahme, jeweils Median und 90. Perzentil | Ereignisse, GitHub |
| Verbrauch | Partnerläufe und Kontingent je Rolle und Stufe | Ereignisse |
| Werkzeugnutzung | Werkzeugaufrufe, Werkzeugfehler und abgelehnte Befehle je Sitzung | Sitzungsverläufe |

Reibung wird zuerst nur aus diesen festen Signalen erkannt. Ein Modell als Richter kommt erst dazu, wenn die Signale Reibung zeigen, die sie nicht erklären, und dann nur für auffällige Aufträge.

## Datenquellen

Zwei Arten von Daten, zwei Wege:

**Aus GitHub ableitbar.** Issues mit Größe, Stufe und Labels, die Marker der Prüfurteile an PRs, Merges, Reverts und Vorfälle aus `merge_audit.py`, Commit-Trailer `Gebaut-von` und Kommentare mit dem Präfix `Eingriff:`. Diese Daten liegen schon zentral bei GitHub. Das Kit liest sie beim Sammeln für alle eingetragenen Projekte und legt Abzüge im Daten-Repo ab. Die CI muss dafür nirgends hinschreiben.

**Nur lokal vorhanden.** Partnerläufe mit Tokens, Punkten und Sitzungszahl, Kontingentstände, Bremsentscheidungen und das Zurücksetzen von Rundenbudgets (heute `~/.fabrik/usage.jsonl`), Laufzeiten des Gates und Zählwerte aus den Sitzungsverläufen von Claude und Partner. Die Kit-Skripte im Projekt schreiben sie als Ereignisse in einen lokalen Puffer und senden sie ins Daten-Repo.

Eingriffe zählt heute niemand. Künftig schreibt der Leitstand bei jeder technischen Rettung einen Kommentar mit dem Präfix `Eingriff:` ans Issue. Das ist ein Satz im Skill, kein neues Werkzeug.

## Aufbau

```
Projekt A ─┐  Kit-Skripte im Projekt        lokaler Puffer        privates Daten-Repo
Projekt B ─┼─ schreiben Ereignisse ──────▶ ~/.fabrik/puffer/ ──▶ ereignisse/
Projekt C ─┘  (build, review, gate, …)      fabrik daten senden

GitHub (Issues, Urteile, PRs aller Projekte) ── fabrik daten sammeln ──▶ github/

Daten-Repo + GitHub ── fabrik dashboard ──▶ Lagebild und Auswertung, lokal
```

Gesendet wird am Ende jedes Bau- und Prüfschritts. Klappt das nicht, bleibt das Ereignis im Puffer und geht beim nächsten Mal mit. So funktioniert die Sammlung lokal und in geplanten Aufgaben.

**Cloud-Sitzungen** schreiben nicht direkt ins Daten-Repo. Am Ende jedes Bau- und Prüfschritts hängt das Kit dort den Puffer als Kommentar mit dem Marker `fabrik-puffer` ans Issue des Auftrags, ohne Issue an den PR, nur mit Zählwerten. Ereignisse ohne beides werden verworfen und gezählt gemeldet. Erlaubt wird das je Projekt mit `cloud_kommentare: an` in `.fabrik/fabrik.yml`, ab Werk ist es aus: Eine Cloud-Sitzung kennt die Einstellungen des Rechners nicht. Ohne Erlaubnis wird der Puffer verworfen. Schlägt der Kommentar fehl, bleibt er stehen. Freitext lehnt der Formatprüfer ab. `fabrik daten sammeln` holt diese Kommentare ab, überträgt sie ins Daten-Repo, eine Datei je Sitzung, und löscht sie nach erfolgreichem Push. Andere Kommentare löscht es nie. Enthält einer ungültige Ereignisse, werden nur die gültigen übertragen, und er bleibt mit einem Hinweis stehen. Nach einem Abbruch räumt der nächste Aufruf auf demselben Rechner auf. `sammeln` übernimmt nur Puffer-Kommentare und Urteile von Konten mit Schreibrecht am Repo, nach derselben Regel wie die Prüfung. Ist das Projekt-Repo nicht privat, entfällt der Kommentar: Der Puffer wird verworfen, und es zählen nur die Daten, die ohnehin bei GitHub liegen. Direktes Schreiben aus der Cloud ins Daten-Repo ist eine spätere Erweiterung.

### Das Daten-Repo

```
<eigenes-konto>/fabrik-daten   (privat)
├── projekte.yml                                  Projekte mit Kennung, Repo, seit, Kit-Version
├── ereignisse/<projekt>/<JJJJ-MM>/<quelle>.jsonl  nur anhängen, eine Datei je Rechner oder Sitzung
├── github/<projekt>/<JJJJ-MM-TT>.json            Abzüge aus GitHub
└── schema.md                                     Version und Felder des Formats
```

Jede Quelle schreibt in eigene Dateien. Deshalb gibt es beim Senden keine Konflikte, nur ein erneutes Holen vor dem Push.

### Ereignisformat

Eine Zeile JSON je Ereignis. Erlaubt sind nur diese Felder, Text nur als Kennung oder als Wert aus einer festen Liste:

| Feld | Inhalt |
| --- | --- |
| `schema` | Version des Formats, beginnt bei 1 |
| `zeit` | Zeitpunkt mit Zeitzone |
| `ereignis` | `lauf_start`, `lauf_ende`, `bremse`, `schnappschuss`, `zuruecksetzen`, `gate`, `urteil`, `sitzung` |
| `projekt` | Kennung aus `projekte.yml` |
| `issue`, `pr`, `scheibe` | Nummern und Scheibe `n/m` |
| `rolle` | `bauen`, `pruefen`, `design`, `frei` (freie Prüfung), `budget` |
| `hersteller`, `modell`, `stufe` | z. B. `codex`, Modellname, `standard` oder `tief` |
| `ergebnis` | siehe [Ergebnisse](#ergebnisse) |
| `dauer_s` | Sekunden |
| `zaehler` | nur Zahlen: `tokens_eingabe`, `tokens_cache`, `tokens_ausgabe`, `punkte`, `punkte_untergrenze` (1, wenn die Punkte nur eine Untergrenze sind), `sitzungen`, `werkzeugaufrufe`, `werkzeugfehler`, `abgelehnt` |
| `kontingent` | Prozent und Reset je Fenster (`fenster_5h`, `woche`) |
| `kit_version` | Version des Kits im Projekt |

Zahlen liegen zwischen 0 und 2^53 − 1. Pflicht sind `schema`, `zeit` und `ereignis`. `projekt` fehlt im Puffer und wird erst beim Senden eingesetzt. Kennungen haben höchstens 64 Zeichen und weder Leerzeichen noch Schrägstrich. Ein Modellname mit Schrägstrich wird deshalb weggelassen.

#### Abzüge aus GitHub

Eine JSON-Datei je Projekt und Tag (UTC) mit `schema`, `projekt`, `stand`, `issues` und `prs`. Der erste Abzug enthält alles, spätere nur, was sich seither geändert hat. Je Nummer gilt der jüngste Eintrag. Ein zweiter Aufruf am selben Tag ergänzt die Datei. Leere Felder fehlen.

| Eintrag | Felder |
| --- | --- |
| Issue | `nummer`, `angelegt`, `geschlossen`, `groesse` (S, M, L aus dem Blatt), `stufe` (T0 bis T3), `labels` (nur Labels des Kits), `eingriffe` (Zeitpunkte) |
| PR | `nummer`, `issues` (verknüpfte Nummern), `angelegt`, `gemergt`, `geschlossen`, `stufe`, `gebaut_von`, `urteile`, `revert`, `revert_von` (Nummer des zurückgenommenen PR, soweit feststellbar) |
| Urteil | `urteil`, `pruefer`, `runde`, `scheibe`, `stufe` (`standard` oder `tief`), `zeit` |

Titel, Texte, Kommentare, Branch-Namen, Kontonamen und eigene Labels eines Projekts werden nie übernommen, der Prüfer lehnt unbekannte Felder ab. `gebaut_von` und `pruefer` sind Kennungen ohne Leerzeichen. Urteile und Eingriffe zählen nur von Konten mit Schreibrecht. Prüfurteile stehen nur hier und nicht zusätzlich als Ereignis.

#### Ergebnisse

| Ereignis | Erlaubte Werte |
| --- | --- |
| `lauf_ende` | `gruen` (Exitcode 0), `rot` (jeder andere Fehler), `ohne_aenderung` (Bau ohne geänderte Dateien), `zeitlimit`, `abgebrochen`, `verworfen` |
| `bremse`, `schnappschuss` | `warten`, `claude` (Claude übernimmt), `gebremst`, `frei`, `unbekannt` |
| `urteil` | `APPROVE`, `CHANGES`, `ESCALATE` |

**Übernahme aus `usage.jsonl`.** Das lokale Protokoll enthält mehr, als gesendet werden darf. Beim Übertragen gilt: Aus dem Repo-Namen wird die Kennung aus `projekte.yml`. Ein Auftrag zählt nur über seine Issue-Nummer, frei vergebene Auftragsnamen (`--auftrag`) werden nicht übertragen. Begründungen und Ausgänge im Freitext werden auf Werte aus der festen Liste abgebildet oder weggelassen. Die lokale Datei bleibt, wie sie ist, denn die Obergrenzen je Auftrag rechnen mit ihr. Ältere Einträge holt `python3 .claude/fabrik/usage.py uebernehmen` in den Puffer, nur für das aktuelle Projekt. Doppel erkennt es an Zeitpunkt und Ereignisart, auch wenn die Ereignisse schon gesendet sind.

## Das Werkzeug

Ein neuer Befehl `fabrik daten` im Kit, dazu `.claude/fabrik/daten.py` in jedem Projekt für die Ereignisse.

| Befehl | Aufgabe |
| --- | --- |
| `fabrik daten einrichten --repo <konto>/<name>` | Daten-Repo anlegen oder prüfen (muss privat sein), Eintrag in `~/.config/fabrik/daten.yml`, Projekt im aktuellen Ordner eintragen |
| `fabrik daten status` | Was gesammelt wird, wohin, Größe des Puffers, letzter Versand, eingetragene Projekte |
| `fabrik daten senden` | Puffer ins Daten-Repo schieben |
| `fabrik daten sammeln` | Abzüge aus GitHub für alle eingetragenen Projekte. Projekte mit `daten: aus` im Hauptzweig werden übersprungen, nicht erreichbare gemeldet (Exitcode 1) |
| `fabrik dashboard` | Lagebild und Auswertung über alle Projekte, siehe unten |

`fabrik init` trägt das Projekt in `projekte.yml` ein, sobald ein Daten-Repo eingerichtet ist, außer bei `daten: aus` oder `--no-github`. Die Kennung ist der Repo-Name ohne Konto. Ist sie vergeben, bricht der Eintrag ab, und `--kennung` wählt eine andere.

Vor jedem Senden fragt das Kit GitHub, ob das Daten-Repo privat ist. Ohne klares Ja geht nichts hinaus. Der Puffer wird erst nach dem Push geleert, Doppel erkennt das Kit an Zeitpunkt und Ereignisart. Zeilen, die der Prüfer ablehnt, bleiben lokal in `abgelehnt.jsonl` neben dem Puffer. `<quelle>` ist eine zufällige Kennung je Rechner, und Commits im Daten-Repo tragen feste, erfundene Autorenangaben. Das automatische Senden hat 30 Sekunden Zeit, danach versucht es der nächste Lauf erneut.

Die Einstellungen liegen je Nutzer in `~/.config/fabrik/daten.yml`: Daten-Repo und ob das Dashboard eingeschaltet ist. Nichts davon steht im Kit-Repo oder im Projekt-Repo. So richtet jeder Nutzer das Kit mit eigenem Daten-Repo und eigenen Projekten ein.

## Das Dashboard

Eingeschaltet wird es mit `fabrik dashboard einschalten`, ausgeschaltet entsprechend. Ein Board mit zwei Ansichten:

**Lagebild jetzt.** Was gerade wo passiert, über alle Projekte aus `projekte.yml`:

- offene Aufträge je Projekt nach Spalte: `Stapel`, `In Arbeit`, `Wartet auf dich`, dazu `Festgefahren`, `Vorfall` und `Dringend`
- laufende PRs mit Stufe T0 bis T3, Prüfrunde und letztem Urteil
- was dich braucht: Rückfragen bei T2/T3, `Wartet auf dich`, `Festgefahren`
- Kontingent der Partner und von Claude, soweit bekannt

Quelle sind die Issues und PRs bei GitHub, gelesen mit `gh`, und der jüngste Kontingentstand aus dem Puffer.

**Auswertung.** Die Kennzahlen oben, je Woche und je Projekt, die Liste der Aufträge mit Reibung und die Vergleiche für die Entscheidungen 1 und 2. Quelle ist das Daten-Repo.

**Technik.** Nur Python-Standardbibliothek. `fabrik dashboard` erzeugt auf Abruf eine eigenständige HTML-Datei mit dem Stand des Aufrufs, ohne externe Skripte, Schriften oder CDN. Eine Live-Ansicht mit einem Server nur auf `127.0.0.1` kommt später.

**Diskretion.** Das Dashboard bleibt lokal, das Kit bietet kein Hosting. GitHub Pages ist auch aus einem privaten Repo öffentlich sichtbar, außer bei GitHub Enterprise mit privaten Pages. Das Kit legt die erzeugte Seite deshalb nie ins Daten-Repo und veröffentlicht sie nie. Hosting kommt erst in Frage, wenn es einen wirklich privaten Weg gibt.

## Scheiben

1. **Ereignisformat und Puffer:** Prüfer für das Format, `usage.py` schreibt in den Puffer, das bestehende `usage.jsonl` wird übernommen. Gebaut.
2. **Daten-Repo:** `einrichten`, `senden`, `status`, Eintrag durch `fabrik init`, Sperre bei öffentlichem Repo. Gebaut.
3. **GitHub-Abzüge:** `sammeln` für Urteile, Issues, PRs, Reverts, Eingriffe und die Puffer-Kommentare aus Cloud-Sitzungen. Gebaut.
4. **Dashboard:** Lagebild über alle Projekte, dann Auswertung mit den Kennzahlen für die Entscheidungen 1 und 2 und der Reibungsliste.
5. **Sitzungszählwerte:** Zählwerte aus den Verläufen von Claude und Partner, verknüpft mit PR und Issue.

Später: Modell als Richter für auffällige Aufträge, ein fester Satz von Wiederholungsaufträgen für den nächsten Modellwechsel, freiwillige Bewertung einer Lieferung.

## Grenzen

- In Cloud-Sitzungen lässt GitHub laut Anthropic nur die REST-Schnittstelle zu. Der Kommentar läuft deshalb über `gh api`. Bau und Prüfung nutzen `gh issue` und `gh pr`, die GraphQL brauchen. Solange das so ist, entstehen in der Cloud kaum Ereignisse zu Aufträgen.
- Endet eine Cloud-Sitzung, ohne ihren Puffer als Kommentar abzulegen, gehen dessen Ereignisse verloren. Bei öffentlichen Projekt-Repos zählen aus der Cloud nur die Daten bei GitHub.
- Die Kommentare mit dem Puffer stehen am Issue, bis `sammeln` sie überträgt. Sie enthalten nur Zählwerte und Kennungen, sind für alle mit Lesezugriff auf das private Projekt-Repo aber sichtbar.
- `daten: aus` stoppt neue Ereignisse. Was vorher im Puffer eines eingetragenen Projekts lag, kann ein anderes Projekt auf demselben Rechner noch mitsenden.
- Sitzungsverläufe gibt es nur, solange die jeweilige CLI sie aufhebt.
- Eine Änderung an den Sammelskripten erreicht ein Projekt erst mit dem nächsten `fabrik init`.
- Vergleiche zwischen Prüfern taugen nur bei vergleichbaren Aufträgen. Der Bericht zeigt deshalb immer Größe und Stufe mit.

## Entscheidungen

Entschieden am 29. November 2026:

1. **Sammelstelle:** ein eigenes privates Daten-Repo je Nutzer.
2. **Für wen:** eine Funktion für alle Nutzer des Kits, jeder sammelt nur für sich.
3. **Lagebild auf Abruf:** `fabrik dashboard` erzeugt die Seite mit dem Stand des Aufrufs. Live später.
4. **Kein Hosting:** Das Dashboard bleibt lokal.
5. **Cloud-Sitzungen:** Puffer als Issue-Kommentar mit festem Präfix, abgeholt von `sammeln`. Bei öffentlichen Projekt-Repos kein Kommentar, nur die Daten bei GitHub zählen.

Entschieden am 22. Dezember 2026:

6. **Zuerst zwei Fragen:** Welches Modell und welche Stufe passt je Rolle, und prüft Claude allein schlechter als über Kreuz?
7. **Sitzungsverläufe:** nur Zählwerte, keine Gesprächstexte.
8. **Reibung:** zuerst nur aus festen Signalen. Ein Modell als Richter kommt später und nur für auffällige Aufträge.

## Quellen

Alle öffentlich. Übernommen sind nur Ideen, kein Code.

- **V1:** Armin Ronacher, Vortrag über die Auswertung eines Jahres eigener Agenten-Sitzungen: Korrekturen, Abbrüche, Laufdauer, Werkzeug-Mix. Kernaussage: Jedes Modell ändert das Verhalten, und das sieht nur, wer misst. <https://www.youtube.com/watch?v=JNexz3Tbiu8>
- **V2:** Dex Horthy, Vortrag über Software-Fabriken, die mit der Zeit dazulernen: alles bewerten, aus vergangenen Sitzungen lernen. <https://www.youtube.com/watch?v=-NFMsM2y0Vk>
- **Reibungssignale und Auswertung:** Produktseiten von Factory zu Signals und Analytics. Die Zahlen dort sind Werbeaussagen. <https://factory.com/news/factory-signals>, <https://factory.com/product/analytics>
- **Ergebnisse statt Ausstoß:** <https://slopmanifesto.com/>
