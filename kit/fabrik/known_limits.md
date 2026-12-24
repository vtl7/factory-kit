# Bekannte Grenzen des Fabrik-Kits

Diese Grenzen sind dokumentiert und bewusst angenommen. `review.py` übernimmt sie ausschließlich aus der regulären Datei in der Merge-Base.

- Skills sind Anweisungen, keine Zustandsmaschine. Harte Regeln liegen deshalb in Skripten.
- Der Hook sieht nur Befehle, und nur in Claude-Code-Sitzungen, die im Projekt-Repo gestartet sind. Bei einem Merge über ein Skript oder aus einer anderen Sitzung meldet die CI hinterher nur ein fehlendes oder ablehnendes Schlussurteil, nicht die fehlende Bestätigung bei T2 und T3.
- Projektbefehle laufen ohne GitHub-Token und ohne gespeicherte Checkout-Zugangsdaten. Der Aufräumschritt von `actions/checkout` erhält auf demselben Runner ein Gate-Token mit `contents: read`, und Schreibrechte erhalten nur Jobs, die keinen PR-Code ausführen. Das Gate-Skript kommt aus dem Basiszweig, bei der ersten Einbindung aus dem PR.
- Ein eigener Job setzt das Risiko-Label an PR und referenzierten Issues mit dem Skript aus dem Basiszweig. Fehlt es dort, entfällt das Label. Schreibrechte auf Inhalte braucht nur die Merge-Prüfung auf dem Hauptzweig für Revert-PRs.
- Die Workflow-Datei selbst nimmt GitHub aus dem PR. Wer sie ändert, ist T2 und braucht eine Bestätigung. Eine echte Sperre gibt es erst mit Branch-Schutz.
- Die Ship-Stufe ist die Stufe des PR, aus dem der ausgelieferte Commit stammt.
- Prüft Claude allein, fehlen die blinden Flecken eines zweiten Herstellers.
- Der Partner erhält keine Zugangsdaten aus Umgebungsvariablen. Erkannt werden sie am Namen der Variable, vor dem @ einer Adresse oder als Parameter wie `password=`. Andere Werte unter unauffälligen Namen gehen durch. Eine Positivliste würde Projekte brechen, deren Bau eigene Variablen braucht. Dateien mit Anmeldedaten im Home-Verzeichnis, etwa von `gh` oder `git`, kann er weiterhin lesen, soweit seine Sandbox es zulässt. Gate, Prüfbefehl und die Kit-Skripte selbst laufen nach dem Bau mit der vollen Umgebung der Sitzung, auch wenn der Partner Code geschrieben hat, den sie ausführen.
- Kindprozesse des Partners können nach Bauende noch Dateien ändern. Claude prüft den Diff vor dem Commit. Danach läuft das Gate.
- In Containern kann ein Zombie-Wrapper ohne Exitdatei `build.py wait` dauerhaft auf Exitcode 9 halten. Auch `build.py clear` bricht dann mit Exitcode 2 ab. Zeigt die Sichtprüfung der Prozessgruppe nur noch Zombies, entferne im betroffenen Worktree nach Prüfung des Diffs gezielt die Zustandsdatei `$(git rev-parse --absolute-git-dir)/fabrik/build.json`.
- Beim Squash gelangen die `Gebaut-von`-Trailer der einzelnen Commits nicht auf den Hauptzweig. Die Bauherkunft wird am PR geprüft.
- Das Urteil ist an den Head-Commit gebunden. Wer danach den Zielzweig des PR wechselt, greift bewusst in den geprüften Stand ein.
- Zwischen der letzten Prüfung der Grundlage und dem Anlegen des Kommentars liegt ein Aufruf von `gh`. Eine Änderung in diesem Augenblick wird nicht erkannt.
- Ändert sich nach einem `APPROVE` das Auftragsblatt, der PR-Text oder das verknüpfte Issue, sperrt nur der Stufen-Hook den Merge. Die Merge-Prüfung in der CI erkennt das nicht, und Ship prüft es nicht mehr. Urteile aus Kit-Versionen ohne Prüfwert gelten weiter allein für ihren Commit.
- Wird mit `--issue` geprüft und die Issue-Referenz im PR-Text während des Laufs entfernt oder geändert, trägt das Skript das `APPROVE` trotzdem ein. Der Stufen-Hook sperrt den Merge, bis der PR-Text genau dieses Issue nennt. Eine neue Prüfung ist dafür nicht nötig.
- Fehlt nach einem eingetragenen Urteil der Eintrag am Issue, werden die Statuslabels trotzdem gesetzt. Das Skript nennt den Befehl zum Nachtragen.
- Das ausführende Konto braucht Schreibrecht. Darf es nur kommentieren und Labels setzen, zählt sein Urteil nicht, die Statuslabels werden aber gesetzt.
- Prüfurteile, zurückgesetzte Runden und Eskalationen zählen nur von Konten mit Schreibrecht im Repo, nie von `github-actions`. Arbeiten Bau, Prüfung und Product Owner mit demselben Konto, trennt das die Rollen nicht: Es schützt vor Fremden, nicht vor einem Agenten, der ein Urteil absichtlich fälscht. Dafür bräuchte es ein eigenes Konto oder eine GitHub App.
- Läufe ohne Sitzungsdatei, etwa mit `--ephemeral`, und Verbrauch auf anderen Geräten werden erst nach dem nächsten Partnerlauf sichtbar. Ein Quellstand über 30 Minuten wird als veraltet protokolliert. Die Bremse wertet weiterhin den gelesenen Stand aus.
- Codex meldet den Verbrauch erst nach jeder Modellanfrage. Eine Obergrenze je Prüfung kann um eine Anfrage überschritten werden; ein dann schon fertiger Lauf zählt. Punkte zählen auch andere Läufe desselben Kontos im selben Zeitraum mit. Ohne Wert vor dem Lauf sind sie eine Untergrenze; meldet Codex kein Kontingent, gilt nur die Token-Grenze.
- Ein Unteragent wird am Werkzeugaufruf oder an seiner Sitzungsdatei erkannt. Startet ihn Programmcode und fehlt seine Sitzungsdatei, bleibt er unbemerkt.
- Die Punkte werden nur aus der Hauptsitzung gelesen. Startet trotz Sperre ein Unteragent, wird der Lauf verworfen; seine Token zählen mit, sein späterer Punkteverbrauch kann im Auftragsbudget fehlen.
- Sperre, Rundenstand und Punktebudget liegen beim Nutzungsprotokoll. Wer `FABRIK_USAGE_LOG` umlegt oder den Ordner nicht beschreibbar macht, hebelt sie aus. Das gilt auch bei vollem Datenträger: Der Lauf zählt dann nicht zum Budget.
- Budgets, die nur an einem Namen hängen (`--auftrag`), lassen sich nicht zurücksetzen; ein neuer Name beginnt bei null.
- Ruft ein eigenes Skript als Partnerbefehl Codex auf und heißt der Partner anders, wird der Lauf nicht begrenzt.
- Die Regel „nur über `review.py`“ ist Text. Ein direkter Aufruf von `codex exec` wird nicht technisch verhindert und nicht protokolliert.
- Die Kontingentquelle `usage.py codex-kontingent` nimmt das jüngste Ereignis mit Kontingentangabe. Enthielte ein jüngeres Ereignis nur ein Wochenfenster, verdrängte es einen älteren 5-Stunden-Wert, und die 90-%-Bremse bliebe aus. Codex liefert heute immer beide Fenster. Bekannt und noch offen.
- Die Suche bricht ab, sobald eine Sitzungsdatei älter ist als der beste Messwert. Eine wiederhergestellte Sitzungsdatei mit älterer mtime, aber jüngerem Messwert, wird dann übersehen. Bekannt und noch offen.
- Der eigene YAML-Leser kennt nicht jeden Sonderfall: In `check # Beispiel: echo ok` gilt der Doppelpunkt nach dem Kommentar als Schlüsseltrenner. Ablösung durch TOML ist geplant.
- Ein unmaskiertes U+2028 im JSON-String zerlegt die Schlusszeile der Antwort. Das APPROVE wird als CHANGES gewertet. Ablösung durch ein festes JSON-Urteil ist geplant.
- Die Erkennung von Codeblock-Marken in `closing_line` folgt CommonMark nicht vollständig: Sie entfernt die Einrückung vorher, sodass eine um vier Leerzeichen eingerückte Abschlussmarke als Abschluss gilt, und sie wertet eine Öffnungsmarke mit Backticks im Zusatztext als Öffnung. Ein APPROVE zählt dadurch nur, wenn der Prüfer selbst so formatiert. Bekannt und noch offen. Ablösung durch ein festes JSON-Urteil ist geplant.
