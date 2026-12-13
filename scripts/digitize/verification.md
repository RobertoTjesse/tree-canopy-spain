# Palma barris — digitization verification

Final GeoJSON: `barris_fixed.geojson` — **89 features** (EPSG:4326). Overlay: `overlay_check.png`. Pipeline: `fix_barris.py`.

## Method

Boundary strokes (black dashed barri borders, thin black, red district borders; 1,567 polylines after applying each path's transform) were snapped to a 1-pt grid and polygonized together with the outer outline of the map's pastel fills (the coast is not drawn in black). The printed map has **one pastel fill per barri** (88 fills, each containing exactly one number label, zero mutual overlap, union = the municipality), so every face was assigned to the barri whose fill it overlaps most and the printed label inside it was cross-checked; barri polygons are unions of faces, hence a clean partition. Barri 89 (Cabrera) comes from the inset, georeferenced with its own affine fitted to 9 inset UTM tick labels (rmse 0.00 m). Areas are planar in UTM 31N.

## Checks

- pairwise overlap between barris: 0.00 m² (clean partition)
- printed label inside its own digitized barri: 89/89
- faces needing repair in the new face set: 1106 pt² → unlabelled->54
- min IoU of digitized barri vs its printed fill: 0.954

## Where the legacy pipeline went wrong

`build_geojson.py` polygonized `all_lines.json` (which also contains the pastel fill outlines and the coastline) and kept only the face holding the label. Its unlabeled faces (>500 pt²) and the barri whose printed fill they fall in:

| unlabeled face area (pt²) | centroid (page) | belongs to barri | share inside that fill |
|---:|---|---:|---:|
| 151927 | (1862, 1272) | 84 | 1.00 |
| 36310 | (2408, 2093) | 83 | 1.00 |
| 28804 | (3158, 1174) | 87 | 1.00 |
| 24722 | (2686, 782) | 87 | 1.00 |
| 11002 | (1752, 1579) | 77 | 0.99 |
| 4482 | (1663, 1732) | 79 | 0.99 |
| 3060 | (2101, 2065) | 81 | 1.00 |
| 2747 | (1674, 1671) | 80 | 1.00 |
| 1959 | (2923, 1666) | 86 | 0.99 |
| 1636 | (2209, 2024) | 82 | 1.00 |

## Barri table

| # | name | area km² | legacy km² | IoU vs legacy | status | faces | label inside | IoU vs printed fill |
|---:|---|---:|---:|---:|---|---:|:---:|---:|
| 1 | EL PUIG DE SANT PERE | 0.0490 | 0.0490 | 1.000 | unchanged | 1 | yes | 0.962 |
| 2 | JAUME III | 0.1162 | 0.1162 | 1.000 | unchanged | 1 | yes | 0.979 |
| 3 | LA LLOTJA - BORN | 0.1121 | 0.1121 | 1.000 | unchanged | 1 | yes | 0.985 |
| 4 | SANT JAUME | 0.1362 | 0.1362 | 1.000 | unchanged | 1 | yes | 0.983 |
| 5 | SANT NICOLAU | 0.0836 | 0.0836 | 1.000 | unchanged | 1 | yes | 0.981 |
| 6 | CORT | 0.0697 | 0.0697 | 1.000 | unchanged | 1 | yes | 0.975 |
| 7 | LA SEU | 0.0897 | 0.0897 | 1.000 | unchanged | 1 | yes | 0.982 |
| 8 | MONTI-SION | 0.0754 | 0.0754 | 1.000 | unchanged | 1 | yes | 0.966 |
| 9 | LA CALATRAVA | 0.0961 | 0.0961 | 1.000 | unchanged | 1 | yes | 0.973 |
| 10 | EL SINDICAT | 0.1993 | 0.1993 | 1.000 | unchanged | 1 | yes | 0.981 |
| 11 | EL MERCAT | 0.1336 | 0.1334 | 0.998 | unchanged | 2 | yes | 0.978 |
| 12 | LA MISSIÓ | 0.0790 | 0.0790 | 1.000 | unchanged | 1 | yes | 0.977 |
| 13 | PLAÇA DELS PATINS | 0.1740 | 0.1740 | 1.000 | unchanged | 1 | yes | 0.983 |
| 14 | SANT AGUSTÍ | 1.1407 | 1.1409 | 1.000 | unchanged | 2 | yes | 0.991 |
| 15 | CALA MAJOR | 1.2170 | 1.2162 | 0.999 | unchanged | 10 | yes | 0.986 |
| 16 | PORTOPÍ | 0.4173 | 0.4174 | 1.000 | unchanged | 5 | yes | 0.973 |
| 17 | LA BONANOVA | 0.9095 | 0.9095 | 1.000 | unchanged | 1 | yes | 0.992 |
| 18 | GÈNOVA | 4.3688 | 4.3688 | 1.000 | unchanged | 2 | yes | 0.995 |
| 19 | EL TERRENO | 0.4297 | 0.4298 | 0.999 | unchanged | 3 | yes | 0.970 |
| 20 | BELLVER | 1.1038 | 1.1038 | 1.000 | unchanged | 1 | yes | 0.995 |
| 21 | SON ARMADANS | 0.5072 | 0.5057 | 0.997 | unchanged | 6 | yes | 0.986 |
| 22 | LA TEULERA | 0.8995 | 0.8995 | 1.000 | unchanged | 1 | yes | 0.991 |
| 23 | SON ESPANYOLET | 0.4265 | 0.4265 | 1.000 | unchanged | 1 | yes | 0.988 |
| 24 | SON DURETA | 0.7398 | 0.7396 | 1.000 | unchanged | 1 | yes | 0.987 |
| 25 | SANTA CATALINA | 0.3525 | 0.3525 | 1.000 | unchanged | 1 | yes | 0.987 |
| 26 | EL JONQUET | 0.0583 | 0.0583 | 1.000 | unchanged | 1 | yes | 0.971 |
| 27 | SON PERETÓ | 0.1220 | 0.1220 | 1.000 | unchanged | 1 | yes | 0.989 |
| 28 | SON FLOR | 0.4919 | 0.4919 | 1.000 | unchanged | 1 | yes | 0.988 |
| 29 | SON SERRA - LA VILETA | 0.6414 | 0.6415 | 1.000 | unchanged | 1 | yes | 0.990 |
| 30 | SON ROCA | 0.5438 | 0.5438 | 1.000 | unchanged | 1 | yes | 0.990 |
| 31 | SON XIMELIS | 0.0480 | 0.0480 | 0.999 | unchanged | 1 | yes | 0.954 |
| 32 | SON ANGLADA | 7.3948 | 7.3948 | 1.000 | unchanged | 2 | yes | 0.997 |
| 33 | SON RAPINYA | 1.0025 | 1.0019 | 0.999 | unchanged | 1 | yes | 0.991 |
| 34 | LOS ALMENDROS - SON PACS | 0.1531 | 0.1531 | 1.000 | unchanged | 1 | yes | 0.987 |
| 35 | SON XIGALA | 0.5308 | 0.5308 | 1.000 | unchanged | 1 | yes | 0.993 |
| 36 | SON VIDA | 9.3328 | 9.3329 | 1.000 | unchanged | 2 | yes | 0.997 |
| 37 | SON COTONER | 0.6614 | 0.6614 | 1.000 | unchanged | 1 | yes | 0.993 |
| 38 | SON DAMETO | 0.5025 | 0.5021 | 0.999 | unchanged | 1 | yes | 0.991 |
| 39 | EL CAMP D'EN SERRALTA | 0.3120 | 0.3120 | 1.000 | unchanged | 1 | yes | 0.987 |
| 40 | EL FORTÍ | 0.3017 | 0.3018 | 1.000 | unchanged | 1 | yes | 0.986 |
| 41 | EL SECAR DE LA REAL | 3.3591 | 3.3591 | 1.000 | unchanged | 1 | yes | 0.996 |
| 42 | ESTABLIMENTS | 18.3431 | 18.3393 | 1.000 | unchanged | 88 | yes | 0.998 |
| 43 | SON ESPANYOL | 4.3334 | 4.3329 | 1.000 | unchanged | 5 | yes | 0.996 |
| 44 | SON SARDINA | 7.6081 | 7.6081 | 1.000 | unchanged | 2 | yes | 0.997 |
| 45 | CAL CAPISCOL | 0.6054 | 0.6054 | 1.000 | unchanged | 1 | yes | 0.992 |
| 46 | EL CAMP REDÓ | 0.9258 | 0.9259 | 1.000 | unchanged | 1 | yes | 0.992 |
| 47 | BONS AIRES | 0.7058 | 0.7058 | 1.000 | unchanged | 1 | yes | 0.989 |
| 48 | PLAÇA DE TOROS | 0.4927 | 0.4927 | 1.000 | unchanged | 1 | yes | 0.990 |
| 49 | SON OLIVA | 0.2813 | 0.2813 | 1.000 | unchanged | 1 | yes | 0.983 |
| 50 | AMANECER | 0.2021 | 0.2021 | 1.000 | unchanged | 1 | yes | 0.982 |
| 51 | L'OLIVERA | 0.3805 | 0.3805 | 1.000 | unchanged | 1 | yes | 0.988 |
| 52 | LA INDIOTERIA (URBÀ) | 3.8094 | 3.8094 | 1.000 | unchanged | 1 | yes | 0.997 |
| 53 | LA INDIOTERIA (RURAL) | 7.0614 | 7.0612 | 1.000 | unchanged | 5 | yes | 0.996 |
| 54 | ARXIDUC | 0.2745 | 0.2747 | 0.999 | unchanged | 2 | yes | 0.985 |
| 55 | MARQUÈS DE LA FONSANTA | 0.2074 | 0.2074 | 1.000 | unchanged | 1 | yes | 0.982 |
| 56 | SON RUTLAN | 0.1528 | 0.1528 | 1.000 | unchanged | 1 | yes | 0.982 |
| 57 | VERGE DE LLUC | 0.1053 | 0.1053 | 1.000 | unchanged | 2 | yes | 0.982 |
| 58 | SON CLADERA | 1.4603 | 1.4603 | 1.000 | unchanged | 1 | yes | 0.992 |
| 59 | EL VIVER | 0.5817 | 0.5817 | 1.000 | unchanged | 1 | yes | 0.992 |
| 60 | EL RAFAL NOU | 0.2877 | 0.2877 | 1.000 | unchanged | 1 | yes | 0.986 |
| 61 | EL RAFAL VELL | 0.5320 | 0.5320 | 1.000 | unchanged | 1 | yes | 0.989 |
| 62 | SON FORTESA (NORD) | 0.0749 | 0.0749 | 1.000 | unchanged | 1 | yes | 0.976 |
| 63 | ELS HOSTALETS | 0.1064 | 0.1064 | 1.000 | unchanged | 1 | yes | 0.986 |
| 64 | SON FORTESA (SUD) | 0.1694 | 0.1694 | 1.000 | unchanged | 1 | yes | 0.990 |
| 65 | SON GOTLEU | 0.3161 | 0.3161 | 1.000 | unchanged | 1 | yes | 0.990 |
| 66 | CAN CAPES | 0.0536 | 0.0536 | 1.000 | unchanged | 1 | yes | 0.980 |
| 67 | SON CANALS | 0.1823 | 0.1822 | 0.999 | unchanged | 1 | yes | 0.988 |
| 68 | LA SOLEDAT (NORD) | 0.3099 | 0.3099 | 1.000 | unchanged | 1 | yes | 0.990 |
| 69 | ESTADI BALEAR | 1.7220 | 1.7220 | 1.000 | unchanged | 1 | yes | 0.995 |
| 70 | PERE GARAU | 0.6772 | 0.6772 | 1.000 | unchanged | 1 | yes | 0.992 |
| 71 | FONERS | 0.5542 | 0.5541 | 1.000 | unchanged | 2 | yes | 0.989 |
| 72 | NOU LLEVANT | 0.8193 | 0.8193 | 1.000 | unchanged | 1 | yes | 0.991 |
| 73 | LA SOLEDAT (SUD) | 0.1073 | 0.1073 | 1.000 | unchanged | 1 | yes | 0.975 |
| 74 | SON MALFERIT | 0.8260 | 0.8260 | 1.000 | unchanged | 1 | yes | 0.993 |
| 75 | CAN PERE ANTONI | 0.0702 | 0.0703 | 0.998 | unchanged | 1 | yes | 0.978 |
| 76 | EL MOLINAR | 1.4975 | 1.4978 | 0.999 | unchanged | 6 | yes | 0.991 |
| 77 | EL COLL D'EN RABASSA | 2.9085 | 2.2455 | 0.772 | fixed/merged | 9 | yes | 0.993 |
| 78 | SON RIERA | 0.0454 | 0.0454 | 1.000 | unchanged | 1 | yes | 0.981 |
| 79 | CAN PASTILLA | 1.8650 | 1.5950 | 0.855 | fixed/merged | 4 | yes | 0.991 |
| 80 | AEROPORT | 8.9905 | 8.8250 | 0.982 | fixed/merged | 1 | yes | 0.997 |
| 81 | LES MERAVELLES | 1.8956 | 1.7113 | 0.903 | fixed/merged | 1 | yes | 0.995 |
| 82 | L'ARENAL | 2.8173 | 2.7169 | 0.964 | fixed/merged | 10 | yes | 0.996 |
| 83 | EL PIL·LARÍ | 8.2146 | 6.0270 | 0.734 | fixed/merged | 2 | yes | 0.998 |
| 84 | SON FERRIOL | 13.8757 | 4.7181 | 0.340 | fixed/merged | 1 | yes | 0.998 |
| 85 | L'ARANJASSA | 6.6502 | 6.6502 | 1.000 | unchanged | 1 | yes | 0.997 |
| 86 | SANT JORDI | 14.6383 | 14.5203 | 0.992 | fixed/merged | 1 | yes | 0.998 |
| 87 | LA CASA BLANCA | 37.6677 | 34.4424 | 0.914 | fixed/merged | 7 | yes | 0.999 |
| 88 | ZONA PORTUÀRIA | 0.6076 | 0.6077 | 0.999 | unchanged | 5 | yes | 0.962 |
| 89 | SUBARXIPÈLAG DE CABRERA | 13.0327 |  |  | NEW (missing before) | 27 | yes |  |

## Notes and residual issues

- **78 Son Riera is genuinely tiny on the printed map** (45,421 m²): it is a small purple square completely surrounded by yellow 84 Son Ferriol, and its own pastel fill is the same ~754 pt² square. The large unlabeled face next to it (151,927 pt²) lies 100% inside the yellow fill of **84**, so it was merged into 84, not into 78. If the real Son Riera is larger, that is a property of the source map, not a digitization error.
- 89 Cabrera is a **MultiPolygon** (main island + islets) taken from the inset and georeferenced with a separate affine fitted to the inset's own UTM ticks. Its area (~13.0 km²) matches the archipelago's known size, and main city + Cabrera ≈ 208.4 km² matches Palma's official municipal area (~208.6 km²). All other barris are Polygons.
- 20 detached coastal crumbs (rocks or pier tips joined to their barri by a single vertex; total 60 pt² ≈ 3,584 m²) were dropped so that every main-map barri is a single Polygon: 14:1.5, 15:1.0, 15:0.5, 16:3.5, 16:1.8, 16:0.1, 19:17.0, 21:5.3, 21:2.5, 21:0.1, 71:4.0, 76:3.0, 76:0.5, 76:0.5, 77:4.0, 77:0.5, 88:5.5, 88:4.0, 88:2.7, 88:1.5.
- The Porto Pi marina basin (~2.1 ha, page ≈ 777,1528), enclosed by the piers of 16/19, is printed as sea, so it is left as a hole in the city, consistent with all other harbour water (which lies outside the barris).
- IoU against the printed fills is 0.95–0.98 for the smallest old-town barris (1, 8, 26, 31, 88…). The fills stop short of the boundary-line width; the polygons here follow the centre of the black lines. This is not a shape error.
- Catalogue codes matched by normalised name for 86 barris; 11 (EL MERCAT ↔ Mercat de l'Olivar), 45 (CAL CAPISCOL ↔ Cas Capiscol) and 55 (FONSANTA ↔ Fontsanta) were matched by code number after checking that they are the same barri.
- Georeferencing accuracy is limited by the 1:22,000 source: 1 pt ≈ 7.8 m on the ground (≈15.5 m in the inset).

## Run log

```
boundary polylines: 1579  pastel fills: 143  map labels: 88  inset labels: [(89, 3103.3215015, 2158.9406280000003)]
fills matched to labels: 88  missing: []
faces total 681, inside city 227, hairline gap faces 27
  repaired face ('unlabelled->54', 1106, [], {54: 1100, 55: 4, 11: 2})
  + 138 snapping crumbs (<50 pt2) merged into their fill barri: {11: 1, 14: 1, 15: 7, 16: 4, 18: 1, 19: 2, 21: 5, 32: 1, 36: 1, 42: 77, 43: 4, 53: 1, 57: 1, 71: 1, 76: 4, 77: 6, 79: 2, 82: 8, 83: 1, 87: 6, 88: 4}
  gap face 3.50 pt2 at 593,1595 -> barri 15
  gap face 0.50 pt2 at 659,1640 -> barri 15
  gap face 3.50 pt2 at 775,1538 left unassigned (no shared edge)
  gap face 2.50 pt2 at 771,1538 left unassigned (no shared edge)
  gap face 0.54 pt2 at 773,1527 left unassigned (no shared edge)
  gap face 3.91 pt2 at 771,1532 left unassigned (no shared edge)
  gap face 3.36 pt2 at 1255,1466 -> barri 76
  gap face 0.50 pt2 at 1462,1593 -> barri 77
  gap face 0.50 pt2 at 1527,1664 -> barri 77
  gap face 1.50 pt2 at 1560,1673 left unassigned (no shared edge)
  gap face 0.50 pt2 at 1671,1770 -> barri 79
  gap face 3.50 pt2 at 2335,2253 -> barri 82
  gap face 3.00 pt2 at 934,1371 left unassigned (no shared edge)
  gap face 0.50 pt2 at 1313,534 -> barri 53
  gap face 0.50 pt2 at 1284,485 -> barri 53
  gap face 0.50 pt2 at 1496,172 -> barri 53
  gap face 0.50 pt2 at 1018,231 -> barri 44
  gap face 1.00 pt2 at 790,219 -> barri 42
  gap face 0.92 pt2 at 727,177 -> barri 42
  gap face 1.00 pt2 at 313,303 -> barri 42
  gap face 1.00 pt2 at 309,316 -> barri 42
  gap face 0.50 pt2 at 163,494 -> barri 42
  gap face 0.50 pt2 at 166,510 -> barri 42
  gap face 0.50 pt2 at 170,540 -> barri 42
  gap face 0.50 pt2 at 172,544 -> barri 42
  gap face 0.50 pt2 at 316,621 -> barri 42
  gap face 1.50 pt2 at 376,655 -> barri 42
  barri 14: 2 parts [18936.5, 1.5]
  barri 15: 3 parts [20201.0, 1.0, 0.5]
  barri 16: 4 parts [6927.6, 3.5, 1.8, 0.1]
  barri 19: 2 parts [7132.8, 17.0]
  barri 21: 4 parts [8420.2, 5.3, 2.5, 0.1]
  barri 71: 2 parts [9200.5, 4.0]
  barri 76: 4 parts [24859.0, 3.0, 0.5, 0.5]
  barri 77: 3 parts [48280.5, 4.0, 0.5]
  barri 88: 5 parts [10086.7, 5.5, 4.0, 2.7, 1.5]
  isolated islet/pier 1.5 pt2 of barri 14 at 485,1638 dropped (Polygon output)
  isolated islet/pier 1.0 pt2 of barri 15 at 614,1610 dropped (Polygon output)
  isolated islet/pier 0.5 pt2 of barri 15 at 617,1616 dropped (Polygon output)
  isolated islet/pier 3.5 pt2 of barri 16 at 792,1555 dropped (Polygon output)
  isolated islet/pier 1.8 pt2 of barri 16 at 773,1525 dropped (Polygon output)
  isolated islet/pier 0.1 pt2 of barri 16 at 774,1524 dropped (Polygon output)
  isolated islet/pier 17.0 pt2 of barri 19 at 835,1457 dropped (Polygon output)
  isolated islet/pier 5.3 pt2 of barri 21 at 862,1378 dropped (Polygon output)
  isolated islet/pier 2.5 pt2 of barri 21 at 863,1368 dropped (Polygon output)
  isolated islet/pier 0.1 pt2 of barri 21 at 865,1375 dropped (Polygon output)
  isolated islet/pier 4.0 pt2 of barri 71 at 1147,1441 dropped (Polygon output)
  isolated islet/pier 3.0 pt2 of barri 76 at 1254,1478 dropped (Polygon output)
  isolated islet/pier 0.5 pt2 of barri 76 at 1231,1486 dropped (Polygon output)
  isolated islet/pier 0.5 pt2 of barri 76 at 1379,1532 dropped (Polygon output)
  isolated islet/pier 4.0 pt2 of barri 77 at 1511,1658 dropped (Polygon output)
  isolated islet/pier 0.5 pt2 of barri 77 at 1552,1665 dropped (Polygon output)
  isolated islet/pier 5.5 pt2 of barri 88 at 913,1381 dropped (Polygon output)
  isolated islet/pier 4.0 pt2 of barri 88 at 862,1399 dropped (Polygon output)
  isolated islet/pier 2.7 pt2 of barri 88 at 916,1370 dropped (Polygon output)
  isolated islet/pier 1.5 pt2 of barri 88 at 877,1377 dropped (Polygon output)
  filled 1.00 pt2 hole in barri 15 at 650,1632
  filled 0.50 pt2 hole in barri 79 at 1773,1872
inset georef: UTMx = 15.52298*px + 446900.37 ; UTMy = -15.52298*py + 4366244.07  (9 ticks, rmse 0.00 m)
pairwise overlap total: 0.00 m2 ; main city area 195.396 km2, holes 1
    union hole 20783.0 m2 at page 777,1528
catalogue match by number fallback: [(11, 'EL MERCAT', "Mercat de l'Olivar"), (45, 'CAL CAPISCOL', 'Cas Capiscol'), (55, 'MARQUÈS DE LA FONSANTA', 'Marquès de la Fontsanta')]
wrote barris_fixed.geojson with 89 features
```
