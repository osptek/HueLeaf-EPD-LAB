# HueLeaf EPD Lab Community 2.0

简体中文 · [English](README.en.md)　|　[MIT](LICENSE) · [许可范围](NOTICE.md)

HueLeaf EPD Lab 是面向 HueLeaf 系列开发者的 Windows 工作台。目前经过我们内部迭代，正式推送版本为V2.0.0。本工具从减少人力劳动的角度进行设计，原生搭配一套MCP工具，你可以很方便的接入自己的agent进行使用。社区版适配 240 × 240 E6 彩色电子纸。你可以编辑分区波形，编排多轨动作，编译 DW1 和 DW2，测量自己拍摄的屏幕照片。桌面程序与 MCP 共用一个本地工程。

**第一次使用不需要开发板。** 从“工作台”打开示例，编译后选择“离线运行”。程序会保存一份记录。离线记录只说明执行包生成成功，不表示墨水屏已经显色。

**配套固件为 [HueLeaf CE H2 2.0.0-ce.1](docs/firmware.md)。** 仓库包含桌面端、MCP 和 ESP32-H2 固件源码。应用 BIN 可按配套固件文档单独构建。匹配的 1.54 英寸 E6 支持原生六色全刷和用户编写的 DW1、DW2 动作。六色快刷和两档 48 色可离线制图与导出，需另配驱动才能上屏。

![社区版工作台，三个分区全部保持](docs/images/workbench.png)

## 模型获取与训练

**如需我本人训练好的模型，请发送邮件到：wardhard29@gmail.com  说明你的研究方向、用途、并简单介绍一下你的工程。**

社区版只提供工具。安装时模型库为空，默认分组、多轨和动画都使用保持动作。没有内置换色序列、实测色表或预训练权重。

收到 OR-3 模型整合包后，在“模型管理”点“导入模型”，选择一个 `.hlmodel` 文件。程序会校验文件、试算并启用模型，不用解压或手动复制权重。打开“显色预测”输入动作槽序列，查看相对白底的逐扫 Lab。导入和预测都不会驱屏。

[模型包](docs/model-format.md) 只携带数据。校验文件不能证明来源，请核对发送方提供的摘要。

你也可以[用自己的 CSV 训练模型](docs/training.md)。在“训练模型”点“生成示例”，填写模型名，点击“开始训练”。使用自己的数据时点“导入 CSV”或[从运行记录提取](docs/dataset.md)。查看留出误差，导出模型和报告。示例 CSV 是合成数据。公开训练器提供时序回归基线，无法复现作者模型的训练过程。作者模型单独提供，使用条件随交付约定。

## 先跑一次离线实验

拿到 Windows x64 便携包后，完整解压，运行 `HueLeaf EPD Lab Community.exe`。保留同目录的 DLL、`Engine` 和 `shared`。使用源码请先看[构建步骤](#从源码构建)。

1. 选择“打开”，载入 [merge-hold.json](examples/merge-hold.json)。这是两组保持动作。打开时程序会在当前工作区生成修订。
2. 回到“工作台”，切换 A、B 两组。每组总宽度 16 t，每扫 2 t，两组并行。
3. 点击“编译检查”。应看到 **8 扫**。选择“离线运行”，在“运行记录”查看“已编译”。
4. 进入“成果展示”，导出当前波形。ZIP 内有工程、分包计划和 DW 文件。

保持示例供离线检查。实板运行可能包含固件的白底准备和供电操作。

`t` 表示逻辑时间单位。波形编辑里的电平码 `0` 和动作表里的槽号 `3` 都表示保持。原生静图的图像码 `3` 表示红色。

## 功能范围

| 入口 | 可以做什么 | 数据来源 |
|---|---|---|
| 波形编辑、参数扫描 | 改电平和相位宽度，设补偿段，比较分组和像素动作 | 当前工程和自定义参数 |
| 多轨编排、动画编排 | 编辑动作表、矩形和像素位面，预演和导出分包 | 自备素材和动作轨。内置轨只保持，禁止下发预演 |
| 外部求解 | 导出请求，检查候选，保存为新修订 | 你在程序外运行的算法 |
| 模型管理、训练模型、显色预测 | 导入、训练和切换模型，推演逐扫颜色 | 自备 `.hlmodel` 文件或 CSV。默认无模型 |
| 图像色表 | 四档均能制图、编译、导出。社区 H2 直接执行六色全刷 | 采用数学示意色，可分别导入用户色表 |
| 光学采集 | 从照片选取四角、白参照和区域，计算相对 Lab | 本机照片。视频和 USB 后摄需要可选组件 |
| 运行记录、成果展示、历史归档 | 查回执，查看成果，恢复修订，提取自备模板 | 所选本地目录 |

编辑、编译和实板控制无需模型。程序不会自动注册 MCP、连接串口或开启后摄。

## 从源码构建

准备 Windows x64、.NET 8 SDK（含 WPF）和 64 位 CPython 3.11 或 3.12。在源码根目录打开 PowerShell。以下命令以 Python 3.12 为例。

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -I -B -X utf8 tools/build.py
& ".\artifacts\win-x64\HueLeaf EPD Lab Community.exe"
```

开发构建把所用解释器位置写在 `Engine/python.path`，请保留虚拟环境。若要换一台电脑运行，使用下列命令生成便携目录。每次构建选择新的空目录。构建脚本不下载依赖。

```powershell
& $py -I -B -X utf8 tools/build.py --portable --out artifacts/portable
```

便携目录包含本机 .NET 8 桌面运行时、CPython、NumPy、Pillow 和 pySerial。可选的 PyAV、ADB 和 scrcpy-server 需另行准备。图片导入、色表和本地测量不依赖手机。可选组件的路径及版本见[媒体说明](docs/media.md)。

## 色表与编码

四档均不附实测 RGB。6 色默认使用黑、白、黄、红、蓝和绿的理想值。48 色默认采用 4 × 3 × 4 的 RGB 网格，码值为 0 至 47。可从 0 至 63 中自选 48 个不同的原码并填入自己的 RGB，分别导入全刷和快刷档。每个像素仍占 6 位，导出时保留原码。示意图只能检查编码，不能判断屏幕实际颜色。

| 档位 | 模式 | format | 每幅长度 |
|---|---|---|---|
| 6 色全刷 | `e6n4` | 2 | 28,800 B |
| 6 色快刷 | `e6f4` | 9 | 28,800 B |
| 48 色全刷 | `e6q6` | 13 | 43,200 B |
| 48 色快刷 | `e6f6` | 3 | 43,200 B |

[48 色全刷示意](Engine/palettes/e6q6.json) · [48 色快刷示意](Engine/palettes/e6f6.json) · [6 色全刷](Engine/palettes/e6n4.json) · [6 色快刷](Engine/palettes/e6f4.json)

## 接入自己的求解器

便携包用户在解压目录先执行 `$py = ".\Engine\python\python.exe"`。在“外部求解”导出 `request.json`。运行以下命令时将路径换成实际文件名。使用“选择文件”导入生成的候选。检查编译结果后点击“保存为新修订”。

```powershell
& $py examples/solver.py request.json candidate.json
```

示例只合并相邻同电平的相位，保持每个时间单位的电平不变。程序只接收 JSON，不会代你运行第三方代码。保存候选不会驱屏。详见[交换格式与字段](docs/solver.md)。

## 接入 MCP

社区版提供 59 个 MCP 工具。详见[工具清单](docs/mcp.md)。从“设置”复制当前安装位置的命令或配置 JSON。也可以在开发构建目录所在的源码根目录自行注册。

```powershell
codex mcp add hueleaf-epd-community -- (Resolve-Path ".\artifacts\win-x64\HueLeaf.Community.MCP.exe").Path
```

注册名为 `hueleaf-epd-community`，使用标准输入输出。若客户端已有同名注册，请先检查命令路径。仅使用桌面程序时不需要注册。

| 任务 | 调用顺序 |
|---|---|
| 检查连接和修订 | `epd_status`、`epd_storage`、`epd_document` |
| 离线编译 | 用当前 `rev` 调用 `epd_plan`，传 `kind="groups"`，省略 `serial` |
| 保存离线结果 | 调用 `epd_run`，传同一 `rev`、`kind="groups"` 和 `mode="offline"`，再查 `epd_history`、`epd_result` |
| 训练与推理 | `epd_training_sample`、`epd_training_dataset`、`epd_model_train`、`epd_model_import`、`epd_model_list`、`epd_predict` |
| 外部求解 | `epd_solver_request`、`epd_solver_check`、`epd_solver_apply` |
| 目录与导出 | `epd_results`、`epd_export_result`、`epd_set_storage` |

修改工程前先读取 `epd_document`。另一客户端已写入新修订时，保留自己的修改，重新读取后再合并。桌面端按 F5 重载。切换目录后即使修订号相同，原会话也要重新读工程。

## 接入硬件

在“设备”里选择原生 USB 串口。程序核对 HLUT/1 能力、固件版本和 ELF 指纹。当前识别 `2.0.0-ce.1` 及兼容的 `1.1.1`、`1.1.1-grid.1` 构建。序列号只标识本次连接。自行编译后先核对硬件与构建指纹。

实板执行分两步。先用当前修订和完整设备标识预检，再核对目标、指纹和采集设置。**取得用户明确确认后**，才能用同一组参数、`wireSha256` 和一次性 `confirmToken` 执行。断线后先核对回执，避免重复发送。详情见[设备协议](docs/hardware.md)。

配套工程位于 `firmware/companion/`。每批波形先用屏控内置 OTP 刷白，分段续传只预白一次。控制器在 RAM 中使用本次提交的逻辑电平。仓库不提供已提取的 LUT、预设换色动作或 BOOT 轮播。`firmware/idf/` 是单独的验包器，不能驱屏。详见[接线、构建和验收](docs/firmware.md)。

## 数据与隔离

默认工作区是 `%LOCALAPPDATA%\Osptek\HueLeafEPDCommunity`。可在启动前设置 `HUELEAF_CE_HOME`，桌面程序与 MCP 应使用同一值。

- **成果目录**默认为 `Results`，保存导出文件、`assets/` 素材和 `palettes/` 用户色表。
- **归档目录**默认为 `Archive`，保存 `runs/`、`versions/`、`models/` 和待核回执。第一次选择请使用空目录。

在“设置”里分别指定两个互不包含的本地目录。先结束任务、断开设备并核对未完成的回执。切换目录不迁移旧文件。社区版不自动读取已有的其他版本工作区。

导出工程和实验时先检查文件内容。名称、相机配置、设备标识和回执可能属于个人数据。不要把自己的工作区直接加入源码包。

## 验证和许可

在源码根目录运行。测试只使用临时目录、合成素材和模拟回执。

```powershell
& $py -I -B -X utf8 -m unittest discover -s tests -p "test_*.py"
& $py -I -B -X utf8 tools/verify.py artifacts/win-x64
```

程序、自有协议文档、社区固件源码、训练工具、测试和入门示例使用 [MIT](LICENSE)。另附的实验讲义与记录模板使用 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans)，不参与构建。第三方组件沿用各自许可，详见 [NOTICE.md](NOTICE.md)。
