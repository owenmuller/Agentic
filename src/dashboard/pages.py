"""The dashboard's pages: server-rendered HTML, inline SVG, one small script
for chart hover. Every value is escaped; nothing on a page posts, links to
an action or loads anything from outside.

Each page function takes the ``Sources`` and the request's query (already
validated by ``dashboard.web``) and returns HTML.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
from html import escape, unescape
from typing import Any, Callable, Optional

from dashboard import digest as dg
from dashboard import actions, explain, investigations, svg, views

NAV = (("/", "Digest"), ("/guide", "Guide"), ("/experiments", "Experiments"), ("/home", "Home"),
       ("/report-card", "Report card"), ("/plan", "Plan"), ("/trades", "Trades"), ("/returns", "Returns"),
       ("/momentum", "Momentum"), ("/learning", "Learning"), ("/health", "Health"), ("/controls", "Controls"),
       ("/actions", "Actions"), ("/investigation", "Investigations"))
REFRESH_SECONDS = 180

#: secret shapes no page may carry, whatever a ledger holds (the web knows no
#: secret values: the feed scrubs those; this is the second net)
_SECRET_SHAPES = (
    re.compile(r"https://(?:discord(?:app)?\.com|canary\.discord\.com)/api/webhooks/\S+"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b[PA]K[A-Z0-9]{16,}\b"),
    re.compile(r"(?i)\b(?:bearer|token|secret|api[_-]?key|password|webhook)\s*[=:]\s*[^\s,;\"'<]{8,}"),
)

#: Direction A, calm cards (human ruling 2026-12-10, item 14), light by default
#: and the dark cockpit's colours when the phone or browser asks for dark.
#: Colour roles (item 15): green good, red bad, grey neutral; blue (--link) only
#: for links and progress. The chart series keep the dataviz palette: there
#: colour names a line, it never grades it.
CSS = """
:root{color-scheme:light;--surface-1:#fff;--page:#f4f4f2;--ink:#191919;--ink-2:#6b6b6b;--grid:#e6e6e3;--axis:#c2c2c2;
--ring:rgba(11,11,11,.08);--s1:#257de0;--s2:#f47230;--s3:#00b894;--s4:#f2a600;--s5:#ee7fac;--s6:#008a17;
--s7:#6a4ce2;--s8:#ec4647;--good:#0aac23;--good-ink:#006c10;--warn:#fbb315;--serious:#f18a59;--critical:#dc3c3d;
--bad-ink:#b42318;--neutral:#9c9c9c;--link:#257de0;--shadow:0 1px 2px rgba(0,0,0,.06)}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--surface-1:#17181a;--page:#0b0b0c;--ink:#efefef;
--ink-2:#9a9a9a;--grid:#2b2c2f;--axis:#474747;--ring:#2b2c2f;--s1:#338ced;--s2:#e76624;--s3:#00a888;
--s4:#d28e05;--s5:#e24d8b;--s6:#0aac23;--s7:#9887ef;--s8:#eb6263;--good:#2fbf4a;--good-ink:#53c556;
--critical:#eb6263;--bad-ink:#f97066;--neutral:#6f6f6f;--link:#338ced;--shadow:none}}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);
font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
header{position:sticky;top:0;z-index:5;background:var(--surface-1);border-bottom:1px solid var(--ring)}
.top{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:10px 16px;max-width:1100px;margin:0 auto}
.top h1{font-size:18px;margin:0}.fresh{font-size:12px;color:var(--ink-2);white-space:nowrap}
.fresh i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px;background:var(--neutral)}
.fresh i.live{background:var(--good)}.fresh i.stale{background:var(--critical)}
nav.tabs{display:flex;gap:2px;overflow-x:auto;padding:0 8px 6px;white-space:nowrap;max-width:1100px;margin:0 auto}
nav.tabs a{color:var(--ink-2);text-decoration:none;padding:6px 10px;border-radius:6px}
nav.tabs a.on{color:var(--ink);background:var(--page);font-weight:600}
nav.bottom{display:none}
nav.bottom a{position:relative;display:flex;flex-direction:column;align-items:center;gap:2px;font-size:11px;
color:var(--ink-2);text-decoration:none;min-width:64px;padding:2px 0}nav.bottom a.on{color:var(--ink);font-weight:600}
nav.bottom svg{width:24px;height:24px;stroke:currentColor;fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
nav.bottom .n{position:absolute;top:-3px;left:calc(50% + 6px);background:var(--critical);color:#fff;border-radius:9px;
font-size:10px;line-height:16px;padding:0 5px;font-weight:600}
@media (max-width:700px){nav.tabs{display:none}body{padding-bottom:76px}
nav.bottom{display:flex;position:fixed;bottom:0;left:0;right:0;z-index:6;background:var(--surface-1);
border-top:1px solid var(--ring);justify-content:space-around;padding:6px 0 calc(8px + env(safe-area-inset-bottom))}}
#ptr{height:0;overflow:hidden;display:flex;align-items:flex-end;justify-content:center;font-size:12px;color:var(--ink-2)}
main{max-width:1100px;margin:0 auto;padding:12px}
h1{font-size:20px;margin:8px 0}h2{font-size:16px;margin:18px 0 8px}h3{font-size:14px;margin:12px 0 6px}
.card{background:var(--surface-1);border:1px solid var(--ring);border-radius:14px;padding:14px;margin:10px 0;
box-shadow:var(--shadow)}
.muted,.tick,.endlabel{color:var(--ink-2);fill:var(--ink-2)}.small{font-size:13px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:5px 8px;border-bottom:1px solid var(--grid);text-align:left;vertical-align:top}
th{color:var(--ink-2);font-weight:600;white-space:nowrap}table.num td{font-variant-numeric:tabular-nums}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
@media (max-width:700px){table.stack thead{display:none}
table.stack,table.stack tbody,table.stack tr,table.stack td{display:block;width:auto}
table.stack tr{border-bottom:1px solid var(--grid);padding:8px 0}table.stack tr:last-child{border-bottom:0}
table.stack td{border:0;padding:2px 0;text-align:right;white-space:normal;overflow-wrap:anywhere}
table.stack td::before{content:attr(data-label);float:left;color:var(--ink-2);text-align:left;margin-right:12px}
table.stack td:first-child{text-align:left;font-weight:600;padding-bottom:4px}
table.stack td:first-child::before,table.stack td[colspan]::before{content:none}
table.stack td:first-child .muted{font-weight:400}
table.stack td[data-label="SPY"]{padding-left:14px;font-size:12px;color:var(--ink-2)}table.stack td .meter{margin-left:auto;max-width:50%}}
.up{color:var(--good-ink)}.down{color:var(--bad-ink)}
.badge{display:inline-block;padding:1px 7px;border-radius:9px;font-size:12px;border:1px solid var(--ring);white-space:nowrap}
.b-good{border-color:var(--good);color:var(--good-ink)}.b-bad{border-color:var(--critical);color:var(--bad-ink)}
.b-warn{border-color:var(--warn)}.b-na{color:var(--ink-2)}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px}
.tile{border:1px solid var(--ring);border-radius:8px;padding:8px;background:var(--surface-1)}
.tile .v{font-size:18px;font-weight:600}.tile.met{border-left:4px solid var(--good)}
.tile.missed{border-left:4px solid var(--critical)}.tile.na{border-left:4px solid var(--axis)}
.meter{height:8px;background:var(--grid);border-radius:4px;overflow:hidden;min-width:80px}
.meter i{display:block;height:100%;border-radius:4px}
pre{white-space:pre-wrap;font-size:12px;background:var(--page);padding:8px;border-radius:6px;overflow-x:auto}
pre.diff{white-space:pre;max-height:70vh;overflow:auto}
form.filters{display:flex;flex-wrap:wrap;gap:8px;align-items:end}form.filters label{font-size:12px;color:var(--ink-2)}
form.filters select,form.filters input{display:block;font:inherit;padding:4px;border-radius:6px;border:1px solid var(--axis);
background:var(--surface-1);color:var(--ink)}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));gap:10px}
.card,figure.chart,.grid2>*{min-width:0}
figure.chart{margin:0}figcaption{font-weight:600;font-size:14px;margin-bottom:4px}
.legend{display:flex;flex-wrap:wrap;gap:10px;font-size:12px;color:var(--ink-2);margin-bottom:4px}
.key{display:inline-flex;align-items:center;gap:4px}.sw{display:inline-block;width:14px;height:3px;border-radius:2px}
.plot{position:relative}.plot svg{width:100%;height:auto;display:block;overflow:visible}
.plot svg text{font-size:11px}.grid{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--axis);stroke-width:1}
.line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round;vector-effect:non-scaling-stroke}
.area{opacity:.18;stroke:none}.crosshair{stroke:var(--axis);stroke-width:1}.hit{fill:transparent}
.bar{stroke:var(--surface-1);stroke-width:1}
.tip{position:absolute;top:4px;pointer-events:none;background:var(--surface-1);border:1px solid var(--ring);
border-radius:6px;padding:6px 8px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.12);white-space:nowrap}
.tip b{font-weight:600}
main:has(>.digest){max-width:784px}.digest{font-size:17px;line-height:1.5}
.digest a{color:inherit}
.status,.dcard,.dtile{background:var(--surface-1);border:1px solid var(--ring);border-radius:14px;padding:14px 16px;
box-shadow:var(--shadow)}
.status{margin:10px 0}.status .head{font-size:20px;font-weight:700;margin:0}
.status.ok .head{color:var(--good-ink)}.status.bad .head{color:var(--bad-ink)}
.inbox .item{border-left:4px solid var(--critical);padding:2px 0 2px 10px;margin:10px 0 0}
.inbox .item a{color:var(--ink);text-decoration:none;font-weight:600}.inbox .clear{margin:6px 0 0;font-size:15px}
.inbox .item a.act{font-weight:400;color:var(--link);white-space:nowrap;margin-left:6px}
.inbox .item .diag{font-size:14px;margin:3px 0 0;color:var(--muted)}.inbox .item .diag a{font-weight:400;color:var(--link)}
.highrisk{border:2px solid var(--critical)}.highrisk h2{color:var(--bad-ink)}
form.act label{display:block;margin:12px 0 0;font-size:14px;color:var(--ink-2)}
form.act input,form.act textarea{display:block;width:100%;box-sizing:border-box;margin-top:4px;font:inherit;font-size:17px;padding:9px;
border-radius:9px;border:1px solid var(--axis);background:var(--surface-1);color:var(--ink)}
button.go{margin-top:14px;font:inherit;font-size:17px;font-weight:600;padding:11px 18px;border-radius:10px;border:0;
background:var(--ink);color:var(--surface-1);cursor:pointer}button.go.danger{background:var(--critical);color:#fff}
.dtiles{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}.dtile.wide{grid-column:1/-1}
.dtile{display:block;text-decoration:none;color:inherit;min-width:0}.dtile .lbl{color:var(--ink-2);font-size:14px}
.dtile .big{font-size:30px;font-weight:700;line-height:1.2;font-variant-numeric:tabular-nums}
.dtile .row{display:flex;justify-content:space-between;gap:8px;font-size:17px;font-weight:600;
font-variant-numeric:tabular-nums;margin-top:2px}.dtile.wide .row{font-size:20px}
.dtile .row small{display:block;font-size:12px;font-weight:400;color:var(--ink-2)}
.dtile .row span:last-child{text-align:right}
svg.spark{width:100%;height:34px;display:block;margin:6px 0 2px}
.sparkline{fill:none;stroke:var(--neutral);stroke-width:2;stroke-linejoin:round;vector-effect:non-scaling-stroke}
.sparkdot{stroke-width:7;stroke-linecap:round;vector-effect:non-scaling-stroke}.sparkdot.up{stroke:var(--good)}
.sparkdot.down{stroke:var(--critical)}.sparkdot.flat{stroke:var(--neutral)}
ol.tl{list-style:none;margin:12px 0 0;padding:12px 0 0;border-top:1px solid var(--grid)}
ol.tl li{display:grid;grid-template-columns:64px 10px 1fr;gap:8px;align-items:start;font-size:15px;padding:3px 0}
ol.tl .tm{color:var(--ink-2);font-variant-numeric:tabular-nums;font-size:13px;padding-top:2px;white-space:nowrap}
.tdot{width:10px;height:10px;border-radius:50%;margin-top:6px;background:var(--neutral)}
.tdot.up{background:var(--good)}.tdot.down{background:var(--critical)}
.rings{display:flex;justify-content:space-around;gap:6px;text-align:center;font-size:13px;line-height:1.3;
color:var(--ink-2);margin:0 0 12px}.rings a{color:inherit;text-decoration:none;flex:1 1 0;min-width:0}
svg.ring{display:block;margin:0 auto 4px}.ringbg{fill:none;stroke:var(--grid);stroke-width:7}
.ringarc{fill:none;stroke-width:7;stroke-linecap:round}.ringarc.good{stroke:var(--good)}
.ringarc.progress{stroke:var(--link)}svg.ring text{fill:var(--ink);font-size:14px;font-weight:700}
ul.more{list-style:none;margin:0;padding:0}ul.more li{border-bottom:1px solid var(--grid)}
ul.more li:last-child{border:0}ul.more a{display:block;padding:12px 0;color:var(--ink);text-decoration:none}
ul.more a b{display:block;font-size:17px}ul.more a span{color:var(--ink-2);font-size:14px}
ol.story{list-style:none;margin:8px 0 0;padding:0 0 0 16px;border-left:2px solid var(--grid)}
ol.story>li{position:relative;margin:0 0 12px}ol.story>li>.tdot{position:absolute;left:-22px;top:14px;margin:0}
.scard{background:var(--surface-1);border:1px solid var(--ring);border-radius:12px;padding:10px 12px}
.scard h3{font-size:16px;margin:0 0 4px;display:flex;justify-content:space-between;gap:8px;align-items:baseline}
.scard p{margin:4px 0;font-size:14px}.scard .lesson{border-left:3px solid var(--grid);padding-left:8px}
.seg{font-size:14px;margin:0 0 10px}dl.facts{display:grid;grid-template-columns:minmax(90px,max-content) 1fr;gap:6px 12px;margin:0;font-size:14px}
dl.facts dt{color:var(--ink-2)}dl.facts dd{margin:0;overflow-wrap:anywhere}
.dcard{margin:10px 0}.dcard p{margin:0 0 10px}.dcard p:last-child{margin-bottom:0}
.dcard h2{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:19px;margin:0 0 10px}
.dcard h2 a{font-size:14px;font-weight:400;color:var(--ink-2)}
ul.plain{margin:0 0 6px;padding-left:20px}ul.plain li{margin:4px 0}
ul.goals{list-style:none;padding:0;margin:0 0 10px}
ul.goals li{display:flex;flex-wrap:wrap;gap:2px 10px;padding:7px 0;border-bottom:1px solid var(--grid)}
.goals .mark{width:1.2em;font-weight:700}.goals .mark.met{color:var(--good-ink)}.goals .mark.missed{color:var(--bad-ink)}
.goals .gname{flex:1 1 12em}.goals .gval{font-variant-numeric:tabular-nums;color:var(--ink-2)}
.digest .plot svg text{font-size:13px}.startlabel{fill:var(--ink);font-weight:600;paint-order:stroke;stroke:var(--surface-1);stroke-width:4px;stroke-linejoin:round}
.dot.ring{stroke:var(--surface-1);stroke-width:2}.status .note{margin:8px 0 0;font-size:13px;color:var(--ink-2)}
.status .note a{color:var(--ink-2)}@media (max-width:560px){.digest .plot svg text{font-size:21px}}
section.card>h2:first-child{margin-top:4px}section{position:relative}section:has(>details.q)>h2,section:has(>details.q)>.head{padding-right:40px}
details.q>summary{position:absolute;top:8px;right:8px;width:32px;height:32px;border-radius:50%;
border:1px solid var(--axis);color:var(--ink-2);background:var(--surface-1);font-weight:700;font-size:15px;
display:flex;align-items:center;justify-content:center;cursor:pointer;list-style:none;user-select:none}
details.q>summary::-webkit-details-marker{display:none}details.q>summary::marker{content:""}
details.q[open]>summary{background:var(--ink);color:var(--surface-1);border-color:var(--ink)}
details.q>p{margin:0 0 12px;padding:10px 12px;background:var(--page);border-radius:8px;font-size:14px;
line-height:1.5;color:var(--ink);font-weight:400}
.dsub{font-size:15px;font-weight:600;color:var(--ink-2);margin:0 0 8px}.dgroup{margin:10px 0}
.dgroup>.dtiles{margin:0}
.prog{height:10px;background:var(--grid);border-radius:5px;overflow:hidden;margin:8px 0 4px}
.prog i{display:block;height:100%;border-radius:5px;background:var(--s1)}.prog i.full{background:var(--good)}
.exp p{margin:6px 0}.exp .lbl{color:var(--ink-2);font-size:13px;display:block}
.prose{font-size:16px;line-height:1.55}.prose p{margin:0 0 10px}
dl.terms dt{font-weight:700;margin-top:12px}dl.terms dd{margin:2px 0 0}dl.terms .good{color:var(--ink-2)}
""" + "".join(f".line.s{i}{{stroke:var(--s{i})}}.area.s{i},.bar.s{i},.sw.s{i},.dot.s{i}{{fill:var(--s{i});"
              f"background:var(--s{i})}}" for i in range(1, 9))

#: the one script (human ruling 2026-12-10, item 16), progressive: with it
#: off every page is complete as served. (1) chart hover; (2) live updates in
#: market hours: every 60 s it asks /api/digest (a read-only GET) when the
#: feed was last written, and only when that changed re-reads this same page
#: and swaps its main part, the top bar and the bottom nav (never while a
#: field has focus or a "?" is open); (3) pull-to-refresh where the browser
#: has none of its own: the home-screen (standalone) app. textContent and
#: DOMParser only; nothing is sent but GETs to this site.
SCRIPT = """
(function(){
function charts(root){root.querySelectorAll('.plot[data-chart]').forEach(function(p){
 var d=JSON.parse(p.dataset.chart),svg=p.querySelector('svg'),hit=p.querySelector('.hit'),
 ch=p.querySelector('.crosshair'),tip=p.querySelector('.tip');
 function fmt(v){return v==null?'-':d.fmt==='index'?v.toFixed(1):(v>=0?'+':'')+(v*100).toFixed(2)+'%'}
 function move(e){var r=svg.getBoundingClientRect(),x=(e.clientX-r.left)/r.width*d.w;
  var n=d.days.length-1,i=Math.round((x-d.x0)/(d.x1-d.x0)*n);i=Math.max(0,Math.min(n,i));
  var X=d.x0+(d.x1-d.x0)*i/Math.max(n,1);ch.setAttribute('x1',X);ch.setAttribute('x2',X);ch.setAttribute('visibility','visible');
  while(tip.firstChild)tip.removeChild(tip.firstChild);var h=document.createElement('div');h.textContent=d.days[i];tip.appendChild(h);
  d.series.forEach(function(s){var row=document.createElement('div'),b=document.createElement('b');b.textContent=fmt(s.values[i]);
   row.appendChild(b);row.appendChild(document.createTextNode(' '+s.label));tip.appendChild(row)});
  tip.hidden=false;var px=X/d.w*r.width;tip.style.left=(px>r.width/2?px-tip.offsetWidth-10:px+10)+'px'}
 hit.addEventListener('pointermove',move);hit.addEventListener('pointerleave',function(){tip.hidden=true;
  ch.setAttribute('visibility','hidden')})})}
charts(document);
var B=document.body;
function busy(){var a=document.activeElement;return (a&&/^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName))||
 document.querySelector('main details[open]')}
function swap(){fetch(location.href,{cache:'no-store',credentials:'same-origin'}).then(function(r){return r.ok?r.text():null})
 .then(function(t){if(!t||busy())return;var doc=new DOMParser().parseFromString(t,'text/html');
  ['main','header','nav.bottom'].forEach(function(s){var a=document.querySelector(s),b=doc.querySelector(s);if(a&&b)a.replaceWith(b)});
  B.dataset.written=doc.body.dataset.written||'';charts(document)}).catch(function(){})}
function check(){if(document.hidden)return;fetch('/api/digest',{cache:'no-store',credentials:'same-origin'})
 .then(function(r){return r.ok?r.json():null}).then(function(d){if(d&&d.written_at!==B.dataset.written&&!busy())swap()})
 .catch(function(){})}
if(B.dataset.poll==='1'){setInterval(check,60000);document.addEventListener('visibilitychange',check)}
var standalone=(window.matchMedia&&matchMedia('(display-mode: standalone)').matches)||navigator.standalone===true;
var ind=document.getElementById('ptr');
if(standalone&&ind){var y0=null,go=false;
 addEventListener('touchstart',function(e){y0=scrollY<=0?e.touches[0].clientY:null;go=false},{passive:true});
 addEventListener('touchmove',function(e){if(y0===null)return;var d=e.touches[0].clientY-y0;
  ind.style.height=Math.max(0,Math.min(d/2,48))+'px';go=d>110;ind.textContent=go?'Release to refresh':'Pull to refresh'},{passive:true});
 addEventListener('touchend',function(){if(y0!==null&&go){ind.textContent='Refreshing';location.reload()}
  else{ind.style.height='0'}y0=null})}
})();
"""


# -- helpers ---------------------------------------------------------------------------------

def scrub(html: str) -> str:
    for pattern in _SECRET_SHAPES:
        html = pattern.sub("[redacted]", html)
    return html


def e(value: Any) -> str:
    return escape("" if value is None else str(value))


def pct(value: Optional[float], digits: int = 2, color: bool = True) -> str:
    if value is None:
        return '<span class="muted">n/a</span>'
    text = f"{value:+.{digits}%}"
    if not color or abs(value) < 5e-5:
        return text
    return f'<span class="{"up" if value > 0 else "down"}">{"&#9650;" if value > 0 else "&#9660;"} {text}</span>'


def usd(value: Optional[float]) -> str:
    if value is None:
        return '<span class="muted">n/a</span>'
    return f"-${-value:,.2f}" if value < 0 else f"${value:,.2f}"


def rr(value: Optional[float]) -> str:
    if value is None:
        return '<span class="muted">n/a</span>'
    if abs(value) < 0.005:                       # flat reads unsigned, never a red "-0.00R"
        return "0.00R"
    return f'<span class="{"up" if value > 0 else "down"}">{value:+.2f}R</span>'


STACK_FROM = 4          # columns: a table this wide stacks into one block a row on a phone


def table(head: list[str], rows: list[list[str]], numeric: frozenset = frozenset()) -> str:
    """Cells are HTML already (escaped by the caller).

    A table of ``STACK_FROM`` columns or more carries class ``stack``: on a
    phone (at most 700 px) each row becomes a block, its first cell the
    heading and every other cell a line with its column's name beside it
    (``data-label``), so nothing runs off the card's right edge."""
    th = "".join(f'<th class="{"n" if i in numeric else ""}">{h}</th>' for i, h in enumerate(head))
    labels = [e(unescape(re.sub(r"<[^>]*>", "", str(h)))) for h in head]
    body = "".join("<tr>" + "".join(f'<td class="{"n" if i in numeric else ""}"'
                                     f'{f" data-label={chr(34)}{labels[i]}{chr(34)}" if i < len(labels) else ""}>{c}</td>'
                                     for i, c in enumerate(r))
                   + "</tr>" for r in rows)
    if not rows:
        body = f'<tr><td colspan="{len(head)}" class="muted">none</td></tr>'
    cls = ' class="stack"' if len(head) >= STACK_FROM else ""
    return f'<div class="scroll"><table{cls}><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def qmark(key: str) -> str:
    """The "?" on a section: tapping it shows two or three plain sentences
    (``explain.HELP``). A missing key is an error, never a section without
    its explanation."""
    return (f'<details class="q"><summary aria-label="What is this?" title="What is this?">?</summary>'
            f'<p>{e(explain.HELP[key])}</p></details>')


def card(title: str, body: str, help_key: str) -> str:
    return f'<section class="card"><h2>{e(title)}</h2>{qmark(help_key)}{body}</section>'


def freshness(feed: dict, now: datetime, live: bool) -> tuple[str, str]:
    """(the top bar's note, a line for the page when sections failed). The
    dot is green while the page updates itself (market hours, data fresh),
    grey outside them, red when the data is stale or missing."""
    stamp = feed.get("written_at")
    errors = feed.get("errors") or []
    failed = (f'<p class="small"><span class="badge b-warn">{len(errors)} section(s) of the data failed to load: '
              f'see Health</span></p>' if errors else "")
    if not stamp:
        return '<span class="fresh"><i class="stale"></i>no data yet</span>', failed
    at = datetime.fromisoformat(stamp)
    age = (now - at).total_seconds() / 60
    local = at.astimezone(views.NY)
    if age > (20 if feed.get("market_open") else 90):
        return (f'<span class="fresh" title="written {local:%Y-%m-%d %H:%M} ET"><i class="stale"></i>'
                f'data {age:.0f} min old</span>'), failed
    return (f'<span class="fresh" title="written {local:%Y-%m-%d %H:%M} ET"><i class="{"live" if live else ""}"></i>'
            f'{"live &middot; " if live else ""}updated {local:%H:%M} ET</span>'), failed


#: the phone's bottom nav (human ruling 2026-12-10, UX item 1); the desktop
#: keeps the full tab row (``NAV``). Icons are inline strokes, no font.
PHONE_NAV = (
    ("/", "Digest", '<path d="M4 11l8-7 8 7v9H4z"/>'),
    ("/trades", "Trades", '<path d="M4 18l5-6 4 3 7-9"/>'),
    ("/experiments", "Experiments", '<path d="M9 3v6l-5 9h16l-5-9V3M8 3h8"/>'),
    ("/more", "More", '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>'),
)
#: the tabs the phone reaches through More
MORE = tuple((href, label) for href, label in NAV if href not in {p for p, _, _ in PHONE_NAV})


def market_hours(now: datetime) -> bool:
    local = now.astimezone(views.NY)
    return local.weekday() < 5 and (9, 25) <= (local.hour, local.minute) <= (16, 15)


def needs_you(feed: dict, now: datetime) -> int:
    """The Digest's red count: the inbox's own number (``digest.status``)."""
    return sum(i.count for i in dg.status(feed, now).red)


def layout(path: str, title: str, body: str, feed: dict, now: datetime) -> str:
    links = "".join(f'<a href="{href}" class="{"on" if href == path else ""}">{e(label)}</a>' for href, label in NAV)
    live = market_hours(now)
    count = needs_you(feed, now)
    more = {href for href, _ in MORE} | {"/more"}
    bottom = "".join(
        f'<a href="{href}" class="{"on" if href == path or (href == "/more" and path in more) else ""}">'
        f'<svg viewBox="0 0 24 24" aria-hidden="true">{icon}</svg>{e(label)}'
        + (f'<span class="n" aria-label="{count} need you">{count}</span>' if href == "/" and count else "")
        + "</a>" for href, label, icon in PHONE_NAV)
    note, failed = freshness(feed, now, live)
    # without the script the page still refreshes itself in market hours
    refresh = f'<noscript><meta http-equiv="refresh" content="{REFRESH_SECONDS}"></noscript>' if live else ""
    html = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">{refresh}'
            f'<meta name="robots" content="noindex"><meta name="apple-mobile-web-app-capable" content="yes">'
            f'<meta name="apple-mobile-web-app-title" content="Trading"><title>{e(title)} - trading dashboard</title>'
            f'<style>{CSS}</style></head>'
            f'<body data-written="{e(feed.get("written_at") or "")}" data-poll="{"1" if live else "0"}">'
            f'<div id="ptr" aria-hidden="true"></div>'
            f'<header><div class="top"><h1>{e(title)}</h1>{note}</div><nav class="tabs">{links}</nav></header><main>'
            f'{failed}{body}'
            f'<p class="small muted">Buttons only queue a request: the fixer checks it, and the existing commands '
            f'run it. Nothing here places an order.</p>'
            f'</main><nav class="bottom" aria-label="Main">{bottom}</nav><script>{SCRIPT}</script></body></html>')
    return scrub(html)


def _d(text: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _series(feed: dict, key: str) -> dict[date, float]:
    return {date.fromisoformat(k): float(v) for k, v in ((feed.get("series") or {}).get(key) or {}).items()}


# -- the Digest (the landing page) -----------------------------------------------------------

def _signed(value: Optional[float]) -> str:
    """A signed percentage, green or red (the sign carries it too)."""
    if value is None:
        return '<span class="muted">n/a</span>'
    if abs(value) < 5e-5:
        return "0.00%"                # never "-0.00%": flat is grey and unsigned
    return f'<span class="{"up" if value > 0 else "down"}">{value:+.2%}</span>'


def _start(text: Any) -> str:
    d = _d(text)
    return f"{d:%b} {d.day}" if d else "start"


def _section(title: str, href: str, link: str, body: str, help_key: str) -> str:
    return (f'<section class="dcard"><h2>{e(title)}<a href="{href}">{e(link)} &rarr;</a></h2>{qmark(help_key)}'
            f'{body}</section>')


def _inbox_item(i: dg.Item, found: dict, waiting: set) -> str:
    """A red item, its action, and (step 6a) the investigator's diagnosis,
    "Investigating", or the link that asks for one."""
    out = (f'<div class="item"><a href="{i.href}">{e(i.text)}</a>'
           + (f' <a class="act" href="{e(i.action)}">{e(i.action_label)}</a>' if i.action else ""))
    report = found.get(i.key) if i.key else None
    if i.key and i.key in waiting:
        out += "<div class='diag'>Investigating: the diagnosis appears here within a few minutes.</div>"
    elif report is not None:
        fixed = investigations.fix_line(investigations.read_fix(str(report.get("id", ""))))
        out += (f"<div class='diag'>Diagnosis: <a href='/investigation?id={e(report.get('id'))}'>"
                f"{e(report.get('summary') or 'read the report')}</a>"
                + (f" &middot; {e(fixed)}" if fixed else "") + "</div>")
    elif i.key:
        out += f' <a class="act" href="/action?do=investigate&amp;incident={e(i.key)}">Investigate</a>'
    return out + "</div>"


def digest(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    today = now.astimezone(views.NY).date()
    out = []
    # 1. the inbox: red only for what the human must act on (kill switches, production #urgent cards,
    #    failed units, production data gaps); grey notes beneath; "All clear" when empty
    st = dg.status(feed, now)
    reports = investigations.read_reports(now=now)
    found, waiting = investigations.latest(reports), investigations.pending(actions.read_audit(), reports, now)
    notes = ("<p class='note'>" + " &middot; ".join(f'<a href="{i.href}">{e(i.text)}</a>' for i in st.notes) + "</p>"
             if st.notes else "")
    if st.red:
        n = sum(i.count for i in st.red)
        out.append(f'<section class="status inbox bad"><h2 class="head">Inbox &middot; {n} thing{"s" if n != 1 else ""} '
                   f'need{"s" if n == 1 else ""} you</h2>{qmark("digest_status")}'
                   + "".join(_inbox_item(i, found, waiting) for i in st.red)
                   + f"{notes}</section>")
    else:
        out.append('<section class="status inbox ok"><h2 class="head">&#10003; All clear</h2>'
                   f'{qmark("digest_status")}'
                   '<p class="clear muted">Nothing needs you: no kill switch tripped or near, and no #urgent card, '
                   f'failed program or data gap from production in the last 24 hours.</p>{notes}</section>')
    # 2. tiles, each with its trend line since its start
    tiles = []
    for k, t in enumerate(dg.tiles(feed)):
        big = f'<div class="big">{usd(t["value"])}</div>' if t["value"] is not None else ""
        spark = svg.sparkline(t["spark"], dg.tone(t["since"]), label=f"{t['title']} since {_start(t['start'])}")
        tiles.append(f'<a class="dtile{" wide" if k == 0 else ""}" href="{t["href"]}"><div class="lbl">{e(t["title"])}</div>'
                     f'{big}{spark}<div class="row"><span><small>Today</small>{_signed(t["today"])}</span>'
                     f'<span><small>Since {e(_start(t["start"]))}</small>{_signed(t["since"])}</span></div></a>')
    out.append(f'<section class="dgroup"><h2 class="dsub">Where the money stands</h2>{qmark("digest_tiles")}'
               f'<div class="dtiles">{"".join(tiles)}</div></section>')
    letter = _letter(feed, today)
    if letter and letter[0]:                     # the finished week's letter leads, Friday evening to Monday
        out.append(letter[1])
    # 3. today: the sentences, then the session as a timeline
    paper = src.ledger("ai-trader")
    live = src.ledger("live-mirror")
    day = dg.session_day(paper, today) or today
    rows = views.trades(paper, live)
    plan_day = next((p for p in views.plan_days(paper, src.drafts(), {}) if p.day == day), None)
    sentences = dg.today_sentences(rows, plan_day, day)
    events = dg.timeline(rows, plan_day, live, day)
    line = ("<ol class='tl'>" + "".join(f"<li><span class='tm'>{e(ev.when)}</span><i class='tdot {ev.tone}'></i>"
                                         f"<span>{e(ev.text)}</span></li>" for ev in events) + "</ol>" if events else "")
    title = "Today" if day == today else f"Last session, {day:%a %b} {day.day}"
    out.append(_section(title, "/trades", "Trades", "".join(f"<p>{e(s.text)}</p>" for s in sentences) + line,
                        "digest_today"))
    # 4. tomorrow
    tm = dg.tomorrow(src.drafts(), today)
    if tm is None:
        body = "<p class='muted'>The next session's plan is written at 18:30 ET.</p>"
        head = "Tomorrow"
    else:
        head = "Tomorrow" if tm["day"] == today + timedelta(days=1) else f"Next session, {tm['day']:%a %b} {tm['day'].day}"
        body = (f"<p>{e(tm['regime'])}</p>" if tm["regime"] else "")
        if tm["scenarios"]:
            body += ("<p class='small muted'>Its top setups"
                     + (f" ({len(tm['scenarios'])} of {tm['count']})" if tm["count"] > len(tm["scenarios"]) else "")
                     + ":</p><ul class='plain'>" + "".join(f"<li>{e(s)}</li>" for s in tm["scenarios"]) + "</ul>")
        else:
            body += f"<p>No setups planned{': ' + e(tm['none_reason']) if tm['none_reason'] else '.'}</p>"
    out.append(_section(head, "/plan", "Plan", body, "digest_tomorrow"))
    # 5. report card
    rc = dg.report_card(feed)
    rings = _rings(rc, feed, today)
    if rc is None:
        body = rings + "<p class='muted'>No report card in the data yet.</p>"
    else:
        body = (rings + "<p class='small muted'>AI trader (paper), this month so far</p><ul class='goals'>"
                + "".join(f'<li><span class="mark {"met" if g["met"] else "na" if g["met"] is None else "missed"}">'
                          f'{"&#10003;" if g["met"] else "&ndash;" if g["met"] is None else "&#10007;"}</span>'
                          f'<span class="gname">{e(g["name"])}</span><span class="gval">{e(g["value"])}</span></li>'
                          for g in rc["goals"]) + "</ul>"
                + (f"<p>{e(rc['live'])}</p>" if rc["live"] else "")
                + "<p class='small muted'>Judge these quarterly: a month is mostly noise.</p>")
    out.append(_section("Report card and experiments", "/report-card", "Report card", body, "digest_report"))
    # 6. one chart: each account joins the SPY line at its own start
    lines, marks = dg.chart(feed.get("series") or {})
    note = ""
    if marks:
        note = ("<p class='small muted'>SPY starts at 100 on " + e(_start(min(m[1] for m in marks)))
                + ". Each account joins the SPY line on its own first day, so the gap between a line and SPY is how "
                "it has done against SPY since it started.</p>")
    out.append(_section("Since each start, against SPY", "/returns", "Returns",
                        svg.line_chart("Growth of 100", lines, fmt="index", chart_id="digest", marks=marks) + note,
                        "digest_chart"))
    # 7. lesson
    text = dg.lesson(feed.get("learning") or {}, today)
    out.append(_section("This week's lesson", "/learning", "Learning",
                        f"<p>{e(text)}</p>" if text else "<p class='muted'>Nothing new yet.</p>", "digest_lesson"))
    # 8. the week so far (the finished week's letter leads instead, above)
    if letter and not letter[0]:
        out.append(letter[1])
    return layout("/", "Digest", f'<div class="digest">{"".join(out)}</div>', feed, now)


RINGS_EXPERIMENTS = 2


def _rings(rc: Optional[dict], feed: dict, today: date) -> str:
    """Goals met this month (green: good) and the nearest decisions' way to
    their decision point (blue: progress), each a ring with its label."""
    out = []
    if rc is not None:
        judged = [g for g in rc["goals"] if g["met"] is not None]
        met = sum(1 for g in judged if g["met"])
        if judged:
            n = len(judged)
            ring = svg.ring(met / n, f"{met}/{n}", "good", label=f"{met} of {n} goals met")
            out.append(f'<a href="/report-card">{ring}goals met</a>')
    cards = [c for c in (feed.get("experiments") or {}).get("active") or []
             if c.get("fraction") is not None and c.get("due") and str(c["due"]) >= today.isoformat()]
    for c in sorted(cards, key=lambda c: str(c["due"]))[:RINGS_EXPERIMENTS]:
        frac = float(c["fraction"])
        title = str(c.get("title") or "")
        ring = svg.ring(frac, f"{min(frac, 1.0):.0%}", "progress", label=f"{title}: {frac:.0%} of the way")
        out.append(f'<a href="/experiments">{ring}{e(title)}</a>')
    return f'<div class="rings">{"".join(out)}</div>' if out else ""


def _letter(feed: dict, today: date) -> Optional[tuple[bool, str]]:
    """The week's letter as a Digest section: (final, html). Final from
    Friday 17:00 ET until the next Monday; before that it is the week so far.
    None when the feed has no letter for this week."""
    lt = feed.get("letter") or {}
    week = _d(lt.get("week"))
    if not lt.get("sentences") or week is None or not week <= today < week + timedelta(days=7):
        return None
    final = bool(lt.get("final"))
    title = "Friday letter" if final else "This week so far"
    sub = (f"<p class='small muted'>{e(lt.get('title'))}" + (", sent to #reports" if lt.get("sent") else "")
           + ". Built from the week's records by fixed templates.</p>")
    body = sub + "".join(f"<p>{e(s)}</p>" for s in lt["sentences"])
    return final, _section(title, "/experiments", "Experiments", body, "digest_letter")


# -- a. Home ---------------------------------------------------------------------------------

def home(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    rows = []
    for h in feed.get("home") or []:
        rows.append([f"<b>{e(h['label'])}</b><div class='small muted'>as of {e(h.get('as_of'))}"
                     + (f", since {e(h.get('start'))}" if h.get("start") else "") + "</div>",
                     pct(h.get("today")), pct(h.get("today_spy"), color=False),
                     pct(h.get("mtd")), pct(h.get("mtd_spy"), color=False),
                     pct(h.get("since")), pct(h.get("since_spy"), color=False), pct(h.get("since_vs_spy")),
                     pct(h.get("max_dd"), color=False)])
    accounts = card("Accounts against SPY", table(
        ["Account", "Today", "SPY", "Month to date", "SPY", "Since start", "SPY", "vs SPY", "Max DD"], rows,
        frozenset(range(1, 9))) + '<p class="small muted">Since start, vs SPY and max drawdown are the Friday '
        'scoreboard\'s own rows (same code). Today runs from the prior close; month to date from the last close '
        'of the prior month; SPY over the same days. The momentum sleeve\'s line is written at 18:30 ET.</p>',
        "home_accounts")
    kills = []
    for k in feed.get("kill") or []:
        state = ('<span class="badge b-bad">TRIPPED</span>' if k.get("tripped") else
                 '<span class="badge b-bad">HALTED</span>' if k.get("halted") else
                 '<span class="badge b-good">clear</span>')
        dist = k.get("distance")
        width = 0 if dist is None else max(0.0, min(1.0, dist / 0.12))
        color = "var(--good)" if dist is not None and dist > 0.06 else "var(--warn)" if dist and dist > 0.03 \
            else "var(--critical)"
        meter = "" if dist is None else f'<div class="meter" title="{dist:.1%} above the trip"><i style="width:{width:.0%};background:{color}"></i></div>'
        kills.append([e(k["label"]) + f"<div class='small muted'>{e(k.get('basis'))}</div>", state, usd(k.get("equity")),
                      usd(k.get("trip")), (pct(dist, color=False) + meter) if dist is not None else '<span class="muted">n/a</span>'])
    kill = card("Kill switches and loss limits", table(["Switch", "State", "Equity", "Trips at", "Distance"], kills,
                                                       frozenset({2, 3, 4})), "home_kill")
    t = views.today(src.ledger("ai-trader"), now.astimezone(views.NY).date())
    regime = t["regime"]
    plan = "<p class='muted'>No plan pass today yet.</p>"
    if regime:
        plan = (f"<p><span class='badge'>{e(regime.get('trend'))}</span> <span class='badge'>{e(regime.get('risk'))}</span>"
                f" <span class='small muted'>last call: {e(t['plan_at'])}</span></p><p class='small'>{e(regime.get('reasoning'))}</p>")
    armed = table(["Trigger", "Symbol", "Setup", "Direction", "Instrument", "Expires", "Origin"],
                  [[e(x.get("tid")), f"<b>{e(x.get('symbol'))}</b>", e(x.get("setup")), e(x.get("direction")),
                    e(x.get("instrument")), e(x.get("expires")), e(x.get("origin") or x.get("plan"))] for x in t["armed"]])
    done = ", ".join(f"{e(x.get('symbol'))} {e(x.get('outcome'))}" for x in t["done"])
    today_card = card("Today: the regime call and the armed triggers",
                      plan + "<h3>Armed now</h3>" + armed + (f"<p class='small muted'>Done today: {done}</p>" if done else ""),
                      "home_today")
    since = (now - timedelta(hours=72)).isoformat()
    urgent = [a for a in feed.get("alerts") or [] if a.get("at", "") >= since
              and ("urgent" in str(a.get("channel")).lower() or not a.get("delivered"))]
    alerts = card("#urgent in the last 72 hours", table(
        ["When (ET)", "Source", "Card", "Delivered"],
        [[e(_et(a["at"])), e(a.get("source")), e(a.get("title")),
          '<span class="badge b-good">yes</span>' if a.get("delivered") else f'<span class="badge b-bad">FAILED</span> {e(a.get("reason"))}']
         for a in urgent]) + '<p class="small muted">There is no acknowledgement in the card system, so "open" here '
        'means every #urgent card (and every failed delivery) of the last 72 hours.</p>', "home_urgent")
    return layout("/home", "Home", accounts + kill + today_card + memo_card(feed.get("memo")) + alerts, feed, now)


def _w(value: Optional[float]) -> str:
    """A share of an account's value, unsigned unless negative (a weight is not a return)."""
    return '<span class="muted">n/a</span>' if value is None else f"{value:.1%}"


def _flag_text(flag: Any) -> str:
    """An overnight-watch flag: the watch writes ``[scenario id, why]``
    pairs (``planner_prep.WatchResult.flags``); a dict or a string reads too."""
    if isinstance(flag, (list, tuple)):
        return ": ".join(str(x) for x in flag)
    if isinstance(flag, dict):
        return str(flag.get("why") or flag)
    return str(flag)


def news_list(news: list) -> str:
    """The search results a pass saw, the ones its text cited first. Only an
    http(s) address becomes a link; titles are external text, escaped."""
    items = sorted((n for n in news if isinstance(n, dict)), key=lambda n: not n.get("cited"))
    rows = []
    for n in items:
        url = str(n.get("url") or "")
        title = e(n.get("title") or url)
        link = (f'<a href="{e(url)}" rel="noopener noreferrer nofollow" target="_blank">{title}</a>'
                if re.match(r"^https?://", url) else title)
        badge = ' <span class="badge">cited</span>' if n.get("cited") else ""
        age = f' <span class="small muted">{e(n.get("page_age"))}</span>' if n.get("page_age") else ""
        rows.append(f"<li>{link}{badge}{age}</li>")
    return "<ul>" + "".join(rows) + "</ul>"


_MEMO_TITLES =(("holdings", "The holdings"), ("relations", "How they relate"), ("exposure", "Exposure"),
                ("biggest_risk", "The biggest single risk"))


def memo_card(m: Optional[dict]) -> str:
    """The Friday portfolio memo (design 1.6): the model's paragraphs, the
    things to watch, each account's exposure and, folded, every holding.
    Percentages of each account's own value; no dollars."""
    if not m:
        return card("Weekly portfolio memo", "<p class='muted'>No memo yet: the Friday weekly writes one once it is "
                                             "switched on.</p>", "home_memo")
    body = [f"<p class='small muted'>Week ending {e(m.get('day'))}. Every figure is a percentage of its own "
            f"account's value, computed by code.</p>"]
    sections = m.get("sections") or {}
    if m.get("fault") and not any(sections.values()):
        body.append(f"<p class='muted'>The written part is missing ({e(m.get('fault'))}); the figures are complete.</p>")
    for key, title in _MEMO_TITLES:
        if sections.get(key):
            body.append(f"<h3>{e(title)}</h3><p>{e(sections[key])}</p>")
    if m.get("watch"):
        body.append("<h3>What would change the view</h3><ul>" + "".join(
            f"<li><b>{e(w.get('observable'))}</b> {e(w.get('why'))}</li>" for w in m["watch"]) + "</ul>")
    grade = m.get("grade") or {}
    if grade and not grade.get("ok", True):
        body.append(f"<p class='small'><span class='badge b-warn'>check</span> {e('; '.join(grade.get('problems') or []))}</p>")
    rows = []
    for a in m.get("accounts") or []:
        x = a.get("exposure") or {}
        rows.append([f"<b>{e(a.get('name'))}</b>", e(x.get("holdings")), _w(x.get("invested")),
                     _w(x.get("net")), _w(x.get("gross_leverage_adjusted")),
                     _w(x.get("beta_weighted"))])
    body.append(table(["Account", "Holdings", "Invested", "Net", "Leverage-adjusted", "Beta-weighted"], rows,
                      frozenset(range(1, 6))))
    for a in m.get("accounts") or []:
        hs = a.get("holdings") or []
        if not hs:
            continue
        body.append(f"<details><summary>{e(a.get('name'))}: every holding</summary>" + table(
            ["Holding", "Group", "Instrument", "Direction", "Weight", "Sector", "Beta"],
            [[f"<b>{e(h.get('symbol'))}</b>", e(h.get("group")), e(h.get("instrument")), e(h.get("direction")),
              _w(h.get("weight")), e(h.get("sector")),
              "n/a" if h.get("beta") is None else e(f"{h['beta']:.2f}")] for h in hs], frozenset({4, 6})) + "</details>")
    return card("Weekly portfolio memo", "".join(body), "home_memo")


def _et(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).astimezone(views.NY).strftime("%m-%d %H:%M")
    except ValueError:
        return stamp


# -- b. Report card --------------------------------------------------------------------------

def report_card(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    cards = feed.get("goals") or []
    if not cards:
        return layout("/report-card", "Report card", "<p class='muted'>No goals scorecard in the feed.</p>", feed, now)
    body = ['<p class="small muted">The goals scorecard (human ruling 2026-12-08): for the human only, never an '
            'input to any prompt, brief or sizing. Met, missed, or n/a where there is nothing to judge.</p>']
    labels = []
    for c in cards:
        if c["label"] not in labels:
            labels.append(c["label"])
    for label in labels:
        parts = []
        for c in [c for c in cards if c["label"] == label]:
            met = sum(1 for g in c["goals"] if g["met"] is True)
            judged = sum(1 for g in c["goals"] if g["met"] is not None)
            tiles = "".join(
                f'<div class="tile {"met" if g["met"] else "na" if g["met"] is None else "missed"}">'
                f'<div class="small muted">{e(g["name"])}</div><div class="v">{e(g["value"])}</div>'
                f'<div class="small">{"&#10003; met" if g["met"] else "n/a" if g["met"] is None else "&#10007; missed"}</div></div>'
                for g in c["goals"])
            extra = "".join(f"<li>{e(x)}</li>" for x in (c.get("breaches") or []) + (c.get("notes") or []))
            parts.append(f"<h3>{e(c['account'])} <span class='badge'>{met} of {judged} met</span> "
                         f"<span class='small muted'>{e(c['start'])} to {e(c['end'])}</span></h3>"
                         f"<div class='tiles'>{tiles}</div>" + (f"<ul class='small'>{extra}</ul>" if extra else ""))
        body.append(card(label, "".join(parts), "report_goals"))
    return layout("/report-card", "Report card", "".join(body), feed, now)


# -- c. Plan and thesis ----------------------------------------------------------------------

OUTCOME_BADGE = {"fired": "b-good", "refused": "b-bad", "expired": "b-na", "cancelled": "b-na", "armed": "b-warn",
                 "skipped": "b-warn", "missed": "b-warn"}


def plan(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    days = views.plan_days(src.ledger("ai-trader"), src.drafts(), src.watches())
    if not days:
        return layout("/plan", "Plan and thesis", "<p class='muted'>No plans recorded.</p>", feed, now)
    chosen = _d(q.get("day")) or days[0].day
    pd = next((p for p in days if p.day == chosen), days[0])
    picker = " ".join(f'<a class="badge{" b-good" if p.day == pd.day else ""}" href="/plan?day={p.day}">{p.day:%a %m-%d}</a>'
                      for p in days[:25])
    out = [f"<p>{picker}</p>"]
    d = pd.draft
    if d:
        outlook = views._obj(d.get("outlook")) or {}
        econ = views._obj(d.get("economic_calendar")) or []
        company = views._obj(d.get("company_events")) or []
        scen = views._obj(d.get("scenarios")) or []
        refused = views._obj(d.get("refused")) or []
        body = (f"<p class='small muted'>written {e(_et(d.get('written_at', '')))} ET for {e(d.get('for_session'))}; "
                f"cost ${float(d.get('cost_usd') or 0):.2f}</p>"
                + (f"<p><span class='badge'>{e(outlook.get('trend'))}</span> <span class='badge'>{e(outlook.get('risk'))}</span></p>"
                   f"<p class='small'>{e(outlook.get('reasoning'))}</p>" if isinstance(outlook, dict) else "")
                + f"<h3>Review</h3><p class='small'>{e(d.get('review'))}</p>"
                + "<h3>Catalysts</h3>" + table(["Time ET", "Event", "Why it matters"],
                                               [[e(x.get("time_et")), e(x.get("event")), e(x.get("why_it_matters"))]
                                                for x in econ if isinstance(x, dict)])
                + table(["Symbol", "Company event"], [[e(x.get("symbol")), e(x.get("event"))] for x in company
                                                       if isinstance(x, dict)])
                + "<h3>Scenarios</h3>" + table(
                    ["Id", "Symbol", "Branch", "Setup", "Dir", "Instrument", "Stop / target", "Expires", "Conf", "Reasoning"],
                    [[e(s.get("id") or s.get("tid")), f"<b>{e(s.get('symbol'))}</b>", e(s.get("branch")), e(s.get("setup")),
                      e(s.get("direction")), e(s.get("instrument")), f"{e(s.get('stop_pct'))}% / {e(s.get('target_pct'))}%",
                      e(s.get("expires")), e(s.get("confidence")),
                      f"<span class='small'>{e(s.get('reasoning'))}</span>"] for s in scen if isinstance(s, dict)])
                + (("<h3>Refused at the draft</h3>" + table(["Symbol", "Reason"], [
                    [e(r.get("symbol") if isinstance(r, dict) else ""), e(r.get("reason") if isinstance(r, dict) else r)]
                    for r in refused])) if refused else "")
                + (f"<p class='small muted'>No scenario: {e(d.get('no_scenario_reason'))}</p>"
                   if d.get("no_scenario_reason") else ""))
        out.append(card("Evening draft", body, "plan_draft"))
    else:
        out.append(card("Evening draft", "<p class='muted'>No draft for this session.</p>", "plan_draft"))
    if pd.watch:
        rows = []
        for w in pd.watch:
            flags = views._obj(w.get("flags")) or []
            gaps = views._obj(w.get("gaps")) or []
            rows.append([e(_et(w.get("at", ""))),
                         "<br>".join(e(_flag_text(f)) for f in flags) or "<span class='muted'>none</span>",
                         e(", ".join(str(g) for g in gaps)) or "<span class='muted'>none</span>"])
        out.append(card("Overnight watch", table(["When (ET)", "Flags", "Gaps"], rows), "plan_watch"))
    for p in pd.passes:
        regime = views._obj(p.get("regime")) or {}
        title = "Morning update" if p.get("scan") == "morning" else f"Plan {p.get('scan')}" \
            if p.get("scan") in ("pre-open", "09:21", "premarket") else f"Re-plan {p.get('scan')}"
        watch = views._obj(p.get("watchlist")) or []
        body = (f"<p class='small muted'>{e(_et(p.get('at', '')))} ET, cost ${float(p.get('cost_usd') or 0):.2f}, "
                f"{e(p.get('searches'))} searches</p>"
                + (f"<p><span class='badge'>{e(regime.get('trend'))}</span> <span class='badge'>{e(regime.get('risk'))}</span></p>"
                   f"<p class='small'>{e(regime.get('reasoning'))}</p>" if isinstance(regime, dict) and regime else "")
                + (f"<p class='small'>Live branches: {e(views._obj(p.get('live_branches')))}"
                   + (f"; unknown: {e(views._obj(p.get('branch_unknown')))}" if p.get("branch_unknown") else "") + "</p>"
                   if p.get("live_branches") else "")
                + (f"<p class='small'>Changes: {e(views._obj(p.get('update')))}</p>" if p.get("update") else "")
                + (f"<p class='small'>Cancelled: {e(views._obj(p.get('cancel')))}</p>" if p.get("cancel") else "")
                + (table(["Symbol", "Setup", "Dir", "Instrument", "Conf", "Origin", "Reasoning"],
                         [[f"<b>{e(w.get('symbol'))}</b>", e(w.get("setup")), e(w.get("direction")), e(w.get("instrument")),
                           e(w.get("confidence")), e(w.get("origin")), f"<span class='small'>{e(w.get('reasoning'))}</span>"]
                          for w in watch if isinstance(w, dict)]) if watch else "")
                + (f"<p class='small muted'>No trade: {e(p.get('no_trade_reason'))}</p>" if p.get("no_trade_reason") else ""))
        out.append(card(title, body, "plan_pass"))
    trig = table(["Trigger", "Plan", "Symbol", "Setup", "Dir", "Instrument", "Origin", "Armed", "Outcome", "Detail"],
                 [[e(t.get("tid")), e(t.get("plan")), f"<b>{e(t.get('symbol'))}</b>", e(t.get("setup")), e(t.get("direction")),
                   e(t.get("instrument")), e(t.get("origin")), e(t.get("armed")),
                   f'<span class="badge {OUTCOME_BADGE.get(str(t.get("outcome")), "")}">{e(t.get("outcome"))}</span>',
                   f"<span class='small'>{e(t.get('detail'))}</span>"] for t in pd.triggers])
    ref = table(["Trigger", "Plan", "Symbol", "Setup", "Reason"],
                [[e(r.get("tid")), e(r.get("plan")), e(r.get("symbol")), e(r.get("setup")), e(r.get("reason"))]
                 for r in pd.refused])
    counts: dict[str, int] = {}
    for t in pd.triggers:
        counts[str(t.get("outcome"))] = counts.get(str(t.get("outcome")), 0) + 1
    summary = ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "none"
    out.append(card(f"Triggers ({summary}; {len(pd.refused)} refused at the plan)", trig + "<h3>Refused at the plan</h3>" + ref,
                    "plan_triggers"))
    weekly = (feed.get("board") or {}).get("refusal_lines") or []
    if weekly:
        out.append(card("Refusals at the plan, by reason and week", "<pre>" + e("\n".join(weekly)) + "</pre>",
                        "plan_refusals"))
    return layout("/plan", "Plan and thesis", "".join(out), feed, now)


# -- d. Trades: story cards and the case file (human rulings 2026-12-10, items 14 and steps 1-2) ----

PROCESS_WORDS = {"right_reason": ("right for the right reason", "b-good"), "right_luck": ("right, by luck", "b-na"),
                 "wrong_reason": ("wrong: the thesis failed", "b-bad"), "wrong_luck": ("wrong, by luck", "b-na"),
                 "unclear": ("unclear", "b-na")}
SHOW = (("trades", "AI trader trades"), ("ideas", "Ideas not taken"), ("main", "Main book"))


def _words(text: Any) -> str:
    """snake_case as words (split and join: the web modules never call a
    method named replace, by fence)."""
    return " ".join(str(text or "").split("_"))


def _part(parts: list[dict], name: str) -> Optional[dict]:
    return next(((x.get("data") or {}) for x in parts if x.get("part") == name), None)


def _folder(case: str) -> str:
    from lab.library import folder

    return folder(case)


def _lesson_text(parts: list[dict], review: Optional[dict]) -> str:
    """The post-mortem's own lesson, else the one backfilled for it."""
    return str((review or {}).get("lesson") or (_part(parts, "lesson") or {}).get("lesson") or "")


def _review_line(review: Optional[dict], lesson: str = "") -> str:
    if not review:
        return ""
    words, badge = PROCESS_WORDS.get(str(review.get("process")), (str(review.get("process") or ""), "b-na"))
    lesson = lesson or str(review.get("lesson") or "")
    text = (f"<b>Lesson:</b> {e(lesson)}" if lesson else
            "<span class='muted'>No lesson: written before the lesson field.</span>")
    return f"<p class='lesson'>{text} <span class='badge {badge}'>{e(words)}</span></p>"


def _live_line(live: dict) -> str:
    skip = live.get("skip")
    if skip == "before mirroring began":
        return "<p class='small muted'>Live: before mirroring began.</p>"
    if skip:
        return f"<p class='small'>Live: not copied, because {e(dg.SKIP_WORDS.get(skip, live.get('why') or skip))}.</p>"
    copy = {"stock": "the same shares", "proxy": "its stock (a stand-in for the option)",
            "inverse": "an inverse fund (a stand-in for the put)", "native": "the same option"}.get(
        str(live.get("copy")), str(live.get("copy") or "a copy"))
    result = rr(live.get("r")) if live.get("closed") else "still open"
    return f"<p class='small'>Live: copied as {e(copy)}, {result}.</p>"


def _when(at: datetime) -> str:
    return f"{at:%a %b} {at.day}, {at:%H:%M}"


def _trade_story(r: dict, parts: list[dict]) -> str:
    closed = r["closed"] is not None
    tone_ = dg.tone(r["r"]) if closed and r["r"] is not None else "flat"
    setup = dg.SETUP_WORDS.get(r["setup"]) or _words(r["setup"])
    head = f"<h3><span><b>{e(r['symbol'])}</b></span><span class='small muted'>{e(_when(r['opened']))}</span></h3>"
    what = dg._capital(dg._what(r)) + (f", on {setup}" if setup else "") + "."
    badges = "".join(f" <span class='badge'>{e(b)}</span>" for b in
                     (("contrarian",) if r["contrarian"] else ()) + ((_words(r["origin"]),) if r["origin"] else ()))
    reason = dg._reason(r["thesis"], 160)
    under = "underlying " if r["instrument"] in ("call", "put") else ""
    plan = (f"Plan: in at {_num(r['entry'])}, {under}stop {_num(r['stop'])}, {under}target {_num(r['target'])}"
            + (f", {e(r['horizon'])} horizon" if r["horizon"] else "")
            + (f", confidence {e(r['confidence'])}" if r["confidence"] is not None else "") + ".")
    if closed:
        how = dg.EXIT_WORDS.get(r["exit_reason"], _words(r["exit_reason"]))
        happened = f"<p>Closed {e(how)}: {rr(r['r'])} ({usd(r['pnl'])}).</p>"
    else:
        happened = "<p><span class='badge b-warn'>open</span> Still open.</p>"
    return (f"<li><i class='tdot {tone_}'></i><article class='scard'>{head}<p>{e(what)}{badges}</p>"
            + (f"<p><b>Why:</b> {e(reason)}.</p>" if reason else "")
            + f"<p class='small muted'>{plan}</p>{happened}"
            + _review_line(_part(parts, "review"), _lesson_text(parts, _part(parts, "review")))
            + f"{_live_line(r['live'])}"
            + f"<p class='small'><a href='/case?id={e(_folder(r['pid']))}'>Full case file &rarr;</a></p></article></li>")


def _idea_story(row: dict, parts: list[dict]) -> str:
    pre = _part(parts, "pre_trade") or {}
    prop = pre.get("proposal") or {}
    refusal = pre.get("refusal") or {}
    grade = _part(parts, "grade")
    at = views._local_time(row.get("at")) if row.get("at") else ""
    head = (f"<h3><span><b>{e(prop.get('symbol') or row.get('symbol'))}</b></span>"
            f"<span class='small muted'>{e(prop.get('day') or '')} {e(prop.get('scan') or at)}</span></h3>")
    kind = {"call": "a call option", "put": "a put option", "etf": "a fund", "stock": "shares"}.get(
        str(prop.get("instrument")), str(prop.get("instrument") or ""))
    lines = [f"<p>Proposed {e(prop.get('direction') or '')} through {e(kind)}; "
             f"not taken: {e(dg._reason(str(refusal.get('reason') or prop.get('reason') or ''), 140) or 'no reason recorded')}.</p>"]
    reason = dg._reason(str(prop.get("thesis") or ""), 160)
    if reason:
        lines.append(f"<p><b>Why it was proposed:</b> {e(reason)}.</p>")
    if grade and grade.get("excess") is not None:
        points = float(grade["excess"])
        made, spy = pct(_pc(grade.get("return_pct"))), pct(_pc(grade.get("spy_pct")), color=False)
        lines.append(f"<p>At its horizon ({e(grade.get('sessions'))} session(s), to {e(grade.get('resolved'))}) the idea "
                     f"made {made} against SPY's {spy}: {points:+.2f} points against SPY.</p>")
    else:
        lines.append("<p class='small muted'>Not graded yet: it is graded at its stated horizon.</p>")
    return (f"<li><i class='tdot flat'></i><article class='scard'>{head}{''.join(lines)}"
            + _review_line(_part(parts, "review"), _lesson_text(parts, _part(parts, "review")))
            + f"<p class='small'><a href='/case?id={e(row.get('folder') or _folder(row['case']))}'>Full case file &rarr;"
            f"</a></p></article></li>")


def _pc(value: Any) -> Optional[float]:
    """A percent figure (2.5 = 2.5%) as the fraction ``pct`` renders."""
    try:
        return None if value is None else float(value) / 100
    except (TypeError, ValueError):
        return None


def _main_story(c: dict) -> str:
    excess = c.get("excess")
    tone_ = dg.tone(excess)
    head = (f"<h3><span><b>{e(c.get('symbol') or '?')}</b></span>"
            f"<span class='small muted'>{e(c.get('opened') or '')} to {e(c.get('resolved_at') or '')}</span></h3>")
    source = _words(c.get("source"))
    lines = [f"<p>A judged {e(c.get('direction') or '')} trade from {e(source)}"
             + (f", confidence {e(c.get('confidence'))}" if c.get("confidence") is not None else "") + ".</p>"]
    reason = dg._reason(str(c.get("thesis") or ""), 160)
    if reason:
        lines.append(f"<p><b>Why:</b> {e(reason)}.</p>")
    if excess is not None:
        lines.append(f"<p>Against SPY over its life: <span class='{tone_}'>{float(excess):+.2f} points</span>.</p>")
    lines.append(f"<p class='small'>{e(c.get('actual') or '')}</p>")
    return (f"<li><i class='tdot {tone_}'></i><article class='scard'>{head}{''.join(lines)}"
            f"{_review_line(c)}</article></li>")


def trades(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    show = q.get("show") or "trades"
    seg = "<p class='seg'>" + " · ".join(
        f"<b>{e(label)}</b>" if key == show else f"<a href='/trades?show={key}'>{e(label)}</a>"
        for key, label in SHOW) + "</p>"
    start, end = _d(q.get("from")), _d(q.get("to"))
    if show == "ideas":
        index = src.library_index()
        opened = [r for r in index if r.get("event") == "opened" and r.get("kind") == "refused"]
        days = [(r, _d(str(r.get("case", ""))[5:15]) or _d(r.get("at"))) for r in opened]
        shown = [r for r, d in sorted(days, key=lambda x: str(x[0].get("at")), reverse=True)
                 if (start is None or (d and d >= start)) and (end is None or (d and d <= end))]
        form = (f'<form class="filters" method="get" action="/trades"><input type="hidden" name="show" value="ideas">'
                f'<label>from<input type="date" name="from" value="{e(start or "")}"></label>'
                f'<label>to<input type="date" name="to" value="{e(end or "")}"></label>'
                '<button type="submit">filter</button></form>')
        if not index:
            body = ("<p class='muted'>The case files are written by the AI trader's unit, from its next session start. "
                    "Ideas not taken appear here then.</p>")
        else:
            body = (f"<p>{len(shown)} ideas not taken (refused, or placed and never filled), each graded at its own "
                    "horizon against SPY.</p><ol class='story'>"
                    + "".join(_idea_story(r, src.library_case(str(r.get("folder") or ""))) for r in shown[:60]) + "</ol>"
                    + (f"<p class='small muted'>The newest 60 of {len(shown)}; narrow the dates for the rest.</p>"
                       if len(shown) > 60 else ""))
        return layout("/trades", "Trades", card("Ideas not taken", seg + form + body, "trades_ideas"), feed, now)
    if show == "main":
        cases = list(((feed.get("learning") or {}).get("main_cases")) or [])
        shown = [c for c in cases if (start is None or (_d(c.get("opened")) or start) >= start)
                 and (end is None or (_d(c.get("opened")) or end) <= end)]
        body = ("<ol class='story'>" + "".join(_main_story(c) for c in shown) + "</ol>" if shown else
                "<p class='muted'>No closed main-book judged trade has a post-mortem yet.</p>")
        return layout("/trades", "Trades", card("Main book: judged trades, closed", seg + body, "trades_main"),
                      feed, now)
    rows = views.trades(src.ledger("ai-trader"), src.ledger("live-mirror"))
    setups = sorted({r["setup"] for r in rows if r["setup"]})
    instruments = sorted({r["instrument"] for r in rows if r["instrument"]})
    setup = q.get("setup") if q.get("setup") in setups else ""
    instrument = q.get("instrument") if q.get("instrument") in instruments else ""
    shown = [r for r in rows if (start is None or r["opened"].date() >= start) and (end is None or r["opened"].date() <= end)
             and (not setup or r["setup"] == setup) and (not instrument or r["instrument"] == instrument)]

    def options(name: str, values: list[str], chosen: str) -> str:
        return (f'<label>{e(name)}<select name="{e(name)}"><option value="">all</option>'
                + "".join(f'<option{" selected" if v == chosen else ""}>{e(v)}</option>' for v in values) + "</select></label>")

    form = (f'<form class="filters" method="get" action="/trades">'
            f'<label>from<input type="date" name="from" value="{e(start or "")}"></label>'
            f'<label>to<input type="date" name="to" value="{e(end or "")}"></label>'
            + options("setup", setups, setup) + options("instrument", instruments, instrument)
            + '<button type="submit">filter</button></form>')
    closed = [r["r"] for r in shown if r["r"] is not None]
    lives = [r["live"]["r"] for r in shown if r["live"].get("r") is not None]
    summary = (f"<p>{len(shown)} trades shown; {len(closed)} closed with R, mean "
               f"{rr(sum(closed) / len(closed) if closed else None)}; live copies closed {len(lives)}, mean "
               f"{rr(sum(lives) / len(lives) if lives else None)}.</p>")
    stories = "".join(_trade_story(r, src.library_case(_folder(r["pid"]))) for r in shown[:60])
    more = (f"<p class='small muted'>The newest 60 of {len(shown)}; narrow the dates or the setup for the rest.</p>"
            if len(shown) > 60 else "")
    return layout("/trades", "Trades", card("AI trader trades and their live copies",
                                            seg + form + summary + f"<ol class='story'>{stories}</ol>" + more,
                                            "trades"), feed, now)


def _et_long(stamp: Any) -> Optional[str]:
    """An ISO time as "Wed Dec 2, 14:46 ET"; anything else as it is."""
    try:
        at = datetime.fromisoformat(str(stamp)).astimezone(views.NY)
    except (TypeError, ValueError):
        return None if stamp in (None, "") else str(stamp)
    return f"{at:%a %b} {at.day}, {at:%H:%M} ET"


def _val(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return e(json.dumps(value, default=str, sort_keys=True))
    return e(value)


def _facts(pairs: list[tuple[str, Any]]) -> str:
    rows = [(k, v) for k, v in pairs if v not in (None, "", [], {})]
    if not rows:
        return "<p class='muted'>Nothing recorded.</p>"
    return "<dl class='facts'>" + "".join(f"<dt>{e(k)}</dt><dd>{_val(v)}</dd>" for k, v in rows) + "</dl>"


def case(src: views.Sources, q: dict, now: datetime) -> str:
    """One case file, every part, as recorded (human rulings 2026-12-10)."""
    feed = src.feed()
    name = q.get("id") or ""
    parts = src.library_case(name)
    back = "<p class='small'><a href='/trades'>&larr; Trades</a></p>"
    if not parts:
        return layout("/trades", "Case file", card("No such case file", back + (
            "<p class='muted'>Choose a trade or an idea on the Trades tab. Case files are written by the AI trader's "
            "unit at each session's start, every 15 minutes and at the close.</p>"), "case_summary"), feed, now)
    pre = _part(parts, "pre_trade") or {}
    plan = pre.get("plan") or {}
    prop = pre.get("proposal") or {}
    refusal = pre.get("refusal") or {}
    symbol = plan.get("symbol") or prop.get("symbol") or "?"
    kind = "AI trader trade" if plan else "Idea not taken"
    out = [card(f"{symbol}: {kind}", back + _facts([
        ("Case", parts[0].get("case")), ("Opened" if plan else "Proposed", _et_long(plan.get("at") or refusal.get("at"))),
        ("Instrument", plan.get("instrument") or prop.get("instrument")),
        ("Setup", plan.get("setup")), ("Origin", plan.get("origin")), ("Entry", plan.get("entry_mode")),
        ("Horizon", plan.get("horizon") or prop.get("horizon")),
        ("Confidence", plan.get("confidence") if plan else prop.get("confidence")),
        ("Not taken because", refusal.get("reason")),
        ("Parts recorded", ", ".join(dict.fromkeys(str(x.get("part")) for x in parts)))]), "case_summary")]
    trig = pre.get("trigger") or {}
    regime = (pre.get("plan_pass") or {}).get("regime") or trig.get("regime")
    scan = pre.get("scan_pass") or {}
    idea = scan.get("idea") or refusal.get("idea") or {}
    context = pre.get("context") or {}
    move = pre.get("move_since_public") or {}
    before = _facts([
        ("Thesis", plan.get("thesis") or prop.get("thesis")), ("Catalyst", plan.get("catalyst") or prop.get("catalyst")),
        ("Invalidation", plan.get("invalidation")),
        ("Stop", f"{plan.get('stop')} ({plan.get('stop_pct')}% away)" if plan.get("stop") else
         (f"{prop.get('stop_pct')}% away" if prop.get("stop_pct") else None)),
        ("Target", f"{plan.get('target')} ({plan.get('target_pct')}% away)" if plan.get("target") else
         (f"{prop.get('target_pct')}% away" if prop.get("target_pct") else None)),
        ("Expressed as", plan.get("expressed_as")), ("Contrarian", plan.get("contrarian_reason")),
        ("Theme", plan.get("theme") or prop.get("theme")),
        ("Regime call", (regime or {}).get("reasoning") if isinstance(regime, dict) else regime),
        ("Regime inputs", (pre.get("plan_pass") or {}).get("regime_inputs")),
        ("Trigger", trig.get("trigger")), ("Trigger fired", plan.get("trigger_detail")),
        ("Market view (scan)", scan.get("market_view")), ("Brief arm", scan.get("brief_arm") or prop.get("brief_arm")),
        ("Brief items it drew on", idea.get("brief_items") if isinstance(idea, dict) else None),
        ("Intraday context", (context.get("item") or {}).get("context")),
        ("Confirm step", (context.get("decision") or {}).get("reason")),
        ("Move since public", move.get("status")), ("Headlines seen", move.get("first_headlines")),
        ("Premium check", [x.get("detail") for x in pre.get("premium_check") or []]),
        ("Moved since the prior close", f"{prop.get('moved_since_close'):+.2f}%" if isinstance(
            prop.get("moved_since_close"), (int, float)) else None),
        ("Search transcript", (pre.get("plan_pass") or scan).get("transcript_hash"))])
    out.append(card("Before the trade" if plan else "The idea and its refusal", before, "case_before"))
    news = (pre.get("plan_pass") or scan).get("news") or []
    if news:
        out.append(card("News the pass saw", news_list(news), "case_news"))
    fills =[x for x in parts if x.get("part") == "fill"]
    if fills:
        out.append(card("Fills", table(["When (ET)", "Side", "Why", "Quantity", "Price"], [
            [e(_et(str(x.get("at") or ""))), e(x["data"].get("side")), e(x["data"].get("reason")),
             e(x["data"].get("filled_qty")), e(x["data"].get("avg_price"))] for x in fills], frozenset({3, 4})), "case_fills"))
    checks = [x for x in parts if x.get("part") == "thesis_check"]
    if checks:
        slots = {"open": "09:50, held overnight", "midday": "12:30"}
        out.append(card("Daily thesis checks (log-only)", table(["When (ET)", "Check", "Verdict", "Would", "Why"], [
            [e(_et(str(x.get("at") or ""))), e(slots.get(str(x["data"].get("slot")), x["data"].get("slot"))),
             e(x["data"].get("verdict")), e(x["data"].get("action")), e(x["data"].get("reason"))] for x in checks]),
            "case_thesis"))
    exit_ = _part(parts, "exit")
    if exit_ is not None:
        how = dg.EXIT_WORDS.get(str(exit_.get("reason")), _words(exit_.get("reason")))
        out.append(card("Exit", _facts([("How", how), ("Result per unit of risk", None if exit_.get("r") is None else
                                                         f"{exit_['r']:+.2f}R"),
                                        ("Result", usd(exit_.get("pnl")) if exit_.get("pnl") is not None else None),
                                        ("Risk at entry, share of the account", None if exit_.get("risk_nav_share") is None
                                         else f"{exit_['risk_nav_share']:.2%}"),
                                        ("Exit-rule shadow rows", len(exit_.get("exit_shadow") or []) or None)]), "case_exit"))
    live = _part(parts, "live")
    if live is not None:
        out.append(card("Live copy", _facts([
            ("Copied", "yes" if live.get("copied") else "no"), ("As", live.get("copy")),
            ("Live result per unit of risk", None if live.get("live_r") is None else f"{live['live_r']:+.2f}R"),
            ("Why not", live.get("why") or (live.get("reason") if not live.get("copied") else None))]), "case_live"))
    grade = _part(parts, "grade")
    if grade is not None:
        out.append(card("Graded at its horizon", _facts([
            ("Status", grade.get("status")), ("Resolved", grade.get("resolved")), ("Sessions", grade.get("sessions")),
            ("Return", None if grade.get("return_pct") is None else f"{float(grade['return_pct']):+.2f}%"),
            ("SPY", None if grade.get("spy_pct") is None else f"{float(grade['spy_pct']):+.2f}%"),
            ("Against SPY", None if grade.get("excess") is None else f"{float(grade['excess']):+.2f} points")]),
            "case_grade"))
    review = _part(parts, "review")
    if review is not None:
        words = PROCESS_WORDS.get(str(review.get("process")), (review.get("process"), ""))[0]
        out.append(card("Post-mortem", _facts([
            ("Verdict", words), ("Lesson", _lesson_text(parts, review) or "none (written before the lesson field)"),
            ("Expected", review.get("expected")), ("Actual", review.get("actual")),
            ("Post-mortem", review.get("post_mortem")), ("Written", review.get("written_at"))]), "case_review"))
    out.append(card("The record as written", "<details><summary>every part, as JSON</summary><pre>"
                    + e("\n".join(json.dumps(x, default=str, sort_keys=True, indent=1) for x in parts))
                    + "</pre></details>", "case_raw"))
    return layout("/trades", f"Case file: {symbol}", "".join(out), feed, now)


def _num(v: Optional[float]) -> str:
    return '<span class="muted">-</span>' if v is None else f"{v:,.2f}"


# -- e. Returns ------------------------------------------------------------------------------

RANGES = {"all": None, "3m": 92, "1m": 31}


def returns(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    rng = q.get("range") if q.get("range") in RANGES else "all"
    today = now.astimezone(views.NY).date()
    start = None if RANGES[rng] is None else today - timedelta(days=RANGES[rng])
    picker = " ".join(f'<a class="badge{" b-good" if k == rng else ""}" href="/returns?range={k}">{k}</a>' for k in RANGES)
    spy, qqq, spmo = _series(feed, "spy"), _series(feed, "qqq"), _series(feed, "spmo")
    charts, dds = [], []
    for key, label, _, series_key in ACCOUNT_ROWS:
        s = _series(feed, series_key)
        if start is not None:
            s = {d: v for d, v in s.items() if d >= start}
        if len(s) < 2:
            continue
        first, last = min(s), max(s)

        def bench(b: dict) -> dict:
            base = [d for d in b if d <= first]
            sub = {d: v for d, v in b.items() if first <= d <= last}
            if base:
                sub[first] = b[max(base)]
            return svg.rebase(sub)

        charts.append(svg.line_chart(f"{label}: return since {first}", [
            (label, 1, svg.rebase(s)), ("SPY", 2, bench(spy)), ("QQQ", 3, bench(qqq)), ("SPMO", 4, bench(spmo))],
            chart_id=f"r-{key}"))
        dds.append(svg.line_chart(f"{label}: drawdown from peak", [(label, 1, svg.drawdown(s))], area=True,
                                  chart_id=f"d-{key}"))
    paper = src.ledger("ai-trader")
    from lab import twins

    paper_r = [p["r"] for p in twins.paper_positions(paper).values() if p["r"] is not None]
    live_r = views.live_rs(src.ledger("live-mirror"), paper)
    edges = [-3, -2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2, 3, 5]
    hist = svg.histogram("R per closed trade (each end bin holds everything beyond it)",
                         [("AI trader (paper)", 1, paper_r), ("Live mirror", 2, live_r)], edges=edges)
    twin = (feed.get("board") or {}).get("twin_lines") or []
    body = (f"<p>Range: {picker}</p>"
            + card("Equity curves against SPY, QQQ and SPMO", f"<div class='grid2'>{''.join(charts)}</div>"
                   "<p class='small muted'>Each account from its own first day in the range; the benchmarks from the "
                   "same close. The live mirror's line is time-weighted around deposits (the goals scorecard's index).</p>",
                   "returns_equity")
            + card("Drawdowns", f"<div class='grid2'>{''.join(dds)}</div>", "returns_drawdowns")
            + card("R distribution", hist + ("<pre>" + e("\n".join(twin)) + "</pre>" if twin else ""), "returns_r"))
    return layout("/returns", "Returns", body, feed, now)


ACCOUNT_ROWS = (("ai", "AI trader", "", "ai"), ("live", "Live mirror", "", "live_index"),
                ("main", "Main book", "", "main"), ("momentum", "Momentum sleeve", "", "momentum"),
                ("ladder", "Leverage ladder", "", "ladder"))


# -- f. Momentum -----------------------------------------------------------------------------

BOOK_LABELS = {"SPMO": "SPMO (the fund, closes)", "SPY": "SPY (closes)",
               "spmo": "spmo shadow (holds SPMO, modelled at 10 bp a side)"}


def momentum(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    m = feed.get("momentum") or {}
    out = []
    daily = m.get("daily") or {}
    books = sorted(set((daily.get("since") or {})) | set(daily.get("today") or {}))
    key = lambda b: (b != "v1.1 live", b != "v1.1 modelled (plan at closes)", b != "SPMO", b != "SPY", b)  # noqa: E731
    rows = [[f"<b>{e(b)}</b>" if b == "v1.1 live" else e(BOOK_LABELS.get(b, b)), pct((daily.get("today") or {}).get(b)),
             pct((daily.get("week") or {}).get(b)), pct((daily.get("since") or {}).get(b))] for b in sorted(books, key=key)]
    out.append(card(f"v1.1 against each shadow and SPMO (through {daily.get('day', 'n/a')}; started {daily.get('started', 'n/a')})",
                    table(["Book", "Day", "Week to date", "Since start"], rows, frozenset({1, 2, 3})), "momentum_books"))
    since = {date.fromisoformat(d): v for d, v in (m.get("since") or {}).items()}
    lines = []
    for slot, book in ((1, "v1.1 live"), (2, "SPMO"), (3, "v1.1 modelled (plan at closes)")):
        pts = {d: float(v[book]) for d, v in since.items() if v.get(book) is not None}
        lines.append((BOOK_LABELS.get(book, book), slot, pts))
    out.append(card("Since start", svg.line_chart("v1.1 live, its modelled book and SPMO since the sleeve's start",
                                                  lines, chart_id="mom"), "momentum_since"))
    holdings = m.get("holdings") or []
    total = sum(h.get("value") or 0 for h in holdings)
    out.append(card(f"Holdings ({len(holdings)} names, {usd(total)})", table(
        ["Symbol", "Shares", "Cost", "Value", "Gain", "Weight", "Since"],
        [[f"<b>{e(h['symbol'])}</b>", f"{h['quantity']:,.3f}", usd(h["cost"]), usd(h.get("value")),
          pct(None if not h.get("value") or not h["cost"] else h["value"] / h["cost"] - 1),
          "n/a" if not total or h.get("value") is None else f"{h['value'] / total:.1%}", e(h.get("first"))]
         for h in holdings], frozenset({1, 2, 3, 4, 5}))
        + "<p class='small muted'>Net momentum fills from the audit log, valued at the broker's price for the name.</p>",
        "momentum_holdings"))
    plan = m.get("plan") or {}
    if plan:
        targets = views._obj(plan.get("targets")) or []
        sold = views._obj(plan.get("sold")) or {}
        vetoed = views._obj(plan.get("vetoed")) or {}
        state = m.get("state") or {}
        out.append(card(f"Plan {plan.get('month')} (rebalance {plan.get('rebalance_date')}, data through "
                        f"{plan.get('data_through')})",
                        f"<p class='small'>Buys allowed: {e(plan.get('buys_allowed'))}; exposure {e(plan.get('exposure'))}; "
                        f"{e(state.get('note'))}</p>"
                        + table(["Rank", "Symbol", "Weight", "Sector"],
                                [[e(t.get("rank")), f"<b>{e(t.get('symbol'))}</b>", f"{float(t.get('weight') or 0):.1%}",
                                  e(t.get("sector"))] for t in targets if isinstance(t, dict)], frozenset({0, 2}))
                        + "<h3>Sold</h3>" + table(["Symbol", "Why"], [[e(k), e(v)] for k, v in dict(sold).items()])
                        + "<h3>Vetoed</h3>" + table(["Symbol", "Why"], [[e(k), e(v)] for k, v in dict(vetoed).items()]),
                        "momentum_plan"))
    return layout("/momentum", "Momentum sleeve", "".join(out), feed, now)


# -- g. Learning -----------------------------------------------------------------------------

def learning(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    lr = feed.get("learning") or {}
    out = [card(f"Intelligence scorecard ({lr.get('journal', 0)} journal cases, {lr.get('grades', 0)} ideas graded)",
                "<pre>" + e("\n".join(lr.get("scorecard") or ["n/a"])) + "</pre>"
                + ("<details><summary>detail by month</summary><pre>" + e("\n".join(lr.get("scorecard_detail") or []))
                   + "</pre></details>" if lr.get("scorecard_detail") else ""), "learning_scorecard")]
    out.append(card("Flagged patterns", "<ul>" + "".join(f"<li>{e(f)}</li>" for f in lr.get("flagged") or [])
                    + "</ul>" if lr.get("flagged") else "<p class='muted'>None flagged.</p>", "learning_flagged"))
    out.append(card("Hypotheses and their shadows", table(
        ["Id", "Proposed", "Account", "Kind", "Rule", "n", "Advantage", "State"],
        [[e(h["id"]), e(h["proposed_at"][:10]), e(h["account"]), e(h["kind"]), e(h["rule"]), e(h["n"]),
          "n/a" if h.get("advantage") is None else f"{h['advantage']:+.2f} pts",
          '<span class="badge b-good">eligible</span>' if h.get("eligible") else
          '<span class="badge">ahead</span>' if h.get("ahead") else '<span class="badge b-na">behind</span>']
         for h in lr.get("hypotheses") or []], frozenset({5, 6})), "learning_hypotheses"))
    out.append(card("Playbook", table(["Id", "Account", "Lesson", "Evidence"],
                                      [[e(p["id"]), e(p["account"]), e(p["lesson"]) + (
                                          " <span class='badge b-warn'>rule proposal</span>" if p.get("rule_proposal") else ""),
                                        e(p.get("evidence"))] for p in lr.get("playbook") or []]), "learning_playbook"))
    if lr.get("mining"):
        out.append(card("Pattern mining", "<details><summary>the full tally</summary><pre>" + e(lr["mining"])
                        + "</pre></details>", "learning_mining"))
    reviews = feed.get("reviews") or []
    if reviews:
        months = [r["month"] for r in reviews]
        chosen = q.get("month") if q.get("month") in months else months[-1]
        picker = " ".join(f'<a class="badge{" b-good" if m == chosen else ""}" href="/learning?month={e(m)}">{e(m)}</a>'
                          for m in months)
        text = next(r["text"] for r in reviews if r["month"] == chosen)
        out.append(card("Monthly AI trader reviews", f"<p>{picker}</p><pre>{e(text)}</pre>", "learning_reviews"))
    return layout("/learning", "Learning", "".join(out), feed, now)


# -- h. System health ------------------------------------------------------------------------

_data_gap = dg.data_gap      # one definition: the Digest's status line counts the same cards


def health(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    out = []
    errors = feed.get("errors") or []
    if errors:
        out.append(card("Feed sections that failed", "<ul>" + "".join(f"<li>{e(x)}</li>" for x in errors) + "</ul>", "health_errors"))
    alerts = feed.get("alerts") or []
    healed = sorted([{"at": a["at"], "what": "data back", "target": f"{a.get('source')}: {a.get('resolves')}"
                      + (f" ({a['key']})" if a.get("key") else ""), "outcome": "fixed"}
                     for a in alerts if a.get("resolves")]
                    + [{"at": r.get("at"), "what": {"T1-restart": "restart", "T1-recheck": "check re-run"}.get(
                        str(r.get("id")), str(r.get("id"))), "target": r.get("target"), "outcome": r.get("outcome"),
                        "text": r.get("text")} for r in feed.get("selfheal") or []],
                    key=lambda r: str(r["at"]), reverse=True)
    out.append(card(f"Self-healing, last 14 days ({len(healed)})", table(
        ["When (ET)", "What", "Where", "Outcome"],
        [[e(_et(r["at"])), e(r["what"]), e(r.get("text") or r["target"]),
          f'<span class="badge {"b-good" if r["outcome"] == "fixed" else "b-na" if r["outcome"] == "restarted" else "b-bad"}">'
          f'{e(r["outcome"])}</span>'] for r in healed[:100]]) if healed else "<p class='note'>Nothing needed fixing.</p>",
        "health_selfheal"))
    for scope in ("system", "user"):
        units = (feed.get("units") or {}).get(scope) or []
        rows = []
        for u in sorted(units, key=lambda u: u.get("Id", "")):
            ok = u.get("Result") in ("success", "") and u.get("ActiveState") != "failed"
            rows.append([e(u.get("Id")), e(f"{u.get('ActiveState')}/{u.get('SubState')}"),
                         ('<span class="badge b-na">not installed</span>' if u.get("LoadState") == "not-found" else f'<span class="badge {"b-good" if ok else "b-bad"}">{e(u.get("Result") or "-")}</span>'),
                         e(u.get("ExecMainStartTimestamp") or u.get("LastTriggerUSec") or ""),
                         e(u.get("ExecMainExitTimestamp") or ""), e(u.get("NextElapseUSecRealtime") or "")])
        out.append(card(f"{scope.title()} units and timers", table(
            ["Unit", "State", "Result", "Last start / trigger", "Last exit", "Next run"], rows), "health_units"))
    channel = q.get("channel") if q.get("channel") in ("urgent", "reports", "data", "failed") else ""
    alerts = feed.get("alerts") or []
    pick = {"urgent": lambda a: "urgent" in str(a.get("channel")).lower(),
            "reports": lambda a: "reports" in str(a.get("channel")).lower(),
            "data": _data_gap,
            "failed": lambda a: not a.get("delivered")}.get(channel, lambda a: True)
    picker = " ".join(f'<a class="badge{" b-good" if c == channel else ""}" href="/health?channel={c}">{c or "all"}</a>'
                      for c in ("", "urgent", "reports", "data", "failed"))
    shown = [a for a in alerts if pick(a)][:300]
    out.append(card(f"Alert ledger, last 14 days ({len(shown)} shown)", f"<p>{picker}</p>" + table(
        ["When (ET)", "Source", "Channel", "Card", "Delivered"],
        [[e(_et(a["at"])), e(a.get("source")), e(a.get("channel")), e(a.get("title")),
          '<span class="badge b-good">yes</span>' if a.get("delivered") else f'<span class="badge b-bad">FAILED</span> {e(a.get("reason"))}']
         for a in shown]), "health_alerts"))
    gaps = [a for a in alerts if _data_gap(a)]
    out.append(card(f"Data-gap cards, last 14 days ({len(gaps)})", table(
        ["When (ET)", "Source", "Card"], [[e(_et(a["at"])), e(a.get("source")), e(a.get("title"))] for a in gaps[:100]]), "health_gaps"))
    return layout("/health", "System health", "".join(out), feed, now)


# -- Guide -----------------------------------------------------------------------------------

def guide(src: views.Sources, q: dict, now: datetime) -> str:
    """Plain English: the three experiments, what each tab answers, and the
    glossary (static text from ``explain``)."""
    feed = src.feed()
    exps = "".join(f"<h3>{e(title)}</h3><p>{e(what)}</p><p class='small muted'>See: {e(where)}</p>"
                   for title, what, where in explain.EXPERIMENTS)
    answers = dict(explain.TABS)
    tabs = "".join(f"<dt><a href='{href}'>{e(name)}</a></dt><dd>{e(answers[name])}</dd>" for href, name in NAV)
    terms = "".join(f"<dt>{e(term)}</dt><dd>{e(what)}</dd><dd class='good'>Good looks like: {e(good)}</dd>"
                    for term, what, good in explain.GLOSSARY)
    body = ('<div class="prose">'
            + card("The three experiments", exps, "guide_experiments")
            + card("What each tab answers", f"<dl class='terms'>{tabs}</dl>", "guide_tabs")
            + card("Glossary", f"<dl class='terms'>{terms}</dl>", "guide_glossary") + "</div>")
    return layout("/guide", "Guide", body, feed, now)


# -- Experiments -----------------------------------------------------------------------------

def experiments(src: views.Sources, q: dict, now: datetime) -> str:
    """One card per active experiment or pending decision (progress computed
    by the feed from ``config/experiments.yaml`` and the ledgers), then the
    closed ones with their verdicts."""
    feed = src.feed()
    data = feed.get("experiments") or {}
    out = []
    active = data.get("active") or []
    if not active:
        out.append("<p class='muted'>No experiment data in the feed yet (it is computed on the feed's next run).</p>")
    for c in active:
        frac = c.get("fraction")
        bar = ("" if frac is None else
               f'<div class="prog" role="progressbar" aria-valuemin="0" aria-valuemax="100" '
               f'aria-valuenow="{frac * 100:.0f}"><i class="{"full" if frac >= 1 else ""}" '
               f'style="width:{max(frac, 0.02) * 100:.0f}%"></i></div>')
        started = _d(c.get("started"))
        body = (bar + (f"<p class='small muted'>{e(c.get('count'))}</p>" if c.get("count") else "")
                + (f"<p><b>{e(c.get('status'))}</b></p>" if c.get("status") else "")
                + f"<p><span class='lbl'>Started</span>{e(f'{started:%b} {started.day}, {started.year}' if started else 'not yet')}</p>"
                + f"<p><span class='lbl'>What is measured</span>{e(c.get('measures'))}</p>"
                + f"<p><span class='lbl'>How it is decided</span>{e(c.get('rule'))}</p>")
        out.append(f'<div class="exp">{card(c.get("title") or "", body, "experiment")}</div>')
    closed = data.get("closed") or []
    if closed:
        out.append(card("Closed, with their verdicts", "<dl class='terms'>" + "".join(
            f"<dt>{e(c.get('title'))} <span class='small muted'>({e(c.get('ran'))})</span></dt><dd>{e(c.get('verdict'))}</dd>"
            for c in closed) + "</dl>", "experiments_closed"))
    return layout("/experiments", "Experiments", '<div class="prose">' + "".join(out) + "</div>", feed, now)


# -- More (the phone's fourth tab) -----------------------------------------------------------

def more(src: views.Sources, q: dict, now: datetime) -> str:
    """Every tab the phone's bottom nav does not carry, with what it answers."""
    feed = src.feed()
    answers = dict(explain.TABS)
    items = "".join(f'<li><a href="{href}"><b>{e(label)}</b><span>{e(answers[label])}</span></a></li>'
                    for href, label in MORE)
    return layout("/more", "More", card("The other tabs", f"<ul class='more'>{items}</ul>", "more"), feed, now)


# -- Actions (steps 5b-5c): the preview, the refusal, what happened, the controls -------------

#: a kill-switch row's label prefix -> the account a button acts on
KILL_ACCOUNT = (("AUTONOMOUS AI TRADER", "ai-trader"), ("LEVERAGE LADDER", "ladder"), ("Live mirror", "live-mirror"),
                ("Main book: kill switch", "main"))
#: (action, account or "lab") -> (what it does, what could go wrong)
WHAT = {
    ("halt", "main"): (
        "Trips the main book's kill switch and cancels every open order at the broker. The main book opens nothing "
        "until a human resumes it; risk-reducing sells stay allowed.",
        "Every working order is cancelled, exits included: the momentum rebalance and any stop or time exit wait "
        "until the session places them again."),
    ("resume", "main"): (
        "Clears the halt and resets the main book's kill switch; its high-water mark re-bases to today's equity.",
        "It is refused while a session is live. Once reset, the main book opens trades again, and the 12% switch "
        "measures from the new high-water mark."),
    ("halt", "lab"): (
        "Writes the account's halt marker: at its next tick it trips its kill switch and opens nothing until a "
        "human resumes it.", ""),
    ("resume", "lab"): (
        "Clears the halt marker and resets the account's kill switch. Only a tripped switch re-bases the "
        "high-water mark (to its last snapshot equity); lifting a halt alone keeps it (ruling 2026-12-15).",
        "It is refused while the account's program is running (the live mirror: only while its kill switch is "
        "tripped); then wait for the session to end. After a trip, the 12% switch measures from the new "
        "high-water mark."),
}
HALT_RISK = {
    "ai-trader": "The AI trader opens nothing; what it holds keeps its stops and exits.",
    "live-mirror": "The live account (real money) copies no new entries; its exits keep running.",
    "ladder": "The ladder then neither buys nor sells, so it drifts from its benchmark weights.",
}


def account_states(feed: dict) -> dict[str, dict]:
    """Each account's switch state from the feed's kill rows."""
    out: dict[str, dict] = {}
    for k in feed.get("kill") or []:
        label = str(k.get("label", ""))
        account = next((a for prefix, a in KILL_ACCOUNT if label.startswith(prefix)), None)
        if account is None:
            continue
        s = out.setdefault(account, {"halted": False, "tripped": False, "rows": []})
        s["halted"] = s["halted"] or bool(k.get("halted"))
        s["tripped"] = s["tripped"] or bool(k.get("tripped"))
        s["rows"].append(k)
    return out


def _state_words(s: Optional[dict]) -> str:
    if not s:
        return "not in the dashboard's data"
    if s["halted"]:
        return "halted by hand"
    return "kill switch tripped" if s["tripped"] else "clear"


def _state_badge(s: Optional[dict]) -> str:
    words = _state_words(s)
    cls = "b-good" if words == "clear" else "b-na" if not s else "b-bad"
    return f'<span class="badge {cls}">{e(words)}</span>'


def _unit_row(feed: dict, unit: str) -> Optional[dict]:
    for u in (feed.get("units") or {}).get("system") or []:
        if u.get("Id") == unit:
            return u
    return None


def action_preview(src: views.Sources, action: str, params: dict, form: Optional[dict], problem: Optional[str],
                   now: datetime) -> str:
    """What an action would do, with its confirm form (``form``: csrf,
    expires, token) or, when it cannot be asked for, why not. Renders only."""
    feed = src.feed()
    if problem is not None:
        body = card("Not available", f"<p>{e(problem)}</p><p class='muted'>Nothing was queued.</p>"
                    "<p><a href='/controls'>Back to the controls</a></p>", "action_refused")
        return layout("/action", "Action", body, feed, now)
    name, value = next(iter(params.items()))
    hidden = "".join(f'<input type="hidden" name="{k}" value="{e(v)}">'
                     for k, v in (("csrf", form["csrf"]), ("do", action), *params.items(),
                                  ("expires", form["expires"]), ("token", form["token"])))
    until = datetime.fromtimestamp(int(form["expires"]), timezone.utc).astimezone(views.NY)
    expiry = f"<p class='small muted'>This page's form works until {until:%H:%M} ET (5 minutes).</p>"
    if action == "restart":
        u = _unit_row(feed, value) or {}
        now_state = f"{u.get('ActiveState', 'unknown')} ({u.get('Result', 'unknown')})" if u else "unknown"
        body = card(f"Restart {value}", (
            f"<dl class='facts'><dt>What it does</dt><dd>The fixer restarts {e(value)} once, if it is still failed. "
            "It never touches orders, brokers, limits, kill switches or the trading programs.</dd>"
            f"<dt>Now</dt><dd>{e(now_state)}</dd><dt>After</dt><dd>starting again</dd></dl>"
            f'<form method="post" action="/action/confirm" class="act">{hidden}'
            '<button type="submit" class="go">Approve the restart</button></form>' + expiry), "action_restart")
        return layout("/action", "Action", body, feed, now)
    if action in actions.NOTE_ACTIONS:
        return _investigate_preview(src, feed, action, value, hidden, expiry, now)
    if action == "deploy":
        return _deploy_preview(src, feed, value, params["commit"], hidden, expiry, now)
    if action == "tighten":
        spec = actions.LIMITS[value]
        current = actions.current_pct(value)
        warn = _tighten_warning(feed, value, params["value"])
        panel = (
            f"<dl class='facts'><dt>Account</dt><dd>{e(actions.ACCOUNTS[spec.account])}</dd>"
            f"<dt>Limit</dt><dd>{e(spec.label)} (config/{e(spec.file)}: {e(spec.section)}.{e(spec.key)})</dd>"
            f"<dt>What it does</dt><dd>{e(spec.effect)}</dd>"
            f"<dt>Now</dt><dd>{e(current)}%</dd><dt>After</dt><dd>{e(params['value'])}%</dd>"
            "<dt>When</dt><dd>From the program's next start (each reads its config when it starts). A dated commit "
            "and a line in docs/dashboard-rulings.md record it; only a laptop ruling can loosen it again.</dd>"
            f"<dt>What could go wrong</dt><dd>{e(warn)}</dd></dl>"
            + _high_risk_inputs(hidden, spec.account, f"Tighten to {params['value']}%") + expiry)
        body = (f'<section class="card highrisk"><h2>HIGH RISK: tighten the {e(spec.label)} of {e(spec.account)}</h2>'
                f'{qmark("action_high_risk")}{panel}</section>')
        return layout("/action", "Action", body, feed, now)
    account = value
    state = account_states(feed).get(account)
    does, wrong = WHAT[(action, "main" if account == "main" else "lab")]
    if action == "halt" and account != "main":
        wrong = HALT_RISK[account]
    if action == "halt":
        after = "halted by hand (kill switch tripped)"
    elif account == "main" or (state or {}).get("tripped"):
        after = "clear, high-water mark re-based"
    else:
        after = "clear, high-water mark kept (only a halt is lifted)"
    verb = "Halt" if action == "halt" else "Resume"
    panel = (
        f"<dl class='facts'><dt>Account</dt><dd>{e(actions.ACCOUNTS[account])}</dd>"
        f"<dt>What it does</dt><dd>{e(does)}</dd><dt>What could go wrong</dt><dd>{e(wrong)}</dd>"
        f"<dt>Now</dt><dd>{_state_badge(state)}</dd><dt>After</dt><dd>{e(after)}</dd></dl>"
        + _high_risk_inputs(hidden, account, f"{verb} {account}") + expiry)
    body = (f'<section class="card highrisk"><h2>HIGH RISK: {verb.lower()} {e(account)}</h2>'
            f'{qmark("action_high_risk")}{panel}</section>')
    return layout("/action", "Action", body, feed, now)


def _deploy_preview(src: views.Sources, feed: dict, report_id: str, commit: str, hidden: str, expiry: str,
                    now: datetime) -> str:
    """Deploy one proposed fix (step 6c): what goes onto main, when, and what
    could go wrong. The fix's text is the model's: escaped."""
    fx = investigations.read_fix(report_id) or {}
    report = investigations.read_report(report_id) or {}
    suite = fx.get("suite") or {}
    files = [str(f.get("path")) for f in (fx.get("files") or []) if isinstance(f, dict)]
    when = ("now: the deploy window is open" if investigations.deploy_window(now) else
            "at 16:30 ET today, when the deploy window opens (it waits; an approval older than 24 hours is dropped)")
    panel = (
        f"<dl class='facts'><dt>The fix</dt><dd>{e(fx.get('summary'))}</dd>"
        f"<dt>For</dt><dd><a href='/investigation?id={e(report_id)}'>{e(report.get('title') or fx.get('incident'))}"
        "</a> (the report and the whole diff)</dd>"
        f"<dt>Files</dt><dd>{e(', '.join(files[:12]))}{e(' ...') if len(files) > 12 else ''}</dd>"
        f"<dt>Tests</dt><dd>{e(investigations.suite_text(suite))}</dd>"
        "<dt>What it does</dt><dd>Puts this one commit on main: the server's repository and its checkout move "
        "forward to it (a fast-forward). Each program runs the new code from its next start; nothing is "
        "restarted. The executor checks everything again before it acts: the tests passed on exactly this "
        "commit, the code has not moved since the fix was written, and no file needs the laptop.</dd>"
        f"<dt>Now</dt><dd>main at {e(str(fx.get('base', ''))[:12])} (the code the fix was written on)</dd>"
        f"<dt>After</dt><dd>main at {e(commit[:12])} ({e(fx.get('branch'))})</dd>"
        f"<dt>When</dt><dd>{e(when)}</dd>"
        "<dt>What could go wrong</dt><dd>The change runs in production. Its tests passed, but a test is not the "
        "market: a bad change can stop a program or change what it does from its next start. Undoing it is a "
        "laptop job (a revert, then a deploy). GitHub stays behind until the laptop pulls.</dd>"
        + (f"<dt>Could break, in the investigator's words</dt><dd>{e(fx.get('risks'))}</dd>" if fx.get("risks") else "")
        + "</dl>" + _high_risk_inputs(hidden, actions.DEPLOY, "Deploy this fix") + expiry)
    body = (f'<section class="card highrisk"><h2>HIGH RISK: deploy {e(fx.get("branch"))}</h2>'
            f'{qmark("action_high_risk")}{panel}</section>')
    return layout("/action", "Action", body, feed, now)


def _investigate_preview(src: views.Sources, feed: dict, action: str, incident: str, hidden: str, expiry: str,
                         now: datetime) -> str:
    """Ask the investigator (step 6a): read-only, low risk, no code. A reply
    needs a message; an investigation may carry a note."""
    item = next((i for i in dg.status(feed, now).red if i.key == incident), None)
    report = investigations.latest(investigations.read_reports(now=now)).get(incident)
    what = item.text if item else "This item is no longer on the Digest; the investigator will say so."
    reply = action == "reply"
    does = ("The investigator reads its report again with your message and writes a new one. "
            if reply else
            "The investigator, a separate program with its own key, reads the logs, the journal and the code, "
            "and writes a diagnosis under this item. ")
    body = card("Reply to the investigator" if reply else "Investigate", (
        f"<dl class='facts'><dt>Item</dt><dd>{e(what)}</dd>"
        + (f"<dt>Its report</dt><dd><a href='/investigation?id={e(report.get('id'))}'>"
           f"{e(report.get('summary') or 'read it')}</a></dd>" if reply and report else "")
        + f"<dt>What it does</dt><dd>{e(does)}It changes nothing: it cannot write a file, run a program or reach "
        "anything but the Claude API. One investigation costs about $0.20-1.00 of its own key's $5 a day.</dd></dl>"
        f'<form method="post" action="/action/confirm" class="act">{hidden}'
        f'<label>{"Your message" if reply else "A note for the investigator (optional)"}'
        f'<textarea name="reason" rows="4" maxlength="{investigations.NOTE_MAX}"'
        f'{" required" if reply else ""}></textarea></label>'
        f'<button type="submit" class="go">{"Send the reply" if reply else "Investigate"}</button></form>' + expiry),
        "action_reply" if reply else "action_investigate")
    return layout("/action", "Action", body, feed, now)


_CONFIDENCE = {"high": "b-good", "medium": "b-warn", "low": "b-na"}
_FIX = {"none": "Nothing to do", "restart": "Restart the program", "wait": "Wait: it should clear by itself",
        "human_step": "A step for you", "code_change": "A code change (review on the laptop)"}


def investigation(src: views.Sources, q: dict, now: datetime) -> str:
    """One report of the investigator (``?id=``), or the recent ones. Its text
    is the model's, from logs that hold outside content: escaped, never
    acted on."""
    feed = src.feed()
    report = investigations.read_report(q.get("id", ""))
    if report is None:
        rows = []
        for r in investigations.read_reports(now=now)[:40]:
            fx = investigations.read_fix(str(r.get("id", "")))
            cost = float(r.get("cost_usd") or 0) + float((fx or {}).get("cost_usd") or 0)
            rows.append([e(_et(str(r.get("finished_at", "")))),
                         f"<a href='/investigation?id={e(r.get('id'))}'>{e(r.get('title') or r.get('incident'))}</a>",
                         e(r.get("summary") or r.get("status"))
                         + (f"<br><span class='muted'>{e(investigations.fix_line(fx))}</span>" if fx else ""),
                         e(f"${cost:.2f}")])
        body = card("Investigations, last 14 days", table(["When", "Item", "Diagnosis", "Cost"], rows),
                    "investigation_list")
        return layout("/investigation", "Investigations", body, feed, now)
    fix = report.get("recommended_fix") or {}
    files = [str(f) for f in fix.get("files") or []]
    evidence = "".join(f"<p class='small'><b>{e(x.get('source'))}</b></p><pre>{e(x.get('quote'))}</pre>"
                       for x in (report.get("evidence") or [])[:8] if isinstance(x, dict))
    status = str(report.get("status") or "")
    facts = (
        f"<dl class='facts'><dt>Item</dt><dd>{e(report.get('title') or report.get('incident'))}</dd>"
        f"<dt>When</dt><dd>{e(_et(str(report.get('finished_at', ''))))}</dd>"
        + (f"<dt>Your message</dt><dd>{e(report.get('reply'))}</dd>" if report.get("reply") else "")
        + (f"<dt>Status</dt><dd><span class='badge b-bad'>{e(status)}</span> {e(report.get('error'))}</dd>"
           if status != "done" else "")
        + f"<dt>In one line</dt><dd>{e(report.get('summary'))}</dd>"
        f"<dt>What happened</dt><dd>{e(report.get('what_happened'))}</dd>"
        f"<dt>Diagnosis</dt><dd>{e(report.get('diagnosis'))}</dd>"
        f"<dt>Confidence</dt><dd><span class='badge {_CONFIDENCE.get(str(report.get('confidence')), 'b-na')}'>"
        f"{e(report.get('confidence'))}</span> ({e(' '.join(str(report.get('cause_kind') or '').split('_')))})</dd>"
        f"<dt>Recommended</dt><dd><b>{e(_FIX.get(str(fix.get('kind')), fix.get('kind')))}</b>. {e(fix.get('detail'))}"
        + (f"<br><span class='muted'>Files: {e(', '.join(files))}</span>" if files else "") + "</dd>"
        f"<dt>Cost</dt><dd>${float(report.get('cost_usd') or 0):.2f} ({e(report.get('model'))}, "
        f"{e(report.get('tool_calls'))} reads)</dd></dl>")
    prior = report.get("prior_id")
    links = ((f"<p><a href='/investigation?id={e(prior)}'>The report this answers</a></p>" if prior else "")
             + (f"<p><a href='/action?do=reply&amp;incident={e(report.get('incident'))}'>"
                "Reply to the investigator</a></p>"
                if investigations.KEY_RE.match(str(report.get("incident", ""))) else ""))
    fx = investigations.read_fix(str(report.get("id", "")))
    body = (card("The investigator's report", facts + links, "investigation_report")
            + (_fix_card(fx) if fx else "")
            + (card("Evidence it read", evidence, "investigation_evidence") if evidence else ""))
    return layout("/investigation", "Investigation", body, feed, now)


_SUITE_BADGE = {"passed": "b-good", "failed": "b-bad", "error": "b-bad", "did_not_finish": "b-bad",
                "could_not_start": "b-bad"}


def _fix_card(fx: dict) -> str:
    """The fix the investigator proposed (step 6b): what it does, what it
    needs before it may ship, its test suite, and the diff. All of it is the
    model's or git's text: escaped, never acted on."""
    status = str(fx.get("status") or "")
    cost = f"<p class='small muted'>Cost ${float(fx.get('cost_usd') or 0):.2f}.</p>"
    if status != "proposed":
        why = fx.get("why") if status == "declined" else fx.get("error")
        text = investigations.fix_line(fx)
        return card("Proposed fix", f"<p>{e(text[:1].upper() + text[1:])}.</p>"
                    + (f"<p>{e(why)}</p>" if why else "") + cost, "investigation_fix")
    suite = fx.get("suite") or {}
    files = table(["File", "Added", "Removed"],
                  [[e(f.get("path")), e(f.get("added") if f.get("added") is not None else "binary"),
                    e(f.get("removed") if f.get("removed") is not None else "")]
                   for f in (fx.get("files") or [])[:40] if isinstance(f, dict)])
    needs = []
    if fx.get("laptop_review"):
        needs.append(f"a review on the laptop (it changes {', '.join(fx['laptop_review'][:6])})")
    if fx.get("golden_pending"):
        needs.append(f"a golden replay before it ships (it touches {', '.join(fx['golden_pending'][:6])})")
    failed = "".join(f"<p class='small'><b>{e(f.get('test'))}</b></p><pre>{e(f.get('message'))}</pre>"
                     for f in (suite.get("failed") or [])[:10] if isinstance(f, dict))
    tail = (f"<details><summary>The suite's last lines</summary><pre>{e(suite.get('tail'))}</pre></details>"
            if suite.get("tail") else "")
    diff = str(fx.get("diff") or "")
    facts = (
        f"<dl class='facts'><dt>What it does</dt><dd>{e(fx.get('summary'))}</dd>"
        f"<dt>Why</dt><dd>{e(fx.get('why'))}</dd>"
        f"<dt>Its test</dt><dd>{e(fx.get('tests'))}</dd>"
        f"<dt>Could break</dt><dd>{e(fx.get('risks'))}</dd>"
        f"<dt>Tests</dt><dd><span class='badge {_SUITE_BADGE.get(str(suite.get('status')), 'b-na')}'>"
        f"{e(' '.join(str(suite.get('status') or 'waiting').split('_')))}</span> "
        f"{e(investigations.suite_text(suite))}</dd>"
        f"<dt>Before it ships</dt><dd>{e('; '.join(needs) if needs else 'your approval of the diff')}</dd>"
        f"<dt>Branch</dt><dd>{e(fx.get('branch'))} at {e(str(fx.get('commit', ''))[:12])}, on the deployed "
        f"{e(str(fx.get('base', ''))[:12])}, in the investigator's own repository</dd></dl>")
    body = (facts + _deploy_part(fx) + files + failed + tail
            + f"<details><summary>The change ({diff.count(chr(10))} lines)</summary><pre class='diff'>{e(diff)}</pre>"
            + ("<p class='small muted'>Cut at 200,000 characters.</p>" if fx.get("diff_cut") else "") + "</details>"
            + cost)
    return card("Proposed fix", body, "investigation_fix")


_DEPLOY_WORDS = {"waiting": ("b-warn", "approved, waiting for the deploy window"),
                 "started": ("b-na", "running"), "deployed": ("b-good", "deployed"),
                 "failed": ("b-bad", "refused or failed"), "refused": ("b-bad", "refused"),
                 "expired": ("b-bad", "dropped: it waited too long")}


def _deploy_part(fx: dict) -> str:
    """Step 6c: what became of each deploy asked for this fix, and the
    button while it can be deployed (the preview checks again)."""
    report_id, commit = str(fx.get("report_id", "")), str(fx.get("commit", ""))
    history = actions.deploys(report_id)
    lines = "".join(
        f"<p class='small'>{e(_et(str(d.get('at', ''))))}: <span class='badge {_DEPLOY_WORDS.get(d['outcome'], ('b-na', ''))[0]}'>"
        f"{e(_DEPLOY_WORDS.get(d['outcome'], ('', d['outcome']))[1])}</span> {e(str(d.get('commit', ''))[:12])}. "
        f"<a href='/actions?id={e(d['id'])}'>Its trail</a></p>"
        for d in history[:5] if d.get("id"))
    if any(d.get("outcome") == "deployed" and str(d.get("commit")) == commit[:12] for d in history):
        return lines
    if any(d.get("outcome") in ("waiting", "started") and str(d.get("commit")) == commit[:12] for d in history):
        return lines
    problem = investigations.deploy_problem(fx)
    if problem is None:
        return (lines + f"<p><a class='act' href='/action?do=deploy&amp;fix={e(report_id)}&amp;commit={e(commit)}'>"
                "Deploy this fix</a> <span class='small muted'>(high risk: it needs your code; on a weekday between "
                "08:00 and 16:30 ET it waits until 16:30)</span></p>")
    return lines + f"<p class='small muted'>Not deployable from the phone. {e(problem)}</p>"


def _high_risk_inputs(hidden: str, account: str, button: str) -> str:
    return (f'<form method="post" action="/action/confirm" class="act">{hidden}'
            f'<label>Type <b>{e(account)}</b> to confirm<input name="typed" autocomplete="off" autocapitalize="none" '
            'autocorrect="off" spellcheck="false" required></label>'
            f'<label>Reason<input name="reason" minlength="{actions.REASON_MIN}" maxlength="{actions.REASON_MAX}" '
            'autocomplete="off" required></label>'
            '<label>Code from your authenticator<input name="code" inputmode="numeric" pattern="[0-9]{6}" '
            'maxlength="6" autocomplete="one-time-code" required></label>'
            f'<button type="submit" class="go danger">{e(button)}</button></form>')


def _tighten_warning(feed: dict, limit: str, value: str) -> str:
    """What a tighter value could do at once: a kill switch already past its
    new line trips at the next start."""
    spec = actions.LIMITS[limit]
    if spec.key in ("kill_fraction", "drawdown_from_high_water_mark"):
        prefix = "Main book: kill switch" if spec.account == "main" else "Live mirror: kill switch"
        old = actions.current_pct(limit)
        for k in feed.get("kill") or []:
            equity, trip = k.get("equity"), k.get("trip")
            if not str(k.get("label", "")).startswith(prefix) or equity is None or trip is None or old is None:
                continue
            base = float(trip) / (1 - float(old) / 100)          # the switch's basis: its peak or starting equity
            line = base * (1 - float(value) / 100)
            if float(equity) <= line:
                return (f"Equity {equity:,.2f} is already at or below the new line {line:,.2f}: it trips at the "
                        "program's next start and opens nothing until a human resumes it.")
            return (f"The new line is {line:,.2f}, {1 - line / float(equity):.1%} below equity now ({equity:,.2f}); "
                    f"today's is {float(trip):,.2f}. A tighter switch trips sooner and opens nothing until a human "
                    "resumes it.")
        return "A tighter switch trips sooner, and opens nothing until a human resumes it."
    if spec.key == "daily_loss_fraction":
        return "A smaller daily loss limit stops new live entries sooner on a losing day."
    return "Smaller positions from the next start: each trade earns and loses less."


def limit_entry(src: views.Sources, limit: str, now: datetime) -> str:
    """The first step of a tightening: the value now and a field for the new
    one. A GET form back to /action; nothing is issued or queued here."""
    feed = src.feed()
    spec = actions.LIMITS[limit]
    current = actions.current_pct(limit)
    form = (f'<form method="get" action="/action" class="act"><input type="hidden" name="do" value="tighten">'
            f'<input type="hidden" name="limit" value="{e(limit)}">'
            f'<label>New value, in percent (below {e(current)}, at least {e(spec.floor_pct)})'
            '<input name="value" inputmode="decimal" pattern="[0-9]{1,2}([.][0-9]{1,2})?" autocomplete="off" '
            'required></label><button type="submit" class="go">Preview</button></form>')
    body = card(f"Tighten the {spec.label} of {spec.account}",
                f"<dl class='facts'><dt>Account</dt><dd>{e(actions.ACCOUNTS[spec.account])}</dd>"
                f"<dt>Now</dt><dd>{e(current)}%</dd><dt>What it does</dt><dd>{e(spec.effect)}</dd></dl>{form}"
                "<p class='small muted'>Only lower: loosening is a laptop ruling.</p>", "action_tighten")
    return layout("/action", "Action", body, feed, now)


def action_refused(src: views.Sources, why: str, now: datetime) -> str:
    body = card("Not done", f"<p>{e(why)}</p><p class='muted'>Nothing was queued.</p>"
                "<p><a href='/controls'>Back to the controls</a></p>", "action_refused")
    return layout("/action", "Action", body, src.feed(), now)


def _et(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).astimezone(views.NY).strftime("%m-%d %H:%M ET")
    except ValueError:
        return stamp


_OUTCOME = {"refused": "b-bad", "restarted": "b-good", "started": "b-good", "sent": "b-good", "done": "b-good",
            "failed": "b-bad", "waiting": "b-warn", "expired": "b-bad"}


def actions_page(src: views.Sources, q: dict, now: datetime) -> str:
    """Every request the fixer decided, newest first, and one request's
    whole trail (``?id=``): queued, the fixer's decision, the executor's
    result."""
    feed = src.feed()
    entries = actions.read_audit()
    pending = set(actions.queued())
    out = []
    rid = q.get("id", "")
    if actions.ID_RE.match(rid):
        mine = [a for a in entries if a.id == rid]
        result = actions.read_result(rid)
        lines = []
        if rid in pending:
            lines.append("<p>Queued: the fixer takes it within a few seconds. Refresh this page.</p>")
        for a in reversed(mine):
            lines.append(f"<p>{e(_et(a.at))}: <span class='badge {_OUTCOME.get(a.outcome, 'b-na')}'>"
                         f"{e(a.outcome)}</span> {e(a.action)} {e(a.target)}. {e(a.why)}</p>")
        if result is not None:
            ok = result.get("exit") == 0
            lines.append(f"<p>{e(_et(str(result.get('finished_at', ''))))}: the command "
                         f"<span class='badge {'b-good' if ok else 'b-bad'}'>{'ran' if ok else 'refused or failed'}"
                         f"</span> (exit {e(result.get('exit'))}).</p><pre>{e(result.get('output', ''))}</pre>")
        elif any(a.outcome == "started" for a in mine):
            lines.append("<p>The command is running. Refresh this page.</p>")
        if not lines:
            lines.append("<p class='muted'>No record of this request yet. Refresh in a few seconds.</p>")
        out.append(card("This request", "".join(lines), "actions_request"))
    rows = [[e(_et(a.at)), e(a.action), e(a.target),
             f"<span class='badge {_OUTCOME.get(a.outcome, 'b-na')}'>{e(a.outcome)}</span>", e(a.why)]
            for a in entries[:30]]
    out.append(card("Requests and what the fixer decided",
                    (f"<p>{len(pending)} waiting for the fixer.</p>" if pending else "")
                    + table(["When", "Action", "Target", "Outcome", "Why"], rows), "actions_log"))
    return layout("/actions", "Actions", "".join(out), feed, now)


def controls(src: views.Sources, q: dict, now: datetime) -> str:
    """Halt or resume an account (high risk: the code), restart a failed
    program (the fixer's own list). Each link opens a preview first."""
    feed = src.feed()
    states = account_states(feed)
    rows = []
    for account, label in actions.ACCOUNTS.items():
        s = states.get(account)
        links = (f'<a href="/action?do=halt&amp;account={account}">Halt</a> &middot; '
                 f'<a href="/action?do=resume&amp;account={account}">Resume</a>')
        rows.append([f"{e(label)}<br><span class='muted'>{e(account)}</span>", _state_badge(s), links])
    accounts = card("Accounts", table(["Account", "State", "Act"], rows), "controls_accounts")
    unit_rows = []
    for unit in actions.UNITS:
        u = _unit_row(feed, unit)
        failed = bool(u) and u.get("ActiveState") == "failed"
        state = f"{u.get('ActiveState')} ({u.get('Result')})" if u else "not in the data"
        act = (f'<a href="/action?do=restart&amp;unit={unit}">Restart</a>' if failed
               else "<span class='muted'>only when failed</span>")
        unit_rows.append([e(unit.removesuffix(".service")), e(state), act])
    units = card("Programs the fixer may restart", table(["Program", "State", "Act"], unit_rows), "controls_units")
    limit_rows = []
    for lid, spec in actions.LIMITS.items():
        current = actions.current_pct(lid)
        limit_rows.append([f"{e(spec.label)}<br><span class='muted'>{e(spec.account)}</span>",
                           f"{e(current)}%" if current is not None else "unreadable",
                           f'<a href="/action?do=tighten&amp;limit={lid}">Tighten</a>'])
    limits = card("Risk limits (tighten only)", table(["Limit", "Now", "Act"], limit_rows), "controls_limits")
    log = ("<p><a href='/actions'>Every request and what happened</a> &middot; "
           "<a href='/investigation'>The investigator's reports</a></p>")
    return layout("/controls", "Controls", accounts + limits + units + log, feed, now)


# -- Who am I (the identity probe, step 5a) ---------------------------------------------------

def _values(values: tuple) -> str:
    return " | ".join(values) if values else "none"


def whoami(src: views.Sources, who: Any, now: datetime) -> str:
    """What the web sees of this request's Tailscale identity
    (``dashboard.identity.Identity``): every value received, escaped, and
    whether it would pass the owner check the buttons will use."""
    ok, why = who.check()
    via = ("the Unix socket (only Tailscale can open it)" if who.transport == "socket"
           else "the localhost port (not trusted)")
    verdict = (f'<p><span class="badge {"b-good" if ok else "b-bad"}">{"owner" if ok else "not trusted"}</span> '
               f'{e(why)}</p>')
    facts = (f'<dl class="facts"><dt>Reached the web through</dt><dd>{e(via)}</dd>'
             f'<dt>Login header ({len(who.logins)})</dt><dd>{e(_values(who.logins))}</dd>'
             f'<dt>Name header ({len(who.names)})</dt><dd>{e(_values(who.names))}</dd>'
             f'<dt>Pinned owner</dt><dd>{e(who.owner or "not set")}</dd></dl>')
    test = ("<p>Send this page a request carrying your own <code>Tailscale-User-Login</code> header, set to "
            "<code>forged@example.com</code>. It passes when this page still shows one login, yours, and the "
            "forged value nowhere. For a shortcut, <code>/whoami?format=text</code> answers in plain text.</p>")
    body = card("Who the dashboard sees", verdict + facts, "whoami") + card("The forged-header test", test,
                                                                           "whoami_test")
    return layout("/whoami", "Who am I", body, src.feed(), now)


def whoami_text(who: Any) -> str:
    ok, why = who.check()
    return (f"verdict: {'OWNER' if ok else 'NOT TRUSTED'}\nwhy: {why}\ntransport: {who.transport}\n"
            f"login values ({len(who.logins)}): {_values(who.logins)}\n"
            f"name values ({len(who.names)}): {_values(who.names)}\n"
            f"pinned owner: {who.owner or 'not set'}\n")


PAGES: dict[str, Callable[[views.Sources, dict, datetime], str]] = {
    "/": digest, "/guide": guide, "/experiments": experiments, "/home": home, "/report-card": report_card, "/plan": plan, "/trades": trades, "/case": case, "/returns": returns,
    "/momentum": momentum, "/learning": learning, "/health": health, "/more": more, "/controls": controls,
    "/actions": actions_page, "/investigation": investigation,
}


def api_digest(src: views.Sources, now: datetime) -> dict:
    """The live-update probe (human ruling 2026-12-10, item 16): when the feed
    was last written and the inbox's red count. Read-only, like every page."""
    feed = src.feed()
    return {"written_at": feed.get("written_at"), "market_open": bool(feed.get("market_open")),
            "needs_you": needs_you(feed, now)}
