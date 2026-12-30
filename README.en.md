# HueLeaf EPD Lab Community 2.0

[简体中文](README.md) · English　|　[MIT](LICENSE) · [License scope](NOTICE.md)

A Windows workbench for 240 × 240 E6 color e-paper. Edit waveforms by region, arrange multiple tracks, compile DW1 and DW2 packets, and measure colors in your own photographs. The desktop app and MCP clients share one local project.

**You can try the app without a board.** Open the sample in the workbench, compile it and select **离线运行** (Run offline). A compiled record confirms that the packet was built. It says nothing about the colors a panel will display.

**Use the [HueLeaf CE H2 2.0.0-ce.1 companion](docs/firmware.en.md).** The source package contains the desktop client, MCP server and ESP32-H2 firmware. Follow the companion guide to build the application BIN separately. The matching 1.54-inch E6 can run native six-color full refreshes and your own DW1/DW2 programs. Six-color fast and both 48-color modes support offline editing and export. They require a separate display backend for playback.

The desktop UI uses Simplified Chinese. This guide gives the Chinese labels for the controls you need.

![Community workbench with three HOLD-only regions](docs/images/workbench.png)

## Getting a model or training your own

**To request a model I trained, email wardhard29@gmail.com with your research focus, intended use and a brief introduction to your project.**

The model library starts empty. The default waveforms, track banks and animation use HOLD only. No color-transition recipes, measured palettes or pretrained parameters ship with the application.

Once you receive the OR-3 bundle, open **模型管理** (Models), click **导入模型** (Import model) and select the single `.hlmodel` file. The app checks the package, runs a numerical test and activates it. No manual extraction is required. In **显色预测** (Color prediction), enter a sequence of action slots to inspect the relative Lab trajectory. Neither import nor prediction drives a panel. See the [model file format](docs/model-format.md). Verify the file digest with the sender and use only trusted sources. A checksum does not establish authorship.

You can also [train a model from your own CSV](docs/training.en.md). Open **训练模型** (Train model), click **生成示例** (Generate sample), name the model and click **开始训练** (Train). To use your own data, click **导入 CSV** (Import CSV) or [extract it from runs](docs/dataset.en.md). Review the holdout metrics and export the model and report. The generated readings are synthetic. The public trainer fits a temporal regression baseline. It does not reproduce the author's training process. Separately supplied models are subject to their own terms.

## First offline run

For the portable Windows x64 build, extract the whole archive and run `HueLeaf EPD Lab Community.exe`. Keep the DLLs, `Engine` and `shared` beside the executable. If you have the source, [build it first](#build-from-source).

1. Click **打开** (Open) and select [merge-hold.json](examples/merge-hold.json). This creates a project revision with two groups of HOLD phases.
2. Return to **工作台** (Workbench) and select groups A and B. Each lasts 16 units, with two units per scan. The groups run in parallel.
3. Click **编译检查** (Check build). Expect **8 scans**. Select **离线运行**, then check **运行记录** (Runs) for **已编译** (Compiled).
4. Open **成果展示** (Results) and export the current waveform. The ZIP contains the project, packet plans and DW files.

The HOLD sample is for offline checks. Running a hardware batch can still trigger white preparation and panel power sequencing.

The symbol `t` refers to a logical time unit. Level `0` in the waveform editor and action slot `3` both mean HOLD. Native image code `3` means red.

## Features

| Desktop page | What you can do | Inputs and limits |
|---|---|---|
| 波形编辑 / 参数扫描 | Edit levels and widths, choose a compensation phase and inspect individual pixels | Current project and user parameters |
| 多轨编排 / 动画编排 | Edit action banks, rectangles and raster planes. Preview and export packets | Supply your own media and tracks. The built-in HOLD preview cannot drive a panel |
| 外部求解 | Export a request, validate a candidate and save a revision | Bring your own solver |
| 模型管理 / 训练模型 / 显色预测 | Import, train and select models. Predict color per scan | A model file or training CSV you supply |
| 图像色表 | Prepare and export all four modes. The community H2 displays six-color full refreshes | Generated example colors or your own palettes |
| 光学采集 | Mark four corners, a white reference and sample regions. Measure relative Lab | Local photos. Video and USB rear-camera capture require optional components |
| 运行记录 / 成果展示 / 历史归档 | Inspect receipts, view exports, restore revisions and import your own templates | Local directories you choose |

The app works offline without an account or model files. It does not register MCP, connect a serial port or activate a camera automatically.

## Build from source

Use Windows x64, the .NET 8 SDK with WPF, and 64-bit CPython 3.11 or 3.12. Open PowerShell in the source root. The example uses Python 3.12.

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -I -B -X utf8 tools/build.py
& ".\artifacts\win-x64\HueLeaf EPD Lab Community.exe"
```

A development build records its interpreter path in `Engine/python.path`. Keep that virtual environment. For another PC, build a portable directory with the command below. Use a new, empty output directory for each build. The build script does not download dependencies.

```powershell
& $py -I -B -X utf8 tools/build.py --portable --out artifacts/portable
```

The portable directory includes the local .NET 8 desktop runtime, CPython, NumPy, Pillow and pySerial. PyAV, ADB and scrcpy-server are optional and installed separately. Importing photos, editing palettes and measuring local images do not require a phone. See the [media guide](docs/media.md) for the optional components.

## Palettes and wire formats

None of the four modes includes measured values. The six-color examples use ideal RGB values for black, white, yellow, red, blue and green. The 48-color examples use a 4 × 3 × 4 RGB grid with codes 0 through 47. For each refresh mode you may choose 48 distinct original codes from 0 through 63 and import your own RGB values. Each pixel still uses six bits. Exports preserve the original codes. The preview illustrates the encoding and cannot establish display accuracy.

| Mode | ID | Format | Bytes per image |
|---|---|---|---|
| 6 colors, full | `e6n4` | 2 | 28,800 B |
| 6 colors, fast | `e6f4` | 9 | 28,800 B |
| 48 colors, full | `e6q6` | 13 | 43,200 B |
| 48 colors, fast | `e6f6` | 3 | 43,200 B |

[48 full example](Engine/palettes/e6q6.json) · [48 fast example](Engine/palettes/e6f6.json) · [6 full](Engine/palettes/e6n4.json) · [6 fast](Engine/palettes/e6f4.json)

## Connect your own solver

For the portable build, set `$py = ".\Engine\python\python.exe"` in the extracted directory. In **外部求解** (External solver), export `request.json`. Substitute the actual paths in this command. Select the output using **选择文件** (Choose file). Check the preview before selecting **保存为新修订** (Save as new revision).

```powershell
& $py examples/solver.py request.json candidate.json
```

The example merges adjacent phases at the same level without changing any time unit. The app accepts JSON and never runs a third-party solver for you. Saving a candidate does not initiate a refresh. See the [exchange format](docs/solver.md).

## MCP

Community exposes 59 MCP tools. See the [tool reference](docs/mcp.md). Open **设置** (Settings) and copy the command or JSON for the installed executable. Alternatively, register a development build from the source root.

```powershell
codex mcp add hueleaf-epd-community -- (Resolve-Path ".\artifacts\win-x64\HueLeaf.Community.MCP.exe").Path
```

The stdio server uses the registration name `hueleaf-epd-community`. Check any existing registration with that name first. The desktop app works without MCP registration.

| Task | Tools |
|---|---|
| Inspect state and bind to a revision | `epd_status`, `epd_storage`, `epd_document` |
| Compile offline | Call `epd_plan` with the current `rev` and `kind="groups"`. Omit `serial` |
| Archive an offline run | Call `epd_run` with the same `rev`, `kind="groups"` and `mode="offline"`. Check `epd_history` and `epd_result` |
| Train and predict | `epd_training_sample`, `epd_training_dataset`, `epd_model_train`, `epd_model_import`, `epd_model_list`, `epd_predict` |
| Exchange a candidate | `epd_solver_request`, `epd_solver_check`, `epd_solver_apply` |
| List, export or change folders | `epd_results`, `epd_export_result`, `epd_set_storage` |

Read `epd_document` before editing. If another client saves first, keep your edits and read the latest revision before merging. Press F5 to reload the desktop. After switching folders, read the document again even if the revision number happens to match.

## Hardware

Choose the native USB port in **设备** (Device). The app checks HLUT/1 capabilities, firmware version and build fingerprint. It recognizes the matching `2.0.0-ce.1`, `1.1.1` and `1.1.1-grid.1` builds. The serial number identifies the current connection. Verify a custom build independently before adding it to the supported list.

First request a plan for the current revision and exact device. Review the target, fingerprint and capture settings. **Obtain explicit user confirmation** before sending the same parameters with `wireSha256` and the single-use `confirmToken`. If disconnected, inspect the receipt before sending anything again. See [device protocol](docs/hardware.md).

The companion lives under `firmware/companion/`. Each waveform batch starts with a native OTP white refresh, shared across all segments in a stream. The firmware encodes user-supplied levels in RAM. No extracted LUTs, transition recipes or BOOT slideshows ship with it. The separate `firmware/idf/` validator cannot drive a panel. See [wiring, build instructions and acceptance tests](docs/firmware.en.md).

## Storage and isolation

The default workspace is `%LOCALAPPDATA%\Osptek\HueLeafEPDCommunity`. To override it, set `HUELEAF_CE_HOME` before starting both clients. Use the same value for the desktop app and MCP.

- **Results** defaults to `Results` and contains exports, media in `assets/` and user palettes in `palettes/`.
- **Archive** defaults to `Archive` and contains `runs/`, `versions/`, `models/` and receipts awaiting review. Choose an empty folder the first time.

Use **设置** to choose two local directories. Neither may contain the other. Finish pending work, disconnect the device and review incomplete receipts before switching. Files stay in their original locations. Community does not import another edition's workspace automatically.

Inspect files before sharing an export. Project names, camera settings, device identifiers and receipts may contain personal information. Keep workspaces outside source distributions.

## Tests and licensing

Run the following from the source root. Tests use temporary directories, generated inputs and simulated receipts.

```powershell
& $py -I -B -X utf8 -m unittest discover -s tests -p "test_*.py"
& $py -I -B -X utf8 tools/verify.py artifacts/win-x64
```

The software, original protocol documentation, companion firmware source, training tools, tests and starter examples use [MIT](LICENSE). The optional lab notes and worksheet use [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) and are excluded from builds. Third-party components retain their own terms. See [NOTICE.md](NOTICE.md).
