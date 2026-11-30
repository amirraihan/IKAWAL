"""Flask blueprint exposing the SmartDepot engines on top of the Iringkawal app.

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
            "risk_score", "risk_label", "risk_reasons", "recommended_action")
    return jsonify([{k: r.get(k) for k in keep} for r in data])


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

    html = f"""<!DOCTYPE html><html lang="ms"><head><meta charset="utf-8">
<title>SmartDepot Engines</title>
<style>
 body{{font:14px/1.5 system-ui,Segoe UI,Arial;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#12203a}}
 h1{{margin:0 0 .2rem}} .sub{{color:#5a6b86;margin-bottom:1.2rem}}
 .kpis{{display:flex;flex-wrap:wrap;gap:10px;margin:1rem 0}}
 .kpi{{border:1px solid #d9e0ec;border-radius:10px;padding:10px 14px;min-width:120px}}
 .kpi b{{display:block;font-size:11px;text-transform:uppercase;color:#5a6b86}}
 .kpi span{{font-size:20px;font-weight:700}}
 table{{border-collapse:collapse;width:100%;margin:.4rem 0 1.2rem}}
 th,td{{border:1px solid #d9e0ec;padding:6px 8px;text-align:left}} th{{background:#eef3fa}}
 a{{color:#1b4d8f}}
</style></head><body>
<h1>SmartDepot Engines</h1>
<div class="sub">UC-2 reman + risk + decision · UC-3 forecast · UC-4 report — reading the Iringkawal database.
 Advisory only; officers decide. <a href="/">← back to dashboard</a> · <a href="/uc3">Ramalan Tahanan →</a></div>
<div class="kpis">{cards}</div>
<h2>Alerts (E5)</h2>{rows(alerts, ["no_reman","depot","warganegara","alert_tier","hari_berbaki","risk_label"])}
<h2>Priority worklist (E6/E7)</h2>{rows(work, ["no_reman","depot","risk_score","risk_label","recommended_action"])}
<h2>Forecast (E8)</h2>{forecast_html or "<p>No history.</p>"}
<p><a href="/api/engine/summary">summary.json</a> ·
<a href="/api/engine/alerts">alerts.json</a> ·
<a href="/api/engine/worklist">worklist.json</a> ·
<a href="/api/engine/forecast">forecast.json</a> ·
<a href="/api/engine/report">report.json</a></p>
</body></html>"""
    return Response(html, mimetype="text/html")


# ---------------------------------------------------------------------------
# UC-3 interactive dashboard
# ---------------------------------------------------------------------------
_UC3_CSS = """
 :root{--ink:#12203a;--muted:#5a6b86;--line:#d9e0ec;--bg:#f4f7fc;--brand:#1b4d8f;--brand2:#2f7dc4;}
 *{box-sizing:border-box;}
 body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 "Segoe UI",system-ui,Arial,sans-serif;}
 .wrap-page{max-width:1100px;margin:0 auto;padding:28px 20px 60px;}
 header.hero{background:linear-gradient(135deg,#17335c,#1b4d8f 55%,#2f7dc4);color:#fff;border-radius:16px;padding:26px 30px;}
 header.hero h1{margin:0 0 6px;font-size:24px;}
 .eyebrow{text-transform:uppercase;letter-spacing:.16em;font-size:11.5px;font-weight:700;opacity:.85;margin:0 0 6px;}
 header.hero p{margin:0;opacity:.95;max-width:80ch;}
 header.hero a{color:#dbe9ff;}
 .brandrow{display:flex;align-items:center;gap:16px;margin-bottom:10px;}
 .uc3-logo{height:52px;width:auto;background:#fff;border-radius:10px;padding:6px 10px;box-shadow:0 3px 10px rgba(0,0,0,.18);}
 .crest{width:46px;height:46px;border-radius:10px;background:#fff;color:#17335c;font-weight:800;display:flex;align-items:center;justify-content:center;font-size:18px;}
 .controls{display:flex;flex-wrap:wrap;gap:14px;align-items:center;margin:16px 0;background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 16px;}
 .controls label{font-size:11.5px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.5px;display:flex;align-items:center;gap:8px;}
 .controls select,.controls input[type=date]{border:1px solid var(--line);border-radius:9px;padding:8px 10px;font:inherit;font-size:13px;background:#fbfdff;color:var(--ink);}
 .controls .chk{text-transform:none;letter-spacing:0;font-size:13px;}
 .cbtn{border:1px solid var(--brand);background:var(--brand);color:#fff;border-radius:9px;padding:8px 14px;font-weight:700;font-size:13px;cursor:pointer;}
 .cbtn-ghost{background:#fff;color:var(--brand);}
 .cbtn:hover{background:#16407a;}
 .stat{margin-left:auto;font-size:12px;color:var(--muted);}
 .kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:18px 0;}
 .kpi{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px 16px;cursor:pointer;transition:box-shadow .15s ease,transform .15s ease;}
 .kpi:hover{box-shadow:0 6px 18px rgba(18,32,58,.12);transform:translateY(-1px);}
 .kpi b{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--muted);}
 .kpi span{font-size:1.8rem;font-weight:800;color:#12203a;}
 .kpi span.unit,.cstats span.unit,.unit{font-size:.5em;font-weight:400;color:var(--muted);}
 .card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin:16px 0;}
 .chead{display:flex;justify-content:space-between;align-items:center;} .chead h3{margin:0;}
 .badge{background:#e8f0fb;color:var(--brand);border-radius:999px;padding:3px 12px;font-size:.72rem;font-weight:700;}
 .cstats{display:flex;gap:26px;margin:10px 0 4px;} .cstats b{display:block;font-size:10.5px;text-transform:uppercase;color:var(--muted);letter-spacing:.5px;} .cstats span{font-size:1.3rem;font-weight:800;}
 .ftab{width:100%;border-collapse:collapse;font-size:.82rem;margin-top:12px;} .ftab th,.ftab td{border:1px solid var(--line);padding:5px 8px;text-align:left;} .ftab th{background:#eef3fa;font-size:11px;text-transform:uppercase;letter-spacing:.4px;color:var(--muted);} .ftab td.n{text-align:right;}
 .wrap{position:relative;height:280px;}
 table{width:100%;border-collapse:collapse;font-size:.86rem;} th,td{border:1px solid var(--line);padding:7px 10px;text-align:left;} th{background:#eef3fa;}
 td.n{text-align:right;font-variant-numeric:tabular-nums;}
 .bar{position:relative;height:12px;background:#eaf0f8;border-radius:99px;overflow:hidden;min-width:120px;} .bar span{position:absolute;inset:0 auto 0 0;background:linear-gradient(90deg,#0d7a5f,#14c8b6);border-radius:99px;}
 .links a{color:var(--brand);margin-right:14px;}
 @media(max-width:760px){.kpis{grid-template-columns:repeat(2,1fr);}}
"""

_UC3_JS = """(function(){
  var PAL=["#1D6FE0","#0FB5A6","#2E86FF","#14C8B6","#F59E0B","#8B5CF6"];
  var state={horizon:__H__,depot:"ALL",band:true,from:"",to:"",data:DATA,charts:{}};
  function $(id){return document.getElementById(id);}
  function esc(s){return String(s==null?"":s).replace(/[&<>]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;"}[c];});}
  function num(n){return (n==null||n==="")?"-":Number(n).toLocaleString("en-MY");}
  function num0(n){return (n==null)?"-":Number(Math.round(n)).toLocaleString("en-MY");}
  function r1(n){return Math.round(n*10)/10;}
  function selection(){var ds=state.data.depots||[];return state.depot==="ALL"?ds.filter(function(d){return d.depot!=="SEMUA";}):ds.filter(function(d){return d.depot===state.depot;});}
  function tile(l,v,u){return '<div class="kpi"><b>'+esc(l)+'</b><span>'+esc(v)+(u?' <span class="unit">'+esc(u)+'</span>':'')+'</span></div>';}
  function renderKpis(){var sel=selection(),data=state.data;var nxt=sel.reduce(function(s,d){return s+(d.next_week||0);},0);var tot=sel.reduce(function(s,d){return s+(d.total_horizon||0);},0);var hz=(sel[0]&&sel[0].forecast)?sel[0].forecast.length:state.horizon;var cap=(data.capacity||[]).filter(function(c){return state.depot==="ALL"||c.depot===state.depot;});var head=cap.reduce(function(s,c){return s+c.headcount;},0);$("kpis").innerHTML=tile("Depot diramal",sel.length)+tile("Jangkaan kemasukan minggu hadapan",num0(nxt),"orang")+tile("Jangkaan bulan hadapan",num0(tot),"orang")+tile("Jumlah tahanan di depot",num0(head),"orang");Array.prototype.forEach.call(document.querySelectorAll("#kpis .kpi"),function(el){el.title="Klik untuk tukar depot (Semua / DIKK / DIP)";el.addEventListener("click",cycleDepot);});}
  function renderCapacity(){var data=state.data;var rows=(data.capacity||[]).filter(function(c){return state.depot==="ALL"||c.depot===state.depot;});$("capBody").innerHTML=rows.length?rows.map(function(c){var pct=Math.round(c.pct*100);var col=c.pct>=0.9?"#E5484D":"linear-gradient(90deg,#0d7a5f,#14c8b6)";var act=(state.depot==="ALL"?" title='Klik untuk tapis depot ini'":"");return '<tr class="crow" data-depot="'+esc(c.depot)+'"'+act+'><td>'+esc(c.display)+'</td><td class="n">'+c.headcount+' <span class="unit">orang</span></td><td class="n">'+c.capacity+' <span class="unit">orang</span></td><td><div class="bar"><span style="width:'+Math.min(pct,100)+'%;background:'+col+'"></span></div></td><td class="n">'+pct+'%</td></tr>';}).join(""):'<tr><td colspan="5">Tiada data kapasiti.</td></tr>';var warn=(data.warnings||[]).filter(function(w){return state.depot==="ALL"||w.depot===state.depot;});$("capBadge").textContent=warn.length+" amaran kapasiti";Array.prototype.forEach.call(document.querySelectorAll("#capBody tr[data-depot]"),function(tr){tr.addEventListener("click",function(){state.depot=tr.getAttribute("data-depot");$("fDepot").value=state.depot;renderAll();});});}
  function renderCards(){var host=$("cards");var list=state.depot==="ALL"?(state.data.depots||[]):(state.data.depots||[]).filter(function(d){return d.depot===state.depot;});Object.keys(state.charts).forEach(function(k){try{state.charts[k].destroy();}catch(e){}});state.charts={};if(!list.length){host.innerHTML='<section class="card">Tiada sejarah mencukupi untuk ramalan.</section>';return;}host.innerHTML=list.map(function(d){return '<section class="card"><div class="chead"><h3>'+esc(d.display)+'</h3></div><div class="cstats"><div><b>Minggu hadapan</b><span>'+num0(d.next_week)+' <span class="unit">orang</span></span></div></div><div class="wrap"><canvas id="c_'+esc(d.depot)+'"></canvas></div></section><section class="card"><div class="chead"><h3>'+esc(d.display)+'</h3></div><div class="cstats"><div><b>Jangkaan bulan hadapan</b><span>'+num0(d.total_horizon)+' <span class="unit">orang</span></span></div></div><div class="wrap"><canvas id="m_'+esc(d.depot)+'"></canvas></div></section>';}).join("");if(typeof Chart==="undefined")return;list.forEach(function(d,i){var el=$("c_"+d.depot);if(el)state.charts[d.depot]=buildChart(el,d,i);var el2=$("m_"+d.depot);if(el2)state.charts["m_"+d.depot]=buildMonthlyChart(el2,d,i);});}
  function buildChart(el,d,i){var hist=d.history||[],fc=d.forecast||[];var labels=hist.map(function(h){return h.week.slice(5);}).concat(fc.map(function(f){return f.week.slice(5);}));var hl=hist.length,fl=fc.length;var actual=hist.map(function(h){return h.n;}).concat(new Array(fl).fill(null));var pred=new Array(hl).fill(null);if(hl)pred[hl-1]=hist[hl-1].n;fc.forEach(function(f){pred.push(f.yhat);});var sets=[{label:"Sebenar",data:actual,borderColor:"#12203a",backgroundColor:"transparent",tension:.3,borderWidth:2,pointRadius:2},{label:"Ramalan",data:pred,borderColor:PAL[i%PAL.length],backgroundColor:"transparent",borderDash:[6,4],tension:.3,borderWidth:2.5,pointRadius:3}];return new Chart(el.getContext("2d"),{type:"line",data:{labels:labels,datasets:sets},options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},plugins:{legend:{position:"bottom",labels:{boxWidth:12}},tooltip:{callbacks:{label:function(c){var v=c.parsed.y;return c.dataset.label+": "+(v==null?"-":Math.round(v)+" orang");}}}},scales:{y:{beginAtZero:true,ticks:{precision:0},grid:{color:"#EEF3FA"}},x:{grid:{display:false}}}}});}
  function renderAll(){renderKpis();renderCapacity();renderCards();}
  function depotOptions(){var ds=(state.data.depots||[]).filter(function(d){return d.depot!=="SEMUA";});var s=$("fDepot");s.innerHTML='<option value="ALL">Semua depot</option>'+ds.map(function(d){return '<option value="'+esc(d.depot)+'">'+esc(d.display||d.depot)+'</option>';}).join("");s.value=state.depot;}
  function depotKeys(){return ["ALL"].concat((state.data.depots||[]).filter(function(d){return d.depot!=="SEMUA";}).map(function(d){return d.depot;}));}
  function cycleDepot(){var k=depotKeys();var i=k.indexOf(state.depot);state.depot=k[(i+1)%k.length];var s=$("fDepot");if(s)s.value=state.depot;renderAll();}
  function ftab(d){var rows=(d.forecast||[]).map(function(f){return '<tr><td>'+esc(f.week)+'</td><td class="n">'+num0(f.yhat)+' <span class="unit">orang</span></td></tr>';}).join("");return '<table class="ftab"><thead><tr><th>Minggu</th><th class="n">Jangkaan</th></tr></thead><tbody>'+(rows||'<tr><td colspan="2">-</td></tr>')+'</tbody></table>';}
  function buildMonthlyChart(el,d,i){var MN=["Jan","Feb","Mac","Apr","Mei","Jun","Jul","Ogo","Sep","Okt","Nov","Dis"];var yr=((d.monthly&&d.monthly.length)?d.monthly[d.monthly.length-1].month.slice(0,4):((d.forecast&&d.forecast.length)?d.forecast[0].week.slice(0,4):"2026"));var labels=MN.map(function(m){return m+" "+yr;});var act=new Array(12).fill(null);(d.monthly||[]).forEach(function(x){var mi=parseInt(x.month.slice(5,7),10)-1;if(mi>=0&&mi<12)act[mi]=x.n;});var bym={};(d.forecast||[]).forEach(function(f){var k=f.week.slice(0,7);bym[k]=(bym[k]||0)+f.yhat;});var fc=new Array(12).fill(null);Object.keys(bym).forEach(function(k){var mi=parseInt(k.slice(5,7),10)-1;if(mi>=0&&mi<12)fc[mi]=Math.round(bym[k]);});return new Chart(el.getContext("2d"),{type:"line",data:{labels:labels,datasets:[{label:"Sebenar",data:act,borderColor:"#12203a",backgroundColor:"transparent",tension:.3,borderWidth:2,pointRadius:2,spanGaps:true},{label:"Jangkaan",data:fc,borderColor:PAL[i%PAL.length],backgroundColor:"transparent",borderDash:[6,4],tension:.3,borderWidth:2.5,pointRadius:3,spanGaps:true}]},options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{position:"bottom",labels:{boxWidth:12}},tooltip:{callbacks:{label:function(c){return c.dataset.label+": "+(c.parsed.y==null?"-":c.parsed.y+" orang");}}}},scales:{y:{beginAtZero:true,ticks:{precision:0},grid:{color:"#EEF3FA"}},x:{grid:{display:false}}}}});}
  function fetchData(){var st=$("status");if(st)st.textContent="memuat\\u2026";fetch("/api/engine/forecast/dashboard?horizon="+state.horizon+(state.from?("&from="+encodeURIComponent(state.from)):"")+(state.to?("&to="+encodeURIComponent(state.to)):""),{headers:{Accept:"application/json"}}).then(function(r){if(r.status===401){location.href="/login";throw new Error("auth");}return r.json();}).then(function(j){state.data=j;if(st)st.textContent="dikemas kini "+new Date().toLocaleTimeString("en-MY");depotOptions();renderAll();}).catch(function(){if(st)st.textContent="ralat memuat";});}
  function exportCsv(){var rows=[["depot","week","yhat","yhat_lo","yhat_hi"]];(state.data.depots||[]).forEach(function(d){(d.forecast||[]).forEach(function(f){rows.push([d.depot,f.week,f.yhat,f.lo,f.hi]);});});var csv=rows.map(function(r){return r.join(",");}).join("\\n");var blob=new Blob([csv],{type:"text/csv;charset=utf-8"});var a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="uc3-ramalan"+(state.from?("-"+state.from):"")+(state.to?("_"+state.to):"")+".csv";document.body.appendChild(a);a.click();a.remove();}
  $("fDepot").addEventListener("change",function(e){state.depot=e.target.value;renderAll();});
  $("fFrom").addEventListener("change",function(e){state.from=e.target.value||"";fetchData();});
  $("fTo").addEventListener("change",function(e){state.to=e.target.value||"";fetchData();});
  $("btnReload").addEventListener("click",fetchData);
  $("btnCsv").addEventListener("click",exportCsv);
  $("btnReset").addEventListener("click",function(){state.depot="ALL";state.from="";state.to="";state.band=true;$("fDepot").value="ALL";$("fFrom").value="";$("fTo").value="";renderAll();fetchData();});
  depotOptions();renderAll();
})();"""


@engine_bp.get("/uc3")
def uc3_page():
    """UC-3 dashboard: interactive depot population / intake forecasting."""
    import json as _json

    data = bridge.forecast_dashboard(_db_path())
    depots = data.get("depots", [])
    payload = _json.dumps(data, ensure_ascii=False)
    init_h = len(depots[0]["forecast"]) if depots and depots[0].get("forecast") else 8

    js = _UC3_JS.replace("__H__", str(init_h))
    body = (
        '<!DOCTYPE html><html lang="ms"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>DepotCast \u00b7 Ramalan Kemasukan Tahanan \u2014 SmartDepot</title>'
        '<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>'
        '<style>' + _UC3_CSS + '</style></head><body><div class="wrap-page">'
        '<header class="hero"><div class="brandrow">'
        '<div><p class="eyebrow">DepotCast · Use case 3 \u00b7 E8 \u00b7 UC-3</p>'
        '<h1>Ramalan Kemasukan Tahanan</h1></div></div>'
        '<p>Unjuran kemasukan tahanan mingguan per depot (dan keseluruhan). Garis pepejal = sejarah sebenar; '
        'garis putus-putus = ramalan. Model dipilih automatik.'
        '<br><span class="links"><a href="/">\u2190 Dashboard</a><a href="/engine">Enjin (UC-2/3/4)</a>'
        '<a href="/api/engine/forecast/dashboard">JSON</a></span></p></header>'
        '<div class="controls">'
        '<label>Depot <select id="fDepot"></select></label>'
        '<label>TEMPOH <input type="date" id="fFrom"> &ndash; <input type="date" id="fTo"></label>'
        '<button class="cbtn" id="btnReload">\U0001F50D CARIAN</button>'
        '<button class="cbtn cbtn-ghost" id="btnReset">\u21ba RESET</button>'
        '<button class="cbtn" id="btnCsv" style="background:#0d7a5f;border-color:#0d7a5f">\u2b07 CSV</button>'
        '<span class="stat" id="status"></span></div>'
        '<div id="kpis" class="kpis"></div>'
        '<section class="card"><div class="chead"><h3>Kapasiti</h3>'
        '<span class="badge" id="capBadge">\u2014</span></div>'
        '<table><thead><tr><th>Depot</th><th class="n">Jumlah Tahanan</th><th class="n">Kapasiti</th>'
        '<th>Penggunaan</th><th class="n">%</th></tr></thead><tbody id="capBody"></tbody></table></section>'
        '<div id="cards"></div>'
        '<p style="color:var(--muted);font-size:12.5px">Dijana oleh enjin SmartDepot (E8). '
        'Semua output adalah nasihat; pegawai membuat keputusan.</p>'
        '</div>'
        '<script>var DATA = ' + payload + ';</script>'
        '<script>' + js + '</script>'
        '</body></html>'
    )
    return Response(body, mimetype="text/html")


def _esc(value) -> str:
    import html as _html

    return _html.escape(str(value if value is not None else ""))
