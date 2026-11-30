"""立创 C 编号 -> KiCad 符号 / 封装 / 3D 的完整转换流程。"""

from . import api, easyeda, kicad_export


class Converted:
    def __init__(self):
        self.info = None
        self.symbol_name = ""
        self.footprint_name = ""
        self.step_name = ""
        self.step_data = None
        self.footprint_text = ""
        self.units = None
        self.fp = None
        self.notes = []

    def symbol_block(self, footprint_ref, lib_nickname=None):
        return kicad_export.build_symbol(self.info, self.units, self.symbol_name, footprint_ref, lib_nickname)

    def symbol_library(self, footprint_ref):
        return kicad_export.symbol_library_text([self.symbol_block(footprint_ref)])


def convert(code, model_path_for=None, want_3d=True, result=None):
    """转换一个器件。

    model_path_for(step_file_name) -> 写进封装 (model ...) 的路径；为 None 时不写 3D。
    result: 可选，已获取的 EasyEDA 数据（测试用）。
    """
    code = code.strip().upper()
    if result is None:
        result = api.get_component(code)
    c = Converted()
    c.info = easyeda.component_info(result, code)
    c.units = easyeda.symbol_units(result)
    c.fp = easyeda.parse_footprint(result)
    c.symbol_name = kicad_export.sanitize_name(c.info["title"], code)
    c.footprint_name = kicad_export.sanitize_name(c.fp["title"] or c.info["package"], code + "_FP")

    model = c.fp.get("model")
    model_path = None
    if want_3d and model and model_path_for:
        c.step_name = kicad_export.sanitize_name(model["title"], "model") + ".step"
        try:
            c.step_data = api.download_step(model["uuid"])
            model_path = model_path_for(c.step_name)
        except Exception as e:  # noqa: BLE001 - 3D 失败不影响符号/封装
            c.notes.append("3D 模型下载失败: %s" % e)
            c.step_name = ""
    elif want_3d and not model:
        c.notes.append("该封装没有 3D 模型")
    c.footprint_text, notes = kicad_export.build_footprint(c.info, c.fp, c.footprint_name, model_path, c.step_data)
    c.notes += notes
    if not c.fp["pads"]:
        c.notes.append("封装中没有焊盘数据")
    if not any(u[0]["pins"] for u in c.units):
        c.notes.append("符号中没有引脚数据")
    return c
