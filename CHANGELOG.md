# Versionshistorie

Alle nennenswerten Änderungen am Fabrik-Kit. Das Format folgt [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), die Nummern folgen [Semantic Versioning](https://semver.org/lang/de/).

Welche Version ein Projekt nutzt, steht nach `fabrik init` in `.claude/fabrik/VERSION` und im Kopf von `.fabrik/fabrik.yml`. `fabrik version` zeigt beide Stände.

Solange die Hauptnummer 0 ist, kann jede Nebenversion (0.x) Inkompatibles mitbringen. Was ein Projekt dann anpassen muss, steht im Abschnitt „Geändert“.

## Unveröffentlicht

## 0.8.0 – 2026-12-30

### Hinzugefügt

- Lagebild, Scheibe 4: `fabrik lagebild` zeigt auf einer lokalen Seite über alle Projekte, wo der Product Owner gebraucht wird und was läuft. `fabrik init` trägt dafür jedes Projekt in eine lokale Liste ein. Das Lagebild zeigt nur an und wird nicht in Projekte kopiert.
- Lagebild, Scheibe 5: Ein Klick führt in die Sitzung, die wartet oder baut, oder in den Leitstand, mit einem passenden Satz in der Zwischenablage. Neue Gruppe „Nachsehen“ für Aufträge, die vielleicht hängen. „Läuft“ nennt Agent und Modell. Die Arbeitsskripte merken sich dafür lokal unter `~/.fabrik/sitzungen/`, welche Sitzung an welchem Auftrag arbeitet, der Skill `auftrag` meldet den Leitstand mit `sessions.py leitstand`. In Projekten wirkt das erst nach dem nächsten `fabrik init`.
- Lagebild, Scheibe 7: Neue Gruppen „Als Nächstes“ (je ruhendem Projekt ein Vorschlag, der Klick führt zum Leitstand) und „Liegt lange“. Ein Hinweis nennt, welcher Dienst wegen des Kontingents bis wann pausiert. „Auswertung lohnt sich“ erscheint mit Daten-Repo nach 10 abgeschlossenen Aufträgen. Neue Einstellungen `stapel_liegt_tage`, `konzept_liegt_tage`, `idee_liegt_tage`, `auswertung_s` und `auswertung_auftraege`.
- Lagebild: „Gebraucht“ zeigt Frage, Vorschlag oder zu prüfendes Kriterium im Wortlaut. Dafür schreiben die Skills `abnahme`, `bauen` und `pruefen` die festen Zeilen `Zu prüfen:`, `Vorschlag:` und `Frage an dich:`. Gelesen werden sie nur von Konten mit Schreibrecht. In Projekten wirkt das erst nach dem nächsten `fabrik init`.
- Auswertung des privaten Daten-Repos mit Auftragskennzahlen, Vergleichen, Einträgen, Issue-Nachtrag und Wortprüfung.
- Die Datensammlung erfasst auch, was Claude selbst baut und prüft: `lauf_start` und `lauf_ende` mit Modell, neue Befehle `build.py claude`, `build.py claude-fertig` und `review.py pruefer`. Das Modell liefert Claude Code ab 2.1.345 an den Stufen-Hook, der es unter `~/.fabrik/sitzungen/` merkt. Sonst bleibt das Feld weg.
- Das Auftragsblatt nennt die Größe in einer festen Zeile `Größe: S|M|L`. Ältere Blätter bleiben lesbar.

### Geändert

- Die Skills `auftrag`, `bauen` und `abnahme` entfernen Labels mit `.claude/fabrik/labels.py remove` statt mit `gh api -X DELETE`. Ein Schutz, der alle Löschaufrufe sperrt, hält sie damit nicht mehr an. Das Skript entfernt nur die Spalten-Labels, `nachts` und `Wartet auf dich`, nie Risikostufe, `Vorfall` oder `Prüfung: Claude allein`.

## 0.7.1 – 2026-12-26

### Behoben

- Bei einem Merge ohne PR-Nummer prüft der Stufen-Hook nicht mehr einen fremden PR, dessen Branch nur gleich heißt. Nach `gh pr checkout` zählt der ausgecheckte PR. Gehört der Branch zu einem anderen Repo, etwa einem Fork, sperrt der Hook und verlangt die Nummer.
- Die Skripte lesen Listen auch mit einem `gh` vor 2.48, wie es Ubuntu mitliefert.
- Liegt das Repo auf einem eigenen GitHub-Server, fragen die Skripte diesen, auch wenn `gh` zusätzlich bei github.com angemeldet ist.

## 0.7.0 – 2026-12-26

### Hinzugefügt

- Datensammlung, Scheibe 3, Schritt 1: `fabrik daten sammeln` legt für jedes eingetragene Projekt einen Abzug aus GitHub im Daten-Repo ab: Issues, PRs, Prüfurteile, Reverts und Eingriffe, ohne Titel, Texte und Kontonamen. Projekte mit `daten: aus` werden übersprungen.
- Der Skill `auftrag` hält jede technische Rettung durch den Product Owner als Kommentar `Eingriff:` am Issue fest.
- Datensammlung, Scheibe 3, Schritt 2: In einer Cloud-Sitzung hängt das Kit die gepufferten Ereignisse nach jedem Bau- und Prüfschritt als Kommentar ans Issue, ohne Issue an den PR. Das gilt nur in privaten Repos und nur mit `cloud_kommentare: an` in `.fabrik/fabrik.yml`. Ab Werk ist es aus, der Puffer der Cloud-Sitzung wird dann verworfen.
- Datensammlung, Scheibe 3, Schritt 3: `fabrik daten sammeln` überträgt diese Kommentare ins Daten-Repo und löscht sie nach erfolgreichem Push.
- `.claude/fabrik/ci.py wait --pr N` wartet auf die CI eines PR und meldet grün, rot, fehlend oder Zeitablauf über den Exitcode. Es ersetzt `gh pr checks --watch`.

### Geändert

- Der Bau öffnet den PR überall gleich als normalen PR statt als Entwurf, denn ein Entwurf lässt sich über REST nicht auf bereit setzen. Den Merge sperrt weiter der Stufen-Hook bis zum `APPROVE`. Projekte, deren CI Entwürfe auslässt, prüfen dadurch jede Scheibe.
- Bau, Prüfung, Risikostufe, Stufen-Hook und Merge-Prüfung lesen Issues und PRs jetzt über REST (`gh api`) statt über `gh issue` und `gh pr`. In Cloud-Sitzungen ist GraphQL gesperrt, das diese Befehle brauchen. Auch Kommentare, Labels, Issues und PRs schreiben die Skripte jetzt über REST. Die Skills nennen nur noch Befehle über `gh api` (#34).
- Nennt ein Merge keine PR-Nummer, muss es zum Branch genau einen offenen PR im selben Repo geben. Sonst sperrt der Stufen-Hook und verlangt die Nummer. Das betrifft auch PRs aus Forks.
- Der Stufen-Hook beurteilt `gh api -X PUT 'repos/{owner}/{repo}/pulls/<PR>/merge'` wie `gh pr merge`. Bisher sperrte er den Aufruf mit Platzhaltern immer. Lässt sich die Adresse nicht lesen, etwa wegen einer Shell-Variablen, sperrt er.
- Der Stufen-Hook sperrt Auto-Merge über die Cloud-Route `…/pulls/<PR>/ccr/auto_merge` immer.

### Behoben

- Lange Listen werden vollständig gelesen: Dateien, Kommentare, Prüfläufe und Commits eines PR. Fehlt ein Teil, bricht das Skript ab, statt mit dem Rest weiterzurechnen.
- Gibt es zum selben Commit mehrere Läufe des Gates, zählt der neueste.
- Der Stufen-Hook erkennt das Ziel-Repo beim Merge in jeder Schreibweise: `--repo=…`, `-R…`, vor `merge`, nach einem Zeilenumbruch mit `\` und über `GH_REPO`. Bisher prüfte er dann den PR mit derselben Nummer im aktuellen Repo oder übersah den Merge.

## 0.6.1 – 2026-12-26

### Hinzugefügt

- Selbsttest der Datensammlung (`.claude/fabrik/selbsttest.py`). Das Gate startet ihn, sobald sich etwas unter `.claude/fabrik/` ändert, und wird bei einem Fehler rot. Er prüft ohne echten Versand: `daten: aus`, kein Freitext, kein Versand an öffentliche oder nicht prüfbare Ziele, der Puffer bleibt bei fehlgeschlagenem Push. In der CI kommt das Gate aus dem Basiszweig. Beim Update auf diese Version läuft der Selbsttest dort deshalb noch nicht. Von Hand: `python3 .claude/fabrik/selbsttest.py`.

### Behoben

- Eine sehr große Ganzzahl in einem gepufferten Ereignis blockiert den Versand und `usage.py uebernehmen` nicht mehr. Zahlen über 2^53 − 1 lehnt der Formatprüfer ab, der Eintrag landet in `abgelehnt.jsonl`.

## 0.6.0 – 2026-12-26

### Hinzugefügt

- Datensammlung, Scheibe 1: Zu jedem Eintrag im Nutzungsprotokoll entsteht ein geprüftes Ereignis ohne Freitext unter `~/.fabrik/puffer/`, getrennt je Projekt. Bau- und Prüfläufe tragen ihre Dauer, Bauläufe auch die Scheibe. `daten: aus` in `.fabrik/fabrik.yml` schaltet ihn ab.
- `usage.py uebernehmen` überträgt ältere Einträge des aktuellen Projekts aus `usage.jsonl` in den Puffer.
- Datensammlung, Scheibe 2: `fabrik daten einrichten` legt ein eigenes privates Daten-Repo an oder prüft es, `fabrik daten senden` überträgt den Puffer, `fabrik daten status` zeigt den Stand. `fabrik init` trägt das Projekt ein. Ist ein Daten-Repo eingerichtet, senden Bau und Prüfung am Ende von selbst. Ohne Einrichtung wird nichts gesendet.

## 0.5.5 – 2026-12-25

### Hinzugefügt

- Konzept für die projektübergreifende Datensammlung mit Dashboard (`docs/datensammlung.md`). Noch nicht gebaut.

### Geändert

- Die erste Woche gilt als bestanden, der Funktionsstopp ist aufgehoben.
- Arbeitsregeln (`AGENTS.md`): Quellenangaben dürfen die Urheber öffentlicher Vorträge und Texte nennen.

### Behoben

- Wird ein Codex-Prüflauf mit Strg+C abgebrochen, zählt sein bis dahin gemeldeter Verbrauch zum Budget des Auftrags.

## 0.5.4 – 2026-12-25

### Geändert

- Skill `abnahme`: Ein Vorfall wird erst eingeordnet und diagnostiziert, dann gemeldet. Ein fehlgeschlagenes Verify wird genau einmal wiederholt, Ship nie. Bei abgebrochenem Ship, endgültig rotem Verify oder falschen Daten bleibt das Auftrags-Issue offen. Das Vorfall-Issue nennt genau einen vorgeschlagenen nächsten Schritt. In Issues und Kommentare kommen keine Rohausgaben.

### Behoben

- Kennt der Anbieter ein Modell aus `partner.yml` nicht mehr, melden Bau und Prüfung das klar. Bei Codex nennen sie die verfügbaren Modelle.

## 0.5.3 – 2026-12-24

### Behoben

- `review.py reset` wartet, bis eine laufende Prüfung fertig ist. Deren Runde und Punkte zählen damit nicht mehr zum neuen Budget.
- `review.py frei` erkennt einen geänderten Auftrag. Es prüft dann alles statt nur der neuen Commits, auch ohne neuen Commit. Die Grenze von drei Runden je Name bleibt.

## 0.5.2 – 2026-12-24

### Behoben

- Ohne Issue erhält der Prüfer den ganzen PR-Text statt der ersten 3.000 Zeichen, denn dieser Text ist dann die Prüfgrundlage.
- Der Stufen-Hook liest das Auftragsblatt immer aus dem Repo des PR, auch wenn der PR als Adresse eines anderen Repos angegeben ist.
- Die Obergrenze je Prüfung misst das 5-Stunden-Fenster anhand seiner Dauer, so wie der Startwert.
- Ein Zeilentrenner wie U+2028 im Auftragsnamen oder in der Antwort des Prüfers zerlegt den Datensatz nicht mehr. Der Verbrauch zählt damit zum Budget.
- Der Prüfer erhält die bekannten Grenzen vollständig. Seit 0.5.0 war die Liste länger als der dafür vorgesehene Platz.

## 0.5.1 – 2026-12-23

### Behoben

- Ein `APPROVE` gilt nicht mehr für den Merge, wenn sich danach das Auftragsblatt, das verknüpfte Issue oder, ohne Issue, der PR-Text ändert. Der Stufen-Hook sperrt, und `review.py` lässt für denselben Commit eine neue Prüfung zu.
- Ein Prüflauf mit Unteragent wird auch dann verworfen, wenn nur dessen Sitzungsdatei vorliegt und die der Hauptsitzung fehlt.
- Sucht der Prüfer nur nach dem Namen des Werkzeugs für Unteragenten, wird sein Lauf nicht mehr verworfen.
- Wurde mit `--issue` geprüft, sperrt der Stufen-Hook den Merge, bis der PR-Text genau dieses Issue nennt (`Refs #N`). Eine neue Prüfung ist dafür nicht nötig. Das gilt auch für offene PRs mit einem Urteil aus 0.5.0.

## 0.5.0 – 2026-12-23

### Prüfläufe begrenzt

- Prüfläufe mit Codex starten ohne Skills, Unteragenten, Apps und Plugins. Startet doch ein Unteragent oder fehlt die Sitzungsdatei, wird das Urteil verworfen.
- Obergrenzen je Prüfung (600.000 Token und 8 Punkte des 5-Stunden-Fensters, Stufe tief 1.000.000 und 18) und je Auftrag (40 Punkte), änderbar unter `grenzen` in der Partnerdatei. Sie brechen einen laufenden Lauf ab; ein bereits fertiger zählt mit Warnung.
- `review.py design` braucht ohne `--issue` die Angabe `--auftrag`.
- Partnerprüfungen eines Rechners laufen nacheinander.
- Jeder Lauf steht mit Token, Punkten und Sitzungszahl im Nutzungsprotokoll.
- `review.py frei` prüft ohne PR, mit drei Runden je Name; Folgerunden sehen nur die neuen Commits.

### Hinzugefügt

- Tests gegen Zugangsdaten in eingecheckten Dateien und Commit-Texten sowie gegen andere als noreply-Adressen in Autor, Committer und Trailern. Die CI holt dafür die volle Historie.
- PR-Vorlage mit Prüfliste zur Diskretion.

### Geändert

- Diskretion geht in den Arbeitsregeln (`AGENTS.md`) allem anderen vor, auch dem Funktionsstopp.
- Vorgänger sind eingestellt. Entwickelt wird nur noch in diesem öffentlichen Repo.
- `known_limits.md` ohne Verweise auf Issues eines nicht öffentlichen Repos.
- Klarstellung im `AGENTS.md`-Block, in `pruefen` und im Konzept: `CHANGES` oder `ESCALATE` führt nie zum Merge. Merge und Ship nur aus Sitzungen, die im Projekt-Repo gestartet sind, weil der Stufen-Hook nur dort wirkt.
- `known_limits.md` nennt drei Grenzen beim Eintragen eines Urteils.

### Behoben

- `review.py` trägt kein Urteil mehr ein, wenn sich das Auftragsblatt oder, ohne Auftragsblatt, der PR-Text während der Prüfung geändert hat.
- Ohne Auftragsblatt führt ein geänderter PR-Text in der Folgerunde zur Gesamtprüfung.
- Passen die Funde der Vorrunde nicht vollständig in den Prompt, folgt eine Gesamtprüfung statt einer gekürzten Fundliste.

### Sicherheit

- Prüfurteile, zurückgesetzte Runden und Eskalationen zählen nur noch von Konten mit Schreibrecht im Repo. Bisher galt jeder Kommentar mit passendem Marker, in einem öffentlichen Repo also auch der eines fremden Kontos. Betroffen sind alle Versionen bis 0.4.0. Wer das Kit in einem öffentlichen Repo nutzt, sollte `fabrik init` neu ausführen.

## 0.4.0 – 2026-11-27

Erste öffentliche Fassung.

### Hinzugefügt

- MIT-Lizenz (`LICENSE`).
- Versionshistorie (`CHANGELOG.md`) und Ablauf für Veröffentlichungen (`RELEASING.md`).
- `fabrik version` und `fabrik --version`: zeigen die Version des Kits und, im Projektordner, die dort eingebundene Version.
- Test, dass `kit/VERSION` eine gültige Versionsnummer ist und in der Versionshistorie steht.
- Test gegen persönliche Daten im ganzen Repo, mit optionaler lokaler Wortliste (`.fabrik-private-words`, nicht im Repo).

### Geändert

- Doku von persönlichen Daten, privaten Repos und Auswertungen eigener Projekte bereinigt. Projektbezogene Arbeitsnotizen unter `docs/` entfernt.
- Arbeitsregeln (`AGENTS.md`) um Lizenz- und Versionsregeln ergänzt.

## 0.3.0 – 2026-11-23

### Hinzugefügt

- Partner baut jede Scheibe, Claude steuert und prüft den Diff.
- Modellstufen `standard` und `tief` mit automatischer Wahl für Design, T2/T3-Prüfungen und Bau-Eskalation.
- Partnerbremse ab 90 % im 5-Stunden-Fenster, Claude-Kontingentregeln, `build.py budget`.
- Nutzungsprotokoll `~/.fabrik/usage.jsonl` mit `usage.py snapshot`.
- Commit-Trailer `Gebaut-von` und projektweite `commit_trailers`.
- Bekannte Grenzen (`known_limits.md`) im Prüfprompt.
- Prüfung von PRs ohne Auftragsblatt und Schlussscheibe.

### Geändert

- Schlanke Prüfaufträge: Folgerunden prüfen bei passender Historie nur die Änderungen seit der Vorrunde.
- Prüfung gehärtet: Grenzen nur aus der Merge-Base, Teildiff nur bei gleichem Umfang, `APPROVE` nur aus der Schlusszeile.

## 0.2.0 – 2026-11-21

### Hinzugefügt

- `bauen` öffnet vor der ersten Prüfung einen Entwurfs-PR.
- `review.py`: Angabe der Scheibe, ein Satz je Kriterium, PR-Kommentare im Prompt.

### Geändert

- CI-Gate läuft ohne Token, das Risiko-Label setzt ein eigener Job.
- Skills warten lange Gate- und Prüfläufe in derselben Runde ab.

### Behoben

- Kit-Skripte sind vom Formatierer und Linter des Projekts ausgenommen.

## 0.1.0 – 2026-11-18

### Hinzugefügt

- Kit-Kern: Skills `auftrag`, `bauen`, `pruefen`, `abnahme`.
- Gate, Risiko-Skript mit Stufen T0 bis T3, Stufen-Hook, Prüfung über Kreuz mit Rundenzähler.
- CI-Workflow mit Gate und Merge-Prüfung.
- `fabrik init` und `fabrik setup`.
