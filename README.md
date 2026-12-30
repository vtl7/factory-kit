# Factory-Kit

Skills, Hooks und Skripte, die den Auftragsablauf der Software-Fabrik in Claude Code abbilden: Auftrag, Bauen in Scheiben, Prüfung über Kreuz, Abnahme, Risikostufen T0 bis T3.

Die Doku ist deutsch und spricht vom „Fabrik-Kit“. Der Befehl heißt `fabrik`, Projektdateien liegen unter `.fabrik/` und `.claude/fabrik/`.

- Konzept: [KONZEPT.md](KONZEPT.md)
- Arbeitsregeln: [AGENTS.md](AGENTS.md)
- Versionshistorie: [CHANGELOG.md](CHANGELOG.md)
- Lizenz: [MIT](LICENSE)

Voraussetzungen: `python3` ab 3.9, `git`, [`gh`](https://cli.github.com/) und Claude Code. Optional ein Partner wie Codex für die Prüfung über Kreuz.

## Einbinden

Kit einmal holen, am besten auf einem festen Versions-Tag:

```bash
git clone --branch v0.7.1 https://github.com/vtl7/factory-kit.git ~/factory-kit
```

Einmal je Rechner (prüft `gh`, legt den Partner an):

```bash
~/factory-kit/bin/fabrik setup --partner codex
```

Im Projektordner:

```bash
~/factory-kit/bin/fabrik init
```

`init` erkennt Prüf- und Testbefehl, Ship und Verify, legt `.fabrik/fabrik.yml` an (eine vorhandene bleibt), kopiert Skills nach `.claude/skills/` und Skripte nach `.claude/fabrik/`, trägt den Stufen-Hook in `.claude/settings.json` ein (vorhandene Einträge bleiben), ergänzt `AGENTS.md`, legt `.github/workflows/fabrik.yml` und die Labels an und erlaubt GitHub Actions, Revert-PRs zu öffnen. Danach die Änderungen über einen PR einreichen.

## Was im Projekt landet

| Datei | Aufgabe |
| --- | --- |
| `.claude/skills/{auftrag,bauen,pruefen,abnahme}/` | Ablauf vom Auftragsblatt bis zur Abnahme |
| `.claude/fabrik/build.py` | Partnerbau starten und abholen. `build.py budget` zeigt Kontingente und Bremsentscheidungen. |
| `.claude/fabrik/usage.py` | `snapshot` protokolliert lesbare Kontingente. `fabrik setup` zeigt den Crontab-Eintrag für alle 30 Minuten. |
| `.claude/fabrik/daten.py` | Sendet gepufferte Ereignisse in das eigene private Daten-Repo und sammelt Abzüge aus GitHub, falls eingerichtet |
| `.claude/fabrik/gate.py` | Prüfbefehl, geschützte Pfade, Rot-Grün-Probe, bei Änderungen am Kit dessen Selbsttest |
| `.claude/fabrik/selbsttest.py` | Prüft die Zusagen der Datensammlung mit einem lokalen Ersatz für GitHub, sendet nichts |
| `.claude/fabrik/risk.py` | Risikostufe T0 bis T3 nach Pfaden, Label an PR und Issue |
| `.claude/fabrik/ci.py` | Wartet auf die CI eines PR und meldet grün, rot, fehlend oder Zeitablauf über den Exitcode |
| `.claude/fabrik/labels.py` | Entfernt Spalten-Labels von Issues und PRs, andere Labels nicht |
| `.claude/fabrik/stage_hook.py` | PreToolUse-Hook: Merge, Push auf den Hauptzweig, Ship nach Stufe |
| `.claude/fabrik/sessions.py` | Merkt lokal, welches Claude-Modell in welcher Sitzung arbeitet |
| `.claude/fabrik/review.py` | Prüfung über Kreuz, festes Urteil, drei Runden je Auftrag |
| `.claude/fabrik/known_limits.md` | Bekannte Grenzen des Kits, gelten im Prüfprompt als „kein Fund“, wenn die Datei regulär in der Merge-Base vorliegt |
| `.claude/fabrik/merge_audit.py` | CI nach dem Merge: ohne Prüfurteil Vorfall und Revert-PR |
| `.github/workflows/fabrik.yml` | PR-Gate mit Leserechten, eigener Job für Labels an PR und Issues, Merge-Prüfung mit Schreibrechten für Vorfälle und Revert-PRs |
| `.fabrik/fabrik.yml` | Adapter des Projekts, mit `commit_trailers` für zusätzliche Trailer an Agenten-Commits |

## Partner

`~/.config/fabrik/partner.yml` enthält `bauen`, `pruefen` und `kontingent`. `modelle` und `aufwand` konfigurieren die Stufen `standard` und `tief`. Die Befehle können die Platzhalter `{modell}` und `{aufwand}` ohne Shell-Anführungszeichen einsetzen. Optional liefert `claude_kontingent` den Verbrauch von Claude für `budget` und `snapshot`.

Hat der Partner mitgebaut, prüft ein frischer Claude-Subagent. Ab 90 % im 5-Stunden-Fenster wartet der Auftrag auf den Reset. Nur mit Label `Dringend` darf Claude bei freiem eigenem Kontingent übernehmen. `fabrik init` legt das Label an. Das Nutzungsprotokoll liegt in `~/.fabrik/usage.jsonl`. `FABRIK_USAGE_LOG` überschreibt den Pfad.

Zu jedem Eintrag legt das Kit daneben unter `puffer/` ein Ereignis ohne Freitext ab, getrennt je Projekt. Es bleibt auf diesem Rechner, solange kein Daten-Repo eingerichtet ist. `daten: aus` in `.fabrik/fabrik.yml` schaltet das ab. `python3 .claude/fabrik/usage.py uebernehmen` überträgt ältere Einträge des Projekts. Format und Zweck: [`docs/datensammlung.md`](docs/datensammlung.md).

Wer die Ereignisse aller eigenen Projekte zusammenführen will, richtet einmal ein eigenes privates Daten-Repo ein:

```bash
~/factory-kit/bin/fabrik daten einrichten --repo <konto>/<name>
```

Danach trägt `fabrik init` jedes Projekt dort ein, und Bau und Prüfung senden am Ende von selbst. Ist das Repo nicht privat, geht nichts hinaus. `fabrik daten status` zeigt Ziel, Puffer und Projekte, `fabrik daten senden` sendet sofort.

`fabrik daten sammeln` ergänzt, was bei GitHub schon steht: Zeitpunkte, Größe, Stufe, Prüfurteile, Reverts und Eingriffe aller eingetragenen Projekte, ohne Titel und Texte. Dabei holt er auch die Zählwerte ab, die Cloud-Sitzungen mit `cloud_kommentare: an` als Kommentar am Issue hinterlassen, und löscht diese Kommentare danach. Der Befehl läuft nur auf Aufruf.

`fabrik auswertung` rechnet aus dem Daten-Repo fünf Kennzahlen je Aufstellung, mit Fallzahl und Unsicherheit, und nennt die auffälligen Aufträge. Gedacht ist die Ausgabe für die KI: In einer Sitzung im Ordner des Kits führt der Skill `auswertung` von dort zu höchstens drei Vorschlägen. Geändert wird nur nach deinem Ja. Jede Auswertung hinterlässt im Daten-Repo einen Eintrag ohne Freitext. Befehl und Skill bleiben im Kit und werden in kein Projekt kopiert.

## Lagebild

```bash
~/factory-kit/bin/fabrik lagebild
```

Zeigt über alle eingetragenen Projekte, wo du gebraucht wirst, was läuft und was als Nächstes dran ist. Der Befehl startet bei Bedarf einen kleinen Server auf `127.0.0.1` und öffnet die Seite, `--nicht-oeffnen` gibt nur die Adresse aus. War 30 Minuten lang keine Seite offen, beendet sich der Server. Die Seite zeigt nur an und führt hin: Sie ändert nichts an Projekten oder bei GitHub. Ein Daten-Repo braucht sie nicht.

Ein Klick auf eine Zeile öffnet die Sitzung, die wartet oder baut. Braucht ein Auftrag eine Entscheidung, ohne dass eine Sitzung wartet, öffnet sich der Leitstand des Projekts, und ein passender Satz liegt in der Zwischenablage. Abgeschickt wird immer von dir. Ist keine Sitzung auf diesem Rechner, führt der Klick zu PR oder Issue. Eine Sitzung, die im Terminal oder im Hintergrund läuft, wird nicht geöffnet, die Seite nennt ihren Namen. „Nachsehen“ sammelt, was vielleicht hängt. 
„Als Nächstes“ schlägt für jedes Projekt, in dem nichts läuft und nichts auf dich wartet, genau einen Auftrag, ein Konzept oder eine Idee vor. Der Klick führt zum Leitstand, der Satz („Starte Auftrag #33“) liegt in der Zwischenablage. „Liegt lange“ nennt je Projekt, wie viel schon länger liegt. Hält das Kontingent etwas auf, sagt ein Hinweis, welcher Dienst bis wann pausiert. Bei „Gebraucht“ steht die Frage, der Vorschlag oder das zu prüfende Kriterium im Wortlaut, wenn es als feste Zeile bei GitHub steht (`Frage an dich:`, `Vorschlag:`, `Zu prüfen:`). Diese Zeilen schreiben die Skills, in Projekten also erst nach dem nächsten `fabrik init`. Mit Daten-Repo erscheint außerdem „Auswertung lohnt sich“, der Klick öffnet eine neue Sitzung im Ordner des Kits.

Die Links in die Claude-App sind nicht dokumentiert und nur auf dem Mac ausprobiert. Wer im Projekt woran arbeitet, merken sich die Kit-Skripte erst nach dem nächsten `fabrik init`.

Welche Projekte erscheinen, steht in `~/.config/fabrik/projekte.json`. `fabrik init` trägt jedes Projekt ein, Einträge eines Daten-Repos werden einmal übernommen. Wer ein Projekt nicht mehr sehen will, löscht dort seinen Eintrag. Port, Takte und Schwellen lassen sich in `~/.config/fabrik/lagebild.yml` ändern (`port`, `sitzungen_s`, `github_s`, `sitzungen_alt_s`, `github_alt_s`, `github_verfall_s`, `offen_s`, `leerlauf_min`, `nachsehen_s`, `abfrage_s`, `zeitlimit_s`, `stapel_liegt_tage`, `konzept_liegt_tage`, `idee_liegt_tage`, `auswertung_s`, `auswertung_auftraege`).

## Versionen

Das Kit folgt [Semantic Versioning](https://semver.org/lang/de/). Die Nummer steht in `kit/VERSION`, die Änderungen je Version in [CHANGELOG.md](CHANGELOG.md). `fabrik init` schreibt die Kit-Version samt Commit nach `.claude/fabrik/VERSION` und in den Kopf von `.fabrik/fabrik.yml`. So ist in jedem Projekt nachvollziehbar, welcher Stand eingebunden ist:

```bash
~/factory-kit/bin/fabrik version
```

Im Projektordner zeigt der Befehl zusätzlich die eingebundene Version und meldet eine Abweichung. Wie eine neue Version entsteht, steht in [RELEASING.md](RELEASING.md).

## Tests

```bash
python3 -m unittest discover -s tests
```

Mit einer lokalen Datei `.fabrik-private-words` (ein Begriff je Zeile, von Git ignoriert) prüfen die Tests zusätzlich, dass keiner dieser Begriffe in einer eingecheckten Datei steht. Gedacht für eigene Namen und Projekte vor einer Veröffentlichung.

## Lizenz

MIT, siehe [LICENSE](LICENSE). Nutzung, Änderung und Weitergabe sind auch kommerziell erlaubt, solange der Lizenztext mitgegeben wird.
