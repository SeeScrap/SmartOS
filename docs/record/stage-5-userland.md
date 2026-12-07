# Stage 5 - userland

*Part of [the record](README.md) · [back to SmartOS](../../README.md)*

---

## Stage 5.1 - a shell on the serial console

The USB cable that carries the log now also takes commands: open any serial
terminal (`pio device monitor` works), type a line, press Enter.

```
s3> help
  help                 this list
  ps                   kernel tasks, then apps
  free                 internal RAM, PSRAM, the kernel heap
  df                   the filesystem
  log     [n]          the last n lines of the system log (20)
  ls      [path]       files under /fs
  cat     path         a file under /fs
  open    app          open an app and bring it to the front
  close   app          close an app
  set     [key value]  list the settings, or change one
  key     btn...       tap buttons: up down left right ok back
  hold    btn          press and hold a button
  reboot               restart the board
  apps: home input counter bounce scope snake hello settings log
```

It's how the system is looked at and driven without its buttons, which on
this board aren't wired yet, and it's how the later stage 5 tests get in.
`key` and `hold` publish the same `EV_INPUT` events the button sampler does
(source `EV_SRC_SHELL`), so the apps and the app manager can't tell them
apart: `hold back` closes the app in front, exactly like a finger would.

#### How it fits in

- **It runs in core 0's main loop** (`shell_poll()`), only after the boot
  tests finish. A command runs in the same context as the mailbox handlers, so
  it can call `slog()`, `settings_set()` and `app_start()` without any new
  locking. A line typed during the boot tests waits; USB flow control holds it
  on the PC.
- **Input comes straight from the USB Serial/JTAG receive FIFO**, with IDF's
  low-level functions. No driver is installed, so output, both core 0's stdio
  and core 1's ROM console, works exactly as before.
- **Files: only under `/fs`.** A path outside it, or one with a `..`
  component, is refused.
- **Commands that change something are logged**: `open`, `close` and `set` go
  to the system log with the tag `shell`, and `reboot` with `sys`, so it's
  written to flash before the restart. `log` after the next boot shows who
  rebooted it.
- The longest a command holds up core 0's loop, measured: `cat` of the full
  32 KB `log.1.txt`, 139 ms from Enter to the next prompt.

`ps` also gained a column: each app's **input** events, counted by the
runtime apart from its timers and system events.

#### Tests

`tools/shell_test.py` (run with PlatformIO's Python, which has pyserial)
resets the board, waits for the prompt, and types what a person would:

```
shell up 10.2 s after reset

  help                               13 of 13 commands listed; answered in 61 ms   OK
  ps                                 task table, and Home running with focus       OK
  free                               236 KB free / 8037 KB free                    OK
  df                                 /fs  100 KB used of 12160 KB                  OK
  ls                                 log.txt and settings in /fs/sys               OK
  paths outside /fs refused          5 of 5                                        OK
  cat                                backlight=100                                 OK
  set: list                          backlight       100   (5..100)                OK
  set: change, clamp, refuse         50; 500 -> 100 clamped; abc and nosuch refused OK
  set: saved to flash                backlight=60 on flash 1.6 s later             OK
  open                               counter opened, id 1; ps: running, focus      OK
  key reaches the focused app        counter got 6 input events for 3 taps (want 6) OK
  hold back closes it                counter gone, Home in front                   OK
  open/close refusals                unknown app; Home; an app that is not open    OK
  log n                              6 lines; the shell's own open is logged       OK
  log (default 20)                                                                 OK
  unknown command                                                                  OK
  overlong line                      150 characters                                OK
  backspace                          'psx' + DEL runs ps                           OK
  CR LF is one Enter                 1 prompt(s)                                   OK
  cat a whole log                    3151 bytes in 62 ms                           OK
  reboot                             back in 8.6 s; the log says why               OK
```

Three runs in a row, all OK. The boot self-tests with the shell in: 37 OK,
0 FAIL.

#### What this stage found

**The prompt never reached the PC.** On the first run the test timed out
waiting for `s3> `. Timestamped, it arrived 15 s late, glued to the front of
the next heartbeat line. The USB Serial/JTAG port only sends at a newline or
when a 64-byte packet fills, and a prompt, like the echo of each typed
character, ends in neither. Flushing the hardware FIFO alone changed nothing:
the bytes were still in newlib's stdout buffer, which behaves line-buffered
here despite `log_init`'s `setvbuf(_IONBF)`. `push()` now does both,
`fflush(stdout)` and then the FIFO flush.

**A check that couldn't fail.** "key reaches the focused app" first asked for
at least 6 events for 3 taps, and passed with 10. The counter's 500 ms cursor
blink counts as events too, so it would have passed with no taps at all. The
runtime now counts input events separately, and the check wants exactly 6.

**The build problem from the 4.5 follow-up wasn't fully solved** (the cause guessed at below was wrong; stage 5.3 found the real one: the editor's own build). Deleting the
whole build folder cut the failures a lot, but 2 of 10 fresh builds still
failed. The one whose output was kept says why: `Could not open file for
write ... CMakeCXXCompiler.cmake.tmp: Permission denied`, a file CMake had
just created, held open by another program on the PC. That points to Windows
Defender's real-time scan or an indexer, not the build. The same build run
again went through. The earlier "file does not exist" failures fit the same
cause. Excluding the project folder and `~/.platformio` from real-time
scanning should end it. That's a decision for whoever owns the PC, so the
notes in `platformio.ini` say to rerun the build and keep the output.

## Stage 5.2 - killing an app that will not stop

Until now closing an app was a request: `app_stop` sends `SYS_STOP`, and the
app ends at its next event. An app stuck in a loop never reads another event,
so it couldn't be closed at all (the 4.3b note that left this open). Now:

- **Hold BACK** still asks first. An app that hasn't ended
  `APP_STOP_GRACE_MS` (2 s) later is killed, and the log says so:
  `hog did not close within 2000 ms of being asked - killing it`.
- **`kill <app>`** in the shell ends one at once.

#### The kernel: `k_task_kill`

A task can be killed wherever it is:

| where it is | what happens |
|---|---|
| READY, SLEEPING or BLOCKED, on no core | ends at once |
| running on core 1 right now | flagged; `k_yield` ends it at its next switch-out, at the latest the next tick (measured: 1-2 ms) |

Three details make it safe:

- **ZOMBIE, not DEAD.** A DEAD task's stack goes back to the heap as soon as
  the next `k_task_create` takes its slot. A killed task may have had a
  mailbox call in flight whose request, and answer buffer, are on that stack.
  So a killed task becomes `K_ZOMBIE`, which is never reused, until its
  mailbox slots are cleared and `k_task_reap` makes it DEAD.
- **Out of its wait set.** Wait sets hold one bit per task id. A killed task
  left in one would take a wake-up meant for a real waiter. `block_on` now
  records which set a task is waiting in, and the kill removes it.
- **(id, generation).** Every task gets a new generation number when it's
  created, so a kill, or a status check, aimed at a task whose slot has since
  been reused can't hit the new occupant.

#### The mailbox: `kmbox_forget`

Every slot now records the task that posted it. The owner is set while
preemption is held from the claim onwards, so a poster can't be killed
between claiming a slot and putting its name on it. When a task has been
killed, its slots are cleared:

- CLAIMED: freed
- POSTED: withdrawn, so the job never runs
- DONE: freed; nobody will read the answer
- RUNNING: never happens here (see below); if it ever did, the task wouldn't
  be reaped until it finished

Kills only run from core 0's main loop (the shell, the stop watchdog), never
from inside a mailbox handler, so no job can be RUNNING when this happens.

#### The app runtime: one way out

Cleanup (streams, subscription, state block, slot) used to be the last thing
an app's own task did, which a killed app never reaches. Now it all happens in
`app_poll()` on core 0's main loop, and only once the task is known never to
run again, whether it ended or was killed. An app killed in the middle of
`draw()` still holds the screen, so the runtime records who claimed it and
hands it back. Slots now go FREE, then STARTING, then LIVE, and `app_poll`
only judges LIVE ones, never a context `app_start` is still filling in.

#### Tests

`-D SMARTOS_TEST_APPS` adds apps built to be killed (`app_killtest.cpp`, not
registered): one spinning in `init`, one spinning inside `draw()` while
holding the screen, one sleeping in a loop, and one reading a file in a loop
into a buffer on its own stack.

```
  kill: spinning               was RUNNING, killed pending (was running), slot free in 1 ms, stopped: yes OK
  kill: sleeping               was SLEEPING, killed at once, slot free in 0 ms, stopped: yes OK
  kill: blocked, then reopen   was BLOCKED, killed at once, slot free in 0 ms; reopened: value 3, 6 inputs OK
  kill: mid-draw               was RUNNING, killed pending; screen handed back 1, frames after 2, focus Home OK
  kill: mailbox call in flight was RUNNING, killed pending; its slots: 0 claimed, 1 posted, 0 answered;
                               mailbox 8/8 empty; 71 reads before OK
  hold BACK on a stuck app     gone 2003 ms after hold BACK (grace 2000); the log says why: yes OK
  Home refused                 app_kill(Home) = -2 OK
  nothing left behind          20 kills, 0 failed; heap 41536 -> 41536 B used; tasks 5 -> 5; apps 1 -> 1;
                               mailbox 8/8 empty OK
```

The whole test build, twice: 80 OK, 0 FAIL. For the mailbox case, core 0 is
kept away from the mailbox for 20 ms first, so the killed app's call is
sitting there POSTED, the case that matters.

**With and without the mailbox cleanup.** `-D SMARTOS_TEST_KILL_NOFORGET` skips
`kmbox_forget`:

```
  kill: mailbox call in flight ... its slots: 0 claimed, 0 posted, 0 answered; mailbox 7/8 empty FAIL
  nothing left behind          ... mailbox 7/8 empty FAIL
```

Without it, core 0 ran the dead app's job into its stack and left the slot
DONE forever: one of the eight mailbox slots lost for good, on every kill of
an app that was mid-call.

Regression after the kernel and mailbox changes, each its own build:
`SMARTOS_TEST_MBOX_STRESS` 1000 sums, 0 wrong, 40 of 40 timeouts accounted for,
mailbox empty after; `SMARTOS_TEST_SLEEP_CLAIM` 3000 sleeps, 0 times a second copy;
`SMARTOS_TEST_APPHOG` 82 OK, 0 FAIL, bounce holding 50 frames/s beside the hog, and
the hog now killed when the test apps are closed. Default boot 37 OK, 0 FAIL;
`tools/shell_test.py` all OK with its new `kill` check.

#### What this stage found

**Every app was killed the instant it was asked to close.** The first test
run showed "did not close within 2000 ms" 0.3 s after the request. The stop
time is stored as `k_millis() | 1`, so that 0 can mean "not asked". That can
be 1 ms ahead of the clock, and `k_millis() - stop_ms` as unsigned then reads
about 4 billion. The same run killed the settings app mid-test the same way.
The comparison is signed now.

**A test that assumed its starting point.** "Brightness via the app" expects
three LEFT presses to take the backlight from 100 % to 70 %. It never set 100
itself, and one run found 75 on flash, which made it 45. Where the 75 came
from isn't known: the log lines that would say had already rotated out. The
test now sets 100, and waits for it to be saved, before it starts.

**A measurement taken in the wrong window.** The mid-draw check counted
frames only after `kill_one` returned, and Home's one redraw had already been
flushed inside it: "frames after 0" while the screen had in fact been handed
back. It now counts from before the kill.

**Build flakiness again:** one fresh configure failed with
`FileNotFoundError: ... component_requires.temp.cmake`, a file CMake had just
written. That's the same pattern as the 5.1 note: another program holding
files the build just created. The retry went through.

## Stage 5.3 - the task manager, and what it found

**Tasks** (in Home) refreshes once a second. At the top: how core 1's time
split over the last second (busy, parked, idle) and how much of the kernel
heap is in use. Below that, one row per open app: its share of core 1, its
stack high-water mark out of 2 KB, the input events it has received, and the
events dropped because its queue was full. Last, the kernel's own tasks on
core 1 (the input sampler, the app manager, the timer service) with their
shares.

- **OK** asks the chosen app to close; stage 5.2's 2 s rule kills it if it
  can't hear the request.
- **RIGHT twice** kills it now. The first press only arms, and names the app,
  so one stray press can't kill anything.

The task manager runs on core 1, and kills may only happen on core 0's main
loop, so it uses `app_kill_request()`: it marks the app, and `app_poll` does
the kill on its next pass.

`ps` in the shell shows the same figures: each task's share of core 1 since
the previous `ps`, its total CPU time, and a line for the core as a whole.

#### Where the time goes: the kernel's own accounting

Each core charges the task it's running every time it switches it out, and on
every tick. The tick is what catches a task that has a core to itself: it's
never switched out, so without the tick it would never be charged at all. Two
kinds of time are kept apart from any task:

- **idle**: the scheduler's `waiti` wait, when nothing can run;
- **parked**: time core 1 spends held in the park interrupt while core 0
  writes flash (stage 4.3a). Without this, a flash write would be billed to
  whichever app happened to be running.

So for core 1, busy + idle + parked is all of its time, and busy is the sum
of its tasks. Both are checked. Core 0 isn't shown: FreeRTOS switches its
tasks without the kernel seeing, so the kernel's figures for it would describe
almost nothing.

All of it runs in IRAM, including the part inside the park interrupt, which
runs with the flash cache off.

#### Tests

`-D SMARTOS_TEST_APPS`:

```
  core 1 books balance         busy 0.3% idle 5.4% parked 94.2%; sum vs wall clock +0 per mille OK
  busy = sum of its tasks      core-1 tasks 936998 vs busy 936217 cycles: +0 per mille OK
  system at rest               busy 0.6% with only Home open OK
  one spinning app             spin 99.5% of core 1; busy 100.0% OK
  two spinning apps            spin 49.4%, hog 49.3% OK
  three spinning apps          spin 33.2%, hog 33.1%, spin again 33.2% OK
  task manager                 shows spin 49.3%, hog 49.8%, busy 100.0%; "RIGHT again to kill spin", then gone in 1 ms OK
  close from the task manager  "asked hog to close"; gone 1916 ms later OK
  a sleeping app               sleeper (awake every 5 ms) 0.1% OK
```

"Books balance" is measured against `esp_timer`, over a second in which a
16 KB file is written every 100 ms. That load keeps core 1 parked **94 %** of
the time, which is worth knowing on its own: flash writing that heavy leaves
apps on core 1 almost nothing. The whole test build: 88 OK, 0 FAIL.

#### What this stage found

**The scheduler starved the third task at any priority level.** The first run
of the task manager test failed: the task manager never ran. `ps` showed it
READY for three seconds with **0 ms** of CPU and its stack untouched, while
two spinning test apps split core 1 between them. Measured on its own, three
identical spinning apps got:

```
before:  three spinning apps   spin 49.7%, hog 49.9%, spin again 0.0%   FAIL
after:   three spinning apps   spin 33.2%, hog 33.1%, spin again 33.2%  OK
```

`pick_next` kept **one** round-robin cursor per core: scan from it, take the
best priority seen, move the cursor to the winner. Its comment said that kept
round robin fair within each level. It didn't. The input sampler is HIGH and
wakes every 2 ms; every time it was picked, the cursor jumped to its low slot
number, so the next scan for a NORMAL task started from the bottom of the
table again. The first two NORMAL tasks took turns, and a third never came
up. This has been in the kernel since priorities arrived in stage 2.7. Two
tasks at a level looked fair (47/48 % in 4.3b) only by luck of where they sat
in the table. Now each priority level keeps its own place in the rotation,
and serving a higher level leaves it alone.

This is the first time more than two CPU-bound apps shared core 1. Stage 5.5
(apps kept running in the background) would have hit it at once.

**Regression, after the scheduler change**, each its own build:
`SMARTOS_TEST_SLEEP_CLAIM` 3000 sleeps, 0 times a second copy;
`SMARTOS_TEST_MBOX_STRESS` 1000 sums, 0 wrong, mailbox empty after;
`SMARTOS_TEST_APPS` + `SMARTOS_TEST_APPHOG` 91 OK, 0 FAIL, with bounce at 50 frames/s
beside the hog; `SMARTOS_TEST_EVBUS` 4000 events to each subscriber, 0 lost, 0 out
of order. Default boot 37 OK, 0 FAIL; `tools/shell_test.py` all OK, with a new
check that `ps`'s busy, parked and idle add up to 100 %.

**The event-bus timer test had been measuring flash writes.** Its 20 ms timer
came out up to 13-17 ms late, against a 4.2 limit of 2 ms. The new accounting
showed why: every time, core 1 had been parked 30-36 ms (one sector erase)
just before the late event. Since 4.5 the system log writes flash every couple
of seconds, and the timer service can't run while core 1 is parked. The test
now holds the timer to lateness beyond the park before each event, and
accepts an event covering two periods only where a park that long explains
it. Four runs: at most **0 ms** beyond the parks, every merged event explained.

**The build failures were never Windows Defender.** The notes in 5.1 and 5.2
guessed at another program holding files the build had just written. This
stage caught it: with the project open in VS Code, the PlatformIO extension
starts a build of its own (`platformio project init --ide vscode`, then scons,
CMake and the partition tool) within a second of platformio.ini being touched,
in the same `.pio/build` folder. It ran for 94 s once. Every build flag change
here edits platformio.ini, so every test-build switch raced it. Now builds wait
for the editor to go quiet first. The notes in platformio.ini say so, and name
the setting that turns this off: `platformio-ide.autoRebuildAutocompleteIndex`.

## Stage 5.3b - a Performance page, after the Windows Task Manager

**Tasks** now has two pages; LEFT switches between them. The process page is
unchanged. The new one is laid out like the Performance tab of the Windows
Task Manager:

| performance: CPU | performance: flash | processes |
|---|---|---|
| ![CPU](../screens/tasks_perf_cpu.png) | ![Flash](../screens/tasks_perf_flash.png) | ![Processes](../screens/tasks_processes.png) |

(Real screens, taken from the board with the new `screenshot` command, with
scope open in the background; retaken after 5.3c split Memory into three. The graphs sit low because the system is
nearly idle; the flash graph's blip is the system log being written.)

- **Down the left:** CPU, Memory and Flash, each with its value now and a
  small graph. UP/DOWN picks one. Nothing on this page closes or kills
  anything.
- **On the right:** the chosen one's last 60 seconds, newest at the right
  edge, with a grid every 25 % and every 10 s, as in Windows. Colours follow
  Windows too: CPU blue, memory purple, disk (here flash) green. The details
  are underneath:
  - **CPU** (core 1): in use, idle, parked; tasks and apps; context switches
    a second; uptime.
  - **Memory:** the kernel heap (what apps and task stacks are allocated
    from), its largest free block, and the free internal RAM and PSRAM.
  - **Flash:** how much of the time core 1 was parked for flash work;
    flash operations a second and since boot; storage used.

Free RAM, PSRAM and storage can only be asked of IDF, which core 1 must not
call. So a small `os/sysinfo` module has core 0's main loop ask twice a second
(storage every 10 s, since working it out reads flash), and hands core 1 a
consistent copy through a sequence number.

#### `screenshot`, and seeing the screen from the PC

The shell's new `screenshot` command sends the framebuffer as hex, one row per
line. `tools/screenshot.py shot.png [commands...]` types the commands first
(`"open tasks" "key left"`), then saves the screen as a PNG. That's how the
page above was checked by eye, and where its first layout problem was found:
the Flash page's subtitle ran into the "100%" beneath it and read "core 1
parked for 100%".

**Opening the serial port reset the board.** pyserial raises DTR and RTS as it
opens a port, and on this chip's USB port that is a reset. So every
screenshot rebooted the board, and the app it was meant to capture was gone.
`tools/shell_test.py` had never noticed, because it resets on purpose anyway.
The port now opens with both lines low. The deliberate reset then stopped
working: Windows' USB serial driver only sends an RTS change along with a DTR
write, which opening the port had been providing by accident. `reset()` now
writes DTR again after each RTS change, as esptool does.

#### Tests

`-D SMARTOS_TEST_APPS`, with a spinning app and flash writes to drive the graphs:

```
  performance page             page 1, 3 samples; cpu 99.2%, memory 66.8% (heap 66.8%), flash 84.1%;
                               px blue 1208, purple 1085 OK
  back to processes            LEFT again: page 0 OK
```

The pixel counts are the graph colours actually on the panel's framebuffer.
Test build 91 OK, 0 FAIL. Default boot 37 OK, 0 FAIL. `tools/shell_test.py`
all OK, including a new check that `screenshot` sends 240 rows of 320 pixels.

## Stage 5.3c - memory: stacks returned, a bigger pool, PSRAM for apps

The Memory graph of 5.3b showed the kernel heap 70 % full with almost nothing
open. The question was why, and how anything else would fit. Measured:

```
before:  13 ended task(s) still holding their stacks: 29952 bytes of kernel heap
         kernel heap   41536 B used of 65200 B            (Home only)
         internal RAM  231 KB free, largest block 160 KB;  PSRAM 8037 KB free
```

The heap was a 64 KB array fixed at build time. It was sized for the stage 2
demos and never revisited, while 231 KB of internal RAM and almost all of the
8 MB PSRAM sat unused. **72 % of what it held was waste:** a task can't free
the stack it's standing on, so a dead task's stack went back only when its slot
was reused, and the thirteen tasks the boot self-tests finish never had theirs
reused.

What changed, as agreed:

1. **Ended tasks' stacks go back at once.** Core 0's main loop returns a DEAD
   task's stack as soon as no core is on it (`k_free_dead_stacks`). Killed
   (ZOMBIE) tasks still wait for their mailbox slots to be cleared (5.2).
2. **The kernel's pool is 128 KB of internal RAM**, taken from ESP-IDF at
   boot.
3. **A second pool, 4 MB of PSRAM, for apps' large data**: sample buffers,
   maps, images. Apps call `app_alloc(c, bytes)` and `app_free(c, p)`. Every
   block carries its owner, so when an app ends, whether it closed or was
   killed, everything it took comes back (`kheap_free_owner`). Stacks, and
   anything the kernel touches with the flash cache off or uses for atomics,
   stay in internal RAM.
4. **The Performance page shows all three memories**: Kernel, RAM and PSRAM
   each get an entry on the left, a 60 s graph, and a composition bar like
   Windows', split into what the memory is made of. The kernel pool: task
   stacks, app state, the kernel's own, free. Internal RAM and PSRAM: the
   kernel pool's used part, its spare part, ESP-IDF (and the screen buffer),
   free. "In use" counts the kernel pools' spare room as free: it's taken from
   ESP-IDF, but holds nothing yet.

```
after:   kernel heap   11584 B used of 130928 B            (Home only)
         0 ended tasks hold stacks;  PSRAM pool 4095 KB for apps
```

| Kernel | RAM | PSRAM |
|---|---|---|
| ![Kernel](../screens/tasks_perf_kernel.png) | ![RAM](../screens/tasks_perf_ram.png) | ![PSRAM](../screens/tasks_perf_psram.png) |

(Real screens from the board. The first version of the key under the bar had
two columns, and the screenshots showed their labels running into each other,
so it's one column with right-aligned sizes now.)

#### Tests

Every boot now checks the pools exactly: every byte of each region is either
a block header or a payload, and no ended task holds a stack.

```
  kernel memory                internal 11584 of 130928 B used, psram 4095 KB pool; 0 ended tasks hold stacks OK
```

`-D SMARTOS_TEST_APPS` adds an app that takes 1 MB of PSRAM, writes a pattern
through it and reads it back, then asks for 3.5 MB more, which can't fit:

```
  app PSRAM                    1 MB ok: 1, 3.5 MB refused: 1; held 1048576 B; after close 0 -> 0 B,
                               held again 1048576, after kill 0 B OK
  performance page             page 1, 3 samples; cpu 99.1%, kernel 14.1% (heap 14.1%), ram 32.4%,
                               psram 1.8%, flash 82.5%; px 1147/1315/1216/1106 OK
  nothing left behind          20 kills, 0 failed; heap 11584 -> 11584 B used; tasks 5 -> 5 ... OK
```

Test build 93 OK, 0 FAIL, twice. Regression, each its own build:
`SMARTOS_TEST_SLEEP_CLAIM` 0 second copies in 3000 sleeps; `SMARTOS_TEST_EVBUS` 4000
events to each subscriber, 0 lost, 0 out of order; `SMARTOS_TEST_MBOX_STRESS`
0 wrong in 1000 sums, mailbox empty after; `SMARTOS_TEST_APPS` + `SMARTOS_TEST_APPHOG`
95 OK, 0 FAIL. Default boot 38 OK, 0 FAIL; `tools/shell_test.py` all OK.
With the pools taken, ESP-IDF still has 166 KB of internal RAM and 3.9 MB of
PSRAM free.

#### What this stage found

**The first version reset the board on every boot.** Core 0 hung inside
FreeRTOS with interrupts masked, and the interrupt watchdog fired. The value
it was stuck on, FreeRTOS's pending-tick count, is a plain FreeRTOS variable,
so something had broken FreeRTOS's state. Bisected on the board:

| variant | result |
|---|---|
| new allocator, dead-stack return switched off | panics |
| new allocator, internal pool as a static array | panics |
| new allocator, no PSRAM pool | panics |
| **old allocator**, everything else new | **0 panics** |

The cause: `k_init`, which sets up the heap, runs on **core 1**, not core 0
as I had assumed, and the new `kheap_init` called ESP-IDF's
`heap_caps_aligned_alloc` from there. That breaks the rule this project has
kept since stage 2.5: core 1 never takes a FreeRTOS or ESP-IDF lock. Every
panicking variant still called ESP-IDF from core 1 for at least one pool; the
old allocator never called it at all. Now core 0 reserves and lays out both
pools (`kheap_reserve`) before it starts core 1, and core 1 does nothing but
use them.

**Waiting for the editor wasn't enough either.** Stage 5.3's fix for the
build failures was to wait until the VS Code PlatformIO extension had
finished its own build before starting one. During this stage's regression
runs, two CMake configures ran into the same folder again: the extension also
starts a build (`load_build_metadata`) when the build folder itself changes,
and a fresh build starts by deleting it. Now command-line builds don't share
the folder at all. They set `PLATFORMIO_BUILD_DIR=.pio/cli`, and the editor
keeps `.pio/build` to itself. The notes in platformio.ini say so.

## Stage 5.5 - minimise: apps that keep running in the background

Holding BACK closes an app. **Holding DOWN and pressing BACK** now puts it in
the background instead: it keeps running - its timers, its sensor stream, a
recording in progress - while Home comes to the front and lists it under
**Running**, where OK brings it back exactly as it was.

![Home](../screens/home_running.png)

(Real screen: scope and counter both minimised.)

Because several apps can now be open at once, an app is only started if
there is room for it, and Home says so when there isn't.

#### The chord, without swallowing DOWN

A chord needs the first button held before the second arrives, and DOWN is
also an ordinary key. So a DOWN **press** is held back for `APP_CHORD_MS`
(150 ms) to see whether BACK follows:

- a **tap** is not delayed at all - its release flushes the held press
  immediately, so lists and counters feel the same as before;
- only a DOWN that is really **held** waits, and only by 150 ms;
- if BACK arrives inside the window, it's the chord: the app is minimised,
  and the rest of that gesture (the DOWN release, the BACK release) belongs to
  the gesture, not to whatever is in front afterwards.

The app manager keeps a 30 ms timer only while a press is waiting, so nothing
polls when nobody is holding anything.

**Minimised apps keep running, and each app decides what that means.** The
runtime already tells an app when it loses the screen (`SYS_FOCUS_LOST`,
`c->focused`), which is how snake pauses itself while a logger or the scope
carries on recording. Minimising uses the same path, so no app needed
changing.

#### Room to open

`app_t` gained `psram_max`: the most PSRAM that app may hold through
`app_alloc`. `app_can_start()` checks, before anything is created:

- a free app slot (`APP_MAX` is 8);
- the kernel pool can hold its stack and state, with `APP_MEM_RESERVE`
  (8 KB) left for the kernel itself;
- the PSRAM it declared is free **after** what the open apps were promised.
  An app that is running keeps its budget even if it hasn't taken it yet -
  otherwise opening a second app could leave the first unable to allocate
  what it was told it could have.

`app_alloc` holds each app to its own budget, so the promise is real. Home
shows the reason on the screen and starts nothing: "bigger: not enough PSRAM".

`min` in the shell sends the chord, for driving this without wired buttons.

#### Tests

`-D SMARTOS_TEST_APPS`:

```
  DOWN+BACK minimises          focus Home, counter still open: yes, 2 events while minimised OK
  Home switches back to it     Home selects "counter"; back in front: yes, value 2 (was 2) OK
  a tap is not delayed, a hold waits   tap: 2 -> 1 in 60 ms; held: 1 at 80 ms, 0 at 230 ms OK
  no room: refused, not started        bigger: refused (start returned -1), 2 apps open,
                                       kernel says "not enough PSRAM" OK
  room again once it closes    after bigbuf closed: OK
```

Two test apps carry the budgets: `bigbuf` declares 2 MB and takes 1 MB,
`bigger` declares 3 MB - which no longer fits beside it, and is refused
before anything starts. Test build 98 OK, 0 FAIL, twice; default boot 38 OK,
0 FAIL; `tools/shell_test.py` all OK, including a check that `min` leaves the
app running with Home in front.

#### What this stage found

**Home drew a row past the bottom of its list.** The screenshot showed the
last row sitting over the two help lines at the bottom of the screen. The
draw loop started any row whose top was above the list's end, without asking
whether the whole row fitted. It now stops at the last row that fits. Worth
noting that this was invisible to every automatic check - only the picture
showed it.

## Stage 5.4 - the launcher, finished off

![Home](../screens/home_about.png)

- **Every app says what it is.** `app_t` gained `about`, one line, shown under
  the list for whichever row is chosen. A test holds every registered app to
  having one, and to it fitting the screen.
- **The status bar carries the two things worth a glance from inside any app**:
  how much room is left on the filesystem, and how long the board has been up,
  beside the number of apps open.
- **Clearing the system log asks first.** OK arms it and says "OK again to
  clear the log"; any other key cancels with "not cleared". It's the only
  action here that cannot be undone.
- **The screen switches itself off** after the `screenoff` setting's seconds
  with no button pressed (60 by default, 0 means never). Apps keep running in
  the dark - a scope goes on recording - and the press that wakes it is
  swallowed, the way a phone does it.

#### Who turns the backlight on

Core 0 owns the backlight and the clock; core 1 sees the buttons first. So
core 0 decides when to switch off, and the app manager on core 1 asks it to
wake through the mailbox (`screen_wake_k`) and swallows the press that did it.

#### Tests

`-D SMARTOS_TEST_APPS`:

```
  every app says what it is    10 apps, 0 without a line, 0 too wide OK
  clearing the log asks first  "OK again to clear the log" then "not cleared";
                               log 13264 -> 13264 -> 34 bytes OK
  screen off, and the press that wakes it   off after 1967 ms (duty 0), woke to duty 1023;
                               counter 0 -> 0 -> 1 OK
  0 means never                screenoff = 0: 0 switch-offs in 2.5 s idle OK
```

The log check proves the first OK really does nothing: the log is the same
size after it, and only shrinks after the second. The screen check reads the
PWM duty on both sides, and the counter shows the waking press was swallowed -
it moves on the next press, not that one. Test build 102 OK, 0 FAIL; default
boot 38 OK, 0 FAIL; `tools/shell_test.py` all OK.

#### What this stage found

**The press that woke the screen also reached the app.** The counter went up
by one when the press was only meant to light the screen. Core 0 watches the
buttons to know when the board was last used, and it was waking the screen
itself; by the time the app manager on core 1 looked, the screen was no longer
off, so it passed that press on as an ordinary one. Now core 0's watching only
restarts the idle clock. Waking happens on core 1's request, and core 1 is
then the one that swallows the press. The check reads the counter either side:
`counter 0 -> 0 -> 1`.

## Stage 5.4b - the tests move out of main.cpp

main.cpp had reached 3,907 lines. About two thirds of it was test script: the
boot sequence and everything this firmware claims about itself, interleaved.
Adding a check meant scrolling past the kernel's demo tasks to find the right
`#ifdef`, which is how a file stops being read at all.

The suites now live in `src/tests/`, one file per area, and main.cpp is the
boot sequence again:

| file | lines | what it holds |
| --- | --- | --- |
| `src/main.cpp` | 1,696 | boot, core 1's demo and kernel-test tasks, the system loop |
| `tests/harness.h/.cpp` | 139 | what every suite shares: `sdk_case`, `pump`, `press`/`tap`, `wait_gone`, `count_colour`, `log_has` |
| `tests/tests.h` | 37 | every suite's entry point, in one place |
| `tests/test_input.cpp` | 195 | the debouncer, fed a script (3.6) |
| `tests/test_evbus.cpp` | 129 | the event bus's rules (4.2a) |
| `tests/test_gfx.cpp` | 478 | damage tracking, one transaction per rectangle, the font (3.3-3.5) |
| `tests/test_sdk.cpp` | 226 | the app SDK, by script and live (4.3c) |
| `tests/test_apps.cpp` | 234 | the app model, the launcher, the hog (4.3b) |
| `tests/test_fs.cpp` | 118 | files from an app on core 1 (4.4) |
| `tests/test_sys.cpp` | 973 | settings and the log, kill, the task manager, minimise, 5.4 (4.5-5.5) |

Two things were needed to make the cut possible at all. `src/system.h`
publishes the only two things a test wants from the boot file - `system_pass()`,
one turn of core 0's loop, and `system_fb()`, the panel to count pixels in - so
no test reaches into main.cpp's statics any more. And the files that open apps
put their whole body inside `#ifdef SMARTOS_TEST_APPS`, so a normal build compiles
them to nothing: the default firmware is 379,977 bytes of flash, the same
figure as before the move.

#### What this stage found

**`-D SMARTOS_TEST_APPHOG` stopped implying `-D SMARTOS_TEST_APPS`.** The line that made
one mean the other sat at the top of main.cpp, where it had always been enough.
Once the suites were their own translation units they never saw it, so the app
build's files compiled empty and the link failed on seven undefined suites. It
lives in `tests/tests.h` now, which every test file includes first. Worth
keeping in mind for any flag that two files have to agree on.

**A check on the CPU graph was reading whichever second it landed in.** The
app-test run failed once on `performance page` with `cpu 86.9%` where it wanted
95%, then passed on a re-run of the same firmware. Nothing to do with the move:
a flash write parks core 1 for as long as it takes, and that time belongs to
nobody - if a log flush lands in the sampled second, the spinning app cannot
have all of it. The check now takes the best second out of up to six, so what
it claims is what was always meant: a second with the spin app and no flash in
it is a second entirely its own. Re-run: `cpu 99.9%`.

#### Tests

Nothing about what is checked changed, which is the point - the same suites,
the same numbers:

```
default boot          38 OK, 0 FAIL      (flash 379,977 B, unchanged)
-D SMARTOS_TEST_APPS      102 OK, 0 FAIL
-D SMARTOS_TEST_APPHOG    104 OK, 0 FAIL      bounce 49 -> 51 frames/s with the hog,
                                         sampler 490 -> 501 passes/s
-D SMARTOS_TEST_SLEEP_CLAIM                   builds (a kernel-test build compiles
                                         the suites the same way a default one does)
tools/shell_test.py   all OK
```

## Stage 5.4c - one toolkit for the apps' screens

Four apps had grown their own copy of the same three things, and the copies had
drifted:

| | Home | Settings | Tasks | Log |
| --- | --- | --- | --- | --- |
| a list with UP/DOWN | scrolls, skips headers | `% ROWS` | `% n`, no scrolling | window over the lines |
| a value bar | - | its own | its own, multi-part | - |
| "press it again" | - | `bool confirm` | `int armed` | - |

The bug stage 5.4 found - a row drawn past the bottom of the list - existed
only in Home's copy, and there was no way to tell whether the others had it
too, because none of them was the same code.

[src/ui/ui.h](../../src/ui/ui.h) is that code, once: `ui_list_move` (wrap, skip the
rows that cannot be chosen, scroll only as far as it must), `ui_list_begin` /
`ui_list_next` (walk the rows that fit - a row that would cross the bottom is
not drawn at all), `ui_scroll`, `ui_row_bg`, `ui_title`, `ui_help`, `ui_bar`
and `ui_confirm`. It is not a widget tree and not a theme: the apps still draw
their own screens, and the task manager's graphs and composition bars are
still its own.

#### What it did and did not save

The four apps are within a few lines of where they started - Home lost 14
lines, Settings gained 5, Tasks 16, the log 1 - and the toolkit itself is 266
lines with its comments. So this is not a saving in lines. What changed is
that the list logic exists once, with a test of its own, instead of four
versions of which three were never checked.

#### Tests

Seven new cases on every boot ([src/tests/test_ui.cpp](../../src/tests/test_ui.cpp)),
because these rules are now everyone's:

```
  headers are skipped          step 0 -> 1, DOWN -> 2 (2 is a header's neighbour) OK
  the ends wrap                DOWN from 8 -> 1, UP from 1 -> 8               OK
  scrolls to the chosen row    top 3, 6 rows drawn, last ends at 100 of 100   OK
  a row that half fits is not drawn 2 of 4 rows of 20 in a box of 50, bottom 40 OK
  scrolling clamps             UP at the top 0, 20 x DOWN over 30 lines -> 11 OK
  the bar clamps               200% 500 px, 50% 250 px, -5% 0 px              OK
  two presses, same subject    "RIGHT again to kill spin", other 0, second 1, cancel 0 OK
```

And because a refactor of drawing code should change no pixels, every screen
was photographed through `tools/screenshot.py` before and after and compared
pixel by pixel. Home: **not one pixel** different in the app area. Settings:
24 pixels, all of them the boot number (#438 -> #440). Tasks and Performance:
only the live figures - a percentage, a byte count. The app build came through
the move with the 102 cases it had, unchanged, and the boot with its 38 - then
these seven joined both, making 45 and 109.

## Stage 5.4d - the limits, on purpose

Every one of these was a number in a header with nothing that ever reached it,
so what happened at the limit was a guess.

| limit | what it is | what happens now |
| --- | --- | --- |
| the stack | `K_STACK_SIZE`, 2 KB for every app | an app names its own in `app_t.stack` |
| the timers | `EVBUS_MAX_TIMERS`, 8 for the system | refused, logged with the app's name, counted |
| the bus | `EVBUS_MAX_SUBS`, 12 slots | `app_can_start` says "no room on the event bus" |
| the pool | 128 KB of internal RAM | refused before anything is created |
| the disk | 12 MB of LittleFS | `FS_ERR_FULL`, and the log says what it lost |

**A stack per app.** `k_task_create_stack` takes the size, rounds it to 16
bytes and holds it to `K_STACK_MIN`..`K_STACK_MAX` (1 KB..16 KB);
`k_stack_bytes_for` is that same arithmetic, public, so admission can ask for
the true figure before finding the memory. `app_t.stack` is 0 for every app
here, which still means 2 KB - what changed is that an app *can* say
otherwise, and that the task manager's stack column is now a real figure
against a real size rather than against a constant.

**A refusal an app can hear.** `app_timer` used to hand back a bare -1. An app
that did not check simply never ticked again, with nothing anywhere to say
why. It now writes the refusal to the system log with the app's name and
counts it (`app_timers_denied`).

**The log, on a disk with no room.** `slog_flush` dropped a batch it could not
write and said nothing. It still drops it - holding it would grow RAM without
end while the disk stays full - but the console is told the first time and
again when writing works, and `slog_lost_batches` / `slog_lost_bytes` count
what went missing.

#### Tests

`-D SMARTOS_TEST_APPS`:

```
  an app picks its stack       asked 1024, got 1024, 624 used, 3 frames deep  OK
  2 KB unless it says otherwise counter: 2048 bytes; the kernel's own floor 1024, ceiling 16384 OK
  more timers than there are   asked 12, got 7, refused 5; 56 ticks after, alive 1 OK
  state past what one app may take  256 KB of state: "asks for too much kernel
                               memory", start -1, apps 0 -> 0, pool 13888 -> 11584 OK
  the bus runs out of slots    8 slots taken: "no room on the event bus", start -1;
                               free again 8, then "OK"                        OK
```

Seven of eight timers, not eight: one was already the status bar's clock.

`-D SMARTOS_TEST_FSFULL` (its own build - it writes about 11 MB and takes four
minutes):

```
  writing until it is full     10672 KB in 333 files, then -4 (full);
                               one byte more: 0 (still fits); 273 s all in    OK
  the log survives a full disk 0 batches lost (0 bytes), 2 writes since; log 987 bytes OK
  deleting gives it back       80 KB used of 12160 KB, was 2860 KB before the fill OK
```

#### What this stage found

**A byte still fits where 8 KB does not.** After LittleFS refused an 8 KB
append with `ENOSPC`, a one-byte `fs_write` succeeded. That is how the
allocator works, and the test now claims what is true - the error comes back
and nothing crashes - rather than that the filesystem is unusable from then
on.

**The log did not lose a line on a full disk.** The expectation was that it
would, and the first version of the test insisted on it. It does not, because
the log rotates: `log.txt` becomes `log.1.txt`, which frees a whole file's
worth of blocks. The counters stay for the case where it cannot - no mount, or
a disk full of files nobody rotates.

**Two bugs, both in the tests, both found on hardware.** The first run read the
filler app's results while the app was still working, so "one byte more" came
back as the sentinel 99 and the disk looked like it had 2.8 MB left in it; the
script now waits for a flag the app sets last. That run then left 2.8 MB of
its files behind, which the next run appended to - so the filler removes
anything an earlier run left before it starts, the way `app_fstest` does. And
the tiny-stack app recorded its depth while unwinding, so it always read 0.

## Stage 5.4e - what the board stops doing

**A frame drawn in the dark is not sent.** The backlight goes off after the
`screenoff` seconds and the apps keep running - which is the point - but every
frame they drew was still being pushed down the SPI bus to a panel nobody can
see. The compositor now takes the frame and acknowledges it, so the app never
stalls waiting for `SYS_FRAME_DONE`, and sends nothing. The damage tracker
keeps what was drawn meanwhile, and the first flush after the screen comes
back sends the whole area, so the panel cannot be left showing a stale frame.

**A ceiling for one app.** `APP_KERNEL_MAX` is 32 KB: a stack and a state
block, per app, out of the 128 KB pool. Before this, "does it fit" depended on
what else happened to be open - the same app could start on a quiet board and
be refused on a busy one - and one careless app could leave the pool with
nothing for the next. The ceiling is checked first, so an app that is simply
too big is told so either way.

#### Tests

`-D SMARTOS_TEST_APPS`, with bounce drawing 50 frames a second:

```
  no frames while the screen is off  dark: 51 frames taken, 0 sent, 0 px;
                                     awake: 35074 px (70148 B) a second       OK
  a ceiling for one app              hungry: "asks for too much kernel memory"
                                     with 119344 B free; biggest real app log
                                     at 5580 B of 32768                        OK
```

70 KB a second of SPI traffic, and the CPU time to stage it, for a screen that
is off. The second case also holds every registered app to the ceiling: the
largest today is the log viewer at 5,580 bytes, a sixth of it.

#### Where 5.4c to 5.4e leave the board

Every build, re-run after all three:

```
default boot          45 OK, 0 FAIL      (38 + the toolkit's 7)
-D SMARTOS_TEST_APPS      116 OK, 0 FAIL
-D SMARTOS_TEST_APPHOG    118 OK, 0 FAIL      bounce 49 -> 51 frames/s with the hog,
                                         sampler 482 -> 500 passes/s
-D SMARTOS_TEST_FSFULL    117 OK, 0 FAIL      (4.5 minutes of it filling the disk)
-D SMARTOS_TEST_SLEEP_CLAIM  42 OK, 0 FAIL    3000 sleeps, 0 times a second copy ran
-D SMARTOS_TEST_EVBUS        46 OK, 0 FAIL    20 ms timer late by 0-3 ms
-D SMARTOS_TEST_MBOX_STRESS  42 OK, 0 FAIL    1000 sums, 0 wrong; mailbox empty after
tools/shell_test.py   all OK
```

The kernel regressions matter here because 5.4d changed `k_task_create_gen` -
every task's stack now comes from `k_task_create_stack` - and the sleep-claim
and mailbox tests are the ones that would notice.

