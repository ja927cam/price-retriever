"""Minimal server-rendered web UI for managing the watchlist.

Deliberately no build step, no JavaScript framework: one page, plain forms, redirects. It edits
the same SQLite rows the API and scheduler use.

Optional basic auth: set UI_USER and UI_PASSWORD. If unset, the UI is open (fine behind a LAN
or a reverse proxy with its own auth).
"""
import base64
import os
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse

from app import store, scheduler
from app.config import SUPPORTED_STORES, get_current_model

router = APIRouter()


def _check_auth(request: Request) -> None:
    user = os.getenv("UI_USER")
    password = os.getenv("UI_PASSWORD")
    if not user or not password:
        return
    header = request.headers.get("authorization", "")
    if not header.startswith("Basic "):
        raise HTTPException(status_code=401, detail="Unauthorised",
                            headers={"WWW-Authenticate": "Basic"})
    try:
        raw = base64.b64decode(header[6:]).decode()
        got_user, got_pass = raw.split(":", 1)
    except Exception:
        raise HTTPException(status_code=401, detail="Unauthorised",
                            headers={"WWW-Authenticate": "Basic"})
    if got_user != user or got_pass != password:
        raise HTTPException(status_code=401, detail="Unauthorised",
                            headers={"WWW-Authenticate": "Basic"})


def _money(v) -> str:
    return f"£{v:.2f}" if isinstance(v, (int, float)) else "—"


def _when(ts) -> str:
    if not ts:
        return "never"
    from datetime import datetime
    return datetime.fromtimestamp(ts).strftime("%d %b %H:%M")


STYLE = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.5 ui-sans-serif,system-ui,-apple-system,sans-serif;
       background:#12141a; color:#e6e8ee; }
header { padding:18px 24px; border-bottom:1px solid #262a35; display:flex;
         align-items:baseline; gap:12px; flex-wrap:wrap; }
h1 { font-size:18px; margin:0; font-weight:600; }
h2 { font-size:14px; text-transform:uppercase; letter-spacing:.08em; color:#8b93a7;
     margin:28px 0 10px; }
main { padding:0 24px 60px; max-width:1100px; }
.muted { color:#8b93a7; font-size:13px; }
table { width:100%; border-collapse:collapse; font-size:14px; }
th, td { text-align:left; padding:10px 8px; border-bottom:1px solid #222632; vertical-align:top; }
th { color:#8b93a7; font-weight:500; font-size:12px; text-transform:uppercase;
     letter-spacing:.06em; }
tr:hover td { background:#171a22; }
.pill { padding:2px 8px; border-radius:999px; font-size:12px; border:1px solid #333a4a; }
.ok { color:#63d18a; border-color:#28543a; }
.bad { color:#f0796d; border-color:#5a2a26; }
.warn { color:#e0b355; border-color:#5a4a22; }
.hit { color:#63d18a; font-weight:600; }
form.inline { display:inline; }
input, select, button { font:inherit; }
input[type=text], input[type=number], select {
  background:#0e1015; color:#e6e8ee; border:1px solid #2b3040; border-radius:6px;
  padding:7px 9px; }
input[type=text] { min-width:220px; }
input[type=number] { width:92px; }
button { background:#243049; color:#dfe6f5; border:1px solid #33405c; border-radius:6px;
         padding:7px 11px; cursor:pointer; }
button:hover { background:#2c3a57; }
button.danger { background:#3a2326; border-color:#5a2f33; color:#f3b8b2; }
button.ghost { background:transparent; }
.card { background:#161922; border:1px solid #242835; border-radius:10px; padding:14px 16px; }
.grid { display:grid; gap:10px; grid-template-columns: 2fr 1fr 1fr 1.4fr auto; align-items:end; }
label { display:block; font-size:12px; color:#8b93a7; margin-bottom:4px; }
a { color:#7fb2ff; text-decoration:none; }
a:hover { text-decoration:underline; }
@media (max-width:820px) { .grid { grid-template-columns:1fr; } }
"""


@router.get("/ui", response_class=HTMLResponse)
async def ui_home(request: Request, _=Depends(_check_auth)):
    watches = store.list_watches()
    st = scheduler.status()
    notes = store.list_notifications(limit=8)
    model = get_current_model()

    rows = []
    for w in watches:
        below = w.get("last_price") is not None and w["last_price"] <= w["target_price"]
        status = w.get("last_status") or "pending"
        cls = "ok" if status == "ok" else ("warn" if status == "rate_limited" else "bad")
        rows.append(f"""
        <tr>
          <td>
            <div>{escape(w['product'])}</div>
            <div class="muted">{escape(w['store'])} · {escape(', '.join(w['emails']))}
              {f" · <a href='{escape(w['url'])}' target='_blank'>page</a>" if w.get('url') else ''}</div>
          </td>
          <td class="{'hit' if below else ''}">{_money(w.get('last_price'))}</td>
          <td>{_money(w['target_price'])}</td>
          <td><span class="pill {cls}">{escape(status)}</span>
              <div class="muted">checked {_when(w.get('last_checked_at'))}</div></td>
          <td>
            <form class="inline" method="post" action="/ui/watch/{w['id']}/update">
              <input type="number" name="target_price" step="0.01" min="0.01"
                     value="{w['target_price']:.2f}">
              <button>Save</button>
            </form>
            <form class="inline" method="post" action="/ui/watch/{w['id']}/check">
              <button class="ghost">Check</button>
            </form>
            <form class="inline" method="post" action="/ui/watch/{w['id']}/toggle">
              <button class="ghost">{'Pause' if w['active'] else 'Resume'}</button>
            </form>
            <form class="inline" method="post" action="/ui/watch/{w['id']}/delete"
                  onsubmit="return confirm('Delete this watch?')">
              <button class="danger">Delete</button>
            </form>
          </td>
        </tr>""")

    if not rows:
        rows.append('<tr><td colspan="5" class="muted">No watches yet. Add one below.</td></tr>')

    options = "".join(f'<option value="{s}">{s}</option>' for s in sorted(SUPPORTED_STORES))

    note_rows = "".join(
        f"<tr><td>{_when(n['sent_at'])}</td><td>{escape(n['product'])}</td>"
        f"<td>{escape(n['store'])}</td><td>{_money(n['price'])}</td>"
        f"<td><span class='pill {'ok' if n['ok'] else 'bad'}'>"
        f"{'sent' if n['ok'] else 'failed'}</span></td>"
        f"<td class='muted'>{escape(n.get('detail') or '')[:60]}</td></tr>"
        for n in notes) or "<tr><td colspan='6' class='muted'>No alerts sent yet.</td></tr>"

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Price watch</title><style>{STYLE}</style></head>
<body>
<header>
  <h1>Price watch</h1>
  <span class="muted">{st['watches']} active · checks every {st['interval_seconds']}s ·
  digest {st['digest_at']} (next {st['next_digest']}) · {st['below_target']} below target</span>
  <span class="muted" style="margin-left:auto">model {escape(model)}</span>
</header>
<main>
  <h2>Watched items</h2>
  <table>
    <tr><th>Product</th><th>Last price</th><th>Target</th><th>Status</th><th></th></tr>
    {''.join(rows)}
  </table>

  <h2>Add an item</h2>
  <div class="card">
    <form method="post" action="/ui/watch">
      <div class="grid">
        <div><label>Product</label>
          <input type="text" name="product" placeholder="Heinz Baked Beans 4 x 415g" required></div>
        <div><label>Retailer</label><select name="retailer">{options}</select></div>
        <div><label>Target price</label>
          <input type="number" name="target_price" step="0.01" min="0.01" required></div>
        <div><label>Email(s), comma separated</label>
          <input type="text" name="emails" placeholder="james@theashwoods.com" required></div>
        <div><button>Add</button></div>
      </div>
    </form>
    <p class="muted" style="margin:12px 0 0">
      Prices are checked as often as the provider budget allows; one digest email is sent each
      day at {st['digest_at']} listing everything at or below target.</p>
  </div>

  <h2>Recent alerts</h2>
  <table>
    <tr><th>When</th><th>Product</th><th>Store</th><th>Price</th><th>Status</th><th></th></tr>
    {note_rows}
  </table>

  <h2>Actions</h2>
  <div class="card">
    <form class="inline" method="post" action="/ui/digest">
      <button>Send digest now</button></form>
    <form class="inline" method="post" action="/ui/check-all">
      <button class="ghost">Check all due now</button></form>
    <span class="muted" style="margin-left:8px">
      last scheduler pass {_when(st['last_run'].get('at'))} ·
      checked {st['last_run'].get('checked',0)} · cached pages {store.cache_stats()['cached_pages']}</span>
  </div>
</main></body></html>"""


@router.post("/ui/watch")
async def ui_add(request: Request, product: str = Form(...), retailer: str = Form(...),
                 target_price: float = Form(...), emails: str = Form(...),
                 _=Depends(_check_auth)):
    store.add_watch(product.strip(), retailer.lower().strip(), float(target_price),
                    [e.strip() for e in emails.split(",") if e.strip()])
    return RedirectResponse("/ui", status_code=303)


@router.post("/ui/watch/{watch_id}/update")
async def ui_update(watch_id: int, target_price: float = Form(...), _=Depends(_check_auth)):
    store.update_watch(watch_id, target_price=float(target_price))
    return RedirectResponse("/ui", status_code=303)


@router.post("/ui/watch/{watch_id}/toggle")
async def ui_toggle(watch_id: int, _=Depends(_check_auth)):
    w = store.get_watch(watch_id)
    if w:
        store.update_watch(watch_id, active=not w["active"])
    return RedirectResponse("/ui", status_code=303)


@router.post("/ui/watch/{watch_id}/delete")
async def ui_delete(watch_id: int, _=Depends(_check_auth)):
    store.delete_watch(watch_id)
    return RedirectResponse("/ui", status_code=303)


@router.post("/ui/watch/{watch_id}/check")
async def ui_check(watch_id: int, _=Depends(_check_auth)):
    w = store.get_watch(watch_id)
    if w:
        await scheduler.check_watch(w)
    return RedirectResponse("/ui", status_code=303)


@router.post("/ui/digest")
async def ui_digest(_=Depends(_check_auth)):
    await scheduler.send_digest(force=True)
    return RedirectResponse("/ui", status_code=303)


@router.post("/ui/check-all")
async def ui_check_all(_=Depends(_check_auth)):
    await scheduler.run_once()
    return RedirectResponse("/ui", status_code=303)
