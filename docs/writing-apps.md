# Writing for SmartOS

*[back to SmartOS](../README.md)*

---

Three different jobs, and the system makes the difference explicit. There is a
worked example of each in **[examples/](../examples/)**.

| | a program on the kernel | an app in the firmware | an app the user installs |
|---|---|---|---|
| is | its own project, pointed at `components/smartos` | one file dropped in `src/apps/` | a file sent over USB |
| written in | C++, including `smartos.h` | C++, including `smartos_app.h` | the little language, compiled by `tools/sappc.py` |
| you get | tasks, mutexes, semaphores, queues, the clock, the heap, `klog` | all of that, plus the screen, events, files, settings, the log, the toolkit, the buttons | nineteen numbered system calls |
| started by | its own `app_main` | the user, from Home | the user, from Home |
| rebuilds the OS | no | **yes** | **no** |
| if it crashes | the board | the board | only itself |
| if it loops for ever | the watchdog | killed after 2 s | stopped after 20,000 instructions |
| example | [examples/kernel_blink/](../examples/kernel_blink/) — 175 KB of flash, 17 KB of RAM | [src/apps/app_hello.cpp](../src/apps/app_hello.cpp) — copy it | [examples/apps/tally.sap](../examples/apps/tally.sap) — 246 bytes |

The third column is stage 7, and it is the one that changes what this board
is: **installing an app does not reflash the firmware.** The app lands on the
`storage` partition, registers itself at the next boot and appears in Home
beside the built-in ones. It is interpreted rather than native, which is a
measured decision and not a limitation worked around — see
[Stage 7](record/stage-7-installed-apps.md) for what the chip was asked and
what it answered.

Every setting the system has is one file, **[include/smartos_config.h](../include/smartos_config.h)**:
eighteen sections, every entry wrapped in `#ifndef` so a project can override
it from `build_flags` without editing the file, and every number that was
chosen by measurement carries the measurement with it. A running board will
tell you what it was built with - the first four lines after the hardware are
the configuration it actually has.

## A program on the kernel alone

No screen, no apps, no filesystem - just the kernel, as you would use an RTOS.

```c
#include "smartos.h"            // the whole surface

static k_mutex_t lock;

static void worker(void *arg) {
    for (int i = 0; i < 1000; ++i) {
        k_mutex_lock(&lock);
        counter++;
        k_mutex_unlock(&lock);
    }
    k_exit();
}
```

[examples/kernel_blink/](../examples/kernel_blink/) is a separate PlatformIO
project that builds against the kernel component and three ESP-IDF components,
with no part of the operating system in it at all. **That it links and runs is
why the layers are arranged the way they are** - 175 KB of flash, 17 KB of RAM,
and it blinks.

```
cd examples/kernel_blink
pio run -t upload
```
