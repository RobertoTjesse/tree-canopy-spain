import re, json
import numpy as np

html = open('/tmp/palma.txt', encoding='utf-8', errors='replace').read()
words = re.findall(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>', html)
xs, ys = [], []   # (page_coord, utm_value)
Xlabels, Ylabels = [], []
for xmin, ymin, xmax, ymax, txt in words:
    xmin,ymin,xmax,ymax = map(float,(xmin,ymin,xmax,ymax))
    t = txt.strip()
    if not re.fullmatch(r'\d{6}', t):  # x-axis: 6-digit 46xxxx..
        pass
    if re.fullmatch(r'4[0-9]{5}', t) and t.startswith(('46','47','48')):
        cx = (xmin+xmax)/2; cy=(ymin+ymax)/2
        xs.append((cx, int(t))); Xlabels.append((cx,cy,int(t)))
    elif re.fullmatch(r'4[0-9]{6}', t) and t.startswith('43'):
        cx = (xmin+xmax)/2; cy=(ymin+ymax)/2
        ys.append((cy, int(t))); Ylabels.append((cx,cy,int(t)))

print("x labels:", len(xs), [v for _,v in xs][:12])
print("y labels:", len(ys), [v for _,v in ys][:12])

def fit(pairs):
    c = np.array([p[0] for p in pairs]); v = np.array([p[1] for p in pairs], float)
    A = np.vstack([c, np.ones_like(c)]).T
    (a,b), *_ = np.linalg.lstsq(A, v, rcond=None)
    resid = v - (a*c+b)
    return a,b,float(np.sqrt((resid**2).mean())),float(np.abs(resid).max())

ax,bx,rx,mx = fit(xs)
ay,by,ry,my = fit(ys)
print(f"UTMx = {ax:.5f}*px + {bx:.2f}   rmse={rx:.2f}m max={mx:.2f}m")
print(f"UTMy = {ay:.5f}*py + {by:.2f}   rmse={ry:.2f}m max={my:.2f}m")
geo = {"x":{"a":ax,"b":bx},"y":{"a":ay,"b":by}}
json.dump(geo, open('/tmp/georef.json','w'))
# sanity: page center -> UTM
print("center page (1685,1192) -> UTM x=%.0f y=%.0f" % (ax*1685+bx, ay*1192+by))
