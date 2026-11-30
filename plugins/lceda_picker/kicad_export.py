"""把 easyeda.py 的中间几何写成 KiCad 符号 / 封装 S 表达式。

输出使用 KiCad 7 的文件版本（符号库 20220914、封装 20221018），KiCad 7/8/9/10 都能读取。
"""

import math
import re
import uuid as _uuid

from . import easyeda, step3d, svgpath

PX_MM = easyeda.PX_MM
SOURCE_NOTE = "嘉立创EDA/EasyEDA官方库 https://lceda.cn/ https://easyeda.com"
GENERATOR = "kicad_lceda_picker"


# ------------------------------------------------------------------ helpers

def fmt(v):
    s = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def q(s):
    s = "" if s is None else str(s)
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'


def sanitize_name(name, default="part"):
    """与 KiCad 远程库 SanitizeRemoteFileComponent 相同的规则：只保留字母数字 _ - ."""
    name = (name or "").strip()
    out = "".join(c if (c.isascii() and c.isalnum()) or c in "_-." else "_" for c in name)
    out = re.sub(r"_+", "_", out).strip("_")
    return out or default


def _snap(v, grid=1.27):
    return round(v / grid) * grid


# ------------------------------------------------------------------ symbol

PIN_TYPES = {
    "0": "passive", "1": "input", "2": "output", "3": "bidirectional", "4": "power_in",
    "I": "input", "O": "output", "B": "bidirectional", "T": "tri_state", "P": "passive",
    "U": "unspecified", "W": "power_in", "w": "power_out", "C": "open_collector",
    "E": "open_emitter", "N": "no_connect",
}


def _choose_origin(pins, hx, hy):
    """调整原点，让引脚连接点落在 100mil（或 50mil）栅格上。"""
    if not pins:
        return hx, hy
    for grid in (10.0, 5.0):
        p0 = pins[0]
        ox = p0["x"] - round((p0["x"] - hx) / grid) * grid
        oy = p0["y"] - round((p0["y"] - hy) / grid) * grid
        if all(abs(((p["x"] - ox) / grid) - round((p["x"] - ox) / grid)) < 0.02 and
               abs(((p["y"] - oy) / grid) - round((p["y"] - oy) / grid)) < 0.02 for p in pins):
            return ox, oy
    return hx, hy


def _stroke(w_px):
    w = max(0.0, min(w_px, 4.0)) * PX_MM
    return "(stroke (width %s) (type default))" % fmt(w if w > 0 else 0.254)


def _unit_body(unit, ox, oy):
    """返回 (sexpr 行列表, 包围盒点列表)。"""
    lines, bbox = [], []

    def X(x):
        return (x - ox) * PX_MM

    def Y(y):
        return -(y - oy) * PX_MM

    for g in unit["gfx"]:
        k = g["kind"]
        if k == "rect":
            x1, y1, x2, y2 = X(g["x"]), Y(g["y"]), X(g["x"] + g["w"]), Y(g["y"] + g["h"])
            fill = "outline" if g["fill"] else "background"
            lines.append("(rectangle (start %s %s) (end %s %s) %s (fill (type %s)))" %
                         (fmt(x1), fmt(y1), fmt(x2), fmt(y2), _stroke(g["width"]), fill))
            bbox += [(x1, y1), (x2, y2)]
        elif k == "circle":
            cx, cy, r = X(g["cx"]), Y(g["cy"]), g["r"] * PX_MM
            lines.append("(circle (center %s %s) (radius %s) %s (fill (type %s)))" %
                         (fmt(cx), fmt(cy), fmt(r), _stroke(g["width"]), "outline" if g["fill"] else "none"))
            bbox += [(cx - r, cy - r), (cx + r, cy + r)]
        elif k == "poly":
            pts = [(X(x), Y(y)) for x, y in g["pts"]]
            if len(pts) < 2:
                continue
            lines.append("(polyline (pts %s) %s (fill (type %s)))" %
                         (" ".join("(xy %s %s)" % (fmt(x), fmt(y)) for x, y in pts),
                          _stroke(g["width"]), "outline" if g["fill"] else "none"))
            bbox += pts
        elif k == "arc":
            p0, pm, p1 = [(X(p[0]), Y(p[1])) for p in (g["p0"], g["pm"], g["p1"])]
            lines.append("(arc (start %s %s) (mid %s %s) (end %s %s) %s (fill (type none)))" %
                         (fmt(p0[0]), fmt(p0[1]), fmt(pm[0]), fmt(pm[1]), fmt(p1[0]), fmt(p1[1]),
                          _stroke(g["width"])))
            bbox += [p0, pm, p1]
        elif k == "text":
            x, y = X(g["x"]), Y(g["y"])
            lines.append("(text %s (at %s %s 0) (effects (font (size 1.27 1.27)) (justify left bottom)))" %
                         (q(g["text"]), fmt(x), fmt(y)))
            bbox.append((x, y))

    for p in unit["pins"]:
        x, y = X(p["x"]), Y(p["y"])
        length = p["length"] * PX_MM
        if p["dir"]:
            dx, dy = p["dir"][0], -p["dir"][1]
            ang = (round(math.degrees(math.atan2(dy, dx)) / 90.0) * 90) % 360
        else:
            ang = (180 + int(p["rot"])) % 360
        etype = PIN_TYPES.get(p["etype"], "passive")
        style = "inverted_clock" if p["inverted"] and p["clock"] else \
            "inverted" if p["inverted"] else "clock" if p["clock"] else "line"
        name = p["name"].strip() or "~"
        number = p["number"] or "~"
        lines.append("(pin %s %s (at %s %s %d) (length %s)%s (name %s (effects (font (size 1.016 1.016)))) "
                     "(number %s (effects (font (size 1.016 1.016)))))" %
                     (etype, style, fmt(x), fmt(y), ang, fmt(length), " hide" if p["hidden"] else "",
                      q(name), q(number)))
        rad = math.radians(ang)
        bbox += [(x, y), (x + length * math.cos(rad), y + length * math.sin(rad))]
    return lines, bbox


def build_symbol(info, units, name, footprint_ref, lib_nickname=None):
    """生成 (symbol "...") 块。

    units: easyeda.symbol_units() 的结果。lib_nickname 不为空时生成带库前缀的名字
    （用于原理图 lib_symbols 段）。
    """
    unit_blocks, bbox, all_pins = [], [], []
    for idx, (unit, hx, hy) in enumerate(units, start=1):
        ox, oy = _choose_origin(unit["pins"], hx, hy)
        body, bb = _unit_body(unit, ox, oy)
        bbox += bb
        all_pins += unit["pins"]
        unit_blocks.append((idx, body))
    if not bbox:
        bbox = [(-2.54, -2.54), (2.54, 2.54)]
    xmin = min(p[0] for p in bbox)
    ymin = min(p[1] for p in bbox)
    ymax = max(p[1] for p in bbox)

    hide_names = all((not p["name_visible"]) or p["name"].strip() in ("", p["number"]) for p in all_pins) \
        if all_pins else True
    hide_numbers = all(not p["number_visible"] for p in all_pins) if all_pins else False

    value = info["value"] or info["title"]
    full = "%s:%s" % (lib_nickname, name) if lib_nickname else name
    props = [
        ("Reference", info["prefix"], (_snap(xmin), _snap(ymax + 1.27)), False),
        ("Value", value, (_snap(xmin), _snap(ymin - 1.27)), False),
        ("Footprint", footprint_ref, (0, 0), True),
        ("Datasheet", info["datasheet"], (0, 0), True),
        ("ki_description", info["description"] or "%s %s %s" % (info["manufacturer"], info["mpn"], info["package"]),
         (0, 0), True),
        ("ki_keywords", " ".join(x for x in (info["code"], info["mpn"], info["package"]) if x), (0, 0), True),
        ("LCSC", info["code"], (0, 0), True),
        ("Manufacturer", info["manufacturer"], (0, 0), True),
        ("MPN", info["mpn"], (0, 0), True),
        ("Package", info["package"], (0, 0), True),
        ("JLCPCB Part Class", info["jlc_class"], (0, 0), True),
        ("Source", SOURCE_NOTE, (0, 0), True),
    ]
    out = ["  (symbol %s%s%s (in_bom yes) (on_board yes)" %
           (q(full), " (pin_numbers hide)" if hide_numbers else "",
            " (pin_names (offset 0.254) hide)" if hide_names else " (pin_names (offset 0.254))")]
    for pid, (key, val, (x, y), hidden) in enumerate(props):
        if key not in ("Reference", "Value", "Footprint", "Datasheet") and not val:
            continue
        just = " (justify left)" if not hidden else ""
        out.append("    (property %s %s (at %s %s 0) (effects (font (size 1.27 1.27))%s%s))" %
                   (q(key), q(val), fmt(x), fmt(y), just, " hide" if hidden else ""))
    for idx, body in unit_blocks:
        out.append("    (symbol %s" % q("%s_%d_1" % (name, idx)))
        out += ["      " + ln for ln in body]
        out.append("    )")
    out.append("  )")
    return "\n".join(out)


def symbol_library_text(symbol_blocks):
    return "(kicad_symbol_lib (version 20220914) (generator %s)\n%s\n)\n" % (GENERATOR, "\n".join(symbol_blocks))


# ------------------------------------------------------------------ footprint

def _pad_angle_from_points(pad):
    pts = pad["points"]
    if pad["shape"] == "RECT" and len(pts) >= 4:
        (x0, y0), (x1, y1) = pts[0], pts[1]
        return -math.degrees(math.atan2(y1 - y0, x1 - x0))
    if pad["shape"] == "OVAL" and len(pts) >= 2:
        (x0, y0), (x1, y1) = pts[0], pts[1]
        if math.hypot(x1 - x0, y1 - y0) > 1e-6:
            a = -math.degrees(math.atan2(y1 - y0, x1 - x0))
            return a if pad["w"] >= pad["h"] else a - 90
    return pad["rot"]


def _norm_angle(a):
    a = a % 360.0
    if a > 180.0:
        a -= 360.0
    a = round(a, 3)
    return 0.0 if abs(a) < 1e-6 or abs(abs(a) - 360) < 1e-6 else a


def build_footprint(info, fp, name, model_path=None, step_data=None):
    """返回 (footprint 文本, notes)。"""
    notes = []
    ox, oy = fp["origin"]

    def X(x):
        return (x - ox) * PX_MM

    def Y(y):
        return (y - oy) * PX_MM

    body, pads_out, extent, pad_centers = [], [], [], []
    has_tht = False

    for pad in fp["pads"]:
        x, y = X(pad["x"]), Y(pad["y"])
        w, h = max(pad["w"] * PX_MM, 0.01), max(pad["h"] * PX_MM, 0.01)
        shape = pad["shape"].upper()
        hole = pad["hole_r"] > 0
        number = pad["number"]
        if hole:
            has_tht = True
            kind = "thru_hole" if pad["plated"] else "np_thru_hole"
            layers = '"*.Cu" "*.Mask"'
        elif pad["layer"] == 2:
            kind, layers = "smd", '"B.Cu" "B.Paste" "B.Mask"'
        else:
            kind, layers = "smd", '"F.Cu" "F.Paste" "F.Mask"'
        drill = ""
        if hole:
            d = pad["hole_r"] * 2 * PX_MM
            if pad["hole_len"] > 0 and abs(pad["hole_len"] * PX_MM - d) > 1e-4:
                ln = pad["hole_len"] * PX_MM
                drill = " (drill oval %s %s)" % ((fmt(ln), fmt(d)) if w >= h else (fmt(d), fmt(ln)))
            else:
                drill = " (drill %s)" % fmt(d)
        if shape == "POLYGON" and len(pad["points"]) >= 3:
            pts = " ".join("(xy %s %s)" % (fmt(X(px) - x), fmt(Y(py) - y)) for px, py in pad["points"])
            pads_out.append(
                "  (pad %s %s custom (at %s %s) (size 0.1 0.1)%s (layers %s)\n"
                "    (options (clearance outline) (anchor circle))\n"
                "    (primitives (gr_poly (pts %s) (width 0) (fill yes))))" %
                (q(number), kind, fmt(x), fmt(y), drill, layers, pts))
            extent += [(X(px), Y(py)) for px, py in pad["points"]]
        else:
            if shape in ("ELLIPSE", "ROUND"):
                kshape = "circle" if abs(w - h) < 1e-4 else "oval"
            elif shape == "OVAL":
                kshape = "oval"
            else:
                kshape = "rect"
            ang = _norm_angle(_pad_angle_from_points(pad))
            if kind == "np_thru_hole":
                kshape = "circle" if abs(w - h) < 1e-4 else "oval"
            pads_out.append("  (pad %s %s %s (at %s %s%s) (size %s %s)%s (layers %s))" %
                            (q(number), kind, kshape, fmt(x), fmt(y),
                             (" " + fmt(ang)) if ang else "", fmt(w), fmt(h), drill, layers))
            r = math.hypot(w, h) / 2
            extent += [(x - r, y - r), (x + r, y + r)]
        if number:
            pad_centers.append((x, y))

    for hole in fp["holes"]:
        d = hole["r"] * 2 * PX_MM
        x, y = X(hole["x"]), Y(hole["y"])
        pads_out.append('  (pad "" np_thru_hole circle (at %s %s) (size %s %s) (drill %s) (layers "*.Cu" "*.Mask"))'
                        % (fmt(x), fmt(y), fmt(d), fmt(d), fmt(d)))
        extent += [(x - d / 2, y - d / 2), (x + d / 2, y + d / 2)]
        has_tht = True

    def lw(px, layer):
        w = px * PX_MM
        return max(w, 0.05 if layer not in ("F.SilkS", "B.SilkS") else 0.1)

    for ln in fp["lines"]:
        layer = easyeda.GRAPHIC_LAYERS[ln["layer"]]
        a, b = (X(ln["p0"][0]), Y(ln["p0"][1])), (X(ln["p1"][0]), Y(ln["p1"][1]))
        if math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-6:
            continue
        body.append("  (fp_line (start %s %s) (end %s %s) (stroke (width %s) (type solid)) (layer %s))" %
                    (fmt(a[0]), fmt(a[1]), fmt(b[0]), fmt(b[1]), fmt(lw(ln["width"], layer)), q(layer)))
        if layer in ("F.SilkS", "F.Fab"):
            extent += [a, b]
    for c in fp["circles"]:
        layer = easyeda.GRAPHIC_LAYERS[c["layer"]]
        cx, cy, r = X(c["c"][0]), Y(c["c"][1]), c["r"] * PX_MM
        if r <= 0:
            continue
        body.append("  (fp_circle (center %s %s) (end %s %s) (stroke (width %s) (type solid)) (fill none) (layer %s))" %
                    (fmt(cx), fmt(cy), fmt(cx + r), fmt(cy), fmt(lw(c["width"], layer)), q(layer)))
        if layer in ("F.SilkS", "F.Fab"):
            extent += [(cx - r, cy - r), (cx + r, cy + r)]
    for a in fp["arcs"]:
        layer = easyeda.GRAPHIC_LAYERS[a["layer"]]
        p0, pm, p1 = [(X(p[0]), Y(p[1])) for p in (a["p0"], a["pm"], a["p1"])]
        body.append("  (fp_arc (start %s %s) (mid %s %s) (end %s %s) (stroke (width %s) (type solid)) (layer %s))" %
                    (fmt(p0[0]), fmt(p0[1]), fmt(pm[0]), fmt(pm[1]), fmt(p1[0]), fmt(p1[1]),
                     fmt(lw(a["width"], layer)), q(layer)))
        if layer in ("F.SilkS", "F.Fab"):
            extent += svgpath.arc_points(p0, pm, p1, 6)
    for p in fp["polys"]:
        layer = easyeda.GRAPHIC_LAYERS[p["layer"]]
        pts = [(X(x), Y(y)) for x, y in p["pts"]]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) < 3:
            continue
        # 99 = 器件外形层：在 KiCad 中画轮廓而不是实心填充
        solid = p["layer"] != 99
        body.append("  (fp_poly (pts %s) (stroke (width %s) (type solid)) (fill %s) (layer %s))" %
                    (" ".join("(xy %s %s)" % (fmt(x), fmt(y)) for x, y in pts),
                     "0" if solid else "0.1", "solid" if solid else "none", q(layer)))
    for t in fp["texts"]:
        layer = easyeda.GRAPHIC_LAYERS[t["layer"]]
        size = max(0.5, min(t["size"] * PX_MM, 3.0))
        body.append("  (fp_text user %s (at %s %s%s) (layer %s) (effects (font (size %s %s) (thickness %s)) "
                    "(justify left bottom)))" %
                    (q(t["text"]), fmt(X(t["x"])), fmt(Y(t["y"])),
                     (" " + fmt(_norm_angle(-t["rot"]))) if _norm_angle(-t["rot"]) else "", q(layer),
                     fmt(size), fmt(size), fmt(max(0.1, size * 0.15))))

    if not extent:
        extent = [(-1, -1), (1, 1)]
    xmin = min(p[0] for p in extent)
    xmax = max(p[0] for p in extent)
    ymin = min(p[1] for p in extent)
    ymax = max(p[1] for p in extent)
    cy0 = math.floor((ymin - 0.25) * 20) / 20
    cy1 = math.ceil((ymax + 0.25) * 20) / 20
    cx0 = math.floor((xmin - 0.25) * 20) / 20
    cx1 = math.ceil((xmax + 0.25) * 20) / 20

    descr = "%s %s (%s) - %s" % (info["manufacturer"], info["mpn"], info["code"], SOURCE_NOTE)
    out = [
        "(footprint %s (version 20221018) (generator %s)" % (q(name), GENERATOR),
        '  (layer "F.Cu")',
        "  (descr %s)" % q(descr.strip()),
        "  (tags %s)" % q(" ".join(x for x in (info["code"], info["package"], fp.get("uuid", "")) if x)),
        "  (attr %s)" % ("through_hole" if has_tht else "smd"),
        '  (fp_text reference "REF**" (at 0 %s) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))'
        % fmt(cy0 - 0.8),
        '  (fp_text value %s (at 0 %s) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))'
        % (q(name), fmt(cy1 + 0.8)),
        '  (fp_text user "${REFERENCE}" (at 0 0) (layer "F.Fab") (effects (font (size 0.5 0.5) (thickness 0.08))))',
    ]
    out += body
    out.append('  (fp_rect (start %s %s) (end %s %s) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))'
               % (fmt(cx0), fmt(cy0), fmt(cx1), fmt(cy1)))
    out += pads_out
    if model_path and fp.get("model"):
        offset, rot, mnotes = step3d.kicad_model_transform(fp["model"], fp["origin"], pad_centers, step_data)
        notes += mnotes
        out.append("  (model %s\n    (offset (xyz %s %s %s))\n    (scale (xyz 1 1 1))\n    (rotate (xyz %s %s %s))\n  )"
                   % (q(model_path), fmt(offset[0]), fmt(offset[1]), fmt(offset[2]),
                      fmt(rot[0]), fmt(rot[1]), fmt(rot[2])))
    out.append(")")
    return "\n".join(out) + "\n", notes


def new_uuid():
    return str(_uuid.uuid4())
