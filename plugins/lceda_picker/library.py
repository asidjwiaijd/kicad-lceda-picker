"""本地库写入：.kicad_sym 合并、.pretty / .3dshapes 写文件、注册库表。

也负责读取 KiCad 配置（版本目录、KiCad 10 远程符号设置）。
"""

import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import converter


# ------------------------------------------------------------------ KiCad 配置目录

def kicad_config_root():
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "kicad"
    if sys.platform == "darwin":
        return Path.home() / "Library/Preferences/kicad"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kicad"


def kicad_versions():
    root = kicad_config_root()
    if not root.is_dir():
        return []
    vers = [p.name for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d+\.\d+", p.name)]
    return sorted(vers, key=lambda v: tuple(int(x) for x in v.split(".")), reverse=True)


def kicad_config_dir(version=None):
    vers = kicad_versions()
    if version and version in vers:
        return kicad_config_root() / version
    return kicad_config_root() / vers[0] if vers else None


def kicad10_remote_settings(version=None):
    """读取 eeschema.json 中的 remote_symbols 设置（KiCad 10+）。"""
    d = kicad_config_dir(version)
    defaults = {"destination_dir": "${KIPRJMOD}/RemoteLibrary", "library_prefix": "remote",
                "add_to_global_table": False, "providers": []}
    if not d:
        return defaults
    try:
        data = json.loads((d / "eeschema.json").read_text(encoding="utf-8"))
        rs = data.get("remote_symbols") or {}
        out = dict(defaults)
        out.update({k: v for k, v in rs.items() if v not in (None, "")})
        return out
    except (OSError, ValueError):
        return defaults


def kicad_app_theme(version=None):
    """KiCad 偏好设置 → 外观 → 主题：返回 'light' / 'dark' / 'auto'（kicad_common.json appearance.app_theme）。"""
    d = kicad_config_dir(version)
    if not d:
        return "auto"
    try:
        data = json.loads((d / "kicad_common.json").read_text(encoding="utf-8"))
        value = (data.get("appearance") or {}).get("app_theme", 2)
    except (OSError, ValueError):
        return "auto"
    # KiCad: enum class APP_THEME { LIGHT, DARK, AUTO }
    return {0: "light", 1: "dark"}.get(value, "auto")


def remote_prefix(settings):
    return sanitize_component(settings.get("library_prefix") or "remote", "remote").lower()


def sanitize_component(value, default):
    value = (value or "").strip() or default
    return "".join(c if (c.isascii() and c.isalnum()) or c in "_-." else "_" for c in value)


def provider_id_for(url):
    norm = url.strip()
    if norm.endswith("/"):
        norm = norm[:-1]
    norm = norm.lower()
    return "provider-" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def register_remote_provider(metadata_url, display_name="立创EDA (LCEDA)", version=None):
    """把本插件写进 KiCad 10 的远程符号提供者列表。KiCad 运行时修改会被覆盖，需先关闭 KiCad。"""
    d = kicad_config_dir(version)
    if not d:
        raise RuntimeError("找不到 KiCad 配置目录")
    path = d / "eeschema.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    rs = data.setdefault("remote_symbols", {})
    rs.setdefault("destination_dir", "${KIPRJMOD}/RemoteLibrary")
    rs.setdefault("library_prefix", "remote")
    rs.setdefault("add_to_global_table", False)
    providers = rs.setdefault("providers", [])
    url = metadata_url.strip().rstrip("/").lower()
    pid = provider_id_for(url)
    for p in providers:
        if (p.get("metadata_url") or "").rstrip("/").lower() == url:
            p["display_name_override"] = display_name
            break
    else:
        providers.append({"provider_id": pid, "metadata_url": url, "display_name_override": display_name,
                          "last_account_label": "", "last_auth_status": "signed_out"})
    rs["last_used_provider_id"] = pid
    if path.exists():
        shutil.copy2(path, path.with_name("eeschema.json.bak-lceda"))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ------------------------------------------------------------------ S 表达式工具

def _top_level_symbols(text):
    """返回 [(name, start, end)]：库文件中第二层 (symbol "name" ...) 的位置。"""
    out = []
    depth = 0
    i = 0
    n = len(text)
    start = None
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
            if depth == 2:
                start = i
        elif ch == ")":
            if depth == 2 and start is not None:
                m = re.match(r'\(\s*symbol\s+"((?:[^"\\]|\\.)*)"', text[start:start + 400])
                if m:
                    out.append((m.group(1).replace('\\"', '"').replace("\\\\", "\\"), start, i + 1))
                start = None
            depth -= 1
        i += 1
    return out


def merge_symbol(lib_path, name, block):
    """把 symbol 块写入（或替换）到 .kicad_sym 文件。"""
    lib_path = Path(lib_path)
    if not lib_path.exists():
        lib_path.write_text(converter.kicad_export.symbol_library_text([block]), encoding="utf-8")
        return "created"
    text = lib_path.read_text(encoding="utf-8")
    for sname, s, e in _top_level_symbols(text):
        if sname == name:
            text = text[:s] + block.strip() + text[e:]
            lib_path.write_text(text, encoding="utf-8")
            return "replaced"
    end = text.rstrip().rfind(")")
    if end < 0:
        raise RuntimeError("无法解析符号库 %s" % lib_path)
    text = text[:end].rstrip() + "\n" + block + "\n)\n"
    lib_path.write_text(text, encoding="utf-8")
    return "added"


def ensure_lib_table(table_path, kind, nickname, uri, descr="LCEDA 立创EDA 在线库"):
    """kind: 'sym' | 'fp'。已存在同名库则只更新 uri。返回 True 表示新增/修改。"""
    table_path = Path(table_path)
    root = "sym_lib_table" if kind == "sym" else "fp_lib_table"
    entry = '  (lib (name "%s") (type "KiCad") (uri "%s") (options "") (descr "%s"))' % (nickname, uri, descr)
    if not table_path.exists():
        table_path.write_text("(%s\n  (version 7)\n%s\n)\n" % (root, entry), encoding="utf-8")
        return True
    text = table_path.read_text(encoding="utf-8")
    m = re.search(r'\(lib\s+\(name\s+"?%s"?\)[^\n]*' % re.escape(nickname), text)
    if m:
        line = m.group(0)
        if ('(uri "%s")' % uri) in line:
            return False
        new_line = re.sub(r'\(uri\s+"[^"]*"\)', '(uri "%s")' % uri.replace("\\", "/"), line)
        text = text.replace(line, new_line)
    else:
        end = text.rstrip().rfind(")")
        text = text[:end].rstrip() + "\n" + entry + "\n)\n"
    shutil.copy2(table_path, table_path.with_name(table_path.name + ".bak-lceda"))
    table_path.write_text(text, encoding="utf-8")
    return True


# ------------------------------------------------------------------ 本地库

class LocalLibrary:
    """普通库模式：所有器件写进同一组 <name>.kicad_sym / <name>.pretty / <name>.3dshapes。"""

    def __init__(self, directory, nickname="LCEDA", kicad_version=None, project_dir=None):
        self.dir = Path(directory).expanduser()
        self.nickname = nickname
        self.kicad_version = kicad_version
        self.project_dir = Path(project_dir) if project_dir else None

    @property
    def sym_path(self):
        return self.dir / ("%s.kicad_sym" % self.nickname)

    @property
    def pretty_dir(self):
        return self.dir / ("%s.pretty" % self.nickname)

    @property
    def shapes_dir(self):
        return self.dir / ("%s.3dshapes" % self.nickname)

    def _uri(self, p):
        p = Path(p)
        if self.project_dir:
            try:
                return "${KIPRJMOD}/" + p.relative_to(self.project_dir).as_posix()
            except ValueError:
                pass
        return p.as_posix()

    def import_part(self, code, want_3d=True, register=True):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.pretty_dir.mkdir(exist_ok=True)

        def model_path(step_name):
            self.shapes_dir.mkdir(exist_ok=True)
            return self._uri(self.shapes_dir / step_name)

        c = converter.convert(code, model_path if want_3d else None, want_3d)
        if c.step_data and c.step_name:
            (self.shapes_dir / c.step_name).write_bytes(c.step_data)
        (self.pretty_dir / (c.footprint_name + ".kicad_mod")).write_text(c.footprint_text, encoding="utf-8")
        fp_ref = "%s:%s" % (self.nickname, c.footprint_name)
        status = merge_symbol(self.sym_path, c.symbol_name, c.symbol_block(fp_ref))
        tables = self.register_tables() if register else False
        return {
            "code": c.info["code"], "symbol": "%s:%s" % (self.nickname, c.symbol_name), "footprint": fp_ref,
            "model": c.step_name, "status": status, "notes": c.notes, "tables_changed": tables,
            "library_dir": str(self.dir), "pretty_dir": str(self.pretty_dir),
            "footprint_name": c.footprint_name, "prefix": c.info["prefix"],
            "value": c.info["value"] or c.info["title"], "units": len(c.units),
        }

    def register_tables(self):
        if self.project_dir:
            base = self.project_dir
        else:
            base = kicad_config_dir(self.kicad_version)
            if base is None:
                return False
        a = ensure_lib_table(base / "sym-lib-table", "sym", self.nickname, self._uri(self.sym_path))
        b = ensure_lib_table(base / "fp-lib-table", "fp", self.nickname, self._uri(self.pretty_dir))
        return a or b


def default_library_dir():
    docs = Path.home() / "Documents"
    base = docs / "KiCad" if docs.is_dir() else Path.home() / ".local/share/kicad"
    return base / "LCEDA"


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")
