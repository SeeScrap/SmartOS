# Stages 1 and 2 - the board, and a kernel on core 1

*Part of [the record](README.md) · [back to SmartOS](../../README.md)*

---

## What the board actually did

```
core 1    : asleep, never started by IDF
[core1] vector table is ours, faults are recorded not silent
[kernel] tick armed: 1000 Hz, 240000 cycles, CPU int 6 (CCOMPARE0)
[alpha] i=0  sp=0x3fc97070      <- separate stacks, interleaved by the scheduler
[beta]  i=0  sp=0x3fc98080
[deep] round 0: yielded from 6 frames deep, all intact
[heap] reallocated 2048 -> 0x3fc9d560 (reused the hole)
[core1 via core0] printed with a real printf, by the other core
[mbox] core 0 summed 16 squares -> 1240 (expected 1240) OK
[ticker] tick=25 / 50 / 75 / 100 / 125 ms
[core0] core 1 tick counter: 818 -> 918 over 100 ms
```

100 ticks in 100 ms - the kernel's clock is exactly 1000 Hz. 29 context
switches with no corruption. Deepest stack use across seven tasks was 592 bytes
of the 4096 each is given, so `K_STACK_SIZE` has plenty of room to come down.

## Preemption

A task that never yields no longer owns the core. The demo's `hog` spins for
200 ms without a single `k_yield`, and the ticker keeps printing straight
through it:

```
[hog] spinning for 200 ms and never yielding - watch the ticker
[ticker] tick=25 / 50 / 75 / 100 / 125 / 150 / 175 / 200 ms
[hog] done: 2059920 iterations, and I never once gave up the core
  core 1: 80 switches, 200 tick-driven scheduling points (preempt on)
```

Under the cooperative scheduler the same demo printed nothing from the ticker
until tick 202, after the hog had finished. Three runs back to back, no faults.

The interrupt entry ([kernel/kvectors.S](../../components/smartos/arch/xtensa/kvectors.S)) leaves
exception mode, saves all sixteen address registers plus SAR and the loop
registers, and calls C on the interrupted task's own stack. That last choice is
what makes it simple: `k_yield()` from inside the interrupt is an ordinary call,
and when the task is scheduled again it returns straight back into the exit path
and `rfe`s to where it was.

## SMP

One scheduler, one ready queue, both cores pulling from it:

```
  id name        state  cpu aff  switches
   6 hog         DEAD    0   *           8
   8 cpu0idle    READY   0   0          33
   9 smpA        READY   1   *         129
  10 smpB        RUN     0   *         140
  core 0: 70 switches
  core 1: 396 switches
[smpA] 85 rounds on core 0, 115 on core 1
[smpB] 87 rounds on core 0, 113 on core 1
```

The same task runs on either core from one round to the next, and the split
moves around between runs (15/185, 89/111, 77/123 across three) exactly as two
cores racing for the same queue should. A task is claimed by being moved out of
`K_READY` under the scheduler spinlock, which is what stops both cores walking
off with the same one.

**Core 0 is borrowed, not taken.** It still owes FreeRTOS the USB console, the
flash driver and the mailbox worker, so instead of seizing it outright the
kernel enters through a FreeRTOS task (`k_smp_join`) and keeps one task pinned
there - `cpu0idle` - whose whole job is to hand the slice back with
`vTaskDelay` and then ask for it again. WiFi, flash and the console all survive.

The honest limits of that trade: the kernel does not preempt on core 0. Our tick
interrupt lives on core 1's vector table, so tasks running on core 0 are
preempted by FreeRTOS instead and reach our scheduler when they yield. Tasks are
also `K_CPU_ANY` by default; `k_task_create_on` pins one to a core when that
matters.

## Synchronisation

The kernel had no way for its own tasks to talk to each other until this stage -
only shared variables and hope. The spinlock in `kspin.h` is not a substitute:
spinning is right for the few instructions of a scheduler critical section and
completely wrong for one task waiting on another. These block instead, moving
the task to `K_BLOCKED` so the scheduler stops picking it.

```
[consumer] received 50 items, sum 1275 (expected 1275) OK
[muxA] done, counter now 200
[muxB] done, counter now 400
```

The mutex result is the one that means something. Two tasks, both cores,
preemption on, each adding to the same counter 200 times - with a `k_yield()`
deliberately placed *inside* the read-modify-write, so the lock has to hold
across a context switch rather than merely across an instruction. 400 exactly,
on every run. The queue is smaller than the message count on purpose, so both
the send-blocks-on-full and receive-blocks-on-empty paths get used.

Wait lists are one `uint16_t` per object, one bit per task - which is also why
`K_MAX_TASKS` is 16 and not a round number.

Priorities are lower-number-wins, with round-robin surviving inside each level.
One placement is worth knowing about: `cpu0idle` is at NORMAL, not at an idle
priority, because it is the only thing handing core 0 back to FreeRTOS. Starving
it would take the USB console and the flash driver with it.

## Three bugs the hardware found that review had not

1. **The tick ISR was writing into the interrupted frame's base save area.**
   The sixteen bytes below any Xtensa stack pointer belong to the window
   overflow handler. Scribbling there corrupted registers that were reloaded
   much later, and the failure surfaced as a double exception inside the ROM
   printf - nowhere near the cause. Fixed by reserving 32 bytes instead of 16.
2. **Both cores were writing the console with no arbitration.** `esp_rom_printf`
   on core 1 and `printf` on core 0 push at the same USB-serial-JTAG FIFO. Fixed
   with a real cross-core spinlock built on `S32C1I` ([kernel/kspin.h](../../components/smartos/kernel/kspin.h)).
3. **`k_exit` halted the core while tasks were still sleeping.** "Nothing is
   READY" is not "nothing is left" - a sleeper becomes runnable when the tick
   says so. Fixed by idling in `waiti` while any task is still asleep.

## Four more the hardware found while bringing up preemption

1. **Only a0-a3 were saved.** The register window does not protect a4-a15
   across a `call4`: `ENTRY` rotates WINDOWBASE, so the callee sees them as its
   own a0-a11. It showed up as an argument to `esp_rom_printf` arriving as
   garbage.
2. **The base save area did not move with the stack pointer.** Dropping `a1` to
   carve an interrupt frame orphaned the sixteen bytes below the old SP - and
   the call8/call12 overflow handlers *read* the caller's SP back out of
   `[sp-12]` to decide where to spill a4-a7. It has to be copied down on entry.
3. **...and copied back on exit.** While `a1` pointed at the interrupt frame,
   every overflow wrote to the copy; the moment `a1` went back, the matching
   underflow read from the original. Reconciling only one direction turned a
   plain `retw` in `k_ticks()` into a stack pointer made of code addresses.
4. **Preemption inside the ROM printf.** Every early failure had the
   interrupted PC inside ROM. `klog` now holds the scheduler off for the length
   of a line - which also stops two tasks interleaving their output.

## And one that was not a bug at all

The first SMP runs had every task on core 1 and none on core 0, which looked
like a scheduler fault. It was not: the demo's tasks either slept or were the
single running task, so at the instant core 0 asked for work the ready queue was
genuinely empty. Two cores only visibly share work when there is work sitting
there to be shared - the SMP tasks had to be made CPU-bound and long enough to
span hundreds of milliseconds before anything interesting happened.

## Two more from the SMP and IPC work

1. **`k_preempt_hold` was global.** Fine on one core, wrong on two: `klog()` on
   core 0 raised it and quietly stopped core 1 being preempted for the length of
   a line printed by the other core entirely. A critical section belongs to the
   core that entered it, so it moved into `k_percpu_t`.
2. **`logln` never took the console lock** - only `logf` did - and the lock's
   10 ms timeout was too short anyway, because it is held across a `printf` that
   blocks until the USB FIFO drains. Two cores printing produced interleaved
   characters until both were fixed.

## The stack guard, and what it took to make the test honest

Every stack has a 256-byte run-off area below it, and the word immediately under
the usable stack is checked on every switch-out - one compare per switch. With
`-D SMARTOS_TEST_STACK_OVERFLOW`:

```
[overflow] overrunning a 2048 byte stack on purpose
  11 overflow    DEAD    1   *   8     2     2048/ 2048
  !! task 11 overran its stack (it kept running - the run-off
     area below it absorbed the damage, but its stack is too small)
```

Getting there took three corrections, and none of them were in the guard:

1. **No run-off area at all.** The overrun went straight into the neighbouring
   task's stack - they all come from the same heap - and the board boot-looped
   on an interrupt watchdog before the guard could say anything.
2. **The run-off area was there but the test overran by too much.** A task that
   has overrun still has to be switched out, and switching writes about 200
   bytes *below* the stack pointer: a base save area per live window, k_yield's
   frames, and the 112-byte interrupt frame if the tick lands there. Ten bytes
   of headroom meant the switch itself wrote past the allocation into the next
   heap block's header, the heap chain looped, and core 0 wedged. That is also
   why `K_STACK_GUARD` is 256 and not 64.
3. **The test only wrote both ends of its oversized array.** The guard word sits
   four bytes below the usable stack, which the two ends happened to miss, so
   the first clean run reported nothing at all.

The guard detects, it does not protect - a task that overruns keeps running on a
stack that is too small. What it buys is that the failure has a name and a task
id instead of being a lockup somewhere else entirely.

Also checked statically, from the ELF: `k_vector_table` (named `s3_vector_table` until R3a) is 1 KB aligned
(VECBASE requires it) with all fifteen vectors on their exact offsets, and every
function and variable core 1 touches is in IRAM/DRAM, never flash.

## Measurements from stage 1

| | value |
|---|---|
| PSRAM | 8,386,279 bytes |
| framebuffer (320x240 RGB565) | 153,600 bytes, 1.8% of PSRAM |
| SPI 80 MHz | 20.09 ms/frame -> 49.8 FPS, 7.65 MB/s |
| fixed cost per SPI transaction | 14.6 us |

Measured first on a 3.5" ILI9488, which forced 18-bit colour over SPI - three
bytes per pixel, 460,800 per frame, a 19 FPS ceiling. The 2.4" ST7789V takes
RGB565 directly, so a frame is 153,600 bytes and the ceiling is 49.8 FPS.

Full-screen redraws are still not affordable at frame rate, which is what
forces the dirty-rectangle compositor in stage 3. The per-transaction cost
matters more now, not less: a 320-pixel row is only 640 bytes, so 14.6 us of
fixed overhead per transfer is a larger share of it than it was at 1440. Small
rectangles have to go out as one transfer, not row by row.

## Bringing it up

First run with a board attached should print, in order:

```
core 1    : asleep, never started by IDF
[core1] alive
[core1] bringing up the kernel
[kernel] tick armed: 1000 Hz, 240000 cycles, CPU int 6 (CCOMPARE0)
[alpha] i=0 ...          <- context switch works
[deep] round 0: yielded from 6 frames deep, all intact
[ticker] tick=... ms=...  <- the tick interrupt works
[kheap] .../49136 bytes used ...
[core1 via core0] printed with a real printf, by the other core
```

If it stops before `[core1] alive`, the wake sequence in
[port/kcore1.cpp](../../components/smartos/port/kcore1.cpp) is where to look. If it stops later,
core 1 has faulted and core 0 prints a decoded report - to check that path
itself works, build with `-D SMARTOS_TEST_CORE1_FAULT`.
