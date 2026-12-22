"""The app shell of the overhauled dashboard (DASHBOARD OVERHAUL, human
request 2026-12-15; mockups approved the same day): Apple Stocks / Wallet,
Robinhood and Apple Health in look, plain words in every label.

- Five tabs on a bottom bar: Today, Trades, Progress, Inbox (with the red
  count) and More. Every page is reachable from them (More holds the rest).
- Light by default, dark when the phone asks (``prefers-color-scheme``).
- A home-screen app: a manifest, an icon drawn here (no file is served by
  path), standalone display, the notch and home bar kept clear (safe areas).
- 44-point tap targets, a cross-page fade where the browser has one, and a
  skeleton shimmer while a tapped link loads.

Security and data are unchanged: the same read-only web, the same one POST
(the action confirmation), the same feed. Nothing here writes or posts; the
script only GETs this site, as the old one did.
"""
from __future__ import annotations

import json
import re
import math
import struct
import zlib
from datetime import datetime
from html import escape
from typing import Any, Optional

from dashboard import explain, plain

#: the five tabs: (href, label, icon strokes), the same on every page, old and new.
TABS = (
    ("/", "Today", '<path d="M3 17l5-5 4 3 8-9"/><path d="M15 6h5v5"/>'),
    ("/trades", "Trades", '<path d="M4 6h16M4 12h16M4 18h10"/>'),
    ("/report-card", "Progress", '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/>'),
    ("/inbox", "Inbox", '<path d="M3 13l3-8h12l3 8v6H3z"/><path d="M3 13h5l1 2h6l1-2h5"/>'),
    ("/more", "More", '<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>'),
)
#: the one line every page ends with (plain: what a button can and cannot do)
FOOTER = "Nothing here places a trade: a button only sends a request, which is checked before anything happens."
THEME_LIGHT, THEME_DARK = "#f2f2f7", "#000000"

CSS = """
:root{color-scheme:light dark;--bg:#f2f2f7;--card:#fff;--ink:#000;--ink2:#6c6c70;--ink3:#8e8e93;--sep:#e5e5ea;
--fill:#e9e9eb;--seg:#fff;--green:#248a3d;--gfill:#34c759;--red:#d70015;--rfill:#ff3b30;--blue:#007aff;
--gt:rgba(52,199,89,.14);--rt:rgba(255,59,48,.11);--nt:rgba(120,120,128,.12);--bar:rgba(249,249,249,.94);
--sk:#e3e3e8;--sk2:#f0f0f4;--s1:#257de0;--s2:#f47230;--s3:#00b894}
@media (prefers-color-scheme:dark){:root{--bg:#000;--card:#1c1c1e;--ink:#fff;--ink2:#98989f;--ink3:#8e8e93;
--sep:#38383a;--fill:#2c2c2e;--seg:#636366;--green:#30d158;--gfill:#30d158;--red:#ff453a;--rfill:#ff453a;
--blue:#0a84ff;--gt:rgba(48,209,88,.18);--rt:rgba(255,69,58,.18);--nt:rgba(120,120,128,.24);
--bar:rgba(22,22,24,.94);--sk:#2c2c2e;--sk2:#3a3a3c;--s1:#338ced;--s2:#e76624;--s3:#00a888}}
@view-transition{navigation:auto}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html{background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--ink);font:400 17px/1.3 -apple-system,"SF Pro Text",system-ui,
"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased;padding:env(safe-area-inset-top) env(safe-area-inset-right)
calc(96px + env(safe-area-inset-bottom)) env(safe-area-inset-left)}
a{color:var(--blue);text-decoration:none}
main{max-width:640px;margin:0 auto;padding:0 16px}
.lt{display:flex;align-items:baseline;justify-content:space-between;gap:8px;padding:12px 4px 10px;max-width:640px;margin:0 auto}
.lt h1{font-size:34px;font-weight:700;letter-spacing:.2px;margin:0}
.lt small{color:var(--ink2);font-size:13px;white-space:nowrap}
h2{font-size:22px;font-weight:700;margin:26px 4px 10px;display:flex;align-items:center;gap:8px}
section{margin:0}
.card{background:var(--card);border-radius:12px;display:block;color:inherit}
.seg{display:flex;background:var(--fill);border-radius:9px;padding:2px;margin:2px 0 12px}
.seg a{flex:1;text-align:center;font-size:14px;font-weight:500;padding:0;border-radius:7px;color:var(--ink);
min-height:44px;display:flex;align-items:center;justify-content:center}
.seg a.on{background:var(--seg);box-shadow:0 1px 3px rgba(0,0,0,.12);font-weight:600}
.hero{padding:6px 4px 4px}
.acct{font-size:15px;color:var(--ink2);font-weight:500}
.big{font-size:44px;font-weight:700;letter-spacing:-.5px;margin:2px 0;font-variant-numeric:tabular-nums}
.chg{font-size:16px;font-weight:600}.chg span{color:var(--ink2);font-weight:400;margin-left:4px}
.up{color:var(--green)}.down{color:var(--red)}.flat{color:var(--ink2)}
.vs{font-size:14px;color:var(--ink2);margin:4px 0 6px}
.plot{position:relative}
.chart{display:block;width:100%;height:auto;margin:10px 0 4px;overflow:visible;touch-action:pan-y}
.chart .line{fill:none;stroke-width:2.2;stroke-linejoin:round;stroke-linecap:round}
.line.up{stroke:var(--gfill)}.line.down{stroke:var(--rfill)}.line.flat{stroke:var(--ink3)}
.line.thin{stroke-width:1.6;fill:none}
.chart .bench{fill:none;stroke:var(--ink3);stroke-width:1.4;stroke-dasharray:3 3}
.chart .zero{stroke:var(--sep);stroke-width:1;stroke-dasharray:1 3}
.chart .dot{stroke:var(--bg);stroke-width:2}.dot.up{fill:var(--gfill)}.dot.down{fill:var(--rfill)}.dot.flat{fill:var(--ink3)}
.chart .cross{stroke:var(--ink3);stroke-width:1}
.chart .hit{fill:transparent}
.tip{position:absolute;top:0;pointer-events:none;background:var(--card);border-radius:8px;padding:6px 9px;font-size:13px;
box-shadow:0 2px 10px rgba(0,0,0,.18);white-space:nowrap}
.tip b{font-variant-numeric:tabular-nums}
.legend{display:flex;gap:16px;font-size:12px;color:var(--ink2);margin:0 0 8px}
.sw{display:inline-block;width:14px;height:0;border-top:2.2px solid;vertical-align:middle;margin-right:5px}
.sw.up{border-color:var(--gfill)}.sw.down{border-color:var(--rfill)}.sw.flat{border-color:var(--ink3)}
.sw.sp{border-top:1.6px dashed var(--ink3)}
.axis{display:flex;justify-content:space-between;font-size:11px;color:var(--ink3);margin:-2px 0 8px}
.chips{display:flex;gap:4px;margin:8px 0 12px;justify-content:space-between}
.chips a{font-size:14px;font-weight:600;padding:0 12px;border-radius:16px;color:var(--ink);min-height:44px;
display:flex;align-items:center}
.chips.up a.on{background:var(--gt);color:var(--green)}.chips.down a.on{background:var(--rt);color:var(--red)}
.chips.flat a.on{background:var(--nt);color:var(--ink)}
.note{font-size:14px;color:var(--ink2);padding:2px 4px 4px}
.banner{display:flex;align-items:center;gap:12px;background:var(--card);border-radius:12px;padding:12px 14px;margin:14px 0 0;
color:inherit;box-shadow:inset 4px 0 0 var(--rfill);min-height:56px}
.banner b{display:block;font-size:16px}.banner small{color:var(--ink2);font-size:13px}.banner>span:nth-child(2){flex:1}
.bdot{width:28px;height:28px;border-radius:14px;background:var(--rfill);color:#fff;font-weight:700;font-size:15px;
display:flex;align-items:center;justify-content:center;flex:none}
.calm{display:flex;align-items:center;gap:10px;padding:12px 14px;margin:14px 0 0;color:var(--ink2);font-size:15px}
.calm i{width:10px;height:10px;border-radius:5px;background:var(--gfill);flex:none}
.chev{fill:none;stroke:var(--ink3);stroke-width:2;flex:none}
ul{list-style:none;margin:0;padding:0}
.hl li{display:flex;gap:12px;padding:12px 14px;border-bottom:1px solid var(--sep)}.hl li:last-child{border:0}
.hl p{margin:0;font-size:15px;line-height:1.38}
.hl-ic{flex:none;width:8px;height:8px;border-radius:4px;margin-top:7px;background:var(--ink3)}
.hl-ic.up{background:var(--gfill)}.hl-ic.down{background:var(--rfill)}
.rings-mini{padding:12px 14px}.rm-head{display:flex;align-items:center;gap:8px}.rm-head b{font-size:16px;flex:1}
.rm-head small{color:var(--ink2);font-size:13px}
.rm-row{display:flex;justify-content:space-between;margin-top:10px}
.rm-row div{display:flex;flex-direction:column;align-items:center;gap:4px;width:62px}
.rm-row span{font-size:11px;color:var(--ink2);text-align:center}
.prog-head{display:flex;align-items:center;gap:16px;padding:14px 16px}.prog-head b{display:block;font-size:18px}
.prog-head small{display:block;font-size:14px;color:var(--ink2);margin-top:3px}
.goals li{align-items:center}.mut{color:var(--ink3)!important}
.tr{font-size:13px;font-weight:600;white-space:nowrap;flex:none}.tr.flat{color:var(--ink2)}
.hcards{display:grid;grid-template-columns:1fr;gap:10px}
.hc{display:flex;gap:10px;padding:12px 14px}.hc b{display:block;font-size:16px}
.hc p{margin:4px 0 0;font-size:15px;line-height:1.38;color:var(--ink2)}.hc .tr{margin-top:2px}
.hc .trendline{color:var(--ink);font-weight:600;font-variant-numeric:tabular-nums}.hc .badge{margin-top:8px;font-size:13px}
.exps .bar{height:6px;border-radius:3px;background:var(--fill);overflow:hidden;margin:8px 0 4px}
.exps .bar i{display:block;height:100%;background:var(--blue)}
@media (min-width:701px){.hcards{grid-template-columns:1fr 1fr}}
.ic{padding:12px 14px;margin:0 0 10px}.ic-top{display:flex;align-items:center;gap:8px}.ic-top b{flex:1;font-size:16px}
.ic-top small{color:var(--ink2);font-size:13px;white-space:nowrap}
.ic-dot{width:10px;height:10px;border-radius:5px;flex:none;background:var(--ink3)}
.ic-dot.good{background:var(--gfill)}.ic-dot.bad{background:var(--rfill)}.ic-dot.warn{background:#ff9500}.ic-dot.info{background:var(--blue)}
.ic p{margin:6px 0 0;font-size:15px;line-height:1.4}.steps{margin:8px 0 0;padding-left:22px}.steps li{margin:10px 0;font-size:15px;line-height:1.4}.steps label{display:block;min-height:44px}.steps input{width:22px;height:22px;margin:0 8px 0 0;vertical-align:-5px}pre.cmd{white-space:pre-wrap;word-break:break-all;font-size:12px;margin:4px 0}.ic .rec{color:var(--ink)}.ic .details{margin:4px 0 0}
.btns{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 2px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:0 16px;border-radius:10px;
font-size:15px;font-weight:600}.btn.pri{background:var(--blue);color:#fff}.btn.sec{background:var(--fill);color:var(--ink)}
.fold{margin:12px 0 0;padding:0 14px}.fold>summary{display:flex;align-items:center;gap:8px;min-height:56px;cursor:pointer;
list-style:none}.fold>summary::-webkit-details-marker{display:none}.fold ul{padding:0 0 10px}
.fold li{font-size:14px;padding:8px 0;border-top:1px solid var(--sep);color:var(--ink2)}.fold li a{color:var(--ink2)}
.ring .track{fill:none;stroke:var(--fill)}.ring .arc{fill:none;stroke-linecap:round}
.arc.ok{stroke:var(--gfill)}.arc.bad{stroke:var(--rfill)}.arc.na{stroke:var(--ink3)}
.ring .glyph{font-size:14px;font-weight:700;text-anchor:middle;dominant-baseline:middle}
.glyph.ok{fill:var(--green)}.glyph.bad{fill:var(--red)}.glyph.na{fill:var(--ink3)}
.list li{display:flex;align-items:center;gap:12px;padding:11px 14px;border-bottom:1px solid var(--sep);min-height:44px}
.list li:last-child{border:0}.list a{color:inherit;display:contents}
.nm{flex:1;min-width:0}.nm b{display:block;font-size:16px;font-weight:600}
.nm small{display:block;font-size:13px;color:var(--ink2);margin-top:1px}
.gauge{width:84px;height:6px;border-radius:3px;background:var(--fill);overflow:hidden;flex:none}
.gauge i{display:block;height:100%;background:var(--gfill)}.gauge i.near{background:#ff9500}.gauge i.bad{background:var(--rfill)}
.pill{font-size:15px;font-weight:600;padding:5px 10px;border-radius:8px;white-space:nowrap}
.pill.up{background:var(--gt);color:var(--green)}.pill.down{background:var(--rt);color:var(--red)}
.pill.flat{background:var(--nt);color:var(--ink)}
.rt{display:flex;flex-direction:column;align-items:flex-end;gap:4px;min-width:84px}.rt b{font-size:15px}
.rt .pill{font-size:13px;padding:3px 7px}
.rt2{text-align:right}.rt2 b{display:block;font-size:16px}.rt2 small{font-size:12px}
.filters{display:flex;gap:8px;overflow-x:auto;margin:2px -16px 10px;padding:0 16px;scrollbar-width:none}
.filters::-webkit-scrollbar{display:none}
.filters a{flex:none;font-size:15px;font-weight:500;padding:0 16px;border-radius:18px;background:var(--fill);
color:var(--ink);min-height:40px;display:flex;align-items:center}
.filters a.on{background:var(--ink);color:var(--bg);font-weight:600}
.trades li{align-items:center}.trades .nm small.l2{color:var(--ink);font-size:15px;margin-top:2px}
.trades .pill{font-size:14px;padding:4px 9px}
.mainc{display:flex;gap:10px;align-items:flex-start;padding:12px 14px;border-bottom:1px solid var(--sep)}
.mainc p{margin:6px 0 0;font-size:15px;line-height:1.38}
.empty{padding:14px}
.back{margin:0 0 4px;font-size:16px}.back a{display:inline-flex;align-items:center;min-height:44px}
.sheet-h{padding:0 4px 6px}.sheet-h .sym{font-size:30px;margin:0}.sheet-h .note{padding:2px 0 0}
.sh{padding:12px 16px;margin:12px 0 0}.sh h3{font-size:13px;font-weight:600;letter-spacing:.4px;text-transform:uppercase;
color:var(--ink2);margin:2px 0 8px}.sh p{margin:6px 0;font-size:16px;line-height:1.4}
.sh .note{padding:0;font-size:14px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:8px 14px;margin:0;font-size:16px}
.kv dt{color:var(--ink2)}.kv dd{margin:0;font-weight:600;font-variant-numeric:tabular-nums}
.badge{display:inline-block;font-size:14px;font-weight:600;padding:4px 10px;border-radius:8px}
.badge.up{background:var(--gt);color:var(--green)}.badge.down{background:var(--rt);color:var(--red)}
.badge.flat{background:var(--nt);color:var(--ink)}
details.details{margin:16px 0 0}details.details>summary{display:flex;align-items:center;min-height:44px;padding:0 4px;
color:var(--ink2);font-size:16px;cursor:pointer}
.det{font-size:14px;overflow-wrap:anywhere}.det h3{font-size:13px;color:var(--ink2);margin:14px 0 4px}
.det .card{padding:10px 12px;margin:10px 0}.det table{width:100%;font-size:13px}.det pre{white-space:pre-wrap;font-size:11px}
.foot{font-size:12px;color:var(--ink2);margin:8px 4px 0}
.footer{font-size:12px;color:var(--ink3);margin:28px 4px 0}
details.q{display:inline-block;position:relative;font-size:15px;font-weight:400}
details.q summary{list-style:none;width:22px;height:22px;border-radius:11px;border:1.5px solid var(--ink3);color:var(--ink3);
font-size:13px;font-weight:600;display:flex;align-items:center;justify-content:center;cursor:pointer}
details.q summary::-webkit-details-marker{display:none}
details.q p{position:absolute;left:-60px;top:28px;z-index:9;width:min(300px,80vw);margin:0;background:var(--card);
border-radius:12px;padding:12px 14px;box-shadow:0 4px 24px rgba(0,0,0,.22);font-size:14px;line-height:1.4;color:var(--ink)}
nav.bottom{position:fixed;left:0;right:0;bottom:0;z-index:20;display:flex;justify-content:center;background:var(--bar);
border-top:.5px solid var(--sep);-webkit-backdrop-filter:blur(20px);backdrop-filter:blur(20px);
padding:0 max(4px,env(safe-area-inset-right)) env(safe-area-inset-bottom) max(4px,env(safe-area-inset-left))}
nav.bottom a{flex:1;max-width:120px;display:flex;flex-direction:column;align-items:center;padding:7px 0 6px;gap:3px;
font-size:10.5px;font-weight:500;color:var(--ink3);position:relative;min-height:50px}
nav.bottom a.on{color:var(--blue)}
nav.bottom svg{width:26px;height:26px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
nav.bottom .n{position:absolute;top:3px;left:50%;margin-left:6px;background:var(--rfill);color:#fff;font-size:12px;
font-weight:600;min-width:18px;height:18px;padding:0 5px;border-radius:9px;display:flex;align-items:center;justify-content:center}
#ptr{height:0;overflow:hidden;text-align:center;font-size:13px;color:var(--ink2);transition:height .15s}
.loading main .big,.loading main .chart,.loading main .hl p{color:transparent!important;border-radius:8px;
background:linear-gradient(90deg,var(--sk) 0%,var(--sk2) 50%,var(--sk) 100%);background-size:200% 100%;
animation:sk 1.1s linear infinite}
.loading main .chart *{visibility:hidden}
@keyframes sk{from{background-position:200% 0}to{background-position:-200% 0}}
@media (prefers-reduced-motion:reduce){@view-transition{navigation:none}.loading main *{animation:none!important}}
.tl li{display:grid;grid-template-columns:74px 10px 1fr;gap:10px;padding:10px 14px;border-bottom:1px solid var(--sep);
font-size:15px;line-height:1.38}.tl li:last-child{border:0}
.tl .tm{color:var(--ink2);font-size:13px;font-variant-numeric:tabular-nums;padding-top:1px}
.tl i{width:8px;height:8px;border-radius:4px;margin-top:6px;background:var(--ink3)}
.tl i.up{background:var(--gfill)}.tl i.down{background:var(--rfill)}
.plain p{margin:0;padding:12px 14px;font-size:15px;line-height:1.4;border-bottom:1px solid var(--sep)}
.plain p:last-child{border:0}.plain .sub{color:var(--ink2);font-size:13px;padding-bottom:0;border:0}
.more .tile{width:30px;height:30px;border-radius:7px;background:#8e8e93;display:flex;align-items:center;
justify-content:center;flex:none}
.more .tile svg{width:19px;height:19px;fill:none;stroke:#fff;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.more .val{font-size:15px;color:var(--ink2);white-space:nowrap}.more .val.down{color:var(--red)}
.opts li{padding:0}.opts a{display:flex!important;align-items:center;gap:12px;padding:11px 14px;min-height:48px;
color:var(--ink);flex:1}.opts a span{flex:1;font-size:16px}
.opts .ck{width:18px;height:18px;fill:none;stroke:var(--blue);stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
.chart .line.s1{stroke:var(--s1)}.chart .line.s2{stroke:var(--s2)}.chart .line.s3{stroke:var(--s3)}
.dot.s1{fill:var(--s1)}.dot.s2{fill:var(--s2)}.dot.s3{fill:var(--s3)}
.sw.s1{border-color:var(--s1)}.sw.s2{border-color:var(--s2)}.sw.s3{border-color:var(--s3)}
.legend.wrap{flex-wrap:wrap;gap:6px 14px}
/* stage 6: the tools pages in plain words */
kbd{font:600 14px ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--fill);color:var(--ink);border-radius:6px;
padding:2px 7px;border:1px solid var(--sep)}.btn kbd{background:transparent;border:0;padding:0;font-size:15px}
.lead{font-size:15px;color:var(--ink2);margin:4px 4px 12px}
.ctl{padding:12px 14px;margin:0 0 10px}.ctl-top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.ctl-top b{font-size:17px}.st{font-size:13px;color:var(--ink2);white-space:nowrap}.st.good{color:var(--green)}
.st.bad{color:var(--red);font-weight:600}.ctl-act{border-top:1px solid var(--sep);margin-top:10px;padding-top:10px}
.ctl-act .btn{min-width:96px}.btn.off{background:var(--fill);color:var(--ink3);cursor:default}
.ctl-act .off{font-size:13px;color:var(--ink2);margin:6px 0 0}
dl.why{margin:8px 0 0;font-size:14px;line-height:1.4}dl.why dt{color:var(--ink2);font-size:12px;margin-top:6px}
dl.why dd{margin:1px 0 0}.ctl .type{font-size:13px;color:var(--ink2);margin:10px 0 0}
.term{margin:0 0 10px}.term .details{padding:0 14px 10px}
"""


def with_looks(css: str) -> str:
    """Settings' appearance (stage 5): ``html[data-look=light|dark]`` holds the
    page's own light or dark colours whatever the phone asks; without it the
    phone decides (``prefers-color-scheme``). The colours are read from the
    stylesheet's own two blocks, so the forced looks can never drift from
    them."""
    light = re.search(r":root\{(.*?)\}", css, re.S)
    dark = re.search(r"@media \(prefers-color-scheme:dark\)\{:root\{(.*?)\}\}", css, re.S)
    if not light or not dark:
        raise ValueError("the stylesheet has no light and dark colour blocks")
    return (css + f"html[data-look=light]{{{light.group(1)};color-scheme:light}}"
            f"html[data-look=dark]{{{dark.group(1)};color-scheme:dark}}\n")


CSS = with_looks(CSS)

#: (1) the chart's hover (crosshair and tooltip; touch too); (2) live updates
#: in market hours: the page asks /api/digest once a minute and swaps its main
#: part and the tab bar when the feed changed (never while a field has focus
#: or a "?" is open); (3) a skeleton shimmer while a tapped link loads; (4)
#: pull-to-refresh in the home-screen app. GETs to this site only.
SCRIPT = """
(function(){
function charts(root){root.querySelectorAll('.plot[data-chart]').forEach(function(p){
 var d=JSON.parse(p.dataset.chart),svg=p.querySelector('svg'),cr=p.querySelector('.cross'),tip=p.querySelector('.tip');
 function show(cx){var r=svg.getBoundingClientRect(),x=(cx-r.left)/r.width*d.w,n=d.labels.length-1;
  var i=Math.round(x/d.w*n);i=Math.max(0,Math.min(n,i));var X=d.w*i/Math.max(n,1);
  cr.setAttribute('x1',X);cr.setAttribute('x2',X);cr.setAttribute('visibility','visible');
  while(tip.firstChild)tip.removeChild(tip.firstChild);var h=document.createElement('div');h.textContent=d.labels[i];
  tip.appendChild(h);d.series.forEach(function(s){var row=document.createElement('div'),b=document.createElement('b');
  b.textContent=s.text[i]||'';row.appendChild(b);row.appendChild(document.createTextNode(' '+s.label));tip.appendChild(row)});
  tip.hidden=false;var px=X/d.w*r.width;tip.style.left=(px>r.width/2?px-tip.offsetWidth-10:px+10)+'px'}
 function hide(){tip.hidden=true;cr.setAttribute('visibility','hidden')}
 svg.addEventListener('pointermove',function(e){show(e.clientX)});svg.addEventListener('pointerleave',hide);
 svg.addEventListener('touchmove',function(e){show(e.touches[0].clientX)},{passive:true});svg.addEventListener('touchend',hide)})}
charts(document);
var B=document.body;
document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('a[href^="/"]');
 if(a&&!e.metaKey&&!e.ctrlKey)B.classList.add('loading')});
addEventListener('pageshow',function(){B.classList.remove('loading')});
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


def e(value: Any) -> str:
    return escape("" if value is None else str(value))


def info(key: str) -> str:
    """The small "?" beside a section's heading: two or three plain sentences
    (``explain.HELP``). A missing key is an error."""
    return (f'<details class="q"><summary aria-label="What is this?" title="What is this?">?</summary>'
            f'<p>{e(explain.HELP[key])}</p></details>')


def section(title: str, body: str, key: str) -> str:
    return f'<section><h2>{e(title)}{info(key)}</h2>{body}</section>'


def chev() -> str:
    return '<svg class="chev" viewBox="0 0 8 14" width="8" height="14" aria-hidden="true"><path d="M1 1l6 6-6 6"/></svg>'


def seg(options: list[tuple[str, str]], on: str) -> str:
    """A segmented control: (href, label) links; ``on`` is the label shown on."""
    return ('<div class="seg" role="tablist">' + "".join(
        f'<a href="{e(href)}" role="tab" class="{"on" if label == on else ""}"'
        f' aria-selected="{"true" if label == on else "false"}">{e(label)}</a>' for href, label in options) + "</div>")


def chips(options: list[tuple[str, str]], on: str, tone_: str) -> str:
    """Range chips, the chosen one tinted by the line's direction."""
    return (f'<div class="chips {tone_}">' + "".join(
        f'<a href="{e(href)}" class="{"on" if label == on else ""}">{e(label)}</a>' for href, label in options) + "</div>")


def ring(fraction: float, state: str, size: int = 64, stroke: int = 8, glyph: str = "", label: str = "") -> str:
    """An activity ring: ``state`` ok (green), bad (red) or na (grey)."""
    r = (size - stroke) / 2
    c = 2 * math.pi * r
    arc = c * max(0.0, min(1.0, fraction))
    return (f'<svg class="ring" viewBox="0 0 {size} {size}" width="{size}" height="{size}" role="img" '
            f'aria-label="{e(label)}"><circle cx="{size / 2}" cy="{size / 2}" r="{r}" class="track" '
            f'stroke-width="{stroke}"/><circle cx="{size / 2}" cy="{size / 2}" r="{r}" class="arc {state}" '
            f'stroke-width="{stroke}" stroke-dasharray="{arc:.1f} {c:.1f}" transform="rotate(-90 {size / 2} {size / 2})"/>'
            f'<text x="50%" y="54%" class="glyph {state}">{e(glyph)}</text></svg>')


def _path(values: list[float], w: float, h: float, lo: float, hi: float, pad: float = 6) -> list[tuple[float, float]]:
    span = (hi - lo) or 1.0
    n = len(values)
    return [(i * w / max(1, n - 1), pad + (h - 2 * pad) * (1 - (v - lo) / span)) for i, v in enumerate(values)]


def _d(pts: list[tuple[float, float]]) -> str:
    return " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(pts))


def line_chart(labels: list[str], mine: list[float], texts: list[str], tone_: str, bench: Optional[list[float]] = None,
               bench_texts: Optional[list[str]] = None, w: int = 358, h: int = 170, label: str = "This account",
               bench_label: str = "S&P 500") -> str:
    """One axis. ``mine`` and ``bench`` are returns from the window's start
    (so the gap between the lines is the difference); the account's line
    takes its direction's colour, the S&P 500 a dashed grey. The hover shows
    ``texts`` (the person's figures, already formatted) at each point."""
    allv = list(mine) + list(bench or []) + [0.0]
    lo, hi = min(allv), max(allv)
    pad = (hi - lo) * 0.06 or 0.001
    lo, hi = lo - pad, hi + pad
    pts = _path(mine, w, h, lo, hi)
    zero = _path([0.0, 0.0], w, h, lo, hi)[0][1]
    out = [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" '
           f'aria-label="{e(label)}: {e(texts[-1] if texts else "")}">',
           f'<line x1="0" x2="{w}" y1="{zero:.1f}" y2="{zero:.1f}" class="zero"/>']
    if bench:
        out.append(f'<path d="{_d(_path(bench, w, h, lo, hi))}" class="bench"/>')
    out.append(f'<path d="{_d(pts)}" class="line {tone_}"/>')
    lx, ly = pts[-1]
    out.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="4.5" class="dot {tone_}"/>')
    out.append(f'<line class="cross" x1="0" x2="0" y1="0" y2="{h}" visibility="hidden"/>')
    out.append(f'<rect class="hit" x="0" y="0" width="{w}" height="{h}"/></svg>')
    series = [{"label": label, "text": texts}]
    if bench and bench_texts:
        series.append({"label": bench_label, "text": bench_texts})
    data = json.dumps({"w": w, "labels": labels, "series": series})
    legend = ""
    if bench:
        legend = (f'<div class="legend"><span><i class="sw {tone_}"></i>{e(label)}</span>'
                  f'<span><i class="sw sp"></i>{e(bench_label)}</span></div>')
    return f'<div class="plot" data-chart="{e(data)}">{"".join(out)}<div class="tip" hidden></div></div>{legend}'


def spark(values: list[float], w: int = 64, h: int = 28) -> str:
    if len(values) < 2:
        return f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true"></svg>'
    tone_ = plain.tone(values[-1] / values[0] - 1 if values[0] else None)
    return (f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true"><path d="'
            f'{_d(_path(values, w, h, min(values), max(values), 3))}" class="line thin {tone_}"/></svg>')


def multi_chart(days: list, lines: list[tuple[str, int, dict]], bench: tuple[str, dict], day_label,
                w: int = 358, h: int = 190) -> str:
    """One axis, several accounts and the S&P 500 (dashed grey). ``lines``:
    (label, colour slot 1-3, {day: growth from the chart's start, as a
    fraction}); each line is drawn over its own days only and starts with a
    dot. Colour names a line, never grades it (the dataviz palette's fixed
    order); a legend is always shown. The hover shows every line's figure on
    the day under the finger."""
    if len(days) < 2:
        return ""
    index = {d: i for i, d in enumerate(days)}
    allv = [v for _, _, pts in lines for v in pts.values()] + list(bench[1].values()) + [0.0]
    lo, hi = min(allv), max(allv)
    pad = (hi - lo) * 0.06 or 0.001
    lo, hi = lo - pad, hi + pad
    n = len(days) - 1

    def xy(d, v) -> tuple[float, float]:
        return 6 + (w - 12) * index[d] / n, 6 + (h - 12) * (1 - (v - lo) / (hi - lo))

    zero = xy(days[0], 0.0)[1]
    out = [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{e(bench[0])} and each account '
           f'since it started">', f'<line x1="0" x2="{w}" y1="{zero:.1f}" y2="{zero:.1f}" class="zero"/>']
    bpts = [xy(d, bench[1][d]) for d in days if d in bench[1]]
    if len(bpts) >= 2:
        out.append(f'<path d="{_d(bpts)}" class="bench"/>')
    for _, slot, pts in lines:
        ordered = [xy(d, pts[d]) for d in days if d in pts]
        if len(ordered) >= 2:
            out.append(f'<path d="{_d(ordered)}" class="line s{slot}"/>')
        if ordered:
            x0, y0 = ordered[0]
            out.append(f'<circle cx="{x0:.1f}" cy="{y0:.1f}" r="3.5" class="dot s{slot}"/>')
    out.append(f'<line class="cross" x1="0" x2="0" y1="0" y2="{h}" visibility="hidden"/>')
    out.append(f'<rect class="hit" x="0" y="0" width="{w}" height="{h}"/></svg>')
    series = [{"label": label, "text": [plain.pct(pts[d], 1) if d in pts else "" for d in days]}
              for label, _, pts in lines]
    series.append({"label": bench[0], "text": [plain.pct(bench[1][d], 1) if d in bench[1] else "" for d in days]})
    data = json.dumps({"w": w, "labels": [day_label(d) for d in days], "series": series})
    legend = ('<div class="legend wrap">'
              + "".join(f'<span><i class="sw s{slot}"></i>{e(label)}</span>' for label, slot, _ in lines)
              + f'<span><i class="sw sp"></i>{e(bench[0])}</span></div>')
    return f'<div class="plot" data-chart="{e(data)}">{"".join(out)}<div class="tip" hidden></div></div>{legend}'


def tabbar(path: str, count: int) -> str:
    on = next((href for href, _, _ in TABS if href == path), "/more")
    items = []
    for href, label, icon in TABS:
        badge = (f'<span class="n" aria-label="{count} need you">{count}</span>'
                 if href == "/inbox" and count else "")
        items.append(f'<a href="{href}" class="{"on" if href == on else ""}"'
                     f'{" aria-current=page" if href == on else ""}><svg viewBox="0 0 24 24" aria-hidden="true">'
                     f'{icon}</svg>{badge}<span>{e(label)}</span></a>')
    return f'<nav class="bottom" aria-label="Main">{"".join(items)}</nav>'


def app(path: str, title: str, body: str, feed: dict, now: datetime, *, count: int, live: bool,
        updated: str = "") -> str:
    """A whole page in the new shell. ``count`` is the Inbox's red count;
    ``live`` turns on the minute probe (market hours)."""
    head = (f'<header class="lt"><h1>{e(title)}</h1>'
            + (f"<small>{e(updated)}</small>" if updated else "") + "</header>")
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
            f'<meta name="robots" content="noindex"><meta name="apple-mobile-web-app-capable" content="yes">'
            f'<meta name="mobile-web-app-capable" content="yes">'
            f'<meta name="apple-mobile-web-app-status-bar-style" content="default">'
            f'<meta name="apple-mobile-web-app-title" content="Trading">'
            f'<meta name="theme-color" content="{THEME_LIGHT}" media="(prefers-color-scheme: light)">'
            f'<meta name="theme-color" content="{THEME_DARK}" media="(prefers-color-scheme: dark)">'
            f'<link rel="manifest" href="{MANIFEST}"><link rel="apple-touch-icon" href="{ICON_180}">'
            f'<link rel="icon" href="{ICON_180}"><title>{e(title)}</title><style>{CSS}</style></head>'
            f'<body data-written="{e(feed.get("written_at") or "")}" data-poll="{"1" if live else "0"}">'
            f'<div id="ptr" aria-hidden="true"></div>{head}<main>{body}<p class="footer">{e(FOOTER)}</p></main>'
            f'{tabbar(path, count)}<script>{SCRIPT}</script></body></html>')


# -- the home-screen app: manifest and icon, made here (no file is served by path) ------------

MANIFEST = "/manifest.webmanifest"
ICON_180, ICON_512 = "/apple-touch-icon.png", "/icon-512.png"


def manifest() -> bytes:
    return json.dumps({
        "name": "Trading", "short_name": "Trading", "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": THEME_LIGHT, "theme_color": THEME_LIGHT,
        "icons": [{"src": ICON_180, "sizes": "180x180", "type": "image/png"},
                  {"src": ICON_512, "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
    }).encode("utf-8")


def _png(width: int, height: int, rows: list[bytes]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + row for row in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


_ICONS: dict[int, bytes] = {}


def icon(size: int) -> bytes:
    """A green rising line on a dark square (iOS rounds the corners itself)."""
    if size in _ICONS:
        return _ICONS[size]
    bg, fg = (16, 18, 20), (52, 199, 89)
    pts = [(0.18, 0.70), (0.40, 0.50), (0.56, 0.60), (0.82, 0.30)]
    pts = [(x * size, y * size) for x, y in pts]
    radius = size * 0.045
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            best = float("inf")
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                dx, dy = x2 - x1, y2 - y1
                t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
                best = min(best, math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)))
            a = max(0.0, min(1.0, radius - best + 0.5))
            row += bytes(int(b + (f - b) * a) for b, f in zip(bg, fg))
        rows.append(bytes(row))
    _ICONS[size] = _png(size, size, rows)
    return _ICONS[size]


#: fixed routes the web answers with bytes made here: (content type, maker)
STATIC = {MANIFEST: ("application/manifest+json", manifest), ICON_180: ("image/png", lambda: icon(180)),
          ICON_512: ("image/png", lambda: icon(512))}
