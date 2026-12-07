# docs/

The front page is a preview. Everything that goes into detail is here.

| document | what is in it |
| --- | --- |
| [architecture.md](architecture.md) ([ไทย](architecture.th.md)) | how the two cores are split, what is in each folder, and which three directories a port replaces |
| [hardware.md](hardware.md) ([ไทย](hardware.th.md)) | the board, the panel, the pins, and the two wires a button takes |
| [writing-apps.md](writing-apps.md) ([ไทย](writing-apps.th.md)) | the three kinds of program this takes, and what each one gets |
| [record/](record/README.md) ([ไทย](record/README.th.md)) | the stage-by-stage record: what was built, what it measured, and what was got wrong first |

And what is kept here as evidence, rather than written:

| folder | what it holds |
| --- | --- |
| `screens/` | screenshots of the running board, taken with `tools/screenshot.py` over the serial shell - not mock-ups |
| `radio/` | Wi-Fi surveys from `tools/wifi_survey.py`: five scans each, medians per BSSID. Two pairs taken with and without an external antenna (stage 6.3), and one confirming the board is back on its printed antenna |
| `art/` | the wallpaper's source picture. `tools/mkimage.py` turns it into `src/gfx/wallpaper_data.cpp` |
| `prototype_arduino/` | where this project started: the same board brought up on the Arduino core, before stage 2.0 moved it to bare ESP-IDF so the second core could be claimed. Kept because the record refers back to it; nothing in the build touches it |

The measurements these support are written up in
[the record](record/README.md), stage by stage.

**A note on privacy:** the survey files in `radio/` are real measurements, but
the identifiers are not: access points are numbered in the order they were
first seen, and the same number is used in every file. The comparison still
works without publishing the neighbours' routers.

---

## ภาษาไทย

| เอกสาร | มีอะไรอยู่ในนั้น |
| --- | --- |
| [architecture.th.md](architecture.th.md) | โครงสร้าง: การแบ่งสองคอร์ มีอะไรอยู่ในโฟลเดอร์ไหน และการพอร์ตต้องเปลี่ยนอะไร |
| [hardware.th.md](hardware.th.md) | ฮาร์ดแวร์: บอร์ด จอ ขาที่ใช้ และการต่อปุ่ม |
| [writing-apps.th.md](writing-apps.th.md) | เขียนโค้ดบน SmartOS: งานคนละแบบสามงาน และแต่ละแบบได้อะไร |
| [record/README.th.md](record/README.th.md) | บันทึกการสร้างฉบับย่อภาษาไทย (ฉบับเต็มรายสเตจเป็นภาษาอังกฤษ) |

| โฟลเดอร์ | เก็บอะไร |
| --- | --- |
| `screens/` | ภาพหน้าจอของบอร์ดที่กำลังทำงานจริง ถ่ายด้วย `tools/screenshot.py` ผ่านเชลล์อนุกรม ไม่ใช่ภาพจำลอง |
| `radio/` | ผลสำรวจ Wi-Fi จาก `tools/wifi_survey.py` สแกนชุดละ 5 รอบ เก็บค่ากลางรายอุปกรณ์ มีสองคู่ที่วัดตอนต่อและไม่ต่อเสาอากาศภายนอก (stage 6.3) และอีกหนึ่งชุดยืนยันว่ากลับมาใช้เสาบนแผ่นวงจรแล้ว |
| `art/` | รูปต้นฉบับของภาพพื้นหลัง `tools/mkimage.py` แปลงมันเป็น `src/gfx/wallpaper_data.cpp` |
| `prototype_arduino/` | จุดเริ่มต้นของโปรเจกต์: บอร์ดตัวเดียวกันตอนที่ยังใช้ Arduino ก่อน stage 2.0 จะย้ายมาเป็น ESP-IDF เปล่าเพื่อให้ยึดคอร์ที่สองได้ เก็บไว้เพราะบันทึกอ้างถึง ไม่มีส่วนไหนของการ build แตะมัน |

**หมายเหตุเรื่องความเป็นส่วนตัว:** ไฟล์ผลสำรวจใน `radio/` เป็นค่าที่วัดได้จริง
แต่ตัวระบุตัวตนถูกแทนที่แล้ว — access point ถูกไล่หมายเลขตามลำดับที่พบครั้งแรก
และใช้หมายเลขเดียวกันทุกไฟล์ การเปรียบเทียบจึงยังทำงานได้ โดยไม่ต้องเผยแพร่
เราเตอร์ของเพื่อนบ้านไปด้วย
