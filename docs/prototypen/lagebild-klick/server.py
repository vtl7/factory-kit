"""PROTOTYP zu Ticket 55, Wegwerfcode. Zeigt lokal.html und oeffnet Links ueber macOS.

Vorher: lokal.js mit eigenen Testkennungen anlegen (Aufbau siehe index.html), dann
sh bau-lokal.sh. lokal.js und lokal.html nie committen.
Start: python3 server.py   (nur 127.0.0.1)
Der Browser-Bereich der App laesst claude:// nicht durch. Hier schickt die Seite nur
den Namen des Links, der Server ruft `open` mit einem Link auf, den er selbst kennt.
"""
import html, re, secrets, subprocess
from urllib.parse import quote
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = 8766
TOKEN = secrets.token_hex(16)
JS = """<script>document.addEventListener("click",async e=>{const a=e.target.closest("a[data-n]");
if(!a)return;e.preventDefault();const r=await fetch("/oeffnen",{method:"POST",headers:{"X-Token":"%s"},body:a.dataset.n});
say("Server: "+await r.text())})</script></body>""" % TOKEN


def page():
    return open("lokal.html", encoding="utf-8").read()


def links():
    lokal = dict(re.findall(r"(\w+):'([^']+)'", open("lokal.js", encoding="utf-8").read()))
    out = {}
    for name in ("Ruht", "Wartet", "Beendet"):
        sid = lokal.get(name.lower(), "")
        if re.fullmatch(r"local_[A-Za-z0-9-]{1,64}", sid):
            out[name + "-A"] = "claude://claude.ai/epitaxy/" + sid
            out[name + "-C"] = "claude://code/continue?session=" + sid
    if "ordner" in lokal:
        out["Neu"] = "claude://code/new?folder=%s&q=%s" % (quote(lokal["ordner"], safe=""), quote("Starte Auftrag #33"))
    if re.fullmatch(r"[0-9a-f-]{36}", lokal.get("terminal", "")):
        out["Terminal-D"] = "claude://resume?session=" + lokal["terminal"]
    if "Wartet-A" in out:
        out["Kopieren+Öffnen"] = out["Wartet-A"]
    return out


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, text, kind="text/plain"):
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{PORT}" or self.path != "/":
            return self.reply(404, "nichts hier")
        self.reply(200, page().replace("</body>", JS), "text/html")

    def do_POST(self):
        if self.headers.get("Host") != f"127.0.0.1:{PORT}" or self.headers.get("X-Token") != TOKEN:
            return self.reply(403, "abgelehnt")
        name = self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 100)).decode()
        url = links().get(name)
        if not url:
            return self.reply(404, "unbekannt: " + html.escape(name))
        subprocess.run(["open", url], check=False)
        self.reply(200, "geöffnet: " + name)


HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
