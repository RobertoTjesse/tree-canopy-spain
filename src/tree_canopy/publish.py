"""publish: one self-contained offline map.html (no network, no external libraries) with a 3/30/300 switch."""

from __future__ import annotations

import html
import json

import geopandas as gpd
import numpy as np

from .config import CityConfig

TEMPLATE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>3-30-300 — __NAME__</title>
<style>body{font:14px system-ui,sans-serif;margin:0;display:flex;height:100vh}#side{flex:none;width:330px;box-sizing:border-box;padding:14px;overflow:auto;border-right:1px solid #ddd}
#c{flex:1;background:#f4f6f4}button{padding:6px 14px;margin:2px;border:1px solid #888;background:#fff;cursor:pointer}button.on{background:#2e7d32;color:#fff}
.sw{display:inline-block;width:14px;height:14px;vertical-align:middle;margin-right:4px}#tip{position:fixed;background:#fff;border:1px solid #888;padding:6px;display:none;font-size:12px}
h1{font-size:18px;margin:0 0 6px}small{color:#555}details{margin-top:12px}pre{white-space:pre-wrap;font-size:11px}</style></head><body>
<div id="side"><h1>3-30-300 — __NAME__</h1><small>Aggregation tier: <b>__TIER__</b></small><div style="margin:10px 0">
<button data-k="3" class="on">3 trees</button><button data-k="30">30 % canopy</button><button data-k="300">300 m park</button></div>
<div id="desc"></div><div id="legend"></div><div id="city"></div>
<details><summary>Assumptions (METHOD.md)</summary><pre>__METHOD__</pre></details><p><small>__ATTR__</small></p></div>
<canvas id="c"></canvas><div id="tip"></div>
<script>const DATA=__DATA__;const CITY=__CITY__;
const DESC={"3":"Share of dwellings with ≥3 trees visible within 30 m of the façade.","30":"Share of dwellings with ≥30 % canopy within 500 m.","300":"Share of dwellings within 300 m walking of a public green ≥300 m²."};
const cv=document.getElementById('c'),ctx=cv.getContext('2d'),tip=document.getElementById('tip');let key='3',view,hit=[];
const ramp=v=>{const a=[[198,40,40],[255,193,7],[46,125,50]];const t=Math.max(0,Math.min(1,v));const i=t<.5?0:1,f=t<.5?t*2:(t-.5)*2;return 'rgb('+a[i].map((c,j)=>Math.round(c+(a[i+1][j]-c)*f)).join(',')+')'};
let minx=1e9,miny=1e9,maxx=-1e9,maxy=-1e9;const lat0=DATA.features.length?DATA.features[0].geometry.coordinates[0][0][1]:0,k=Math.cos(lat0*Math.PI/180);
const rings=f=>f.geometry.type=='Polygon'?[f.geometry.coordinates]:f.geometry.coordinates;
DATA.features.forEach(f=>rings(f).forEach(p=>p[0].forEach(c=>{minx=Math.min(minx,c[0]*k);maxx=Math.max(maxx,c[0]*k);miny=Math.min(miny,c[1]);maxy=Math.max(maxy,c[1])})));
function draw(){cv.width=cv.clientWidth;cv.height=cv.clientHeight;const s=Math.min(cv.width/(maxx-minx),cv.height/(maxy-miny))*.95;
const ox=(cv.width-(maxx-minx)*s)/2,oy=(cv.height-(maxy-miny)*s)/2;view=c=>[ox+(c[0]*k-minx)*s,cv.height-oy-(c[1]-miny)*s];hit=[];
DATA.features.forEach(f=>{const v=f.properties['share_has_'+key+'_weighted']??f.properties['share_has_'+key];ctx.fillStyle=(v==null||isNaN(v))?'#bbb':ramp(v);
rings(f).forEach(p=>{ctx.beginPath();p[0].forEach((c,i)=>{const q=view(c);i?ctx.lineTo(q[0],q[1]):ctx.moveTo(q[0],q[1])});ctx.closePath();ctx.fill();ctx.strokeStyle='#333';ctx.lineWidth=.6;ctx.stroke();hit.push([p[0].map(view),f,v])})});
document.getElementById('desc').textContent=DESC[key];
document.getElementById('legend').innerHTML=['0 %','50 %','100 %'].map((t,i)=>'<span class="sw" style="background:'+ramp(i/2)+'"></span>'+t).join(' ')+' <span class="sw" style="background:#bbb"></span>no data';
const cr=CITY['share_has_'+key+'_weighted'],n=CITY['n_valued_'+key];document.getElementById('city').innerHTML='<p><b>City:</b> '+(cr==null?'not computed (see coverage.md)':(100*cr).toFixed(1)+' % (n='+n+')')+'</p>'}
function inside(pt,r){let c=false;for(let i=0,j=r.length-1;i<r.length;j=i++){if((r[i][1]>pt[1])!=(r[j][1]>pt[1])&&pt[0]<(r[j][0]-r[i][0])*(pt[1]-r[i][1])/(r[j][1]-r[i][1])+r[i][0])c=!c}return c}
cv.onmousemove=e=>{const r=cv.getBoundingClientRect(),pt=[e.clientX-r.left,e.clientY-r.top];const h=hit.find(x=>inside(pt,x[0]));if(!h){tip.style.display='none';return}
tip.style.display='block';tip.style.left=e.clientX+12+'px';tip.style.top=e.clientY+12+'px';const p=h[1].properties;tip.innerHTML='<b>'+(p.name||p.unit_id)+'</b><br>'+(h[2]==null||isNaN(h[2])?'no data':(100*h[2]).toFixed(1)+' %')+'<br>dwellings(parts): '+p.n_parts};
document.querySelectorAll('button').forEach(b=>b.onclick=()=>{document.querySelectorAll('button').forEach(x=>x.classList.remove('on'));b.classList.add('on');key=b.dataset.k;draw()});
window.onresize=draw;draw();</script></body></html>"""


def publish(cfg: CityConfig, method_md: str = "") -> str:
    out = cfg.paths.outputs
    g = gpd.read_parquet(out / "barris.geoparquet")
    tier = str(g["tier"].iloc[0]) if len(g) else "n/a"
    g = g.dropna(subset=["geometry"]).copy()
    g["geometry"] = g.geometry.simplify(3.0)
    g = g.to_crs(4326)
    keep = [c for c in g.columns if c.startswith(("share_has", "n_valued", "n_parts", "name", "unit_id"))] + ["geometry"]
    data = json.loads(g[keep].to_json(na="null"))
    import pandas as pd
    city = pd.read_csv(out / "city.csv").iloc[0].replace({np.nan: None}).to_dict()
    page = (TEMPLATE.replace("__NAME__", html.escape(cfg.display_name)).replace("__TIER__", html.escape(tier))
            .replace("__METHOD__", html.escape(method_md)).replace("__ATTR__", html.escape(cfg.attribution))
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/")).replace("__CITY__", json.dumps(city, default=str)))
    p = out / "map.html"
    p.write_text(page, encoding="utf-8")
    return str(p)
