# How SmartOS is arranged

*[back to SmartOS](../README.md)*

---

The kernel does not sit on top of FreeRTOS - it owns core 1 outright. IDF is
built unicore, so FreeRTOS never starts the second core, and the kernel takes
it: its own vector table, its own timer interrupt, its own scheduler, its own
allocator. Core 0 stays behind to run USB, flash and PSRAM, and to take jobs
handed to it over a mailbox.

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

The host-side tools in [tools/](../tools/) talk to the board over the same USB
connection: `shell_test.py` drives the shell through its whole command set,
`screenshot.py` saves what is on the panel as a PNG, `wifi_survey.py` measures
what the radio hears.

**Our HAL is `src/board/`, not `src/hal/`.** IDF ships its own `hal/log.h`,
and a quoted include from inside a directory called `hal` finds IDF's copy
instead of ours - learned the hard way, and the note is kept in
[src/CMakeLists.txt](../src/CMakeLists.txt) so nobody tidies the name back.

## What is in here

```
components/smartos/       the kernel, and what it stands on. Its own ESP-IDF
                component, so its REQUIRES list is a machine-checked claim
                about what it depends on - and examples/kernel_blink builds
                against it alone.
  kernel/       scheduler, context switch, allocator, mailbox, timer, locks,
                the fault reporter. No ESP-IDF headers at all   (3,800 lines)
  arch/xtensa/  the vector table, the context switch, compare-and-swap, the
                interrupt mask. Replaced on a port to another architecture
  port/         this chip: starting core 1, the inter-processor interrupt
                that parks it, the console, the heap carve at boot
include/        smartos.h for a program on the kernel, smartos_app.h for an
                app on the OS, smartos_config.h for every setting
src/os/         services the apps are built on: event bus, app model, files,
                settings, system log, shell, screen, radio   (4,700 lines)
src/gfx/        framebuffer, damage tracking, 5x8 font, pictures
src/board/      the board: SPI panel, buttons, console
src/ui/         what every app's screen is made of: lists, bars, confirmation,
                the on-screen keyboard
src/apps/       the apps, one file each - drop a file in, it registers itself
src/tests/      every claim in the documents, as code that runs on the board
                                                             (3,200 lines)
examples/       kernel_blink/ is a separate project that builds against the
                kernel component and nothing else - the proof that the layers
                really do come apart. See examples/README.md
tools/          the host side: shell driver, screenshots, picture converter,
                font generator, Wi-Fi survey                   (860 lines)
docs/screens/   screenshots taken through tools/screenshot.py
docs/radio/     Wi-Fi surveys - the measurements behind stage 6.3
docs/art/       the wallpaper's source picture
docs/prototype_arduino/   where this started, before stage 2.0 moved it off
                the Arduino core onto bare ESP-IDF
```

Two files are generated and committed because the build needs them:
`src/gfx/wallpaper_data.cpp` (from `docs/art/`, by `tools/mkimage.py`) and
`src/gfx/font5x8.h` (from `tools/font5x8.txt`, by `tools/gen_font.py`).

## Porting it

The parts that would change are separated, and the separation is enforced by
the build rather than asserted here:

| | holds | replaced when |
|---|---|---|
| `components/smartos/kernel/` | scheduler, locks, heap, clock, mailbox, faults | never - it has no ESP-IDF or chip headers at all |
| `components/smartos/arch/xtensa/` | vector table, context switch, compare-and-swap, interrupt mask | moving to a different instruction set |
| `components/smartos/port/` | starting core 1, the inter-processor interrupt, the console, the heap carve | moving to a different chip |

The component's `REQUIRES` list in
[components/smartos/CMakeLists.txt](../components/smartos/CMakeLists.txt) is the
dependency claim, and CMake enforces it: seven ESP-IDF components, all of them
reached from `port/`. A kernel file that reaches for anything else stops the
build.

What a port has to provide is the handful of functions in
[components/smartos/port/kport.h](../components/smartos/port/kport.h) - placing
code in RAM, a console, a microsecond delay, the core id, an inter-processor
interrupt, and a one-off heap carve at boot - plus starting the second core.
It is deliberately inline functions and link-time symbols rather than a table
of function pointers: the context switch and the spinlocks are measured in
instructions, so everything on those paths has to resolve at compile time.

