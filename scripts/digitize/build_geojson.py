import json, re, unicodedata
from collections import defaultdict
import shapely
from shapely.geometry import LineString, MultiLineString, Polygon, Point
from shapely.ops import unary_union, polygonize
from pyproj import Transformer

# ---- faces
lines = json.load(open('/tmp/all_lines.json'))
segs = [shapely.set_precision(LineString([(float(x), float(y)) for x, y in pl]), 1.0)
        for pl in lines if len(pl) >= 2]
segs = [s for s in segs if not s.is_empty]
faces = [f for f in polygonize(unary_union(MultiLineString([s.coords for s in segs]))) if isinstance(f, Polygon)]
faces = [f for f in faces if f.area > 500]

def inb(x, y, b): return b[0] <= x <= b[2] and b[1] <= y <= b[3]
EXCLUDE = [(1755, 0, 2990, 740), (2450, 1700, 2870, 2384), (0, 2120, 700, 2384)]
def is_barri(f):
    c = f.centroid
    return f.area < 1_000_000 and not any(inb(c.x, c.y, b) for b in EXCLUDE)
barris = [f for f in faces if is_barri(f)]

# ---- number tokens (small on-map labels)
html = open('/tmp/palma.txt', encoding='utf-8', errors='replace').read()
W = [(float(a), float(b), float(c), float(d), t.strip()) for a, b, c, d, t in
     re.findall(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>', html)]
toks = []
for xmin, ymin, xmax, ymax, t in W:
    if re.fullmatch(r'\d{1,2}', t) and (ymax - ymin) < 18:
        cx, cy = (xmin+xmax)/2, (ymin+ymax)/2
        if not any(inb(cx, cy, b) for b in EXCLUDE):
            toks.append((int(t), cx, cy))

# ---- face -> number (choose single distinct number per face; if many, nearest-centroid token)
face_nums = defaultdict(set)
face_tok = defaultdict(list)
for n, cx, cy in toks:
    p = Point(cx, cy)
    for i, f in enumerate(barris):
        if f.contains(p):
            face_nums[i].add(n); face_tok[i].append((n, p))
num_face = {}
for i, f in enumerate(barris):
    ns = face_nums.get(i, set())
    if len(ns) == 1:
        n = next(iter(ns)); num_face.setdefault(n, i)
    elif len(ns) > 1:  # pick number whose token is closest to centroid
        best = min(face_tok[i], key=lambda t: t[1].distance(f.centroid))
        num_face.setdefault(best[0], i)

names = {int(k): v for k, v in json.load(open('/tmp/legend_names.json')).items()}
geo = json.load(open('/tmp/georef.json'))
ax, bx = geo['x']['a'], geo['x']['b']; ay, by = geo['y']['a'], geo['y']['b']

# catalogue for district
cat = json.load(open('/Users/robertobeth/repos/palma-330300-viewer/data/barris_cataleg.json'))
def norm(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    for a in ("el ", "la ", "es ", "son ", "sa ", "s'", "l'"):
        if s.startswith(a): s = s[len(a):]
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()
cat_by = {norm(b['name_ca']): b for b in cat['barris']}

tr = Transformer.from_crs(25831, 4326, always_xy=True)
feats = []
for n in range(1, 90):
    i = num_face.get(n)
    if i is None: continue
    f = barris[i]
    # page -> UTM -> WGS84
    ring = []
    for x, y in f.exterior.coords:
        ux, uy = ax*x+bx, ay*y+by
        lon, lat = tr.transform(ux, uy)
        ring.append([round(lon, 6), round(lat, 6)])
    cm = cat_by.get(norm(names.get(n, '')))
    feats.append({"type": "Feature",
                  "properties": {"barri": n, "name": names.get(n), "district": cm['district'] if cm else None,
                                 "code": cm['code'] if cm else None},
                  "geometry": {"type": "Polygon", "coordinates": [ring]}})

fc = {"type": "FeatureCollection", "name": "palma_barris_digitized",
      "source": "Digitized from IMI Palma 'Districtes i zones estadístiques' (georef UTM31N)", "features": feats}
json.dump(fc, open('/tmp/palma_barris_digitized.geojson', 'w'), ensure_ascii=False)
print("features:", len(feats), "of 89")
print("missing:", [n for n in range(1, 90) if n not in num_face])
print("with district:", sum(1 for f in feats if f['properties']['district']))

# verification plot (page coords) with numbers
try:
    from PIL import Image, ImageDraw, ImageFont
    sc = 0.5; img = Image.new('RGB', (int(3370*sc), int(2384*sc)), 'white'); d = ImageDraw.Draw(img)
    for n in range(1, 90):
        i = num_face.get(n)
        if i is None: continue
        f = barris[i]
        d.polygon([(x*sc, y*sc) for x, y in f.exterior.coords], outline=(200, 0, 0))
        c = f.centroid
        d.text((c.x*sc-4, c.y*sc-4), str(n), fill=(0, 0, 150))
    img.save('/tmp/digitized_check.png'); print("plot /tmp/digitized_check.png")
except Exception as e:
    print("plot fail", e)
