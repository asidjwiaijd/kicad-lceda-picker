"""解析 EasyEDA 标准版 dataStr 中的图元（参考 npnp/src/easyeda/importer.rs）。

所有坐标保持 EasyEDA 画布单位（1 单位 = 10 mil = 0.254 mm，Y 轴向下），
单位换算与坐标翻转在 kicad_export 中完成。
"""

import json
import math

from . import svgpath

PX_MM = 0.254


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _fill(v):
    v = (v or "").strip().lower()
    return bool(v) and v not in ("none", "transparent")


def _points(s):
    nums = [_f(x) for x in (s or "").replace(",", " ").split()]
    return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]


# ============================================================== metadata

def component_info(result, code):
    ds = result.get("dataStr") or {}
    head = ds.get("head") or {}
    cpara = head.get("c_para") or {}
    pkg = result.get("packageDetail") or {}
    pds = pkg.get("dataStr") or {}
    phead = pds.get("head") or {}
    lcsc = result.get("lcsc") or result.get("szlcsc") or {}
    title = (result.get("title") or cpara.get("name") or code).strip()
    prefix = (cpara.get("pre") or head.get("pre") or "U").replace("?", "").strip() or "U"
    datasheet = (cpara.get("link") or (pds.get("head") or {}).get("c_para", {}).get("link") or "")
    if not datasheet.startswith("http"):
        datasheet = ""
    if lcsc.get("url"):
        datasheet = lcsc["url"]
    if not datasheet and lcsc.get("id"):
        datasheet = "https://item.szlcsc.com/%s.html" % lcsc["id"]
    desc = (result.get("description") or result.get("description_cn") or "").strip()
    return {
        "code": code,
        "title": title,
        "prefix": prefix,
        "value": (cpara.get("Value") or "").strip(),
        "manufacturer": cpara.get("Manufacturer") or cpara.get("BOM_Manufacturer") or "",
        "mpn": cpara.get("Manufacturer Part") or title,
        "jlc_class": cpara.get("JLCPCB Part Class") or "",
        "package": cpara.get("package") or pkg.get("title") or "",
        "package_title": pkg.get("title") or cpara.get("package") or "",
        "package_uuid": phead.get("uuid") or pkg.get("uuid") or "",
        "datasheet": datasheet,
        "description": desc,
    }


# ============================================================== symbol

def _pin(shape):
    segs = shape.split("^^")
    f = segs[0].split("~")
    if len(f) < 7:
        return None
    x, y = _f(f[4]), _f(f[5])
    pin = {
        "x": x, "y": y, "rot": _f(f[6]),
        "etype": f[2].strip(),
        "number": f[3].strip(),
        "name": "",
        "name_visible": True,
        "number_visible": True,
        "inverted": False,
        "clock": False,
        "hidden": f[1].strip().lower() == "none",
    }
    # 引脚线：通过路径另一端求方向与长度，比解释 rotation 更可靠
    length, direction = 10.0, None
    if len(segs) > 2:
        path = segs[2].split("~")[0]
        subs = svgpath.parse(path)
        if subs:
            pts = svgpath.flatten(subs[0])
            far = max(pts, key=lambda p: math.hypot(p[0] - x, p[1] - y))
            d = math.hypot(far[0] - x, far[1] - y)
            if d > 1e-6:
                length = d
                direction = ((far[0] - x) / d, (far[1] - y) / d)
    pin["length"] = length
    pin["dir"] = direction  # 从连接点指向器件本体（EasyEDA 坐标，Y 向下）
    if len(segs) > 3:
        nf = segs[3].split("~")
        if len(nf) > 4:
            pin["name"] = nf[4]
            pin["name_visible"] = nf[0].strip() != "0"
    if len(segs) > 4:
        nf = segs[4].split("~")
        if len(nf) > 4:
            if nf[4].strip():
                pin["number"] = nf[4].strip()
            pin["number_visible"] = nf[0].strip() != "0"
    if len(segs) > 5:
        pin["inverted"] = segs[5].split("~")[0].strip() == "1"
    if len(segs) > 6:
        pin["clock"] = segs[6].split("~")[0].strip() == "1"
    return pin


def _path_shapes(path, fill, width=1.0):
    """SVG 路径 -> 折线/圆弧图元列表。"""
    out = []
    for sub in svgpath.parse(path):
        if fill and sub["closed"]:
            out.append({"kind": "poly", "pts": svgpath.flatten(sub), "fill": True, "width": width})
            continue
        run = [sub["start"]]
        for seg in sub["segs"]:
            if seg[0] == "line":
                if run and (abs(run[-1][0] - seg[1][0]) > 1e-9 or abs(run[-1][1] - seg[1][1]) > 1e-9):
                    if len(run) > 1:
                        out.append({"kind": "poly", "pts": run, "fill": False, "width": width})
                    run = [seg[1]]
                run.append(seg[2])
            else:
                if len(run) > 1:
                    out.append({"kind": "poly", "pts": run, "fill": False, "width": width})
                out.append({"kind": "arc", "p0": seg[1], "pm": seg[2], "p1": seg[3], "width": width})
                run = [seg[3]]
        if len(run) > 1:
            out.append({"kind": "poly", "pts": run, "fill": False, "width": width})
    return out


def parse_symbol(shapes):
    pins, gfx = [], []
    for shape in shapes or []:
        if not shape:
            continue
        f = shape.split("~")
        t = f[0]
        try:
            if t == "P":
                p = _pin(shape)
                if p:
                    pins.append(p)
            elif t == "R" and len(f) > 6:
                gfx.append({"kind": "rect", "x": _f(f[1]), "y": _f(f[2]), "w": _f(f[5]), "h": _f(f[6]),
                            "fill": _fill(f[10]) if len(f) > 10 else False, "width": _f(f[8], 1)})
            elif t == "C" and len(f) > 3:
                gfx.append({"kind": "circle", "cx": _f(f[1]), "cy": _f(f[2]), "r": _f(f[3]),
                            "fill": _fill(f[7]) if len(f) > 7 else False, "width": _f(f[5], 1)})
            elif t == "E" and len(f) > 4:
                cx, cy, rx, ry = _f(f[1]), _f(f[2]), _f(f[3]), _f(f[4])
                fill = _fill(f[8]) if len(f) > 8 else False
                if abs(rx - ry) < 1e-6:
                    gfx.append({"kind": "circle", "cx": cx, "cy": cy, "r": rx, "fill": fill, "width": 1})
                else:
                    pts = [(cx + rx * math.cos(2 * math.pi * i / 32), cy + ry * math.sin(2 * math.pi * i / 32))
                           for i in range(33)]
                    gfx.append({"kind": "poly", "pts": pts, "fill": fill, "width": 1})
            elif t in ("PL", "PG") and len(f) > 1:
                pts = _points(f[1])
                fill = _fill(f[5]) if len(f) > 5 else False
                if t == "PG" and pts and pts[0] != pts[-1]:
                    pts.append(pts[0])
                if len(pts) > 1:
                    gfx.append({"kind": "poly", "pts": pts, "fill": fill, "width": _f(f[3], 1)})
            elif t == "PT" and len(f) > 1:
                gfx.extend(_path_shapes(f[1], _fill(f[5]) if len(f) > 5 else False))
            elif t == "A" and len(f) > 1:
                gfx.extend(_path_shapes(f[1], False))
            elif t == "T" and len(f) > 12:
                text = f[12]
                if text.strip() and (len(f) <= 13 or f[13].strip().lower() != "none"):
                    gfx.append({"kind": "text", "x": _f(f[2]), "y": _f(f[3]), "rot": _f(f[4]), "text": text})
        except (IndexError, ValueError):
            continue
    return {"pins": pins, "gfx": gfx}


def symbol_units(result):
    """返回 [(unit_dict, origin_x, origin_y), ...]；多 part 器件每个 part 一项。"""
    units = []
    for sub in result.get("subparts") or []:
        ds = sub.get("dataStr") or {}
        shapes = ds.get("shape") or []
        if not shapes:
            continue
        head = ds.get("head") or {}
        units.append((parse_symbol(shapes), _f(head.get("x")), _f(head.get("y"))))
    if not units:
        ds = result.get("dataStr") or {}
        head = ds.get("head") or {}
        units.append((parse_symbol(ds.get("shape") or []), _f(head.get("x")), _f(head.get("y"))))
    return units


# ============================================================== footprint

GRAPHIC_LAYERS = {
    3: "F.SilkS", 4: "B.SilkS", 10: "Edge.Cuts", 12: "Cmts.User", 13: "F.Fab", 14: "B.Fab",
    15: "Dwgs.User", 99: "F.Fab", 101: "F.Fab",
}


def _model_info(shape):
    try:
        node = json.loads(shape.split("~", 1)[1])
    except (ValueError, IndexError):
        return None
    attrs = node.get("attrs") or {}
    if attrs.get("c_etype") != "outline3D" or not attrs.get("uuid"):
        return None

    def nums(key):
        return [_f(v) for v in str(attrs.get(key) or "").split(",") if v.strip()]

    origin = nums("c_origin")
    rot = (nums("c_rotation") + [0, 0, 0])[:3]
    return {
        "uuid": attrs["uuid"],
        "title": attrs.get("title") or "model",
        "origin": (origin[0], origin[1]) if len(origin) >= 2 else None,
        "z": (nums("z") or [0.0])[0],
        "rotation": rot,
    }


def parse_footprint(result):
    pkg = result.get("packageDetail") or {}
    pds = pkg.get("dataStr") or {}
    head = pds.get("head") or {}
    fp = {
        "title": pkg.get("title") or (head.get("c_para") or {}).get("package") or "footprint",
        "uuid": head.get("uuid") or pkg.get("uuid") or "",
        "origin": (_f(head.get("x")), _f(head.get("y"))),
        "pads": [], "lines": [], "arcs": [], "circles": [], "polys": [], "holes": [], "texts": [],
        "model": None,
    }
    for shape in pds.get("shape") or []:
        f = shape.split("~")
        t = f[0]
        try:
            if t == "PAD" and len(f) > 8:
                fp["pads"].append({
                    "shape": f[1], "x": _f(f[2]), "y": _f(f[3]), "w": _f(f[4]), "h": _f(f[5]),
                    "layer": int(_f(f[6], 1)), "number": f[8].strip(),
                    "hole_r": _f(f[9]) if len(f) > 9 else 0.0,
                    "points": _points(f[10]) if len(f) > 10 else [],
                    "rot": _f(f[11]) if len(f) > 11 else 0.0,
                    "hole_len": _f(f[13]) if len(f) > 13 else 0.0,
                    "plated": (f[15].strip().upper() != "N") if len(f) > 15 and f[15].strip() else True,
                })
            elif t == "TRACK" and len(f) > 4:
                layer = int(_f(f[2]))
                if layer in GRAPHIC_LAYERS:
                    pts = _points(f[4])
                    for a, b in zip(pts, pts[1:]):
                        fp["lines"].append({"p0": a, "p1": b, "width": _f(f[1], 1), "layer": layer})
            elif t == "CIRCLE" and len(f) > 5:
                layer = int(_f(f[5]))
                if layer in GRAPHIC_LAYERS:
                    fp["circles"].append({"c": (_f(f[1]), _f(f[2])), "r": _f(f[3]),
                                          "width": _f(f[4], 1), "layer": layer})
            elif t == "ARC" and len(f) > 4:
                layer = int(_f(f[2]))
                if layer in GRAPHIC_LAYERS:
                    for s in _path_shapes(f[4], False, _f(f[1], 1)):
                        if s["kind"] == "arc":
                            fp["arcs"].append({"p0": s["p0"], "pm": s["pm"], "p1": s["p1"],
                                               "width": s["width"], "layer": layer})
                        else:
                            for a, b in zip(s["pts"], s["pts"][1:]):
                                fp["lines"].append({"p0": a, "p1": b, "width": s["width"], "layer": layer})
            elif t == "RECT" and len(f) > 5:
                layer = int(_f(f[7], 3)) if len(f) > 7 else 3
                if layer in GRAPHIC_LAYERS:
                    x, y, w, h = _f(f[1]), _f(f[2]), _f(f[3]), _f(f[4])
                    c = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
                    for a, b in zip(c, c[1:]):
                        fp["lines"].append({"p0": a, "p1": b, "width": _f(f[5], 1), "layer": layer})
            elif t == "SOLIDREGION" and len(f) > 4:
                layer = int(_f(f[1]))
                kind = f[4].strip().lower()
                if layer in GRAPHIC_LAYERS and kind == "solid":
                    for sub in svgpath.parse(f[3]):
                        pts = svgpath.flatten(sub)
                        if len(pts) >= 3:
                            fp["polys"].append({"pts": pts, "layer": layer})
            elif t == "HOLE" and len(f) > 3:
                fp["holes"].append({"x": _f(f[1]), "y": _f(f[2]), "r": _f(f[3])})
            elif t == "VIA" and len(f) > 5:
                fp["pads"].append({"shape": "ELLIPSE", "x": _f(f[1]), "y": _f(f[2]), "w": _f(f[3]),
                                   "h": _f(f[3]), "layer": 11, "number": "", "hole_r": _f(f[5]),
                                   "points": [], "rot": 0.0, "hole_len": 0.0, "plated": True})
            elif t == "TEXT" and len(f) > 10:
                layer = int(_f(f[7]))
                if f[1] == "L" and layer in GRAPHIC_LAYERS and f[10].strip() and \
                        (len(f) <= 12 or f[12].strip().lower() != "none"):
                    fp["texts"].append({"x": _f(f[2]), "y": _f(f[3]), "rot": _f(f[5]), "layer": layer,
                                        "size": _f(f[9], 8), "width": _f(f[4], 0.6), "text": f[10]})
            elif t == "SVGNODE":
                info = _model_info(shape)
                if info and fp["model"] is None:
                    fp["model"] = info
        except (IndexError, ValueError):
            continue
    return fp
