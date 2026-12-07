# Stage 3 - the display

*Part of [the record](README.md) · [back to SmartOS](../../README.md)*

---

## Stage 3.1 - getting the CPU out of the transfer

```
frame is 320x240 at 2 bytes/pixel = 153600 bytes on the wire
  polling   20.09 ms/frame   49.8 FPS  7.65 MB/s   other work done: 0
  queued    22.64 ms/frame   44.2 FPS  6.78 MB/s   other work done: 1363646
```

Wall-clock frame time cannot tell the two apart on its own - the same bytes go
out at the same clock either way. What changes is whether the core is available
while they do, so the benchmark runs a counting task pinned below it and reports
how much of it got done. Polling: nothing. Queued: 1.36 million iterations. The
core goes from fully consumed to essentially free.

The price is 2.55 ms a frame, and it is worth understanding rather than
accepting: the fills go out row by row, 240 transactions per frame, and moving
from a busy-wait to an interrupt plus a semaphore costs about 10.6 us on each
one. 240 x 10.6 us = 2.54 ms, which is the difference to within a rounding
error.

That also says what stage 3.4 is worth. Pushing a rectangle as one transaction
instead of one per row pays that cost once rather than 240 times: a full-frame
flush should come out near 15.4 ms - 65 FPS - and be free to the CPU besides.
`max_transfer_sz` has to come up from 4096 first.

> **Stage 3.4 revisited both of these.** The prediction held: a full frame came
> out at 15.99 ms and 62.5 FPS. The 10.6 us per-row penalty was real arithmetic
> about a real cost, but the framing was incomplete - it was not the price of
> queued mode, it was the price of using a four-deep queue *synchronously*, one
> row at a time, which is what `lcd_data()` was doing. Once transfers actually
> overlap, queued matches polling to within 0.02 ms and still leaves the core
> free. The numbers in this section are the pre-3.4 driver; see stage 3.4 for
> what the same benchmark reads now.

The boot order changed to make the measurement honest: the display is brought
up and benchmarked before `wake_core1()`, because once the kernel joins core 0
the benchmark is sharing it with whatever the scheduler puts there.

## Stage 3.2 - the framebuffer, and what the panel actually wanted

```
  clear (memset path) :   4.02 ms   38.2 MB/s
  clear (pixel loop)  :   4.40 ms   34.9 MB/s   <- the real cost
  fill 200x120        :   1.55 ms
  present, staged     :  25.64 ms   39.0 FPS
  present, DMA from PSRAM:  26.84 ms   37.3 FPS
```

The question this stage had to answer was whether moving the framebuffer
off-chip just moves the bottleneck. It does not: a full-screen fill in PSRAM
costs 4.4 ms against 20 ms to send the same frame, so the compositor will be
waiting on the panel, not on memory. memset and the pixel loop are within 9% of
each other, which says the limit is PSRAM bandwidth rather than the CPU - there
is nothing to win by writing a cleverer fill.

Asking the DMA engine to read PSRAM directly works but is slightly *slower*
than staging through internal RAM, presumably because the staging copy overlaps
with the transfer already in flight while direct reads contend for the PSRAM
bus. That closes a question stage 3.4 would otherwise have had to ask.

> **Stage 3.4 asked it again anyway**, because the obvious objection to the
> result above was that a one-row transaction is too small for the difference to
> mean anything. With chunks thousands of bytes long the answer was the same -
> 18.77 ms direct against 15.97 staged - so it is settled rather than assumed.
> The present timings here are the pre-3.4 driver: staged is now 16.10 ms.

**Pixels are stored in the panel's byte order, not the CPU's.** A frame is
76,800 pixels; swapping each one on the way out is 76,800 swaps on the critical
path, every frame. Storing them pre-swapped moves that to `fb_rgb()`, which runs
once per *colour* - a ten-thousand-pixel fill swaps once. The cost is that a
value in `fb->px` is not a normal RGB565 number, which the header says loudly.

#### Two panel settings, found the hard way

The first self-test came back with a white background and every colour its
complement *and* the corners swapped left for right. Both at once, which is why
the earlier demo scene could not diagnose it - eight colour swatches in a row
look much the same mirrored, and no single explanation fit.

1. **Inversion.** Most ST7789 boards want `0x21` (INVON) and this one wants
   `0x20`. With it wrong, black is white and every colour is its complement.
2. **`MX` and `MY` mirror the panel's own axes, and `MV` exchanges them
   afterwards.** So with `MV` set, the bit that flips what the viewer sees as
   horizontal is `MY`, not `MX`. Reaching for the intuitive one turned a
   left-right mirror into a 180 degree rotation - the same mistake twice, not a
   new symptom. Landscape is `0xA0` = `MV | MY`.

The test that settled it is kept as `-D SMARTOS_GFX_SELFTEST`: a different colour in
each corner and a wide bar across the middle, so inversion, colour order and
rotation each fail in their own distinguishable way.

## Stage 3.3 - sending only what changed

A full frame costs 25 ms. Almost nothing an interface does is a full frame, so
the compositor tracks which rectangles changed and flushes those instead.

```
  cursor       40x20       1600 bytes    0.97 ms    1.6 MB/s   1026.7 FPS-equivalent
  button      100x40       8000 bytes    2.27 ms    3.5 MB/s    441.1 FPS-equivalent
  status bar  320x24      15360 bytes    2.65 ms    5.8 MB/s    377.2 FPS-equivalent
  half screen 320x120     76800 bytes   12.48 ms    6.2 MB/s     80.1 FPS-equivalent
  whole frame 320x240    153600 bytes   25.25 ms    6.1 MB/s     39.6 FPS-equivalent
```

A moving 40x20 box on a static background, 150 frames:

```
  regions per frame      : 1.00 average, 1 worst
  pixels sent            : 129000  (full frames would be 11520000)
  work per frame         :   0.95 ms ->  1048.0 FPS
  same frames, full push :  25.25 ms ->    39.6 FPS
  speed-up               : 26.5x, sending 1.12% of the pixels
```

The erase and the redraw overlap at a 3 px step, so they merge and the average
comes out at one transfer per frame rather than two.

The bandwidth column is the interesting one. It falls off badly for small
rectangles - 1.6 MB/s for the cursor against 6.1 for the whole frame - because
the blit is still **one SPI transaction per row**. Dividing through: a 40x20
flush spends 49 us per row to move 8 us of pixels, and a full-screen flush 105
us per row to move 64. Both give the same answer, about **41 us of fixed
overhead per transaction**, which is what stage 3.4 exists to remove.

So the win here is real but not yet complete: 26.5x from sending less, with
another factor waiting in sending it in fewer pieces.

#### The merge rule, and the mistake in the first one

The damage list is eight fixed slots in `fb_t` - fixed because the draw path
must never touch the allocator. New rectangles merge into existing ones when
that is cheaper than a second transfer; when all eight are full, the new one is
merged into whichever existing region grows least. That last case costs pixels,
never correctness: a union always covers the real damage.

The first version of `should_merge` forced a merge whenever two rectangles
overlapped, reasoning that the overlap would otherwise be sent twice. It would -
but the bytes are read out of the framebuffer at flush time, so both copies are
identical and the panel cannot tell. Overlap costs time and nothing else.

What that rule did cost was the commonest shape in an interface. A box outline
is four thin rectangles, and its top edge and left edge share exactly one corner
pixel - so the merge was mandatory, and four lines totalling 638 pixels became
their bounding box of 24,000. A 37x pessimisation in the case that matters most.

The fix was to delete the special case. It is arithmetic only now: merge when
the union adds fewer than 128 pixels - one transaction's 41 us buys about 125 at
the measured rate - or when it inflates the transfer by less than a quarter.
Overlap needs no rule of its own, because overlapping rectangles have a union
smaller than the sum of their areas, so the waste is negative and the first test
merges them anyway. The right answer, for the right reason.

#### The test that found it

`damage_logic_test()` runs the tracker with no panel attached and checks five
cases, each chosen because it fails differently:

```
  overlapping             2 in -> 1 regions (want 1)    4800 px touched,   4500 sent  OK
  edge to edge            2 in -> 1 regions (want 1)    4800 px touched,   4800 sent  OK
  opposite corners        2 in -> 2 regions (want 2)    1600 px touched,   1600 sent  OK
  box outline, 4 sides    4 in -> 4 regions (want 4)     640 px touched,    640 sent  OK
  12 into 8 slots        12 in -> 7 regions (want <=8)  4800 px touched,   8800 sent  OK
```

Every case also asserts the invariant that actually matters: **every rectangle
ever marked is still fully contained in some region**. A region list that fails
that leaves stale pixels on the glass, which presents as "the screen is
sometimes wrong" and is miserable to chase later. Counting regions is how the
efficiency is judged; containment is how the correctness is.

The overflow case comes out at 7 rather than 8 because `coalesce()` runs after a
forced merge and the grown region can then absorb another - fewer than the cap
is fine, more is not, so the check is an upper bound.

## Stage 3.4 - one transaction per rectangle

Rows were never the panel's idea. `CASET`/`RASET` set an address window once and
everything after `RAMWR` pours into it as a continuous stream, wrapping to the
next row by itself. Sending one SPI transaction per row was the driver's habit,
and it cost about 41 us each - 9.8 ms of a 25 ms frame spent on nothing.

So the stream is cut into chunks of whole rows instead, as many as fit in an
8 KB staging buffer. A full frame goes from 240 transactions to 20.

```
                                            3.4      3.3
  cursor       40x20    1600 bytes     0.38 ms   0.97   2.6x    4.3 MB/s
  button      100x40    8000 bytes     1.11 ms   2.27   2.0x    7.2 MB/s
  status bar  320x24   15360 bytes     1.85 ms   2.65   1.4x    8.3 MB/s
  half screen 320x120  76800 bytes     8.03 ms  12.48   1.6x    9.6 MB/s
  whole frame 320x240 153600 bytes    15.99 ms  25.25   1.6x    9.6 MB/s
```

The moving-box frame from stage 3.3 went from 0.95 ms to **0.40 ms**, which is
40x a full push rather than 26x.

**The frame is now within 0.61 ms of the wire.** 153,600 bytes at 80 MHz is
15.36 ms and the measurement is 15.99 - about 96% of the link's theoretical
throughput actually carrying pixels. There is no second factor of two hiding
here; the panel is the limit now, and the only way past it is a faster bus.

#### The second staging buffer

```
  full frame, polling (no overlap possible) :  18.55 ms   53.9 FPS
  full frame, queued  (copy under transfer) :  15.97 ms   62.6 FPS
  full frame, DMA straight from PSRAM       :  18.77 ms   53.3 FPS
  153600 bytes at 80 MHz                    :  15.36 ms  <- the floor
```

Staging is a memcpy out of PSRAM at ~38 MB/s while the wire takes bytes at ~10.
With one buffer those alternate - copy, wait, copy, wait. With two, the copy for
chunk N+1 runs while chunk N is still going out. Polling cannot overlap by
construction, so running the same frame both ways prices the overlap exactly:
**2.58 ms**, which is about what 153,600 bytes of PSMRAM read should cost. The
memcpy has disappeared under the transfer.

The ordering rule that makes it correct is to **reap before filling, never
before sending**: a staging buffer is safe to write only once the DMA engine has
finished reading it, which is what `lcd_bus_wait_one()` establishes. That is why
the bus layer grew a way to reap exactly one completion - the blit needs to know
that one specific buffer is free, not that the bus has gone idle.

Asking the DMA engine to read PSRAM directly is still slower (18.77 against
15.97) even now that a transaction is thousands of bytes rather than one row.
Stage 3.2 found the same thing per-row and the obvious objection was that the
transactions were too small for it to matter. They are not small any more and
the answer did not change, so the question is closed: **staging through internal
RAM wins, and it wins because the copy is free while the wire is busy.**

#### What this fixed in stage 3.1's numbers

The queued path used to be *slower* than polling - 22.64 ms against 20.09 - and
the write-up put that down to a 10.6 us per-transaction penalty times 240 rows.
That was the right arithmetic about the wrong design. `lcd_data()` in queued
mode called `lcd_data_async()` and then `lcd_bus_wait()` immediately, so the
four-deep queue was never once used: every row was synchronous, and queued mode
paid the interrupt's cost for none of its benefit.

With chunks the same benchmark reads:

```
  polling   15.89 ms/frame   62.9 FPS  9.67 MB/s   other work done: 0
  queued    15.87 ms/frame   63.0 FPS  9.68 MB/s   other work done: 1595249
```

Identical wall-clock time, and one of them leaves the core free for a million
and a half iterations of something else. That is what stage 3.1 was supposed to
demonstrate and could not, because the driver underneath it was not yet using
what the queue offered.

#### The new floor, and what it is made of

```
  address window (CASET+RASET+RAMWR) :  117.2 us, whatever the size
  transactions per full frame        : 240 -> 20  (12 rows each)
  a 40x20 cursor is 1600 bytes = 160 us on the wire at 80 MHz
```

A cursor-sized flush is now 0.38 ms, of which 117 us is setting the address
window and 160 us is pixels. The window setup is five *polling* transactions
carrying eleven bytes between them, and it costs more than a third of a small
flush. The bottleneck for small rectangles has moved from the pixel path to the
command path - worth knowing before anyone tries to make small flushes faster by
sending fewer pixels, which is now the part that is already cheap.

`lcd_fill_rect` is chunked the same way, with one difference: every chunk is the
same bytes, so it needs no second buffer. Several transfers may point at the one
staging buffer at once because nothing is going to rewrite it underneath them.

## Stage 3.5 - text

A 5x8 bitmap font drawn in a 6x10 cell and scaled by whole numbers: 53 columns
by 24 lines at scale 1, 26 by 12 at scale 2. API in `src/gfx/text.h`:
`fb_text` (ink only, for text over a picture), `fb_text_bg` (paints the whole
cell, for anything rewritten in place), `fb_text_width` / `fb_text_height`.

#### The font is pictures, not hex

The glyphs were drawn from scratch for this project, so there's no licence to
track. They live in `tools/font5x8.txt` as ASCII art, one 5x8 block per
character, and `python tools/gen_font.py` turns them into `src/gfx/font5x8.h`.
The header is output and says so. 95 glyphs as 760 hex bytes can't be reviewed
by eye; 95 pictures can, and `--preview TEXT` prints any string the way the
panel will draw it.

The generator does more than parse. It fails on anything that would compile
but draw a wrong letter: a row that isn't exactly five of `#`/`.`, a missing or
duplicated character, a blank glyph, and ink on the descender row (row 7) in
anything other than `g j p q y , ;`. The last one catches a glyph drawn one row
too low, which is otherwise invisible until someone looks closely at a
screenshot.

#### One call, one damage region

```
  43 chars, scale 1       : 1 region(s), 258x10 at (10,50)   OK
  off the right edge      : region ends at x=320 (screen is 320)    OK
```

This is the decision the renderer is built around. Text writes pixels directly
rather than through `fb_pixel()`, because `fb_pixel()` marks damage per pixel.
A 43-character line would have fed about 2,400 one-pixel rectangles through the
stage 3.3 merge logic. That's correct in the end, but thousands of times more
work than the drawing. Instead the whole string is marked once, as its bounding
box, and clipped at the screen edge like everything else.

#### What drawing costs, and the build it's measured on

```
                              first    second    final
  opaque,      scale 1        6.74     12.22     2.53   us per character
  transparent, scale 1        6.74      4.77     1.68
  opaque,      scale 2       24.56       -      15.98
```

The first version walked screen pixels and divided by the scale to find each
glyph bit. It cost the same opaque as transparent, and the same per pixel at
every scale. That suggested the time went into the loop rather than the writes.

The second version walked the glyph instead, repeating each row and column `s`
times. That removed two divisions per pixel, and opaque got nearly twice as
slow. The reason was the build: **this firmware is compiled at `-Og`**
(`CONFIG_COMPILER_OPTIMIZATION_DEBUG`, ESP-IDF's default), which unrolls
nothing. Four nested loops, the innermost running exactly once at scale 1, cost
more per pixel than the divisions had.

The final version is written the way an optimiser would have left it, so its
speed doesn't depend on the build. Scale 1 is straight-line stores, six per cell
row. Larger scales expand one screen row into a stack buffer and `memcpy` it
`s` times. A cell straddling a screen edge takes a separate path with a bounds
test per pixel, which keeps that test out of the path nearly every cell takes.
`TEXT_MAX_SCALE` (8) exists because of that stack buffer.

**The `-Og` finding reaches further than text.** Every CPU-bound number in this
README was measured on a debug build: the kernel's switch timings and the
framebuffer fills, for example. The SPI-bound numbers are mostly unaffected,
because the wire is the limit there. Moving to `-O2` is a project-wide decision
with its own risk. The kernel's shared state was only ever tested under `-Og`,
and a missing `volatile` or barrier is exactly what an optimiser exposes. So
it's left as a separate step, not slipped in here.

#### A counter rewritten in place

```
  region per update   : 1980 px (3960 bytes)
  format+draw+flush   :  683.8 us per update
```

200 updates of a status line, each `snprintf` + `fb_text_bg` + `fb_flush`. The
line is opaque, so each update completely replaces the last one. There's no
erase pass and no ghost of the old digits. Of the 684 us, about 510 is the flush
(117 us of window setup plus 396 us of wire), so the panel is still most of the
cost of changing a line of text.

The glyph sheet stays on the panel after boot, for judging the font by eye. It
shows every glyph, both pangrams, digits and descenders at scale 2, scale 3,
transparent text over stripes, and text clipped at both edges.

## Stage 3.6 - buttons as an event stream

The old input API was `input_poll()` plus held/pressed/released bitmasks,
sampled from core 0's main loop. It had two faults a UI would hit. A tap shorter
than the gap between two polls vanished, because a mask only says what is true
now. And every consumer had to poll at the right rate or miss edges. Now every
accepted edge becomes a record `{time, seq, PRESS/RELEASE/REPEAT, button}` that
waits in a `k_queue` until someone takes it.

#### Who runs what

- **The sampler is a kernel task pinned to core 1**, sampling every 2 ms on the
  kernel's own tick, whatever core 0 is doing. Everything it touches is IRAM or
  DRAM, because core 0 turns the flash cache off whenever it writes flash. So it
  reads `GPIO_IN_REG` directly instead of calling `gpio_get_level()`, which lives
  in flash. The pin table is `DRAM_ATTR` too: without that, a `const` table is
  `.rodata`, which is flash behind the same cache.
- **The consumer is core 0's main loop**, because drawing needs the SPI driver,
  and the SPI driver is FreeRTOS code. It drains the queue with
  `k_queue_try_recv`, which never blocks and is safe from any context.

This is also the first time a `k_queue` has crossed from a kernel task into a
non-kernel context. Until now both ends were always kernel tasks.

The sampler is created **before** the demo tasks. The task table holds 16, and
the demo already fills 15, so a debug flag that adds one more would silently
lose whichever task was created last. Losing a demo task costs a few log lines;
losing the sampler leaves the buttons dead.

#### A full queue drops; it doesn't block

If nobody drains the queue, new events are dropped and counted. Blocking the
sampler instead would stop it debouncing, and when it resumed it would report
edges that were long over. Every event carries a sequence number that keeps
counting through drops, so a consumer can see exactly where a gap is and how
wide it is.

#### The debouncer, tested from a script

`input_step(mask, now)` is exactly one pass of the sampler's loop, with the
time passed in rather than read. So a script can feed it bounces, glitches and
holds in microseconds of real time, without anyone touching a button. The script
runs on every boot, before core 1 starts:

```
  clean press and release        2 events, PRESS 12 ms after contact    OK
  contact bounce, 5 edges/10 ms  1 PRESS, 1 RELEASE                     OK
  8 ms glitch                    0 events                               OK
  held for 1000 ms               PRESS + 5 REPEAT (every 120 ms) + RELEASE OK
  two buttons, one sample        PRESS UP then PRESS DOWN, same ms: yes OK
  one bouncing, one clean        DOWN at +12 ms, 0 UP events            OK
  40 events into 32 slots        32 kept, 8 dropped, next seq jumps 9   OK
```

The one-bouncing-one-clean case is there because of a real flaw in the old
driver. It ran one settle timer for all six buttons, so a single bouncing
contact held back every other button's edges until it settled. Debouncing is
per button now, and the test holds UP bouncing for the whole case while
checking that DOWN still lands exactly 12 ms after contact.

Timing constants: sample every 2 ms, debounce 12 ms, repeat after 400 ms and
then every 120 ms, 32-event queue. An event's `t_ms` is when the edge was
*accepted*, so it trails the physical contact by the debounce time. The repeat
schedule restarts from the current time rather than from the previous repeat,
so if the sampler is ever held off it picks the rhythm back up instead of
firing a burst to catch up. A button already held when the sampler starts
becomes its starting state, not a press. Reporting it would invent an edge
nobody made.

#### The live screen

Every box on the screen is lit and unlit by events alone, never by reading
button state, so a lost event would leave a box stuck the wrong way. The stats
panel shows two views of the held buttons: one rebuilt from events, one from the
driver's own state. If they ever disagree while the queue is empty, an event was
lost. It also shows the event count, drops, sequence gaps, and the latency from
acceptance to consumption. The last nine events scroll along the bottom and are
echoed to the serial log as `[input] ...`.

Core 1 no longer halts after the kernel demo, because the sampler is a task that
never exits. That removes the `last task exited, halting core 1` line from the
boot log, and it is expected.

## Moving to -O2, and the scheduler race it turned up

Stage 3.5 found that the whole firmware had been built at `-Og`, ESP-IDF's
default. The switch to `-O2` was made as its own step, with every stage 2 test
re-run afterwards. Shared state that only works because the compiler happens
to reload it from memory is exactly what `-O2` exposes. The setting is
`CONFIG_COMPILER_OPTIMIZATION_PERF` in `sdkconfig.defaults`. Assertions stay on.

**Review first.** Before switching, every point where the two cores
synchronise was checked:

- The spinlock uses `s32c1i` with a `"memory"` clobber, and unlock is `memw`,
  store, `memw`.
- The mailbox puts barriers on both sides of each handover.
- Every flag shared with assembly or the other core is `volatile`.
- Every wait loop either calls a function in another file or takes `k_lock()`,
  so the compiler has to reload what it tests.

The review found nothing that `-O2` should break, and on hardware nothing did.

**What changed in the numbers:**

| | `-Og` | `-O2` | |
|---|---|---|---|
| `hog` iterations (pure compute) | 1.30 M | 2.28 M | 1.75x |
| clear, pixel loop | 4.41 ms | 4.40 ms | unchanged |
| full frame | 15.98 ms | 15.93 ms | unchanged |
| address window | 117 us | 103 us | -12% |
| moving box, per frame | 0.40 ms | 0.33 ms | 48x a full push, was 40x |
| text opaque / transparent | 2.53 / 1.68 us | 2.24 / 1.31 us | per character |
| peak task stack | 704 B | 720 B | `-O2` inlines more, so frames grow |

The fill result matters more than the speed-ups. Stage 3.2 concluded that PSRAM
bandwidth, not the CPU, limits a fill, and that was measured on a debug build.
Under `-O2` the instruction stream got faster and the fill did not change at
all, which confirms that conclusion. The SPI-bound numbers held, as expected.
The one compile error `-O2` raised was a real one: its deeper format-string
analysis caught `ui_log_push` from 3.6 copying a 64-byte line into a 54-byte
slot. The cut was intentional, and `%-52.52s` now says so.

**Tests re-run under `-O2`:** default demo, `SMARTOS_PREEMPT_SOAK`,
`SMARTOS_TEST_STACK_OVERFLOW`, `SMARTOS_TEST_CORE1_FAULT`. All passed, plus the new race
test below. The fault test showed one report printed twice, which turned out to
be a code bug rather than a compiler effect. `wake_core1()` reported a pending
fault without clearing it, and the 3.6 main loop then reported it again.
`kfault_report()` now clears its own flag, so no call site can forget to.

#### The race: one task running on two cores

The default build's first long run looked like a hang. Kernel time was
advancing, but the input sampler's switch count sat frozen at 457 for two
minutes. Tracing it showed the sampler was fine. Once it is the only task on
core 1, a sleep never switches anywhere: `k_yield` idles in `waiti` inside the
task's own context, then finds the task itself as the next to run and returns.
No switch happens, so none is counted. The heartbeat now counts the sampler's
own passes (`input_samples()`) and shows one every 2.00 ms.

The trace also showed a real bug, and this one is independent of optimisation.
While a task idles in place like that, the scheduler lock is released, and when
the deadline passes the task is marked `READY`. For a `K_CPU_ANY` task, that was
all the other core needed to claim it. It would switch to the stack pointer
saved at the task's last real switch, which is a stale context, and the same
task would then run on both cores on one stack. The sampler escaped only
because it is pinned to core 1. The `ticker` is not pinned, and it sleeps at
high priority.

`SMARTOS_TEST_SLEEP_CLAIM` reproduces the race. A single `K_CPU_ANY` task sleeps
1 ms, 3,000 times, alone on core 1, with core 0 in the scheduler beside it. It
holds a flag across each sleep, so a second copy would find the flag taken.
Before the fix the second copy never got that far: core 0 took a **double
exception** and core 1 an **IllegalInstruction** within the first few sleeps,
and the board boot-looped. After the fix:

```
[claim] 3000 sleeps, 0 on core 0 / 3000 on core 1, 0 times a second copy of this task was running OK
```

The fix is two lines in `ksched.cpp`. `pick_next` skips any task that is
another core's `current`, because a core's current task is exactly the one
whose stack it is on, whatever the state field says. And when `k_yield` picks
the task that is already running, it marks it `RUNNING` again instead of
leaving it `READY`. Tasks that switch out properly still migrate: `smpA` and
`smpB` still split their rounds across both cores. A task that sleeps in place
now stays on the core it's on, which is correct: that core is still using its
stack.

**Why the review missed it:** the review looked for data the compiler might
cache. This bug is a protocol error, a state value that was true and still
insufficient, and a checklist of barriers and `volatile`s can't catch that.
It was found because the heartbeat reported something that looked impossible
and the trace was followed until it made sense.

#### Still open (closed in stage 4.1)

`kmbox_post()` checks for an empty slot and then claims it in two separate
steps. Two tasks posting at once, or one preempted between the steps, could
take the same slot. Today there is only one poster, so it can't happen yet.
It needs a compare-and-swap on the slot state before the mailbox carries real
work in stage 4.

