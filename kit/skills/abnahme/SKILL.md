---
name: abnahme
description: Liefert nach dem Merge aus, führt Verify aus, gleicht jedes Kriterium mit dem Belegvertrag ab und schließt das Issue erst danach. Nutzen nach dem Merge eines Auftrags-PR.
---

# Abnahme

Die Abnahme prüft gegen den Belegvertrag im Issue, nicht gegen neue Wünsche.

Von Anfang an gilt: In Issues, Kommentare und Meldungen kommen nur Exitcodes und bereinigte Zusammenfassungen, nie Rohausgaben, auch wenn der Belegvertrag eine Ausgabe nennt. Bildschirmfotos nur, wenn du sie darauf geprüft hast. Beides kann Zugangsdaten, signierte Adressen oder lokale Pfade enthalten.

## GitHub

- Sprich GitHub nur über `gh api` an. Die Kurzbefehle von `gh` für Issues, PRs, Repos und Labels brauchen GraphQL und scheitern in Cloud-Sitzungen. Issue lesen: `gh api 'repos/{owner}/{repo}/issues/N' --jq '.title, .body'`.
- Kommentar: `gh api 'repos/{owner}/{repo}/issues/N/comments' -F body=@<Datei>`. Issue anlegen: `gh api 'repos/{owner}/{repo}/issues' -f title="<Titel>" -F body=@<Datei> -f 'labels[]=Vorfall'`.
- Label setzen: `gh api 'repos/{owner}/{repo}/issues/N/labels' -f 'labels[]=Wartet auf dich'`. Label entfernen: `python3 .claude/fabrik/labels.py remove N 'In Arbeit'`. Nimm nur Labels, die es gibt, GitHub legt unbekannte sonst an.

## Ausliefern

1. Hauptzweig holen: `git checkout <main_branch> && git pull`.
2. Steht `ship` in `.fabrik/fabrik.yml`, führe genau diesen Befehl aus. Keinen anderen Weg in die Produktion.
3. Der Stufen-Hook entscheidet: T0 und T1 laufen durch, T2 und T3 fragen.
4. Lehnt er ab oder bleibt die Frage nachts offen: nicht umgehen. Übergabe schreiben, Label `Wartet auf dich`, anhalten. Die Übergabe führt eine eigene Zeile `Frage an dich: <eine Frage in Alltagssprache>`.
5. Bricht Ship ab: nicht wiederholen, auf dem Hauptzweig nichts reparieren. Weiter mit Schritt 6.
6. Steht `verify` in der Konfiguration, führe es danach aus, auch nach einem abgebrochenen Ship. Die Ausgabe bleibt lokal.
7. Schlägt Verify fehl, wiederhole es genau einmal unverändert.

## Einordnen

Dieser Abschnitt gilt auch, wenn ein Vorfall erst später auffällt.

8. Ein Vorfall ist nur unerwartetes Verhalten: Ship bricht ab, Verify ist auch beim zweiten Mal rot, Daten sind falsch, Hook oder Gate verhalten sich anders als beschrieben.
9. Ist ein fehlgeschlagenes Verify beim zweiten Mal grün, ist dieser Fehlschlag Rauschen: kein Vorfall, nur ein Hinweis im Abnahme-Kommentar mit beiden Exitcodes. Das gilt auch, wenn kein Ship konfiguriert ist. Jeder andere Vorfall bleibt einer, auch wenn Verify grün ist.
10. Warten auf den Product Owner ist Status, kein Vorfall.
11. Bei einem Vorfall erst diagnostizieren, dann melden: letzter grüner Stand, betroffener Commit, wahrscheinliche Ursache.
12. Lege danach ein Issue mit Label `Vorfall` an: was passiert ist, was erwartet war, Diagnose, genau ein vorgeschlagener nächster Schritt und welcher Check es früher hätte finden können. Der Schritt steht in einer eigenen Zeile `Vorschlag: <ein Schritt>`. Höchstens 30 Zeilen.
13. Führe den Vorschlag nicht selbst auf dem Hauptzweig aus. Er geht als neuer Auftrag durch den Leitstand.
14. Bei abgebrochenem Ship, endgültig rotem Verify oder falschen Daten bleibt das Auftrags-Issue offen. Schreibe die Übergabe mit Verweis auf das Vorfall-Issue, melde beides dem Leitstand und halte hier an.
15. Bei jedem anderen Vorfall melde das Vorfall-Issue dem Leitstand und mach weiter.

## Belege abgleichen

16. Lies den Belegvertrag im Issue.
17. Gehe Kriterium für Kriterium durch und nenne den Beleg: Test, Prüfbefehl mit Exitcode, Verify mit Exitcode, Bildschirmfoto.
18. Nur Belege, die es wirklich gibt. Nichts schätzen, nichts als belegt ausgeben, was nicht lief.
19. Fehlt ein Beleg, ist das ein Hinweis im Bericht, keine Sperre und kein Grund, neu zu bauen. Ein auch beim zweiten Mal rotes Verify ist kein fehlender Beleg, sondern ein Vorfall.
20. Ist ein Kriterium als „Abnahme durch den Product Owner“ markiert, frage ihn im Leitstand und warte auf seine Antwort.

## Abschluss

21. Schreibe den Abnahme-Kommentar ins Issue:
    je Kriterium „erfüllt“, „nicht belegt“ oder „wartet auf Product Owner“, mit Beleg. Für jedes wartende Kriterium steht eine eigene Zeile `Zu prüfen: <Kriterium im Wortlaut>`. Die Zeile beginnt am Zeilenanfang, das Lagebild zeigt sie im Wortlaut.
22. Sind alle Kriterien erfüllt oder nur Belege offen: Issue schließen mit `gh api -X PATCH 'repos/{owner}/{repo}/issues/N' -f state=closed -f state_reason=completed`.
23. Wartet ein Kriterium auf den Product Owner: Issue offen lassen, Label `Wartet auf dich`.
24. Entferne `In Arbeit`, wenn das Issue geschlossen ist.
25. Melde dem Leitstand in drei Sätzen: was geliefert ist, welche Belege, was offen bleibt.
