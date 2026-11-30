"""命令行接口：不需要启动本地服务，供脚本和 AI agent 使用。

    python -m lceda_picker search 100nF 0603 --in-stock --json
    python -m lceda_picker info C14663 --pins --json
    python -m lceda_picker import C14663 C2040 --project D:/myboard --json

加 --json 时 stdout 只输出一个 JSON 对象：成功 {"ok": true, ...}，失败 {"ok": false, "error": "..."}。
退出码：0 成功，1 失败（导入多个器件时只要有一个失败就是 1），2 参数错误。
"""

import argparse
import json
import sys
import urllib.error
from pathlib import Path

from . import __version__, api, easyeda, kicad_export, library, preview

COMMANDS = ("search", "catalog", "info", "preview", "import", "config", "status")

CONFIG_KEYS = ("library_dir", "nickname", "kicad_version", "include_3d", "page_size")
_TRUE = ("1", "true", "yes", "on")


class CliError(Exception):
    pass


# ------------------------------------------------------------------ 输出

def _out(args, data, text):
    if args.json:
        print(json.dumps(dict(ok=True, **data), ensure_ascii=False, indent=None if args.compact else 2))
    else:
        print(text() if callable(text) else text)


def _fail(args, msg):
    if args.json:
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    else:
        print("错误: %s" % msg, file=sys.stderr)


def _price(item):
    tiers = item.get("prices") or []
    return "¥%g@%d" % (tiers[0]["price"], tiers[0]["qty"]) if tiers else "-"


# ------------------------------------------------------------------ search / catalog

def _parse_filters(pairs):
    sel = {}
    for p in pairs or []:
        key, sep, val = p.partition("=")
        if not sep or not key.strip() or not val.strip():
            raise CliError("--filter 需要 key=value 形式，收到: %r（key 取自 search --facets 的输出）" % p)
        sel.setdefault(key.strip(), []).append(val.strip())
    return sel


def cmd_search(args):
    if not args.keyword and not args.catalog:
        raise CliError("需要关键字（至少 2 个字符），或用 --catalog 指定目录 id（catalog 子命令可查）")
    r = api.query(" ".join(args.keyword), args.page, args.size, catalog=args.catalog,
                  selections=_parse_filters(args.filter), sort=args.sort or "", in_stock=args.in_stock,
                  discount=args.discount, price_min=args.min_price or "", price_max=args.max_price or "",
                  aggs=args.facets)
    items = []
    for it in r["items"]:
        d = {k: v for k, v in it.items() if k not in ("images", "symbol_type")}
        items.append(d)
    data = {"total": r["total"], "page": r["page"], "page_size": r["page_size"], "mode": r["mode"], "items": items}
    if args.facets:
        data["facets"] = r["facets"]

    def text():
        lines = ["共 %d 个，第 %d 页（每页 %d）" % (r["total"], r["page"], r["page_size"])]
        for it in items:
            flag = "" if it["has_device"] else "  [无器件模型，不能导入]"
            lines.append("%-10s %-24s %-16s %-14s 库存 %-7d %s%s" % (
                it["code"], it["model"][:24], it["brand"][:16], it["package"][:14], it["stock"], _price(it), flag))
        if args.facets and r["facets"]:
            lines.append("")
            lines.append("可用筛选（--filter key=value）:")
            for f in r["facets"]:
                vals = ", ".join(v["value"] for v in f["values"][:12])
                lines.append("  %s (%s): %s%s" % (f["key"], f["title"], vals, " …" if len(f["values"]) > 12 else ""))
        return "\n".join(lines)

    _out(args, data, text)


def _walk(tree, needle):
    for top in tree:
        kids = [k for k in top["children"] if not needle or needle in (k["name"] + k["name_en"]).lower()]
        if not needle or needle in (top["name"] + top["name_en"]).lower() or kids:
            yield top, (top["children"] if needle and needle in (top["name"] + top["name_en"]).lower() else kids)


def cmd_catalog(args):
    needle = (args.search or "").strip().lower()
    out = [{"id": top["id"], "name": top["name"], "name_en": top["name_en"], "count": top["count"],
            "children": kids} for top, kids in _walk(api.catalog_tree(), needle)]

    def text():
        lines = []
        for top in out:
            lines.append("%s  %s (%d)" % (top["id"], top["name"], top["count"]))
            for k in top["children"]:
                lines.append("    %s  %s (%d)" % (k["id"], k["name"], k["count"]))
        return "\n".join(lines) or "没有匹配的目录"

    _out(args, {"catalog": out}, text)


# ------------------------------------------------------------------ info / preview

def _pins(units):
    out = []
    for i, (u, _x, _y) in enumerate(units, 1):
        for p in u["pins"]:
            out.append({"unit": i, "number": p["number"], "name": p["name"], "type": kicad_export.PIN_TYPES.get(p["etype"], "passive")})
    return out


def cmd_info(args):
    result = api.get_component(args.code)
    code = args.code.strip().upper()
    info = easyeda.component_info(result, code)
    units = easyeda.symbol_units(result)
    fp = easyeda.parse_footprint(result)
    data = {"info": info, "units": len(units), "pin_count": sum(len(u[0]["pins"]) for u in units),
            "pad_count": len(fp["pads"]), "footprint": fp["title"], "has_3d": bool(fp.get("model"))}
    if args.pins:
        data["pins"] = _pins(units)

    def text():
        lines = ["%s  %s" % (code, info["title"]),
                 "制造商: %s  型号: %s  封装: %s" % (info["manufacturer"], info["mpn"], info["package"]),
                 "位号前缀: %s  Value: %s  数据手册/商城: %s" % (info["prefix"], info["value"], info["datasheet"]),
                 "符号 %d 个单元 / %d 个引脚；封装 %s / %d 个焊盘；3D 模型: %s" % (
                     data["units"], data["pin_count"], data["footprint"], data["pad_count"],
                     "有" if data["has_3d"] else "无")]
        if args.pins:
            lines.append("")
            lines += ["  单元%d  %-6s %-20s %s" % (p["unit"], p["number"], p["name"], p["type"]) for p in data["pins"]]
        return "\n".join(lines)

    _out(args, data, text)


def cmd_preview(args):
    result = api.get_component(args.code)
    code = args.code.strip().upper()
    units = easyeda.symbol_units(result)
    fp = easyeda.parse_footprint(result)
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for i, u in enumerate(units, 1):
        p = out / ("%s_symbol_%d.svg" % (code, i))
        p.write_text(preview.symbol_svg([u]), encoding="utf-8")
        files.append(str(p))
    p = out / ("%s_footprint.svg" % code)
    p.write_text(preview.footprint_svg(fp), encoding="utf-8")
    files.append(str(p))
    _out(args, {"files": files}, "\n".join(files))


# ------------------------------------------------------------------ import

def _library_for(args):
    """决定库目录与注册位置：--project 写进工程（${KIPRJMOD}），否则用配置里的全局库。"""
    from . import server

    cfg = server.load_config()
    nickname = library.sanitize_component(args.nickname or cfg.get("nickname"), "LCEDA")
    if args.project:
        project = Path(args.project).expanduser().resolve()
        if not project.is_dir():
            raise CliError("工程目录不存在: %s" % project)
        directory = Path(args.dir).expanduser() if args.dir else project / "LCEDA"
        return library.LocalLibrary(directory, nickname, cfg.get("kicad_version") or None, project_dir=project)
    directory = args.dir or cfg["library_dir"]
    return library.LocalLibrary(directory, nickname, cfg.get("kicad_version") or None)


def cmd_import(args):
    from . import server

    lib = _library_for(args)
    want_3d = server.load_config().get("include_3d", True) if args.with_3d is None else args.with_3d
    results, failed = [], 0
    for code in args.codes:
        try:
            r = lib.import_part(code, bool(want_3d), register=not args.no_register)
            r["ok"] = True
        except Exception as e:  # noqa: BLE001 - 单个器件失败不影响其余
            r = {"ok": False, "code": code.strip().upper(), "error": str(e) or e.__class__.__name__}
            failed += 1
        results.append(r)

    def text():
        lines = []
        for r in results:
            if r["ok"]:
                lines.append("%s  符号 %s  封装 %s  3D %s  (%s)" % (
                    r["code"], r["symbol"], r["footprint"], r["model"] or "无", r["status"]))
                lines += ["    注意: %s" % n for n in r["notes"]]
            else:
                lines.append("%s  失败: %s" % (r["code"], r["error"]))
        lines.append("库目录: %s" % lib.dir)
        return "\n".join(lines)

    if args.json:
        print(json.dumps({"ok": failed == 0, "library_dir": str(lib.dir), "nickname": lib.nickname,
                          "results": results}, ensure_ascii=False, indent=None if args.compact else 2))
    else:
        print(text())
    return 1 if failed else 0


# ------------------------------------------------------------------ config / status

def _coerce(key, value):
    if key in ("include_3d",):
        return value.strip().lower() in _TRUE
    if key == "page_size":
        try:
            return int(value)
        except ValueError:
            raise CliError("page_size 必须是整数")
    if key == "nickname":
        return library.sanitize_component(value, "LCEDA")
    return value


def cmd_config(args):
    from . import server

    cfg = server.load_config()
    if args.set:
        for pair in args.set:
            key, sep, val = pair.partition("=")
            if not sep or key not in CONFIG_KEYS:
                raise CliError("--set 需要 key=value，key 可选: %s" % ", ".join(CONFIG_KEYS))
            cfg[key] = _coerce(key, val)
        server.save_config(cfg)
    _out(args, {"config": cfg, "config_file": str(server.CONFIG_PATH)},
         lambda: "\n".join("%s = %s" % (k, cfg.get(k)) for k in CONFIG_KEYS) + "\n配置文件: %s" % server.CONFIG_PATH)


def cmd_status(args):
    from . import server

    cfg = server.load_config()
    data = {"version": __version__, "config": cfg, "kicad_versions": library.kicad_versions(),
            "service_running": server.is_running(args.port), "service_url": "http://127.0.0.1:%d" % args.port}
    _out(args, data, lambda: "\n".join("%s: %s" % (k, v) for k, v in data.items()))


# ------------------------------------------------------------------ 入口

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="stdout 只输出 JSON（供程序/agent 解析）")
    common.add_argument("--compact", action="store_true", help="JSON 不缩进（单行）")

    ap = argparse.ArgumentParser(
        prog="python -m lceda_picker", description="立创EDA 器件选择器命令行（无需启动服务）。"
        "不带子命令时启动本地服务，见 --help 之外的 server 选项。")
    sub = ap.add_subparsers(dest="cmd", metavar="<命令>")

    p = sub.add_parser("search", parents=[common], help="搜索立创商城器件")
    p.add_argument("keyword", nargs="*", help="关键字（可多词，至少 2 个字符）；省略时需 --catalog")
    p.add_argument("--catalog", help="目录 id（见 catalog 命令）")
    p.add_argument("--filter", action="append", metavar="KEY=VALUE",
                   help="服务端筛选，可重复；同 key 多值为“或”。key/value 取自 --facets 的输出")
    p.add_argument("--facets", action="store_true", help="同时返回可用的筛选列（较慢）")
    p.add_argument("--sort", choices=sorted(api.SORT_SIGN))
    p.add_argument("--in-stock", action="store_true", help="只看现货")
    p.add_argument("--discount", action="store_true", help="只看有折扣")
    p.add_argument("--min-price")
    p.add_argument("--max-price")
    p.add_argument("--page", type=int, default=1)
    p.add_argument("--size", type=int, default=20, help="每页数量（最大 100）")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("catalog", parents=[common], help="列出商城目录树（取得 --catalog 用的 id）")
    p.add_argument("--search", help="按名称过滤（中文或英文）")
    p.set_defaults(func=cmd_catalog)

    p = sub.add_parser("info", parents=[common], help="查看器件的符号/封装摘要，不写任何文件")
    p.add_argument("code", help="立创 C 编号，如 C14663")
    p.add_argument("--pins", action="store_true", help="列出全部引脚（编号/名称/类型）")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("preview", parents=[common], help="把符号/封装预览写成 SVG 文件")
    p.add_argument("code")
    p.add_argument("--out", default=".", help="输出目录（默认当前目录）")
    p.set_defaults(func=cmd_preview)

    p = sub.add_parser("import", parents=[common], help="导入器件（符号+封装+3D）到 KiCad 库并注册库表")
    p.add_argument("codes", nargs="+", metavar="C编号")
    p.add_argument("--project", help="KiCad 工程目录：库写到 <工程>/LCEDA 并注册到工程的库表（${KIPRJMOD}）；"
                                      "省略时用配置里的全局库目录并注册到 KiCad 全局库表")
    p.add_argument("--dir", help="库目录（覆盖默认）")
    p.add_argument("--nickname", help="库名（默认 LCEDA）")
    p.add_argument("--no-3d", dest="with_3d", action="store_false", default=None, help="不下载 3D 模型")
    p.add_argument("--with-3d", dest="with_3d", action="store_true", help="强制下载 3D 模型")
    p.add_argument("--no-register", action="store_true", help="只写库文件，不改 sym-lib-table / fp-lib-table")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("config", parents=[common], help="查看/修改配置（库目录、库名等）")
    p.add_argument("--set", action="append", metavar="KEY=VALUE", help="可选 key: " + ", ".join(CONFIG_KEYS))
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("status", parents=[common], help="版本、配置、本地服务是否在运行")
    p.add_argument("--port", type=int, default=47321)
    p.set_defaults(func=cmd_status)
    return ap


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows 控制台默认 GBK，中文/符号会报错
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 2
    try:
        rc = args.func(args)
    except CliError as e:
        _fail(args, str(e))
        return 2
    except api.ApiError as e:
        _fail(args, str(e))
        return 1
    except urllib.error.URLError as e:
        _fail(args, "网络错误: %s" % e)
        return 1
    except Exception as e:  # noqa: BLE001
        _fail(args, "%s: %s" % (e.__class__.__name__, e))
        return 1
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
