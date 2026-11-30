"""根据 easyeda.py 的中间几何生成预览 SVG（EasyEDA 坐标本身就是 Y 向下，直接绘制）。"""

import math
from html import escape

from . import easyeda, svgpath

LAYER_COLORS = {
    "F.SilkS": "var(--pv-silk,#e0c040)", "B.SilkS": "#a080d0", "F.Fab": "var(--pv-fab,#9aa4b2)",
    "B.Fab": "#7080a0", "Edge.Cuts": "#d0d040", "Cmts.User": "#6a8fb0", "Dwgs.User": "#8a8a8a",
}


def _n(v):
    return ("%.3f" % v).rstrip("0").rstrip(".")


def _svg(items, bbox, pad=4.0, stroke_scale=1.0):
    if not bbox:
        bbox = [(0, 0), (10, 10)]
    x0 = min(p[0] for p in bbox) - pad
    y0 = min(p[1] for p in bbox) - pad
    x1 = max(p[0] for p in bbox) + pad
    y1 = max(p[1] for p in bbox) + pad
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="%s %s %s %s" '
            'preserveAspectRatio="xMidYMid meet" style="width:100%%;height:100%%">%s</svg>'
            % (_n(x0), _n(y0), _n(x1 - x0), _n(y1 - y0), "".join(items)))


def _arc_path(p0, pm, p1):
    c = svgpath.circle_from_3(p0, pm, p1)
    if c is None:
        return "M%s %s L%s %s" % (_n(p0[0]), _n(p0[1]), _n(p1[0]), _n(p1[1]))
    pts = svgpath.arc_points(p0, pm, p1, 16)
    return "M" + " L".join("%s %s" % (_n(x), _n(y)) for x, y in pts)


def symbol_svg(units):
    items, bbox = [], []
    xoff = 0.0
    for unit, hx, hy in units:
        ux = []
        g = []
        for s in unit["gfx"]:
            k = s["kind"]
            if k == "rect":
                g.append('<rect x="%s" y="%s" width="%s" height="%s" class="sb"/>' %
                         (_n(s["x"]), _n(s["y"]), _n(s["w"]), _n(s["h"])))
                ux += [(s["x"], s["y"]), (s["x"] + s["w"], s["y"] + s["h"])]
            elif k == "circle":
                g.append('<circle cx="%s" cy="%s" r="%s" class="%s"/>' %
                         (_n(s["cx"]), _n(s["cy"]), _n(s["r"]), "sf" if s["fill"] else "sl"))
                ux += [(s["cx"] - s["r"], s["cy"] - s["r"]), (s["cx"] + s["r"], s["cy"] + s["r"])]
            elif k == "poly":
                g.append('<polyline points="%s" class="%s"/>' %
                         (" ".join("%s,%s" % (_n(x), _n(y)) for x, y in s["pts"]), "sf" if s["fill"] else "sl"))
                ux += s["pts"]
            elif k == "arc":
                g.append('<path d="%s" class="sl"/>' % _arc_path(s["p0"], s["pm"], s["p1"]))
                ux += [s["p0"], s["p1"]]
            elif k == "text":
                g.append('<text x="%s" y="%s" class="st">%s</text>' % (_n(s["x"]), _n(s["y"]), escape(s["text"])))
        for p in unit["pins"]:
            d = p["dir"] or (-math.cos(math.radians(p["rot"])), -math.sin(math.radians(p["rot"])))
            ex, ey = p["x"] + d[0] * p["length"], p["y"] + d[1] * p["length"]
            g.append('<line x1="%s" y1="%s" x2="%s" y2="%s" class="sp"/>' %
                     (_n(p["x"]), _n(p["y"]), _n(ex), _n(ey)))
            ux += [(p["x"], p["y"]), (ex, ey)]
            horiz = abs(d[0]) >= abs(d[1])
            if p["number_visible"] and p["number"]:
                mx, my = (p["x"] + ex) / 2, (p["y"] + ey) / 2
                if horiz:
                    g.append('<text x="%s" y="%s" class="sn" text-anchor="middle">%s</text>' %
                             (_n(mx), _n(my - 1.2), escape(p["number"])))
                else:
                    g.append('<text x="%s" y="%s" class="sn" text-anchor="middle" transform="rotate(-90 %s %s)">%s</text>'
                             % (_n(mx - 1.2), _n(my), _n(mx - 1.2), _n(my), escape(p["number"])))
            if p["name_visible"] and p["name"] and p["name"] != p["number"]:
                tx, ty = ex + d[0] * 2, ey + d[1] * 2
                if horiz:
                    anchor = "start" if d[0] > 0 else "end"
                    g.append('<text x="%s" y="%s" class="sm" text-anchor="%s" dominant-baseline="middle">%s</text>' %
                             (_n(tx), _n(ty), anchor, escape(p["name"])))
                else:
                    anchor = "end" if d[1] > 0 else "start"
                    g.append('<text x="%s" y="%s" class="sm" text-anchor="%s" dominant-baseline="middle" '
                             'transform="rotate(-90 %s %s)">%s</text>' %
                             (_n(tx), _n(ty), anchor, _n(tx), _n(ty), escape(p["name"])))
        if not ux:
            continue
        minx = min(p[0] for p in ux)
        shift = xoff - minx
        items.append('<g transform="translate(%s 0)">%s</g>' % (_n(shift), "".join(g)))
        bbox += [(x + shift, y) for x, y in ux]
        xoff = max(x + shift for x, _ in ux) + 20
    style = ("<style>.sb{fill:var(--pv-body,#fff9c4);stroke:var(--pv-line,#a00000);stroke-width:1}"
             ".sl{fill:none;stroke:var(--pv-line,#a00000);stroke-width:1}"
             ".sf{fill:var(--pv-line,#a00000);stroke:var(--pv-line,#a00000);stroke-width:1}"
             ".sp{stroke:var(--pv-pin,#a00000);stroke-width:1}"
             ".sn{font:3px sans-serif;fill:var(--pv-pin,#a00000)}"
             ".sm{font:4px sans-serif;fill:var(--pv-text,#008484)}"
             ".st{font:4px sans-serif;fill:var(--pv-text,#008484)}</style>")
    return _svg([style] + items, bbox, pad=6)


def footprint_svg(fp):
    items, bbox = [], []
    for ln in fp["lines"]:
        col = LAYER_COLORS.get(easyeda.GRAPHIC_LAYERS[ln["layer"]], "#888")
        items.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="%s" stroke-linecap="round"/>' %
                     (_n(ln["p0"][0]), _n(ln["p0"][1]), _n(ln["p1"][0]), _n(ln["p1"][1]), col,
                      _n(max(ln["width"], 0.3))))
        bbox += [ln["p0"], ln["p1"]]
    for a in fp["arcs"]:
        col = LAYER_COLORS.get(easyeda.GRAPHIC_LAYERS[a["layer"]], "#888")
        items.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s"/>' %
                     (_arc_path(a["p0"], a["pm"], a["p1"]), col, _n(max(a["width"], 0.3))))
        bbox += [a["p0"], a["p1"]]
    for c in fp["circles"]:
        col = LAYER_COLORS.get(easyeda.GRAPHIC_LAYERS[c["layer"]], "#888")
        items.append('<circle cx="%s" cy="%s" r="%s" fill="none" stroke="%s" stroke-width="%s"/>' %
                     (_n(c["c"][0]), _n(c["c"][1]), _n(c["r"]), col, _n(max(c["width"], 0.3))))
    for p in fp["polys"]:
        col = LAYER_COLORS.get(easyeda.GRAPHIC_LAYERS[p["layer"]], "#888")
        fill = "none" if p["layer"] == 99 else col
        items.append('<polygon points="%s" fill="%s" fill-opacity="0.6" stroke="%s" stroke-width="0.3"/>' %
                     (" ".join("%s,%s" % (_n(x), _n(y)) for x, y in p["pts"]), fill, col))
    for pad in fp["pads"]:
        hole = pad["hole_r"] > 0
        col = "var(--pv-tht,#c8a040)" if hole else ("var(--pv-cu,#c83434)" if pad["layer"] != 2 else "#4040c8")
        if pad["shape"].upper() == "POLYGON" and len(pad["points"]) >= 3:
            items.append('<polygon points="%s" fill="%s"/>' %
                         (" ".join("%s,%s" % (_n(x), _n(y)) for x, y in pad["points"]), col))
            bbox += pad["points"]
        else:
            w, h = pad["w"], pad["h"]
            rx = min(w, h) / 2 if pad["shape"].upper() in ("OVAL", "ELLIPSE", "ROUND") else 0
            ang = 0.0
            pts = pad["points"]
            if pad["shape"].upper() == "RECT" and len(pts) >= 4:
                ang = math.degrees(math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0]))
            elif pad["shape"].upper() == "OVAL" and len(pts) >= 2:
                a = math.degrees(math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0]))
                ang = a if w >= h else a - 90
            else:
                ang = -pad["rot"]
            items.append('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="%s" transform="rotate(%s %s %s)"/>' %
                         (_n(pad["x"] - w / 2), _n(pad["y"] - h / 2), _n(w), _n(h), _n(rx), col,
                          _n(ang), _n(pad["x"]), _n(pad["y"])))
            r = math.hypot(w, h) / 2
            bbox += [(pad["x"] - r, pad["y"] - r), (pad["x"] + r, pad["y"] + r)]
        if hole:
            if pad["hole_len"] > 0:
                hl = pad["hole_len"]
                hw = pad["hole_r"] * 2
                ww, hh = (hl, hw) if pad["w"] >= pad["h"] else (hw, hl)
                items.append('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="var(--pv-hole,#222)"/>' %
                             (_n(pad["x"] - ww / 2), _n(pad["y"] - hh / 2), _n(ww), _n(hh), _n(min(ww, hh) / 2)))
            else:
                items.append('<circle cx="%s" cy="%s" r="%s" fill="var(--pv-hole,#222)"/>' %
                             (_n(pad["x"]), _n(pad["y"]), _n(pad["hole_r"])))
        if pad["number"]:
            fs = max(0.8, min(pad["w"], pad["h"]) * 0.6)
            items.append('<text x="%s" y="%s" font-size="%s" text-anchor="middle" dominant-baseline="central" '
                         'fill="#fff" font-family="sans-serif">%s</text>' %
                         (_n(pad["x"]), _n(pad["y"]), _n(fs), escape(pad["number"])))
    for hole in fp["holes"]:
        items.append('<circle cx="%s" cy="%s" r="%s" fill="var(--pv-hole,#222)" stroke="#888" stroke-width="0.3"/>' %
                     (_n(hole["x"]), _n(hole["y"]), _n(hole["r"])))
        bbox += [(hole["x"] - hole["r"], hole["y"] - hole["r"]), (hole["x"] + hole["r"], hole["y"] + hole["r"])]
    return _svg(items, bbox, pad=3)
