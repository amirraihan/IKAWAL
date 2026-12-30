"""Flask blueprint exposing the IKAWAL engines on top of the Iringkawal app.

Registered by ``app.py`` (guarded import) so the UC-2/3/4 engines — reman alerts,
risk scoring, decision support, depot forecasting and the monthly report — become
available through the existing Flask server without changing its UI.

Endpoints
---------
GET  /engine                 small HTML page summarising the engines
GET  /api/engine/summary     KPIs + counts by risk/status
GET  /api/engine/alerts      cases raising an alert (most urgent first)
GET  /api/engine/worklist    priority-ranked cases
GET  /api/engine/forecast    weekly intake forecast per depot
POST /api/engine/decision    log an officer accept/override
GET  /api/engine/report      generate the monthly report (JSON + file paths)
GET  /uc3                    interactive UC-3 dashboard (depot forecasting)
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from datetime import date
from pathlib import Path

from flask import Blueprint, Response, jsonify, redirect, request, session, url_for

from . import bridge

engine_bp = Blueprint("engine", __name__)


@engine_bp.before_request
def _require_login():
    """Engine routes require a logged-in session (pages redirect, APIs 401)."""
    if not session.get("role"):
        if request.path.startswith("/api/"):
            return jsonify({"error": "unauthenticated"}), 401
        return redirect(url_for("login"))
    return None


def _db_path() -> str | Path:
    return bridge.default_db_path()


def _role() -> str:
    try:
        return session.get("role", "engine")
    except Exception:  # pragma: no cover
        return "engine"


def _log_decision(payload: dict) -> None:
    """Append the decision to the Flask app's audit table."""
    path = Path(_db_path())
    if not path.exists():
        return
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO audit (ts, user, role, action, detail) VALUES (?,?,?,?,?)",
            (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), _role(), _role(),
             "Engine decision", json.dumps(payload, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()


@engine_bp.get("/api/engine/summary")
def api_summary():
    return jsonify(bridge.summary(_db_path()))


@engine_bp.get("/api/engine/alerts")
def api_alerts():
    data = bridge.alerts(_db_path())
    keep = ("no_reman", "nama", "depot", "warganegara", "hari_berbaki",
            "alert_tier", "risk_score", "risk_label", "recommended_action")
    return jsonify([{k: r.get(k) for k in keep} for r in data])


@engine_bp.get("/api/engine/worklist")
def api_worklist():
    limit = request.args.get("limit", default=50, type=int)
    data = bridge.worklist(_db_path(), limit=limit)
    keep = ("no_reman", "nama", "depot", "warganegara", "hari_berbaki",
            "tindakan", "tindakan_status", "worklist_group",
            "risk_score", "risk_label", "risk_reasons", "recommended_action")
    return jsonify([{k: r.get(k) for k in keep} for r in data])


@engine_bp.get("/api/engine/worklist/closed")
def api_worklist_closed():
    limit = request.args.get("limit", default=100, type=int)
    data = bridge.closed_worklist(_db_path(), limit=limit)
    keep = ("no_reman", "nama", "depot", "tindakan", "tindakan_status",
            "worklist_group", "risk_score", "risk_label", "recommended_action")
    return jsonify([{k: r.get(k) for k in keep} for r in data])


@engine_bp.get("/api/engine/dataset-rules")
def api_dataset_rules():
    return jsonify(bridge.dataset_rules(_db_path()))


@engine_bp.get("/api/engine/forecast")
def api_forecast():
    return jsonify(bridge.forecast(_db_path()))


@engine_bp.post("/api/engine/decision")
def api_decision():
    payload = request.get_json(silent=True) or {}
    payload.setdefault("ts", dt.datetime.now().isoformat(timespec="seconds"))
    _log_decision(payload)
    return jsonify({"ok": True, "logged": payload})


@engine_bp.get("/api/engine/report")
def api_report():
    year = request.args.get("year", default=0, type=int)
    month = request.args.get("month", default=0, type=int)
    return jsonify(bridge.monthly_report(_db_path(), year=year, month=month))


@engine_bp.get("/api/engine/forecast/dashboard")
def api_forecast_dashboard():
    horizon = request.args.get("horizon", default=0, type=int) or None

    def _as_date(name: str):
        raw = request.args.get(name) or ""
        try:
            return date.fromisoformat(raw) if raw else None
        except ValueError:
            return None

    return jsonify(bridge.forecast_dashboard(
        _db_path(), horizon=horizon,
        date_from=_as_date("from"), date_to=_as_date("to") or _as_date("as_of")))


_NAV_CSS = """
 .ik-header{position:sticky;top:0;z-index:60;background:linear-gradient(180deg,#0F2340 0%,#16304f 100%);color:#fff;height:66px;display:flex;align-items:center;gap:14px;padding:0 20px;box-shadow:0 6px 22px rgba(15,35,64,.28)}
 .ik-header::after{content:"";position:absolute;left:0;right:0;bottom:0;height:3px;background:linear-gradient(90deg,#C5A880 0%,#e6dcc8 40%,#1d3c60 100%);opacity:.95}
 .ik-header .ik-mark{width:38px;height:38px;border-radius:11px;background:linear-gradient(145deg,#C5A880 0%,#b09563 100%);display:flex;align-items:center;justify-content:center;color:#0F2340;font-weight:800;font-size:15px;letter-spacing:-.5px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.35)}
 .ik-header .ik-title{font-weight:800;font-size:15.5px;letter-spacing:.3px;white-space:nowrap}
 .ik-header .ik-sub{font-size:11px;color:#b9c6d8;letter-spacing:.6px;text-transform:uppercase}
 .ik-burger{display:none;background:transparent;border:0;color:#fff;cursor:pointer;padding:6px;font-size:20px;line-height:1}
 .ik-layout{display:flex;min-height:calc(100vh - 66px);align-items:stretch}
 .ik-sidebar{width:248px;flex:0 0 248px;background:#fff;border-right:1px solid #e4e9f0;padding:18px 14px;position:sticky;top:66px;height:calc(100vh - 66px);overflow:auto}
 .ik-sidebar .navlabel{font-size:10.5px;letter-spacing:1.2px;color:#6b7a90;font-weight:700;margin:6px 10px 8px}
 .ik-sidebar a.navitem{display:flex;align-items:center;gap:11px;padding:11px 13px;border-radius:11px;color:#3d4d61;font-weight:600;font-size:13.5px;margin-bottom:5px;transition:.16s;border:1px solid transparent;text-decoration:none}
 .ik-sidebar a.navitem svg{width:18px;height:18px;stroke:#8796aa;transition:.16s;flex:0 0 auto}
 .ik-sidebar a.navitem:hover{background:#F4F6F9;color:#0F2340}
 .ik-sidebar a.navitem:hover svg{stroke:#0F2340}
 .ik-sidebar a.navitem.active{background:linear-gradient(180deg,#0F2340 0%,#16304f 100%);color:#fff}
 .ik-sidebar a.navitem.active svg{stroke:#C5A880}
 .ik-main{flex:1;min-width:0;padding:24px 26px 44px}
 .ik-scrim{position:fixed;inset:0;background:rgba(15,35,64,.45);z-index:95;display:none}
 .ik-scrim.open{display:block}
 @media(max-width:900px){
   .ik-burger{display:block}
   .ik-sidebar{position:fixed;left:0;top:66px;bottom:0;height:auto;z-index:100;transform:translateX(-105%);transition:transform .22s ease;box-shadow:0 20px 40px rgba(0,0,0,.25)}
   .ik-sidebar.open{transform:none}
 }
"""

_NAV_JS = """<script>(function(){var b=document.getElementById('hamburger'),s=document.getElementById('sidebar'),sc=document.getElementById('scrim');
function t(o){if(s)s.classList.toggle('open',o);if(sc)sc.classList.toggle('open',o);}
if(b){b.onclick=function(){t(!s.classList.contains('open'));};}
if(sc){sc.onclick=function(){t(false);};}
document.addEventListener('keydown',function(e){if(e.key==='Escape'){t(false);}});})();</script>"""


def _hdr() -> str:
    """Bar header — sama seperti hub (app.html)."""
    return (
        '<header class="ik-header">'
        '<button class="ik-burger" id="hamburger" aria-label="Menu">\u2630</button>'
        '<div style="display:flex;align-items:center;gap:12px;min-width:0">'
        '<div class="ik-mark">IB</div>'
        '<div><div class="ik-title">IRINGKAWAL BPK 2026</div>'
        '<div class="ik-sub">Pengurusan Tahanan Imigresen</div></div></div></header>'
    )


def _nav(active: str = "") -> str:
    """Sidebar menu — sama seperti menu hub (app.html)."""
    ic = {
        "home": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.9"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>',
        "list": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.9"><path d="M4 6h16M4 12h16M4 18h16"/></svg>',
        "doc": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.9"><path d="M6 2h9l5 5v15a1 1 0 01-1 1H6a1 1 0 01-1-1V3a1 1 0 011-1z"/><path d="M14 2v6h6"/><path d="M8 13h8M8 17h6"/></svg>',
        "chart": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.9"><path d="M4 19V5M4 19h16"/><path d="M8 19v-6M12 19V9M16 19v-9"/></svg>',
        "print": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.9"><path d="M6 9V2h12v7"/><rect x="6" y="14" width="12" height="8" rx="1"/><path d="M6 18H4a2 2 0 01-2-2v-3a2 2 0 012-2h16a2 2 0 012 2v3a2 2 0 01-2 2h-2"/></svg>',
        "user": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.9"><circle cx="9" cy="8" r="3.2"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6"/><path d="M17 8a3 3 0 010 6"/></svg>',
        "uc": '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.9"><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/><circle cx="12" cy="12" r="4"/></svg>',
    }

    def a(href, label, key, icon):
        cls = ' class="active"' if key == active else ""
        return '<a class="navitem"%s href="%s">%s<span>%s</span></a>' % (cls, href, icon, label)

    return (
        '<div class="ik-scrim" id="scrim"></div>'
        '<aside class="ik-sidebar" id="sidebar">'
        '<div class="navlabel">UTAMA</div>'
        + a("/app", "Dashboard", "home", ic["home"])
        + a("/app#senarai", "Senarai Tahanan", "senarai", ic["list"])
        + a("/app#laporan", "Laporan PDF", "laporan", ic["doc"])
        + a("/app#reman", "Analitik Reman", "reman", ic["chart"])
        + '<div class="navlabel">REMAN 35</div>'
        + a("/app#cetak", "Cetak Reman 35", "cetak", ic["print"])
        + a("/app#ptu", "Perintah Tahan Usir", "ptu", ic["doc"])
        + '<div class="navlabel">PENTADBIRAN</div>'
        + a("/app#pengguna", "Pengguna", "pengguna", ic["user"])
        + '<div class="navlabel">MODUL AI</div>'
        + a("/uc2", "Sokongan Keputusan", "uc2", ic["uc"])
        + a("/uc3", "Unjuran Tahanan", "uc3", ic["uc"])
        + a("/uc4", "Laporan AI", "uc4", ic["uc"])
        + "</aside>"
    )


@engine_bp.get("/engine")
def page():
    s = bridge.summary(_db_path())
    alerts = bridge.alerts(_db_path())[:15]
    work = bridge.worklist(_db_path(), limit=15)
    fc = bridge.forecast(_db_path())

    def rows(items, cols):
        head = "".join(f"<th>{c}</th>" for c in cols)
        body = "".join(
            "<tr>" + "".join(f"<td>{_esc(r.get(c))}</td>" for c in cols) + "</tr>"
            for r in items
        )
        return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"

    ov = s.get("overview", {})
    cards = "".join(
        f'<div class="kpi"><b>{_esc(k)}</b><span>{_esc(v)}</span></div>'
        for k, v in ov.items()
    )
    forecast_html = ""
    for f in fc:
        horizon = f.get("horizon", [])
        forecast_html += f"<h3>{_esc(f['depot'])} <small>({_esc(f['model'])})</small></h3>"
        forecast_html += rows(horizon[:6], ["week_start", "yhat", "yhat_lo", "yhat_hi"])

    html = (
        '<!DOCTYPE html><html lang="ms"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Enjin IKAWAL — IKAWAL</title>'
        '<style>'
        ':root{--navy:#0F2340;--gold:#C5A880;--bg:#F4F6F9;--line:#e4e9f0;--ink:#1b2a3d;--muted:#6b7a90}'
        '*{box-sizing:border-box}'
        "body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 'Inter','Plus Jakarta Sans',-apple-system,'Segoe UI',Arial}"
        '.wrap{max-width:1100px;margin:0 auto;padding:24px 20px 60px}'
        '.hero{background:linear-gradient(135deg,#0F2340,#0F2340 55%,#C5A880);color:#fff;border-radius:16px;padding:26px 30px;margin-bottom:16px}'
        '.hero .eyebrow{text-transform:uppercase;letter-spacing:.16em;font-size:11.5px;font-weight:700;opacity:.85;margin:0 0 6px}'
        '.hero h1{margin:0 0 6px;font-size:24px} .hero p{margin:0;opacity:.95;max-width:80ch}'
        'h2{margin:1.1rem 0 .4rem;font-size:16px}'
        '.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:18px 0}'
        '.kpi{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px 16px}'
        '.kpi b{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--muted)}'
        '.kpi span{font-size:1.6rem;font-weight:800;color:var(--ink)}'
        '.card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin:16px 0}'
        '.chead{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}'
        '.chead h3{margin:0;font-size:16px;color:var(--navy)}'
        '.card h3{color:var(--navy)}'
        'table{border-collapse:collapse;width:100%;font-size:.86rem}'
        'th,td{border:1px solid var(--line);padding:7px 10px;text-align:left} th{background:#F4F6F9}'
        'a{color:var(--navy)}'
        '@media(max-width:760px){.kpis{grid-template-columns:repeat(2,1fr)}}'
        + _NAV_CSS +
        '</style></head><body>'
        + _hdr() + '<div class="ik-layout">' + _nav("uc2") + '<main class="ik-main">'
        '<div class="kpis">' + cards + '</div>'
        '<section class="card">'
        + rows(alerts, ["no_reman","depot","warganegara","alert_tier","hari_berbaki","risk_label"]) + '</section>'
        '<section class="card">'
        + rows(work, ["no_reman","depot","risk_score","risk_label","recommended_action"]) + '</section>'
        '<section class="card">'
        + (forecast_html or "<p>No history.</p>") + '</section>'
        '<p><a href="/api/engine/summary">summary.json</a> · '
        '<a href="/api/engine/alerts">alerts.json</a> · '
        '<a href="/api/engine/worklist">worklist.json</a> · '
        '<a href="/api/engine/forecast">forecast.json</a> · '
        '<a href="/api/engine/report">report.json</a></p>'
        '</main></div>' + _NAV_JS + '</body></html>'
    )
    return Response(html, mimetype="text/html")


# ---------------------------------------------------------------------------
# UC-3 interactive dashboard
# ---------------------------------------------------------------------------
_UC3_CSS = """
 :root{--ink:#1b2a3d;--muted:#6b7a90;--line:#e4e9f0;--bg:#F4F6F9;--brand:#0F2340;--brand2:#C5A880;}
 *{box-sizing:border-box;}
 body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 'Inter','Plus Jakarta Sans',-apple-system,'Segoe UI',Arial,sans-serif;}
 .wrap-page{max-width:1100px;margin:0 auto;padding:28px 20px 60px;}
 header.hero{background:linear-gradient(135deg,#0F2340,#0F2340 55%,#C5A880);color:#fff;border-radius:16px;padding:26px 30px;}
 header.hero h1{margin:0 0 6px;font-size:24px;}
 .eyebrow{text-transform:uppercase;letter-spacing:.16em;font-size:11.5px;font-weight:700;opacity:.85;margin:0 0 6px;}
 header.hero p{margin:0;opacity:.95;max-width:80ch;}
 header.hero a{color:#F4EFE6;}
 .brandrow{display:flex;align-items:center;gap:16px;margin-bottom:10px;}
 .uc3-logo{height:52px;width:auto;background:#fff;border-radius:10px;padding:6px 10px;box-shadow:0 3px 10px rgba(0,0,0,.18);}
 .crest{width:46px;height:46px;border-radius:10px;background:#fff;color:#0F2340;font-weight:800;display:flex;align-items:center;justify-content:center;font-size:18px;}
 .controls{display:flex;flex-wrap:wrap;gap:14px;align-items:center;margin:16px 0;background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 16px;}
 .controls label{font-size:11.5px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.5px;display:flex;align-items:center;gap:8px;}
 .controls select,.controls input[type=date]{border:1px solid var(--line);border-radius:9px;padding:8px 10px;font:inherit;font-size:13px;background:#ffffff;color:var(--ink);}
 .controls .chk{text-transform:none;letter-spacing:0;font-size:13px;}
 .cbtn{border:1px solid var(--brand);background:var(--brand);color:#fff;border-radius:9px;padding:8px 14px;font-weight:700;font-size:13px;cursor:pointer;}
 .cbtn-ghost{background:#fff;color:var(--brand);}
 .cbtn:hover{background:#16304f;}
 .stat{margin-left:auto;font-size:12px;color:var(--muted);}
 .kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:18px 0;}
 .kpi{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px 16px;cursor:pointer;transition:box-shadow .15s ease,transform .15s ease;}
 .kpi:hover{box-shadow:0 6px 18px rgba(18,32,58,.12);transform:translateY(-1px);}
 .kpi b{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--muted);}
 .kpi span{font-size:1.8rem;font-weight:800;color:#1b2a3d;}
 .kpi span.unit,.cstats span.unit,.unit{font-size:.5em;font-weight:400;color:var(--muted);}
 .card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin:16px 0;}
 .chead{display:flex;justify-content:space-between;align-items:center;} .chead h3{margin:0;}
 .badge{background:#F4EFE6;color:var(--brand);border-radius:999px;padding:3px 12px;font-size:.72rem;font-weight:700;}
 .cstats{display:flex;gap:26px;margin:10px 0 4px;} .cstats b{display:block;font-size:10.5px;text-transform:uppercase;color:var(--muted);letter-spacing:.5px;} .cstats span{font-size:1.3rem;font-weight:800;}
 .ftab{width:100%;border-collapse:collapse;font-size:.82rem;margin-top:12px;} .ftab th,.ftab td{border:1px solid var(--line);padding:5px 8px;text-align:left;} .ftab th{background:#F4F6F9;font-size:11px;text-transform:uppercase;letter-spacing:.4px;color:var(--muted);} .ftab td.n{text-align:right;}
 .wrap{position:relative;height:280px;}
 table{width:100%;border-collapse:collapse;font-size:.86rem;} th,td{border:1px solid var(--line);padding:7px 10px;text-align:left;} th{background:#F4F6F9;}
 td.n{text-align:right;font-variant-numeric:tabular-nums;}
 .bar{position:relative;height:12px;background:#eef1f6;border-radius:99px;overflow:hidden;min-width:120px;} .bar span{position:absolute;inset:0 auto 0 0;background:linear-gradient(90deg,#2f7d5b,#C5A880);border-radius:99px;}
 .links a{color:var(--brand);margin-right:14px;}
 @media(max-width:760px){.kpis{grid-template-columns:repeat(2,1fr);}}
"""

_UC3_JS = """(function(){
  var PAL=["#C5A880","#C5A880","#b09563","#C5A880","#b8860b","#C5A880"];
  var state={horizon:__H__,depot:"ALL",band:true,from:"",to:"",data:{depots:[],capacity:[],warnings:[],total_headcount:0},charts:{}};
  function $(id){return document.getElementById(id);}
  function esc(s){return String(s==null?"":s).replace(/[&<>]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;"}[c];});}
  function num(n){return (n==null||n==="")?"-":Number(n).toLocaleString("en-MY");}
  function num0(n){return (n==null)?"-":Number(Math.round(n)).toLocaleString("en-MY");}
  function r1(n){return Math.round(n*10)/10;}
  function selection(){var ds=state.data.depots||[];return state.depot==="ALL"?ds.filter(function(d){return d.depot!=="SEMUA";}):ds.filter(function(d){return d.depot===state.depot;});}
  function tile(l,v,u){return '<div class="kpi"><b>'+esc(l)+'</b><span>'+esc(v)+(u?' <span class="unit">'+esc(u)+'</span>':'')+'</span></div>';}
  function renderKpis(){var sel=selection(),data=state.data;var nxt=sel.reduce(function(s,d){return s+(d.next_week||0);},0);var tot=sel.reduce(function(s,d){return s+(d.total_horizon||0);},0);var hz=(sel[0]&&sel[0].forecast)?sel[0].forecast.length:state.horizon;var cap=(data.capacity||[]).filter(function(c){return state.depot==="ALL"||c.depot===state.depot;});var head=cap.reduce(function(s,c){return s+c.headcount;},0);$("kpis").innerHTML=tile("Depot diramal",sel.length)+tile("Unjuran kemasukan minggu hadapan",num0(nxt),"orang")+tile("Unjuran bulan hadapan",num0(tot),"orang")+tile("Jumlah tahanan di depot",num0(head),"orang");Array.prototype.forEach.call(document.querySelectorAll("#kpis .kpi"),function(el){el.title="Klik untuk tukar depot";el.addEventListener("click",cycleDepot);});}
  function renderCapacity(){var data=state.data;var rows=(data.capacity||[]).filter(function(c){return state.depot==="ALL"||c.depot===state.depot;});$("capBody").innerHTML=rows.length?rows.map(function(c){var pct=c.pct==null?null:Math.round(c.pct*100);var col=(pct!=null&&c.pct>=0.9)?"#a63a3a":"linear-gradient(90deg,#2f7d5b,#C5A880)";var act=(state.depot==="ALL"?" title='Klik untuk tapis depot ini'":"");var capTxt=c.capacity==null?'-':(c.capacity+' <span class="unit">orang</span>');var pctTxt=pct==null?'-':(pct+'%');var barW=pct==null?0:Math.min(pct,100);return '<tr class="crow" data-depot="'+esc(c.depot)+'"'+act+'><td>'+esc(c.display)+'</td><td class="n">'+c.headcount+' <span class="unit">orang</span></td><td class="n">'+capTxt+'</td><td><div class="bar"><span style="width:'+barW+'%;background:'+col+'"></span></div></td><td class="n">'+pctTxt+'</td></tr>';}).join(""):'<tr><td colspan="5">Tiada data kapasiti.</td></tr>';var warn=(data.warnings||[]).filter(function(w){return state.depot==="ALL"||w.depot===state.depot;});$("capBadge").textContent=warn.length+" amaran kapasiti";var meta=$("capMeta");if(meta){var src=data.capacity_source||(rows[0]&&rows[0].source)||"-";var st=data.capacity_status||(rows[0]&&rows[0].status)||"-";meta.textContent="Sumber kapasiti: "+src+" \u00b7 status: "+st;}Array.prototype.forEach.call(document.querySelectorAll("#capBody tr[data-depot]"),function(tr){tr.addEventListener("click",function(){state.depot=tr.getAttribute("data-depot");$("fDepot").value=state.depot;renderAll();});});}
  function renderCards(){var host=$("cards");var list=state.depot==="ALL"?(state.data.depots||[]):(state.data.depots||[]).filter(function(d){return d.depot===state.depot;});Object.keys(state.charts).forEach(function(k){try{state.charts[k].destroy();}catch(e){}});state.charts={};if(!list.length){host.innerHTML='<section class="card">Tiada sejarah mencukupi untuk unjuran.</section>';return;}host.innerHTML=list.map(function(d){return '<section class="card"><div class="cstats"><div><b>Minggu hadapan</b><span>'+num0(d.next_week)+' <span class="unit">orang</span></span></div></div><div class="wrap"><canvas id="c_'+esc(d.depot)+'"></canvas></div></section><section class="card"><div class="cstats"><div><b>Unjuran bulan hadapan</b><span>'+num0(d.total_horizon)+' <span class="unit">orang</span></span></div></div><div class="wrap"><canvas id="m_'+esc(d.depot)+'"></canvas></div></section>';}).join("");if(typeof Chart==="undefined")return;list.forEach(function(d,i){var el=$("c_"+d.depot);if(el)state.charts[d.depot]=buildChart(el,d,i);var el2=$("m_"+d.depot);if(el2)state.charts["m_"+d.depot]=buildMonthlyChart(el2,d,i);});}
  function buildChart(el,d,i){var hist=d.history||[],fc=(d.forecast||[]).slice(0,1);var labels=hist.map(function(h){return h.week.slice(5);}).concat(fc.map(function(f){return f.week.slice(5);}));var hl=hist.length,fl=fc.length;var actual=hist.map(function(h){return h.n;}).concat(new Array(fl).fill(null));var pred=new Array(hl).fill(null);if(hl)pred[hl-1]=hist[hl-1].n;fc.forEach(function(f){pred.push(f.yhat);});var sets=[{label:"Sebenar",data:actual,borderColor:"#1b2a3d",backgroundColor:"transparent",tension:.3,borderWidth:2,pointRadius:2},{label:"Unjuran",data:pred,borderColor:PAL[i%PAL.length],backgroundColor:"transparent",borderDash:[6,4],tension:.3,borderWidth:2.5,pointRadius:3}];return new Chart(el.getContext("2d"),{type:"line",data:{labels:labels,datasets:sets},options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},plugins:{legend:{position:"bottom",labels:{boxWidth:12}},tooltip:{callbacks:{label:function(c){var v=c.parsed.y;return c.dataset.label+": "+(v==null?"-":Math.round(v)+" orang");}}}},scales:{y:{beginAtZero:true,ticks:{precision:0},grid:{color:"#EEF3FA"}},x:{grid:{display:false}}}}});}
  function renderAll(){renderKpis();renderCapacity();renderCards();}
  function depotOptions(){var ds=(state.data.depots||[]).filter(function(d){return d.depot!=="SEMUA";});var s=$("fDepot");s.innerHTML='<option value="ALL">Semua depot</option>'+ds.map(function(d){return '<option value="'+esc(d.depot)+'">'+esc(d.display||d.depot)+'</option>';}).join("");s.value=state.depot;}
  function depotKeys(){return ["ALL"].concat((state.data.depots||[]).filter(function(d){return d.depot!=="SEMUA";}).map(function(d){return d.depot;}));}
  function cycleDepot(){var k=depotKeys();var i=k.indexOf(state.depot);state.depot=k[(i+1)%k.length];var s=$("fDepot");if(s)s.value=state.depot;renderAll();}
  function ftab(d){var rows=(d.forecast||[]).map(function(f){return '<tr><td>'+esc(f.week)+'</td><td class="n">'+num0(f.yhat)+' <span class="unit">orang</span></td></tr>';}).join("");return '<table class="ftab"><thead><tr><th>Minggu</th><th class="n">Unjuran</th></tr></thead><tbody>'+(rows||'<tr><td colspan="2">-</td></tr>')+'</tbody></table>';}
  function buildMonthlyChart(el,d,i){var MN=["Jan","Feb","Mac","Apr","Mei","Jun","Jul","Ogo","Sep","Okt","Nov","Dis"];var yr=((d.monthly&&d.monthly.length)?d.monthly[d.monthly.length-1].month.slice(0,4):((d.forecast&&d.forecast.length)?d.forecast[0].week.slice(0,4):"2026"));var labels=MN.map(function(m){return m;});var act=new Array(12).fill(null);(d.monthly||[]).forEach(function(x){var mi=parseInt(x.month.slice(5,7),10)-1;if(mi>=0&&mi<12)act[mi]=x.n;});var bym={};(d.forecast||[]).forEach(function(f){var k=f.week.slice(0,7);bym[k]=(bym[k]||0)+f.yhat;});var fc=new Array(12).fill(null);Object.keys(bym).forEach(function(k){var mi=parseInt(k.slice(5,7),10)-1;if(mi>=0&&mi<12)fc[mi]=Math.round(bym[k]);});return new Chart(el.getContext("2d"),{type:"line",data:{labels:labels,datasets:[{label:"Sebenar",data:act,borderColor:"#1b2a3d",backgroundColor:"transparent",tension:.3,borderWidth:2,pointRadius:2,spanGaps:true},{label:"Unjuran",data:fc,borderColor:PAL[i%PAL.length],backgroundColor:"transparent",borderDash:[6,4],tension:.3,borderWidth:2.5,pointRadius:3,spanGaps:true}]},options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{position:"bottom",labels:{boxWidth:12}},tooltip:{callbacks:{label:function(c){return c.dataset.label+": "+(c.parsed.y==null?"-":c.parsed.y+" orang");}}}},scales:{y:{beginAtZero:true,ticks:{precision:0},grid:{color:"#EEF3FA"}},x:{grid:{display:false}}}}});}
  function recIso(v){var s=String(v==null?"":v).trim();if(!s)return "";var m=s.match(/^([0-9]{1,2})[.\\/-]([0-9]{1,2})[.\\/-]([0-9]{4})$/);if(m)return m[3]+"-"+("0"+m[2]).slice(-2)+"-"+("0"+m[1]).slice(-2);m=s.match(/^([0-9]{4})[.\\/-]([0-9]{1,2})[.\\/-]([0-9]{1,2})/);if(m)return m[1]+"-"+("0"+m[2]).slice(-2)+"-"+("0"+m[3]).slice(-2);return "";}
  function fetchData(){var st=$("status");var all=(window.IKAWAL_AI&&window.IKAWAL_AI.readRecords())||null;if(!all||!all.length){state.data={depots:[],capacity:[],warnings:[],total_headcount:0};depotOptions();renderAll();if(st)st.textContent="Tiada data browser \\u2014 buka Dashboard & muat naik fail";return;}var range=(state.from||state.to);var recs=all;if(range){recs=all.filter(function(r){var d=recIso(r.tarikh_masuk||r.tarikhMasuk);if(!d)return false;if(state.from&&d<state.from)return false;if(state.to&&d>state.to)return false;return true;});}if(!recs.length){var full0=window.IKAWAL_AI.forecastDashboard(all);state.data={depots:[],capacity:full0.capacity,warnings:full0.warnings,capacity_source:full0.capacity_source,capacity_status:full0.capacity_status,total_headcount:full0.total_headcount};depotOptions();renderAll();if(st)st.textContent="Tiada rekod dalam tempoh dipilih";return;}var data=window.IKAWAL_AI.forecastDashboard(recs);if(range){var full=window.IKAWAL_AI.forecastDashboard(all);data.capacity=full.capacity;data.warnings=full.warnings;data.capacity_source=full.capacity_source;data.capacity_status=full.capacity_status;data.total_headcount=full.total_headcount;}state.data=data;if(st)st.textContent="dikemas kini "+new Date().toLocaleTimeString("en-MY");depotOptions();renderAll();}
  // exportCsv() dibuang (tidak digunakan).
  $("fDepot").addEventListener("change",function(e){state.depot=e.target.value;renderAll();});
  $("fFrom").addEventListener("change",function(e){state.from=e.target.value||"";fetchData();});
  $("fTo").addEventListener("change",function(e){state.to=e.target.value||"";fetchData();});
  $("btnReload").addEventListener("click",fetchData);
  $("btnReset").addEventListener("click",function(){state.depot="ALL";state.from="";state.to="";state.band=true;$("fDepot").value="ALL";$("fFrom").value="";$("fTo").value="";renderAll();fetchData();});
  depotOptions();fetchData();
})();"""


@engine_bp.get("/uc3")
def uc3_page():
    """UC-3 dashboard: depot forecasting.

    The engines run in the browser from the data loaded by the Dashboard
    (localStorage), so this page no longer reads SQLite or embeds server data.
    """
    js = _UC3_JS.replace("__H__", "4")
    body = (
        '<!DOCTYPE html><html lang="ms"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>DepotCast \u00b7 Unjuran Kemasukan Tahanan \u2014 IKAWAL</title>'
        '<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>'
        '<script src="/static/ai_engine.js"></script>'
        '<style>' + _UC3_CSS + _NAV_CSS + '</style></head><body>' + _hdr() + '<div class="ik-layout">' + _nav("uc3") + '<main class="ik-main"><div class="wrap-page">'
        '<div class="controls">'
        '<label>Depot <select id="fDepot"></select></label>'
        '<label>TEMPOH <input type="date" id="fFrom"> &ndash; <input type="date" id="fTo"></label>'
        '<button class="cbtn" id="btnReload">\U0001F50D CARIAN</button>'
        '<button class="cbtn cbtn-ghost" id="btnReset">\u21ba RESET</button>'
        '<span class="stat" id="status"></span></div>'
        '<div id="kpis" class="kpis"></div>'
        '<section class="card"><span class="badge" id="capBadge">\u2014</span>'
        '<table><thead><tr><th>Depot</th><th class="n">Jumlah Tahanan</th><th class="n">Kapasiti</th>'
        '<th>Penggunaan</th><th class="n">%</th></tr></thead><tbody id="capBody"></tbody></table>'
        '<div class="stat" id="capMeta" style="margin-top:8px"></div></section>'
        '<div id="cards"></div>'
        '</div>'
        '<script>' + js + '</script>'
        + '</main></div>' + _NAV_JS + '</body></html>'
    )
    return Response(body, mimetype="text/html")


def _esc(value) -> str:
    import html as _html

    return _html.escape(str(value if value is not None else ""))
