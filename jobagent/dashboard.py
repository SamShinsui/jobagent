"""Renders the morning review queue as a single self-contained HTML file."""
from __future__ import annotations

import html
import json
from datetime import datetime

from .config import OUT_DIR
from .contacts import for_company, load as load_contacts

CSS = """
:root{--bg:#fbfaf8;--fg:#1b1a18;--muted:#6b6560;--card:#fff;--line:#e6e2dc;
      --accent:#8a4b2a;--good:#2f6b46;--chip:#f2efe9}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --bg:#16151a;--fg:#eceaf0;--muted:#9b95a4;--card:#1e1d24;--line:#302e38;
  --accent:#d99a72;--good:#7fc3a0;--chip:#26252d}}
:root[data-theme="dark"]{--bg:#16151a;--fg:#eceaf0;--muted:#9b95a4;--card:#1e1d24;
  --line:#302e38;--accent:#d99a72;--good:#7fc3a0;--chip:#26252d}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
  font:15px/1.55 ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:32px 20px 96px}
header{border-bottom:1px solid var(--line);padding-bottom:20px;margin-bottom:28px}
h1{font-size:26px;margin:0 0 6px;letter-spacing:-.02em}
.sub{color:var(--muted);font-size:14px}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}
.stat{background:var(--chip);border-radius:8px;padding:6px 12px;font-size:13px}
.stat b{font-variant-numeric:tabular-nums}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
  padding:18px 20px;margin-bottom:14px}
.card.done{opacity:.42}
.top{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}
.title{font-size:17px;font-weight:600;margin:0 0 2px;letter-spacing:-.01em}
.co{color:var(--muted);font-size:14px}
.score{font:600 20px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  color:var(--accent);white-space:nowrap;font-variant-numeric:tabular-nums}
.why{margin:10px 0 0;font-size:14px}
.tags{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}
.tag{background:var(--chip);border-radius:99px;padding:3px 10px;font-size:12px;color:var(--muted)}
.acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px;align-items:center}
a.btn,button{font:inherit;font-size:13px;padding:7px 13px;border-radius:8px;
  border:1px solid var(--line);background:transparent;color:var(--fg);
  cursor:pointer;text-decoration:none;display:inline-block}
a.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:500}
button:hover,a.btn:hover{border-color:var(--accent)}
button.on{background:var(--good);border-color:var(--good);color:#fff}
details{margin-top:12px}
summary{cursor:pointer;font-size:13px;color:var(--muted)}
pre{white-space:pre-wrap;background:var(--chip);padding:14px;border-radius:8px;
  font:13px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;overflow-x:auto;margin:10px 0 0}
.footer{position:fixed;left:0;right:0;bottom:0;background:var(--card);
  border-top:1px solid var(--line);padding:12px 20px}
.footer .wrap{padding:0;display:flex;gap:12px;align-items:center;justify-content:space-between}
.footer code{font-size:12px;color:var(--muted);word-break:break-all}
.empty{text-align:center;color:var(--muted);padding:60px 0}
"""

JS = """
// LIVE is true when the page came from the loopback server, which can write to
// the database directly. Opened as a file:// page it can't, so we fall back to
// localStorage plus a copyable sync command.
const LIVE = window.__LIVE__ === true;
const KEY='jobagent.marked';
const state=JSON.parse(localStorage.getItem(KEY)||'{}');

function paint(){
  document.querySelectorAll('.card').forEach(c=>{
    const id=c.dataset.id, s=state[id];
    c.classList.toggle('done', !!s);
    c.querySelectorAll('button[data-mark]').forEach(b=>
      b.classList.toggle('on', b.dataset.mark===s));
  });
  const applied=Object.entries(state).filter(([,v])=>v==='applied').map(([k])=>k);
  const skipped=Object.entries(state).filter(([,v])=>v==='skipped').map(([k])=>k);
  document.getElementById('count').textContent =
    applied.length+' applied · '+skipped.length+' skipped this session';
  if(LIVE) return;
  const cmds=[];
  if(applied.length) cmds.push('python3 -m jobagent.cli mark applied '+applied.join(' '));
  if(skipped.length) cmds.push('python3 -m jobagent.cli mark skipped '+skipped.join(' '));
  document.getElementById('cmd').textContent = cmds.join('  &&  ') ||
    'Mark cards as you go, then copy the sync command here.';
  window.__cmds = cmds.join(' && ');
}

async function push(id, status){
  const res = await fetch('/api/mark', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({id, status})
  });
  if(!res.ok) throw new Error(await res.text());
  return res.json();
}

document.addEventListener('click', async e=>{
  const b=e.target.closest('button'); if(!b) return;

  if(b.dataset.mark){
    const card=b.closest('.card'), id=card.dataset.id;
    const next = state[id]===b.dataset.mark ? null : b.dataset.mark;
    if(LIVE){
      // Optimistic: paint immediately, roll back if the write fails.
      const prev = state[id];
      if(next) state[id]=next; else delete state[id];
      paint();
      try{
        await push(id, next || 'new');
      }catch(err){
        if(prev) state[id]=prev; else delete state[id];
        paint();
        b.textContent='failed'; setTimeout(()=>b.textContent=b.dataset.mark,1500);
        return;
      }
    } else {
      if(next) state[id]=next; else delete state[id];
      localStorage.setItem(KEY, JSON.stringify(state));
      paint();
    }
  }

  if(b.dataset.copy){
    const el=document.getElementById(b.dataset.copy);
    navigator.clipboard.writeText(el.textContent.trim());
    const t=b.textContent; b.textContent='copied'; setTimeout(()=>b.textContent=t,1200);
  }
  if(b.id==='copycmd'){
    navigator.clipboard.writeText(window.__cmds||'');
    b.textContent='copied'; setTimeout(()=>b.textContent='copy sync command',1200);
  }
  if(b.id==='reset'){
    localStorage.removeItem(KEY);
    for(const k in state) delete state[k];
    paint();
    if(LIVE) location.reload();
  }
});
paint();
"""


def _esc(s) -> str:
    return html.escape(str(s or ""))


def render(rows, stats: dict, out_name: str = "queue.html", *, live: bool = False) -> str:
    contact_index = load_contacts()
    cards = []
    n_with_materials = 0

    for i, r in enumerate(rows):
        reasons = json.loads(r["score_reasons"] or "[]")
        bullets = json.loads(r["bullets"] or "[]") if r["cover_letter"] else []
        if r["cover_letter"]:
            n_with_materials += 1
        people = for_company(r["company"], contact_index)

        blocks = []
        if r["cover_letter"]:
            blocks.append(f"""
      <details><summary>Cover letter</summary>
        <pre id="cl{i}">{_esc(r['cover_letter'])}</pre>
        <button data-copy="cl{i}">copy</button>
      </details>""")
        if bullets:
            joined = "\n".join(f"• {b}" for b in bullets)
            blocks.append(f"""
      <details><summary>Tailored resume bullets</summary>
        <pre id="bl{i}">{_esc(joined)}</pre>
        <button data-copy="bl{i}">copy</button>
      </details>""")
        if r["email_body"]:
            who = ", ".join(f"{p['name']} <{p['email']}>" for p in people) if people \
                else "no contact on file — add a row to data/contacts.csv"
            body = f"To: {who}\nSubject: {r['email_subject']}\n\n{r['email_body']}"
            blocks.append(f"""
      <details><summary>Cold email{' · ' + str(len(people)) + ' contact(s)' if people else ''}</summary>
        <pre id="em{i}">{_esc(body)}</pre>
        <button data-copy="em{i}">copy</button>
      </details>""")

        pending = "" if r["cover_letter"] else \
            '<p class="why"><em>No materials generated yet — outside today\'s letter budget.</em></p>'

        cards.append(f"""
    <div class="card" data-id="{_esc(r['id'])}">
      <div class="top">
        <div>
          <p class="title">{_esc(r['title'])}</p>
          <div class="co">{_esc(r['company'])} · {_esc(r['location'] or 'location not stated')} · {_esc(r['source'])}</div>
        </div>
        <div class="score">{r['score']}</div>
      </div>
      {f'<p class="why">{_esc(r["why_match"])}</p>' if r["why_match"] else pending}
      <div class="tags">{''.join(f'<span class="tag">{_esc(t)}</span>' for t in reasons)}</div>
      <div class="acts">
        <a class="btn primary" href="{_esc(r['url'])}" target="_blank" rel="noopener">Open &amp; apply</a>
        <button data-mark="applied">applied</button>
        <button data-mark="skipped">skip</button>
      </div>
      {''.join(blocks)}
    </div>""")

    body = "".join(cards) or '<p class="empty">Nothing in the queue. Run a fetch.</p>'
    today = datetime.now().strftime("%A, %B %d %Y").replace(" 0", " ")

    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Application Queue</title><style>{CSS}</style></head>
<body><div class="wrap">
<header>
  <h1>Application queue</h1>
  <div class="sub">{_esc(today)} · {len(rows)} roles ranked · {n_with_materials} with drafted materials</div>
  <div class="bar">
    <span class="stat">tracked <b>{stats.get('total', 0)}</b></span>
    <span class="stat">applied <b>{stats.get('applied', 0)}</b></span>
    <span class="stat">pending <b>{stats.get('pending', 0)}</b></span>
    <span class="stat">skipped <b>{stats.get('skipped', 0)}</b></span>
  </div>
</header>
{body}
</div>
<div class="footer"><div class="wrap">
  <code id="cmd">{"Marks save straight to the database." if live else ""}</code>
  <span style="display:flex;gap:8px;white-space:nowrap">
    <span class="stat" id="count"></span>
    {"" if live else '<button id="copycmd">copy sync command</button>'}
    <button id="reset">reset</button>
  </span>
</div></div>
<script>window.__LIVE__ = {"true" if live else "false"};</script>
<script>{JS}</script></body></html>"""

    path = OUT_DIR / out_name
    path.write_text(doc, encoding="utf-8")
    return str(path)
