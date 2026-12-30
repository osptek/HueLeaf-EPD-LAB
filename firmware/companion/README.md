# HueLeaf CE H2

[接线、编译和验收](../../docs/firmware.md) · [Wiring, build and acceptance](../../docs/firmware.en.md) · [HLUT/1](../README.md)

| File | Responsibility |
|---|---|
| `main/main.c`, `main/ce.h` | Native USB transport, clock, memory, firmware identity and task ownership |
| `main/power.c`, `main/charger.c` | Retained E6 supply and reference PMU readback |
| `main/session.c` | Upload validation, one-shot playback, prefetch and receipts |
| `main/panel.c`, `main/panel_hal.h` | Native OTP white/image refresh, user track encoding, SPI, BUSY and shutdown |
| `tests/` | In-memory power, display, USB, transport and transcript tests |

The companion uses the shared `../components/hlut` component. The separate `../idf` example has no panel playback support.
