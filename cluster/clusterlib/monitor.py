"""Real-time monitoring: one status line in the terminal and a web page with the exploration map.

The map is a table  tasks x solvers.  Every cell is a command, i.e. a data point:
    grey    unknown - not published yet (nothing has been learned about this task/solver pair)
    amber   queued / sent to a node
    blue    accepted: being solved right now
    green   explored: score known (the greener, the closer to the task's upper bound)
    red     explored, but failed / no valid solution
    dim     dropped (the task already reached its upper bound, or time ran out)

The page also offers two downloads:
    /log      everything: the log file (log_path, or the error reading it), all alerts, the full state
    /result   CSV with the best score per task and the solver(s) that reached it
"""
from __future__ import annotations

import csv
import io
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


def log_bytes(snap: dict, log_path: str | None) -> bytes:
    parts = []
    if log_path:
        try:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                parts.append(f"=== log file {log_path} ===\n{f.read()}")
        except OSError as e:
            parts.append(f"=== log file {log_path} ===\nERROR: could not read it: {e}\n")
    alerts = [f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))} {level}: {msg}" for t, level, msg in snap["alerts"]]
    parts.append("=== alerts ===\n" + "\n".join(alerts) + "\n")
    parts.append("=== full state (nodes, tasks, every task/solver cell with its status) ===\n"
                 + json.dumps(snap, indent=1, default=str) + "\n")
    return "\n".join(parts).encode()


def result_csv(snap: dict) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["task", "best", "solver"])
    for t in snap["tasks"]:
        best = t["best"]
        solvers = [s for s, c in t["cells"].items() if best is not None and c and c[0] == "done" and c[1] == best]
        w.writerow([t["id"], best, " ".join(solvers)])
    return out.getvalue().encode("utf-8-sig")  # the BOM makes Excel read it as UTF-8


def serve_http(center, port: int, log_path: str | None = None) -> None:
    """Start the web monitor in a thread. Raises OSError when the port cannot be bound."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            stamp, name = time.strftime("%Y%m%d-%H%M%S"), None
            if self.path.startswith("/state"):
                body, ctype = json.dumps(center.snapshot()).encode(), "application/json"
            elif self.path.startswith("/log"):
                body, ctype, name = log_bytes(center.snapshot(), log_path), "text/plain; charset=utf-8", f"cluster-log-{stamp}.txt"
            elif self.path.startswith("/result"):
                body, ctype, name = result_csv(center.snapshot()), "text/csv; charset=utf-8", f"cluster-result-{stamp}.csv"
            else:
                body, ctype = PAGE.encode(), "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if name:
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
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
body{font:13px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg);margin:0;padding:8px 12px;height:100vh;box-sizing:border-box;display:flex;flex-direction:column;gap:6px}
h1{font-size:15px;margin:0}.row{display:flex;gap:6px;flex-wrap:wrap}
.node{border:1px solid var(--line);border-radius:6px;padding:4px 8px}.node.down{border-color:var(--bad);color:var(--bad);font-weight:600}
.legend{display:flex;gap:14px;flex-wrap:wrap;margin:6px 0 0;color:var(--mute)}.legend span{display:inline-flex;align-items:center;gap:5px}
.sw{display:inline-block;min-width:22px;padding:0 4px;text-align:center;border:1px solid var(--line)}
.tools{display:flex;gap:14px;flex-wrap:wrap;align-items:center}.tools input[type=search],.tools select{font:inherit;padding:2px 6px;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:4px}
.tools label{display:inline-flex;gap:4px;align-items:center;cursor:pointer}
.scroll{overflow:auto;flex:1;min-height:0;border:1px solid var(--line)}
details>summary{cursor:pointer;color:var(--mute)}.alerts{max-height:22vh;overflow:auto}
button,a.btn{font:inherit;padding:2px 10px;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:4px;cursor:pointer;text-decoration:none}
table{border-collapse:separate;border-spacing:0}
th,td{border-right:1px solid var(--line);border-bottom:1px solid var(--line);padding:2px 6px;text-align:right;white-space:nowrap;background:var(--bg)}
td.c{min-width:34px}.compact td.c{min-width:16px;padding:2px 0;text-align:center}
th{font-weight:500;color:var(--mute);position:sticky;top:0;z-index:2}
th.v{vertical-align:bottom;padding:4px 2px}th.v div{writing-mode:vertical-rl;transform:rotate(180deg);white-space:nowrap;max-height:190px;overflow:hidden;text-align:left}
th.id,td.id{position:sticky;left:0;z-index:1;text-align:left;border-right:2px solid var(--line)}th.id{z-index:3}
tr:hover td{background:var(--unk)}tr:hover td.q,tr:hover td.run,tr:hover td.bad,tr:hover td.unk{filter:brightness(.93)}
tr.closed td.id{font-weight:700;color:var(--ok)}
.unk{background:var(--unk);color:var(--mute)}.q{background:var(--q);color:#000}.run{background:var(--run);color:#000}.bad{background:var(--bad);color:#fff}.skip{color:var(--mute);background:repeating-linear-gradient(45deg,var(--unk),var(--unk) 3px,var(--bg) 3px,var(--bg) 6px)}
#alerts div{font-family:monospace}.ALERT{color:var(--bad)}.WARN{color:#c08a00}.INFO{color:var(--mute)}
</style>
<h1 id=head>...</h1><div class=row id=nodes></div>
<details id=legendBox><summary>legend: what the colors mean</summary><div class=legend>
<span><i class="sw unk">?</i>unknown: not published yet</span>
<span><i class="sw q">&middot;</i>queued / sent to a node</span>
<span><i class="sw run">&hellip;</i>running</span>
<span><i class="sw" style="background:rgba(46,158,80,.35)">123</i><i class="sw" style="background:rgba(46,158,80,1);color:#fff">456</i>done: score, greener = closer to the upper bound</span>
<span><i class="sw bad">&times;</i>done, no valid solved file (failed, timeout, not solved ...)</span>
<span><i class="sw skip">&ndash;</i>dropped (task optimal, or out of time)</span>
<span><b style="color:var(--ok)">bold green name</b>task reached its upper bound: optimal, nothing more to run</span>
<span>hover a cell for details</span>
</div></details>
<div class=tools>
<input type=search id=q placeholder="filter tasks...">
<label><input type=checkbox id=hideOpt> hide optimal</label>
<label><input type=checkbox id=onlyOpen> only unfinished</label>
<label><input type=checkbox id=compact> colors only</label>
<select id=sort><option value=name>sort: name</option><option value=gap>sort: gap to bound, largest first</option><option value=done>sort: least explored first</option></select>
<span id=count style="color:var(--mute)"></span>
<button id=full title="show the page in full screen (Esc leaves it)">full screen</button>
<a class=btn href=/log download title="download everything: log file, alerts, full state">download log</a>
<a class=btn href=/result download title="download the best score per task as CSV">download result</a>
</div>
<div class=scroll><table id=map></table></div>
<details id=alertsBox><summary>alerts: <span id=lastAlert></span></summary><div id=alerts class=alerts></div></details>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const KEY='clusterMonitorView';
const view={q:'',hideOpt:false,onlyOpen:false,compact:false,sort:'name',legendOpen:false,alertsOpen:false};
try{Object.assign(view,JSON.parse(localStorage.getItem(KEY)||'{}'))}catch(e){}
let last=null;
function bindControls(){
  $('q').value=view.q;$('sort').value=view.sort;
  for(const k of ['hideOpt','onlyOpen','compact'])$(k).checked=view[k];
  const changed=()=>{view.q=$('q').value.toLowerCase();view.sort=$('sort').value;
    for(const k of ['hideOpt','onlyOpen','compact'])view[k]=$(k).checked;
    try{localStorage.setItem(KEY,JSON.stringify(view))}catch(e){}
    if(last)render(last)};
  for(const id of ['q','sort','hideOpt','onlyOpen','compact'])$(id).addEventListener(id=='q'?'input':'change',changed);
  for(const [box,k] of [['legendBox','legendOpen'],['alertsBox','alertsOpen']]){
    $(box).open=view[k];
    $(box).addEventListener('toggle',()=>{view[k]=$(box).open;try{localStorage.setItem(KEY,JSON.stringify(view))}catch(e){}});
  }
  $('full').addEventListener('click',()=>{
    if(document.fullscreenElement)document.exitFullscreen();else document.documentElement.requestFullscreen().catch(()=>{});
  });
  document.addEventListener('fullscreenchange',()=>{$('full').textContent=document.fullscreenElement?'exit full screen':'full screen'});
}
function cell(c,bound,tip){
  if(!c)return'<td class="c unk" title="'+tip+': unknown">?</td>';
  const [st,score,status]=c;
  if(st=='queued'||st=='assigned')return'<td class="c q" title="'+tip+': '+st+'">&middot;</td>';
  if(st=='accepted')return'<td class="c run" title="'+tip+': running">&hellip;</td>';
  if(st=='skipped')return'<td class="c skip" title="'+tip+': dropped">&ndash;</td>';
  if(score==null)return'<td class="c bad" title="'+tip+': '+esc(status)+'">&times;</td>';
  const r=bound>0?Math.max(0,Math.min(1,score/bound)):0,a=(0.25+0.75*r*r).toFixed(2);
  return'<td class=c style="background:rgba(46,158,80,'+a+');color:'+(a>.6?'#fff':'inherit')+'" title="'+tip+': score '+score+' of '+bound+'">'+(view.compact?'':score)+'</td>';
}
const doneCount=(t,cols)=>cols.filter(x=>t.cells[x]&&t.cells[x][0]=='done').length;
const unfinished=(t,cols)=>cols.some(x=>{const c=t.cells[x];return !c||c[0]=='queued'||c[0]=='assigned'||c[0]=='accepted'});
function render(s){
  last=s;
  const cols=s.solvers;
  let rows=s.tasks.filter(t=>(!view.q||t.id.toLowerCase().includes(view.q))&&!(view.hideOpt&&t.closed)&&!(view.onlyOpen&&!(t.usable&&!t.closed&&unfinished(t,cols))));
  const gap=t=>t.bound==null?-1:(t.best==null?1e9:t.bound-t.best);
  if(view.sort=='gap')rows.sort((a,b)=>gap(b)-gap(a)||a.id.localeCompare(b.id));
  if(view.sort=='done')rows.sort((a,b)=>doneCount(a,cols)-doneCount(b,cols)||a.id.localeCompare(b.id));
  $('count').textContent='showing '+rows.length+' of '+s.tasks.length+' tasks, '+cols.length+' columns';
  $('map').className=view.compact?'compact':'';
  $('map').innerHTML='<tr><th class=id>task<th>bound<th>best<th>gap<th>done'+cols.map(x=>'<th class=v title="'+esc(x)+'"><div>'+esc(x)+'</div>').join('')+'</tr>'+
    rows.map(t=>`<tr class="${t.closed?'closed':''}"><td class=id title="${esc(t.error)}">${esc(t.id)}${t.usable?'':' (excluded)'}<td>${t.bound??''}<td>${t.best??''}<td>${t.best==null||t.bound==null?'':t.bound-t.best}<td>${doneCount(t,cols)}/${cols.length}`+
      cols.map(x=>cell(t.cells[x],t.bound,esc(t.id)+' / '+esc(x))).join('')+'</tr>').join('');
}
async function tick(){
  try{
    const s=await (await fetch('/state')).json();
    const left=s.deadline?Math.max(0,(s.deadline-s.now)/60).toFixed(1)+' min left':'';
    const c=s.counts,b=s.boosts,opt=s.tasks.filter(t=>t.closed).length,use=s.tasks.filter(t=>t.usable).length;
    $('head').textContent=`${s.phase} | ${left} | solve: done ${c.done}, running ${c.accepted}, sent ${c.assigned}, queued ${c.queued}, dropped ${c.skipped} | optimal ${opt}/${use}`+(b.done+b.queued+b.assigned+b.accepted?` | boost done ${b.done}`:'');
    $('nodes').innerHTML=s.nodes.map(n=>`<div class="node ${n.connected?'':'down'}">${esc(n.ip)} ${n.connected?`up &middot; ${n.running}/${n.slots} run &middot; ${n.waiting} wait`+(n.boosting?' &middot; boosting':'')+(n.cpu!=null?` &middot; cpu ${n.cpu}% ram ${n.ram}%`:''):`DOWN ${n.silent}s`}</div>`).join('');
    render(s);
    const lastA=s.alerts[s.alerts.length-1];$('lastAlert').textContent=lastA?lastA[2].slice(0,120):'none';
    $('alerts').innerHTML=s.alerts.slice().reverse().map(a=>`<div class=${a[1]}>${new Date(a[0]*1000).toLocaleTimeString()} ${a[1]}: ${esc(a[2])}</div>`).join('');
  }catch(e){$('head').textContent='center unreachable'}
}
bindControls();tick();setInterval(tick,2000);
</script>"""