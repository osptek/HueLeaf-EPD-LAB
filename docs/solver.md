# 外部求解器接口 / External solver interface

社区版在本地交换两份 JSON 文件。桌面程序不执行求解器代码。候选只能生成一个波形工程修订，不能连接设备、指定端口或触发执行。

The host exchanges JSON files. Run your solver in your own environment. Importing a candidate cannot start a device or submit an experiment.

## 用示例走一遍 / Try the example

1. 在工作台打开 `examples/merge-hold.json`，进入“外部求解”，导出 `request.json`。导出的是已保存的修订。若有草稿，先确认保存。
2. 在源码或程序目录中运行下面的命令。把两个文件名改成实际路径。示例拒绝覆盖已有输出。
3. 点击“选择文件”，载入 `candidate.json`。核对候选预览，点击“保存为新修订”。新工程的两组各有一个 16 t 的保持段，每扫 2 t，合计 8 扫。

Open `examples/merge-hold.json` and export `request.json` via **外部求解**. Run the command below with the actual paths. Import the output via **选择文件**. Review and save via **保存为新修订**. The script merges adjacent identical levels. The two resulting 16-unit HOLD segments run in parallel for eight scans. It never overwrites an existing output file.

```powershell
python examples/solver.py request.json candidate.json
```

## 文件约定 / File contract

| 字段 / Field | 请求 / Request | 候选 / Candidate |
|---|---|---|
| `schema` | `hueleaf.solver.request/1` | `hueleaf.solver.candidate/1` |
| `rev` | 导出时的整数修订号 / integer revision | 原样返回 / echo |
| `requestId` | 请求内容的 SHA-256 / request digest | 原样返回 / echo |
| `project` | 名称、时钟、分组和逻辑电平 / waveform project | 同一结构 / same schema |
| `capabilities` | 几何与容量约束 / geometry and limits | 省略 / omit |

候选严格保留表中前四个字段。请求不含设备标识、相机参数、运行记录或历史文件。若自行在名称中填写敏感信息，导出仍会保留。不要把未经检查的请求上传给第三方。

The candidate must contain exactly the first four fields. Names are preserved. Device identifiers, camera settings and run archives are outside this format. A digest detects mismatches but does not authenticate an external solver.

`project` 使用 `name`、`mode`、`pll`、`ticks`、`cycles` 和 `groups`。每组有 `name` 和 `wave`。每个相位为 `[level, width]`。电平码取字符串 `0 K S SK W WK SW SWK`。宽度为 1 至 83 的整数。每组最多 128 段。最多 28 组。合法的单段不一定能组成可执行的整组，最终以编译检查为准。

Use `parallel`, `serial` or `abba` for mode and 4 or 7 for PLL. Each group contains a name and an array of `[level, width]` pairs. Use the string levels above. Widths are integers from 1 to 83. A project may have up to 28 groups of 128 phases each. The compiler checks the complete project, including bank capacity and the 210-scan limit per batch.

## MCP

| 工具 / Tool | 参数 / Arguments | 结果 / Result |
|---|---|---|
| `epd_document` | `{}` | 获取当前 `rev`，绑定会话 / bind to current workspace |
| `epd_solver_request` | `rev` | 请求对象 / request |
| `epd_solver_check` | `rev`, `candidate` | `candidateSha256`, `scans`, `bytes`, `batches` |
| `epd_solver_apply` | 以上输入及 `candidateSha256`, `confirm=true` | 新的 `rev` / new revision |

`candidate` 必须传 JSON 对象。命令不会替你读取文件。切换目录或工程修订后重新导出。若要运行，请先对新修订调用 `epd_plan`。候选指纹不能充当实板执行确认。

Send a candidate object, never a path. Re-export after a revision or workspace change. To run the new revision, call `epd_plan` separately. A candidate digest cannot confirm a hardware run.
