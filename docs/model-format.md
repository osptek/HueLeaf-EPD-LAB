# 模型包与预测 / Model packages and prediction

## 使用边界 / Scope

`.hlmodel` 是单文件数据包。导入后可根据动作序列预测相对 Lab。它不提供目标色到动作序列的反向求解，也没有向硬件发送波形的入口。模型不会改变图像色表。

A package predicts relative Lab from an ordered sequence. It neither chooses a waveform for a target color nor changes the palette. Inference cannot start a hardware job.

- `temporal-v1` 由公开的[训练器](training.md)生成。它保存回归系数、划分参数和数据摘要。
- `sequence-v1` 是受限的时序张量图，支持通过单独取得的文件导入。程序不附带训练参数。
- The [public trainer](training.en.md) produces `temporal-v1`. The `sequence-v1` runtime evaluates bounded numeric graphs. The application supplies no pretrained weights.

## 文件结构 / File format

| 字节偏移 / Offset | 内容 / Contents |
|---|---|
| 0–7 | 文件标记 / magic `48 4c 4d 44 01 0d 0a 1a` |
| 8–11 | 未压缩的字节数，大端无符号整数 / uncompressed byte count, big endian |
| 12–43 | 未压缩 JSON 的 SHA-256 / raw digest of the uncompressed JSON |
| 44 起 / 44 onward | 单个 zlib 流，解压后为 UTF-8 JSON / one zlib stream containing UTF-8 JSON |

顶层仅有 `schema`、`name` 和 `model`，格式为 `hueleaf.model/1`。压缩包上限 8 MiB，展开上限 12 MiB。拒绝重复字段、非法数值、尾部附加数据、未知算子、前向引用、维度不符和超限计算。导入时先试算，再把安装副本写到当前归档的 `models/`。按整个文件的 SHA-256 识别模型，同一文件重复导入只保留一条记录。

The top level contains only `schema`, `name` and `model`. The schema is `hueleaf.model/1`. The maximums are 8 MiB on disk and 12 MiB after decompression. The loader validates the data and runs an offline smoke test before activating a copy under `models/` in the current archive. The package ID is the full file's SHA-256.

**校验不等于签名，压缩也不保密。** 有文件的人可以读取参数和图结构。请只导入来源可信的文件。移除模型只删除本地安装副本，原文件和已导出文件不受影响。

**The digest is not a signature.** Anyone with the file can inspect its parameters and graph. Only load trusted files. Removing a model removes the installed copy, leaving the original and any exports intact.

## 输入 / Inputs

一次调用接收一条连续序列，含起始、动作和全部保持槽。每次调用从零状态开始，禁止把两段独立输出直接拼成连续预测。动作槽为 `0` 至 `7`，每次 1 至 4096 扫。`area` 是所选矩形的面积占比，0 < area ≤ 1，默认 1。采样中心 `point` 默认 `[118,118]`。模型若声明支持点位，界面只列出这些位置。显色页以单区域方式推演，其他区域视为保持。

Submit the entire history in one call, including holds. Each call starts from zero state. Pass 1 to 4,096 slots, an area fraction in (0, 1] and a sample center. The defaults are 1 and [118, 118]. A model can restrict the supported positions. The predictor assumes a single driven region with all others held.

## MCP

| 工具 / Tool | 用法 / Usage |
|---|---|
| `epd_model_list` | 返回已安装的名称、指纹和当前选择 / list installed models and the active ID |
| `epd_model_import` | 传 `data`（标准 Base64）和可选 `sha256`，校验后启用 / install and activate after validation |
| `epd_model_select` | 传 `id`，空字符串表示停用 / select by ID, empty string disables inference |
| `epd_predict` | 传 `slots`，可选 `id`、`point` 和 `area` / one episode, optionally pin the active model |
| `epd_model_export` | 传 `id`，返回完整模型的 Base64 / exports all parameters |
| `epd_model_remove` | 传 `id` 和 `confirm=true` / remove the installed copy |

先用 `epd_document` 绑定工作区。请勿把他人的模型文件随应用、代码或实验归档再分发。请遵守与提供方约定的条件。

Bind the session with `epd_document` first. Check the provider's distribution terms before sharing a file. The software license does not grant rights to separately acquired models.

[容器校验 / Container](../Engine/model_store.py) · [时序运算 / Graph](../Engine/graph.py) · [训练命令 / CLI](../tools/train.py)
