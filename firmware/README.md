# 下位机与协议 · HLUT/1

要连接桌面端，请使用 [ESP32-H2 配套固件](../docs/firmware.md)（[English](../docs/firmware.en.md)）。`companion/` 按参考接线驱动 240 × 240 E6。`idf/` 单独构建 USB 验包器，不操作面板。二者的身份、能力和输出镜像不同。

| 入口 | 提供 | 使用条件 |
|---|---|---|
| [hlut.h](components/hlut/include/hlut.h) | DW1、DW2、矩形覆盖、RLE、3 bit 位面、分段和静图检查 | C11，无 SDK 依赖 |
| [hlut_link.h](components/hlut/include/hlut_link.h) | 带超时和分片校验的 HLUT/1 验包会话 | 调用方提供收发、时钟和接收缓冲 |
| [hlut_e6.h](components/hlut/include/hlut_e6.h) | 原生六色图像调用控制器片上的出厂波形 | format 2，4 bpp，28,800 字节 |
| [hlut_h2.h](components/hlut_h2/include/hlut_h2.h) | ESP32-H2 的 SPI、复位、D/C、BUSY_N 适配 | 用户指定已配置的板级 I/O |
| [hlut_port.h](components/hlut/include/hlut_port.h) | 用户 LUT 接入与单包执行保护 | 用户提供独立的已验证驱动后端和授权检查 |
| [H2 下位机](companion/main/main.c) | 原生六色全刷、用户 DW1/DW2、分段与回执 | 对照参考接线和供电电路，核对应用分区 |
| [USB 示例](idf/main/usb_validator.c) | 仅校验上传内容 | 不接入任何屏幕适配器 |

## 电脑端构建

在本目录运行。测试只用合成内存数据，无需设备、SDK 或串口库。

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build --output-on-failure
```

没有 Ninja 可用 CMake 选择其他生成器。多配置生成器需给构建命令加 `--config Release`，给测试命令加 `-C Release`。Python 3.9 及以上可启用与 [Engine/dw.py](../Engine/dw.py) 的跨端测试。

用 `-DPython3_EXECUTABLE=...` 指定已安装社区版依赖的 Python 3.11 或 3.12，可附加[上位机串口互通](companion/tests/session_host.py)与[模拟电气层的整机联调](companion/tests/loopback.py)。测试用例不会枚举串口。

```sh
build/dw_check packet.dw1
build/dw_check --stream 120 first.dw1 second.dw2
build/dw_check --image 2 image.bin
```

单包输出 JSON，字段包括 `format`、`bytes`、`scans`、`banks`、`pll`、`estimatedMs`、`fnv` 和 `planeFnv`。后者按每扫依次拼接展开的逐像素槽号计算。文件名为 `-` 时读二进制标准输入。命令只读本地文件，不打开 USB。分段示例的 120 为输入各包的总扫数，实际检查时按文件填写。

## 可复用的原生刷新接口

以下部分供其他硬件移植使用。配套固件的 [面板实现](companion/main/panel.c) 单独管理 OTP 刷新、逻辑表加载和连续任务，使用 GPIO 边沿中断计时。

[原生实现](components/hlut/e6.c) 仅调用控制器内已有的出厂波形，不提取、烧写或附带 OTP 内容。顺序为核对格式和许可、复位、片上参数加载、整帧写入、PON、DRF、POF、休眠。PON、DRF 和 POF 均要求 BUSY_N 出现有效的低电平并恢复到高电平。错误路径会尝试受控下电。无法确认 POF 时锁定 `power_unknown`。

在自己的 ESP-IDF 工程里加入 `components/`，仅在已核实屏幕型号、引脚、电源和硬件时序的适配层中调用以下函数。调用者需独占 SPI，配置模式 0 和硬件 CS，允许至少 1,024 字节的传输，关闭额外 D/C 回调。板级代码还需配置复位和 D/C 输出、BUSY_N 输入，以及项目所需的供电、PMU 和看门狗服务。框架没有默认引脚。

```c
#include "hlut_h2.h"

hlut_status refresh(hlut_h2_board *board, hlut_guard *guard,
                    const uint8_t *image, size_t bytes, uint32_t expected_fnv)
{
    hlut_e6_io io;
    if (!hlut_h2_bind(&io, board)) return HLUT_ARGUMENT;
    return hlut_e6_show_native(guard, &io, image, bytes, expected_fnv);
}
```

- `board` 由调用者提供。必须填写 `spi`、`dc`、`reset`、`busy_n`、`preflight`、`authorize` 和 `cancelled_or_disconnected`。可用 `user` 传入上下文，`service` 只做不阻塞的板级维护。
- `guard` 在经核实的冷启动后初始化并由同一设备长期持有。所有刷新共享一个状态，调用方串行访问。待核验供电故障须在现场确认断电复位后处理，重连 USB 不能清除此状态。
- 真实设备需要独立的会话、设备身份和人工许可检查。`expected_fnv` 来自已确认的上载头，只检查传输一致性。
- 本库也能检查六色快刷格式 9 的同长度图像，以及 48 色全刷格式 13 和快刷格式 3 的 43,200 字节载荷。以上额外格式仅验包，禁止将其交给原生 format 2 调用。原生图像的每个半字节可为 0、1、2、3、5、6，先高后低。图像码 3 与动作槽 3 含义不同。
- 48 色每三个字节包含四个 6 位原码，按高位在先解析。默认 `hlut_check_image` 与 `hlut_verify_one` 使用 0–47。选用自定义集合时，在 0–63 中选择 48 个不同原码，掩码的第 i 位对应原码 i。桌面端全刷与快刷允许集合各自独立。
- 在本目录执行 `python -I -B tools/image_codes.py`，可验证随附的[示意色表](../Engine/palettes/)完全由数学规则生成。追加本机用户色表 JSON 文件路径可打印该表对应的 64 位掩码，不会改写源码或色表。
- 在板级应用里用 `hlut_check_image_mask(format, data, size, mask)` 校验单张静图，或将两种掩码分别传给 `hlut_verify_one_with_masks(io, buf, size, full, fast)`。掩码来自用户在板级显式配置的色表，不能直接采用上传载荷中的声明。图像格式、长度、掩码基数及每个像素的原码均要通过检查。原生六色只允许标准码。

## 自定义 LUT

配套固件接收逻辑轨道，按需编码后写入控制器 RAM。`companion/main/session_images.h` 为其他静图格式保留编译期接口。默认构建未启用任何额外静图后端，不能从 USB 传入寄存器指令。

`hlut_port.load_lut(ctx, levels, units)` 接收一张用户提供的逻辑表。输入按 8 条轨道连续排列，每条长度为 `units`，取值 0–7，槽 3 始终为零。编码、器件适配、材料限制、电气范围和实际写入均由具有相应授权并经验证的外部实现负责。没有默认 LUT、调制序列或寄存器直通命令。

`hlut_stage` 校验单包并签发 60 秒内有效的一次性内存票据。`hlut_run` 在每次尝试时消耗票据。它重新校验原包，要求资源预检、设备许可、白底准备、表切换保护、LUT 加载、逐扫回执和下电核验。缺少回调会拒绝操作。输入包及其内存从装载到返回都应保持不变。运行中换表需等待至少 20 ms，再复查 BUSY 空闲。每扫须有一对有效 BUSY 边沿、时长符合窗口并回到空闲。取消发生在安全边界。即使白底准备失败，后端也需尝试关断并确认空闲。

## H2 验包示例

在 ESP-IDF 5.5.4 的 PowerShell 环境中从本目录执行。下列命令仅构建，输出留在 `idf/build/`。

```powershell
$project = (Resolve-Path ./idf).Path
$out = Join-Path $project build
idf.py -C $project -B $out -D IDF_TARGET=esp32h2 -D "SDKCONFIG=$out/sdkconfig" build
```

USB Serial/JTAG 接收以 LF 或 CRLF 结束的 ASCII 命令，每行最多 95 字符。所有命令以 `HLUT/1 ` 开头。

| 命令 | 验包示例行为 |
|---|---|
| `HELLO`、`PROBE` | 回复 `VALIDATOR` 和 `no-panel`，不声明真实设备能力 |
| `DLOAD 字节数 FNV` | 回复 `DREADY`，10 秒内收完，校验后回复 `VALIDATED program` |
| `DSTREAM 包数 总扫数` | 按 `SREADY`、`SCREDIT` 逐段验包，每段 5 秒，不预取、不通电 |
| `ILOAD 格式 字节数 FNV` | 按 `IREADY` 每次最多接收 3,072 字节，15 秒内收完 |
| `DCLEAR` | 返回 `DCLEARED`，验证器不保留可播放载荷 |
| `DPLAY`、`IPLAY`、`SLEEP` | 返回 `ERR NO_PANEL`，不生成实板执行回执 |

### 线格式

- 单包头部依次为 ASCII `DW1` 或 `DW2`、PLL、表数和扫数。后三项各占 1 字节。PLL 取 4 或 7，最多 8 表、210 扫。每表先写 1 字节轨道长度，再写 8 条等长的逻辑电平序列。每轨 1–83 单位，最多 32 个连续相位。
- 每扫先写 1 字节表号和 1 字节位面类型。0–28 表示矩形数，每个矩形 5 字节，依次为 x、y、宽、高、槽号。未覆盖区域保持，后写矩形覆盖先写矩形。
- DW2 还允许 254 表示 RLE 位面，跟随 2 字节小端长度和游程数据。每个游程首字节低 3 位是槽号，高 5 位加 1 是长度。当长度达到 32，再加上下个字节。总计必须覆盖 57,600 像素。255 表示原始位面，每 8 像素按低位优先排列为 3 字节，共 21,600 字节。
- DW1 上限 14,000 字节，DW2 上限 30,000 字节，单包估时不超过 30,000 ms。分段为 2–16 包，固定一张完全相同的 1 或 2 单位表，PLL 7。小端段头依次为 16 位序号、16 位长度、32 位 FNV-1a。首片最多 3,072 字节，此后按已收偏移授予额度。0x18 在载荷中为普通数据，只有在段头起点或命令行中才表示取消。

## 检查范围

[协议与执行保护](tests/test_protocol.c)、[原生控制器模拟](tests/test_native.c)与[跨端编译器检查](tests/check_compiler.py)不使用外接设备。包格式、时序约束和模拟回执通过后，仍需另外验收实际板级接线、BUSY、下电和光学效果。
