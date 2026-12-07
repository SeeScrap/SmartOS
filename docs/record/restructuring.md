# The restructuring, and what two reviews found

*Part of [the record](README.md) · [back to SmartOS](../../README.md)*

---

Everything above was built stage by stage, and then taken apart and put back
together so that somebody else could build on it. That work has its own
record, because the mistakes in it are worth as much as the result.

## R0-R8 - making it something to build on

The system worked. It was hard to join. Each of these was measured first and
fixed after, in this order, one commit per step:

| | what it was | what it is |
|---|---|---|
| **R0** | "the tests pass" meant somebody counting lines by eye | `tools/boot_check.py` resets the board, counts, and compares the case **names** against a committed baseline - so a test that stops running is noticed, not just one that fails |
| **R1** | ~130 settings across a dozen headers, 15 of them written twice, two already drifted apart | one file, [include/smartos_config.h](../../include/smartos_config.h): 18 sections, every entry `#ifndef`-wrapped so a project overrides it from `build_flags` without editing it |
| **R2** | `main.cpp`, 1,775 lines, boot sequence mixed with twenty stage-2 demo tasks | a boot sequence you can read; the suites live in `src/tests/`, one file per area |
| **R3-R6** | the kernel included the HAL, which pulled FreeRTOS back into the kernel directory | one seam, [components/smartos/port/kport.h](../../components/smartos/port/kport.h); `components/smartos/kernel/` has no ESP-IDF header in it at all |
| **R7** | "the kernel is separable" was a claim in a README | [examples/kernel_blink/](../../examples/kernel_blink/) - a separate project, kernel plus three IDF components, no OS file in it, and it blinks |
| **R8** | - | the documents, and a board that prints what it was built with |

One number says whether R3-R6 worked: `grep -rn "esp_\|freertos/" components/smartos/kernel/` returns five hits, and all five are comments naming `esp_rom_printf` in prose.

## A1 - paying for what is used, and nothing else

The question that started it was "can SmartOS replace the RTOS and take the
whole chip". The measured answer is in
[What it would cost to take core 0 as well](core-0.md),
and it is not the answer the question expects: **FreeRTOS is 2.1% of the
flash. The Wi-Fi stack is about 65%.** So the work was to stop paying for
what the board does not use, one measured change at a time. The table in that
chapter has it change by change: **76,660 bytes of flash and 7,844 of internal
RAM given back**, while the self-test went from 48 cases to 75.

> **The absolute sizes in that table are 9,920 bytes low, and finding out why
> is worth more than the table.** They were taken on a board whose generated
> `sdkconfig` still had `CONFIG_ESP_SYSTEM_MEMPROT` switched off - a leftover
> from the S7a experiment, which turned it off to find out whether loaded
> machine code could run at all. `sdkconfig.<env>` is generated and
> gitignored, and ESP-IDF does not re-apply `sdkconfig.defaults` to one that
> already exists, so the setting stayed off locally for weeks while every
> measurement after it was taken on that board.
>
> **The repository never had it off**, and a fresh clone has always built with
> protection on. Delete the generated file and build again and this firmware
> is **1,050,153** bytes, not 1,040,225. The per-change figures hold, because
> each was measured back-to-back on the same board in the same state and the
> features they remove have nothing to do with memory protection - but the
> totals were a board's, not the repository's.
>
> Found by doing what the top of this file tells a newcomer to do: clone it
> fresh and build it. That is also the answer to whether this page's first
> command works - on a clean machine it took 3 minutes 41 seconds and produced
> a firmware that passes all 75 checks, with the memory protection on that
> stage 7 refused to trade away.

The one worth repeating: **three test buffers were sitting in `.bss` for the
whole life of the board** - 6,016 bytes of the scarcest memory on the chip,
held for tests that finish before the launcher is on screen.

## What the reviews found

Two rounds, ten findings, all fixed. The ones that mattered:

**A `#define` in `main.cpp` cannot tell `system.cpp` anything.** `main.cpp`
set `SMARTOS_KERNEL_TEST_BUILD` to say "this build has no app manager". The
two `#ifndef` that acted on it were in `system.cpp`, which never saw it - so
six stress builds ran the whole app section with no app manager and reported a
fault in Home and in the app loader. Neither was at fault. It is the second
time this exact mistake was made in this file; the derivation lives in a
header both sides include now, and the comment says it happened twice.

**Arithmetic in the bytecode machine could reach undefined behaviour.**
Signed overflow is undefined in C++, this build is `-O2`, and the numbers come
out of a file somebody else wrote. `b == 0` was checked; `INT32_MIN / -1` was
not, nor `-INT32_MIN`, nor any overflow of `+ - *`. The machine's whole claim
is that every way out is a checked error and not a fault. It computes unsigned
and casts back now, which is defined to wrap.

**`install` and `uninstall` built a file path from an unchecked name.** The
shell has `fs_path()` - "under /fs, no `..`" - and `cat` and `ls` use it. The
two commands that **write and delete** did not. `install ../sys/note 100`
wrote `/fs/sys/note.app`. The guard was on the read-only commands and missing
from the destructive ones.

**A 98-byte file could take half the kernel pool.** The loader's size check
bounded code, strings and constants but not globals or stack - the two it
multiplies by four - and `APP_KERNEL_MAX`, which exists so no app may take
more than 32 KB, appeared nowhere in the loader. The app manager could not see
it either, because an installed app's state lives in the VM and its
`user_size` is zero. Proved with a file built for the purpose:

```
[appload] refused hungry: wants 64235 B, and no app may take more than 32768
```

**The RAM page showed 284 KB and called it the whole chip.** The chip has
512 KB. The difference is the firmware placed at link time - IRAM code,
`.data`, `.bss` - which no heap figure reports and which cannot be freed. The
page shows all of it now, and `CHIP_SRAM_BYTES` is in the config file with a
comment saying why it has to be stated: ESP-IDF will not tell you.

And one the review did not find, because it was true and said so plainly:
`include/smartos.h` promised "mutexes, semaphores and queues, **all of them
with timeouts**". None of them has one. The header lists what is missing now -
no timeouts, no recursive mutex, no priority inheritance, no task
notifications - because a public header that overstates is worse than none.

