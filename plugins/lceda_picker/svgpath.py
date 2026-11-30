"""SVG path 解析：把 EasyEDA 的路径转成直线段和圆弧段。

返回的子路径结构::

    {"start": (x, y), "closed": bool, "segs": [seg, ...]}
    seg = ("line", p0, p1) | ("arc", p0, pmid, p1)

椭圆弧（rx != ry）与贝塞尔曲线会被细分为直线段。
"""

import math
import re

_TOKEN = re.compile(r"[MmLlHhVvAaZzCcQqSsTt]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "A": 7, "Z": 0, "C": 6, "Q": 4, "S": 4, "T": 2}


def tokenize(d):
    return _TOKEN.findall(d or "")


def arc_center(p0, p1, rx, ry, phi_deg, large, sweep):
    """SVG 端点参数 -> 中心参数。返回 (cx, cy, rx, ry, phi, theta1, dtheta)，角度为弧度。"""
    x1, y1 = p0
    x2, y2 = p1
    if abs(x1 - x2) < 1e-12 and abs(y1 - y2) < 1e-12:
        return None
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-12 or ry < 1e-12:
        return None
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p = cp * dx + sp * dy
    y1p = -sp * dx + cp * dy
    lam = (x1p / rx) ** 2 + (y1p / ry) ** 2
    if lam > 1:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    num = (rx * ry) ** 2 - (rx * y1p) ** 2 - (ry * x1p) ** 2
    den = (rx * y1p) ** 2 + (ry * x1p) ** 2
    co = math.sqrt(max(0.0, num / den)) if den > 0 else 0.0
    if bool(large) == bool(sweep):
        co = -co
    cxp = co * rx * y1p / ry
    cyp = -co * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2.0
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2.0

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = math.atan2(uy, ux)
    dtheta = ang(ux, uy, vx, vy)
    if not sweep and dtheta > 0:
        dtheta -= 2 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2 * math.pi
    return cx, cy, rx, ry, phi, theta1, dtheta


def ellipse_point(c, t):
    cx, cy, rx, ry, phi = c[0], c[1], c[2], c[3], c[4]
    cp, sp = math.cos(phi), math.sin(phi)
    x = rx * math.cos(t)
    y = ry * math.sin(t)
    return (cx + cp * x - sp * y, cy + sp * x + cp * y)


def _arc_segments(p0, p1, rx, ry, phi, large, sweep):
    c = arc_center(p0, p1, rx, ry, phi, large, sweep)
    if c is None:
        return [("line", p0, p1)]
    cx, cy, rrx, rry, ph, t1, dt = c
    if abs(rrx - rry) <= 1e-6 * max(rrx, rry, 1e-9):
        if abs(dt) > 2 * math.pi - 1e-6:  # 完整圆：拆成两半
            mid = ellipse_point(c, t1 + dt / 2)
            return [("arc", p0, ellipse_point(c, t1 + dt / 4), mid),
                    ("arc", mid, ellipse_point(c, t1 + 3 * dt / 4), p1)]
        return [("arc", p0, ellipse_point(c, t1 + dt / 2), p1)]
    n = max(4, int(abs(dt) / (math.pi / 16)))
    pts = [p0] + [ellipse_point(c, t1 + dt * i / n) for i in range(1, n)] + [p1]
    return [("line", pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


def _bezier(points, n=12):
    out = []
    for i in range(1, n + 1):
        t = i / float(n)
        if len(points) == 3:
            (x0, y0), (x1, y1), (x2, y2) = points
            x = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * x1 + t * t * x2
            y = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * y1 + t * t * y2
        else:
            (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
            a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
            x = a * x0 + b * x1 + c * x2 + d * x3
            y = a * y0 + b * y1 + c * y2 + d * y3
        out.append((x, y))
    return out


def parse(d):
    toks = tokenize(d)
    subpaths = []
    cur = None
    pos = (0.0, 0.0)
    start = (0.0, 0.0)
    cmd = None
    last_ctrl = None
    i = 0

    def new_sub(p):
        nonlocal cur
        cur = {"start": p, "closed": False, "segs": []}
        subpaths.append(cur)

    while i < len(toks):
        t = toks[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in "Zz":
                if cur is not None and cur["segs"] or cur is not None:
                    if (abs(pos[0] - start[0]) > 1e-9 or abs(pos[1] - start[1]) > 1e-9):
                        cur["segs"].append(("line", pos, start))
                    cur["closed"] = True
                pos = start
                cur = None
                last_ctrl = None
                continue
        if cmd is None:
            i += 1
            continue
        n = _ARGS[cmd.upper()]
        if i + n > len(toks) or any(toks[j].isalpha() for j in range(i, i + n)):
            break
        a = [float(x) for x in toks[i:i + n]]
        i += n
        rel = cmd.islower()
        C = cmd.upper()
        ox, oy = pos if rel else (0.0, 0.0)
        if C == "M":
            pos = (a[0] + ox, a[1] + oy)
            start = pos
            new_sub(pos)
            cmd = "l" if rel else "L"  # 后续坐标对按 LineTo 处理
            last_ctrl = None
            continue
        if cur is None:
            new_sub(pos)
            start = pos
        if C == "L":
            p = (a[0] + ox, a[1] + oy)
            cur["segs"].append(("line", pos, p))
            pos = p
            last_ctrl = None
        elif C == "H":
            p = (a[0] + (pos[0] if rel else 0.0), pos[1])
            cur["segs"].append(("line", pos, p))
            pos = p
            last_ctrl = None
        elif C == "V":
            p = (pos[0], a[0] + (pos[1] if rel else 0.0))
            cur["segs"].append(("line", pos, p))
            pos = p
            last_ctrl = None
        elif C == "A":
            p = (a[5] + ox, a[6] + oy)
            cur["segs"].extend(_arc_segments(pos, p, a[0], a[1], a[2], int(a[3]), int(a[4])))
            pos = p
            last_ctrl = None
        elif C in "CS":
            if C == "C":
                c1 = (a[0] + ox, a[1] + oy)
                c2 = (a[2] + ox, a[3] + oy)
                p = (a[4] + ox, a[5] + oy)
            else:
                c1 = (2 * pos[0] - last_ctrl[0], 2 * pos[1] - last_ctrl[1]) if last_ctrl else pos
                c2 = (a[0] + ox, a[1] + oy)
                p = (a[2] + ox, a[3] + oy)
            prev = pos
            for q in _bezier([pos, c1, c2, p]):
                cur["segs"].append(("line", prev, q))
                prev = q
            pos = p
            last_ctrl = c2
        elif C in "QT":
            if C == "Q":
                c1 = (a[0] + ox, a[1] + oy)
                p = (a[2] + ox, a[3] + oy)
            else:
                c1 = (2 * pos[0] - last_ctrl[0], 2 * pos[1] - last_ctrl[1]) if last_ctrl else pos
                p = (a[0] + ox, a[1] + oy)
            prev = pos
            for q in _bezier([pos, c1, p]):
                cur["segs"].append(("line", prev, q))
                prev = q
            pos = p
            last_ctrl = c1
    return [s for s in subpaths if s["segs"]]


def flatten(subpath, arc_steps=8):
    """把子路径转成点列表（圆弧细分），用于多边形/预览。"""
    pts = [subpath["start"]]
    for seg in subpath["segs"]:
        if seg[0] == "line":
            pts.append(seg[2])
        else:
            pts.extend(arc_points(seg[1], seg[2], seg[3], arc_steps)[1:])
    return pts


def circle_from_3(p0, pm, p1):
    ax, ay = p0
    bx, by = pm
    cx, cy = p1
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return ux, uy, math.hypot(ax - ux, ay - uy)


def arc_points(p0, pm, p1, steps=8):
    c = circle_from_3(p0, pm, p1)
    if c is None:
        return [p0, p1]
    ux, uy, r = c
    a0 = math.atan2(p0[1] - uy, p0[0] - ux)
    am = math.atan2(pm[1] - uy, pm[0] - ux)
    a1 = math.atan2(p1[1] - uy, p1[0] - ux)

    def norm(a):
        while a < 0:
            a += 2 * math.pi
        while a >= 2 * math.pi:
            a -= 2 * math.pi
        return a

    d1 = norm(a1 - a0)
    dm = norm(am - a0)
    sweep = d1 if dm <= d1 else d1 - 2 * math.pi
    return [(ux + r * math.cos(a0 + sweep * i / steps), uy + r * math.sin(a0 + sweep * i / steps))
            for i in range(steps + 1)]
