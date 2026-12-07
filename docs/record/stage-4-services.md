# Stage 4 - OS services

*Part of [the record](README.md) · [back to SmartOS](../../README.md)*

---

| Stage | What | Status |
|---|---|---|
| 4.1 | harden the mailbox: every hand-over a compare-and-swap, timeouts in time | **verified on hardware** |
| 4.2 | system event bus: typed events, several subscribers each with a queue, timers | **verified on hardware** |
| 4.3a | park core 1 around every flash operation, so apps can live in flash and PSRAM | **verified on hardware** |
| 4.3b | app model on core 1: `{name, init, on_event, draw}`, start/stop, focus | **verified on hardware** (force-kill deferred to stage 5) |
| 4.3c | app SDK: one-file apps, device service (GPIO, ADC), lines/circles, k_rand; scope, snake, hello | **verified on hardware** |
| 4.3d | apps run only when opened: Home launcher, hold BACK closes, app tests behind `SMARTOS_TEST_APPS` | **verified on hardware** |
| 4.4 | LittleFS for apps (own folder each), every flash op parks core 1, core 1 put to sleep on restart | **verified on hardware** |
| 4.5 | system log (batched, rotated, rate-limited) and settings on the filesystem; brightness PWM; settings and log apps; ADC sampled from an IRAM timer interrupt | **verified on hardware** |

## Stage 4.1 - the mailbox, before it carries anything that matters

From 4.4 the mailbox carries flash writes, so it had to be right first. It
wasn't.

It was written in 2.6a on a stated premise: *exactly one core produces and
exactly one consumes, so no lock is needed*. Stage 2.6b broke that premise and
nothing flagged it. Kernel tasks run on both cores now, and even on one core a
poster can be preempted between finding an `EMPTY` slot and claiming it. A
second fault sat in the timeout path. On giving up, `kmbox_call` wrote `EMPTY`
straight over the slot, even if core 0 was still running the job. The next
poster could then fill it mid-job, and core 0 would write the old job's answer
into the new one.

#### Catching it first

`SMARTOS_TEST_MBOX_STRESS` runs four posters, two pinned to each core, each making
250 calls that sum an array unique to that poster and iteration, so a wrong
answer identifies a collision. Two things were needed before it could catch
anything:

- **Pinning.** Left free, every post came from core 1. Core 0 only serves the
  mailbox while it's *outside* the kernel, so core 1 is always the core that
  sees an answer land and posts next. The scheduler was fine; the test's timing
  simply never put a poster on core 0 at the moment it posted.
- **Widening the window.** The race is a handful of stores, about 100 ns. The
  test build pauses 20 us inside `kmbox_post`, between seeing `EMPTY` and
  claiming it. That's fault injection: a test that can't catch the bug with the
  window held open can't prove the fix either.

Before the fix, the two posters sharing core 1 got **98 wrong answers each**,
one call timed out, and 18 jobs vanished (982 served of 1,000). Those
collisions came from preemption, on a single core.

#### The fix: ownership by compare-and-swap

`k_cas()` (in `kspin.h`, beside the spinlock) is an `s32c1i` compare-and-swap
fenced with `memw` on both sides. A slot changes owner only through it:

```
EMPTY     -> any poster   CAS to CLAIMED - only one can win
CLAIMED   -> that poster  fills the payload, stores POSTED
POSTED    -> contested    core 0 CASes to RUNNING to take it,
                          or the poster CASes to EMPTY to withdraw it
RUNNING   -> core 0       CASes to DONE when finished
ABANDONED -> core 0       poster timed out mid-job; core 0 finishes, stores EMPTY
DONE      -> that poster  reads the result, stores EMPTY
```

Plain stores remain only where one side already owns the slot outright. The two
contested states are exactly the two moments the old code got wrong. The
timeout is now in milliseconds (`KMBOX_TIMEOUT_MS`, and `kmbox_call_timeout` for
jobs that are slow on purpose). Before, it was two million passes round the wait
loop, a length that depended on how busy the other tasks were and, since the
`-O2` switch, on the compiler.

#### After the fix, window still held open

```
[stress2] sums 250 right / 0 wrong / 0 failed (from core 0); timeouts 10 of 10; after them 50 of 50 right
[stress3] sums 250 right / 0 wrong / 0 failed (from core 0); timeouts 10 of 10; after them 50 of 50 right
[stress1] sums 250 right / 0 wrong / 0 failed (from core 1); timeouts 10 of 10; after them 50 of 50 right
[stress0] sums 250 right / 0 wrong / 0 failed (from core 1); timeouts 10 of 10; after them 50 of 50 right
[stress] mailbox after: empty=8 posted=0 done=0 busy=0; 37 withdrawn + 3 abandoned = 40 of 40 timeouts OK
[core0] served 1203 job(s)
```

The timeout phase posts 20 ms jobs with a 5 ms deadline, and both paths fired:
37 were withdrawn before core 0 took them, and 3 were abandoned mid-job and
freed by core 0 when they finished. The served count balances exactly: 1,000
sums, plus 200 after the timeouts, plus the 3 abandoned jobs, which still ran.
The 37 withdrawn jobs never ran at all. Every job is accounted for, and the
mailbox ends with all eight slots empty.

## Stage 4.2 - the system event bus

Stage 3.6 gave the buttons a queue with exactly one reader, and that doesn't
survive a second reader: two apps can't both drain one queue. So events now go
through a bus (`src/os/evbus.h`). Anyone publishes. Each subscriber owns a queue
and a mask of the event types it wants, and every publish is copied into each
matching queue. `evbus_send` targets a single subscriber whatever its mask.

- **Event types:** `EV_INPUT` (a = press/release/repeat, b = button), `EV_TIMER`
  (a = tag, b = periods), `EV_APP`, `EV_SYS`. An event is 20 bytes.
- **Two numbers per event.** `id` is bus-wide, the same on every copy of one
  event. `seq` is per subscriber, +1 for every event *offered* to that
  subscriber, delivered or dropped. A gap in `seq` is exactly that subscriber's
  losses, and other subscribers' traffic never shows up in it.
- **A full subscriber drops; it never blocks anyone.** Delivery is try-send
  only. A publisher that waited for room would let one stalled app freeze the
  input sampler, and the whole interface with it.
- **Timers** are served by a kernel task on core 1 and delivered only to the
  subscriber that asked. If the service runs late it sends one event with
  b = the number of periods that passed, not a burst of catch-up events.
- **Locking:** one spinlock over the subscriber table and the timers, taken
  with interrupts masked like `k_lock()`. Delivery happens under it, which is
  what makes unsubscribe safe. Lock order is **bus, then scheduler**
  (`k_queue_try_send` takes the scheduler lock inside). Nothing may take them
  the other way round, and nothing may `klog()` while holding the bus lock.

Input moved onto the bus: the sampler publishes `EV_INPUT` with the time the
edge was accepted, and the live screen is now a subscriber like any app will
be. It redraws its stats on a 250 ms bus timer instead of watching the clock.
The heartbeat stays on the clock, because a heartbeat must not depend on the
thing it watches. It reports the timer count instead: **60 per 15 s, 0 late,
0 dropped.**

#### The task table had to grow first

The default build already used all 16 task slots (the sampler plus 15 stage-2
demo tasks), and the bus needs a timer task. The limit was structural: `ksync`'s
wait lists are one bit per task in a `uint16_t`. They're now `uint32_t`, so
`K_MAX_TASKS` is 32, and a `static_assert` holds the two together so they can't
drift apart silently again. The kernel heap went from 48 to 64 KB. It peaked at
40 KB of 48 with 16 tasks, and every stack comes from it. Internal RAM use went
from 66 to 86 KB of 320.

#### 4.2a - the rules, by script, before core 1 starts

```
  fan-out by type mask         A 1, B 2, C 3; taken by 3/2/1; one id: yes   OK
  targeted send                A 1 (a=42), B 0, C 0                         OK
  one full subscriber          A kept 4 dropped 6, then seq jumps 7; B 8, C 8 OK
  unsubscribe                  publish taken by 2 (A and C), B pending 0    OK
  timers go with subscriber    8 started, 9th refused, 8 free after unsubscribe OK
  subscriber table full        8 accepted, 1 refused                        OK
```

The 3.6a debouncer cases also still pass unchanged. They now read the bus as a
subscriber, which checks that moving input onto the bus lost nothing.

#### 4.2b - under load, with the kernel running (`-D SMARTOS_TEST_EVBUS`)

```
[bus s1] task id 17: 4000 events, 0 out of order, 0 bad payloads, 0 dropped, id sum 8306752 ... OK
[bus s2] task id 18: 4000 events, 0 out of order, 0 bad payloads, 0 dropped, id sum 8306752 ... OK
[bus stall] never read: 8 delivered, 3994 dropped (of 4002) OK
[bus timer] 100 x 20 ms: late by 0 to 0 ms (sum over 100: 0), 0 events stood for more than one period OK
[bus timer] 5 ms timer held off 50 ms: 2 events for 12 periods, the late one standing for 10 OK
```

- One publisher on each core, 2,000 events each, at the same time. Both
  subscribers got everything, in order per publisher, and their `id` sums match,
  so they saw exactly the same events.
- A subscriber that never reads dropped everything past its 8 slots, and the
  others lost nothing.
- **Task ids 17 and 18 are deliberate.** The first run put every test task below
  16, which would have left the newly widened wait-set bits untested. Sixteen
  filler tasks that exit at once now take ids 0-15, so the subscribers block
  and wake 4,000 times each on bits that didn't exist before this stage.
- The 20 ms timer landed on the tick every time. The service held off for 50 ms
  came back as one event standing for 10 periods.

**Known limit, measured:** the service sleeps up to 10 ms
(`EVBUS_TIMER_MAX_SLEEP_MS`) when no timer is due sooner. A newly started timer
with a period *under* 10 ms can therefore have its first period delivered late,
merged rather than lost. That's the "2 events for 12 periods" above: the first
event already stood for 2. Periods of 10 ms and longer are unaffected, as the
20 ms run shows.

## Stage 4.3a - parking core 1 while core 0 touches flash

Apps will be ordinary code: they live in flash, and they draw into a
framebuffer in PSRAM. That runs straight into the rule core 1 has lived by
since stage 2.1, that everything it touches must be IRAM or DRAM. On this chip,
whenever the SPI flash driver runs (a read, a write or an erase), the cache
goes off, and flash *and* PSRAM go out of reach together for as long as the
operation lasts. IDF protects its own second core by stalling it first. Ours
isn't IDF's, so it was protected only by the rule.

Three designs were on the table for where apps run: core 0 (cooperative, no
preemption, a runaway app takes USB and flash down with it), core 1 with
everything in IRAM (150 KB framebuffer in internal RAM and every app function
`IRAM_ATTR`), or core 1 with a park. The park won.

**How it works** (`components/smartos/kernel/kpark.*`):

1. Core 0 raises `FROM_CPU_INTR3`, routed to CPU interrupt 2 on core 1 only.
   IDF would use that source for core 1's `esp_ipc_isr`, and never does in a
   unicore build.
2. Core 1's handler (IRAM, touching nothing but two DRAM words) acknowledges
   and spins.
3. Core 0 sees the acknowledgement, runs the flash operation, and releases
   core 1, which carries on with whatever it was doing, flash-resident or not.

The request is a level-1 interrupt, so core 1 is never parked while holding the
scheduler or bus lock: both run at level 3. A park waits for the critical
section to end, and `kpark_begin()` gives up after 5 ms rather than let a flash
operation go ahead unprotected.

#### The kernel had two assumptions to fix first

- **`k_int_dispatch` treated every level-1 interrupt as the tick.** A second
  source would have made every park count as a tick. It now reads the pending
  register and handles each source for itself: park first, then the tick.
- **Kernel time was counted one tick per interrupt.** A tick can't be taken
  while core 1 is parked, so every tick during a 43 ms erase would simply have
  been lost, and every sleep and timer with it. It had also been drifting
  slightly all along: re-arming at "now + one period" added the interrupt
  latency on every tick. Ticks are now counted as **whole periods of `CCOUNT`
  since a base value**, however late the interrupt arrives. There's also a
  margin check so the comparator is never written with a value `CCOUNT` has
  already passed; if that happened, the next tick would come 17.9 seconds later.

#### Proof

`-D SMARTOS_TEST_PARK` runs a task on core 1 that executes **flash-resident code**
(no `IRAM_ATTR`, at `0x42001c9c`) reading a table in flash `.rodata` through a
`volatile` pointer, so `-O2` can't fold it away, and writing PSRAM, flat out.
Meanwhile core 0 erases, writes and verifies the storage partition's last
sector 40 times.

`-D SMARTOS_TEST_PARK_OFF`, the same with the park switched off:

```
  40 rounds verified, 0 bad, 0 refused; core 1 ran 41 passes, 0 wrong
################ CORE 1 FAULT ################
cause    : 28 (LoadProhibited)
PC       : 0x42001c9a   <- inside flash_sum
EXCVADDR : 0x0006000d   <- a garbage address
```

Two symptoms, both real. For most of the run core 1 was stalled on a cache
that was switched off, managing 41 passes in two seconds. Then a read came back
as garbage, core 1 used it as a pointer, and it died. That first line also
exposed a weak test: it printed OK, because the check only asked for *some*
progress. The check now requires at least 1,000 passes.

With the park:

```
  40 rounds verified, 0 bad, 0 refused; core 1 ran 87583 passes, 0 wrong OK
  core 1 acknowledged within 3 us at worst
  core 1 held parked 42845 us at worst, 1556 ms in total
  kernel clock 1945 ms vs esp_timer 1945 ms: 0 ms apart (40 catch-ups, up to 43 ticks at once) OK
```

Core 1 ran 87,583 passes of flash-resident code with none wrong. Each erase
parked it for up to 42.8 ms, and those 40 catch-ups of up to 43 ticks at once
are exactly the ticks the old counting would have dropped. That would have left
the kernel about 1.5 s behind. Instead it matched `esp_timer` to the
millisecond.

Every boot also runs a smoke test that parks around 100 flash *reads*. Reads
need the park just as writes do, and they cost the flash no wear:

```
  100 reads ok, 0 failed, 0 refused OK
  core 1 acknowledged within 4 us at worst
  core 1 held parked 374 us at worst, 33 ms in total
  kernel clock 200 ms vs esp_timer 200 ms: 0 ms apart OK
```

**Rules for callers** (in `kpark.h`): core 0 FreeRTOS context only; nothing
between begin and end may log or take a lock core 1 might hold, since core 1
can be parked holding the console lock; and keep the window to the flash
operation itself, because core 1's whole scheduler is stopped for its duration.

After the tick and dispatch change, the tests that depend on the tick were
re-run: soak (both tasks to 400,000), sleep-claim (3,000 sleeps, no second
copy) and the event bus (task ids 17/18 identical, the 20 ms timer still 0 ms
late every time). All passed, and so did the park smoke test in each of those
builds, including sleep-claim, where core 1 was idling in `waiti` when the
park arrived.

## Stage 4.3b - apps

An app is a name and four callbacks, `{init, on_event, draw, stop}` (in
`src/os/app.h`), and nothing else. The runtime supplies the rest: a kernel
task **pinned to core 1**, a bus subscription, zeroed state of the size the
app asks for, and a place to draw. Apps are ordinary code in flash, drawing
into PSRAM, which stage 4.3a made safe on core 1. They format text with
`k_snprintf` (`components/smartos/kernel/kfmt.h`), because libc's printf family reaches FreeRTOS's
per-task state and core 1 has no FreeRTOS task.

Three apps ship in `src/apps/`: **input** (stage 3.6's button screen, moved
into the model), **counter** (UP/DOWN/OK plus a blinking cursor on its own
timer), and **bounce** (a box moving at 50 Hz, the frame-pacing test).

#### How the pieces fit

- **The screen.** Rows 0-23 are the status bar, drawn by core 0: the focused
  app's name, the app count and a clock. Rows 24-239 are the app area. Apps
  draw into a `fb_view` of that area, so the status bar is out of their reach
  by construction. A view shares its parent's pixels and has its own damage
  record, and `fb_t.oy` tells a flush where on the panel its row 0 goes.
- **Only the focused app draws**, and only the focused app gets input.
  Background apps still get their timers and events; they just can't draw
  until they have focus again, and then their first frame is a full one.
- **Frames change hands through a compare-and-swap**: `IDLE -> DRAWING` (the
  app, core 1) `-> READY -> FLUSHING` (core 0, which owns SPI) `-> IDLE`. A
  flush never reads a half-drawn frame, and an app can't draw over pixels that
  are on their way out. It also can't outrun the display: it's told
  `SYS_FRAME_DONE` when its frame is out, and draws again then if it still
  wants to.
- **The app manager** is a HIGH-priority kernel task and the only `EV_INPUT`
  subscriber. It forwards each event, unchanged (`evbus_forward` keeps the id
  and timestamp), to the focused app alone. **Holding BACK** (its first
  REPEAT, 400 ms in) moves focus on; the rest of that hold is swallowed. All
  focus changes go through the manager, so there's only one writer.

#### Test, by script, every boot

There are no buttons to press yet, so the test drives the apps with injected
input events. The manager can't tell them from the sampler's, because they
arrive the same way, on the bus.

```
  first app takes focus          focus 0; frames drawn 1 / 0 / 0              OK
  focus moves on request         focus 1, counter drew 1, input focused: no   OK
  input goes to focus only       counter = 3, input app got 0 new             OK
  hold BACK: next app            focus 2, counter 3 (+1 inputs), bounce got 0 OK
  frame pacing                   50 frames in 1000 ms (50 drawn), 50 fps      OK
  stop the focused app           slot free, focus 0, 2 apps                   OK
  restart reuses the slot        id 2 (was 2), 3 apps                         OK
```

And `-D SMARTOS_TEST_APPHOG` adds an app whose `init()` never returns, next to bounce:

```
  hog app id 3, spun 23783031 times in that second
  bounce frames/s  : 50 before, 50 with the hog OK
  sampler passes/s : 500 before, 500 with the hog OK
```

The hog took all of core 1's spare time and nothing that matters slowed down.
This is the reason apps run on core 1: preemption divides the core between
apps, the HIGH-priority system tasks stay ahead of all of them, and core 0
never notices. On core 0, with no preemption, the same app would have taken
USB, flash and the display down with it.

#### What the first run found

**The kernel handed one block of memory to two apps.** The counter read
4,587,623 after three presses. In hex that's `0x00460067`: y = 70, x = 103,
the bouncing box's coordinates. Printing the pointers confirmed it: counter
and bounce had been given the same state block, `0x3fc9a240`.

The cause was in `k_task_create`, dating from stage 2.5. When choosing a slot,
it noted the first `DEAD` slot's stack for freeing and then carried on
scanning. If it found an `UNUSED` slot later, it took that one instead, but it
still freed the dead slot's stack, and the dead slot kept the pointer. The next
create found the same dead slot and **freed the same block again**. By then
`kmalloc` had given it to the counter, so the second free released the
counter's live state, and bounce was given the same memory. It never showed
before because every task had been created at boot, before any died; 4.3b is
the first time tasks are created after others have exited.

The fix decides the slot first and reclaims a stack only if the chosen slot
really is the dead one. It also no longer reclaims a dead task that is **still
some core's current task**: a task that has just called `k_exit` can still be
idling in `waiti` on its own stack, and freeing that stack would let the next
interrupt frame land in whoever gets the memory. That's the same rule as the
4.2 sleep-claim fix, applied to a second place.

**First app takes focus: my own race.** `app_start` checked "has nobody got
focus?" and asked the manager for it. But the manager handles requests later,
so three apps started back to back all saw nobody, all asked, and the last one
won. It's now a `SYS_FOCUS_CLAIM` that the manager grants only if nobody holds
focus when it gets there: the decision belongs to the single writer.

**Two checks in the tests were wrong, not the system:**
- Frame pacing required `drawn == flushed` or `drawn == flushed + 1`. But a
  frame drawn just before the measurement window opens is flushed inside it,
  so `flushed == drawn + 1` is equally correct. It showed 51 against 50, and
  the check is now a difference of at most 1 either way.
- 4.2a's "subscriber table full" expected all 12 slots free, but the app manager
  now subscribes before it runs. It now checks the property itself: filling
  the table ends in a refusal, and every slot it took comes back.

#### What this leaves open

**A non-cooperating app can't be stopped** (closed in stage 5.2). `app_stop` is a request the app
reads at its next event, and the hog never reads one. Forcing a task off the
CPU, and cleaning up after it (subscription, timers, a mutex it might hold), is
a kernel feature of its own: `k_task_kill`. It belongs with the task manager in
stage 5.

Regression after the `k_task_create` change: sleep-claim (no second copy),
event bus (ids 17/18 identical, 20 ms timer 0 ms late) and stack overflow
(guard fires, and the app tests pass in that build too) all passed.

## Stage 4.3c - an SDK for apps

4.3b could run apps. This stage is about writing them: the things a signal
reader or a small game needs that the model didn't yet provide, and a way to
add one without touching the rest of the system.

#### Writing an app

1. Copy `src/apps/app_hello.cpp` to `src/apps/app_<name>.cpp`. It's the
   smallest complete app, commented line by line.
2. Rename things, and give the `APP_REGISTER(app_<name>, <order>)` line at the
   bottom a number: the app's place in Home's list.
3. Delete the build folder `.pio/build/s3-n16r8/` once, then build. The app
   appears in Home's list, and runs when the user opens it (since stage 4.3d;
   before that, every registered app was started at boot).

Nothing else changes. `src/apps/*.cpp` is picked up by a glob in
`src/CMakeLists.txt`, and `APP_REGISTER` adds the app to the registry from a
static constructor before `app_main` runs. `app_hello.cpp` is referenced by
nothing in the tree, and it's in the registry list the boot test prints.

**Rules** (all in `src/os/app.h`):

- **Format text with `k_snprintf`** (`kernel/kfmt.h`), never libc's printf family.
  Apps run on core 1, and newlib reaches per-task state through FreeRTOS, which
  core 1 doesn't have.
- **No IDF driver calls.** Hardware goes through the device service
  (`os/dev.h`).
- **A game must check `c->focused`** in its timer handler. Background apps keep
  getting their timers; only drawing stops. Snake's first run proved it: it
  played on unseen from boot and had crashed before the test switched to it.
- Draw only in `draw()`. When `full` is true, the area has just been cleared
  and everything must be painted; otherwise paint what changed, and damage
  tracking sends only that.

**What an app has to work with:**

| | |
|---|---|
| drawing | `gfx/fb.h`: rects, lines in any direction, circles, blits; `gfx/text.h`: 5x8 text at any scale |
| input | `EV_INPUT` while focused: press, release, repeat |
| time | `app_timer(c, ms, tag)` -> `EV_TIMER`; `k_millis()` |
| hardware | `os/dev.h`: GPIO in/out, ADC one-shot and streams (`EV_SENSOR`), pull resistors |
| pins | 1, 2, 17, 18, 38-42, 48 (ADC on 1, 2, 17, 18); the rest are refused |
| randomness | `os/krand.h`: `k_rand`, `k_rand_below`, `k_srand` |
| state | `user_size` bytes, zeroed, at `c->user` |

#### Hardware: the device service

IDF's drivers are built on FreeRTOS, and core 1 has no FreeRTOS task to own a
mutex, so hardware is a **service on core 0** (`src/os/dev.*`). Apps ask
through the mailbox. It gained handler registration in this stage, so a
service can add operations without the mailbox knowing about them. Readings
that arrive on a schedule reach the app as `EV_SENSOR` events. They're
taken by a timer interrupt on core 0 and passed on by a stream task. (Until
the 4.5 follow-up the task took them itself, and lost them while flash was
being written.) Reading a GPIO, and driving one the app has configured as an output,
are single register accesses, so those happen directly on core 1.

**Pins the system uses are refused**: the LCD, touch, SD, buttons, flash and
PSRAM, native USB, UART0 and the strapping pins, all in `PINS_RESERVED` in
`board/pins.h`. That mask is built from the pin defines rather than written
out, so moving a wire can't leave it pointing at the old pin.

Not here yet: I2C and SPI sensors, and pulse counting. They're further
handlers of the same shape.

#### The apps

- **scope** plots an ADC pin at 100 samples/s as a sweeping trace, with the
  reading and min/max. UP/DOWN change the pin; OK cycles the pull resistor.
- **snake** is a game, and a template for others: the timer is the game loop,
  input only changes intent, and `draw()` paints just the cells that changed.
- **hello** is the minimal template above.

#### Tests

By script, before core 1 starts:

```
  k_snprintf                   6 of 6 match; truncation reports 9, wants 9    OK
  fb_line diagonal             10 px, 1 region 10x10                          OK
  fb_line slope and clip       shallow 296 px (want 296), clipped 31 (want 31) OK
  fb_circle / fb_fill_circle   filled 1313 px (pi r^2 = 1257), outline 112, L/R 636/636 U/D 636/636 OK
  k_rand                       seed repeats: yes; buckets 1944..2091 of 2000  OK
  pin rules                    13 of 13 system pins refused, 7 of 7 free pins allowed OK
  ADC pins                     4 of 4 ADC pins, GPIO38 and a button pin refused: yes OK
  registry                     6: input counter bounce scope snake hello      OK
```

Live, with the kernel running:

```
  ADC stream to an app         GPIO1: 100 readings in 1 s, last 258 mV        OK
  ADC follows the pad          pull-up 3167 mV, pull-down 0 mV                OK
  snake hits the wall          over: yes after 15 moves, head on row 3 (top row 3) OK
  snake restarts on OK         over: no, moves 1                              OK
  stream ends with its app     0 readings while stopped, 50 in 0.5 s after restart (id 3) OK
```

**The ADC result needs no hardware at all.** With nothing wired to GPIO1, its
internal pull-up is the only thing on the pad, and it read **3,167 mV**; the
pull-down read **0 mV**. That exercises the whole path: the pad, the ADC
driver on core 0, the stream task, the bus, and the app on core 1.

#### What this stage found

- **Snake played in the background.** Its first live test failed: it hit the
  right-hand wall after 34 moves without ever turning, because it had been
  running since boot and had already crashed before the test focused it. It's
  now paused while unfocused, and the rule is in `app.h` for every game after
  it.
- **`WHOLE_ARCHIVE` turned out not to be needed.** The design assumed the
  linker would drop an app file nothing references. Building without the
  option showed `app_hello.cpp` still linked and registered: this build keeps
  the component's objects whole anyway. The option stays as a defence, and
  `src/CMakeLists.txt` says why, rather than claiming it's the reason the
  mechanism works.
- **`CONFIGURE_DEPENDS` can't be used.** ESP-IDF also evaluates the component's
  `CMakeLists.txt` in CMake script mode, where it's an error. So a new app file
  needs the one-time cache delete.

Regression: the mailbox stress test (it gained handler registration) and the
never-yielding app, now alongside six apps, both passed unchanged.

## Stage 4.3d - apps run only when the user opens them

Through 4.3c every registered app was started at boot, and holding BACK cycled
between them. So all six were running all the time: bounce moving its box 50
times a second, scope reading the ADC 100 times a second, whether anyone was
looking or not. That was the wrong rule. **An app must not run unless the user
starts it.**

- **At boot only Home runs.** Home is the launcher, part of the system
  (`APP_FLAG_SYSTEM`), not an app. It lists the registered apps; **UP/DOWN**
  choose, **OK** opens.
- **Opening is the only way an app starts.** `app_start()` followed by
  `app_focus()`, from Home.
- **Holding BACK closes the focused app.** Its task ends, and its memory,
  timers and sensor streams go back; Home has the screen again. A closed app
  is not running, and opening it again starts from scratch.
- **The tests that open apps are a build of their own**, `-D SMARTOS_TEST_APPS`.
  A normal boot doesn't open an app even to test one. The scripted tests that
  open nothing (debouncer, event bus, SDK) still run on every boot.

The default boot now:

```
[apps] home (system) -> 0
  boot starts no app             0 apps running, 6 registered, focus Home     OK
[alive] kernel 31958 ms, sampler passes 15978, frames flushed 1, focus 0, 0 apps open
```

One frame in half a minute: Home drew itself once, and nothing has run since.

`-D SMARTOS_TEST_APPS`, the user's side of it, by script:

```
  OK opens the chosen app        counter id 1, focused: yes, apps open 1      OK
  hold BACK closes it            value was 1; now running: no, focus Home, apps open 0 OK
  reopened from scratch          id 1, value 0 (was 1 before the close)       OK
  closed again                   no apps open                                 OK
```

The 4.3b and 4.3c live tests run in the same build, rewritten for the new
rules: starting an app leaves Home focused, and holding BACK closes the app
rather than switching. At the end the build closes everything it opened and
confirms `0 still open`. 50 checks, 0 failures.

**Apps are declared with designated initializers now**, `.name = ...,
.draw = ...`, and every field of `app_t` has a default, so an app names only
what it uses. `app_t` also grew a `flags` field for Home. The compiler's
missing-field warning turned that addition into eight build errors, and
defaults were the fix that makes the next field free to add.

**One test was reading freed memory.** The 4.3b test read the counter's value
through its context *after* holding BACK. That was harmless while BACK only
switched apps; now that it closes the app, the state is freed. The test reads
it before the close.

## Stage 4.4 - files

**LittleFS**, mounted at `/fs` on the `storage` partition: 12,160 KB. It
survives losing power in the middle of a write and does its own wear levelling.
It isn't bundled with ESP-IDF, so it comes from Espressif's component
registry, pinned to an exact version in `src/idf_component.yml`
(`joltwallet/littlefs 1.22.3`). The filesystem lives on core 0; apps reach it
through the mailbox (`src/os/fs.h`).

#### For apps: whole files, each app in its own folder

```c
fs_write(c, "best", &best, sizeof(best));     // replace, atomically
fs_append(c, "log.csv", line, len);           // add to the end
fs_read(c, "best", &best, sizeof(best), &got);
fs_size / fs_remove / fs_list
```

- **An app names a file, and gets `/fs/apps/<app>/<name>`.** A name is 1-32
  characters of letters, digits, `.`, `_`, `-`, and can't start with `.`, so it
  can contain neither `/` nor `..`. Core 0 checks the request again on arrival,
  because the side that owns the filesystem shouldn't trust anything that comes
  through a mailbox slot.
- **Whole files, not handles.** Every call does one complete thing and leaves
  nothing open, so closing an app can never leak a file handle.
- **`fs_write` replaces atomically:** it writes a hidden temporary, then does
  one rename. After a power loss you see the old file or the new one, never a
  mix of both.
- **The calls block, with no timeout.** A request points at the app's own
  buffer, usually on its stack. If a call gave up waiting, core 0 could still
  be writing into that stack after it had been reused.

First users: **snake keeps its best score** (in `best`), and **scope records
to `log.csv`** (RIGHT starts and stops; lines collect in memory and go out once
a second rather than as 100 small writes a second).

#### Every flash operation parks core 1, automatically

Wrapping each flash call by hand stopped being enough once a filesystem was
reading, programming and erasing from deep inside its own code. So the link
now wraps the two functions ESP-IDF itself calls around **every** SPI flash
operation, `spi_flash_disable_/enable_interrupts_caches_and_other_cpu`
(`-Wl,--wrap`, in `src/CMakeLists.txt`). The wrappers park core 1 before the
cache goes off and release it once it's back on. The enable wrapper runs with
the cache still off, so it's IRAM, and it touches the park code (which is in
flash) only after the real function has turned the cache back on.

That the wrap really took was checked in the binary, not assumed. IDF's two
call sites call the wrappers, and IDF's `g_flash_guard_default_ops` struct
holds `0x40378bb4` and `0x40378bd8`, the wrapper addresses. Anything that
touches flash later, such as NVS or OTA, is covered without anyone having to
remember. On hardware: **1,892 flash operations during the file tests, 0 of
them unparked**; the longest park was 24 ms, one erase.

#### Tests

Every boot: mount, bump a boot counter in `/fs/sys/boots`, and list the files
apps keep. The counter survives resets and re-flashes, and the write goes
through the global hook:

```
[fs] LittleFS on 'storage': mounted in 3 ms, 12160 KB total, 24 KB used
  boot count, parked           boot #2; 86 flash ops, 86 parks, 0 unparked    OK
```

`-D SMARTOS_TEST_APPS` runs the API from where apps really call it, a test app on
core 1:

```
  write, read back             write 0, read 0, 5 bytes                       OK
  replace, shorter             2 bytes read, size 2                           OK
  append x3                    "one,two,three"                                OK
  list                         2 names                                        OK
  remove                       remove 0, then size -2                         OK
  bad names refused            6 of 6                                         OK
  16 KB file                   write 132 ms (121 KB/s), read 5 ms (3200 KB/s), identical: yes OK
  sandbox                      own folder: yes; nothing at /fs/x or /fs/apps/x: yes OK
  every op parked              1892 flash ops, 0 unparked, core 1 parked 24389 us at worst OK
  scope records 2 s            200 lines on flash, app counted 200, 0 malformed, header ok OK
```

"Replace, shorter" is there because a replace that overwrote in place would
read back "hillo". The scope line is a real app writing a real file, read back
by core 0 straight off the filesystem.

#### What this stage found

**IDF never stopped core 1 when the chip restarted.** The first run of the file
tests overflowed the main task's stack (fixed below). The boot after that crash
was a mess: core 1 faulting with `IllegalInstruction` and a stack pointer of
`0x00000001`, the kernel clock stuck at 0, every app test failing. IDF's
restart resets and stalls the other core only when it's built dual-core:

```c
#if !CONFIG_ESP_SYSTEM_SINGLE_CORE_MODE
    esp_rom_software_reset_cpu(other_core_id);
    esp_cpu_stall(other_core_id);
#endif
```

This build is single-core as far as IDF knows, so core 1 was left running the
old kernel while the bootloader loaded the new image over the memory it was
running from. It had been happening after **every** crash. The boot loops in
the 4.2 sleep-claim test show the same `IllegalInstruction` pattern, but this
was the first time anyone traced it.

The fix wraps `esp_restart_noos` to do for core 1 what IDF does for its own
second core: clear its entry point, reset it, stall it. The stall outlives core
0's reset, so core 1 sleeps through the next boot until `kcore1_start` wakes it
on purpose.

`-D SMARTOS_TEST_PANIC_REBOOT` checks it. It crashes core 0 deliberately while core
1 is running, and a marker file on the filesystem makes it crash exactly once.
Then it checks the next boot. **With the wrap off**, that boot hit a core 1
`StoreProhibited` fault and failed. **With it on**:

```
  clean boot after a crash     reset: panic; core 1 faults 0; 99 ticks in 100 ms OK
```

**The main task's 3.5 KB stack was too small.** It's core 0's system loop, and
it runs the filesystem's mailbox handlers: LittleFS plus newlib's stdio. It's
16 KB now (`CONFIG_ESP_MAIN_TASK_STACK_SIZE`).

**Tests got their own flash.** The 4.3a park test erased the last sector of
`storage`, which LittleFS now owns. A 64 KB `scratch` partition at the end of
flash is for tests; `storage` gave up the 64 KB. The first run after the move
also caught the smoke test reading 4 KB blocks at offsets up to 256 KB from a
64 KB partition.

Regression: the 4.3a park test, now on `scratch` with its explicit parks
nested inside the global hook, passed unchanged: 40 rounds verified, 86,919
flash-resident passes on core 1, 0 wrong, kernel clock 0 ms off.

## Stage 4.5 - settings and a system log that survive a reboot

#### The system log

`/fs/sys/log.txt`, one line per event: the boot number, seconds since boot,
who wrote it, and what happened.

```
#52       7.625 sys   boot #52, last reset: USB (upload or serial monitor), firmware Sep 19 2026 09:45:37
#52       7.652 sys   settings: 1 defined, 1 loaded from flash
#52       9.353 sys   kernel up on core 1
#52       9.431 app   home opened (id 0)
```

- **What goes in:** every boot and why the last one ended (panic, watchdog,
  brownout, USB...), core 1 faults (the fault report now also calls a sink,
  `kfault_set_sink`), and apps opened and closed.
- **Who can write:** `slog()` is for system code on core 0. Kernel tasks and
  apps use `slog_k()` / `app_log(c, ...)`, which go through the mailbox like
  file calls do (no timeout, because the request lives on the caller's stack).
- **Rotation:** before a write would take `log.txt` past 32 KB, it becomes
  `log.1.txt` (one atomic rename), so the log never holds more than about
  64 KB.
- **A ceiling for apps:** lines from kernel tasks and apps share a budget, 40
  at once and 20 a second after that. Lines over it are dropped and counted,
  and the next line that gets through says how many went missing. System code
  on core 0 isn't limited.
- **The `log` app** (in Home) shows the tail of both files, newest at the
  bottom. UP/DOWN scroll, OK reloads.

#### Settings

A small table of system settings, defined in code with a default, a range and
a hook that applies the value (`settings_define`). They're loaded from
`/fs/sys/settings` (`key=value` lines) at boot. `settings_set` clamps the
value, runs the hook at once, publishes `SYS_SETTING_CHANGED`, and saves
**one second after the last change**, so holding a button down means one
flash write, not one per step. The save is a temporary file plus a rename,
like `fs_write`.

First setting: **backlight brightness**, now real PWM (LEDC, 10-bit, 5 kHz on
GPIO47, 5-100 %). The **settings app** changes it with LEFT/RIGHT, can clear
the system log, and shows the boot number, storage used, and how many apps are
open.

Apps get the same idea in their own folder: `app_setting_get/set(c, key, ...)`
stores `key=value` lines in `/fs/apps/<app>/settings`. **Home uses it to
remember the app you last opened.**

#### Tests

Every boot:

```
  log write, parked            boot #52; 60 flash ops, 60 parks, 0 unparked   OK
  boot recorded                "boot #52," in log.txt: yes; log 11730 bytes   OK
  settings applied             backlight 100 %, PWM duty 1023 of 1023 (want 1023) OK
```

`-D SMARTOS_TEST_APPS`, driven through the real apps:

```
  brightness via the app       70 %, duty 716; saves 0 at 0.3 s, 1 at 1.6 s; file: backlight=70 OK
  Home remembers               /fs/apps/home/settings has sel=1: yes          OK
  apps in the log              "counter opened": yes, "counter closed": yes   OK
  log line cost                394 us a line; core 1 parked 214 us a line; 1 write(s), 55 flash ops for 50 OK
  timed flush                  on flash after 1000 ms: no, after 2300 ms: yes OK
  rotation                     log.1.txt 32605 bytes, log.txt at most 32605 bytes (cap 32768) OK
  log app shows the tail       31 lines; newest "...log opened", before it "...last line before the viewer" OK
  rate limit                   42 of 200 kept in 208 ms (allowed 45), 158 refused OK
  drops reported               a line says how many                           OK
```

Five runs in a row: 72 OK, 0 FAIL each. Default boot: 37 OK, 0 FAIL, Home
the only app running.

#### What this stage found

**One log line cost 52 ms, and parked core 1 for 46 ms of it.** The first
version opened the file, appended one line and closed it for every line.
LittleFS is copy-on-write, so each close rewrote the file's last block, and
often erased one first. Measured over 50 lines:

```
before:  log line cost   52518 us a line; core 1 parked 45876 us a line, 5867 flash ops for 50   FAIL
after:   log line cost     394 us a line; core 1 parked   214 us a line, 1 write, 55 flash ops    OK
```

At the 20 lines a second apps are allowed, core 1 would have spent most of
every second parked. Now lines wait in a 2 KB buffer in RAM and go out
together: once the oldest has waited 2 s (`slog_poll()` in core 0's loop),
when the buffer would overflow, or at once for `sys` and `fault` lines, the
ones that matter most if the system is about to die. Reading the log (the log
app, `slog_tail`) flushes first. **The trade-off:** a crash can lose up to 2 s
of routine lines. The boot after it still records that it crashed, and why.

The cost of one batch varies: 170-800 us a line parked usually, up to 2.5 ms
when LittleFS has to erase or tidy up (1,117 flash operations in one such
write). So the check asks for **exactly one write** for the 50 lines, plus a
time bound an order of magnitude under the old cost, not a tight number.

**Batching broke the size cap, and a test that was checking the wrong thing
missed it.** Rotation was checked *after* a write, which was fine when a write
was one line. With batches, `log.txt` passed 32 KB by up to a whole batch. It
showed up as `log.txt 33380 bytes (cap 32768)` in one run out of six. Looking
back, `log.1.txt` had been over the cap in **every** run (34664, 33026, 33585,
34625 bytes), and the old test *required* that (`old_size >= SYSLOG_MAX`).
Rotation now happens before a batch that wouldn't fit. The test stats the file
after every line and asks that neither file ever passes the cap.

Smaller things the first runs caught:

- `settings_set_k` had a timeout, with the request on the caller's stack: the
  same hazard as a file call. Now it has none.
- App settings used two 512-byte buffers, on app stacks that are 2 KB. Now
  they're 256.
- The log app needed `%-53.53s`, and `k_snprintf` had no precision for
  strings. Added (and tested: `"[%-6.3s]"` gives `"[abc   ]"`).
- A USB reset was logged as "last reset: unknown". Added names for USB, JTAG,
  eFuse, power glitch and CPU lockup.
- The launcher test assumed Home starts on row 0, which stopped being true once
  Home remembered its row. It now walks from wherever Home is.

#### Follow-up: what was still open, closed

**ADC streams lost readings whenever flash was written.** `scope records 2 s`
sometimes kept fewer than 190 of 200 readings (189 and 186 in two of about 20
runs), though the file itself was always correct. My first guess, the log's
new batched writes, was wrong. Counting inside the recording window showed
0 log batches in most of the runs that lost readings. So the window got more
counters: readings the stream skipped for being late, how late, and readings
dropped by a full app queue.

```
flash busy  23 ms: skipped  0, latest  1609 us; queue dropped 0  -> 200 lines
flash busy  56 ms: skipped  4, latest 26521 us; queue dropped 0  -> 198
flash busy 121 ms: skipped 13, latest 30588 us; queue dropped 0  -> 192
flash busy 162 ms: skipped 20, latest 32196 us; queue dropped 0  -> 189  FAIL
```

The app's queue never dropped anything. The stream task skipped readings, in
step with how long flash was busy. A flash write turns the cache off and stops
every task on core 0, and one sector erase is ~30 ms. The task was designed
to skip readings it was late for rather than bunch them up, so an erase cost
three readings of a 100 Hz stream. The app's own once-a-second append to
`log.csv` was enough to cause it.

A task can't sample through that, so the sampling moved to a **hardware timer
interrupt**, once a millisecond, that stays running with the cache off:

- The handler, `adc_oneshot_read_isr`, and everything it calls are in IRAM
  (`CONFIG_GPTIMER_ISR_CACHE_SAFE`, `CONFIG_ADC_ONESHOT_CTRL_FUNC_IN_IRAM`).
  Streams, the ring buffer and the ADC unit's state are in internal RAM.
  Checked in the binary: every function on the path is at `0x4037xxxx`, and
  the handler calls nothing else.
- It stores the raw reading with its own millisecond count in a 256-entry
  ring. The stream task converts to millivolts later (calibration is flash
  code) and sends with **the time the reading was taken**
  (`evbus_send_at`, new).
- A stream stopped or restarted while its readings are still in the ring
  doesn't receive them: each start bumps a generation number.
- A pin switched to GPIO stops its streams, since the interrupt can't set a
  pad back up.

```
before:  scope records 2 s   189 lines ... longest gap 47 ms                                  FAIL
after:   scope records 2 s   200 lines (app 200), 0 bad, span 1990 ms, gap <= 10 ms;
                             flash busy 165 ms; lost 0+0                                      OK
```

The test now requires all of that: no reading lost at the interrupt or in the
queue, no gap over 11 ms. 11 runs after the change: 200 of 200 every time,
with flash busy for 17-165 ms during the recording.

**Two tests were reading only half the log.** "apps in the log" failed in two
runs of six, both of which started with the log at 31930 bytes, just under the
cap. The log rotated a few lines later, so "counter opened" was in
`log.1.txt`, and the test only looked in `log.txt`. The same could have hit
"boot recorded" at boot. Both now search both files. The run that starts near
the cap comes round every fourth run, and it passed since.

**The first build after a `build_flags` change often failed.** The documented
step was to delete `CMakeCache.txt`, which left the rest of CMake's state in
`.pio/build` out of step with it. About two builds in three then failed, three
different ways: a missing managed-components list, `esp_littlefs.h` not found,
and a littlefs integrity check that left the component half-deleted (restored
by fetching the pinned 1.22.3 again). Deleting the whole build folder instead
built 4 of 4. A reconfigure rebuilds everything anyway, so it costs nothing
extra. `overwrite_managed_components = no` also stops PlatformIO from
re-extracting littlefs on every configure (one target, so its reason for doing
that doesn't apply). The instructions in platformio.ini, `src/CMakeLists.txt`,
`app_hello.cpp` and [CONTRIBUTING.md](../../CONTRIBUTING.md) now say to
delete the folder.

