import re, json
svg = open('/tmp/palma.svg', encoding='utf-8', errors='replace').read()
tag_re = re.compile(r'<path\b[^>]*>')
attr_re = re.compile(r'([\w-]+)="([^"]*)"')

def attrs(tag):
    return dict(attr_re.findall(tag))

def matrix(tag_attrs):
    m = re.search(r'matrix\(([^)]*)\)', tag_attrs.get('transform', '') or '')
    if not m:
        return (1, 0, 0, 1, 0, 0)
    v = [float(x) for x in re.split(r'[ ,]+', m.group(1).strip())]
    return tuple(v)

def ap(mat, x, y):
    a, b, c, d, e, f = mat
    return (a*x + c*y + e, b*x + d*y + f)

def polylines(d):
    out = []
    for seg in re.split(r'(?=[MZ])', d):
        seg = seg.strip()
        if not seg or seg[0] not in 'ML':
            continue
        nums = [float(x) for x in re.findall(r'-?\d+\.?\d*(?:[eE]-?\d+)?', seg)]
        pts = [(nums[k], nums[k+1]) for k in range(0, len(nums)-1, 2)]
        if len(pts) >= 2:
            out.append(pts)
    return out

black = []
n_paths = 0
for tag in tag_re.findall(svg):
    a = attrs(tag)
    if a.get('stroke') == 'rgb(0%, 0%, 0%)' and a.get('fill') == 'none':
        n_paths += 1
        mat = matrix(a)
        for pts in polylines(a.get('d', '')):
            black.append([ap(mat, x, y) for x, y in pts])

xs = [p[0] for pl in black for p in pl]
ys = [p[1] for pl in black for p in pl]
print("black paths:", n_paths, "polylines:", len(black))
print("bbox x", round(min(xs),1), round(max(xs),1), "| y", round(min(ys),1), round(max(ys),1))
json.dump(black, open('/tmp/black_lines.json', 'w'))

# quick plot for visual check
try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    fig, ax = plt.subplots(figsize=(20, 14))
    ax.add_collection(LineCollection(black, colors='black', linewidths=0.3))
    ax.set_xlim(0, 3370.39); ax.set_ylim(2383.94, 0); ax.set_aspect('equal')
    ax.axis('off')
    fig.savefig('/tmp/black_check.png', dpi=80, bbox_inches='tight')
    print("plot saved /tmp/black_check.png")
except Exception as e:
    print("plot failed:", e)
