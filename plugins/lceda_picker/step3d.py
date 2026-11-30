"""3D 模型摆放（移植自 npnp/src/cadence/step_place.rs 的思路）。

EasyEDA 在封装上记录模型中心 `c_origin`、模型底面高度 `z` 和旋转 `c_rotation`；
EasyEDA 把模型外形的中心放到 c_origin、底面放到 z。STEP 自身的坐标系并不总是
以模型中心为原点，所以要读出 STEP 顶点包围盒，算出 KiCad 需要的偏移。

KiCad 渲染时对 (rotate) 取反后再旋转（顺时针为正），而 EasyEDA 的角度是逆时针为正，
所以 KiCad 中写入 -rotation；平移（offset）的 Y 轴向上。
"""

import math
import re

PX_MM = 0.254

_POINT = re.compile(
    rb"#(\d+)\s*=\s*CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)")
_VERTEX = re.compile(rb"=\s*VERTEX_POINT\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*\)")


def step_bounds(data):
    """返回 ((minx,miny,minz),(maxx,maxy,maxz))，单位 mm；读不到返回 None。"""
    if not data:
        return None
    scale = 25.4 if re.search(rb"\.INCH\.", data[:200000]) else 1.0
    points = {}
    for m in _POINT.finditer(data):
        try:
            points[m.group(1)] = (float(m.group(2)), float(m.group(3)), float(m.group(4)))
        except ValueError:
            pass
    ids = [m.group(1) for m in _VERTEX.finditer(data)]
    sel = [points[i] for i in ids if i in points] or list(points.values())
    if len(sel) < 2:
        return None
    mn = [min(p[k] for p in sel) * scale for k in range(3)]
    mx = [max(p[k] for p in sel) * scale for k in range(3)]
    return tuple(mn), tuple(mx)


def _norm(a):
    a = a % 360.0
    return 0.0 if abs(a - 360.0) < 1e-9 or abs(a) < 1e-9 else round(a, 4)


def kicad_model_transform(model, fp_origin, pads_mm, step_data):
    """计算 KiCad (offset, rotate)。

    model: easyeda.parse_footprint 的 model 字典；fp_origin: 封装原点 (EasyEDA 单位)；
    pads_mm: KiCad 坐标（mm，Y 向下）下的焊盘中心列表，用于纠正明显错位的模型。
    返回 (offset_xyz, rotate_xyz, notes)。
    """
    notes = []
    rot = [_norm(r) for r in model.get("rotation") or (0, 0, 0)]
    origin = model.get("origin") or fp_origin
    tx = (origin[0] - fp_origin[0]) * PX_MM
    ty = -(origin[1] - fp_origin[1]) * PX_MM  # KiCad 3D 偏移 Y 轴向上
    bottom = model.get("z", 0.0) * PX_MM

    # EasyEDA 数据偶尔把模型放在焊盘旁边：两焊盘器件直接居中到焊盘；
    # 离焊盘远到不合理（超出焊盘范围 + 3mm）时也居中。
    if pads_mm:
        xs = [p[0] for p in pads_mm]
        ys = [-p[1] for p in pads_mm]
        pcx, pcy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        off = math.hypot(tx - pcx, ty - pcy)
        reach = math.hypot(max(xs) - min(xs), max(ys) - min(ys)) / 2 + 3.0
        if off > reach or (off > 0.25 and len(pads_mm) == 2):
            notes.append("3D 模型偏离焊盘 %.2f mm，已居中到焊盘" % off)
            tx, ty = pcx, pcy

    bounds = step_bounds(step_data)
    if bounds and rot[0] == 0 and rot[1] == 0:
        (mnx, mny, mnz), (mxx, mxy, _) = bounds
        cx, cy = (mnx + mxx) / 2, (mny + mxy) / 2
        s, c = math.sin(math.radians(rot[2])), math.cos(math.radians(rot[2]))
        rx, ry = cx * c - cy * s, cx * s + cy * c
        offset = (tx - rx, ty - ry, bottom - mnz)
    else:
        if not bounds:
            notes.append("无法读取 3D 模型外形，按 EasyEDA 原始位置放置")
        else:
            notes.append("3D 模型绕 X/Y 轴旋转，请在 3D 视图中检查")
        offset = (tx, ty, bottom)
    kicad_rot = tuple(_norm(-r) for r in rot)
    offset = tuple(round(v, 4) + 0.0 for v in offset)
    return offset, kicad_rot, notes
