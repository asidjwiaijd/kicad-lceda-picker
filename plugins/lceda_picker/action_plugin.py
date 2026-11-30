"""PCB 编辑器 Action 插件：启动选择器服务并在浏览器中打开，支持“放置到 PCB”。"""

import os
import threading
import webbrowser

import pcbnew
import wx

from . import server


def _place_on_board(res):
    """在 GUI 线程中把封装放到当前板子上。返回提示文字。"""
    done = threading.Event()
    out = {}

    def work():
        try:
            fp = pcbnew.FootprintLoad(res["pretty_dir"], res["footprint_name"])
            if fp is None:
                raise RuntimeError("无法加载封装 %s" % res["footprint_name"])
            board = pcbnew.GetBoard()
            fp.SetReference(res.get("prefix", "U") + "?")
            fp.SetValue(res.get("value", ""))
            try:
                fp.SetFPID(pcbnew.LIB_ID(res["footprint"].split(":")[0], res["footprint_name"]))
            except Exception:  # noqa: BLE001
                pass
            bbox = board.GetBoardEdgesBoundingBox()
            pos = bbox.GetCenter() if bbox.GetWidth() > 0 else pcbnew.VECTOR2I(pcbnew.FromMM(100), pcbnew.FromMM(100))
            board.Add(fp)
            fp.SetPosition(pos)
            try:
                fp.SetField("LCSC", res["code"])
            except Exception:  # noqa: BLE001 - 旧版本没有 SetField
                pass
            pcbnew.Refresh()
            out["msg"] = "已放置 %s 到板框中心，请移动到合适位置" % res["footprint"]
        except Exception as e:  # noqa: BLE001
            out["msg"] = "放置失败: %s" % e
        finally:
            done.set()

    wx.CallAfter(work)
    done.wait(30)
    return out.get("msg", "放置超时")


class LcedaPickerAction(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = "立创EDA 器件选择器"
        self.category = "Library"
        self.description = "搜索立创商城器件，自动转换符号/封装/3D 并导入 KiCad"
        self.show_toolbar_button = True
        icon = os.path.join(os.path.dirname(__file__), "icon.png")
        if os.path.exists(icon):
            self.icon_file_name = icon

    def Run(self):
        port = int(os.environ.get("LCEDA_PICKER_PORT", server.DEFAULT_PORT))
        server.PCB_PLACER = _place_on_board
        try:
            srv = server.start(port, background=True)
        except OSError as e:
            wx.MessageBox("无法启动服务（端口 %d）：%s" % (port, e), "立创EDA 器件选择器", wx.ICON_ERROR)
            return
        if srv is None:
            # 服务在其他进程里（联动监视进程 / 手动启动）：让它把端口交给 PCB 编辑器，
            # 这样“放置到PCB”可用；原理图远程符号面板继续由本进程内的服务提供，行为不变。
            srv = server.takeover(port)
        note = "" if srv is not None else "（服务已由其他进程运行，“放置到PCB”不可用；请关闭该进程后重试）"
        webbrowser.open("http://127.0.0.1:%d/" % port)
        if note:
            wx.MessageBox("已在浏览器中打开器件选择器。\n" + note, "立创EDA 器件选择器")
