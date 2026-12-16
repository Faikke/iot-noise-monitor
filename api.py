import json, sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

DB_PATH = "noise.db"
DEVICE_ID = "noise-01"
ZONES = ("A", "B")

PAGE = """<!doctype html>
<html lang="uk"><head><meta charset="utf-8">
<title>Noise monitor</title>
<style>
body{font-family:Arial,sans-serif;margin:20px;background:#f4f4f4;color:#222}
h1{font-size:20px} h2{font-size:16px;margin-top:24px}
.cards{display:flex;gap:16px;flex-wrap:wrap}
.card{background:#fff;border-radius:8px;padding:12px 16px;min-width:230px;box-shadow:0 1px 3px #0003}
.big{font-size:28px;font-weight:bold}
.ok{color:#2a7a2a}.alarm{color:#b00020}.unk{color:#b06000}
table{border-collapse:collapse;background:#fff;width:100%}
td,th{border:1px solid #ddd;padding:4px 8px;font-size:13px;text-align:left}
th{background:#eee}
small{color:#666}
</style></head><body>
<h1>Noise monitor, device noise-01</h1>
<div id="status"></div>
<h2>Поточні значення</h2><div class="cards" id="cards"></div>
<h2>Остання команда</h2><div id="cmd"></div>
<h2>Історія подій (20)</h2>
<table><thead><tr><th>observed_at</th><th>zone</th><th>value</th><th>unit</th><th>source</th><th>event_id</th></tr></thead><tbody id="ev"></tbody></table>
<p><small>source=simulated означає, що дані згенерувала прошивка в симуляторі, а не реальний сенсор. Значення є індексом звуку, а не децибелами.</small></p>
<script>
const D='/api/devices/noise-01';
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function j(u){const r=await fetch(u);if(!r.ok)throw new Error(r.status);return r.json();}
async function refresh(){
 try{
  const [latest,state,events]=await Promise.all([j(D+'/latest'),j(D+'/state'),j(D+'/events?limit=20')]);
  document.getElementById('status').innerHTML='Індикатор: <b class="'+(state.indicator==='on'?'alarm':'ok')+'">'+esc(state.indicator)+'</b> &nbsp; відхилених подій: '+esc(state.rejected_count);
  let c='';
  for(const z of ['A','B']){
   const e=latest[z], s=state.zones[z]||{};
   c+='<div class="card"><b>Зона '+z+'</b><br>';
   if(e){c+='<span class="big">'+esc(e.value)+'</span> '+esc(e.unit)+'<br><small>observed_at: '+esc(e.observed_at)+'<br>received_at: '+esc(e.received_at)+'<br>source: '+esc(e.source)+'</small><br>';}
   else{c+='немає подій<br>';}
   c+='Стан: <b class="'+(s.alarm?'alarm':'ok')+'">'+(s.alarm?'ТРИВОГА':'норма')+'</b></div>';
  }
  document.getElementById('cards').innerHTML=c;
  const lc=state.last_command;
  document.getElementById('cmd').innerHTML=lc?('<span class="'+(lc.status==='unknown'?'unk':'')+'">'+esc(lc.command_id)+': '+esc(lc.action)+', статус <b>'+esc(lc.status)+'</b></span>'):'команд ще не було';
  document.getElementById('ev').innerHTML=events.slice().reverse().map(e=>'<tr><td>'+esc(e.observed_at)+'</td><td>'+esc(e.zone)+'</td><td>'+esc(e.value)+'</td><td>'+esc(e.unit)+'</td><td>'+esc(e.source)+'</td><td>'+esc(e.event_id)+'</td></tr>').join('');
 }catch(err){document.getElementById('status').textContent='Помилка зв\\'язку з API: '+err.message;}
}
refresh();setInterval(refresh,5000);
</script></body></html>"""


def db():
    c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def parse_limit(qs, default):
    raw = qs.get("limit", [str(default)])[0]
    n = int(raw)
    if not 1 <= n <= 100:
        raise ValueError("limit out of range")
    return n


class Handler(BaseHTTPRequestHandler):
    def send_json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            data = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        parts = u.path.strip("/").split("/")
        if len(parts) != 4 or parts[0] != "api" or parts[1] != "devices":
            return self.send_json(404, {"error": "not found"})
        if parts[2] != DEVICE_ID:
            return self.send_json(404, {"error": "unknown device"})
        what = parts[3]
        qs = parse_qs(u.query)
        try:
            conn = db()
            try:
                if what == "latest":
                    out = {}
                    for z in ZONES:
                        r = conn.execute(
                            "SELECT * FROM events WHERE device_id=? AND zone=? "
                            "ORDER BY observed_at DESC LIMIT 1", (DEVICE_ID, z)).fetchone()
                        out[z] = dict(r) if r else None
                    return self.send_json(200, out)
                if what == "events":
                    n = parse_limit(qs, 30)
                    rows = conn.execute(
                        "SELECT * FROM events WHERE device_id=? "
                        "ORDER BY observed_at DESC LIMIT ?", (DEVICE_ID, n)).fetchall()
                    return self.send_json(200, [dict(r) for r in reversed(rows)])
                if what == "commands":
                    n = parse_limit(qs, 10)
                    rows = conn.execute(
                        "SELECT * FROM commands WHERE device_id=? "
                        "ORDER BY issued_at DESC LIMIT ?", (DEVICE_ID, n)).fetchall()
                    return self.send_json(200, [dict(r) for r in rows])
                if what == "state":
                    zones = {}
                    for z in ZONES:
                        r = conn.execute("SELECT on_flag, low, buf FROM zone_state WHERE zone=?", (z,)).fetchone()
                        zones[z] = {"alarm": bool(r["on_flag"]), "samples": len(json.loads(r["buf"]))} if r else {"alarm": False, "samples": 0}
                    last = conn.execute(
                        "SELECT command_id, action, status, issued_at, ack_at FROM commands "
                        "WHERE device_id=? ORDER BY issued_at DESC, rowid DESC LIMIT 1", (DEVICE_ID,)).fetchone()
                    rej = conn.execute("SELECT COUNT(*) FROM rejected").fetchone()[0]
                    return self.send_json(200, {
                        "indicator": "on" if any(v["alarm"] for v in zones.values()) else "off",
                        "zones": zones,
                        "last_command": dict(last) if last else None,
                        "rejected_count": rej})
                return self.send_json(404, {"error": "not found"})
            finally:
                conn.close()
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except sqlite3.Error as e:
            return self.send_json(503, {"error": "database unavailable", "detail": str(e)})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    print("API: http://127.0.0.1:8000")
    ThreadingHTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
