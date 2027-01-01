"""Sharp bilinear picture: the stretch of the game frame to the screen keeps game pixels crisp without uneven widths.

The picture routine (`0x282978`, see the README) draws the frame as one textured quad. The frame is texture unit 10, an
`A8R8G8B8|LN|UN` texture (coordinates in texels), sampled with a LINEAR magnification filter (the filter word `0x02052000`
the routine writes itself). It binds one of two fragment programs, by the byte argument `615(r1)` of its caller:

  * plain (`0x94fd70`, program pointer at object `+0x48`, RSX offset `0x1000`): one `TEX R0, f[TEX0], tex10`;
  * smoothing (`0x94fec0`, object `+0x30`, RSX offset `0x28000`, the "Smoothing" item of the in-game menu): the average of
    four taps around the coordinate, spaced by the texture unit 11.

Both blur an edge between two game pixels, because the scale from the frame to the screen is rarely a whole number.
This is DuckStation's "Bilinear (Sharp)": the texture coordinate is pulled to the middle of the texel everywhere
but in a band one output pixel wide around each texel edge, and the hardware bilinear filter blends only inside that
band. With u in texels, b = floor(u + 0.5) the nearest edge, d = u - b in [-0.5, 0.5) and s the output pixels per
texel (1 / |du/dx|, from the derivative of the interpolated coordinate), the shader samples at
`b + clamp(d * s, -0.5, 0.5)`, and the same for v with 1 / |dv/dy|. The shader of the PS1 emulator (`ps1_netemu_v2`) clamps
s to [1, 16]; here only the upper guard is kept (the lower one costs slots, see "Size").

Size: the init code (`0x282880`) copies each program into the RSX memory at a fixed offset (`0x1000` and `0x28000`), with the size its header
gives, and nothing in the image says what lies after them. So the new program has exactly the size of the stock smoothing one
(16 slots, 256 bytes of microcode, 0x240 bytes in all) and is written over it, at the same address: the copy at `0x28000`
covers the same bytes as before and the plain program is not touched at all. The picture routine is made to pick the smoothing
program always (two branches), so the picture is sharp whatever the Smoothing item says. The routine builds the shader control
word from the program header, so the register count (4 to 6) is a header edit. Nothing is added to the image.

ponytail: s is not clamped from below. A scale below 1 (a minified frame) only makes the band narrower than the texel, which blends like
plain bilinear; the picture quad is always magnified. Restore the clamp (MAX R4, 1, one more slot) if the output ever gets smaller than the frame.
"""
from __future__ import annotations

import struct

import fpasm as F

FP_VA = 0x94FEC0  # the stock smoothing CgBinaryProgram, rewritten in place
PLAIN_FLAG_BRANCHES = ((0x2830F4, 0x419E03DC), (0x2834CC, 0x409EFC2C))  # (va, stock word): the two picks of the plain program
PICK_SMOOTHING = ((0x2830F4, 0x60000000), (0x2834CC, 0x4BFFFC2C))  # nop (fall into the smoothing path), b 0x2830f8
TEXTURE_UNIT = 10  # the frame
HEAD_BYTES = 0x140  # header, parameters and strings; the microcode starts right after
CONF_OFF = 0x120  # the fragment program configuration: +0 slots (16 byte units), +0x10 (register count << 8 | flags)
REGISTERS = 7  # R0..R6 are used
S_MAX = 16.0  # output pixels per texel is kept at most this, so a zero derivative cannot make a NaN

STOCK_PROGRAM = bytes.fromhex(
    "00001b5c00000006000002400000000400000020000001200000010000000140"
    "0000041600000c9400001005ffffffff000000ea0000000000000000000000e0"
    "000010010000000000000001000000000000042a0000080a00001006ffffffff"
    "000000f70000000000000000000000ed00001001000000010000000100000000"
    "0000042a0000080b00001006ffffffff0000010a000000000000000000000100"
    "000010010000000200000001000000000000041800000ac500001005ffffffff"
    "0000011900000000000000000000011300001002000000030000000100000000"
    "544558434f4f52443000737400544558554e4954313000746578747572653000"
    "544558554e4954313100746578747572653100434f4c4f5200636f6c6f720000"
    "0000001000004000000000000001ffff00000400000000000000000000000000"
    "94040100a0011c9cc8000001c8003fe18a041716c8011c9dc8000001c8003fe1"
    "06000300da081c9dd0080003c80000011e7e7d00c8001c9dc8000001c8000001"
    "18060300a8081c9d10080001c80000011e021714c8001c9dc8000001c8000001"
    "06060400d0081c9f00020000da08000100003f00000000000000000000000000"
    "1e0017145c0c1c9dc8000001c80000011e020300c8041c9dc8000001c8000001"
    "1e001714c80c1c9dc8000001c80000011e000300c8041c9dc8000001c8000001"
    "06020400d0081c9d00020000da08000100003f00000000000000000000000000"
    "1e021714c8041c9dc8000001c80000011e010300c8001c9dc8046001c8000001"
)


def prefix() -> list[F.Inst]:
    """The instructions that compute the sharp sample point R3.xy and sample the frame texture into R0.

    The interpolant is read by one instruction only (`MOV R1.xy, f[TEX0]`), which is the one way the stock programs read
    it (none mixes it with a constant or a second register); everything after works on R1. The perspective flag of the
    interpolant source is 1 (the `fpasm` default), as in the PS1 shader that ran on a console: the flag 0 of the stock
    PS2 programs gave a black screen on a console (v2.17), the same shader with flag 1 shows the picture (test build
    2.23). The constants are loaded once into R6
    (`MOV R6.xy, c`: 0.5 and 16), so each later use is one slot instead of two: that is what keeps the guard on the
    scale inside 16 slots.

    Returns:
        The instructions, the last one (the TEX) without the end flag: `assemble` adds it.
    """
    k = (0.5, S_MAX, 0.0, 0.0)
    half, top = F.R(6, "xxxx"), F.R(6, "yyyy")
    return [
        F.Inst("MOV", 1, "xy", (F.TEX0("xy"),)),  # R1 = (u, v) in texels
        F.Inst("MOV", 6, "xy", (F.C("xy"),), k),  # R6 = (0.5, 16)
        F.Inst("ADD", 2, "xy", (F.R(1), half)),  # R2 = u + 0.5
        F.Inst("FLR", 2, "xy", (F.R(2),)),  # R2 = b, the nearest texel edge
        F.Inst("ADD", 3, "xy", (F.R(1), F.R(2, neg=True))),  # R3 = d = u - b
        F.Inst("DDX", 4, "xy", (F.R(1),)),  # R4.x = du/dx
        F.Inst("DDY", 5, "xy", (F.R(1),)),  # R5.y = dv/dy
        F.Inst("RCP", 4, "x", (F.R(4, "xxxx", abs=True),)),  # R4.x = s_x
        F.Inst("RCP", 4, "y", (F.R(5, "yyyy", abs=True),)),  # R4.y = s_y
        F.Inst("MIN", 4, "xy", (F.R(4), top)),  # s <= 16, so a zero derivative cannot make a NaN
        F.Inst("MUL", 3, "xy", (F.R(3), F.R(4))),  # R3 = d * s
        F.Inst("MAX", 3, "xy", (F.R(3), F.R(6, "xxxx", neg=True))),  # R3 >= -0.5
        F.Inst("MIN", 3, "xy", (F.R(3), half)),  # R3 = clamp(d * s, -0.5, 0.5)
        F.Inst("ADD", 3, "xy", (F.R(2), F.R(3))),  # R3 = b + clamp(...): the sample point
        F.Inst("TEX", 0, "xyzw", (F.R(3),), None, TEXTURE_UNIT),  # the stock instruction, on the new coordinate
    ]


def reference(u: float, s: float) -> float:
    """What the shader computes for one axis.

    Args:
        u: The interpolated coordinate, in texels.
        s: Output pixels per texel (the shader derives it from the derivative of the coordinate).

    Returns:
        The coordinate to sample at: the nearest texel edge plus the offset scaled by `s` (at most `S_MAX`) and clamped
        to half a texel.
    """
    s = min(s, S_MAX)
    b = float(int((u + 0.5) // 1))
    return b + min(max((u - b) * s, -0.5), 0.5)


def ucode() -> bytes:
    """The microcode of the new program: the prefix, the last instruction (the TEX) with the end flag."""
    words = F.assemble(prefix())
    return struct.pack(f">{len(words)}I", *words)


def program() -> bytes:
    """The whole CgBinaryProgram: the stock smoothing head (sizes unchanged) with the register count updated, then the new microcode.

    Returns:
        The program, as long as the stock one.

    Raises:
        ValueError: The microcode is not exactly as long as the stock one.
    """
    code = ucode()
    if len(code) != len(STOCK_PROGRAM) - HEAD_BYTES:
        raise ValueError("the sharp microcode must be as long as the stock smoothing one")
    out = bytearray(STOCK_PROGRAM[:HEAD_BYTES])
    regs_at = CONF_OFF + 0x10
    old, = struct.unpack_from(">I", out, regs_at)
    struct.pack_into(">I", out, regs_at, (old & ~0xFF00) | REGISTERS << 8)
    return bytes(out) + code


def build() -> list[tuple[int, int, int, str]]:
    """The patches of the sharp picture, in the form every module returns: (va, old, new, what) words.

    Returns:
        The words of the new program that differ from the stock smoothing one, then the two branches of the picture
        routine that now always pick it.
    """
    blob = program()
    patches = []
    for i in range(0, len(blob), 4):
        old, = struct.unpack_from(">I", STOCK_PROGRAM, i)
        new, = struct.unpack_from(">I", blob, i)
        if old != new:
            patches.append((FP_VA + i, old, new, "sharp picture program"))
    for (va, old), (_, new) in zip(PLAIN_FLAG_BRANCHES, PICK_SMOOTHING, strict=True):
        patches.append((va, old, new, "picture routine: always bind the sharp program"))
    return patches
