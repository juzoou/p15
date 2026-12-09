"""Real-time monitoring: one status line in the terminal and a web page with the exploration map.

The map is a table  tasks x solvers.  Every cell is a command, i.e. a data point:
    grey    unknown - not published yet (nothing has been learned about this task/solver pair)
    amber   queued / sent to a node
    blue    accepted: being solved right now
    green   explored: score known (the greener, the closer to the task's upper bound)
    red     explored, but failed / no valid solution
    dim     dropped (the task already reached its upper bound, or time ran out)
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def status_line(snap: dict) -> str:
    n = snap["nodes"]
    c, b = snap["counts"], snap["boosts"]
    left = "" if snap["deadline"] is None else f" | left {max(0, snap['deadline'] - snap['now']) / 60:5.1f} min"
    closed = sum(t["closed"] for t in snap["tasks"])
    usable = sum(t["usable"] for t in snap["tasks"])
    line = (f"[{time.strftime('%H:%M:%S')}] {snap['phase']:<7}{left} | nodes {sum(x['connected'] for x in n)}/{len(n)}"
            f" | solve: done {c['done']} run {c['accepted']} sent {c['assigned']} queued {c['queued']} dropped {c['skipped']}"
            f" | optimal {closed}/{usable}")
    if sum(b.values()):
        line += f" | boost: done {b['done']}/{sum(b.values())}"
    down = [x["ip"] for x in n if not x["connected"]]
    return line + (f" | DOWN: {', '.join(down)}" if down else "")


def serve_http(center, port: int) -> None:
    """Start the web monitor in a thread. Raises OSError when the port cannot be bound."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/state"):
                body, ctype = json.dumps(center.snapshot()).encode(), "application/json"
            else:
                body, ctype = PAGE.encode(), "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        # On Windows SO_REUSEADDR lets a second process share a busy port (and a busy port then
        # fails with the confusing WinError 10013), so it is only used elsewhere.
        allow_reuse_address = os.name != "nt"
        daemon_threads = True

    server = Server(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


PAGE = """<!doctype html><meta charset=utf-8><title>cluster monitor</title>
<style>
:root{--bg:#fff;--fg:#1c1c1c;--mute:#888;--line:#ddd;--unk:#eee;--q:#f3d27a;--run:#6fa8f7;--ok:#2e9e50;--bad:#d9534f}
@media(prefers-color-scheme:dark){:root{--bg:#161616;--fg:#e6e6e6;--mute:#888;--line:#333;--unk:#262626}}
body{font:13px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg);margin:16px}
h1{font-size:16px;margin:0 0 8px}.row{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}
.node{border:1px solid var(--line);border-radius:6px;padding:4px 8px}.node.down{border-color:var(--bad);color:var(--bad);font-weight:600}
.scroll{overflow-x:auto}table{border-collapse:collapse}th,td{border:1px solid var(--line);padding:2px 6px;text-align:right;white-space:nowrap}
th{font-weight:500;color:var(--mute)}td.id{text-align:left}tr.closed td.id{font-weight:700;color:var(--ok)}
.unk{background:var(--unk);color:var(--mute)}.q{background:var(--q);color:#000}.run{background:var(--run);color:#000}.bad{background:var(--bad);color:#fff}.skip{color:var(--mute);background:repeating-linear-gradient(45deg,var(--unk),var(--unk) 3px,transparent 3px,transparent 6px)}
#alerts div{font-family:monospace}.ALERT{color:var(--bad)}.WARN{color:#c08a00}.INFO{color:var(--mute)}
</style>
<h1 id=head>...</h1><div class=row id=nodes></div><div class=scroll><table id=map></table></div>
<h1 style="margin-top:14px">alerts</h1><div id=alerts></div>
<script>
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
function cell(c,bound){
  if(!c)return'<td class=unk>?</td>';
  const [st,score,status]=c;
  if(st=='queued'||st=='assigned')return'<td class=q title="'+st+'">&middot;</td>';
  if(st=='accepted')return'<td class=run title="running">&hellip;</td>';
  if(st=='skipped')return'<td class=skip>&ndash;</td>';
  if(score==null)return'<td class=bad title="'+esc(status)+'">&times;</td>';
  const r=bound>0?Math.max(0,Math.min(1,score/bound)):0,a=(0.25+0.75*r*r).toFixed(2);
  return'<td style="background:rgba(46,158,80,'+a+');color:'+(a>.6?'#fff':'inherit')+'" title="score '+score+' of '+bound+'">'+score+'</td>';
}
async function tick(){
  try{
    const s=await (await fetch('/state')).json();
    const left=s.deadline?Math.max(0,(s.deadline-s.now)/60).toFixed(1)+' min left':'';
    const c=s.counts,b=s.boosts,opt=s.tasks.filter(t=>t.closed).length,use=s.tasks.filter(t=>t.usable).length;
    head.textContent=`${s.phase} | ${left} | solve: done ${c.done}, running ${c.accepted}, sent ${c.assigned}, queued ${c.queued}, dropped ${c.skipped} | optimal ${opt}/${use}`+(b.done+b.queued+b.assigned+b.accepted?` | boost done ${b.done}`:'');
    nodes.innerHTML=s.nodes.map(n=>`<div class="node ${n.connected?'':'down'}">${esc(n.ip)} ${n.connected?`up &middot; ${n.running}/${n.slots} run &middot; ${n.waiting} wait`+(n.boosting?' &middot; boosting':'')+(n.cpu!=null?` &middot; cpu ${n.cpu}% ram ${n.ram}%`:''):`DOWN ${n.silent}s`}</div>`).join('');
    map.innerHTML='<tr><th>task<th>bound<th>best'+s.solvers.map(x=>'<th>'+esc(x)).join('')+'</tr>'+
      s.tasks.map(t=>`<tr class="${t.closed?'closed':''}"><td class=id title="${esc(t.error)}">${esc(t.id)}${t.usable?'':' (excluded)'}<td>${t.bound??''}<td>${t.best??''}`+
        s.solvers.map(x=>cell(t.cells[x],t.bound)).join('')+'</tr>').join('');
    alerts.innerHTML=s.alerts.slice().reverse().map(a=>`<div class=${a[1]}>${new Date(a[0]*1000).toLocaleTimeString()} ${a[1]}: ${esc(a[2])}</div>`).join('');
  }catch(e){head.textContent='center unreachable'}
}
tick();setInterval(tick,2000);
</script>"""
