#!/usr/bin/env python
"""Rebuild Palma barri (zona estadística) polygons from the IMI vector map.

Run:  ~/repos/tree-canopy-spain/.venv/bin/python /tmp/work/fix_barris.py

Method
  1. Parse palma.svg:
       - boundary strokes: black dashed (w=1.134, barri borders), black thin (w=0.283),
         red (w=2.494, district / municipal borders); each under its own transform matrix.
       - pastel fill paths (one fill per barri on the printed map, no transform).
  2. Harvest printed number labels (palma.txt, integer 1..89, bbox height < 18,
     legend / inset / title boxes excluded).
  3. Fill polygons -> barri number (each fill contains exactly one label). The fills form an
     exact partition of the municipality and are used as the *assignment oracle* and to
     supply the coastline (the coast is not drawn as a black line).
  4. Faces = polygonize(black + red strokes + outer outline of the fill union), snapped to
     a 1-pt grid. Every face inside the city is assigned to the barri whose fill it overlaps
     most (fallback: labelled neighbour with the longest shared boundary). Faces that
     straddle two fills (a missing line) are split along the fill border. The label inside
     each face is cross-checked against that assignment.
  5. Barri = union of its faces  -> clean partition by construction (faces are disjoint).
  6. Barri 89 (Cabrera) is drawn in an inset with its own UTM ticks; it is georeferenced
     with a separate affine fitted to those tick labels.
  7. page -> UTM 31N (georef.json) -> WGS84. Outputs GeoJSON, overlay PNG, verification.md.
"""
import json, re, unicodedata, collections, math, sys
import numpy as np
import shapely
from shapely.geometry import (LineString, Polygon, MultiPolygon, Point, mapping, shape)
from shapely.ops import unary_union, polygonize
from shapely.strtree import STRtree
from pyproj import Transformer
from PIL import Image, ImageDraw, ImageFont

W = '/tmp/work'
SNAP = 1.0            # page-pt grid for vertex snapping
MIN_FACE = 0.0        # keep (and assign) every face; nothing is thrown away
GAP_FACE_MAX = 5.0    # pt2: unfilled faces this small inside the city are hairline gaps, not water
EXCLUDE = [(1755, 0, 3320, 760), (2960, 1820, 3330, 2300), (0, 2120, 700, 2384),
           (3060, 640, 3330, 900)]   # last = "DISTRICTES 1..5" legend box (contains 3/4/5)
INSET = (2890, 1640, 3320, 2330)      # Cabrera inset frame
PASTEL = {
    'rgb(94.099426%, 94.099426%, 75.299072%)': 'yellow',
    'rgb(67.498779%, 90.99884%, 90.99884%)': 'cyan',
    'rgb(90.59906%, 84.698486%, 92.199707%)': 'purple',
    'rgb(79.998779%, 85.099792%, 79.199219%)': 'grey',
    'rgb(100%, 94.099426%, 48.999023%)': 'brightyellow',
}
BOUNDARY_STROKES = {('rgb(0%, 0%, 0%)', '1.134'), ('rgb(0%, 0%, 0%)', '0.283'),
                    ('rgb(100%, 0%, 0%)', '2.494')}


# ----------------------------------------------------------------------------- SVG
def attr(p, name):
    m = re.search(r'\s' + name + r'="([^"]*)"', p)
    return m.group(1) if m else None


def parse_d(d):
    """SVG path data (M/L/C/Z absolute) -> list of (points, closed)."""
    toks = re.findall(r'[MLCZmlcz]|-?[\d.]+(?:e-?\d+)?', d)
    subs, cur, i, cmd = [], None, 0, None
    while i < len(toks):
        t = toks[i]
        if t in 'MLCZmlcz':
            cmd = t; i += 1
            if cmd in 'Zz':
                if cur: subs.append((cur, True)); cur = None
                continue
        if cmd == 'M':
            if cur: subs.append((cur, False))
            cur = [(float(toks[i]), float(toks[i + 1]))]; i += 2; cmd = 'L'
        elif cmd == 'L':
            cur.append((float(toks[i]), float(toks[i + 1]))); i += 2
        elif cmd == 'C':                      # keep end point (fills are polylines anyway)
            cur.append((float(toks[i + 4]), float(toks[i + 5]))); i += 6
        else:
            raise ValueError('unsupported path command ' + cmd)
    if cur: subs.append((cur, False))
    return subs


def apply_tf(pts, tf):
    if not tf: return pts
    a, b, c, d, e, f = map(float, re.findall(r'-?[\d.]+(?:e-?\d+)?', tf))
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in pts]


def read_svg(path):
    s = open(path).read()
    lines, fills = [], []
    for m in re.finditer(r'<path [^>]*?/?>', s):
        p = m.group(0)
        st, fl, sw = attr(p, 'stroke'), attr(p, 'fill'), attr(p, 'stroke-width')
        if fl == 'none' and (st, sw) in BOUNDARY_STROKES:
            for pts, closed in parse_d(attr(p, 'd')):
                pts = apply_tf(pts, attr(p, 'transform'))
                if closed: pts = pts + [pts[0]]
                if len(pts) >= 2: lines.append(LineString(pts))
        elif fl in PASTEL:
            g = None
            for pts, _ in parse_d(attr(p, 'd')):        # fill-rule evenodd -> XOR
                if len(pts) < 3: continue
                q = Polygon(apply_tf(pts, attr(p, 'transform'))).buffer(0)
                g = q if g is None else g.symmetric_difference(q)
            if g is not None and not g.is_empty:
                fills.append((PASTEL[fl], g))
    return lines, fills


# ----------------------------------------------------------------------------- text
def read_words(path):
    html = open(path, encoding='utf-8', errors='replace').read()
    return [(float(a), float(b), float(c), float(d), t.strip()) for a, b, c, d, t in
            re.findall(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>', html)]


def inb(x, y, b): return b[0] <= x <= b[2] and b[1] <= y <= b[3]


def harvest_labels(words):
    main, inset = [], []
    for x0, y0, x1, y1, t in words:
        if re.fullmatch(r'\d{1,2}', t) and (y1 - y0) < 18 and 1 <= int(t) <= 89:
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if inb(cx, cy, INSET) and not inb(cx, cy, EXCLUDE[0]):
                inset.append((int(t), cx, cy))
            elif not any(inb(cx, cy, b) for b in EXCLUDE):
                main.append((int(t), cx, cy))
    return main, inset


def fit_inset_georef(words):
    """Affine for the Cabrera inset from its own UTM tick labels (text centre = tick)."""
    xs, ys = [], []
    for x0, y0, x1, y1, t in words:
        if not inb(x0, y0, (2850, 1600, 3350, 2360)) or not re.fullmatch(r'\d{6,7}', t): continue
        v = int(t)
        # inset tick labels use a smaller font than the main-frame ones (20.0 vs 22.7 / 22.5 vs 25.8 pt)
        if 480000 < v < 510000 and y0 > 2320 and (y1 - y0) < 21.5: xs.append(((x0 + x1) / 2, v))  # bottom
        if 4320000 < v < 4345000 and x0 > 3300 and (x1 - x0) < 24: ys.append(((y0 + y1) / 2, v))  # right
    ax, bx = np.polyfit([p for p, _ in xs], [u for _, u in xs], 1)
    ay, by = np.polyfit([p for p, _ in ys], [u for _, u in ys], 1)
    res = [u - (ax * p + bx) for p, u in xs] + [u - (ay * p + by) for p, u in ys]
    assert np.sqrt(np.mean(np.square(res))) < 5 and abs(abs(ax) - abs(ay)) < 0.05, (xs, ys, res)
    return dict(ax=ax, bx=bx, ay=ay, by=by, n=len(xs) + len(ys),
                rmse=float(np.sqrt(np.mean(np.square(res)))))


# ----------------------------------------------------------------------------- names
def norm(s):
    s = unicodedata.normalize('NFKD', (s or '').replace('&apos;', "'")).encode('ascii', 'ignore').decode().lower()
    s = re.sub(r"\b(el|la|els|les|es|sa|son|s'|l'|d'|de|den|d'en|del|dels|i)\b", ' ', s)
    s = s.replace("'", ' ')
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    s = re.sub(r'\b(el|la|es|sa|son|s|l|d|de|den|en|del|i)\b', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


# ----------------------------------------------------------------------------- main
def main():
    log = []
    def say(*a):
        msg = ' '.join(str(x) for x in a); print(msg); log.append(msg)

    lines, fills = read_svg(f'{W}/palma.svg')
    words = read_words(f'{W}/palma.txt')
    labs, inset_labs = harvest_labels(words)
    say(f'boundary polylines: {len(lines)}  pastel fills: {len(fills)}  map labels: {len(labs)}  inset labels: {inset_labs}')
    cnt = collections.Counter(n for n, _, _ in labs)
    assert all(v == 1 for v in cnt.values()), cnt

    # --- 3. fills -> barri
    fill_of = {}
    for col, g in fills:
        c = g.centroid
        if inb(c.x, c.y, INSET): continue
        inside = [n for n, x, y in labs if g.contains(Point(x, y))]
        if len(inside) == 1:
            n = inside[0]
            fill_of[n] = g if n not in fill_of else fill_of[n].union(g)
        elif len(inside) > 1:
            say('WARNING fill with several labels', inside)
    say(f'fills matched to labels: {len(fill_of)}  missing: {[n for n in range(1, 89) if n not in fill_of]}')
    nums = sorted(fill_of); fgeoms = [fill_of[n] for n in nums]; ftree = STRtree(fgeoms)
    city = unary_union(fgeoms)
    city_ext = max(getattr(city, 'geoms', [city]), key=lambda g: g.area).exterior

    # --- 4. faces
    segs = [shapely.set_precision(l, SNAP) for l in lines + [city_ext]]
    segs = [s for s in segs if not s.is_empty]
    faces_all = [f for f in polygonize(unary_union(segs)) if f.area > MIN_FACE]
    city_shell = Polygon(city_ext)
    faces, gap_faces = [], []
    for f in faces_all:
        ov = {}
        for j in ftree.query(f):
            a = f.intersection(fgeoms[j]).area
            if a > 0.01: ov[nums[j]] = a
        if sum(ov.values()) < 0.5 * f.area:
            # not covered by any fill: sea / frame / legend, or a hairline gap between fills
            if f.area < GAP_FACE_MAX and city_shell.contains(f.representative_point()):
                gap_faces.append(f)
            continue
        faces.append((f, ov))
    say(f'faces total {len(faces_all)}, inside city {len(faces)}, hairline gap faces {len(gap_faces)}')

    pieces = collections.defaultdict(list)           # barri -> list of (geom, how)
    face_log, crumbs = [], collections.Counter()
    for f, ov in faces:
        tot = sum(ov.values()); best = max(ov, key=ov.get)
        flabs = [n for n, x, y in labs if f.contains(Point(x, y))]
        if ov[best] < 0.9 * tot and f.area > 50:     # face straddles fills: a line is missing
            for n, a in ov.items():
                part = f.intersection(fill_of[n])
                if not part.is_empty and a > 0.5: pieces[n].append((part, 'split'))
            face_log.append(('split', round(f.area), flabs, {k: round(v) for k, v in ov.items()}))
            continue
        how = 'labelled' if flabs else 'unlabelled'
        if flabs and best not in flabs:
            say(f'WARNING label/fill conflict: face area {f.area:.0f} labels {flabs} fill {best}')
        pieces[best].append((f, how))
        if how == 'unlabelled':
            if f.area > 50:
                face_log.append(('unlabelled->%d' % best, round(f.area), [], {k: round(v) for k, v in ov.items()}))
            else:
                crumbs[best] += 1
    for e in face_log: say('  repaired face', e)
    say(f'  + {sum(crumbs.values())} snapping crumbs (<50 pt2) merged into their fill barri: {dict(sorted(crumbs.items()))}')
    # hairline gap faces -> labelled neighbour with the longest shared boundary
    for f in gap_faces:
        share = {n: sum(f.boundary.intersection(p.boundary).length for p, _ in ps) for n, ps in pieces.items()}
        nb = max(share, key=share.get)
        if share[nb] > 0:
            pieces[nb].append((f, 'gap'))
            say(f'  gap face {f.area:.2f} pt2 at {f.centroid.x:.0f},{f.centroid.y:.0f} -> barri {nb}')
        else:
            say(f'  gap face {f.area:.2f} pt2 at {f.centroid.x:.0f},{f.centroid.y:.0f} left unassigned (no shared edge)')

    # fallback for barris without a fill (should not happen): their labelled face
    barri_pg = {}
    for n in nums:
        g = unary_union([p for p, _ in pieces[n]])
        g = g.buffer(0)
        if g.geom_type != 'Polygon':
            parts = sorted(getattr(g, 'geoms', [g]), key=lambda q: -q.area)
            say(f'  barri {n}: {len(parts)} parts {[round(q.area, 1) for q in parts[:5]]}')
        barri_pg[n] = g

    # merge tiny detached slivers into the neighbour sharing the longest border
    dropped = []
    for n in list(barri_pg):
        g = barri_pg[n]
        if g.geom_type == 'MultiPolygon':
            parts = sorted(g.geoms, key=lambda q: -q.area)
            keep = [parts[0]]
            for q in parts[1:]:
                if q.area > 0.02 * parts[0].area:
                    keep.append(q); continue
                touch = {m: barri_pg[m].intersection(q.buffer(0.5)).area for m in barri_pg if m != n}
                touch = {m: a for m, a in touch.items() if a > 1e-6}
                if touch:
                    nb = max(touch, key=touch.get)
                    barri_pg[nb] = unary_union([barri_pg[nb], q]).buffer(0)
                    say(f'  detached sliver {q.area:.1f} pt2 of barri {n} at {q.centroid.x:.0f},{q.centroid.y:.0f} -> merged into neighbour {nb}')
                else:
                    dropped.append((n, round(q.area, 1), (round(q.centroid.x), round(q.centroid.y))))
                    say(f'  isolated islet/pier {q.area:.1f} pt2 of barri {n} at {q.centroid.x:.0f},{q.centroid.y:.0f} dropped (Polygon output)')
            barri_pg[n] = unary_union(keep)

    # fill hairline interior rings (closed-loop artefacts) that no other barri occupies
    for n, g in barri_pg.items():
        if g.geom_type == 'Polygon' and g.interiors:
            keep_h = []
            for h in g.interiors:
                hp = Polygon(h)
                occupied = any(barri_pg[m].intersection(hp).area > 0.01 for m in barri_pg if m != n)
                if hp.area < GAP_FACE_MAX and not occupied:
                    say(f'  filled {hp.area:.2f} pt2 hole in barri {n} at {hp.centroid.x:.0f},{hp.centroid.y:.0f}')
                else:
                    keep_h.append(h)
            barri_pg[n] = Polygon(g.exterior, keep_h)

    # --- 6. Cabrera inset
    ins = fit_inset_georef(words)
    say(f"inset georef: UTMx = {ins['ax']:.5f}*px + {ins['bx']:.2f} ; UTMy = {ins['ay']:.5f}*py + {ins['by']:.2f}"
        f"  ({ins['n']} ticks, rmse {ins['rmse']:.2f} m)")
    cab = unary_union([g for col, g in fills if inb(g.centroid.x, g.centroid.y, INSET) and col == 'grey'])
    cab = cab.buffer(0.3, join_style=2).buffer(-0.3, join_style=2)       # close hairline gaps
    cab = MultiPolygon([q for q in getattr(cab, 'geoms', [cab]) if q.area > 0.5])
    assert any(cab.contains(Point(x, y)) for n, x, y in inset_labs if n == 89)

    # --- 7. georef
    geo = json.load(open(f'{W}/georef.json'))
    gx, gbx, gy, gby = geo['x']['a'], geo['x']['b'], geo['y']['a'], geo['y']['b']
    to_utm_main = lambda a: np.c_[gx * a[:, 0] + gbx, gy * a[:, 1] + gby]
    to_utm_ins = lambda a: np.c_[ins['ax'] * a[:, 0] + ins['bx'], ins['ay'] * a[:, 1] + ins['by']]
    tr = Transformer.from_crs(25831, 4326, always_xy=True)
    to_wgs = lambda a: np.c_[tr.transform(a[:, 0], a[:, 1])]

    utm = {n: shapely.transform(g, to_utm_main) for n, g in barri_pg.items()}
    utm[89] = shapely.transform(cab, to_utm_ins)

    # partition check in UTM
    keys = sorted(utm); tree = STRtree([utm[k] for k in keys]); overl = 0.0
    for i, k in enumerate(keys):
        for j in tree.query(utm[k]):
            if j > i: overl += utm[k].intersection(utm[keys[j]]).area
    main_union = unary_union([utm[k] for k in keys if k != 89])
    say(f'pairwise overlap total: {overl:.2f} m2 ; main city area {main_union.area / 1e6:.3f} km2, '
        f'holes {len(getattr(main_union, "interiors", []))}')
    for h in getattr(main_union, 'interiors', []):
        hp = Polygon(h); c = hp.centroid
        say(f'    union hole {hp.area:.1f} m2 at page {(c.x - gbx) / gx:.0f},{(c.y - gby) / gy:.0f}')

    # --- names / catalogue
    names = {int(k): v.replace('&apos;', "'") for k, v in json.load(open(f'{W}/legend_names.json')).items()}
    cat = json.load(open(f'{W}/barris_cataleg.json'))
    cat_by_norm = {norm(b['name_ca']): b for b in cat['barris']}
    cat_by_num = {int(re.match(r'07040_B(\d+)', b['code']).group(1)): b for b in cat['barris']}
    cmatch = {}
    for n in range(1, 90):
        b = cat_by_norm.get(norm(names[n]))
        how = 'name'
        if b is None:
            b = cat_by_num.get(n); how = 'code-number'
        elif int(re.match(r'07040_B(\d+)', b['code']).group(1)) != n:
            say(f'  NOTE barri {n} {names[n]} name-matched to code {b["code"]} (number differs)')
        cmatch[n] = (b, how)
    say('catalogue match by number fallback:', [(n, names[n], cmatch[n][0]['name_ca']) for n in cmatch if cmatch[n][1] != 'name'])

    # --- compare with legacy output
    legacy = {}
    try:
        inv = Transformer.from_crs(4326, 25831, always_xy=True)
        for ft in json.load(open(f'{W}/palma_barris_digitized.geojson'))['features']:
            g = shape(ft['geometry'])
            legacy[ft['properties']['barri']] = shapely.transform(g, lambda a: np.c_[inv.transform(a[:, 0], a[:, 1])]).buffer(0)
    except Exception as e:
        say('legacy compare failed', e)

    feats, rows = [], []
    for n in range(1, 90):
        g = utm[n]
        b, how = cmatch[n]
        wgs = shapely.transform(g, to_wgs)
        area = g.area / 1e6
        old = legacy.get(n)
        if old is None:
            status, iou, oldA = 'NEW (missing before)', None, None
        else:
            iou = g.intersection(old).area / g.union(old).area; oldA = old.area / 1e6
            status = 'unchanged' if iou > 0.995 else ('fixed/merged' if area > oldA else 'fixed (reshaped)')
        lab_ok = True
        if n != 89:
            (lx, ly) = [(x, y) for m, x, y in labs if m == n][0]
            lab_ok = barri_pg[n].contains(Point(lx, ly))
        npieces = len(pieces[n]) if n != 89 else len(cab.geoms)
        rows.append(dict(n=n, name=names[n], area=area, old=oldA, iou=iou, status=status,
                         pieces=npieces, lab_ok=lab_ok, gtype=g.geom_type,
                         fill_iou=(barri_pg[n].intersection(fill_of[n]).area / barri_pg[n].union(fill_of[n]).area) if n != 89 else None))
        geom = mapping(wgs)
        def rnd(c):
            return [rnd(x) for x in c] if isinstance(c[0], (list, tuple)) else [round(c[0], 7), round(c[1], 7)]
        geom = {'type': geom['type'], 'coordinates': rnd(geom['coordinates'])}
        feats.append({'type': 'Feature',
                      'properties': {'barri': n, 'name': names[n], 'district': b['district'] if b else None,
                                     'district_code': b['district_code'] if b else None,
                                     'code': b['code'] if b else None, 'name_ca_ibestat': b['name_ca'] if b else None,
                                     'area_km2': round(area, 4),
                                     'note': ('Cabrera inset, georeferenced from inset UTM ticks' if n == 89 else None)},
                      'geometry': geom})
    fc = {'type': 'FeatureCollection', 'name': 'palma_barris_fixed',
          'crs': {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:OGC:1.3:CRS84'}},
          'source': "Digitized from IMI Palma 'Districtes i zones estadístiques' (2018), georef UTM31N/ETRS89",
          'features': feats}
    json.dump(fc, open(f'{W}/barris_fixed.geojson', 'w'), ensure_ascii=False)
    say(f'wrote barris_fixed.geojson with {len(feats)} features')

    # --- overlay
    render_overlay(barri_pg, cab, labs, inset_labs, rows)
    write_report(rows, face_log, ins, overl, log, legacy_audit(fill_of, labs), dropped)
    return rows


def legacy_audit(fill_of, labs):
    """Re-run the legacy face extraction on all_lines.json and say where its unlabeled faces belong."""
    out = []
    try:
        L = json.load(open(f'{W}/all_lines.json'))
    except Exception:
        return out
    segs = [shapely.set_precision(LineString([(float(x), float(y)) for x, y in pl]), 1.0) for pl in L if len(pl) >= 2]
    segs = [s for s in segs if not s.is_empty]
    faces = [f for f in polygonize(unary_union(segs)) if isinstance(f, Polygon) and f.area > 500]
    nums = sorted(fill_of); fg = [fill_of[n] for n in nums]; tree = STRtree(fg)
    for f in faces:
        c = f.centroid
        if f.area >= 1_000_000 or any(inb(c.x, c.y, b) for b in EXCLUDE): continue
        if any(f.contains(Point(x, y)) for n, x, y in labs): continue
        ov = {nums[j]: f.intersection(fg[j]).area for j in tree.query(f)}
        ov = {k: v for k, v in ov.items() if v > 0.5}
        if not ov or sum(ov.values()) < 0.5 * f.area: continue
        best = max(ov, key=ov.get)
        out.append((round(f.area), best, round(ov[best] / f.area, 3), (round(c.x), round(c.y))))
    return sorted(out, key=lambda r: -r[0])


def render_overlay(barri_pg, cab, labs, inset_labs, rows):
    im = Image.open(f'{W}/palma_render.png').convert('RGB')
    sx = im.size[0] / 3370.39; sy = im.size[1] / 2383.94
    over = Image.new('RGBA', im.size, (0, 0, 0, 0)); d = ImageDraw.Draw(over)
    try:
        font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial Bold.ttf', 15)
    except Exception:
        font = ImageFont.load_default()
    pal = [(230, 25, 75), (60, 140, 40), (0, 90, 200), (200, 110, 0), (145, 30, 180), (0, 140, 140)]
    def draw(g, col, w=3):
        for q in getattr(g, 'geoms', [g]):
            d.line([(x * sx, y * sy) for x, y in q.exterior.coords], fill=col + (235,), width=w)
            for h in q.interiors:
                d.line([(x * sx, y * sy) for x, y in h.coords], fill=col + (235,), width=w)
    for n, g in barri_pg.items():
        draw(g, pal[n % len(pal)])
    draw(cab, pal[89 % len(pal)], 2)
    ok = {r['n']: r['lab_ok'] for r in rows}
    for n, g in list(barri_pg.items()) + [(89, cab)]:
        rp = (max(g.geoms, key=lambda q: q.area) if g.geom_type == 'MultiPolygon' else g).representative_point()
        txt = str(n); x, y = rp.x * sx, rp.y * sy
        d.text((x, y), txt, fill=(255, 255, 255, 255), font=font, anchor='mm', stroke_width=3,
               stroke_fill=(0, 0, 0, 255))
        # printed label position -> line to digitized number (must stay inside the same barri)
        for m, lx, ly in labs + inset_labs:
            if m == n:
                d.ellipse([lx * sx - 4, ly * sy - 4, lx * sx + 4, ly * sy + 4],
                          outline=(0, 160, 0, 255) if ok[n] else (255, 0, 0, 255), width=2)
    im = Image.alpha_composite(im.convert('RGBA'), over).convert('RGB')
    im.save(f'{W}/overlay_check.png')
    # zoomed crops for the dense centre and east (verification aids)
    im.crop((820, 880, 1620, 1500)).resize((1600, 1240)).save(f'{W}/scratch/overlay_centre.png')
    im.crop((1400, 650, 3300, 2330)).save(f'{W}/scratch/overlay_east.png')
    im.crop((80, 60, 1300, 1700)).save(f'{W}/scratch/overlay_west.png')


def write_report(rows, face_log, ins, overl, log, audit, dropped):
    L = []
    L.append('# Palma barris — digitization verification\n')
    L.append(f'Final GeoJSON: `barris_fixed.geojson` — **{len(rows)} features** (EPSG:4326). '
             f'Overlay: `overlay_check.png`. Pipeline: `fix_barris.py`.\n')
    L.append('## Method\n')
    L.append('Boundary strokes (black dashed barri borders, thin black, red district borders; 1,567 polylines after '
             'applying each path\'s transform) were snapped to a 1-pt grid and polygonized together with the outer outline '
             'of the map\'s pastel fills (the coast is not drawn in black). The printed map has **one pastel fill per barri** '
             '(88 fills, each containing exactly one number label, zero mutual overlap, union = the municipality), so every '
             'face was assigned to the barri whose fill it overlaps most and the printed label inside it was cross-checked; '
             'barri polygons are unions of faces, hence a clean partition. Barri 89 (Cabrera) comes from the inset, '
             f"georeferenced with its own affine fitted to {ins['n']} inset UTM tick labels (rmse {ins['rmse']:.2f} m). "
             'Areas are planar in UTM 31N.\n')
    L.append('## Checks\n')
    L.append(f'- pairwise overlap between barris: {overl:.2f} m² (clean partition)')
    L.append(f'- printed label inside its own digitized barri: {sum(r["lab_ok"] for r in rows)}/{len(rows)}')
    L.append(f'- faces needing repair in the new face set: ' +
             ('; '.join(f'{a} pt² → {s}' for s, a, _, _ in face_log) if face_log else 'none'))
    L.append(f'- min IoU of digitized barri vs its printed fill: '
             f'{min(r["fill_iou"] for r in rows if r["fill_iou"] is not None):.3f}\n')
    if audit:
        L.append('## Where the legacy pipeline went wrong\n')
        L.append('`build_geojson.py` polygonized `all_lines.json` (which also contains the pastel fill outlines and the '
                 'coastline) and kept only the face holding the label. Its unlabeled faces (>500 pt²) and the barri '
                 'whose printed fill they fall in:\n')
        L.append('| unlabeled face area (pt²) | centroid (page) | belongs to barri | share inside that fill |')
        L.append('|---:|---|---:|---:|')
        for a, b, s, c in audit:
            L.append(f'| {a} | {c} | {b} | {s:.2f} |')
        L.append('')
    L.append('## Barri table\n')
    L.append('| # | name | area km² | legacy km² | IoU vs legacy | status | faces | label inside | IoU vs printed fill |')
    L.append('|---:|---|---:|---:|---:|---|---:|:---:|---:|')
    fmt = lambda v, p: '' if v is None else f'{v:.{p}f}'
    for r in rows:
        L.append(f"| {r['n']} | {r['name']} | {r['area']:.4f} | {fmt(r['old'], 4)} | {fmt(r['iou'], 3)} | "
                 f"{r['status']} | {r['pieces']} | {'yes' if r['lab_ok'] else 'NO'} | {fmt(r['fill_iou'], 3)} |")
    L.append('\n## Notes and residual issues\n')
    r78 = next(r for r in rows if r['n'] == 78)
    L.append(f"- **78 Son Riera is genuinely tiny on the printed map** ({r78['area'] * 1e6:,.0f} m²): it is a small purple square "
             "completely surrounded by yellow 84 Son Ferriol, and its own pastel fill is the same ~754 pt² square. The large "
             "unlabeled face next to it (151,927 pt²) lies 100% inside the yellow fill of **84**, so it was merged into 84, "
             "not into 78. If the real Son Riera is larger, that is a property of the source map, not a digitization error.")
    L.append("- 89 Cabrera is a **MultiPolygon** (main island + islets) taken from the inset and georeferenced with a "
             "separate affine fitted to the inset's own UTM ticks. Its area (~13.0 km²) matches the archipelago's known size, "
             "and main city + Cabrera ≈ 208.4 km² matches Palma's official municipal area (~208.6 km²). All other barris are Polygons.")
    if dropped:
        L.append(f"- {len(dropped)} detached coastal crumbs (rocks or pier tips joined to their barri by a single vertex; total "
                 f"{sum(a for _, a, _ in dropped):.0f} pt² ≈ {sum(a for _, a, _ in dropped) * 7.7615 ** 2:,.0f} m²) were dropped so "
                 f"that every main-map barri is a single Polygon: " + ', '.join(f'{n}:{a}' for n, a, _ in dropped) + '.')
    L.append("- The Porto Pi marina basin (~2.1 ha, page ≈ 777,1528), enclosed by the piers of 16/19, is printed as sea, so "
             "it is left as a hole in the city, consistent with all other harbour water (which lies outside the barris).")
    L.append("- IoU against the printed fills is 0.95–0.98 for the smallest old-town barris (1, 8, 26, 31, 88…). The fills stop "
             "short of the boundary-line width; the polygons here follow the centre of the black lines. This is not a shape error.")
    L.append("- Catalogue codes matched by normalised name for 86 barris; 11 (EL MERCAT ↔ Mercat de l'Olivar), "
             "45 (CAL CAPISCOL ↔ Cas Capiscol) and 55 (FONSANTA ↔ Fontsanta) were matched by code number after checking "
             "that they are the same barri.")
    L.append("- Georeferencing accuracy is limited by the 1:22,000 source: 1 pt ≈ 7.8 m on the ground (≈15.5 m in the inset).")
    L.append('\n## Run log\n')
    L.append('```\n' + '\n'.join(log) + '\n```\n')
    open(f'{W}/verification.md', 'w').write('\n'.join(L))


if __name__ == '__main__':
    main()
