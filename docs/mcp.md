# MCP 工具清单 / MCP tool reference

[简体中文](../README.md) · [English](../README.en.md)

使用本地标准输入输出。连接后调用 `tools/list` 获取当前构建的参数约束。下表列出 59 个工具的必填参数。可选参数、枚举和值域见运行时返回的 JSON Schema。

Use stdio and inspect `tools/list` for the complete input schemas. The tables list required arguments. Call `epd_document` in the same session before making changes. Never retry a hardware operation automatically after a lost connection.

## 离线示例 / Offline example

1. 先读 `epd_document`。以下示例假定首次启动、`rev=0`。请换成当前修订号。
2. 发送 `epd_plan`，核对分区和扫数。离线编译不要提供 `serial`。
3. 确认本次需要保存记录，再用 `epd_run` 的 `offline` 模式。等待 `epd_status.active=false`，然后用返回的运行编号查 `epd_result`。

Read the revision, check the plan, then archive an offline run. Replace the example revision with your own. Each line below represents one `tools/call` parameter object, not a complete JSON-RPC envelope.

```json
{"name":"epd_document","arguments":{}}
```

```json
{"name":"epd_plan","arguments":{"kind":"groups","rev":0}}
```

```json
{"name":"epd_run","arguments":{"kind":"groups","rev":0,"mode":"offline"}}
```

## 操作边界 / Operational boundaries

- 目录切换、移除模型、导入候选和实板执行是不同操作。先解释具体影响，再取得对应确认。实板预检和执行须由同一来源发起，确认令牌仅用一次。
- `epd_model_export` 会返回可还原的模型参数。`epd_training_dataset` 会返回观测数据。不要在没有授权时将内容发给外部客户端。MCP 传文件时使用标准 Base64，数值模型超过客户端消息上限时改用桌面按钮。
- A model export contains the parameters. A dataset export contains measurements. Keep them local unless sharing has been authorized. The binary tools use standard Base64. For large inputs use the desktop file picker.
- A plan is not permission to run a device. Obtain explicit approval for that operation and use the same connection, revision, payload, fingerprint and single-use confirmation. Use `epd_stop` to request a controlled stop, then read the receipt.

## 工作区 / Workspace

| 工具 / Tool | 必填参数 / Required | 用途 |
|---|---|---|
| `epd_status` | — | 当前工程、任务、端口、内存及日志。不会自动连接。 |
| `epd_document` | — | 读取当前工程及修订号 rev。相位为 [电平码, 宽度]，0 表示保持。 |
| `epd_save` | `rev`, `key`, `value` | 按修订号保存波形组、多轨工程或相机设置。相机显式提交四角与 desktopCalibrated=true 时才启用联动采集。 |
| `epd_patch` | `rev` | 修改工程参数或单组电平。group 从 0 起，单段宽度 1–83。 |
| `epd_versions` | — | 读取工程历史修订列表。 |
| `epd_restore` | `rev`, `id` | 从指定历史版本新建修订，不删除旧档。 |
| `epd_storage` | — | 当前成果与归档目录。 |
| `epd_set_storage` | `confirm` | 指定成果或历史归档绝对目录。用户确认后传 confirm=true，不迁移旧文件。 |

## 波形编译 / Compilation

| 工具 / Tool | 必填参数 / Required | 用途 |
|---|---|---|
| `epd_sweep` | `group`, `phase`, `values` | 批量变更相位宽度。group 和 phase 从 0 起。balance 为补偿相位。apply=true 且修订匹配才保存。 |
| `epd_point` | `x`, `y` | 按坐标检查已保存波形组的逐扫动作。批次索引从 0 起。 |
| `epd_matrix` | `rev` | 将当前多轨工程指定动作表展开为 8×8 分组对照，创建修订。 |
| `epd_profiles` | — | 查看动画槽号与模板。预演模板不能下发。 |
| `epd_resolve_profile` | — | 校验自定义动作和调度规则。 |
| `epd_motion_build` | — | 编译素材或内置图案。未指定活动轨时只生成保持预演。 |
| `epd_plan` | — | 离线编译不传 serial。实板预检要传完整序列号、rev、类型与载荷参数。核对设备与指纹后再确认本次执行。 |
| `epd_run` | `rev`, `mode`, `kind` | offline 只归档。hardware 必须先预检，经用户明确确认后，传入完整原参数、wireSha256 与一次性 confirmToken。 |
| `epd_stop` | — | 在保护边界请求停止。请查询 status 确认实际结果。 |

## 设备与回执 / Devices and receipts

| 工具 / Tool | 必填参数 / Required | 用途 |
|---|---|---|
| `epd_ports` | — | 仅列出 ESP32 USB 候选串口，不握手、不启动 ADB。 |
| `epd_devices` | — | 列举本机 ESP32 和 USB ADB 手机。只看串口请使用 epd_ports。 |
| `epd_connect` | `port` | 握手并占用选定的 E6 USB 端口，不驱屏。 |
| `epd_probe` | — | 读取当前设备的空闲状态和堆、DMA 与任务栈水位。 |
| `epd_sleep_image` | — | 结束静图前态，确认休眠。 |
| `epd_disconnect` | — | 释放空闲设备的端口。 |
| `epd_pending` | — | 查看等待核对的设备回执。 |
| `epd_reconcile` | `runId` | 从本地原始记录验证执行回执。仅对用户确认无法恢复的回执，用完整 serial 和 unknown 登记缺失，不重复下发。 |

## 图片与采集 / Images and capture

| 工具 / Tool | 必填参数 / Required | 用途 |
|---|---|---|
| `epd_palette_catalog` | — | 查看原生六色、48 色的全刷与快刷模式，以及用户色表状态。 |
| `epd_palette_table` | `mode` | 读取指定模式的色表。 |
| `epd_palette_set` | `mode`, `rows` | 新建用户色表。原生六色使用标准码，48 色可从 0–63 选择 48 个不同的原码，rows 含 code 与 rgb，不覆盖同名文件。 |
| `epd_palette_pick` | `mode`, `rgb` | 按 RGB 查找可用色码。 |
| `epd_palette_build` | `mode`, `type` | 编译校色板、已上传图片或原始静图 BIN。每档仅一页，repeat=0 首拍或 1 换位。返回 token 供 imageToken 使用。 |
| `epd_camera` | `action` | 操作已授权手机后摄，preview/capture 返回图片名。 |
| `epd_measure` | `file` | 使用当前保存的四角或本次 corners 测量相对白底的 Lab，结果保存到素材目录。 |
| `epd_palette` | `file`, `regions` | 用六个具名色块生成实测参照表。 |

## 运行与文件 / Runs and files

| 工具 / Tool | 必填参数 / Required | 用途 |
|---|---|---|
| `epd_history` | — | 读取当前归档的运行记录与评分。 |
| `epd_result` | `id` | 读取指定场次的时序、回执和测量数据。 |
| `epd_load_run` | `rev`, `id` | 从波形组或多轨场次提取新的工程修订。 |
| `epd_library` | — | 检索成果目录中的可选 catalog.zip 模板库。 |
| `epd_record` | `id` | 查看模板库中指定的记录。 |
| `epd_snapshot` | `id` | 预览模板动作位面。segment 从 0 起，scan 从 1 起。颜色仅表示槽号。 |
| `epd_open_record` | `id`, `rev` | 复制可编辑模板到多轨工程，创建修订，不下发。 |
| `epd_results` | — | 浏览成果目录。 |
| `epd_export_result` | `kind` | 将 groups、advanced、movie、image-令牌或运行 ID 导出至成果目录。 |
| `epd_upload` | `ext`, `data` | 导入本地图片、视频或静图 BIN。ext 为无点后缀，data 为 Base64。 |
| `epd_asset` | `name` | 读取成果目录中的已导入素材，以 Base64 返回。 |
| `epd_download` | `kind` | 导出 groups、advanced、movie、image-令牌、lib-档案号或实验 ID。返回文件名与 Base64。 |
| `epd_evidence` | `run`, `batch`, `frame` | 读本机实验的一帧 JPEG，以 Base64 返回。batch 从 1 起，frame 使用原帧编号。 |

## 训练与模型 / Training and inference

| 工具 / Tool | 必填参数 / Required | 用途 |
|---|---|---|
| `epd_training_sample` | — | 生成用于验证训练流程的合成 CSV，非实拍。 |
| `epd_training_dataset` | `runIds` | 从已授权的分组实拍档案中提取逐扫 CSV。返回只包含电平、测量值和必要标志。 |
| `epd_model_train` | `data`, `name` | 使用本地 CSV 训练时序基线，按完整槽序列分组留出。保存并启用新模型。 |
| `epd_model_evaluate` | `data`, `id` | 复测时序基线，原文件只计留出组，新文件不得包含训练轨迹。 |
| `epd_model_list` | — | 当前归档的模型清单、活动 ID、采样点与文件大小。只返回元数据。 |
| `epd_model_import` | `data` | 校验 .hlmodel 文件，检查通过后本地安装并启用。仅限获准使用的文件。 |
| `epd_model_select` | `id` | 用文件 SHA-256 选择当前模型，空字符串停用推理。 |
| `epd_model_remove` | `id`, `confirm` | 仅移除安装副本，不删除原文件。须指定模型并明确确认。 |
| `epd_model_export` | `id` | 返回所选模型的完整数据，仅用于用户明确授权的本地导出。 |
| `epd_predict` | `slots` | 用当前模型按槽序列离线预测相对白底 Lab。为防止切换后使用错误模型，可附带 id。 |

## 外部求解 / Solver exchange

| 工具 / Tool | 必填参数 / Required | 用途 |
|---|---|---|
| `epd_solver_request` | `rev` | 导出当前波形工程供外部求解。仅包含波形和约束，不读照片、设备或历史。 |
| `epd_solver_check` | `rev`, `candidate` | 复核外部候选，返回编译摘要和指纹。不存档、不下发。 |
| `epd_solver_apply` | `rev`, `candidate`, `candidateSha256`, `confirm` | 确认候选后作为新修订保存。需传 check 返回的 candidateSha256 和 confirm=true。不驱屏。 |
