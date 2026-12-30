---
name: bauen
description: Baut einen bestätigten Auftrag aus einem GitHub-Issue in vertikalen Scheiben mit Test zuerst, Gate nach jeder Scheibe, PR, Prüfung und Merge nach Stufe. Nutzen in einer Bau-Sitzung mit Issue-Nummer.
---

# Bauen in Scheiben

Skripte liegen unter `.claude/fabrik/`. Befehle des Projekts stehen in `.fabrik/fabrik.yml`.

## GitHub

- Sprich GitHub nur über `gh api` an. Die Kurzbefehle von `gh` für Issues, PRs, Repos und Labels brauchen GraphQL und scheitern in Cloud-Sitzungen. Schreibe längere Texte in eine Datei und übergib sie mit `-F body=@<Datei>`.
- Label setzen: `gh api 'repos/{owner}/{repo}/issues/N/labels' -f 'labels[]=In Arbeit'`. Label entfernen: `python3 .claude/fabrik/labels.py remove N 'In Arbeit'`. Nimm nur Labels, die es gibt, GitHub legt unbekannte sonst an.

## Lange Läufe

1. Gate, `review.py` und `ci.py wait` dauern mehrere Minuten. Ruf sie im Vordergrund mit einer Zeitgrenze von zehn Minuten auf und warte auf das Ergebnis.
2. Beende deine Runde nie mit „ich warte auf …“. Läuft etwas im Hintergrund, warte in derselben Runde darauf. Nachts stößt dich niemand wieder an.

## Start

3. Lies das Issue: `gh api 'repos/{owner}/{repo}/issues/N' --jq '.title, .body'` und alle Kommentare mit `gh api --paginate 'repos/{owner}/{repo}/issues/N/comments?per_page=100' --jq '.[] | .user.login, .body'`. Das Auftragsblatt ist der Auftrag.
- Rufe vor einem neuen Auftrag `python3 .claude/fabrik/build.py budget` auf. Prüfe Claudes Wochenverbrauch vor jedem neuen Auftrag und vor jedem Claude-Einsatz in diesem Skill, auch nachts. Starte nur unter 70 %. Ab 25 % darf der Verbrauch dem verstrichenen Wochenanteil höchstens 10 Prozentpunkte voraus sein. Bei Claude-Bremse schreibe die Übergabe und halte an. Bei Exitcode 14 schreibe die Übergabe mit Reset-Zeit, setze `Stapel` und halte an, außer das Issue trägt `Dringend`.
4. Gibt es einen Kommentar „Übergabe“, mach genau dort weiter. Nichts doppelt bauen.
5. Fehlt ein Teil des Blatts oder ein Beleg ist unerreichbar, halte an und melde das dem Leitstand. Nicht raten.
6. Setze Label `In Arbeit`. Arbeite auf einem eigenen Branch `fabrik/N-kurzname`, nie auf dem Hauptzweig.

## Jede Scheibe

7. Schneide nach prüfbarem Verhalten, Ziel 100 bis 200 geänderte Zeilen.
8. Starte den Partner mit `python3 .claude/fabrik/build.py start --issue N --slice K/N --task "<Zuschnitt>"`.
- Ist dieselbe Scheibe zweimal am Gate oder in der Prüfung gescheitert, ergänze beim nächsten Start `--eskalation`. Das Skript merkt sich den einmaligen Tiefbau am Issue.
9. Nach erfolgreichem Start rufe `python3 .claude/fabrik/build.py wait` im Vordergrund mit zehn Minuten Zeitgrenze auf. Wiederhole bei Exitcode 9 in derselben Runde.
10. Bei Exitcode 0 lies die Zusammenfassung, prüfe den Diff samt neuen Dateien und den Test. Nimm den geprüften Partnerstand in den Index und committe ihn mit dem ausgegebenen Befehl. Er hängt `Gebaut-von: <Partner>` und die Trailer aus `commit_trailers` in `.fabrik/fabrik.yml` als letzten Absatz an. Danach behebe kleine Mängel selbst und committe sie mit dem ausgegebenen Befehl für eigene Korrekturen, ohne `Gebaut-von`. Für größere Nachbesserungen starte aus dem sauberen Stand einen weiteren Partnerbau mit konkretem Auftrag und prüfe sein Ergebnis ebenso.
11. Bei Exitcode 3 prüfe zuerst alle verwertbaren Teiländerungen des Partners und committe sie mit dem ausgegebenen Partnerbefehl samt `Gebaut-von`. Danach prüfe Claudes Kontingent. Sobald es frei ist, nutze für den Subagenten `sonnet`. War der Bau mit `--eskalation` angefordert, rufe unmittelbar vor dem Subagentenstart `python3 .claude/fabrik/build.py eskalation --issue N --slice K/N` auf und nutze das dort ausgegebene Modell. Committe diese Arbeit in einem eigenen Commit ohne `Gebaut-von`. Jeder eigene Commit trägt die Trailer aus `commit_trailers` im letzten Absatz. Bei Verhaltensänderungen schreibe zuerst den fehlschlagenden Test.
- Bei Exitcode 14 sichere verwertbare Teiländerungen mit dem ausgegebenen Partnerbefehl. Schreibe die Übergabe mit Reset-Zeit, setze `Stapel` und halte an.
- Baut Claude, ruft, wer baut, selbst als Erstes `python3 .claude/fabrik/build.py claude --issue N --slice K/N` auf (im Tiefbau mit `--eskalation`) und nach dem Commit `python3 .claude/fabrik/build.py claude-fertig --issue N --slice K/N`, bei Abbruch mit `--abgebrochen`. So stehen Modell und Dauer in der Sammlung. Ruf `build.py claude` als eigenen Befehl genau in dieser Form auf, mit ausgeschriebenen Zahlen, ohne Verkettung, Umleitung, Variablen oder Kommentar, sonst bleibt das Modell unbekannt. Gib einem Subagenten beide Befehle in den Auftrag.
12. Bei Exitcode 8 oder 2 prüfe die Ursache und den Arbeitsstand. Bei geändertem HEAD folge dem Wiederherstellungshinweis von `wait`. Andere offene Ergebnisse hole mit `wait` ab. Sonst starte nach Behebung einmal neu. Scheitert der Versuch erneut, gehe wie bei Exitcode 3 vor.
13. Gate: `python3 .claude/fabrik/gate.py --slice-base <Commit vor der Scheibe>`, bei Verhaltensänderung mit `--behavior-change`.
14. Gate rot: dieselbe Scheibe nachbessern und das Gate wiederholen. Nach zwei gescheiterten Runden nutze die Bau-Eskalation. Bei Rot prüft kein Modell.
15. Geschützte Pfade sind rot, weil sie nicht geändert werden dürfen. Nicht umgehen, sondern melden.

## Nach jeder grünen Scheibe

16. Pushen.
17. Nur nach der ersten Scheibe: den PR öffnen, `gh api 'repos/{owner}/{repo}/pulls' -f title="<Titel>" -f head=<Branch> -f base=<main_branch> -F body=@<Datei>`. Die Prüfung braucht ihn; weitere Scheiben landen im selben PR. Kein Entwurf: Er ließe sich über REST nicht auf bereit setzen. Den Merge sperrt der Stufen-Hook bis zum `APPROVE`.
18. Im Text: `Refs #N`, nie `Closes` oder `Fixes`. Das Issue schließt erst die Abnahme.
19. Schreibe in den PR-Text die Zeile `Verhaltensänderung: ja` oder `Verhaltensänderung: nein`, wie im Blatt.
20. Dann prüfen mit dem Skill `pruefen`. Gib die Scheibe K/N an und nenne bei einer Zwischenprüfung die noch geplante Arbeit. Stufe ansehen mit `python3 .claude/fabrik/risk.py`. Die CI setzt das Label selbst.

## Prüfung und Merge

21. `CHANGES`: Funde in derselben Scheibe beheben, dann Gate und `pruefen` wiederholen.
22. `ESCALATE` oder `Festgefahren`: anhalten, Übergabe schreiben, dem Leitstand die eine Frage melden.
23. Nach der letzten Scheibe mit `APPROVE`: auf die CI warten mit `python3 .claude/fabrik/ci.py wait --pr <PR>`. Exitcode 0 ist grün, 1 rot. Bei 9 rufe es in derselben Runde erneut auf. Bei 3 ist das Gate nicht angelaufen: Ursache aus der Meldung beheben. Bei 2 ist der Stand nicht lesbar: Meldung prüfen, einmal wiederholen, sonst Übergabe.
24. CI ohne neuen Commit neu starten: `gh api -X POST 'repos/{owner}/{repo}/actions/runs/<Lauf>/rerun'`, die Nummer des Laufs nennt `ci.py`. Nie einen leeren Commit, er entwertet das Prüfurteil.
25. Merge mit `gh api -X PUT 'repos/{owner}/{repo}/pulls/<PR>/merge' -f merge_method=squash -f sha=<Commit>`, mit dem vollen Commit aus der Ausgabe von `ci.py`. Der Stufen-Hook entscheidet: T0 und T1 laufen durch, T2 und T3 fragen. Danach den Branch löschen: `gh api -X DELETE 'repos/{owner}/{repo}/git/refs/heads/<Branch>'`. Lehnt GitHub das in der Cloud ab, bleibt er stehen.
26. Lehnt der Hook ab oder fragt nachts ohne Antwort: nicht umgehen. Die Ablehnung ist endgültig, auch für einen anderen Befehl, ein Skript oder Auto-Merge. Übergabe schreiben, Label `Wartet auf dich`, weiter mit dem nächsten Issue.
27. Nach dem Merge weiter mit dem Skill `abnahme`.

## Übergabe bei jedem Halt

28. Hältst du an, egal warum, schreibe ins Issue:
    `gh api 'repos/{owner}/{repo}/issues/N/comments' -F body=@<Datei>`, Inhalt: `Übergabe: Commit <sha>, PR #<nr>, letzter Beleg <was>, nächster Schritt <genau einer>`.
    Trägt das Issue `Wartet auf dich` (von dir oder einem Skript gesetzt), ist das dein letzter Kommentar, mit einer eigenen Zeile `Frage an dich: <eine Frage in Alltagssprache>` (am Zeilenanfang, ohne Zugangsdaten oder Pfade). Das Lagebild zeigt sie im Wortlaut.
29. Melde dem Leitstand kurz Stand und nächsten Schritt.
