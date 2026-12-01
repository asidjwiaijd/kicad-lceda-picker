# KiCad 立创EDA 器件选择器 (kicad-lceda-picker)

在 KiCad 里像立创EDA“器件/复用模块”对话框一样搜索立创商城器件（价格、库存、图片、数据手册），
点“放置”即可把 **符号 + 封装 + 3D 模型** 自动转换并导入 KiCad，封装与 3D 关联自动处理。

思路参考 [ref42/npnp](https://github.com/ref42/npnp) 与 [ref42/seex](https://github.com/ref42/seex)
（立创接口、EasyEDA 图元解析、3D 模型摆放校正），本项目用纯 Python 重写，没有复制它们的代码。

## 功能

- 立创风格选择界面：左侧商城目录树、关键字/C 编号搜索、分页；
  卡片显示商品图、型号、封装、编号、品牌、阶梯价、商城库存、数据手册与商城链接。
- **服务端筛选**（与立创EDA专业版“器件”对话框同一组接口，筛选条件作为请求参数交给立创服务器）：
  - 筛选列随目录/关键字变化：类目、品牌、品牌归属地、封装/规格、容值/阻值/电压等参数、商品标签、包装、嘉立创SMT 基础库/扩展库；
    每列可输入文字过滤，可多选（同列为“或”，不同列为“且”）；
  - 选中后显示为标签，点 **应用筛选** 生效（双击某个值则立即应用）；目录浏览时会实时把与已选条件冲突的值置灰；
  - 排序：价格 ↑/↓、库存 ↓/↑、销量 ↓；单价区间；现货（最快 4 小时发货）；折扣；
  - “筛选结果”是服务器返回的总数，翻页在服务器筛选后的结果中进行。
  - 搜索框在全部目录中搜索；之后可点左侧目录或“类目”列缩小范围。
- 符号/封装预览（点型号或图片）：滚轮缩放（以鼠标位置为中心）、拖动平移、双击或 ⤢ 适应窗口；
  拖动预览面板左边缘调整宽度，拖动预览与信息区之间的分隔条调整高度，尺寸会被记住（双击分隔条恢复默认）。
- 深色模式：默认跟随 KiCad“偏好设置 → 外观 → 主题”（浅色/深色/跟随系统），
  右上角 ◐/☀/☾ 按钮可手动切换并记住选择。
- “数据手册”“商城页面”等链接由本地服务交给**系统默认浏览器**打开，不会把 KiCad 面板里的选择器页面替换掉。
- 转换：
  - 符号：多 part 器件 → KiCad 多单元；引脚方向由引脚线计算，自动对齐到 100mil 栅格；
    引脚类型、反相/时钟标记、位号前缀、Value、Footprint、Datasheet、LCSC、制造商、MPN 等属性。
  - 封装：SMD/通孔/非金属化孔/槽孔/异形焊盘、丝印/装配层/外形、自动生成 F.CrtYd 占位框。
  - 3D：下载 STEP，读取模型包围盒，按 EasyEDA 的 `c_origin / z / c_rotation` 计算 KiCad 偏移与旋转，
    修正“模型不在原点”“模型沉入板子”“模型偏离焊盘”等问题（移植自 npnp `step_place` 的思路）。
- **联动启动**：安装后登录系统时常驻一个轻量监视进程（不占端口），检测到 KiCad 启动就立即启动服务，
  KiCad 全部关闭 10 秒后自动停止服务；打开原理图的“远程符号”面板时服务已经就绪，不用再手动双击启动器。
- 三种使用方式：
  1. **KiCad 10 原理图编辑器**（推荐）：选择器显示在“远程符号”停靠面板里，点“放置”后 KiCad
     自动保存库、注册库表、关联封装并进入放置状态，鼠标点一下就放到原理图上。
  2. **PCB 编辑器**：工具栏按钮打开选择器，可“放置到PCB”或“导入到库”。
  3. **浏览器 / KiCad 7–9**：在浏览器里打开选择器，“导入到库”写入本地库并注册到 KiCad 全局库表。

## 安装

需要 KiCad 7 以上；KiCad 10 才有原理图“远程符号”面板。只用 Python 标准库，无需 pip。

1. **先关闭 KiCad**（安装程序要写入 KiCad 配置 `eeschema.json`，KiCad 退出时会覆盖它）。
2. 用 KiCad 自带的 Python 运行安装脚本（路径按你的安装位置修改）：

   ```bash
   "C:\Program Files\KiCad\10.0\bin\python.exe" install.py
   ```

   - 插件复制到 `文档\KiCad\10.0\scripting\plugins\lceda_picker`
   - 在 KiCad 10 中注册远程符号数据源 `http://127.0.0.1:47321`（原文件备份为 `eeschema.json.bak-lceda`）
   - 在插件目录生成手动启动器 `启动立创选择器服务.vbs`
   - 设置**联动启动**（默认）：在“启动”文件夹放入 `KiCad-LCEDA-Picker.vbs`，并立即在后台运行监视进程，
     服务跟随 KiCad 启停，不需要注销或重启
   - `--autostart always` 登录后一直运行服务；`--autostart off` 不自动启动（需要时双击启动器）
   - `--no-register` 不修改 KiCad 配置；`--uninstall` 卸载（同时停止监视进程、删除启动项）
   - 重新运行安装脚本即可升级：会先停止旧的监视进程/服务，装好后按新代码重新启动

3. 打开 KiCad 即可使用。日志在 `~/.lceda_picker.log`（含 `[联动]` 的行是监视进程的记录）。

不想跑安装脚本也可以手动：把 `plugins/lceda_picker` 复制到上面的 plugins 目录，运行
`python -m lceda_picker`（在 `plugins` 目录下；加 `--follow-kicad` 为联动模式，`--stop-watcher` 停止联动监视进程），
再在远程符号面板的 ⚙ 中添加 `http://127.0.0.1:47321`。
注意：没有任何数据源时 KiCad 会禁用“远程符号”菜单，所以第一次最好用安装脚本注册。

## 使用

### KiCad 10 原理图编辑器

1. 联动启动时打开 KiCad 服务就会启动（浏览器打开 <http://127.0.0.1:47321/> 能看到界面即可确认）。
2. 原理图编辑器 → **视图 → 面板 → 远程符号**，面板顶部选择“立创EDA (LCEDA)”。
   右上角显示“KiCad 10.x 已连接”。
3. 搜索器件，点 **放置**：符号、封装、3D 一起导入，鼠标上会挂着这个符号，点击放置。
   **下载** 只入库不放置。

库的保存位置和名称由 KiCad 决定（面板 ⚙ 中可改）：默认保存在
`${KIPRJMOD}/RemoteLibrary`，符号库 `remote_lceda`、封装库 `remote_lceda`、3D 在 `remote_3d/`，
并加入**工程**库表（勾选“添加到全局库表”则加入全局表）。

### PCB 编辑器

工具栏的 **LC** 按钮（或 工具 → 外部插件 → 立创EDA 器件选择器）会在浏览器中打开选择器，
此时卡片上有 **放置到PCB**：导入到本地库后把封装放到板框中心。
如果服务已由联动监视进程运行，点按钮时 PCB 编辑器会自动接管端口（面板不受影响）；KiCad 退出后监视进程再接手。

### 浏览器（KiCad 7–9 或不想用面板时）

`python -m lceda_picker --open`，点 **导入到库**：写入设置中的库目录
（默认 `文档\KiCad\LCEDA\LCEDA.kicad_sym / LCEDA.pretty / LCEDA.3dshapes`），
并注册到 KiCad 全局库表 `LCEDA`。第一次注册后需要重启 KiCad，之后新导入的器件会自动出现。

### 命令行（脚本 / AI agent）

不需要启动本地服务，也不需要 KiCad 在运行；`--json` 时 stdout 只有一个 JSON 对象
（成功 `{"ok": true, ...}`，失败 `{"ok": false, "error": "..."}`），退出码 0 成功 / 1 失败 / 2 参数错误。

```bash
# 在 plugins 目录下，或直接运行 plugins/lceda_picker/run_cli.py（不依赖 PYTHONPATH）
python -m lceda_picker search 100nF 0603 --in-stock --sort price_asc --json   # 搜索：价格、库存、has_device
python -m lceda_picker search --catalog 313 --facets --json                   # 按目录浏览，并返回可用筛选列
python -m lceda_picker search 电阻 --filter queryProductStandard=0402 --json  # 服务端筛选（key/value 取自 --facets）
python -m lceda_picker catalog --search 电容 --json                           # 查目录 id
python -m lceda_picker info C14663 --pins --json                              # 符号/封装摘要与引脚表，不写文件
python -m lceda_picker preview C14663 --out ./preview                         # 符号/封装 SVG
python -m lceda_picker import C14663 C2040 --project D:/myboard --json        # 导入到工程并注册工程库表
python -m lceda_picker import C14663 --json                                   # 导入到全局库（配置里的 library_dir）
python -m lceda_picker config --set library_dir=D:/lib --set nickname=LCEDA
```

- `import --project DIR`：库写到 `DIR/LCEDA`（`LCEDA.kicad_sym / .pretty / .3dshapes`），并在 `DIR/sym-lib-table`、
  `DIR/fp-lib-table` 注册，路径用 `${KIPRJMOD}`，工程可整体搬走。不加 `--project` 则写入全局库并注册到 KiCad 全局库表。
- `--no-register` 只写库文件；`--no-3d` 不下载 3D。同一个 C 编号重复导入会替换原符号。
- 导入多个器件时单个失败不影响其余；结果里每项有 `ok` / `error` / `notes`（如“3D 模型偏离焊盘”），agent 应检查 `notes`。
- 搜索结果的 `has_device` 为 false 的器件没有立创EDA模型，不能导入。

## 文件结构

```
plugins/lceda_picker/
  __init__.py        PCB 编辑器 Action 插件注册
  action_plugin.py   PCB 编辑器入口（放置到 PCB）
  server.py          本地 HTTP 服务：KiCad 远程数据源元数据、网页、API
  cli.py / run_cli.py 命令行接口（search/catalog/info/preview/import/config/status）
  watcher.py         联动启动：监视 KiCad 进程，自动启停服务
  api.py             立创商城搜索 / EasyEDA 器件数据 / STEP 下载
  easyeda.py         EasyEDA dataStr 图元解析
  svgpath.py         SVG 路径与圆弧解析
  kicad_export.py    生成 .kicad_sym / .kicad_mod
  step3d.py          STEP 包围盒与 3D 摆放计算
  library.py         本地库写入、库表注册、KiCad 配置读写
  preview.py         预览 SVG
  web/               选择器界面
  run_server.pyw     无窗口启动服务
install.py           安装脚本
```

## 已知限制

- **多页（多单元）器件**：所有页都会导入库中（如 EP4CE10 的 13 页 → 单元 A–M），但 KiCad 的远程面板放置
  只会放第 1 页（KiCad 源码中远程放置走 `placeOneOnly`，协议也没有单元参数）。其余页请：
  放下后右键该符号 → **符号单元 → 放置单元 B/C/…**；或按 **A** 打开“添加符号”，选中该器件并勾选
  **放置所有单元**。放置多页器件后选择器会弹出这段提示。

- 3D 模型上的立创 Logo 没有去除（npnp/seex 会重建模型去 Logo，这部分没有移植）。
- 关键字搜索时立创只返回类目/封装/品牌/包装/SMT 几个筛选列；容值、电压等参数列只在按目录浏览时提供
  （先点左侧目录，再用参数列筛选）。
- 少数商品没有立创EDA器件模型，卡片上会标“无器件模型”，不能导入；立创接口没有按此筛选的参数。
- 筛选接口是立创EDA专业版内部使用的，没有公开文档，立创改版后可能需要跟着调整。
- KiCad 10 远程面板要求服务在后台运行（默认由联动启动负责）。KiCad 没有在启动时运行插件的接口，
  所以联动是靠后台监视 KiCad 进程（每秒一次，约 30 MB 内存）实现的；若不想常驻，用 `--autostart off` 并手动启动。
- 联动自动启动目前支持 Windows（“启动”文件夹）和 Linux（`~/.config/autostart`）；macOS 需手动把
  `run_server.pyw --follow-kicad` 加入登录项。
- 少数 EasyEDA 数据不规范的器件（缺引脚、异常坐标）转换后请人工检查；界面会提示 3D 偏离等问题。

## 版权说明

器件数据（参数、原理图符号、PCB 封装、3D 模型）来自 **嘉立创EDA/EasyEDA 官方库**
（<https://lceda.cn/>，<https://easyeda.com>），版权归嘉立创EDA所有；导出的符号与封装中保留了来源信息
（符号 `Source` 属性、封装 descr）。请遵守其使用条款。

## 许可证

本项目以 **GNU GPL v3.0** 发布，见 [LICENSE](LICENSE)。
器件数据的版权仍归嘉立创EDA 所有（见上节）。
