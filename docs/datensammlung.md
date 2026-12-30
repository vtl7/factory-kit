# Datensammlung, Lagebild und Auswertung – Konzept

Stand 30. Dezember 2026. Das Konzept ist abgeschlossen, gebaut sind alle [Scheiben](#scheiben) 1 bis 8. Bei Widerspruch gilt [`KONZEPT.md`](../KONZEPT.md).

## Ziel

Drei Teile, die aufeinander aufbauen, aber getrennt gebaut werden:

- **Datensammlung:** Das Kit sammelt Zählwerte über seine eigenen Abläufe, in jedem Projekt, in das es eingebunden ist, und führt sie projektübergreifend zusammen.
- **Lagebild,** für den Product Owner: Was läuft gerade wo, und wo wird er gebraucht? Über alle Projekte, am Rechner.
- **Auswertung,** für die KI: Wo hakt die Fabrik, und hat die letzte Änderung geholfen? Daraus entstehen Vorschläge, über die der Product Owner entscheidet.

Die Fabrik soll mit der Zeit besser werden, und das sieht nur, wer misst. Jedes neue Modell verändert das Verhalten von Bau und Prüfung, auch wenn am Kit nichts geändert wird. Gemessen werden Ergebnisse, nicht Ausstoß: ob eine Lieferung abgenommen wurde und Bestand hat, nicht Zeilen, PRs oder Tokens. Die Ideen stammen aus öffentlichen Vorträgen und Texten, siehe [Quellen](#quellen).

## Begriffe

| Begriff | Bedeutung |
| --- | --- |
| Auftrag | ein Issue mit Auftragsblatt. Wie es um ihn steht, weiß GitHub |
| abgeschlossener Auftrag | geschlossenes Issue, zu dem es mindestens einen PR gab, auch einen verworfenen |
| Sitzung | ein laufender Chat eines Agenten. Was sie gerade tut, weiß der Rechner |
| Zuordnung | der lokal gespeicherte Zusammenhang zwischen Sitzung und Auftrag |
| zuletzt bewegt | der jüngste Zeitpunkt aus Commit, Kommentar, Label oder Aufruf eines Kit-Skripts. In der Anzeige: „Letzte Aktivität“ |
| Gebraucht | Arbeit steht still, bis der Product Owner etwas entscheidet oder tut |
| Aufstellung | welches Modell gebaut und welches geprüft hat, mit Stufe, über Kreuz oder allein |

## Versprechen an alle Nutzer

Die Datensammlung ist eine Funktion für jeden, der das Kit nutzt. Jeder sammelt nur für sich.

1. **Nur in das eigene private Daten-Repo.** Nichts geht an die Maintainer des Kits oder an Dritte. Das Kit enthält keine Telemetrie.
2. **Erst nach Einrichtung.** Ohne `fabrik daten einrichten` wird nichts zentral gespeichert, der Puffer bleibt auf dem Rechner. Jedes Projekt kann die Sammlung in `.fabrik/fabrik.yml` mit `daten: aus` abschalten.
3. **Nur Zählwerte und Kennungen.** Keine Gesprächstexte, keine Prompts, keine Diffs, keine Dateiinhalte, keine Befehlszeilen, keine Pfade. Sitzungsverläufe werden nicht übernommen.
4. **Offenes Format.** Jedes Feld ist unten beschrieben. Ein Skript lehnt jedes Ereignis mit unbekanntem Feld oder Freitext ab.
5. **Privat erzwungen.** Ist das Daten-Repo nicht privat, verweigert das Kit das Schreiben.

Das Lagebild sammelt nichts und sendet nichts. Es zeigt Titel und Fragen aus GitHub nur an und hält sie nur im Arbeitsspeicher.

## Datenquellen der Sammlung

Zwei Arten von Daten, zwei Wege:

**Aus GitHub ableitbar.** Issues mit Größe, Stufe und Labels, die Marker der Prüfurteile an PRs, Merges, Reverts und Vorfälle aus `merge_audit.py`, Commit-Trailer `Gebaut-von` und Kommentare mit dem Präfix `Eingriff:`, die der Leitstand bei jeder technischen Rettung schreibt. Diese Daten liegen schon zentral bei GitHub. Das Kit liest sie beim Sammeln für alle eingetragenen Projekte und legt Abzüge im Daten-Repo ab. Die CI muss dafür nirgends hinschreiben.

**Nur lokal vorhanden.** Partnerläufe mit Tokens, Punkten und Sitzungszahl, Kontingentstände, Bremsentscheidungen und das Zurücksetzen von Rundenbudgets (`~/.fabrik/usage.jsonl`). Die Kit-Skripte im Projekt schreiben sie als Ereignisse in einen lokalen Puffer und senden sie ins Daten-Repo.

**Was Claude selbst tut.** Claudes Bau und Prüfung stehen wie Partnerläufe als `lauf_start` und `lauf_ende` im Puffer, mit `hersteller: claude`. Der Beginn des Baus eines Auftrags ist der früheste `lauf_start` mit `rolle: bauen`.

| Schritt | Wer schreibt | Modell |
| --- | --- | --- |
| `build.py start` oder `wait` meldet, dass Claude baut | `lauf_start`, ohne `stufe` | noch unbekannt |
| `build.py claude`, ruft, wer baut | `lauf_start`, falls noch keiner offen ist | des Aufrufers |
| `build.py claude-fertig` | `lauf_ende` mit Dauer: `gruen`, `ohne_aenderung` oder `abgebrochen` | aus `build.py claude` |
| `review.py prompt` | `lauf_start` mit `rolle: pruefen` | noch unbekannt |
| `review.py pruefer`, ruft der prüfende Subagent | nichts, merkt nur das Modell | des Subagenten |
| `review.py record --reviewer claude` | `lauf_ende` mit Dauer, `gruen`. Das Urteil steht im Abzug | aus `review.py pruefer` |

Das Modell steht deshalb verlässlich am `lauf_ende`. Claude-Läufe haben weder `zaehler` noch `kontingent`. Design-Entwürfe und freie Prüfungen durch Claude werden nicht erfasst.

**Woher das Modell kommt.** Claude Code gibt dem Stufen-Hook das Feld `model`, im Subagenten dessen eigenes ([Doku](https://code.claude.com/docs/en/hooks), ab Version 2.1.345). Der Hook merkt es je Sitzung und Agent unter `~/.fabrik/sitzungen/<Sitzung>/`, dazu nur den Aufruf von `build.py claude` und `review.py pruefer`, neu zusammengesetzt aus geprüften Werten. Steht der Befehl nicht allein in genau dieser Form da, bleibt das Modell unbekannt. Die Skripte finden ihre Sitzung über `CLAUDE_CODE_SESSION_ID`. Ist das Modell unbekannt, fehlt das Feld: bei älteren Versionen, ohne Hook oder wenn der Befehl nicht aufgerufen wurde. Geraten wird nie, und auf Entscheidung und Ausgabe des Hooks hat das Merken keinen Einfluss.

**Cloud.** Baubeginn und Läufe schreiben die Skripte selbst, sie reisen mit dem Puffer-Kommentar. Das Modell braucht den Hook aus dem Repo. Den führen Cloud-Sitzungen mit genau einem Repo aus, Threads in Cloud-Projekten und Sitzungen mit mehreren Repos nicht ([Doku](https://code.claude.com/docs/en/cloud-environments)). Dort fehlt das Modell.

**Größe.** Das Auftragsblatt nennt sie in einer eigenen Zeile `Größe: S`, `M` oder `L`. Der Abzug liest diese Zeile vorrangig, ältere Blätter wie bisher.

## Aufbau

```
Projekt A ─┐  Kit-Skripte im Projekt        lokaler Puffer        privates Daten-Repo
Projekt B ─┼─ schreiben Ereignisse ──────▶ ~/.fabrik/puffer/ ──▶ ereignisse/
Projekt C ─┘  (build, review, gate, …)      fabrik daten senden

GitHub (Issues, Urteile, PRs aller Projekte) ── fabrik daten sammeln ──▶ github/

GitHub + Sitzungen auf diesem Rechner ── fabrik lagebild ──▶ Seite auf 127.0.0.1
Daten-Repo ── fabrik auswertung ──▶ Text für die KI
```

Gesendet wird am Ende jedes Bau- und Prüfschritts. Klappt das nicht, bleibt das Ereignis im Puffer und geht beim nächsten Mal mit. So funktioniert die Sammlung lokal und in geplanten Aufgaben.

**Cloud-Sitzungen** schreiben nicht direkt ins Daten-Repo. Am Ende jedes Bau- und Prüfschritts hängt das Kit dort den Puffer als Kommentar mit dem Marker `fabrik-puffer` ans Issue des Auftrags, ohne Issue an den PR, nur mit Zählwerten. Ereignisse ohne beides werden verworfen und gezählt gemeldet. Erlaubt wird das je Projekt mit `cloud_kommentare: an` in `.fabrik/fabrik.yml`, ab Werk ist es aus: Eine Cloud-Sitzung kennt die Einstellungen des Rechners nicht. Ohne Erlaubnis wird der Puffer verworfen. Schlägt der Kommentar fehl, bleibt er stehen. Freitext lehnt der Formatprüfer ab. `fabrik daten sammeln` holt diese Kommentare ab, überträgt sie ins Daten-Repo, eine Datei je Sitzung, und löscht sie nach erfolgreichem Push. Andere Kommentare löscht es nie. Enthält einer ungültige Ereignisse, werden nur die gültigen übertragen, und er bleibt mit einem Hinweis stehen. Nach einem Abbruch räumt der nächste Aufruf auf demselben Rechner auf. `sammeln` übernimmt nur Puffer-Kommentare und Urteile von Konten mit Schreibrecht am Repo, nach derselben Regel wie die Prüfung. Ist das Projekt-Repo nicht privat, entfällt der Kommentar: Der Puffer wird verworfen, und es zählen nur die Daten, die ohnehin bei GitHub liegen. Direktes Schreiben aus der Cloud ins Daten-Repo ist eine spätere Erweiterung.

### Das Daten-Repo

```
<eigenes-konto>/fabrik-daten   (privat)
├── projekte.yml                                  Projekte mit Kennung, Repo, seit, Kit-Version
├── ereignisse/<projekt>/<JJJJ-MM>/<quelle>.jsonl  nur anhängen, eine Datei je Rechner oder Sitzung
├── github/<projekt>/<JJJJ-MM-TT>.json            Abzüge aus GitHub
├── auswertungen/                                 ein Eintrag je Auswertung (Scheibe 8)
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

`gate`, `urteil`, `sitzung` und die Zähler `werkzeugaufrufe`, `werkzeugfehler` und `abgelehnt` erlaubt der Prüfer, geschrieben werden sie nicht. Keine Kennzahl braucht sie.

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

## Die Befehle

`fabrik daten` im Kit, dazu `.claude/fabrik/daten.py` in jedem Projekt für die Ereignisse. Lagebild und Auswertung sind eigene Befehle.

| Befehl | Aufgabe |
| --- | --- |
| `fabrik daten einrichten --repo <konto>/<name>` | Daten-Repo anlegen oder prüfen (muss privat sein), Eintrag in `~/.config/fabrik/daten.yml`, Projekt im aktuellen Ordner eintragen |
| `fabrik daten status` | Was gesammelt wird, wohin, Größe des Puffers, letzter Versand, eingetragene Projekte |
| `fabrik daten senden` | Puffer ins Daten-Repo schieben |
| `fabrik daten sammeln` | Abzüge aus GitHub für alle eingetragenen Projekte. Projekte mit `daten: aus` im Hauptzweig werden übersprungen, nicht erreichbare gemeldet (Exitcode 1) |
| `fabrik lagebild` | Startet den kleinen lokalen Server, falls er nicht läuft, und öffnet das [Lagebild](#das-lagebild) |
| `fabrik auswertung` | Rechnet die Kennzahlen und gibt sie als Text für die KI aus, siehe [Auswertung](#die-auswertung). Schreibt nichts |
| `fabrik auswertung eintragen` | Hält eine Auswertung im Daten-Repo fest, je Vorschlag mit `--vorschlag`, sonst mit `--keine-vorschlaege` |
| `fabrik auswertung nachtragen` | Trägt die fehlende Issue-Nummer eines angenommenen Vorschlags nach |
| `fabrik auswertung wortpruefung <Datei>` | Prüft einen Text gegen die private Wortliste und die Projekte aus dem Daten-Repo |

Einen Schalter gibt es nicht: Lagebild und Auswertung laufen nur, wenn sie jemand aufruft.

`fabrik init` trägt das Projekt in `projekte.yml` ein, sobald ein Daten-Repo eingerichtet ist, außer bei `daten: aus` oder `--no-github`. Die Kennung ist der Repo-Name ohne Konto. Ist sie vergeben, bricht der Eintrag ab, und `--kennung` wählt eine andere.

Vor jedem Senden fragt das Kit GitHub, ob das Daten-Repo privat ist. Ohne klares Ja geht nichts hinaus. Der Puffer wird erst nach dem Push geleert, Doppel erkennt das Kit an Zeitpunkt und Ereignisart. Zeilen, die der Prüfer ablehnt, bleiben lokal in `abgelehnt.jsonl` neben dem Puffer. `<quelle>` ist eine zufällige Kennung je Rechner, und Commits im Daten-Repo tragen feste, erfundene Autorenangaben. Das automatische Senden hat 30 Sekunden Zeit, danach versucht es der nächste Lauf erneut.

Die Einstellungen liegen je Nutzer in `~/.config/fabrik/daten.yml`: das Daten-Repo und die Kennung des Rechners. Nichts davon steht im Kit-Repo oder im Projekt-Repo. So richtet jeder Nutzer das Kit mit eigenem Daten-Repo und eigenen Projekten ein.

## Das Lagebild

Das Lagebild zeigt an und führt hin, es ändert selbst nichts. Es braucht kein Daten-Repo und funktioniert auch bei `daten: aus`. Alle Schwellen und Zeiten in diesem Abschnitt sind geschätzte Startwerte und müssen änderbar sein.

### Was es zeigt

Eine Liste nach Dringlichkeit, von oben nach unten. Jede Gruppe nennt ihre Anzahl, leere Gruppen entfallen.

| Gruppe | Inhalt |
| --- | --- |
| **Gebraucht** | in dieser Reihenfolge: offener `Vorfall`, Wartendes mit `Dringend`, Sitzungen, die auf Antwort oder Freigabe warten (auch die Merge-Rückfrage bei T2/T3), `Festgefahren`, übriges `Wartet auf dich` |
| **Nachsehen** | was vielleicht hängt, siehe unten |
| **Läuft** | eine Zeile je Auftrag |
| **Als Nächstes** | je Projekt, in dem nichts läuft und nichts auf den Product Owner wartet, genau ein Vorschlag: nächster Auftrag aus dem `Stapel` (`Dringend` vor dem ältesten), sonst ältestes `Konzept`, sonst älteste `Idee`. Dazu „Auswertung lohnt sich“ |
| **Liegt lange** | eine Zeile je Projekt mit Anzahl und ältestem Eintrag: `Stapel` über 14 Tage, `Konzept` und `Idee` über 30 Tage |

- Innerhalb einer Gruppe steht oben, was sich am längsten nicht bewegt hat.
- **Nicht gebraucht** wird der Product Owner bei einem Halt am Nutzungslimit vor dem Reset, bei roter CI und bei `CHANGES` in Runde 1 oder 2. `Dringend` allein ist ein Vorrang, kein Warten.
- **Nachsehen** heißt: Der Auftrag ist `In Arbeit`, und seine Sitzung ruht, ist von diesem Rechner verschwunden oder arbeitet seit 2 Stunden ohne Bewegung. So fallen auch Fragen auf, die eine Sitzung im Fließtext stellt.
- **Sitzungen ohne Auftrag** erscheinen nur, wenn sie warten. Sitzungen außerhalb der eingetragenen Projekte erscheinen nicht.
- **Kontingent** erscheint nur, wenn es etwas aufhält: welcher Dienst bis wann pausiert und welche Aufträge warten, soweit bekannt.

### Aufbau der Seite

- **Überschrift:** ein Satz wie „4 Sachen brauchen dich“ oder „Gerade braucht dich nichts“, daneben der Stand mit Datum und Uhrzeit. Die Zahl steht auch im Fenstertitel, etwa „(4) Lagebild“.
- **Hinweiszeile** nur bei Bedarf: eine Quelle ist nicht lesbar, oder das Kontingent hält etwas auf.
- **Zeile:** links das Projekt, in der Mitte Titel und Erklärung, rechts „Letzte Aktivität vor …“. Der Name der Sitzung steht immer dabei, Links zu Issue und PR klein daneben.
- **Gebraucht** nennt Art, Grund und was zu tun ist. Steht die Frage, der Vorschlag oder das zu prüfende Kriterium bei GitHub, erscheint es im Wortlaut. Dafür bekommen Abnahme-Kommentar, Vorfall-Issue und Übergabe eine feste Zeile. Fragen aus der Sitzung selbst werden nicht ausgelesen, dort steht nur, dass es eine gibt.
- **Läuft** zeigt den Schritt als Balken und Wort, den Teil, die Prüfrunde ab Runde 2, bei T2/T3 „braucht später deine Freigabe“ und welcher Agent mit welchem Modell gerade arbeitet. Gezeigt wird, wer die Arbeit macht, nicht wer sie beauftragt hat. Unbekanntes heißt „Modell unbekannt“. Tokens, Commits, einzelne Urteile und CI-Details bleiben draußen.
- **Alltagssprache:** „Teil 2 von 3“ statt Scheibe, „automatische Tests“ statt CI, „wird geprüft“ statt prüft, „Änderung in den Hauptzweig übernehmen?“ statt Merge.

[Entwurf mit erfundenen Projekten](https://github.com/vtl7/factory-kit/tree/prototype/lagebild/docs/prototypen/lagebild), Wegwerfcode.

### Woher die Angaben kommen

GitHub sagt, wie es um den **Auftrag** steht, der Rechner, was die **Sitzung** tut. Keine Quelle überschreibt die andere. Einen eigenen Hook dafür gibt es nicht.

**Schritt,** nur aus GitHub und damit auch für Cloud-Sitzungen:

| Lage bei GitHub | Schritt |
| --- | --- |
| kein PR, letztes Urteil `CHANGES` oder weitere Scheiben offen | baut |
| neuer Stand gepusht, noch kein Urteil dazu | prüft |
| `APPROVE` für den ganzen PR, noch nicht gemergt | CI |
| gemergt, Issue noch offen | Abnahme |

Die Scheibe steht im letzten Prüfurteil. Vor dem ersten Urteil meldet sie das Bau-Skript lokal. Ist sie unbekannt, bleibt das Feld leer.

**Neutrales Format,** damit andere Agenten später dazukommen können. Gebaut wird vorerst nur der Adapter für Claude Code. Beide Teile sind über Agent und Sitzungskennung verbunden:

| Teil | Wer schreibt | Felder |
| --- | --- | --- |
| **Zuordnung,** lokal gespeichert | Kit-Skripte bei jedem Aufruf | Agent, Sitzung, Projekt, Auftrag, Scheibe, letzter Aufruf, ausführender Agent und sein Modell |
| **Zustand,** bei jeder Abfrage frisch, nie gespeichert | Adapter des Agenten | Agent, Sitzung, Name der Sitzung, Ordner, Zustand |

- **Zustände:** `arbeitet`, `wartet auf Antwort`, `wartet auf Freigabe`, `ruht`, `unbekannt`. „Fertig“ gibt es nicht: Ob ein Auftrag fertig ist, weiß GitHub.
- **Adapter für Claude Code:** `claude agents --json --all`, der dokumentierte Abfrageweg, siehe [Recherche](https://github.com/vtl7/factory-kit/blob/research/sitzungszustaende/docs/recherche/sitzungszustaende.md).
- **Ohne Zuordnung** hilft der Branch-Name `fabrik/N-kurzname`. Ist beides unklar, heißt es „ohne Auftrag“, geraten wird nicht.
- **Aufräumen:** Die Zuordnung wird gelöscht, wenn der Auftrag geschlossen ist, nicht nach Alter.
- **Leitstand:** Die Kit-Skripte merken sich je Projekt, welche Sitzung der Leitstand ist, unabhängig von einem Auftrag, bis eine neue ihn ablöst.
- **Modell:** Beim Partner kennen es die Kit-Skripte. Bei Claude schreibt es der vorhandene Stufen-Hook mit. Das Mitschreiben darf die Sperre nie beeinflussen.
- **Projekte:** eine eigene lokale Liste, die `fabrik init` füllt. Einträge aus `projekte.yml` werden einmal übernommen. Zu welchem Projekt eine Sitzung gehört, folgt aus ihrem Ordner über Git.

### Wenn sich die Quellen widersprechen

Es zählt, ob Arbeit stillsteht:

- `Wartet auf dich` oder `Festgefahren`, aber die Sitzung arbeitet: „Läuft“. Hört sie auf, wieder „Gebraucht“.
- Offener `Vorfall`: immer „Gebraucht“.
- Auftrag noch im `Stapel`, aber eine Sitzung arbeitet daran: „Läuft“.
- Issue geschlossen, Sitzung noch offen: erscheint nur, wenn sie wartet.
- Mehrere Sitzungen an einem Auftrag: „wartet“ vor „arbeitet“ vor „ruht“.
- Nie eine Sitzung auf diesem Rechner bekannt, etwa in der Cloud: „Läuft“ mit dem Zusatz „nicht auf diesem Rechner“, nach 2 Stunden ohne Bewegung „Nachsehen“.

### Was ein Klick tut

Der Product Owner chattet, antwortet und gibt immer in der echten Sitzung frei. Ein Freigabeknopf im Lagebild liefe am Stufen-Hook vorbei. So bleiben die Sperren für T0 bis T3 unverändert, und es gibt sie nur einmal.

| Lage | Ziel |
| --- | --- |
| eine Sitzung wartet auf Antwort oder Freigabe | diese Sitzung |
| `Festgefahren`, `Vorfall` oder `Wartet auf dich`, ohne dass eine Sitzung wartet, auch wenn die Bau-Sitzung noch offen ist | Leitstand des Projekts |
| „Nachsehen“ und „Läuft“ | die Bau-Sitzung, solange sie auf diesem Rechner vorhanden ist |
| die Bau-Sitzung ist nicht auf diesem Rechner | Issue oder PR bei GitHub |
| Vorschlag unter „Als Nächstes“ | Leitstand des Projekts |
| „Auswertung lohnt sich“ | neue Sitzung im Ordner des Kits |

Führt der Klick zum Leitstand, liegt ein passender Satz in der Zwischenablage, etwa „Starte Auftrag #33“. Ist kein Leitstand bekannt, öffnet sich eine neue Sitzung im Projekt, und der Satz steht schon da. Abgeschickt wird immer vom Product Owner.

### Technik

- **Server:** nur Python-Standardbibliothek, nur auf `127.0.0.1`, ohne externe Skripte, Schriften oder CDN. Er startet beim Öffnen des Lagebilds. War 30 Minuten lang keine Seite offen, beendet er sich, Ruhezustand zählt nicht mit. Ein zweites Öffnen nutzt den laufenden Server. Kein Start beim Anmelden, kein Dauerdienst.
- **Aktualisierung:** Sitzungen alle 10 Sekunden, GitHub jede Minute mit bedingten Abfragen (`ETag`), dazu ein Knopf „Jetzt aktualisieren“. Nach dem Ruhezustand sofort. Ohne offene Seite wird nichts abgefragt.
- **Klick:** Die Seite meldet ihn an den Server, und der öffnet den Link. Direkte `claude://`-Links lässt der Browser-Bereich der Claude-App nicht durch. Der Server öffnet nur Links, die er selbst kennt, und lehnt fremde Anfragen ab. Für eine Sitzung ist das `claude://resume?session=<Kennung>`, für eine neue `claude://code/new?folder=…&q=…`.
- **Platz in der App:** Eine geöffnete Sitzung ersetzt die bisherige Ansicht. Sichtbar bleibt das Lagebild in einem eigenen Fenster.
- **Keine Benachrichtigung.** Die Claude-App meldet selbst, wenn eine Sitzung wartet.

**Alter und Ausfall.** Gezeigt wird, was da ist, und oben steht, was fehlt:

| Lage | Was man sieht |
| --- | --- |
| Sitzungen älter als 1 Minute oder GitHub älter als 5 Minuten | Hinweis mit Quelle und Uhrzeit, Überschrift „Mindestens …“, nie „Gerade braucht dich nichts“ |
| GitHub oder ein Projekt nicht lesbar | letzter Stand mit Uhrzeit, bis zu 1 Stunde. Danach nur noch wartende Sitzungen, mit Hinweis |
| Abfrage der Sitzungen antwortet nicht | nach 1 Minute verschwindet ihr Zustand. Die Aufträge bleiben, ohne den Hinweis auf eine fehlende Sitzung |
| Server läuft nicht mehr | Die Seite wird blass, oben steht „Das Lagebild läuft nicht mehr, Stand von …“ und wie man es wieder öffnet. Die Zahl im Fenstertitel verschwindet |

Der letzte Stand liegt nur im Arbeitsspeicher des Servers, nie in einer Datei.

**Kein Hosting.** Das Lagebild bleibt auf dem Rechner. Das Kit legt die Seite nie ins Daten-Repo und veröffentlicht sie nie.

## Die Auswertung

Der Product Owner startet sie, ein Skript rechnet, die KI deutet. Geändert wird nur nach seinem Ja und über einen normalen Auftrag.

### Start

- Gestartet wird sie in einer Sitzung im Ordner des Kits, nie nach Zeitplan und nie von selbst. Dort gelten die Regeln zur Diskretion, und dort liegt die private Wortliste. Ein Skill im Kit-Repo führt durch den Ablauf, in die Projekte wird er nicht kopiert.
- Das Lagebild zeigt „Auswertung lohnt sich“, sobald seit der letzten Auswertung 10 Aufträge abgeschlossen sind. Startwert, änderbar.
- Ohne Daten-Repo gibt es weder Auswertung noch Hinweis.

### Kennzahlen

Fünf, gezählt je abgeschlossenem Auftrag:

| Kennzahl | Zeigt | Quelle |
| --- | --- | --- |
| Nachbesserungsrunden: Anteil ohne Runde, dazu der Durchschnitt | Qualität von Auftragsblatt und Bau | Prüfurteile |
| Anteil ohne Eingriff des Product Owners | Selbstständigkeit | Issues |
| Anteil mit `Festgefahren`, `Vorfall` oder Rücknahme | Schaden | Issues, PRs |
| Dauer vom Beginn des Baus bis zum Merge, nur Median | Tempo | Ereignisse, GitHub |
| Verbrauch des Partners und Halte am Nutzungslimit | Kosten | Ereignisse |

- **Je Aufstellung:** So werden auch neue oder schwächere Modelle getrennt sichtbar. Das ist ein Anhaltspunkt, keine Rangliste, denn im Alltag bekommt jede Aufstellung andere Aufträge. Ob ein Modell besser ist oder die Prüfung über Kreuz sich lohnt, lässt sich daraus nicht sicher ablesen.
- **Vorher und Nachher** trennt ein Wechsel der Aufstellung oder ein umgesetzter Vorschlag, nicht jede Kit-Version. Die Mischung aus Größe und Risikostufe steht neben jedem Vergleich.
- **Unsicherheit:** Jede Zahl steht mit ihrer Fallzahl da, jeder Anteil mit seiner Unsicherheit, berechnet mit einem Verfahren für kleine Fallzahlen, etwa dem Wilson-Intervall. „Besser“ oder „schlechter“ steht nur bei deutlichem Unterschied, sonst „nicht zu unterscheiden“. Rechenbeispiel: 6 von 10 gegen 9 von 10 kann noch Zufall sein.

### So wird gerechnet

Festlegungen, die der Bau getroffen hat:

- **Aufstellung:** aus den Läufen mit `rolle` `bauen` und `pruefen`, ergänzt um `gebaut_von` und die Prüfer der Urteile. Ohne Modell heißt es „Modell unbekannt“. „Allein“ heißt, dass jeder prüfende Hersteller auch gebaut hat, oder dass das Issue `Prüfung: Claude allein` trägt. „Über Kreuz“ heißt ohne Überschneidung, sonst „gemischt“.
- **Runden:** Urteile `CHANGES` und `ESCALATE` über alle PRs des Auftrags. Ohne jedes Urteil ist die Zahl unbekannt.
- **Schaden:** `Festgefahren` (auch ab drei Runden, falls das Label schon entfernt ist), `Vorfall` am Issue des Auftrags oder ein gemergter Revert eines seiner PRs. Ein Vorfall in einem eigenen Issue lässt sich keinem Auftrag zuordnen und zählt nur über die Rücknahme.
- **Verbrauch:** unbekannt, wenn die Läufe nicht decken, was GitHub über den Partner weiß (`gebaut_von`, seine Urteile).
- **Dauer:** vom ersten `lauf_start` beim Bauen bis zum letzten Merge ohne Reverts.
- **Deutlicher Unterschied:** Das Intervall der Differenz (Newcombe, aus Wilson) enthält die 0 nicht, bei mindestens 5 Fällen je Seite. Nur Anteile werden so beurteilt, Dauer und Verbrauch stehen ohne Urteil.
- **Umgesetzt** ist ein angenommener Vorschlag mit dem Schließen seines Issues, bei Änderungen am Rechner mit dem Eintrag. Vorschläge ans Kit lassen sich nur beurteilen, wenn das Kit selbst eingetragen ist. Wann ein Projekt die Änderung mit `fabrik init` übernommen hat, fließt nicht ein.
- **Eingriffe** zählen nur, soweit sie als Kommentar `Eingriff:` festgehalten sind. Vor Kit 0.7.0 gab es diese Kommentare nicht, ältere Aufträge wirken deshalb selbstständiger.

### Ablauf

1. `fabrik auswertung` rechnet und gibt kompakten Text mit festen Tabellen aus, dazu die auffälligen Aufträge mit Nummer. Die KI rechnet nicht selbst, liest aber bei diesen Aufträgen nach.
2. Zuerst kommen die früheren Vorschläge: geholfen, nicht geholfen oder nicht zu unterscheiden. Hat etwas nicht geholfen, darf die KI die Rücknahme vorschlagen.
3. Der Product Owner bekommt im Chat eine kurze Antwort: was auffällt, was unklar ist und höchstens drei Vorschläge. Jeder nennt die Beobachtung mit Fallzahl, die vermutete Ursache, die Änderung und woran man später sieht, ob sie geholfen hat. „Nichts zu ändern“ ist ein gültiges Ergebnis. Die vollständigen Tabellen gibt es auf Nachfrage.
4. Nach seinem Ja geht jeder Vorschlag seinen Weg:

| Ursache | Ziel | Weg |
| --- | --- | --- |
| nur ein Projekt betroffen | `AGENTS.md` oder `.fabrik/fabrik.yml` dort | fertiger Satz für den Leitstand des Projekts, der das Issue anlegt |
| Modell oder Stufe passt nicht | Einstellung des Partners auf dem Rechner | Product Owner bestätigt die Änderung |
| mehrere Projekte betroffen | Kit | Issue im Kit-Repo |

Die Auswertung selbst ändert nichts an Projekten. Automatisch gemeldet wird nie etwas.

### Vom privaten Befund ins öffentliche Kit

- Öffentlich steht nur die allgemeine Regel mit Begründung, ohne Zahlen und ohne Hinweis auf Projekte. Erfundenes Beispiel: „Der Skill `auftrag` soll unklare Kriterien vor dem Bau nachfragen, weil sie sonst zu zusätzlichen Prüfrunden führen.“
- Vor dem Anlegen sieht der Product Owner den genauen Text und gibt ihn frei.
- Ein Skript prüft den Text gegen die private Wortliste. Es findet nur bekannte Begriffe und ersetzt den Blick des Product Owners nicht.

### Gedächtnis

Der Bericht wird nicht gespeichert, das Skript kann die Zahlen neu berechnen. Im privaten Daten-Repo bleibt je Auswertung ein Eintrag ohne Freitext, auch wenn es keinen Vorschlag gab:

| Teil | Felder |
| --- | --- |
| Auswertung | Zeitpunkt, Liste der Vorschläge (darf leer sein) |
| Vorschlag | Kennzahl, betroffener Teil der Fabrik, Ziel (Kit, Rechner oder Kennung des Projekts), angenommen oder abgelehnt, Issue-Nummer |

Ein Eintrag ist eine Datei `auswertungen/<Zeitpunkt>.json` mit `schema` (1), `zeit` und `vorschlaege`, höchstens drei. Je Vorschlag:

- `kennzahl`: `runden`, `eingriffe`, `schaden`, `dauer`, `verbrauch`
- `teil`: `auftrag`, `bauen`, `pruefen`, `abnahme`, `gate`, `risiko`, `stufen_hook`, `ci`, `daten`, `lagebild`, `auswertung`, `partner`, `projektregeln`, `projekteinstellung`
- `ziel`: `kit`, `rechner` oder die Kennung eines Projekts
- `entscheidung`: `angenommen` oder `abgelehnt`
- `issue`: Nummer, kann fehlen

Der Zeitpunkt sagt dem Lagebild, ab wann es neu zählt. Die Vorschläge verhindern, dass Abgelehntes immer wiederkommt. Fehlt bei einem angenommenen Vorschlag für ein Projekt noch die Issue-Nummer, fragt die nächste Auswertung danach.

## Scheiben

Alle sind gebaut:

1. **Ereignisformat und Puffer:** Prüfer für das Format, `usage.py` schreibt in den Puffer, das bestehende `usage.jsonl` wird übernommen.
2. **Daten-Repo:** `einrichten`, `senden`, `status`, Eintrag durch `fabrik init`, Sperre bei öffentlichem Repo.
3. **GitHub-Abzüge:** `sammeln` für Urteile, Issues, PRs, Reverts, Eingriffe und die Puffer-Kommentare aus Cloud-Sitzungen.
4. **Lagebild: sehen.** `fabrik lagebild` mit Server, laufender Aktualisierung und allen Zuständen bei Alter und Ausfall. Lokale Projektliste, Adapter für Claude Code, Zuordnung über den Branch-Namen. Gruppen „Gebraucht“ und „Läuft“, mit Schritt, Name der Sitzung und Links zu GitHub. Ruht eine Sitzung oder fehlt sie, steht das bis Scheibe 5 in ihrer Zeile unter „Läuft“. Der Code liegt unter `kit/lagebild/` und wird nicht in Projekte kopiert. Zeiten und Port stehen in `~/.config/fabrik/lagebild.yml`, die Projektliste in `~/.config/fabrik/projekte.json`.
5. **Lagebild: hinführen.** Die Arbeitsskripte schreiben Zuordnung, Scheibe, Agent, Modell und Leitstand mit, neben den Modell-Dateien unter `~/.fabrik/sitzungen/`. Der Klick öffnet Sitzung oder Leitstand. Dazu die Gruppe „Nachsehen“. Festlegungen, die der Bau getroffen hat:
   - **Mitschreiben:** `build.py`, `review.py`, `gate.py` und `ci.py`. `labels.py`, `risk.py`, `build.py budget` und `review.py design` nicht: Sie laufen auch im Leitstand, und der soll nicht als Bau-Sitzung gelten.
   - **Leitstand:** Der Skill `auftrag` ruft als Erstes `sessions.py leitstand` auf. Geraten wird er nicht.
   - **Zwischenablage:** Den Satz kopiert der Server, nicht die Seite, auch vor einer neuen Sitzung.
   - **Terminal und Hintergrund:** Eine laufende Sitzung mit eigenem Terminal oder im Hintergrund wird nicht geöffnet, damit nicht zwei Prozesse denselben Verlauf schreiben.
   - **Beendete Sitzung:** Liegt ihr Verlauf noch auf dem Rechner, öffnet der Klick sie weiterhin.
6. **Fehlende Daten:** Modell von Claude, Beginn des Baus und verlässliche Größe.

7. **Lagebild: vorausschauen.** „Als Nächstes“, „Liegt lange“, Halt am Kontingent, die Frage an den Product Owner im Wortlaut und „Auswertung lohnt sich“. Festlegungen, die der Bau getroffen hat:
   - **Nichts läuft** heißt: kein Auftrag des Projekts steht unter „Gebraucht“, „Nachsehen“ oder „Läuft“. Eine Sitzung ohne Auftrag, die nur arbeitet, zählt nicht.
   - **Vorschlag:** Aufträge mit PR oder eigener Sitzung werden nicht vorgeschlagen. Ältester ist der mit der kleinsten Nummer. Ohne frische Daten (Sitzungen über 1 Minute, GitHub über 5 Minuten oder nicht lesbar) gibt es keinen Vorschlag.
   - **Liegt lange** zählt ab der letzten Aktivität und nicht, was läuft oder auf den Product Owner wartet. Die Zeile öffnet nichts, sie hat nur den Link zum Issue.
   - **Kontingent:** Quelle ist das Nutzungsprotokoll dieses Rechners. Ein Halt erscheint nur, solange sein Ende in der Zukunft liegt, mit dem Stand der Aufzeichnung. Eine spätere Freigabe oder ein neuer Lauf des Partners hebt ihn auf. Cloud-Sitzungen sind darin nicht enthalten.
   - **Feste Zeilen:** `Zu prüfen:` im Abnahme-Kommentar, `Vorschlag:` im Vorfall-Issue, `Frage an dich:` in der Übergabe, jeweils am Zeilenanfang. Bei Kommentaren zählt nur der jüngste eines Kontos mit Schreibrecht, damit keine erledigte Frage stehen bleibt. Gezeigt werden höchstens 240 Zeichen.
   - **Auswertung lohnt sich:** Gezählt wird im Hintergrund höchstens stündlich, so lange kann die Zeile nach einer Auswertung noch stehen.
8. **Auswertung:** `fabrik auswertung` mit Kennzahlen, Unsicherheit und auffälligen Aufträgen, der Skill dazu, die Einträge im Daten-Repo und die Prüfung gegen die Wortliste.

Die Scheiben 5 bis 7 ändern Skripte oder Skills in den Projekten und wirken dort erst nach dem nächsten `fabrik init`.

### Vor dem Bau zu prüfen

Ein kurzer Versuch mit eigenen Testsitzungen, bevor das Auftragsblatt bestätigt wird. Für Scheibe 5:

| Frage | Ergebnis |
| --- | --- |
| Öffnet `claude://resume` die Sitzung auch über den Klick auf der Seite? | Der Klick kommt beim Server an, und der ruft denselben Befehl auf, mit dem der Link schon über macOS geprüft ist. Am Stück von der Seite bis in die App ist es **offen** |
| Klappen Kopieren und Öffnen mit demselben Klick? | Stellt sich nicht mehr: Kopiert und geöffnet wird vom Server |
| Steht der Satz in der neuen Sitzung schon im Eingabefeld? | **Offen.** Er liegt deshalb immer auch in der Zwischenablage |
| Was passiert beim Klick auf eine laufende Sitzung aus dem Terminal? | **Offen.** Laut [Doku](https://code.claude.com/docs/en/sessions) schreiben zwei Prozesse sonst in denselben Verlauf, deshalb wird sie nicht geöffnet |
| Woran erkennt ein Kit-Skript sicher, dass es im Leitstand läuft? | Gar nicht von selbst. Der Skill `auftrag` meldet ihn ausdrücklich |

Vor Scheibe 4 geprüft, mit eigenen Testsitzungen und einer Attrappe statt des Modells:

- Kopflose Läufe erscheinen in `claude agents --json`, solange sie laufen. Von anderen Sitzungen sind sie nicht zu unterscheiden.
- Nach geschlossenem Terminalfenster verschwindet die Sitzung aus der Liste. Eine Planfreigabe steht als wartend mit `permission prompt`, eine Rückfrage mit `input needed`.
- Ein abgekoppelt gestarteter Server läuft weiter, wenn die Sitzung endet, aus der er gestartet wurde. `fabrik lagebild` öffnet die Seite im Standardbrowser. Im Browser-Bereich der Claude-App lässt sie sich über ihre Adresse öffnen.
- Liegt die Seite im Hintergrund, darf der Browser ihren Takt auf bis zu eine Minute drosseln. Der Server frischt deshalb nach der letzten Anfrage noch 90 Sekunden lang weiter auf.

Offen sind geplante Aufgaben und das Verhalten bei beendeter App.

Später: freiwillige Bewertung einer Lieferung, Benachrichtigung bei neuen Einträgen, die nur bei GitHub stehen, Adapter für andere Agenten.

## Grenzen

- In Cloud-Sitzungen lässt GitHub laut Anthropic nur die REST-Schnittstelle zu. Der Kommentar läuft deshalb über `gh api`. Auch Bau, Prüfung und Skills nutzen nur `gh api`.
- Endet eine Cloud-Sitzung, ohne ihren Puffer als Kommentar abzulegen, gehen dessen Ereignisse verloren. Bei öffentlichen Projekt-Repos zählen aus der Cloud nur die Daten bei GitHub.
- Die Kommentare mit dem Puffer stehen am Issue, bis `sammeln` sie überträgt. Sie enthalten nur Zählwerte und Kennungen, sind für alle mit Lesezugriff auf das private Projekt-Repo aber sichtbar.
- `daten: aus` stoppt neue Ereignisse. Was vorher im Puffer eines eingetragenen Projekts lag, kann ein anderes Projekt auf demselben Rechner noch mitsenden.
- Eine Änderung an den Sammelskripten erreicht ein Projekt erst mit dem nächsten `fabrik init`.
- Bei wenigen Fällen ist Vorher/Nachher ein Hinweis, kein Beweis, und wird auch so benannt.
- Cloud-Sitzungen sieht das Lagebild nur über den Stand bei GitHub.
- Eine Frage im Fließtext sieht aus wie eine ruhende Sitzung und steht deshalb unter „Nachsehen“, nicht unter „Gebraucht“.
- Wie lange eine Sitzung schon wartet, ist nicht genau bekannt. Gerade beendete Züge und wieder aufgenommene alte Sitzungen können kurz falsch unter „Nachsehen“ stehen.
- Die Links in die Claude-App sind nicht dokumentiert und nur auf dem Mac ausprobiert. Sie können sich mit einem Update ändern. Deshalb steht der Name der Sitzung immer dabei.
- Ein neuer `Vorfall` meldet sich nicht von selbst, er erscheint nur im geöffneten Lagebild.
- Nach einem Neustart des Rechners muss das Lagebild einmal neu geöffnet werden.

## Entscheidungen

Entschieden am 29. November 2026:

1. **Sammelstelle:** ein eigenes privates Daten-Repo je Nutzer.
2. **Für wen:** eine Funktion für alle Nutzer des Kits, jeder sammelt nur für sich.
3. **Kein Hosting:** Das Lagebild bleibt lokal.
4. **Cloud-Sitzungen:** Puffer als Issue-Kommentar mit festem Präfix, abgeholt von `sammeln`. Bei öffentlichen Projekt-Repos kein Kommentar, nur die Daten bei GitHub zählen.

Entschieden vom 28. bis 30. Dezember 2026, Begründungen in den Tickets unter der [Karte](https://github.com/vtl7/factory-kit/issues/43):

5. **Zwei Werkzeuge statt eines Dashboards:** Lagebild für den Product Owner, Auswertung für die KI. Zwei Befehle, kein Schalter.
6. **Lagebild live,** solange es offen ist, über einen kleinen Server, der sich selbst beendet.
7. **Anzeigen und hinführen, nicht handeln:** Geantwortet und freigegeben wird nur in der echten Sitzung.
8. **GitHub kennt den Auftrag, der Rechner die Sitzung.** Kein zusätzlicher Hook.
9. **Fünf Kennzahlen je Aufstellung,** mit Unsicherheit und ohne Rangliste. Keine Zählwerte aus Sitzungsverläufen.
10. **Keine Modellprobe:** Ein fester Satz eigener Aufgaben für jede Aufstellung wäre verlässlicher, wird aber nicht gebaut.
11. **Auswertung im Ordner des Kits:** Für Projekte liefert sie nur einen Satz für den Leitstand, Issues legt sie nur im Kit an.
12. **Jede Auswertung hinterlässt einen Eintrag,** auch ohne Vorschlag.

## Quellen

Alle öffentlich. Übernommen sind nur Ideen, kein Code.

- **V1:** Armin Ronacher, Vortrag über die Auswertung eines Jahres eigener Agenten-Sitzungen: Korrekturen, Abbrüche, Laufdauer, Werkzeug-Mix. Kernaussage: Jedes Modell ändert das Verhalten, und das sieht nur, wer misst. <https://www.youtube.com/watch?v=JNexz3Tbiu8>
- **V2:** Dex Horthy, Vortrag über Software-Fabriken, die mit der Zeit dazulernen: alles bewerten, aus vergangenen Sitzungen lernen. <https://www.youtube.com/watch?v=-NFMsM2y0Vk>
- **Signale und Auswertung:** Produktseiten von Factory zu Signals und Analytics. Die Zahlen dort sind Werbeaussagen. <https://factory.com/news/factory-signals>, <https://factory.com/product/analytics>
- **Ergebnisse statt Ausstoß:** <https://slopmanifesto.com/>
- **Vergleiche mit wenigen Fällen:** Modelle vergleicht man an denselben Aufgaben, und übliche Fehlerbalken sind bei kleinen Fallzahlen zu eng. <https://arxiv.org/html/2411.00640v1>, <https://arxiv.org/abs/2503.01747>
- **Tempo und Schaden:** Kennzahlen von DORA. Runden, Eingriffe und Verbrauch sind daraus nicht belegt, sondern für die Fabrik abgeleitet. <https://dora.dev/guides/dora-metrics-four-keys/>
