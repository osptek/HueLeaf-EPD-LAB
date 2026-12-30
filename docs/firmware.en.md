# HueLeaf CE H2 · 2.0.0-ce.1

[简体中文](firmware.md)

The source project is in `firmware/companion/`. The application is `HueLeaf-CE-H2.bin`. Both the desktop app and MCP use HLUT/1 over native USB Serial/JTAG. The device waits for commands after boot. There is no BOOT button playback. Testing on the reference board covered native six-color full refresh, DW1 regions and bank changes, DW2 streaming, per-scan timing and final power-off receipts. Validate your own hardware before use.

## Check the board first

| Item | Reference design |
|---|---|
| MCU and display | ESP32-H2, 4 MiB flash, 1.54-inch 240 × 240 E6, IST7513 |
| SPI and control | CS 8, SCLK 10, MOSI 11, D/C 12, RST 13, BUSY_N 14. Mode 0, active-low BUSY |
| Supply selection | GPIO2 must stay HIGH, including during boot. This keeps the additional monochrome supply off |
| PMU | AW32001E, I²C1, SDA 25, SCL 22, address `0x49`. Reference charge setting 96 mA. Existing watchdog configuration is retained |
| Reference app partition | Factory app at `0x10000`, capacity `0x1B9000`. Applies only to a confirmed matching layout |

**Never write this application BIN at `0x0`.** Read the actual partition table, verify the active boot partition and board power design, and keep a recoverable backup of the original app. On an existing compatible device, update only the corresponding app partition. Preserve its bootloader, partition table, NVS and media. The build-time CSV describes the reference project only. A blank chip needs a complete board-specific boot environment. Other power circuits, cell specifications, monochrome displays or E6 panel sizes require separate engineering. A USB serial number cannot identify a connected panel.

## Playback support

| Input | Behavior |
|---|---|
| Native six-color full refresh, `e6n4` | Format 2, 28,800 bytes, two pixels per byte. Uses the panel controller's OTP and sleeps after one confirmed full refresh |
| DW1 and DW2 | Eight user-supplied tracks, with slot 3 reserved for HOLD. Rectangles, RLE and raw raster planes. Drive tables are encoded in RAM |
| Continuous playback | Validate the first two segments, then prepare white once. 2–16 segments of up to 210 scans, one shared 1- or 2-unit bank, PLL 07, 24 MHz |
| `e6f4`, `e6q6`, `e6f6` | Available for desktop editing, compilation and export. This build rejects their image uploads. They need a separately qualified display backend |

There are no built-in transition recipes, measured palettes, extracted LUTs or offline demonstrations. The controller uses its existing OTP internally. Firmware never extracts or programs OTP. Each waveform batch starts with an OTP white refresh, followed by a new setup for user actions. Even a HOLD-only job changes the previous image. A stream shares one white preparation across all segments. The batch timeout includes preparation. Per-scan timing starts at `powered`. An image receipt provides no per-scan training labels.

## Build from source

Activate ESP-IDF 5.5.4 for ESP32-H2 with its submodules, Python environment, CMake and Ninja available. Run these commands from the community source root. They build and inspect files locally without opening a serial port.

```powershell
python -B firmware/companion/build.py -B build/h2
python -B firmware/companion/verify_image.py build/h2/HueLeaf-CE-H2.bin --elf build/h2/HueLeaf-CE-H2.elf
```

For the standalone H2 package, extract it and run `python -B verify_image.py`. Compare the result with `image-info.json` and the published digests. Supply `--sha256` for the whole BIN and `--elf-sha256` for the fingerprint reported by `elf=` in HELLO. File integrity checks cannot verify board wiring or establish authorship.

The desktop build registry is `SUPPORTED_FIRMWARE` in `Engine/hardware.py`. Toolchain and driver changes can change the ELF fingerprint. For a custom build, review the sources, image, actual capabilities and hardware test evidence. Pin the verified version and exact ELF in your fork and rebuild the client. Keep the capability checks. The optional backend interface in `firmware/companion/main/session_images.h` is disabled in this build. Importing an RGB palette cannot enable a driver.

## First acceptance test

1. Run the desktop offline compiler and CTest with no panel connected. The separate `firmware/idf/` project only validates uploads.
2. After checking the hardware, select native USB in **设备** (Device). Confirm `2.0.0-ce.1`, `community-v1`, `image-otp-only` and the ELF. Connecting and checking memory leave the display unchanged.
3. Once an operator approves replacing the current image, open **图像色表** (Palette) and generate a native six-color full-refresh chart. Review device, mode, byte count and fingerprint before committing. Check the display, BUSY, final POF, DONE and idle probe.
4. Use a short program reviewed for your panel. Check white preparation and the first scan before bank changes, streaming and camera synchronization. Protocol validation cannot determine whether the panel tolerates a particular drive sequence.
5. Cancel at a scan boundary. Reconnect after a cancelled execution. Never retry automatically after a missing receipt. On `power_unknown=1`, stop and inspect the supply. Confirm a physical power reset before continuing. Reopening USB cannot clear this state.

A `verified` record confirms the payload and receipt. Inspect the actual display to assess optical results.
