# The hardware, and how it is wired

*[back to SmartOS](../README.md)*

---

| part | detail |
|---|---|
| MCU | ESP32-S3-DevKitC-1 **N16R8** - 16 MB QIO flash, 8 MB octal PSRAM |
| Display | **2.4" 240x320 SPI TFT, ST7789V** - driven landscape, 320x240 |
| Touch | XPT2046 on the same SPI bus (unused so far) |
| Note | the module's SDO never reaches the controller, so the panel cannot be identified by reading it - `-D LCD_FORCE_CTRL` names it instead |
| Input | 6 buttons to GND, read with internal pull-ups |

Wiring lives in [src/board/devkitc_n16r8.h](../src/board/devkitc_n16r8.h). **GPIO 26-37 are off limits**
on this module - they belong to the octal flash and PSRAM.

**The buttons are two wires each**: one side to the GPIO, the other to GND,
and nothing else - the chip's internal pull-ups are on, so a pressed button
reads 0 and no resistor is needed. UP 4, DOWN 5, LEFT 6, RIGHT 7, OK 15,
BACK 16, which sit next to each other on one header. On a tactile switch use
the diagonal pins: the two on the same side are already joined inside, and
wiring those is the same as holding the button down for good.

Nothing has to be wired to try it. `key up`, `hold back` and `min` in the
serial shell publish the same events the button sampler does, which is how
every test in here drives the interface.
