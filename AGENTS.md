# Arbeitsregeln für das Fabrik-Kit

Dieses Repo ist das Kit selbst. Es wird ganz normal in Claude Code gepflegt. Maßgeblich ist `KONZEPT.md`.

## Diskretion (geht allem anderen vor)

Das Repo ist öffentlich. Öffentlich sind auch Commits samt Autor und Text, Branch-Namen, Issues, PRs, Kommentare, Releases und CI-Logs. Was einmal gepusht ist, bleibt in Forks und Caches, auch nach dem Löschen.

- Keine persönlichen Daten der Maintainer oder Dritter: keine Namen, E-Mail-Adressen, Konten, Rechnernamen, lokalen Pfade oder Orte.
- Ausnahme: Quellenangaben dürfen die Urheber öffentlicher Vorträge und Texte nennen.
- Keine Projekte, die mit dem Kit gebaut werden: keine Namen, Repos, Domains, Fachbegriffe, Issues, Messwerte, Logs, Screenshots oder Auswertungen. Erfahrungen aus Einsätzen nur verallgemeinert, ohne Rückschluss auf das Projekt.
- Keine Zugangsdaten, Tokens, Chat-IDs, Bot-Namen oder internen Adressen, auch nicht abgelaufen.
- Beispiele, Tests und Doku nur mit erfundenen Namen und `example.com`.
- Vorgänger sind eingestellt (siehe `KONZEPT.md`). Keine Verweise auf ihre Repos. Text oder Code daraus nur nach Prüfung auf alle Punkte oben.
- Eigene Begriffe gehören in die lokale `.fabrik-private-words`. Vor jedem Push laufen die Tests.
- Im Zweifel weglassen. Ist doch etwas öffentlich geworden: sofort melden, Zugangsdaten widerrufen, Historie bereinigen. Löschen allein genügt nicht.
- Ein Fehler bei der Diskretion wird immer sofort behoben, vor jeder anderen Arbeit.

## Sprache

- Doku, Skills, Berichte und Meldungen der Skripte auf Deutsch.
- Code, Bezeichner, Dateinamen und Commit-Betreffs der Skripte auf Englisch, Commit-Texte dürfen deutsch sein.

## Allgemein bleiben

- Das Kit kennt kein Projekt. Keine Repo-Namen, Pfade, Befehle oder Begriffe eines Produkts in `kit/`, `bin/` oder `tests/`. Alles Projektspezifische steht in `.fabrik/fabrik.yml` des Zielprojekts.

## Technik

- Skripte unter `kit/fabrik/` laufen mit `python3` ab 3.9, nur Standardbibliothek. Sie laufen im Zielprojekt lokal, in geplanten Aufgaben, in der Cloud und in der CI.
- Aufrufe von `gh` und `git` laufen über eine austauschbare Funktion, damit Tests ohne Netz auskommen.
- Tests: `python3 -m unittest discover -s tests`. Jede Änderung an einem Skript kommt mit Test.
- Skills höchstens etwa 40 Anweisungen. Harte Regeln gehören in ein Skript, nicht in einen Skill.
- Worktrees und virtuelle Umgebungen nie unter iCloud-Pfaden.

## Lizenz

- Das Kit steht unter der MIT-Lizenz (`LICENSE`).
- Kein fremder Code mit Copyleft-Lizenz (etwa GPL oder AGPL), auch nicht umformuliert.
- Fremder Code mit freizügiger Lizenz (MIT, BSD, Apache-2.0) nur mit Herkunft und Lizenztext im Repo.
- Skripte bleiben bei der Standardbibliothek. Eine neue Abhängigkeit braucht eine Lizenzprüfung im PR.

## Versionen

- Semantische Versionierung, die Nummer steht in `kit/VERSION`.
- Jede Änderung an `kit/` oder `bin/` bekommt einen Eintrag in `CHANGELOG.md` unter „Unveröffentlicht“.
- Eine Veröffentlichung folgt `RELEASING.md`.

## Git

- Nie direkt auf `main` pushen. Jede Änderung über Branch und PR.
- Commits nur mit der noreply-Adresse von GitHub, nie mit einer privaten E-Mail-Adresse.

## Neue Funktionen

Die erste Woche gilt seit dem 29. November 2026 als bestanden, der Funktionsstopp ist aufgehoben. Ideen kommen als Issue mit Label `Idee`. Größere Funktionen bekommen vor dem Bau ein Konzept unter `docs/`.
