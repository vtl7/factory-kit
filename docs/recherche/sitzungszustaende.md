# Sitzungszustände von Coding-Agenten erkennen

Recherche vom 28. Dezember 2026 zu [#45](https://github.com/vtl7/factory-kit/issues/45). Grundlage sind die offizielle Doku von Claude Code und Codex, das Codex-Repo und eine rein lesende Prüfung auf einem Mac. **Dokumentiert** heißt: steht in der offiziellen Doku. **Beobachtet** heißt: nur lokal gesehen, kann sich jederzeit ändern.

## Kernaussage

1. **Für lokale Claude-Code-Sitzungen gibt es einen offiziellen Abfrageweg:** `claude agents --json --all`. Er liefert Ordner, Sitzungs-ID und `busy`, `waiting` oder `idle`, bei `waiting` auch den Grund, etwa Freigabe oder Rückfrage. Ein Python-Skript braucht dafür nur `subprocess` und `json`.
2. **Hooks ergänzen, was dort fehlt:** seit wann ein Zustand gilt, ob der letzte Zug fertig, fehlgeschlagen oder unterbrochen war. Allein reichen Hooks nicht: Bei einem harten Absturz meldet sich niemand ab.
3. **Zuverlässig erkennbar sind „arbeitet“ und „wartet auf Freigabe“.** „Wartet auf Antwort“ nur, wenn der Agent sein Frage-Werkzeug nutzt. Eine Frage im Fließtext am Ende eines Zugs sieht aus wie „fertig“.
4. **„Fertig“ heißt nur: Der Zug ist zu Ende.** Ob der Auftrag fertig ist, steht bei GitHub, nicht in der Sitzung.
5. **Cloud-Sitzungen sieht ein lokales Skript nicht.** Ein dokumentierter Befehl, der ihren Zustand auflistet, war nicht zu finden.
6. **Codex kann dasselbe Format füllen,** über fast gleichnamige Hooks. Ein einfacher Abfragebefehl wie bei Claude Code war nicht zu finden.

## Claude Code: die Wege

### 1. `claude agents --json` (dokumentiert, empfohlen)

Laut Doku der unterstützte Weg, um den Zustand von außen zu lesen, ausdrücklich auch für Statusleisten und Zeitplaner ([Agent View](https://code.claude.com/docs/en/agent-view#read-session-state-from-a-script)).

| Feld | Vorhanden | Inhalt |
| --- | --- | --- |
| `cwd`, `kind`, `startedAt` | immer | Ordner, `interactive` oder `background`, Start in Millisekunden |
| `sessionId`, `name` | wenn gesetzt | volle Sitzungs-ID, Anzeigename |
| `pid`, `status` | solange der Prozess lebt | `busy`, `waiting`, `idle` |
| `waitingFor` | bei `waiting` | `permission prompt`, `input needed`, `sandbox request`, `worker request`, `dialog open` |
| `id`, `state` | nur Hintergrundsitzungen | `working`, `blocked`, `done`, `failed`, `stopped` |

- **Nach Absturz oder geschlossenem Fenster:** Gelistet werden Sitzungen mit laufendem Prozess, dazu Hintergrundsitzungen, die noch arbeiten oder warten. `--all` ergänzt beendete, aber nur Hintergrundsitzungen. Eine normale Sitzung im Terminal endet mit dem Fenster und verschwindet ohne Grund aus der Liste.
- **Einschränkungen:** Es fehlt ein Feld für „seit wann“, `startedAt` ist nur der Sitzungsbeginn. Der Befehl kennt nur Sitzungen dieses Rechners. `waitingFor` gibt es seit 2.1.162, `state` und `--all` seit 2.1.169 ([Änderungsprotokoll](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)).
- **Desktop-App:** Sitzungen der App erscheinen hier als `interactive`, auch mit `waiting` und `input needed` (beobachtet, die Doku sagt es nicht ausdrücklich).
- **Hintergrundsitzungen** sind am genauesten: `blocked` heißt immer „braucht dich“, `done` „letzter Zug erledigt“. Nach dem Herunterfahren stehen sie als `failed`, nach mehr als 48 Stunden als `stopped`. Wartende bleiben wartend ([Doku](https://code.claude.com/docs/en/agent-view#sessions-show-as-failed-after-shutdown)).

### 2. Hooks (dokumentiert)

Jeder Hook bekommt JSON auf der Standardeingabe, darunter `session_id`, `transcript_path`, `cwd` und `hook_event_name` ([gemeinsame Felder](https://code.claude.com/docs/en/hooks#common-input-fields)). Ein Zeitstempel ist nicht dabei, den setzt das Skript.

| Ereignis | Bedeutung für das Lagebild | Zusatzfelder und Haken |
| --- | --- | --- |
| [`SessionStart`](https://code.claude.com/docs/en/hooks#sessionstart) | Sitzung da, noch kein Zug | `source`: `startup`, `resume`, `clear`, `compact`, `fork` |
| [`UserPromptSubmit`](https://code.claude.com/docs/en/hooks#userpromptsubmit) | arbeitet | enthält den Prompt, nicht speichern |
| [`PreToolUse`](https://code.claude.com/docs/en/hooks#pretooluse) auf `AskUserQuestion` | wartet auf Antwort | feuert vor der Anzeige der Frage |
| `PreToolUse` auf `ExitPlanMode` | wartet auf Freigabe (Plan) | wie oben |
| [`PermissionRequest`](https://code.claude.com/docs/en/hooks#permissionrequest) | wartet auf Freigabe, sofort | `tool_name`, `tool_input`. Nicht bei Netzfreigaben der Sandbox |
| [`Notification`](https://code.claude.com/docs/en/hooks#notification) | Ersatzsignal | `permission_prompt` nach etwa 6 Sekunden, `idle_prompt` nach etwa 60 Sekunden und laut Doku nur im Terminal und in Hintergrundsitzungen |
| [`Elicitation`](https://code.claude.com/docs/en/hooks#elicitation) | ein MCP-Server fragt nach | `mcp_server_name` |
| `PostToolUse`, `PostToolUseFailure` | arbeitet wieder | erst nach Ende des Werkzeugs |
| [`Stop`](https://code.claude.com/docs/en/hooks#stop) | Zug fertig | nur wirklich ruhig, wenn `background_tasks` und `session_crons` leer sind |
| [`StopFailure`](https://code.claude.com/docs/en/hooks#stopfailure) | Zug durch API-Fehler beendet | `error`, z. B. `rate_limit` |
| [`Interrupt`](https://code.claude.com/docs/en/hooks#interrupt) | Zug unterbrochen | `source`, `reason`. Erst ab 2.1.335, nicht beim Beenden |
| [`SessionEnd`](https://code.claude.com/docs/en/hooks#sessionend) | Sitzung beendet | `reason`. Alle Hooks zusammen haben ab Werk 1,5 Sekunden |

- **Absturz:** Ein hart beendeter Prozess kann keinen Hook starten (Schlussfolgerung). Für SIGTERM im kopflosen Lauf ist `SessionEnd` [zugesagt](https://code.claude.com/docs/en/headless#stop-a-run-with-sigterm). Für ein geschlossenes Terminalfenster fand sich keine Zusage. Der letzte Eintrag bleibt dann stehen, etwa „arbeitet“, und muss gegen Weg 1 geprüft werden.
- **Lücke nach der Freigabe:** Kein Ereignis meldet die Zustimmung selbst. Bis das Werkzeug fertig ist, steht in den Hooks noch „wartet auf Freigabe“. Auch das korrigiert Weg 1 (`busy`).
- **Subagenten** lösen dieselben Werkzeug-Hooks aus. Einträge mit `agent_id` dürfen den Zustand der Hauptsitzung nicht überschreiben, eine Freigabe daraus braucht trotzdem den Menschen.
- **Diskretion:** `tool_input`, `last_assistant_message` und der Prompt enthalten Inhalte. Der Hook darf nur Kennungen, Zustand und Zeit schreiben.
- **Tempo:** Hooks halten den Agenten auf, bis sie fertig sind. Das Skript muss kurz sein und immer mit 0 enden. `async` geht, kann aber beim Ende von `claude -p` abgebrochen werden ([Doku](https://code.claude.com/docs/en/hooks#configure-an-async-hook)). Bei `async` ist außerdem die Reihenfolge nicht gesichert (Schlussfolgerung).
- **Versionen:** App und Terminal können verschiedene Versionen nutzen (beobachtet). Ein unbekanntes Ereignis in den Einstellungen wird übersprungen, im Terminal mit [Warnung](https://code.claude.com/docs/en/settings#fix-a-broken-settings-file). `Interrupt` darf deshalb nur ein Zusatz sein.

### 3. Sitzungsdateien (nicht als Schnittstelle gedacht)

- **`~/.claude/projects/<projekt>/<sitzung>.jsonl`:** Ort dokumentiert, Format ausdrücklich intern, es [ändert sich zwischen Versionen](https://code.claude.com/docs/en/sessions#where-transcripts-are-stored). Die Datei wird verzögert geschrieben und enthält Gesprächsinhalte. Als Zustandsquelle ungeeignet.
- **`~/.claude/sessions/`:** [Dokumentiert](https://code.claude.com/docs/en/claude-directory#cleaned-up-automatically) sind kleine Dateien je laufender Sitzung, unter anderem zur Absturzerkennung. Sie verschwinden beim Ende, Reste nach einem Absturz räumt eine spätere Sitzung weg. Nur beobachtet sind die Felder, darunter `status`, `statusUpdatedAt`, `waitingFor` und `entrypoint`. `statusUpdatedAt` wäre das fehlende „seit wann“, ist aber nicht zugesagt.
- **`~/.claude/jobs/<id>/state.json`:** Laut Doku [keine stabile Schnittstelle](https://code.claude.com/docs/en/agent-view#read-session-state-from-a-script).
- **Ablage der Desktop-App** (`~/Library/Application Support/Claude/claude-code-sessions/`): nur beobachtet. Enthält Titel und Zeitpunkte, viele interne Felder. Nicht darauf bauen.

### 4. Statuszeile (dokumentiert, ungeeignet)

Das Skript der [Statuszeile](https://code.claude.com/docs/en/statusline#available-data) bekommt `session_id`, `cwd` und `session_name`, aber kein Feld für „wartet“ oder „fertig“. Bei Ruhe läuft es ohne `refreshInterval` nicht weiter.

### 5. Weitere Wege

- **`claude -p --output-format stream-json`:** vollständiger Ereignisstrom, aber nur für den, der den Lauf selbst startet ([Doku](https://code.claude.com/docs/en/headless)).
- **OpenTelemetry:** meldet Prompts und Entscheidungen über Freigaben, braucht einen Empfänger ([Doku](https://code.claude.com/docs/en/monitoring-usage)). Zu viel Aufwand für diesen Zweck.

## Unterschiede je Umgebung

| Umgebung | Hooks aus dem Projekt | Hooks aus `~/.claude/settings.json` | `claude agents --json` | Besonderheit |
| --- | --- | --- | --- | --- |
| Terminal | ja, nach Vertrauensfrage | ja, nach Vertrauensfrage | ja | endet mit dem Fenster |
| Hintergrund (`--bg`) | ja | ja | ja, mit `state` | läuft ohne Fenster weiter |
| Desktop-App, lokal | ja | ja | ja (beobachtet) | bei Worktrees kommen Projekt-Hooks [meist aus dem Hauptordner](https://code.claude.com/docs/en/worktrees#worktree-sessions-from-the-desktop-app), der Worktree steht in `cwd` |
| Geplante Aufgabe der App | ja (abgeleitet) | ja (abgeleitet) | nicht geprüft | normale Sitzung der App, bleibt bei einer Freigabe [stehen](https://code.claude.com/docs/en/desktop-scheduled-tasks#permissions-for-scheduled-tasks) |
| Kopflos (`claude -p`) | ja, ohne Vertrauensfrage | ja | nicht belegt | mit `--bare` [keine Hooks](https://code.claude.com/docs/en/headless#start-faster-with-bare-mode). Ohne Gegenstelle werden Freigaben abgelehnt, es wartet also niemand |
| Cloud | ja, bei genau einem Repo | **nein** | nein | Hook läuft auf der fremden Maschine, lokal kommt nichts an |

Hooks aus Nutzer- und Projekteinstellungen gelten also **nicht überall**. Sie werden zusammengeführt, nicht ersetzt ([Orte](https://code.claude.com/docs/en/hooks#hook-locations)). Abschalten können sie `disableAllHooks`, `--bare`, `--safe-mode` und Vorgaben einer Organisation. In der Cloud entfallen Projekt-Hooks auch bei [mehreren Repos und in Threads eines Claude-Projekts](https://code.claude.com/docs/en/settings#settings-in-cloud-sessions).

Für Cloud-Sitzungen bleiben zwei Wege: Ein Projekt-Hook oder Skill meldet den Zustand nach außen, etwa an das Issue, oder das Lagebild zeigt für sie nur den Stand bei GitHub. Claude selbst kann Cloud-Sitzungen auflisten, wenn die Sitzung mit [Remote Control](https://code.claude.com/docs/en/cross-session-messaging#see-which-sessions-claude-can-reach) verbunden ist. Das ist ein Werkzeug für den Agenten, kein Befehl für ein Skript.

## Gegenprobe: Codex CLI

- **Hooks (dokumentiert):** `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PermissionRequest`, `PostToolUse`, `Stop`, `Interrupt` und `SessionEnd`, mit `session_id`, `cwd`, `transcript_path` und `hook_event_name` ([Doku](https://learn.chatgpt.com/docs/hooks), [Schemas](https://github.com/openai/codex/tree/main/codex-rs/hooks/schema/generated)). Damit lassen sich alle Felder des Formats füllen.
- **Unterschiede:** Jeder nicht zentral verwaltete Hook muss einmal geprüft und als vertrauenswürdig markiert werden, nach jeder Änderung erneut. Bis dahin wird er übersprungen. `SessionEnd` kann erst nach 30 Minuten Ruhe kommen. Ein Gegenstück zu `StopFailure` ist nicht beschrieben.
- **Rückfragen:** Ein eigenes Hook-Ereignis ist nicht beschrieben. Ob `PreToolUse` beim Frage-Werkzeug feuert, ist nicht belegt.
- **`notify` (dokumentiert):** kennt nur [`agent-turn-complete`](https://learn.chatgpt.com/docs/config-file/config-advanced#notifications). Reicht nur für „Zug fertig“.
- **App-Server (dokumentiert):** `thread/list` liefert `idle`, `active`, `systemError` oder `notLoaded`, bei `active` auch `waitingOnApproval` und `waitingOnUserInput` ([Doku](https://learn.chatgpt.com/docs/app-server), [Typ](https://github.com/openai/codex/blob/main/codex-rs/app-server-protocol/schema/typescript/v2/ThreadStatus.ts)). Das entspricht Weg 1 bei Claude Code. Der Zustand gilt für Threads, die dieser Server geladen hat. Der lokale Socket spricht WebSocket, dafür hat die Standardbibliothek keinen fertigen Client.
- **Sitzungsdateien (beobachtet):** `~/.codex/sessions/**/*.jsonl` enthält `session_meta` mit `cwd` sowie `task_started` und `task_complete`. Ein Eintrag für wartende Freigaben war in der Stichprobe nicht zu sehen.

## Empfehlung

**Zwei Quellen verbinden: Die Abfrage sagt, was jetzt ist, die Hooks sagen, seit wann und warum.**

1. **Neutrales Format, eine kleine Datei je Sitzung** in einem lokalen Ordner des Kits. Geschrieben wird mit temporärer Datei und `os.replace`, damit nie eine halbe Datei gelesen wird.

   ```json
   {"schema": 1, "projekt": "beispiel-shop", "auftrag": 12, "agent": "claude-code",
    "sitzung": "abc123", "zustand": "wartet_freigabe", "seit": "2026-01-15T09:30:00+01:00",
    "quelle": "hook", "geprueft": "2026-01-15T09:31:00+01:00"}
   ```

2. **Ein Hook-Skript für beide Agenten,** eingetragen in den Nutzereinstellungen, damit jedes lokale Projekt erfasst wird. Projekt-Hooks nur, wenn auch Cloud-Sitzungen melden sollen. Nie dasselbe an beiden Orten, sonst wird doppelt geschrieben. Den Eintrag in den Nutzereinstellungen muss der Product Owner freigeben.
3. **Beim Erzeugen des Lagebilds abgleichen:** `claude agents --json --all` lesen und über die Sitzungs-ID zuordnen. Bei Widerspruch gewinnt die Abfrage. Steht im Hook „arbeitet“ oder „wartet“, fehlt die Sitzung aber in der Liste, wird daraus „abgebrochen (vermutet)“.
4. **Auftrag selbst zuordnen:** Kein Agent kennt das Issue. Der Skill `bauen` kann es beim Start eintragen, bei Claude Code über die Variable [`CLAUDE_CODE_SESSION_ID`](https://code.claude.com/docs/en/env-vars), die in der Bash gesetzt ist. Das Projekt folgt aus `cwd` und Git, auch im Worktree.
5. **Fragen über das Frage-Werkzeug stellen.** Eine Regel im Skill macht „wartet auf Antwort“ erkennbar. Ohne sie zeigt das Lagebild besser „Zug fertig, bitte ansehen“ als „fertig“.
6. **Unbekanntes zeigen, nicht raten:** ein Zustand `unbekannt` mit dem Zeitpunkt der letzten Meldung.
7. **Klein anfangen:** zuerst nur die Abfrage, ohne Hooks. Sie braucht keine Änderung an Einstellungen und beantwortet schon „Wo werde ich gebraucht?“. „Seit wann“ ist dann der Zeitpunkt, an dem das Lagebild den Zustand zuerst sah.

## Zustand x Weg

„Ja“ heißt dokumentiert und eindeutig.

| Zustand | `claude agents --json` | Claude-Hooks | Codex-Hooks | Codex App-Server |
| --- | --- | --- | --- | --- |
| arbeitet | ja: `busy` | ja: `UserPromptSubmit`, veraltet nach Absturz | ja, veraltet nach Absturz | ja: `active` ohne Wartegrund |
| wartet auf Antwort | ja: `input needed`, nicht bei Fragen im Text | ja: `AskUserQuestion`, `Elicitation`, nicht bei Fragen im Text | nicht belegt | ja: `waitingOnUserInput` |
| wartet auf Freigabe | ja: `permission prompt`, `sandbox request` | ja: `PermissionRequest`, Sandbox-Netz nur über `Notification` | ja: `PermissionRequest` | ja: `waitingOnApproval` |
| fertig (Zug) | Hintergrund ja: `done`, sonst nur `idle` | ja: `Stop` ohne offene Hintergrundarbeit | ja: `Stop` | teils: `idle` |
| abgebrochen durch Mensch | Hintergrund: `stopped`, sonst nur `idle` | ja: `Interrupt` ab 2.1.335 | ja: `Interrupt` | teils: `idle` |
| abgebrochen durch Fehler | Hintergrund: `failed`, sonst nein | ja: `StopFailure` | nicht belegt | ja: `systemError`, Umfang nicht geprüft |
| Absturz, Fenster zu | Sitzung fehlt in der Liste | nein, nur im Abgleich | nein, nur im Abgleich | `notLoaded`, nicht eindeutig |
| seit wann | nein | ja, eigener Zeitstempel | ja, eigener Zeitstempel | nicht geprüft |

## Nicht belegt

- Ob `SessionEnd` feuert, wenn das Terminalfenster geschlossen oder die Desktop-App beendet wird.
- Ob `claude agents --json` kopflose Läufe und geplante Aufgaben der App zuverlässig auflistet.
- Was `waitingFor` bei einer Planfreigabe (`ExitPlanMode`) zeigt und welche Fälle `worker request` und `dialog open` genau umfassen.
- Ob `PermissionRequest` zusätzlich bei `AskUserQuestion` feuert. Der Adapter sollte deshalb zuerst `tool_name` prüfen.
- Verhalten nach echtem Absturz: Es wurde keine Sitzung gestartet oder beendet, alle Aussagen dazu stammen aus der Doku oder sind als Schlussfolgerung markiert.
- Ein Weg, den Zustand von Cloud-Sitzungen per Skript aufzulisten.

Vor dem Bau genügt ein kurzer Versuch mit eigenen Testsitzungen für die ersten vier Punkte.
