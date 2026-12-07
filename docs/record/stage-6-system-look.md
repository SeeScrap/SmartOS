# Stage 6 - how the system looks

*Part of [the record](README.md) · [back to SmartOS](../../README.md)*

---

Everything up to here was about what the board does. This stage is about what
it looks like while doing it.

## Stage 6.1 - a boot screen

![the boot screen](../screens/boot.png)

A boot used to look like what it was. The panel came up, the benchmark ran,
the graphics self-tests painted swatches, damage rectangles and a full sheet of
glyphs across the screen, and then Home appeared. Every one of those is a
measurement this firmware makes on every boot and is not going to stop making -
but nobody needs to watch it happen.

So the backlight now stays down from panel bring-up until the boot screen.
The tests still draw, still flush, over the same SPI at the same cost, in the
dark. Then [src/os/boot.cpp](../../src/os/boot.cpp) paints one screen - a mark, the
name, a spinner, and a line saying what is coming up - and fades the backlight
in over 160 ms. The mark is drawn, not an image: a chip with its pins and "S3"
across it, in the framebuffer's own primitives. Stage 6.2 brings real images
in, and this is the first thing that should be able to use one.

**The spinner turns on its own.** It has to: boot is not a loop, it is a
sequence of long synchronous steps, and a spinner that only moved when a step
finished turned nine times in two seconds and looked broken. It now turns every
90 ms from an `esp_timer` task on core 0, whatever core 0's main task is doing.
It does stall during a flash write - the cache is off and nothing else on the
core runs at all - and that pause is honest: it is the filesystem, and it is
short.

**It is held for 1.5 seconds** (`BOOT_MIN_MS`), the only place in this
firmware where time is spent on purpose. A boot screen nobody sees is not a
boot screen. The whole boot to Home is about 8 seconds, most of it the
self-tests, so the hold usually costs nothing at all: by the time the last step
runs, the screen has already been up for over two.

**`bootscreen` in the shell** paints it again over whatever is on the panel, so
it can be looked at - and screenshotted - without rebooting. While a preview is
up the status bar keeps off the panel, or the clock would repaint over the top
of the picture a second later and a screenshot of the boot screen would not be
one. The picture above was taken exactly that way.

#### Tests

One new case on every boot:

```
--- stage 6.1: the boot screen ---
  boot screen    up 2197 ms, 8 steps, 23 frames, 633 px of the mark at the end, duty 1023 OK
```

The last two figures are the ones that matter. "633 px of the mark at the end"
counts the mark's own blue in the framebuffer at the moment the boot screen
hands the panel over - it answers the question a screenshot cannot: was the
mark still there when the launcher took over, or had something drawn over it?
And the duty proves the backlight really did come up.

Default boot 46 OK, 0 FAIL; `-D SMARTOS_TEST_APPS` 117 OK, 0 FAIL;
`tools/shell_test.py` all OK, including the new command.

#### What this stage found

**Two different things were wiping the mark, and the same check caught both.**
The first version of the boot test read `0 px of the mark at the end`.

- `system_loop` cleared the screen and drew the status bar *before* holding the
  boot screen, so the last second of every boot was a spinner floating on an
  empty status bar. The hold now happens first, and the bar is drawn onto the
  panel the boot screen has already given up.
- `sdk_logic_test` draws lines and circles and counts the pixels - and it was
  doing it in the panel's own framebuffer, clearing it to black four times on
  the way. It never flushes any of that, so it never needed the panel: it has
  its own 320x240 buffer now, taken and given back around the test.

Neither was visible in a screenshot, because a screenshot is taken long after
boot is over. A number measured at the moment it matters found both in one run.

## Stage 6.2 - a picture behind Home

![Home with a wallpaper](../screens/home_wallpaper.png)

The picture is the user's, kept at [docs/art/wallpaper_src.jpg](../art/wallpaper_src.jpg) so the
wallpaper can always be made again. Putting another one in is one command:

```
python tools/mkimage.py my_photo.jpg src/gfx/wallpaper_data.cpp --dim 55
```

and a rebuild - a 5824x3264 photograph goes in, 320x216 comes out. The
`wallpaper` setting (0 or 1) turns it off without one.

#### No decoder on the board

A JPEG or PNG decoder is code, working memory and time on every draw, for a
picture that only changes when the firmware does. So the picture is prepared on
a computer - [tools/mkimage.py](../../tools/mkimage.py) scales it until it covers
Home's 320x216 area, centres and crops it (never squashes), dims it, and
converts it to RGB565 **already byte-swapped into the panel's wire order** (see
the note at the top of [src/gfx/fb.h](../../src/gfx/fb.h)). What reaches the firmware
is an array that can be copied straight into the framebuffer: no decoding, no
conversion, no allocation, and not one byte of RAM - it is read out of flash as
it is drawn.

The dimming is on that computer too, and it is not a detail. White text over a
photograph at full brightness is unreadable; at 55% the text wins and the
picture is still a picture. Doing it here costs the board nothing at run time.

#### Drawing over a picture

A flat background made "put the background back" a fill of one colour.
Everything in [src/ui/ui.h](../../src/ui/ui.h) that paints an area now takes a
picture or null, so an app with a background and an app without run the same
code:

- `ui_clear(fb, bg, x, y, w, h)` - the picture's own pixels from the same
  place, or the flat colour.
- `ui_row_bg(fb, bg, y, h, selected)` - and the chosen row is **blended** over
  the picture rather than painted over it (`fb_blend_rect`, 70%), so the
  wallpaper still shows through the highlight. Over a flat background it is
  the solid fill it always was, pixel for pixel.

Settings and the task manager pass null and are unchanged.

#### Text on a photograph

The first real picture made this obvious in a way the placeholder never could:
**grey names over a bright sky cannot be read at all.** The placeholder was
dark, so everything Home drew stood out against it; a photograph has bright
parts and dark parts, and the same grey is fine on one and invisible on the
other.

Dimming the picture far enough to fix that makes the picture not worth having.
What works instead, and works whatever the next picture turns out to be:

- **every line gets a shadow** - `ui_text(..., shadow)` draws the string once
  in near-black one pixel down and right, then in its own colour. It costs one
  extra pass of the same text and gives every glyph an edge.
- **the greys are lifted** over a picture: an unselected name goes from
  `FB_GREY` to near-white, the help lines from grey to a light grey.
- **the selected row blends at 85%**, not 70%. Over the dark placeholder 70%
  was plainly a highlight; over a bright sky it was a faint tint.

With the wallpaper off, Home draws exactly what it drew before - no shadows,
the old greys, a solid highlight.

#### What it costs

```
  Home shows the picture       320x216 in flash (138240 B); 58244 of 69120 px on the panel are the picture OK
  the setting turns it off     picture pixels 58244 -> 67; flat background 59845 of 69120 px OK
  and on again                 back on: 58244 px of the picture (was 58244)   OK
  what the background costs    whole picture 9208 us (15 MB/s from flash), one row blended 859 us OK
```

- **138 KB of flash**, 0 bytes of RAM. The firmware went from 390 KB to 529 KB,
  12.6% of the 4 MB partition.
- **9.2 ms** to paint the whole background, which is the flash cache's read
  speed and happens only on a full redraw - gaining focus, or the setting
  changing. Moving a row redraws two rows and the line under the list, not the
  picture. For scale, the flush that puts that frame on the panel is 15.4 ms.
- **859 us** to blend a selected row.

The first check is exact rather than approximate: the picture is 320x216 and
the app area is 320x216, so every pixel of it has exactly one place it can be
on the screen. 58,244 of 69,120 are the picture where the picture should be;
the other 16% is what Home draws on top - rows, names, the description line,
and now their shadows. Turned off, that count falls to 67 (pixels that happen
to match by colour) and the flat background takes 59,845.

Default boot 46 OK, 0 FAIL; `-D SMARTOS_TEST_APPS` 121 OK, 0 FAIL.

## Stage 6.3 - the radio

There is one radio in an ESP32-S3 and it is 2.4 GHz. Everything below was read
off the chip and measured on the air rather than copied out of a datasheet:

```
s3> wifi
  ESP32-S3 rev 0.2, 2 core(s)
  2.4 GHz Wi-Fi b/g/n: yes      5 GHz: no, not on this chip
  Bluetooth LE: yes   classic: no   802.15.4: no
  MAC  wifi 3c:dc:75:xx:xx:xx  ap 3c:dc:75:xx:xx:xy  bt 3c:dc:75:xx:xx:xz
  radio up: country TH , channels 1..13 (2412..2472 MHz), max TX 20.0 dBm
```

Wi-Fi and Bluetooth LE share that one radio and that one antenna. There is no
5 GHz band, no sub-GHz and no 802.15.4 on this part: a board that needs any of
those needs a second chip beside this one.

**Which channels may be used is a matter of law, not of radio.** The driver
enforces a country's plan, and IDF's default is the world-safe `01`, which
stops at channel 11 - so two channels this board is allowed to use at home
would never even be scanned. It is set to `TH` now (1..13, 2412-2472 MHz) and
`wifi country JP` would add channel 14 at 2484 MHz. Nothing in the radio
changes; what changes is what the driver will let it do.

**The radio is not started at boot.** It costs internal RAM and a launcher does
not need it, so `wifi up` starts it - the same way an app only runs when
someone opens it.

#### What is actually on the air

```
s3> wifi scan
  10 access point(s) in 2500 ms
  ch   MHz  rssi  auth    bssid              ssid
  --  ----  ----  ------  -----------------  ------------------------
   6  2437   -69  WPA2    ...                (hidden)
   6  2437   -70  open    ...                network-01
  11  2462   -83  open    ...                network-01
   1  2412   -87  WPA     ...                network-04
  ...
  per channel (country TH , channels 1..13):
    1  2412 MHz  4 ap(s), strongest -87 dBm
    6  2437 MHz  3 ap(s), strongest -69 dBm
   11  2462 MHz  3 ap(s), strongest -83 dBm
```

Channels 1, 6 and 11 and nothing else, which is what a 2.4 GHz band looks like
anywhere people have configured their routers properly: those three are the
only ones that do not overlap.

#### Comparing antennas

One scan is not a measurement - the same access point moves several dB between
scans and a weak one drops out of half of them. So
[tools/wifi_survey.py](../../tools/wifi_survey.py) takes five scans, keeps every
access point by its **BSSID** (its radio's own address, the only thing that is
the same one from scan to scan), and reports the median:

```
python tools/wifi_survey.py without.json      # antenna off
python tools/wifi_survey.py with.json         # antenna on
python tools/wifi_survey.py without.json with.json
```

The last one prints the same BSSIDs side by side with the change in dB, and
lists the access points that appeared in only one of the two - appearing at all
is itself a result. +3 dB is twice the power.

The surveys kept in [docs/radio/](../radio/) are the real measurements with
the identifiers taken out: every access point is numbered in the order it was
first seen, the same number in every file, so the comparisons still run - but
the neighbours' routers are not published along with them.

This matters because of what the module is: an **ESP32-S3-WROOM-1** has a
printed antenna and no connector, while a **-1U** has the U.FL connector and
*no printed antenna at all*. On a -1U with nothing screwed on, the radio is
working into a few millimetres of circuit board.

#### Which antenna this board uses: the printed one

The module is a generic `S3-N16R8` (WiFi+BT, 2.4 GHz) with a U.FL connector and
a pigtail to a 10 cm rubber-duck antenna - the right length for 2.4 GHz. So the
external antenna was measured against no external antenna, five scans each:

| | no external antenna | with it | after removing it again |
| --- | --- | --- | --- |
| access points seen | 14 | 10 | 6 |
| strongest | **-57 dBm** | -64 dBm | -58 dBm |
| detections over 5 scans | 42 | 27 | 16 |
| median change, same BSSIDs | - | **-4 dB** | **+0 dB** vs the first, **+5 dB** vs with |

Attaching the antenna made every single access point weaker - not one improved
beyond noise - and four dropped out of range entirely. Removing it put the
numbers back where they started. **A second pair of surveys, run separately
and later** (`*_run2.json` in [docs/radio/](../radio/)), came out the same
way: strongest -58 dBm without the antenna against -65 dBm with it, and all
four access points seen in both were 7 to 8 dB worse with it attached. (The count of access points moves with the
hour: the weak ones at -86 to -92 dBm sit on the detection floor and drift in
and out. What is stable, and what the comparison is made on, is the same BSSID
measured twice.)

-57 dBm with nothing attached is a **strong** signal, and that is the real
finding: this board has a working printed antenna, and the radio was already
using it. Why the external one was worse was not established - the photograph
shows it lying across the module and held in a hand while the first survey ran,
which is worth several dB on its own, and these modules commonly have a 0-ohm
link that leaves the printed antenna selected whatever is plugged into the
socket. Either way the decision is made on the measurement: **the board uses
its printed antenna**, the pigtail comes off, and
[docs/radio/](../radio/) keeps all three surveys so the next antenna has
something to be judged against.

#### What this stage found

**Linking the radio in stopped the kernel getting its memory.** The first build
with Wi-Fi compiled in did not boot:

```
[core0] !! could not reserve the kernel's memory pools
[kernel] no memory for a 2048 byte stack      (eighteen times)
Guru Meditation Error: Core 0 panic'ed (LoadProhibited)
```

`kheap_reserve` asked ESP-IDF for one contiguous 128 KB block of internal RAM
and, when the Wi-Fi stack's own memory had taken the heap below that, got
nothing - and a kernel with no pool has no task stacks, so nothing ran at all.
It had been all-or-nothing since stage 5.3c, which was fine while nothing else
competed for internal RAM.

Two changes, and both were needed:

- **The buffers go to PSRAM.** `CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP=y` puts
  Wi-Fi's and lwIP's buffers in the eight megabytes that were doing nothing,
  and the static pools are smaller than IDF's defaults (6 static RX buffers,
  16 dynamic each way) because this board scans and fetches - it is not a
  router.
- **The reservation settles.** It asks for `KHEAP_INTERNAL_SIZE`, and if that
  cannot be had it takes the largest block available less `KHEAP_IDF_RESERVE`
  (40 KB, because ESP-IDF still has to run the filesystem, the USB console and
  Wi-Fi itself), down to a floor of 48 KB. What it got is printed at boot and
  is what `kheap_stats` reports:

```
[core0] kernel pools: 128 KB internal (asked 128), 4096 KB PSRAM     <- normal firmware
[core0] kernel pools:  68 KB internal (asked 128), 4096 KB PSRAM     <- the app-test build
```

The test build carries about 60 KB of static test buffers of its own, so it is
the one that has to settle; the firmware people actually run still gets all of
it. The boot check was tightened to match: it used to demand exactly 128 KB,
and now demands that the arithmetic adds up, that what was given is between the
floor and the full size, and that what is in use leaves room to work.

#### Tests

Six new cases in `-D SMARTOS_TEST_APPS`. None of them depends on what happens to be
on the air - that is what the survey tool is for:

```
  one radio, 2.4 GHz only      ESP32-S3 rev 0.2: 2.4 GHz yes, 5 GHz no, BLE yes, 802.15.4 no OK
  channels to frequencies      ch1 2412, ch6 2437, ch13 2472, ch14 2484 MHz   OK
  the radio starts             up, 59784 bytes of internal RAM, 51 KB free after OK
  the channel plan             country TH , channels 1..13 (2412..2472 MHz), max TX 20.0 dBm OK
  a scan of the band           5 access point(s) in 2500 ms, 0 outside the plan, strongest -66 dBm OK
  and gives it back            109 KB free before, 100 KB after; 9840 bytes not returned OK
```

The last one is honest about what does not come back: the network interface and
the event loop are created once per boot and never undone, which is 9,840 bytes
of the 59,784 the radio took.

Default boot 46 OK, 0 FAIL (the radio is not started, and the kernel still gets
its full 128 KB); `-D SMARTOS_TEST_APPS` 127 OK, 0 FAIL; `tools/shell_test.py` all
OK. Firmware 529 KB -> 1,110 KB of the 4 MB partition: the Wi-Fi stack is 580 KB
of code whether it is started or not.

## Stage 6.4a - a keyboard for six buttons

![the keyboard](../screens/keyboard.png)

Everything typed into this board so far came from a computer, down the USB
cable, through the shell. The board itself had no way to spell a word: six
buttons, and nothing that turned them into letters.

[src/ui/keyboard.h](../../src/ui/keyboard.h) is the usual answer - a grid with a
cursor on it - built for the buttons that exist:

| | |
| --- | --- |
| UP DOWN LEFT RIGHT | move, wrapping at every edge; **held, they repeat**, so crossing the grid is one long press |
| OK | type the key under the cursor - a held OK does *not* repeat, or one letter would fill the line |
| BACK, tapped | delete the character before the caret |

**BACK is a tap on purpose.** Holding it closes the app, which is the system's
rule everywhere and not one a keyboard gets to break - so there is a `Del` key
on the grid as well, for anyone who would rather not risk the hold.

Four rows of ten characters, then five wide keys - Shift, Space, Del, Sym,
Done - each two grid columns wide, so up and down still line up with the
letters above them. Shift turns the letters into capitals and the digit row
into `!@#$%^&*()`, the way a real keyboard does; Sym is a second page of
brackets, quotes and arithmetic.

**The screen says what OK will do.** A grid of small keys does not tell you
which one the cursor is on if you are reading it from across a room, and that
is the one thing someone about to press OK wants to know - so the header line
spells it out: `OK types: h`.

#### Something to type into

[src/apps/app_notes.cpp](../../src/apps/app_notes.cpp) is the first thing on this
board that can be typed into with nothing plugged in. One line, kept in the
app's own folder at `/fs/apps/notes/note`, written whole by `fs_write` - which
replaces atomically, so a note is never half old and half new - and read back
when the app opens. That read-back is also the proof: the line on the screen
after reopening came off the flash, through `fs_read`, from core 1.

#### Tests

Five cases on every boot, driving the keyboard exactly as an app does - a
button mask and an event kind:

```
  it types what it points at   starts on 'a', typed "as"                      OK
  held arrows move, held OK does not column 1 -> 3 on two repeats; text still "as" OK
  the edges wrap               LEFT from column 0 -> 9, UP twice from row 1 -> 4 OK
  shift                        three downs land on "Shift"; then typed "A"    OK
  delete, and a line that is full BACK emptied it: yes; 64 typed of 72, full flag 1 OK
```

and two in `-D SMARTOS_TEST_APPS` that go the whole way - grid, line, Done, flash,
and back:

```
  typed on the board, kept on flash  opened "no note yet - type one"; typed "as",
                                     said "saved 2 characters (1 time)"; on flash: yes OK
  and it is there next time          reopened: "as" (2 characters read back from flash) OK
```

The note file is deleted before that test starts, so what is found afterwards
cannot be a leftover from an earlier run.

Default boot 51 OK, 0 FAIL; `-D SMARTOS_TEST_APPS` 134 OK, 0 FAIL;
`tools/shell_test.py` all OK.

#### What this stage found

**A burst of DOWNs from the shell is not four presses.** Typing on the board
by hand worked immediately; driving it from `key down down down` did not, and
the cursor kept landing somewhere other than where the arithmetic said. The
reason is stage 5.5: a DOWN press is **held back `APP_CHORD_MS`** to see
whether BACK follows it, and its release flushes it - so four DOWNs sent
microseconds apart are not four presses arriving, they are a chord being
disentangled. A finger cannot do that; a shell can. The scripted test paces its
taps and pumps between them, and the app's `OK types:` line means the cursor no
longer has to be guessed at from the outside.

**A sensor reading lost to a flash write is not a fault.** The scope test -
which has been asserting `dropped == 0` since stage 4.4 - failed once in this
stage's runs with `lost 0+3` and `flash busy 218 ms`. That is arithmetic, not a
bug: the app reads one sample every 10 ms and its queue holds 16, so a park
longer than 160 ms must cost it events. The claim now matches what the system
actually promises - every reading the sampler took reached the app, and every
one the app lost is covered by the time core 1 was parked - which is the same
rule the event bus's timer test has used since stage 4.2 for lateness.

