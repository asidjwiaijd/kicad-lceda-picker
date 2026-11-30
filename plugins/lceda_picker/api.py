"""立创商城 / 立创EDA 在线接口。

只用标准库 (urllib)，因此可以在 KiCad 自带的 Python、系统 Python 中运行。

接口说明（参考 ref42/npnp 与 ref42/seex）：
* 商城搜索（带价格/库存/图片/分页）: https://pro.lceda.cn/api/eda/product/search
* 器件符号+封装数据 (EasyEDA 标准版格式): https://lceda.cn/api/products/{C编号}/components
  easyeda.com 会对部分网络整段返回 403，所以两个主机互为备份。
* STEP 3D 模型: https://modules.lceda.cn/qAxj6KHrDKw4blvCG8QJPs7Y/{uuid}
"""

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

USER_AGENT = "Mozilla/5.0 (KiCad LCEDA Picker; +https://github.com/ref42/npnp)"
SEARCH_API = "https://pro.lceda.cn/api/eda/product/search"
LIST_API = "https://pro.lceda.cn/api/v2/eda/product/list"
CATALOG_API = "https://pro.lceda.cn/api/eda/catalog/tree"
PARAM_FILTER_API = "https://pro.lceda.cn/api/eda/param/filter"
COMPONENT_HOSTS = ["https://lceda.cn", "https://easyeda.com"]
COMPONENT_PATH = "/api/products/{code}/components?version=6.4.19.5"
STEP_HOSTS = [
    "https://modules.lceda.cn/qAxj6KHrDKw4blvCG8QJPs7Y",
    "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y",
]
DATASHEET_BASE = "https://atta.szlcsc.com"
IMAGE_HOSTS = ("alimg.szlcsc.com", "image.lceda.cn", "atta.szlcsc.com", "image.szlcsc.com")

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class ApiError(Exception):
    pass


class _LRU:
    def __init__(self, size):
        self.size = size
        self.data = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                return self.data[key]
        return None

    def put(self, key, value):
        with self.lock:
            self.data[key] = value
            self.data.move_to_end(key)
            while len(self.data) > self.size:
                self.data.popitem(last=False)


_component_cache = _LRU(64)
_step_cache = _LRU(8)
_image_cache = _LRU(256)
_preferred_host = [0]


def http_get(url, timeout=25, retries=3, accept=None):
    """GET 一个 URL，返回 bytes；对瞬时错误重试。"""
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        if accept:
            req.add_header("Accept", accept)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in RETRY_STATUS:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
        time.sleep(0.3 * (2 ** attempt))
    raise last


def _json(url, timeout=25):
    data = http_get(url, timeout=timeout, accept="application/json")
    return json.loads(data.decode("utf-8"))


# --------------------------------------------------------------------------- search

def _to_int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def normalize_product(p):
    dev = p.get("device_info") or {}
    attrs = dev.get("attributes") or {}
    images = [s for s in (p.get("image") or "").split("<$>") if s]
    if not images:
        images = list(dev.get("images") or [])
    datasheet = attrs.get("Datasheet") or ""
    pdf = p.get("pdfFileUrl") or ""
    if pdf and pdf.startswith("/"):
        pdf = DATASHEET_BASE + pdf
    prices = []
    for tier in p.get("priceList") or []:
        try:
            prices.append({"qty": int(tier.get("startNumber") or 0), "price": float(tier.get("price"))})
        except (TypeError, ValueError):
            pass
    code = p.get("code") or attrs.get("Supplier Part") or ""
    return {
        "code": code,
        "name": p.get("name") or "",
        "model": p.get("model") or attrs.get("Manufacturer Part") or "",
        "brand": p.get("brandName") or attrs.get("Manufacturer") or "",
        "package": p.get("standard") or attrs.get("Supplier Footprint") or "",
        "catalog": p.get("catalogName") or "",
        "images": images,
        "stock": _to_int(p.get("stockNumber")),
        "stock_unit": p.get("stockUnit") or "",
        "package_number": _to_int(p.get("packageNumber")),
        "package_unit": p.get("packageUnit") or "",
        "prices": prices,
        "description": dev.get("description") or p.get("desc") or "",
        "datasheet": datasheet,
        "pdf": pdf,
        "product_url": "https://item.szlcsc.com/%s.html" % p.get("id") if p.get("id") else "",
        "jlc_class": p.get("JLCPCB Part Class") or attrs.get("JLCPCB Part Class") or "",
        "has_device": bool(p.get("hasDevice") or dev.get("uuid")),
        "has_3d": bool(attrs.get("3D Model")),
        "footprint_name": ((dev.get("footprint_info") or {}).get("display_title")
                           or (dev.get("footprint") or {}).get("display_title") or ""),
        "symbol_type": dev.get("symbol_type"),
    }


def search(keyword, page=1, page_size=20):
    """只按关键字搜索（兼容旧调用）。"""
    return query(keyword, page, page_size, aggs=False)


# ---------------------------------------------------------------- 服务端筛选
# 与立创EDA专业版“器件”对话框使用同一组接口（见其前端 apis.eda.*）：
#   目录树      /api/eda/catalog/tree
#   目录浏览    /api/v2/eda/product/list?catalog=…&needAggs=true
#   关键字搜索  /api/eda/product/search?keyword=…&needAggs=true
#   可选值状态  /api/eda/param/filter（目录浏览时，按已选条件把不可能的值置灰）
# 所有筛选、排序、价格区间都作为请求参数交给服务器处理，返回的 total 即“筛选结果”。

def _json_retry_404(url, timeout=25):
    try:
        return _json(url, timeout)
    except urllib.error.HTTPError as e:
        raise ApiError("立创接口错误 HTTP %s" % e.code)


# 筛选列 key → 请求参数名（与立创前端一致，多个值用 $ 连接）
FACET_PARAM = {
    "queryProductTypeCode": "catalog",
    "queryProductStandard": "standard",
    "queryProductGradePlateId": "brand",
    "queryProductArrange": "arrange",
    "querySmtLabel": "smtLabel",
    "queryPlaceProduction": "queryPlaceProduction",
    "queryProductLabel": "queryProductLabel",
    "queryReferenceEncap": "queryReferenceEncap",
}
# 排序：立创 querySortBySign 取值
SORT_SIGN = {"price_asc": "1", "price_desc": "2", "stock_desc": "8", "stock_asc": "9", "sales_desc": "6"}

_catalog_cache = {"t": 0.0, "data": None}


def catalog_tree():
    """立创商城目录树：[{id, name, name_en, count, children:[…]}]，缓存 6 小时。"""
    now = time.time()
    if _catalog_cache["data"] is not None and now - _catalog_cache["t"] < 6 * 3600:
        return _catalog_cache["data"]
    data = _json_retry_404(CATALOG_API)
    out = []
    for c in data.get("result") or []:
        if c.get("isForbid") or c.get("forbid"):
            continue
        kids = [{"id": s.get("catalogId"), "name": s.get("catalogName") or s.get("catalogNameEn") or "",
                 "name_en": s.get("catalogNameEn") or "", "count": _to_int(s.get("count"))}
                for s in (c.get("sonList") or []) if not (s.get("isForbid") or s.get("forbid"))]
        out.append({"id": c.get("catalogId"), "name": c.get("catalogName") or c.get("catalogNameEn") or "",
                    "name_en": c.get("catalogNameEn") or "", "count": _to_int(c.get("count")), "children": kids})
    _catalog_cache.update(t=now, data=out)
    return out


def _facets(param_list):
    out = []
    for f in param_list or []:
        key = f.get("parameterCode") or f.get("parameterName")
        values = []
        for raw in f.get("parameterValueList") or []:
            raw = str(raw)
            name, _, val = raw.partition("$")
            values.append({"name": name or raw, "value": val or raw})
        if key and values:
            out.append({"key": key, "title": f.get("parameterName") or key, "values": values})
    return out


def filter_params(catalog=None, selections=None):
    """把界面上的选择 {筛选列key: [值…]} 转成立创接口参数。"""
    params = {}
    if catalog:
        params["catalog"] = str(catalog)
    multi = {}
    attrs = []
    for key, values in (selections or {}).items():
        values = [str(v) for v in (values or []) if str(v) != ""]
        if not values:
            continue
        name = FACET_PARAM.get(key)
        if name:
            multi.setdefault(name, []).extend(values)
        elif key == "smt":
            multi.setdefault("canPaster", []).extend("true" if v == "支持" else "false" for v in values)
        else:  # 参数列（容值、额定电压…）：值@列key
            attrs.extend("%s@%s" % (v, key) for v in values)
    for name, values in multi.items():
        params[name] = "$".join(values)  # 子类目选择覆盖目录树的 catalog，与立创一致
    if attrs:
        params["param"] = "$".join(attrs)
    return params


def _available(url_base, params):
    """立创 /api/eda/param/filter：返回 {列key: [可选值…]}；失败时返回 None（不置灰）。"""
    try:
        data = _json_retry_404(url_base + "?" + urllib.parse.urlencode(params), timeout=20)
    except Exception:  # noqa: BLE001 - 只是置灰提示，失败不影响结果
        return None
    res = data.get("result")
    if not isinstance(res, dict):
        return None
    out = {}
    for key, values in res.items():
        if isinstance(values, list):
            out[key] = [str(v.get("code") or v.get("name")) for v in values
                        if isinstance(v, dict) and v.get("status")]
    return out


def available(catalog, selections):
    """目录浏览时，已选（未应用）条件下各筛选列仍可选的值，用于实时置灰。"""
    fparams = filter_params(catalog, selections)
    if not fparams.get("catalog"):
        return None
    return _available(PARAM_FILTER_API, fparams)


def query(keyword="", page=1, page_size=20, catalog=None, selections=None, sort="",
          in_stock=False, discount=False, price_min="", price_max="", aggs=True):
    """服务端筛选查询。

    有关键字 → 关键字搜索（可叠加目录与筛选）；否则按目录浏览。
    返回 {total, page, page_size, items, facets, available, mode}：
      facets    筛选列（needAggs 的聚合结果，aggs=False 时为 None）
      available 已选条件下仍可选的值 {列key: [值]}；None 表示不置灰
    """
    keyword = (keyword or "").strip()
    page, page_size = max(1, int(page)), max(1, min(100, int(page_size)))
    fparams = filter_params(catalog, selections)
    params = dict(fparams)
    if sort in SORT_SIGN:
        params["querySortBySign"] = SORT_SIGN[sort]
    if in_stock:
        params["stock"] = "true"
    if discount:
        params["isDiscount"] = "true"
    pmin, pmax = str(price_min or "").strip(), str(price_max or "").strip()
    for v in (pmin, pmax):
        if v:
            try:
                float(v)
            except ValueError:
                raise ApiError("价格区间必须是数字")
    if pmin or pmax:
        params["queryBeginPrice"], params["queryEndPrice"] = pmin, pmax
    params.update(currPage=page, pageSize=page_size)
    if aggs:
        params["needAggs"] = "true"

    if keyword:
        if len(keyword) < 2:
            raise ApiError("搜索关键字至少需要 2 个字符")
        mode, base = "search", SEARCH_API
        params["keyword"] = keyword
    elif fparams.get("catalog"):
        mode, base = "list", LIST_API
    else:
        raise ApiError("请在左侧选择目录，或输入至少 2 个字符的关键字")

    available = [None]
    has_sel = any(k != "catalog" for k in fparams) or (catalog and fparams.get("catalog") != str(catalog))
    worker = None
    if aggs and mode == "list" and has_sel:
        # 目录浏览的聚合不随条件收窄，另外向 param/filter 询问哪些值仍然可选（与立创一致）
        def _fetch():
            available[0] = _available(PARAM_FILTER_API, fparams)
        worker = threading.Thread(target=_fetch, daemon=True)
        worker.start()

    data = _json_retry_404(base + "?" + urllib.parse.urlencode(params))
    if data.get("code") not in (None, 0, 200) or data.get("ok") is False:
        if data.get("result") is None:
            raise ApiError(data.get("msg") or data.get("message") or "立创接口返回错误")
    result = data.get("result") or {}
    items = [normalize_product(p) for p in (result.get("productList") or [])]
    facets = _facets(result.get("paramList")) if aggs else None
    if worker:
        worker.join(25)
    elif aggs and mode == "search" and has_sel and facets is not None:
        # 关键字搜索的聚合本身就按已选条件收窄
        available[0] = {f["key"]: [v["value"] for v in f["values"]] for f in facets}
    return {"total": _to_int(result.get("total")), "page": page, "page_size": page_size, "items": items,
            "facets": facets, "available": available[0], "mode": mode}


# ------------------------------------------------------------------------ component

def _looks_like_block(err):
    return isinstance(err, urllib.error.HTTPError) and err.code in (403, 429)


def get_component(code):
    """返回 EasyEDA 标准版 `result` 对象（含 dataStr / packageDetail / subparts）。"""
    code = code.strip().upper()
    cached = _component_cache.get(code)
    if cached is not None:
        return cached
    errors = []
    n = len(COMPONENT_HOSTS)
    for off in range(n):
        idx = (_preferred_host[0] + off) % n
        url = COMPONENT_HOSTS[idx] + COMPONENT_PATH.format(code=urllib.parse.quote(code))
        try:
            data = _json(url)
        except Exception as e:  # noqa: BLE001 - 尝试下一个主机
            errors.append("%s: %s" % (COMPONENT_HOSTS[idx], e))
            continue
        if not data.get("success") or not data.get("result"):
            msg = data.get("message") or "无数据"
            raise ApiError("%s 没有立创EDA器件数据（%s）" % (code, msg))
        _preferred_host[0] = idx
        _component_cache.put(code, data["result"])
        return data["result"]
    raise ApiError("获取 %s 失败: %s" % (code, "; ".join(errors)))


def download_step(uuid):
    cached = _step_cache.get(uuid)
    if cached is not None:
        return cached
    errors = []
    for host in STEP_HOSTS:
        try:
            data = http_get("%s/%s" % (host, uuid), timeout=120, retries=2)
            if data and b"ISO-10303" in data[:200]:
                _step_cache.put(uuid, data)
                return data
            errors.append("%s: 非 STEP 内容" % host)
        except Exception as e:  # noqa: BLE001
            errors.append("%s: %s" % (host, e))
    raise ApiError("下载 3D 模型失败: " + "; ".join(errors))


def fetch_image(url):
    """代理商城图片（只允许立创的图片域名）。返回 (bytes, content_type)。"""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in IMAGE_HOSTS:
        raise ApiError("不允许的图片地址")
    cached = _image_cache.get(url)
    if cached is not None:
        return cached
    data = http_get(url, timeout=20, retries=2)
    ctype = "image/png" if url.lower().endswith(".png") else "image/jpeg"
    _image_cache.put(url, (data, ctype))
    return data, ctype
