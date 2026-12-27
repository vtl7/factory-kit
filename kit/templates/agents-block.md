<!-- fabrik:start -->
## Ablauf mit dem Fabrik-Kit

Angelegt von `fabrik init`. Der Block zwischen den Marken wird vom Kit gepflegt.

- Aufträge laufen über GitHub-Issues. Labels sind die Spalten: `Idee`, `Konzept`, `Stapel`, `In Arbeit`, `Wartet auf dich`. Dazu `nachts`, `T0` bis `T3`, `Vorfall`, `Festgefahren`, `Prüfung: Claude allein`.
- Skills: `auftrag` klärt und legt das Issue an, `bauen` baut in Scheiben, `pruefen` lässt über Kreuz prüfen, `abnahme` liefert aus und schließt das Issue.
- Befehle des Projekts stehen in `.fabrik/fabrik.yml`: `check`, `test_cmd`, `ship`, `verify`.
- Nie direkt auf den Hauptzweig pushen. Jede Änderung über Branch und PR mit `Refs #N`, nie `Closes`.
- Merge und Ship entscheidet der Stufen-Hook: T0 und T1 mit grünem Gate und Prüfurteil `APPROVE`, T2 fragt einmal, T3 immer. Ohne Prüfurteil kein Merge.
- Prüfurteil `CHANGES` oder `ESCALATE` führt nie zum Merge, auch nicht auf Wunsch des Product Owners. Funde beheben und mit neuem Commit neu prüfen lassen, bis das Urteil `APPROVE` lautet. Ist der Auftrag festgefahren, ändert der Product Owner ihn oder verwirft den PR.
- Der Hook wirkt nur in Claude-Code-Sitzungen, die in diesem Repo gestartet sind. Merge und Ship nur von dort. Für beides geht dieser Block anderen Regeln vor.
- GitHub nur über `gh api` ansprechen. `gh issue` und `gh pr` scheitern in Cloud-Sitzungen. Den Merge über `gh api` sieht der Hook.
- Den Hook nie umgehen, auch nicht über Skripte. Seine Ablehnung ist endgültig. Ein Merge ohne Prüfurteil wird in der CI als Vorfall gemeldet und zurückgenommen.
- Prüfungen durch den Partner starten nur über `review.py`, nie über `codex exec` direkt.
- Höchstens drei Prüfrunden je Auftrag, auch über Neustarts. Danach genau eine fachliche Frage an den Product Owner.
- Das Issue schließt erst nach der Abnahme. Bei jedem Halt einen Übergabe-Kommentar ins Issue: Commit, PR, letzter Beleg, nächster Schritt.
<!-- fabrik:end -->
