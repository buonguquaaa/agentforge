"""Zero-dependency live dashboard: task board + threads + reviews.

``agentforge serve --db runs/board.db`` then open http://localhost:8765
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .store import Board

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>AgentForge</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--line:#262b36;--fg:#e6e8ee;--mut:#8b93a7;--ok:#3fb37f;--bad:#e5534b;--warn:#d29922;--acc:#6d8cff}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:14px 20px;border-bottom:1px solid var(--line);display:flex;gap:12px;align-items:center}
header b{font-size:16px}select{background:var(--panel);color:var(--fg);border:1px solid var(--line);padding:4px 8px;border-radius:6px}
main{display:grid;grid-template-columns:minmax(300px,1fr) 2fr;gap:16px;padding:16px 20px}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px;min-width:0}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--mut);margin:0 0 10px}
.card{border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin-bottom:8px}
.pill{display:inline-block;font-size:11px;padding:1px 8px;border-radius:99px;border:1px solid var(--line);color:var(--mut);margin-right:6px}
.done{color:var(--ok);border-color:var(--ok)}.failed{color:var(--bad);border-color:var(--bad)}
.changes_requested,.in_review,.testing,.in_progress{color:var(--warn);border-color:var(--warn)}
.msg{border-left:2px solid var(--line);padding:4px 10px;margin:6px 0}.msg .who{font-weight:600;color:var(--acc)}
.msg.test .who{color:var(--ok)}.msg.observation .who{color:var(--mut)}
pre{white-space:pre-wrap;word-break:break-word;margin:4px 0 0;font:12px/1.45 ui-monospace,Consolas,monospace;color:#c9cfdb;max-height:260px;overflow:auto}
details summary{cursor:pointer;font-weight:600;margin:8px 0}
</style></head><body>
<header><b>AgentForge</b><span class="pill" id="status">-</span><select id="task"></select><span style="color:var(--mut)" id="title"></span></header>
<main><section><h2>Board</h2><div id="board"></div><h2 style="margin-top:16px">Cross-reviews</h2><div id="reviews"></div></section>
<section><h2>Threads</h2><div id="threads"></div></section></main>
<script>
const $=s=>document.querySelector(s);let current=null,open=new Set();
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
async function tasks(){const t=await (await fetch('/api/tasks')).json();const sel=$('#task');
 if(sel.options.length!==t.length){sel.innerHTML=t.map(x=>`<option value="${x.id}">#${x.id} ${esc(x.title)}</option>`).join('');}
 if(current===null&&t.length)current=t[0].id;sel.value=current;}
async function load(){await tasks();if(current===null)return;const d=await (await fetch('/api/task/'+current)).json();
 $('#title').textContent=d.task.description.slice(0,120);$('#status').textContent=d.task.status;$('#status').className='pill '+d.task.status;
 $('#board').innerHTML=d.subtasks.map(s=>`<div class="card"><span class="pill ${s.status}">${s.status}</span><span class="pill">${s.role}</span>
  <b>${s.seq}. ${esc(s.title)}</b><div style="color:var(--mut);font-size:12px">attempts ${s.attempts} · ${esc(s.files.join(', '))}</div></div>`).join('');
 $('#reviews').innerHTML=d.reviews.map(r=>`<div class="card"><span class="pill ${r.verdict==='APPROVE'?'done':'failed'}">${r.verdict}</span>
  ${esc(r.reviewer)} → ${esc(r.author)} (subtask ${r.subtask_id})<pre>${esc(r.comments)}</pre></div>`).join('')||'<i>none yet</i>';
 document.querySelectorAll('details').forEach(x=>{if(x.open)open.add(x.dataset.id);else open.delete(x.dataset.id)});
 $('#threads').innerHTML=d.threads.map(t=>`<details data-id="${t.id}" ${open.has(String(t.id))?'open':''}><summary>#${t.id} ${esc(t.topic)} · ${t.messages.length} msgs</summary>
  ${t.messages.map(m=>`<div class="msg ${m.kind}"><span class="who">${esc(m.sender)}</span>${m.recipient?' → '+esc(m.recipient):''} <span class="pill">${m.kind}</span><pre>${esc(m.content)}</pre></div>`).join('')}</details>`).join('');}
$('#task').onchange=e=>{current=+e.target.value;open.clear();load()};load();setInterval(load,2000);
</script></body></html>"""


def make_handler(board: Board):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = urlparse(self.path).path
            try:
                if path == "/":
                    return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
                if path == "/api/tasks":
                    data = board.tasks()
                elif path.startswith("/api/task/"):
                    data = board.snapshot(int(path.rsplit("/", 1)[1]))
                else:
                    return self._send(404, b"not found", "text/plain")
            except (KeyError, ValueError):
                return self._send(404, b"not found", "text/plain")
            self._send(200, json.dumps(data, default=str).encode(), "application/json")

    return Handler


def serve(board: Board, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(board))
