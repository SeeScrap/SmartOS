# The record, stage by stage

*[back to SmartOS](../../README.md) · [อ่านสรุปภาษาไทย](README.th.md)*

Nothing here is a plan. Each stage says what was built, what it measured on
the board, and - where it applies - what was got wrong first and how that was
found. The mistakes are kept on purpose: a cross-core race that rebooted the
board in a loop, a scheduler that starved the third task, a test that was
wrong about a loader that was right. They are the part worth reading.

| the stage | what it covers |
|---|---|
| **[Stages 1 and 2](stage-1-2-kernel.md)** - the board, and a kernel on core 1 | waking core 1, our own vector table, context switch, the 1000 Hz tick, preemption, SMP, blocking locks, the stack guard, and the bugs the hardware found that review had not. Stage 1's measurements and the first-boot log are at the end |
| **[Stage 3](stage-3-display.md)** - the display | SPI off the CPU, a framebuffer in PSRAM, damage tracking, one transaction per rectangle, text, buttons as an event stream - and the move to `-O2`, which turned up a race in the scheduler |
| **[Stage 4](stage-4-services.md)** - OS services | the mailbox hardened before it carried anything that matters, the event bus, parking core 1 around every flash write, the app model and its SDK, the filesystem, settings and a system log that survive a reboot |
| **[Stage 5](stage-5-userland.md)** - userland | the serial shell, killing an app that will not stop, the task manager and its performance page, memory given back, minimise, the launcher, the UI toolkit, and the limits on purpose |
| **[Stage 6](stage-6-system-look.md)** - how the system looks | a boot screen, a picture behind Home, the radio and an antenna survey, and a keyboard for six buttons |
| **[Stage 7](stage-7-installed-apps.md)** - apps the user installs | what the chip answered when asked to run code it was not built with, the bytecode machine that answer forced, nineteen system calls, the language, and the board installing an app on itself |
| **[What it would cost to take core 0 as well](core-0.md)** | FreeRTOS is 2.1% of the flash and the Wi-Fi stack is about 65%; the 63-function shim, the wall that does not move, and what was done instead |
| **[The restructuring, and what two reviews found](restructuring.md)** | R0-R8, paying for what is used and nothing else, and ten findings from two reviews |

**Two things to know before reading it.** The record was written while this
was called Project S3, and it still says so in places: the code was renamed
in one go late on (`R3` in the restructuring), and the record was left as it
was written, because rewriting it would make it a worse record.

And **the test counts moved twice, in opposite directions.** The record quotes
51 and 134, and later 51 and 135. Those came from counting every line of the
boot log that ends in `OK`, and three of those lines are not tests: ESP-IDF's
own `SPI SRAM memory test OK`, and the `[consumer]` and `[mbox]` demo tasks
reporting their own sums. Nothing regressed; the count was wrong, not the
firmware. The real figures were 48 and 132. They are 75 and 159 now because
stage 7's suites stopped being optional and a review added one more. The
per-stage numbers are left as they were written, because that is what was
measured at the time.

---

## What is verified, and on what


| stage | contents | state |
|---|---|---|
| 1 | hardware bring-up: memory check, panel ID, frame-rate benchmark, button test | **verified on hardware** |
| 2.0 | move from the Arduino core to bare ESP-IDF, unicore | **verified on hardware** |
| 2.1 | wake core 1 and run our code on it | **verified on hardware** |
| 2.2 | our own vector table and fault recorder for core 1 | **verified on hardware** |
| 2.3 | TCB, per-CPU scheduler, Xtensa context switch | **verified on hardware** |
| 2.4 | CCOMPARE0 tick, `k_sleep_ms`, deferred rescheduling | **verified on hardware** |
| 2.4b | **full preemption** - the tick switches tasks from inside the ISR | **verified on hardware** |
| 2.5 | the kernel's own allocator; task stacks come from it | **verified on hardware** |
| 2.6a | core 0 as a service processor, over a lock-free mailbox | **verified on hardware** |
| 2.6b | full SMP - the kernel scheduling both cores | **verified on hardware** |
| 2.7 | blocking mutex / semaphore / queue, priorities, stack guard | **verified on hardware** |
| 3.1 | SPI transfers off the CPU: queued + interrupt instead of polling | **verified on hardware** |
| 3.2 | framebuffer in PSRAM, clipped draw primitives, panel brought up correctly | **verified on hardware** |
| 3.3 | damage tracking: flush only the rectangles that changed | **verified on hardware** |
| 3.4 | one SPI transaction per rectangle, double-buffered staging | **verified on hardware** |
| 3.5 | 5x8 bitmap font, `fb_text` / `fb_text_bg`, one damage region per call | **verified on hardware** |
| 3.6 | buttons as an event stream: core 1 sampler, `k_queue`, core 0 consumer | debouncer **verified by script**; live presses awaiting a hands-on check |
| -O2 | build moved off -Og; stage 2 tests re-run; SMP sleep-claim race found and fixed | **verified on hardware** |
| 4 | OS services: event bus, app model, filesystem, settings, system log | **4.1-4.5 done** - see the Stage 4 table |
| 5 | userland - planned as below | **done** (5.1-5.5) |

Stage 5, planned (order 5.1, 5.2, 5.3, 5.5, 5.4):

| stage | contents | state |
|---|---|---|
| 5.1 | serial shell over USB: `ps`, `free`, `df`, `log`, `ls`/`cat`, `open`/`close`, `set`, `key`/`hold` (inject button events), `reboot` | **verified on hardware** |
| 5.2 | `k_task_kill`: force-close an app that never yields, and clean up after it (subscription, timers, streams, heap, an in-flight mailbox call into its stack); hold BACK kills after 2 s; shell `kill` | **verified on hardware** |
| 5.3 | task manager app and per-task CPU accounting (busy/idle/parked); `ps` with CPU; round robin fixed per priority level | **verified on hardware** |
| 5.3b | Tasks: a Performance page after the Windows Task Manager (CPU, memory, flash, 60 s graphs); shell `screenshot` + `tools/screenshot.py` | **verified on hardware** |
| 5.3c | memory: ended tasks' stacks returned at once; kernel pool 128 KB internal + 4 MB PSRAM for apps (`app_alloc`, freed when the app ends); Kernel/RAM/PSRAM pages with composition bars | **verified on hardware** |
| 5.5 | minimise: DOWN + BACK puts the app in the background, still running; Home lists it under "Running"; `app_can_start` refuses an app that would not fit (slots, kernel memory, declared PSRAM) | **verified on hardware** |
| 5.4 | launcher polish: app descriptions, storage and uptime in the status bar, "OK again" before clearing the log, screen-off timeout that wakes on a swallowed press | **verified on hardware** |
| 5.4b | housekeeping: the test suites split out of main.cpp into `src/tests/`, one file per area | **verified on hardware** |
| 5.4c | one UI toolkit for the apps' screens (`src/ui/`): lists, scrolling, value bars, "press it again" | **verified on hardware** |
| 5.4d | the limits, on purpose: a stack per app, timers and bus slots running out, a full filesystem | **verified on hardware** |
| 5.4e | no frames sent while the screen is off; a per-app ceiling on kernel memory | **verified on hardware** |

Stage 6, how the system looks (the user's list, in order):

| stage | contents | state |
|---|---|---|
| 6.1 | a boot screen: the panel stays dark through the self-tests, then a mark, the name and a spinner | **verified on hardware** |
| 6.2 | a background image on Home: `tools/mkimage.py`, RGB565 in flash, blended selection, shadowed text, a setting to turn it off | **verified on hardware** |
| 6.3 | the radio: what the chip can do, the channel plan, a scan, and a survey tool to compare antennas | **verified on hardware** |
| 6.4a | a keyboard for six buttons (`src/ui/keyboard.h`) and the notes app that uses it | **verified on hardware** |
| 6.4b | ~~an app that reaches the web~~ | cancelled by the user |
| 6.4c | external keyboard and mouse - USB host or BLE HID, and a hardware decision to make | not started |

Stage 7, apps the user installs:

| stage | contents | state |
|---|---|---|
| 7a-7c | ask the hardware whether it can run code it was not built with; the bytecode machine that answer forced; an ABI of nineteen system calls | **verified on hardware** |
| 7d-7e | the app file format, and installing one over the USB cable | **verified on hardware** |
| 7f | a little language and its compiler, `tools/sappc.py` | **verified on hardware** |
| 7h | the board installs an app on itself, and `esptool verify_flash` says the firmware was never touched | **verified on hardware** |
