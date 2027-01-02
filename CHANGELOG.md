# Changelog

Every release lists what changed here, newest first. The section of a version is its release notes: `installer/tools/release_notes.sh` prints it and `installer/tools/dist.sh` refuses to package a version that has none. The version lives in `VERSION`; the package and the app show it, the tag is `v<version>`.

## v2.19
- The package is listed in the Video column of the XMB, not in the Game column with the PS3 and PSN games. `CATEGORY` of `installer/pkg/sfo.xml` goes from `HG` to `AV` (`tests/test_package_category.py`).
- Why `AV`: the XMB shows everything of `/dev_hdd0/game` in the Game column except a list of categories, and `HG` is the category of a PS3 game, so the installer mixed with them. Tested with another package on the same console: `SF` hides the icon, `HM` moves it to the PlayStation Network column, an unknown code shows as Unknown and does not start, `AV` shows it in the Video column.
- Only the package metadata changes. The emulator image is the one of v2.18, bit for bit (sha256 `ce420d3c...`), so the installer needs no new hash.
- Needs a check on a console: the icon in the Video column, and that the app opens from there.

## v2.18
- Fixes the black screen of v2.17: the sharp picture program now reads the texture coordinate with the perspective flag 1 (the default of `fpasm`, the flag of the PS1 shader that ran on a console), instead of the flag 0 of the stock PS2 programs. It is the only change to the program: same 16 slots, same 7 registers, same instructions, same two branches. `sharp.py`, `tests/test_sharp.py`.
- How it was found: bisection on the console (2026-12-31). v2.16, 2.19 (v2.16 + the two branches) and 2.20 (v2.16 + the plain program written over the smoothing one) show the picture, so Full Screen at start, the branches and the program swap are not the cause. Then 2.23 (v2.16 + the whole shader with flag 1) shows the picture, so the flag was the cause. 2.24 to 2.26 were not needed and were never tested.
- Everything else is the image of v2.17 (Full Screen at start, the shortcut, the crop, the card per game). The payload is bit for bit the one of test build 2.23 (sha256 `ce420d3c...`). The installer now knows the v2.17 release and four test builds as older ones.
- Tests: the flag of the interpolant is now asserted to be 1 (it failed before the change); the whole suite passes.

## v2.17
- The game frame is stretched with a sharp bilinear program instead of plain or smoothing filtering (`ps2_netemu_patch.py --sharp`, `sharp.py`). It is DuckStation's "Bilinear (Sharp)", the shader the PS1 emulator got in v2.30: the sample point stays in the middle of the texel except in a band one output pixel wide around each texel edge, so game pixels stay crisp and have an even width at any scale.
- How: the picture routine (`0x282978`) samples the frame as texture unit 10, in texels, with a LINEAR magnification filter it writes itself, and binds the plain program (`0x94fd70`) or the Smoothing one (`0x94fec0`). The new program is written over the smoothing one, at the same address and with the same size (256 bytes of microcode), and the two branches that pick the plain program now take the smoothing path (`0x2830f4` becomes a `nop`, `0x2834cc` becomes `b 0x2830f8`), so the picture is sharp whichever way the in-game Smoothing item is set. The register count the routine declares goes from 2 or 4 to 6 (it reads it from the program header).
- Same size on purpose: the init code copies each program into the RSX memory at a fixed offset with the size of its header, and nothing says what lies after. The new program has the size of the old one, so the same bytes of the local memory are written as in v2.16; the plain program is not touched. To fit, the two clamps of the scale of the PS1 shader are left out.
- Everything else is the image of v2.16 (Full Screen at start, the shortcut, the crop, the card per game). The installer now knows the v2.16 build as an older one.
- Tests: the assembler against the stock compiler's words, the shader in a fragment simulator against the formula, the real init and picture routines in a PowerPC simulator on the image the release ships (both byte arguments of the picture routine, the same RSX memory written, the picture state unchanged, only the program offset and the register count differ), and the section HMACs and ELF SHA-1 of the built file.
- **Console result (2026-12-28): black screen.** The owner installed v2.17 and the picture was black. The cause is not known yet: the v2.16 base (Full Screen at start) was never seen on a console either. The release is marked a pre-release and `latest` is back on v2.16. Test builds to tell the causes apart (never released): 2.18 (v2.15 image + the whole sharp patch), 2.19 (v2.16 + only the two branches), 2.20 (v2.16 + the plain program in the smoothing place). Restore the original with the Triangle button of the app. Test builds 2.21 (v2.15 image + the sharp program with the scale guard) and 2.22 (v2.15 image + the sharp program only, plain path untouched) are candidates. Console results (2026-12-31): v2.16, 2.19 and 2.20 all show the picture, so the start-in-Full-Screen words, the two branches and writing a program over the smoothing one are not the cause; the cause is inside the new microcode or its register count (4 to 7). 2.18 and 2.21 share the shader that went black, so they are no longer tested. Second round on the v2.16 base (never released): 2.23 (whole shader, perspective flag 1 as in the PS1 shader), 2.24 (no DDX/DDY, fixed scale), 2.25 (7 registers and 16 instructions, no maths), 2.26 (only the instruction forms the PS1 shader already ran with on a console: inline constants, perspective flag 1, 6 registers, no scale clamps). Decision rule for `main` (updated): if all of 2.23 to 2.26 are black, the sharp commits are reverted and no further round is opened; the first one that shows the picture becomes the next release and `latest`. The earlier rule: if v2.16 passes and both 2.18 and 2.21 are black, the sharp commits are reverted (the shader or the program swap is the cause); if v2.16 is black, the start-in-Full-Screen words are reverted instead and the sharp patch is tested again on the v2.15 base; any build that shows the picture becomes the next release and `latest`.

## v2.16
- The emulator starts in Full Screen, even when the Screen Mode of the system is Normal. Two words of the video start-up (`0x262a58`) change (`ps2_netemu_patch.py --start-fullscreen`): `mr r29,r3` at `0x262acc` becomes `li r29,2`, so the start-up stores the Full Screen flag, and `clrldi r4,r3,0x38` at `0x262b78` becomes `li r4,2`, so the live Screen Mode word (`0x3172f70`, the one SELECT + L1 + R1 flips) starts as 2. Everything else is the image of v2.15.
- Why the two words: the live word is filled from the Initial Up Convert byte (`+0x29` of the settings object), which nothing ever stores, so it started as 0 and the video thread recalculated the flag from it, undoing a forced Up Convert byte (the idea of the v2.11 test build).
- SELECT + L1 + R1 still switches between Normal and Full Screen from there; the first press goes to Normal.
- Needs a check on a console: start a game with the Screen Mode on Normal and see whether the picture fills the screen from the first frame.

## v2.15
- Fixes the side bars. A console test showed that opening and closing the emulator menu clears the frozen side bars after Full Screen and back to Normal. Reading the code found the request the host uses for this: the frame loop (`0x4a0a8`) checks the byte at `+0xba` of the frame object (`0x306f2a8`) and, when it is set, marks the four picture buffers for a clear (`0x4a1d4`). The host fills that byte with message `0x2d` (`0x131cc0`, `0x133694`). Each press of SELECT + L1 + R1 now sets it after it stores the new mode (`cave_hotkey.py`, 3 instructions).
- The v2.14 write to the settings Up Convert byte is gone: the console showed it did nothing.
- Confirmed on a console: the side bars are black after Full Screen and back to Normal. The glitch of v2.12 to v2.14 is fixed.
- Works with the DualShock 3 only.

## v2.14
- Test build for the side bars: after Full Screen and back to Normal, v2.12 and v2.13 left a frozen copy of the Full Screen picture in the side bars. The controller report builder (`0x11ba80`) tells the host the pair (settings Up Convert byte, live Screen Mode) whenever they differ, and after going back to Normal the pair matched again, so the host was never told. Each press of SELECT + L1 + R1 now first copies the mode being left into the settings byte (`0xb46128`), so the host hears "from X to Y" in both directions (`cave_hotkey.py`, 2 more instructions).
- Console result: it did not fix the bars. Opening and closing the emulator menu with the bars frozen does clear them, so the trigger is something the menu does when it opens or closes.
- Pre-release. `latest` stays on v2.13.

## v2.13
- The app showed "v2.10" in its title and in "Patched (v...)" on the v2.11 and v2.12 packages. The installer objects are built with the version and the payload hash as compiler flags, and the Makefile did not rebuild them when `VERSION` or the payload changed, so old objects were reused. Every object now depends on both files.
- The emulator image is the one of v2.12 (SELECT + L1 + R1 switches Normal and Full Screen). Confirmed on a console: the shortcut works.
- Still open: after going back to Normal from Full Screen, the side bars show a frozen copy of the Full Screen picture instead of black. Fixed in v2.15.

## v2.12
- Test build of the shortcut: hold SELECT + L1 + R1 in a game to switch the Screen Mode between Normal and Full Screen. The emulator image hooks the DualShock 3 report parser (`0xe8720`) and flips the live Screen Mode word (`0x3172f70`) once per press (`ps2_netemu_patch.py --hotkey`). Everything else is the image of v2.10, so the Screen Mode starts as the system sets it.
- Not known: the video thread recalculates the Full Screen flag when the system raises an event, and nothing in this build raises it. The picture may change only at the next video mode change of the game, or not at all. Nothing was checked on a console. Please report what you see right after pressing the combination, and after the game changes its video mode.
- The shortcut works with the DualShock 3 report path only. Restore the original with the Triangle button of the app if anything misbehaves.
- The app lists the v2.11 image among the earlier builds, so this package installs over v2.11 and v2.10.

## v2.11
- Test build, not a finished feature. The emulator image stores Full Screen (2) as the "Up Convert" setting, the one behind the Screen Mode of the menu, whatever value the system sent when a game starts (`ps2_netemu_patch.py --up-convert=2`, one word at `0x11ad18`). Everything else is the image of v2.10.
- What to check on the console: start a game and see whether the picture fills the screen from the first frame. If it does, the Screen Mode is applied when the video starts. If it does not, the screen scaling is entirely on the system side. Either answer decides how the SELECT + R1 + L1 shortcut can be built.
- The shortcut itself is not in this build, and nothing here was checked on a console. The Screen Mode item of the menu is left as it was.
- The app lists the v2.10 image among the earlier builds, so this package installs over v2.10 and the original can be restored with Triangle.

## v2.10
- Radiata Stories through webMAN, speed: the CONFIG the app writes now also carries one of the three busy-wait loop edits of webMAN's CUSTOM entry, the one at 0x14205C, which sits far from the unpack function (0x124D94). The other two (0x125004 and 0x1250A4) stay out because they are the ones that made the experience wrong. The unpack hook is unchanged. A CONFIG written by v2.09 is upgraded and kept as `<iso>.CONFIG.bak`.
- Played on a console: the experience is right and characters level up. Also tried and rejected: turning the instruction cache emulation off (`0x21 0`) gave speed but broke the experience again.
- The emulator image is the one of v2.08.

## v2.09
- Radiata Stories (US, SLUS_212.62) through webMAN: the characters gained random experience and never leveled up. Cause found by comparing the two ways of running the game. A PS2 Classics package carries the official CONFIG of the game; an ISO mounted by webMAN gets the entry CUSTOM of webMAN's database copied beside it as `<iso>.CONFIG` on the first mount. That entry hooks the game's unpack function (0x124D94, a VU0 routine whose result is 1 off in the emulator) like the official one, but it also replaces three busy-wait loops (0x125004, 0x1250A4, 0x14205C) with a branch that is never taken, to gain speed. Two of them sit right next to the unpack function, so its VU0 results are used before they are ready and the experience tables come out wrong.
- The app now writes a CONFIG without those edits (revision, xgkick delay 8, the two EE hooks of the game, smoothing off, title id) beside every ISO whose boot serial, read from the SYSTEM.CNF inside the image, is Radiata Stories (US). A CONFIG with the loop edits is replaced and kept as `<iso>.CONFIG.bak`; a CONFIG the owner edited is left alone. Press the confirm button in the app after copying the ISO.
- Not measured on a console: the speed gain of the removed edits is lost (the game can stutter in crowded places, as it does with the PS2 Classics package), and the fix rests on reading the game code and the CONFIG command list, not on a played battle.
- The emulator image is the one of v2.08.

## v2.08
- No blur: the emulator's generic texture binder (`0x263a04`) wrote a LINEAR min and mag sampler filter (`0x02022000`) for every texture it binds; it now writes NEAREST (`0x01012000`, the word the state reset of the draw code already uses). One instruction changes (`lis r0,514` to `lis r0,257`).
- No dither: the RSX dither switch (method `0x0300`) was never written by the emulator, so the hardware default (on) stayed. The state reset now also writes it as 0 (a small cave that only appends the command when the command buffer has room, otherwise the stock code runs unchanged).
- Not measured on a console: the emulator restarts into itself when a game starts, so these two changes come from reading the code and from host tests that run the patched instructions. If a game looks wrong, restore the original with Triangle in the app; `--keep-filter` and `--keep-dither` rebuild the image without either change.
- The installer is the one of v2.07.

## v2.07
- The menu value "Normal" of Other settings > Screen mode is back to its stock name (v2.05 and v2.06 showed "4:3"). The item has three values, Off, Normal and Full Screen; only the picture crop of the Normal mode is ours.
- Same installer as v2.06. The emulator image has no label edits any more (the rename is behind `--labels`).
- Still open: the 16:9 stretch of Full Screen, see the README.

## v2.06
- The package, the app and the file names carry the real release version instead of "2.00": the app title and "Patched (v...)" line, the version in the XMB, the package icon (drawn at build time from `VERSION`) and the files `ps2_netemu_v<version>.pkg` and `.self`.
- Install and Restore show a progress bar with the stage (checking the package, reading, writing, verifying) and a percentage, and keep redrawing while the flash is written. Creating the memory cards (8 MB each, one per new ISO) has its own bar too. Before, the screen froze for the whole operation and looked like a crash.
- The app is in English only (the Portuguese texts are gone).
- The bottom bar shows controller button icons (cross, triangle, circle, matching the confirm button of the console) instead of the letters "X", "Triangle" and "O".
- The installer works with whatever emulator file is on the console: the stock one, the one patched by this release, any earlier build of this project (even when the backup of the original is missing, in which case it says there is nothing to restore), or any unknown file as long as the original is safe in `/dev_hdd0/ps2_netemu_stock.self`. An unknown file without a valid backup is still refused. It works whether `/dev_blind` was already mounted by webMAN or not, and leaves a mount it did not make alone.
- The changelog is now the source of each release's notes.
- Not in this release: the 16:9 "Full Screen" stretch. The menu item "Screen mode" has a single value in this emulator (the stock "Normal", shown as "4:3"); the code that builds the menu and the point where the emulator declares the aspect to the system were not found by static analysis, and a blind patch could stop PS2 games from starting. The findings are in the README.

## v2.05
- Installer fix: when webMAN already mounted `/dev_blind` the app no longer fails with "could not open the system files"; it uses that mount and leaves it as it found it.
- Menu: Other settings > Screen mode shows "4:3" instead of "Normal" in every language.
- Package icon says PS2 (it said PS1).
- Cards: one per game named after the ISO title, no limit on the number of games (the 32 slot limit was only in v2.03). `tools/make_cards.py` creates the missing cards from the Mac over FTP.

## v2.04
- One memory card per game, named after the ISO title (`PS2_<title>.VM2`); all discs of a game share one card.
- Memory card 1 is always present: when the launcher leaves the card path empty the shared `PS2.VM2` is used.
- 4:3 image fix kept: the blank bands at the top and the bottom of the picture are cropped and the rest stretched over the frame.

## v2.03
- One memory card per game through a table of 32 fixed slots (`PS2_C00.VM2` and up) kept by the installer. Confirmed on the console with Grandia III disc 2.

## v2.02
- Only the 4:3 image fix (crop of 16 of 448 rows at each end of the texture). Confirmed on the console: the screen is 100% filled.

## v2.01
- First build: the black band at the top of the picture is cropped and the rest stretched over the same 4:3 frame.
