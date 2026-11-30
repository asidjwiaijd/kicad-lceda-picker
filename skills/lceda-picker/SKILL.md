---
name: lceda-picker
description: Search the LCSC / 嘉立创 (立创商城) parts catalog and import parts into KiCad as symbol + footprint + 3D model, via a CLI. Use when the user wants to find a component by name/value/package, check LCSC price or stock, look up an LCSC "C" number (e.g. C14663), or add a part to a KiCad project/library (立创、嘉立创、LCSC、EasyEDA、立创EDA、导入 KiCad、元件库、封装、选型).
---

# lceda-picker：立创器件搜索与导入 KiCad

命令行工具，不需要启动服务，也不需要 KiCad 在运行。只用 Python 标准库，任意 Python 3.8+ 都能跑。

```
python "D:\Projects\kicad-lceda-picker\plugins\lceda_picker\run_cli.py" <命令> ... --json
```

下文用 `LCEDA` 代表上面这整串命令。**始终加 `--json`**：stdout 只有一个 JSON 对象，
成功 `{"ok": true, ...}`，失败 `{"ok": false, "error": "..."}`。退出码 0 成功 / 1 失败 / 2 参数错误。
如果路径不存在，说明工具没装在这台机器上，告诉用户，不要自己去别处下载转换。

## 标准流程

1. **搜索**：`LCEDA search 100nF 0603 --in-stock --sort price_asc --size 10 --json`
   - 关键字至少 2 个字符，可多词。每项有 `code`（C 编号）、`model`、`brand`、`package`、`stock`、`prices`（阶梯价）、
     `jlc_class`（`Basic Part` 基础库 / `Extended Part` 扩展库，影响 SMT 贴片费）、`datasheet`。
   - **`has_device` 为 false 的不能导入**（没有立创EDA模型），换一个。
2. **确认**（可选但推荐）：`LCEDA info C14663 --pins --json` 看符号单元数、引脚表、焊盘数、有无 3D。
   MCU / FPGA 这类多引脚器件导入前先核对引脚。
3. **导入**：`LCEDA import C14663 C2040 --project <KiCad工程目录> --json`
   - 库写到 `<工程>/LCEDA/`（`LCEDA.kicad_sym`、`LCEDA.pretty`、`LCEDA.3dshapes`），并注册到工程的
     `sym-lib-table` / `fp-lib-table`（路径用 `${KIPRJMOD}`，工程可整体搬走）。**默认用 `--project`**，不碰用户的全局配置。
   - 不加 `--project` 才写全局库并改 KiCad 全局库表，只在用户明确要求时这样做。
   - 返回里每项有 `symbol`（如 `LCEDA:CC0603KRX7R9BB104`）、`footprint`、`model`、`notes`。
4. **汇报**：把 C 编号、型号、封装、库名里的符号引用（`symbol` 字段）告诉用户，**逐条转述 `notes`**。

## 命令速查

| 命令 | 用途 |
|---|---|
| `search 关键字 [--catalog ID] [--filter KEY=VALUE]... [--sort price_asc\|price_desc\|stock_desc\|stock_asc\|sales_desc] [--in-stock] [--discount] [--min-price N] [--max-price N] [--page N] [--size N≤100] [--facets]` | 搜索 |
| `catalog [--search 电容]` | 目录树，拿 `--catalog` 要用的 id |
| `info C编号 [--pins]` | 符号/封装摘要，不写文件 |
| `preview C编号 --out 目录` | 输出符号、封装 SVG（可用来给用户看） |
| `import C编号... [--project DIR] [--dir DIR] [--nickname 库名] [--no-3d] [--no-register]` | 导入 |
| `config [--set key=value]...` | 全局设置：`library_dir` `nickname` `kicad_version` `include_3d` `page_size` |
| `status` | 版本、配置 |

### 缩小范围（服务端筛选）

关键字太泛时：先 `catalog --search 电容` 取目录 id，再 `search --catalog 313 --facets --json`，
从返回的 `facets` 里挑 `key` 和 `values[].value`，用 `--filter key=value` 筛选。
同 key 重复多次为“或”，不同 key 为“且”。例：`--filter queryProductStandard=0402 --filter queryProductGradePlateId=<品牌值>`。
关键字搜索时立创只返回类目/封装/品牌等少数筛选列；容值、电压等参数列只在按目录浏览时有。

## 注意事项

- **导入会改文件。** 写库文件、改库表（库表先备份为 `*.bak-lceda`）。同一个 C 编号重复导入会替换库里原来的符号，
  所以手动改过符号的话先告诉用户。用户没指明工程目录时，先问，不要猜。
- **KiCad 正在打开该工程时**，库表改动要重新打开工程或重载库表才会出现。提醒用户。
- **一次导入多个**：单个失败不影响其余，退出码为 1；看每项的 `ok` 和 `error`，只重试失败的。
- **`notes` 不要忽略**：如“3D 模型偏离焊盘”“符号中没有引脚数据”“封装中没有焊盘数据”表示转换结果需要人工检查，
  必须告诉用户，不要说“导入成功”就结束。
- **不要凭记忆选型号。** 价格、库存、基础库/扩展库都以 `search` 的实时结果为准，并说明查询时间点。
- 结果是器件的**符号和封装**，不保证电气参数正确；放进设计前让用户核对数据手册（`datasheet` / `pdf` 字段有链接）。
- 网络错误（`网络错误: ...`）是暂时的就重试一次；立创接口没有公开文档，持续报错说明接口可能改版，告诉用户而不是反复重试。
- 数据来自嘉立创EDA 官方库，版权归其所有。
