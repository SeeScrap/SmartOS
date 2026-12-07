# SmartOS

*[อ่านฉบับภาษาไทย](README.th.md)*

A custom OS for the ESP32-S3, built from the kernel upwards. It does not sit
on top of FreeRTOS: **it owns a core.** Its own vector table, scheduler,
context switch and allocator run on core 1 - and apps the user installs over
the cable run on top, without the firmware being rebuilt or reflashed.

![Home](docs/screens/home_wallpaper.png)

The board prints its own self-test at every boot: **75 checks on an ordinary
boot**, 159 with `-D SMARTOS_TEST_APPS`. `python tools/boot_check.py` resets
the board, counts them and compares the case names against a committed
baseline, so a test that quietly stops running is noticed rather than missed.
Nothing in these documents is claimed that was not measured on hardware -
including the parts that were got wrong first.

---

## Install it

You need [PlatformIO](https://platformio.org/) and the board plugged into its
**native USB** socket - the one marked USB, not UART.

```
git clone https://github.com/SeeScrap/SmartOS
cd SmartOS
pio run -t upload -t monitor
```

PlatformIO fetches ESP-IDF and the one third-party component this uses
(littlefs, pinned by `dependencies.lock` to the version everything here was
measured against; `managed_components/` is not in the repository because
[src/idf_component.yml](src/idf_component.yml) is what restores it). The first
build takes about five minutes; after that, seconds.

Two things that will otherwise waste your afternoon: **no spaces anywhere in
the path**, which ESP-IDF's build system rejects outright, and on Windows
**build from the command line with `PLATFORMIO_BUILD_DIR=.pio/cli`** - the VS
Code extension builds into `.pio/build` by itself whenever `platformio.ini`
changes, and two builders sharing one folder is where every "flaky build" in
this project came from.

## What you get when it boots

A boot screen with a spinner, then **Home**: a launcher over a wallpaper, with
the apps that ship with it - a counter, a bouncing box, an ADC scope, snake, a
notes app with an on-screen keyboard, a settings page, a log reader, and a task
manager with a performance page.

Six buttons drive everything: UP/DOWN choose, OK opens, **hold BACK** closes an
app, **DOWN+BACK** minimises it so it keeps running. Nothing has to be wired to
try it - the serial shell injects the same events the buttons send:

```
s3> key down down ok      the same events the buttons send
s3> ps                    kernel tasks, then apps, with CPU
s3> free                  internal RAM, PSRAM, the kernel heap
s3> screenshot            saves the panel as a PNG, via tools/screenshot.py
s3> help                  the rest
```

* **[The hardware, and how it is wired](docs/hardware.md)** - the board, what
  the pins are, and the two wires a button takes.

## Install an app without reflashing

This is the part that makes it an operating system rather than a program. An
app is a file. It goes onto the board over the same USB cable, appears in Home
beside the built-in apps, and survives a power cut. **The firmware is not
rebuilt and not touched** - checked with `esptool verify_flash`, which says
"verify OK (digest matched)" afterwards.

```
app tally {
    order 100
    var count

    on draw {
        if (full) { text(8, 6, "Tally", 0x56BF, 2) }
        text_bg(8, 50, fmt("pressed %d times", count), 0xFFFF, 0, 1)
    }

    on event {
        if (ev_type == 0 && ev_a == 1) { count = count + 1  invalidate() }
    }
}
```

```
python tools/sappc.py examples/apps/tally.sap tally.app    # 246 bytes
python tools/install_app.py tally.app
  tally installed; it is in Home now
```

`tools/install_app.py` also does `--list` and `--remove`.

* **[Writing for SmartOS](docs/writing-apps.md)** - the three kinds of program
  this takes (on the kernel alone, in the firmware, installed), and what each
  one gets.
* **[Stage 7 - apps the user installs](docs/record/stage-7-installed-apps.md)** -
  why an installed app is interpreted rather than native, and why that came
  out safer than a built-in one.

## How it is arranged

IDF is built unicore, so FreeRTOS never starts the second core - and the
kernel takes it. Core 0 stays behind to run USB, flash and PSRAM, and to take
jobs handed to it over a mailbox.

```
 CORE 0                          CORE 1
 IDF + FreeRTOS                  SmartOS
  - USB console                   - vector table   (kvectors.S)
  - flash / PSRAM                 - CCOMPARE0 tick (ktime.cpp)
  - mailbox worker                - scheduler      (ksched.cpp)
                                  - context switch (kswitch.S)
                                  - allocator      (kheap.cpp)
        ^                                |
        +------- kmbox job slots --------+
```

* **[How SmartOS is arranged](docs/architecture.md)** - the layers, what is in
  each folder, and which three directories a port to another chip replaces.
* **[examples/kernel_blink/](examples/kernel_blink/)** - a separate project
  that builds against the kernel component and nothing else. That it links and
  runs is why the layers are arranged the way they are: 175 KB of flash, 17 KB
  of RAM, and it blinks.

## The record, stage by stage

It was built a stage at a time, and each stage was written up as it was
measured - what it does, what it cost, and what was got wrong first.

| the record | what is in it |
|---|---|
| [Stages 1 and 2](docs/record/stage-1-2-kernel.md) | the board, and a kernel on core 1: vector table, context switch, the tick, preemption, SMP, locks |
| [Stage 3](docs/record/stage-3-display.md) | the display: SPI off the CPU, a framebuffer in PSRAM, damage tracking, text, buttons as events |
| [Stage 4](docs/record/stage-4-services.md) | OS services: the mailbox, the event bus, parking core 1 around flash, the app model, files, settings, the log |
| [Stage 5](docs/record/stage-5-userland.md) | userland: the shell, killing an app that will not stop, the task manager, minimise, the launcher |
| [Stage 6](docs/record/stage-6-system-look.md) | how it looks: a boot screen, a picture behind Home, the radio, a keyboard for six buttons |
| [Stage 7](docs/record/stage-7-installed-apps.md) | apps the user installs: the bytecode machine, nineteen system calls, a language, a cable |
| [Taking core 0 as well](docs/record/core-0.md) | what it would cost: FreeRTOS is 2.1% of the flash, the Wi-Fi stack about 65% |
| [The restructuring](docs/record/restructuring.md) | R0-R8, and the ten things two reviews found |

**[The whole record](docs/record/README.md)** also carries the table of what is
verified and on what, stage by sub-stage, and two caveats worth reading before
the rest.

## Taking it further

Built for one board, but written to be taken on:
**[CONTRIBUTING.md](CONTRIBUTING.md)** is how to build it, what the rules on
core 1 are, and how to add an app or a test
([ฉบับภาษาไทย](CONTRIBUTING.th.md)). What is still open is at the end of it.

Every setting the system has is one file,
[include/smartos_config.h](include/smartos_config.h), and a running board
prints what it was built with. [MIT licensed](LICENSE), with an unofficial
Thai translation in the same file.
