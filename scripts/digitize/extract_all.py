import re, json
svg = open('/tmp/palma.svg', encoding='utf-8', errors='replace').read()
tag_re = re.compile(r'<path\b[^>]*>')
attr_re = re.compile(r'([\w-]+)="([^"]*)"')
PASTEL = {
    'rgb(79.998779%, 85.099792%, 79.199219%)',
    'rgb(67.498779%, 90.99884%, 90.99884%)',
    'rgb(90.59906%, 84.698486%, 92.199707%)',
    'rgb(94.099426%, 94.099426%, 75.299072%)',
}

def attrs(t): return dict(attr_re.findall(t))
def mat(t):
    m = re.search(r'matrix\(([^)]*)\)', t.get('transform', '') or '')
    if not m: return (1, 0, 0, 1, 0, 0)
    return tuple(float(x) for x in re.split(r'[ ,]+', m.group(1).strip()))
def ap(M, x, y):
    a, b, c, d, e, f = M; return (a*x + c*y + e, b*x + d*y + f)
def ply(d):
    out = []
    for seg in re.split(r'(?=[MZ])', d):
        seg = seg.strip()
        if not seg or seg[0] not in 'ML': continue
        n = [float(x) for x in re.findall(r'-?\d+\.?\d*(?:[eE]-?\d+)?', seg)]
        pts = [(n[k], n[k+1]) for k in range(0, len(n)-1, 2)]
        if len(pts) >= 2: out.append(pts)
    return out

lines = []
for tag in tag_re.findall(svg):
    a = attrs(tag); s = a.get('stroke'); f = a.get('fill'); M = mat(a)
    keep = (s == 'rgb(0%, 0%, 0%)' and f == 'none') or (f in PASTEL) or (s == 'rgb(0%, 0%, 100%)')
    if not keep: continue
    for pts in ply(a.get('d', '')):
        lines.append([ap(M, x, y) for x, y in pts])
print("total lines:", len(lines))
json.dump(lines, open('/tmp/all_lines.json', 'w'))
