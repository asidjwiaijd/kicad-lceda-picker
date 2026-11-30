"""本地 HTTP 服务：KiCad 10 远程符号提供者 + 立创风格器件选择网页 + 转换 API。

只监听 127.0.0.1。KiCad 10 原理图编辑器的“远程符号”面板加载 /panel 页面，
页面通过 window.kicad.postMessage 把转换好的符号/封装/3D 交给 KiCad 放置。
"""

import base64
import json
import mimetypes
import os
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, api, converter, easyeda, library, preview

DEFAULT_PORT = 47321
WEB_DIR = Path(__file__).resolve().parent / "web"
CONFIG_PATH = library.kicad_config_root() / "lceda_picker.json"
REMOTE_LIBRARY = "lceda"  # KiCad 中的库名为 <prefix>_lceda，例如 remote_lceda

# 运行在 pcbnew 内时由 action_plugin 设置：callable(code, result_dict) -> str
PCB_PLACER = None


# ------------------------------------------------------------------ 配置

def load_config():
    cfg = {"library_dir": str(library.default_library_dir()), "nickname": "LCEDA", "kicad_version": "",
           "include_3d": True, "page_size": 20}
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def metadata(port):
    base = "http://127.0.0.1:%d" % port
    return {
        "provider_name": "立创EDA (LCEDA)",
        "provider_version": __version__,
        "api_base_url": base + "/api",
        "panel_url": base + "/panel",
        "allow_insecure_localhost": True,
        "auth": {"type": "none"},
        "capabilities": {"web_ui_v1": True, "inline_payloads_v1": True},
        "max_download_bytes": 64 * 1024 * 1024,
        "supported_asset_types": ["symbol", "footprint", "3dmodel"],
        "documentation_url": "https://github.com/ref42/npnp",
        "terms_url": "https://lceda.cn/",
    }


# ------------------------------------------------------------------ 业务

def kicad10_payload(code, include_3d=True):
    """为 KiCad 10 PLACE_COMPONENT / DL_COMPONENT 生成内联数据。"""
    rs = library.kicad10_remote_settings(load_config().get("kicad_version") or None)
    prefix = library.remote_prefix(rs)
    dest = (rs.get("destination_dir") or "${KIPRJMOD}/RemoteLibrary").replace("\\", "/").rstrip("/")
    fp_lib = "%s_%s" % (prefix, REMOTE_LIBRARY)

    def model_path(step_name):
        return "%s/%s_3d/%s" % (dest, prefix, step_name)

    c = converter.convert(code, model_path if include_3d else None, include_3d)
    fp_ref = "%s:%s" % (fp_lib, c.footprint_name)
    comps = [
        {"type": "footprint", "name": c.footprint_name,
         "content": base64.b64encode(c.footprint_text.encode("utf-8")).decode("ascii")},
    ]
    if c.step_data and c.step_name:
        comps.append({"type": "3dmodel", "name": c.step_name,
                      "content": base64.b64encode(c.step_data).decode("ascii")})
    comps.append({"type": "symbol", "name": c.symbol_name,
                  "content": base64.b64encode(c.symbol_library(fp_ref).encode("utf-8")).decode("ascii")})
    data = base64.b64encode(json.dumps(comps).encode("utf-8")).decode("ascii")
    return {
        "library": REMOTE_LIBRARY, "data": data, "symbol": "%s:%s" % (fp_lib, c.symbol_name),
        "footprint": fp_ref, "model": c.step_name, "notes": c.notes, "destination": dest,
        "units": len(c.units),
    }


def preview_data(code):
    result = api.get_component(code)
    info = easyeda.component_info(result, code)
    units = easyeda.symbol_units(result)
    fp = easyeda.parse_footprint(result)
    return {
        "info": info,
        "symbol_svgs": [preview.symbol_svg([u]) for u in units],  # 每页一张
        "footprint_svg": preview.footprint_svg(fp),
        "units": len(units),
        "pins": sum(len(u[0]["pins"]) for u in units),
        "pads": len(fp["pads"]),
        "has_3d": bool(fp.get("model")),
        "footprint": fp["title"],
    }


def local_import(code):
    cfg = load_config()
    lib = library.LocalLibrary(cfg["library_dir"], cfg.get("nickname") or "LCEDA",
                               cfg.get("kicad_version") or None)
    return lib.import_part(code, bool(cfg.get("include_3d", True)))


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "LcedaPicker/" + __version__

    def log_message(self, fmt, *args):  # 安静
        if os.environ.get("LCEDA_PICKER_DEBUG"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # -- helpers
    def _send(self, code, body, ctype="application/json; charset=utf-8", cache=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, e, code=500):
        msg = str(e) or e.__class__.__name__
        if not isinstance(e, api.ApiError):
            traceback.print_exc()
        self._send(code, {"ok": False, "error": msg})

    def _local_only(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost", "[::1]"):
            self._send(403, {"ok": False, "error": "forbidden"})
            return False
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).hostname not in ("127.0.0.1", "localhost"):
            self._send(403, {"ok": False, "error": "forbidden origin"})
            return False
        return True

    def _static(self, rel):
        path = (WEB_DIR / rel).resolve()
        if WEB_DIR not in path.parents or not path.is_file():
            return self._send(404, {"ok": False, "error": "not found"})
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, path.read_bytes(), ctype)

    # -- routes
    def do_GET(self):  # noqa: N802
        if not self._local_only():
            return
        u = urllib.parse.urlparse(self.path)
        qs = dict(urllib.parse.parse_qsl(u.query))
        p = u.path
        try:
            if p in ("/.well-known/kicad-remote-provider", "/api/.well-known/kicad-remote-provider"):
                return self._send(200, metadata(self.server.server_address[1]))
            if p in ("/", "/panel", "/index.html"):
                theme = library.kicad_app_theme(load_config().get("kicad_version") or None)
                html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
                html = html.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-kicad-theme="%s">' % theme, 1)
                return self._send(200, html, "text/html; charset=utf-8")
            if p.startswith("/static/"):
                return self._static(p[len("/static/"):])
            if p == "/api/status":
                cfg = load_config()
                return self._send(200, {
                    "ok": True, "version": __version__, "pcbnew": PCB_PLACER is not None, "config": cfg,
                    "kicad_versions": library.kicad_versions(),
                    "remote": library.kicad10_remote_settings(cfg.get("kicad_version") or None),
                })
            if p == "/api/catalog":
                return self._send(200, {"ok": True, "tree": api.catalog_tree()})
            if p == "/api/available":
                try:
                    sel = json.loads(qs.get("sel") or "{}")
                except ValueError:
                    sel = {}
                return self._send(200, {"ok": True, "available": api.available(
                    qs.get("catalog") or None, sel if isinstance(sel, dict) else {})})
            if p == "/api/search":
                try:
                    sel = json.loads(qs.get("sel") or "{}")
                except ValueError:
                    sel = {}
                if not isinstance(sel, dict):
                    sel = {}
                truthy = ("1", "true", "on")
                return self._send(200, dict(ok=True, **api.query(
                    qs.get("keyword", ""), int(qs.get("page", 1) or 1), int(qs.get("size", 20) or 20),
                    catalog=qs.get("catalog") or None, selections=sel, sort=qs.get("sort", ""),
                    in_stock=qs.get("stock") in truthy, discount=qs.get("discount") in truthy,
                    price_min=qs.get("pmin", ""), price_max=qs.get("pmax", ""),
                    aggs=qs.get("aggs", "1") in truthy)))
            if p == "/api/image":
                data, ctype = api.fetch_image(qs.get("url", ""))
                return self._send(200, data, ctype, cache=True)
            if p.startswith("/api/preview/"):
                return self._send(200, dict(ok=True, **preview_data(p.rsplit("/", 1)[1])))
            if p.startswith("/api/kicad10/"):
                code = p.rsplit("/", 1)[1]
                return self._send(200, dict(ok=True, **kicad10_payload(code, qs.get("3d", "1") != "0")))
            return self._send(404, {"ok": False, "error": "not found"})
        except api.ApiError as e:
            return self._error(e, 502)
        except Exception as e:  # noqa: BLE001
            return self._error(e)

    def do_POST(self):  # noqa: N802
        if not self._local_only():
            return
        u = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        try:
            if u.path.startswith("/api/import/"):
                return self._send(200, dict(ok=True, **local_import(u.path.rsplit("/", 1)[1])))
            if u.path.startswith("/api/place_pcb/"):
                if PCB_PLACER is None:
                    return self._send(400, {"ok": False, "error": "当前不是在 PCB 编辑器中运行"})
                res = local_import(u.path.rsplit("/", 1)[1])
                res["placed"] = PCB_PLACER(res)
                return self._send(200, dict(ok=True, **res))
            if u.path == "/api/settings":
                cfg = load_config()
                new = json.loads(body.decode("utf-8") or "{}")
                for k in ("library_dir", "nickname", "kicad_version", "include_3d", "page_size"):
                    if k in new:
                        cfg[k] = new[k]
                cfg["nickname"] = library.sanitize_component(cfg.get("nickname"), "LCEDA")
                save_config(cfg)
                return self._send(200, {"ok": True, "config": cfg})
            if u.path == "/api/open_url":
                url = (json.loads(body.decode("utf-8") or "{}").get("url") or "").strip()
                parsed = urllib.parse.urlparse(url)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    return self._send(400, {"ok": False, "error": "只允许 http/https 链接"})
                if not webbrowser.open(url):
                    return self._send(500, {"ok": False, "error": "没有找到可用的系统浏览器"})
                return self._send(200, {"ok": True})
            if u.path == "/api/shutdown":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return self._send(200, {"ok": True})
            return self._send(404, {"ok": False, "error": "not found"})
        except api.ApiError as e:
            return self._error(e, 502)
        except Exception as e:  # noqa: BLE001
            return self._error(e)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def is_running(port=DEFAULT_PORT):
    try:
        data = api.http_get("http://127.0.0.1:%d/api/status" % port, timeout=2, retries=1)
        return json.loads(data.decode("utf-8")).get("ok", False)
    except Exception:  # noqa: BLE001
        return False


def start(port=DEFAULT_PORT, background=True):
    """启动服务；端口被本服务占用时返回 None。"""
    try:
        srv = Server(("127.0.0.1", port), Handler)
    except OSError:
        if is_running(port):
            return None
        raise
    if background:
        threading.Thread(target=srv.serve_forever, name="lceda-picker", daemon=True).start()
    else:
        srv.serve_forever()
    return srv


def request_shutdown(port=DEFAULT_PORT):
    """请正在运行的服务（其他进程）停止。"""
    import urllib.request

    req = urllib.request.Request("http://127.0.0.1:%d/api/shutdown" % port, data=b"", method="POST",
                                 headers={"Origin": "http://127.0.0.1:%d" % port})
    try:
        urllib.request.urlopen(req, timeout=3).read()
        return True
    except Exception:  # noqa: BLE001
        return False


def takeover(port=DEFAULT_PORT, timeout=4.0):
    """让其他进程里的服务让出端口，然后在本进程内启动。失败返回 None。"""
    import time

    if not request_shutdown(port):
        return None
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            srv = Server(("127.0.0.1", port), Handler)
        except OSError:
            time.sleep(0.1)
            continue
        threading.Thread(target=srv.serve_forever, name="lceda-picker", daemon=True).start()
        return srv
    return None


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description="KiCad 立创EDA 器件选择器服务")
    ap.add_argument("--port", type=int, default=int(os.environ.get("LCEDA_PICKER_PORT", DEFAULT_PORT)))
    ap.add_argument("--open", action="store_true", help="启动后在浏览器中打开选择器")
    ap.add_argument("--register", action="store_true", help="把本服务注册到 KiCad 10 远程符号面板（需先关闭 KiCad）")
    ap.add_argument("--follow-kicad", action="store_true",
                    help="联动模式：常驻后台，KiCad 运行时自动启动服务，KiCad 退出后自动停止")
    ap.add_argument("--grace", type=float, default=None, help="联动模式下 KiCad 退出多少秒后停止服务（默认 10）")
    ap.add_argument("--stop-watcher", action="store_true", help="停止正在运行的联动监视进程")
    args = ap.parse_args(argv)
    url = "http://127.0.0.1:%d" % args.port
    if args.follow_kicad or args.stop_watcher:
        from . import watcher

        if args.stop_watcher:
            print("已停止联动监视进程" if watcher.stop_watcher() else "联动监视进程没有运行")
            return
        watcher.run(args.port, grace=watcher.GRACE if args.grace is None else args.grace)
        return
    if args.register:
        path = library.register_remote_provider(url)
        print("已注册到", path)
        return
    if is_running(args.port):
        print("服务已在运行:", url)
        if args.open:
            webbrowser.open(url + "/")
        return
    print("LCEDA 选择器服务: %s  (KiCad 10 远程符号提供者地址同上)" % url)
    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(url + "/")).start()
    start(args.port, background=False)
