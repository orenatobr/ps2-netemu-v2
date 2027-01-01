"""The sharp bilinear picture: the shader (run in a small simulator, against the formula and against a bilinear sampler),
the new program as a file, where it is written, and the real init and picture routines of the emulator running it.

The simulator only knows the instructions the shader uses and raises on any other, like the PowerPC one. What it cannot
tell is how the real RSX treats the same bits (that needs the console); the encoding is checked against the stock
compiler's words in test_fpasm.py.
"""
import hashlib
import hmac
import math
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fpasm as F
import ppcsim as PPC
from ppcasm import assemble
import ps2_netemu_patch as P
import selfio
import sharp as S

ROOT = Path(__file__).resolve().parent.parent
needs_stock = pytest.mark.skipif("PS2_NETEMU_SELF" not in os.environ, reason="stock SELF not provided")


@pytest.fixture(scope="module")
def stock() -> bytes:
    return selfio.unpack(Path(os.environ["PS2_NETEMU_SELF"]).read_bytes())


@pytest.fixture(scope="module")
def patched(stock: bytes) -> bytes:
    return P.apply_edits(stock, P.sharp_edits())


# ---- a small simulator of the RSX fragment instructions the shader uses ------------------------------------------

class Shader:
    """Runs microcode for one pixel. `uv` is the interpolated coordinate and `step` = ((du/dx, dv/dx), (du/dy, dv/dy)) the
    change of it to the next pixel; a derivative instruction is evaluated the way the hardware does, as the difference of
    the same register between this pixel and its neighbour."""

    def __init__(self, uv, step):
        self.uv, self.step = uv, step
        self.r = {i: [0.0] * 4 for i in range(64)}
        self.sampled: tuple[float, float] | None = None
        self.unit: int | None = None

    def read(self, p, consts):
        if p["type"] == F.TEMP:
            v = list(self.r[p["reg"]])
        elif p["type"] == F.INPUT:
            v = [*self.uv, 0.0, 1.0]
        elif p["type"] == F.CONST:
            v = list(consts)
        else:
            raise NotImplementedError(f"source type {p['type']}")
        v = [v[(p["swz"] >> (2 * i)) & 3] for i in range(4)]
        v = [abs(x) for x in v] if p["abs"] else v
        return [-x for x in v] if p["neg"] else v

    def run(self, words, upto=None):
        cut = F.split(words)
        for n, (ins, cwords) in enumerate(cut[:upto]):
            f = F.fields(ins)
            op = F.OPS[F.opcode_of(f)]
            consts = F.const_values(cwords) if cwords else None
            if f[0]["fp16"] or f[0]["sat"] or f[0]["set_cond"] or f[0]["prec"] or any(p["fp16"] for p in f[1:]):
                raise NotImplementedError(f"{op}: half precision, saturate or condition codes")
            dst = f[0]["dest"]
            lanes = [i for i in range(4) if f[0]["mask"] >> i & 1]
            a = self.read(f[1], consts)
            if op in ("DDX", "DDY"):
                axis = 0 if op == "DDX" else 1
                near = Shader((self.uv[0] + self.step[axis][0], self.uv[1] + self.step[axis][1]), self.step)
                near.run(words, upto=n)  # the neighbouring pixel, up to this instruction
                a = [x - y for x, y in zip(near.read(f[1], consts), a)]
            if op == "TEX":
                self.sampled, self.unit = (a[0], a[1]), f[0]["tex"]
                out = [0.0] * 4
            else:
                b = self.read(f[2], consts)
                out = {
                    "MOV": lambda: a,
                    "ADD": lambda: [x + y for x, y in zip(a, b)],
                    "MUL": lambda: [x * y for x, y in zip(a, b)],
                    "MAX": lambda: [max(x, y) for x, y in zip(a, b)],
                    "MIN": lambda: [min(x, y) for x, y in zip(a, b)],
                    "FLR": lambda: [math.floor(x) for x in a],
                    "DDX": lambda: a,
                    "DDY": lambda: a,
                    "RCP": lambda: [(math.inf if a[0] == 0 else 1 / a[0])] * 4,
                }.get(op, lambda: (_ for _ in ()).throw(NotImplementedError(op)))()
            for i in lanes:
                self.r[dst][i] = out[i]


def sample_point(u, v, du_dx, dv_dy):
    """Run the prefix for a pixel whose interpolated coordinate is (u, v) and whose gradient is axis aligned."""
    sh = Shader((u, v), ((du_dx, 0.0), (0.0, dv_dy)))
    sh.run([w for ins in S.prefix() for w in F.encode(ins)])
    assert sh.sampled is not None and sh.unit == S.TEXTURE_UNIT
    return sh.sampled


# ---- the shader against the formula --------------------------------------------------------------------------

SCALES = (1.0, 1.5, 1.875, 2.0, 2.5, 3.0, 3.1, 3.75, 4.0, 5.0, 8.0, 20.0)


@pytest.mark.parametrize("s", SCALES)
def test_the_shader_computes_the_formula_on_both_axes(s):
    rng = __import__("random").Random(7)
    for _ in range(300):
        u, v = rng.uniform(0, 640), rng.uniform(0, 448)
        got = sample_point(u, v, 1 / s, 1 / s)
        assert got[0] == pytest.approx(S.reference(u, s), abs=1e-9)
        assert got[1] == pytest.approx(S.reference(v, s), abs=1e-9)


def test_the_axes_are_independent():
    got = sample_point(10.3, 20.3, 1 / 3, 1 / 2)
    assert got == pytest.approx((S.reference(10.3, 3), S.reference(20.3, 2)))


def test_the_derivative_may_be_negative_for_a_flipped_picture():
    assert sample_point(10.3, 20.3, -1 / 3, -1 / 4) == pytest.approx((S.reference(10.3, 3), S.reference(20.3, 4)))


@pytest.mark.parametrize("grad", [0.0, 1e-12, -0.0])
def test_a_zero_derivative_cannot_make_a_nan_because_the_scale_is_kept_at_16(grad):
    """RCP of 0 is infinity and 0 * infinity is NaN; the guard turns the scale into 16 first (the sample is then on the edge texel)."""
    for u in (12.0, 12.3, 0.0, 639.5):
        got = sample_point(u, 5.5, grad, grad)
        assert not any(math.isnan(x) for x in got)
        assert got[0] == pytest.approx(S.reference(u, S.S_MAX))


def test_a_scale_below_one_only_narrows_the_band_and_stays_inside_the_texels():
    """The PS1 shader clamps s to [1, 16]; here a minified frame (s < 1) samples closer to the edge, within half a texel of it."""
    for s in (0.25, 0.5, 0.9):
        for u in (0.0, 0.3, 3.25, 100.75):
            b = math.floor(u + 0.5)
            assert abs(sample_point(u, 0.5, 1 / s, 1 / s)[0] - b) <= 0.5 * s + 1e-9


def test_the_sample_point_stays_within_half_a_texel_of_the_nearest_edge():
    for s in SCALES:
        for u in (0.0, 0.49, 0.5, 0.51, 3.25, 100.75, 639.999):
            b = math.floor(u + 0.5)
            assert abs(sample_point(u, 0, 1 / s, 1 / s)[0] - b) <= 0.5 + 1e-9


# ---- the picture it makes: crisp, even, and no wider transition than one output pixel -------------------------

def bilinear(texels: list[float], x: float) -> float:
    """Hardware bilinear sampling of a row of texels at the unnormalised coordinate x (centres at i + 0.5)."""
    t = x - 0.5
    i = math.floor(t)
    f = t - i

    def at(k: int) -> float:
        return texels[min(max(k, 0), len(texels) - 1)]

    return at(i) * (1 - f) + at(i + 1) * f


def row(texels, s, width, sharp):
    """The output row: `width` pixels, `s` pixels per texel, sampled with the sharp shader or the plain filter."""
    out = []
    for px in range(width):
        u = (px + 0.5) / s
        out.append(bilinear(texels, sample_point(u, 0, 1 / s, 1 / s)[0] if sharp else u))
    return out


STRIPES = [float(i % 2) for i in range(64)]  # a white/black texel row: the hardest case for blur


@pytest.mark.parametrize("s", (1.5, 1.875, 2.0, 2.5, 3.0, 3.75, 5.0))
def test_stripes_stay_crisp_at_every_scale(s):
    out = row(STRIPES, s, int(60 * s), True)
    blended = [x for x in out if 0.02 < x < 0.98]
    edges = 59  # texel edges inside the row
    assert len(blended) <= edges  # one blended output pixel per edge at most (the band is one pixel wide)
    plain = [x for x in row(STRIPES, s, int(60 * s), False) if 0.02 < x < 0.98]
    assert len(plain) > 2 * len(blended) or s <= 2.0  # plain bilinear smears far more (at 2x the two roughly meet)


@pytest.mark.parametrize("s", (1.5, 1.875, 2.5, 3.1, 3.75))
def test_pixels_show_a_texel_for_its_fair_share_not_double_or_none(s):
    """Nearest at a scale that is not a whole number shows some texels one pixel wider; here the widths differ by
    the same one pixel at most, and no texel disappears."""
    out = row(STRIPES, s, int(60 * s), True)
    runs, last, n = [], None, 0
    for x in out:
        v = round(x)
        if v == last:
            n += 1
        else:
            if last is not None:
                runs.append(n)
            last, n = v, 1
    assert max(runs) - min(runs) <= 2  # the blended pixel of an edge goes to either side
    assert len(runs) >= 59  # every texel shows


def test_at_an_integer_scale_every_texel_is_the_same_width():
    out = row(STRIPES, 3.0, 180, True)
    assert [round(x) for x in out] == [i // 3 % 2 for i in range(180)]


# ---- the new program ---------------------------------------------------------------------------------------------

def test_the_prefix_listing():
    words = [w for ins in S.prefix() for w in F.encode(ins)]
    lines = [F.describe(ins, c) for ins, c in F.split(words)]
    assert lines == [
        "MOV R1.xy f[TEX0].xyyy, R0, R0",
        "MOV R6.xy #c.xyyy, R0, R0 [0.5, 16.0, 0.0, 0.0]",
        "ADD R2.xy R1, R6.xxxx, R0",
        "FLR R2.xy R2, R0, R0",
        "ADD R3.xy R1, -R2, R0",
        "DDX R4.xy R1, R0, R0",
        "DDY R5.xy R1, R0, R0",
        "RCP R4.x |R4.xxxx|, R0, R0",
        "RCP R4.y |R5.yyyy|, R0, R0",
        "MIN R4.xy R4, R6.yyyy, R0",
        "MUL R3.xy R3, R4, R0",
        "MAX R3.xy R3, -R6.xxxx, R0",
        "MIN R3.xy R3, R6.xxxx, R0",
        "ADD R3.xy R2, R3, R0",
        "TEX R0.xyzw R3, R0, R0",
    ]


def test_the_program_samples_the_frame_texture_unit_and_nothing_else():
    texs = [F.fields(i)[0]["tex"] for i, _ in F.split([w for ins in S.prefix() for w in F.encode(ins)])
            if F.OPS[F.opcode_of(F.fields(i))] == "TEX"]
    assert texs == [10]


def test_only_one_instruction_reads_the_interpolant_and_it_reads_nothing_else():
    """No stock instruction mixes the interpolant with a constant or another register; neither does the prefix."""
    for ins in S.prefix():
        types = [s.kind for s in ins.srcs]
        if F.INPUT in types:
            assert ins.op == "MOV" and len(types) == 1 and ins.consts is None


def test_the_interpolant_has_the_perspective_flag_of_the_ps1_shader_that_ran_on_a_console():
    """Console result: the flag 0 of the stock PS2 programs gave a black screen (v2.17), the flag 1 shows the picture."""
    words = [w for ins in S.prefix() for w in F.encode(ins)]
    first = F.split(words)[0][0]
    assert F.fields(first)[3]["persp"] == 1


def test_no_instruction_but_the_last_has_the_end_flag_in_the_prefix():
    words = [w for ins in S.prefix() for w in F.encode(ins)]
    assert all(F.fields(ins)[0]["end"] == 0 for ins, _ in F.split(words))


def test_the_registers_used_are_the_registers_declared():
    words = [w for ins in S.prefix() for w in F.encode(ins)]
    used = 0
    for ins, _ in F.split(words):
        f = F.fields(ins)
        used = max(used, f[0]["dest"], *(p["reg"] for p in f[1:] if p["type"] == F.TEMP))
    assert used + 1 <= S.REGISTERS


def test_the_program_is_exactly_as_long_as_the_stock_smoothing_one():
    """The init code copies the program into the RSX memory with the size its header gives, so the copy must not grow."""
    blob = S.program()
    assert len(blob) == len(S.STOCK_PROGRAM) == 0x240
    size, code = struct.unpack(">II", blob[0x18:0x20])
    assert (size, code) == (256, S.HEAD_BYTES) == struct.unpack(">II", S.STOCK_PROGRAM[0x18:0x20])
    assert struct.unpack(">I", blob[8:12])[0] == len(blob)  # total size
    assert len(S.ucode()) == 256 and struct.unpack(">I", blob[S.CONF_OFF:S.CONF_OFF + 4])[0] == 16  # 16 slots, as the stock one


def test_a_new_program_has_consistent_code():
    blob = S.program()
    words = struct.unpack(">64I", blob[S.HEAD_BYTES:])
    cut = F.split(words)
    assert sum(8 if c is not None else 4 for _, c in cut) == len(words)  # the program parses to the very end
    assert F.fields(cut[-1][0])[0]["end"] == 1
    assert sum(F.fields(i)[0]["end"] for i, _ in cut) == 1  # and has one end flag
    assert F.OPS[F.opcode_of(F.fields(cut[-1][0]))] == "TEX"  # the stock instruction, on the new coordinate
    assert len(S.prefix()) + sum(1 for i in S.prefix() if i.consts is not None) == 16  # slots


def test_everything_before_the_microcode_is_the_stock_head_but_the_register_count():
    new = S.program()[:S.HEAD_BYTES]
    changed = {i // 4 * 4 for i in range(S.HEAD_BYTES) if new[i] != S.STOCK_PROGRAM[i]}
    assert changed == {S.CONF_OFF + 0x10}
    regs, = struct.unpack(">I", new[S.CONF_OFF + 0x10:S.CONF_OFF + 0x14])
    stock_regs, = struct.unpack(">I", S.STOCK_PROGRAM[S.CONF_OFF + 0x10:S.CONF_OFF + 0x14])
    assert regs >> 8 == S.REGISTERS and regs & 0xFF == stock_regs & 0xFF and stock_regs >> 8 == 4


def test_the_patches_are_the_words_that_differ_and_the_two_branches():
    patches = S.build()
    blob = S.program()
    changed = {S.FP_VA + i for i in range(0, len(blob), 4) if blob[i:i + 4] != S.STOCK_PROGRAM[i:i + 4]}
    assert {va for va, *_ in patches[:-2]} == changed
    assert [(va, old, new) for va, old, new, _ in patches[-2:]] == [(0x2830F4, 0x419E03DC, 0x60000000),
                                                                      (0x2834CC, 0x409EFC2C, 0x4BFFFC2C)]
    assert all(old != new for _, old, new, _ in patches)


def test_the_branch_words_are_a_nop_and_a_jump_to_the_smoothing_path():
    nop, jump = S.PICK_SMOOTHING
    assert nop == (0x2830F4, 0x60000000)  # ori 0,0,0
    assert jump[1] == assemble(jump[0], [("b", 0x2830F8)])[0]


# ---- against the stock image -------------------------------------------------------------------------------------

@needs_stock
def test_the_embedded_bytes_are_the_stock_smoothing_program(stock):
    off = P.va_to_off(stock, S.FP_VA, len(S.STOCK_PROGRAM))
    assert stock[off:off + len(S.STOCK_PROGRAM)] == S.STOCK_PROGRAM
    assert struct.unpack(">I", S.STOCK_PROGRAM[:4])[0] == 0x1B5C  # a fragment program (profile 7004)
    assert [F.describe(i, c) for i, c in F.split(struct.unpack(">64I", S.STOCK_PROGRAM[S.HEAD_BYTES:]))][:2] == [
        "MOV R2.yw f[TEX0].xxyy, R0, R0", "TEX R2.xz f[TEX0], R0, R0"]


@needs_stock
def test_the_branches_are_the_two_picks_of_the_plain_program(stock):
    for (va, old), (target, name) in zip(S.PLAIN_FLAG_BRANCHES, ((0x2834D0, "bt"), (0x2830F8, "bf")), strict=True):
        off = P.va_to_off(stock, va, 4)
        assert struct.unpack(">I", stock[off:off + 4])[0] == old
        assert old >> 26 == 16 and (old >> 21) & 31 == (12 if name == "bt" else 4)  # bc with BO true / false, on CR bit 30
        disp = (old & 0xFFFC) - ((old & 0x8000) << 1)
        assert va + disp == target
    assert [P.va_to_off(stock, va, 4) for va in (0x2830EC, 0x2834C4)] and all(
        struct.unpack(">I", stock[P.va_to_off(stock, va, 4):][:4])[0] == 0x88010267 for va in (0x2830EC, 0x2834C4))  # lbz 0,615(1)


@needs_stock
def test_nothing_but_the_slot_points_into_the_rewritten_program(stock):
    """The program is read through one table slot only: no other 64 bit word of the data segments is an address inside it."""
    lo, hi = S.FP_VA, S.FP_VA + len(S.STOCK_PROGRAM)
    refs = []
    for off0, va0, n in ((0x310000, 0x300000, 0x44E930), (0x761000, 0x821000, 0x2FFA00)):
        for i in range(0, n - 7, 8):  # the tables hold 64 bit pointers
            v, = struct.unpack(">Q", stock[off0 + i:off0 + i + 8])
            if lo <= v < hi:
                refs.append(va0 + i)
    assert refs == [0x74E660]


@needs_stock
def test_only_the_program_and_the_two_branches_change(stock, patched):
    diff = {i for i in range(len(stock)) if stock[i] != patched[i]}
    first = P.va_to_off(stock, S.FP_VA, 1)
    branches = {P.va_to_off(stock, va, 4) + k for va, _ in S.PLAIN_FLAG_BRANCHES for k in range(4)}
    assert diff <= set(range(first, first + len(S.STOCK_PROGRAM))) | branches
    assert patched[first:first + len(S.STOCK_PROGRAM)] == S.program()


@needs_stock
def test_the_image_the_patch_was_not_made_for_is_refused(stock):
    bad = bytearray(stock)
    bad[P.va_to_off(stock, S.FP_VA, 1) + 0x145] ^= 1
    with pytest.raises(ValueError, match="expected"):
        P.apply_edits(bytes(bad), P.sharp_edits())


@needs_stock
def test_the_flag_builds_the_same_image_as_the_edits(tmp_path):
    out = tmp_path / "sharp.self"
    stock_path = os.environ["PS2_NETEMU_SELF"]
    run = subprocess.run([sys.executable, str(ROOT / "ps2_netemu_patch.py"), stock_path, str(out), "--sharp"],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr[-500:]
    built = selfio.unpack(out.read_bytes())
    stock = selfio.unpack(Path(stock_path).read_bytes())
    off = P.va_to_off(stock, S.FP_VA, 1)
    assert built[off:off + len(S.STOCK_PROGRAM)] == S.program()


@needs_stock
def test_the_built_file_keeps_its_layout_and_every_hash_the_console_checks(tmp_path):
    """This is the first build that edits the data segments: the sizes stay, the section HMACs and the ELF SHA-1 are valid."""
    raw = Path(os.environ["PS2_NETEMU_SELF"]).read_bytes()
    out = tmp_path / "sharp.self"
    run = subprocess.run([sys.executable, str(ROOT / "ps2_netemu_patch.py"), os.environ["PS2_NETEMU_SELF"], str(out), "--sharp"],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr[-500:]
    built = out.read_bytes()
    assert len(built) == len(raw)
    sections, _, _, meta = selfio.parse_all(built)
    elf = selfio.unpack(built)
    assert hashlib.sha1(elf).digest() == built[selfio.elf_digest_offset(built):selfio.elf_digest_offset(built) + 20]
    for sec in sections:
        data = selfio._ctr(sec.key, sec.iv, built[sec.off:sec.off + sec.size]) if sec.encrypted else built[sec.off:sec.off + sec.size]
        assert hmac.new(sec.hmac_key, data, hashlib.sha1).digest() == meta.blob[sec.hash_pos:sec.hash_pos + 20]
    stock = selfio.unpack(raw)
    off = P.va_to_off(stock, S.FP_VA, 1)
    assert elf[off:off + len(S.STOCK_PROGRAM)] == S.program() and len(elf) == len(stock)  # the flat image keeps its size


# ---- the real init and picture routines running it, on the image the release ships ------------------------------

TOC, OBJ, STACK, BUF = 0x751280, 0x3172F70, 0x7000000, 0x40000000
INIT, DRAW = 0x282880, 0x282978
RSX_PLAIN, RSX_SMOOTH = 0xC0001000, 0xC0028000  # where the init code copies the plain and the smoothing program
SHADER_PROGRAM, SHADER_CONTROL = 0x8E4, 0x1D60  # RSX methods: program offset (| 1 for local memory), register count in the top byte
FRAME_TEXTURE, FRAME_FILTER = 0x1B40, 0x1B54  # texture unit 10: offset and format (2 words), filter
SMOOTHING_FLAG, OTHER_FLAG = 151, 143  # byte arguments of the picture routine, in the stack frame of its caller: the first picks
                                       # the smoothing program when it is not 0, the second gates other state


def release_edits(sharp: bool) -> tuple[P.Edit, ...]:
    """The edits `python ps2_netemu_patch.py in out --hotkey --start-fullscreen [--sharp]` applies (what the package ships)."""
    edits = P.crop_edits() + P.bufcard_edits() + P.hotkey_edits() + P.start_fullscreen_edits()
    edits += P.sharp_edits() if sharp else ()
    return edits + P.nofilter_edits() + P.nodither_edits()


@pytest.fixture(scope="module")
def released(stock: bytes) -> bytes:
    return P.apply_edits(P.extend_text(stock), release_edits(True))


@pytest.fixture(scope="module")
def released_without(stock: bytes) -> bytes:
    return P.apply_edits(P.extend_text(stock), release_edits(False))


def init(elf: bytes) -> PPC.Ppc:
    """Run the init code of the programs (parse, copy into the RSX memory) of the real image."""
    cpu = PPC.Ppc(elf)
    cpu.r[1], cpu.r[2], cpu.lr = STACK, TOC, 0xDEAD0000
    cpu.run(INIT, {0xDEAD0000}, limit=200_000)
    return cpu


def rsx(cpu: PPC.Ppc, address: int, n: int) -> bytes:
    return bytes(cpu.byte(address + i) for i in range(n))


def rsx_writes(cpu: PPC.Ppc) -> set[int]:
    """Every byte of the RSX local memory the run wrote."""
    return {a for a in cpu.mem if a >= 0xC0000000}


def draw(elf: bytes, smoothing: bool, other: bool = False) -> dict[int, list[int]]:
    """Run the init code, then the picture routine for a 640x448 frame on a 1280x720 output; return its RSX methods."""
    cpu = init(elf)
    cpu.r[1], cpu.lr = STACK - 0x10000, 0xDEAD0000
    cpu.r[3], cpu.r[4], cpu.r[5], cpu.r[6], cpu.r[7], cpu.r[9], cpu.r[10] = BUF, 0, 1280, 720, 0, 640, 448
    cpu.mem[cpu.r[1] + OTHER_FLAG] = int(other)
    cpu.mem[cpu.r[1] + SMOOTHING_FLAG] = int(smoothing)
    cpu.run(DRAW, {0xDEAD0000}, limit=3_000_000)
    words = [cpu.rd(BUF + 4 * i, 4) for i in range((cpu.rd(OBJ + 24, 8) - BUF) // 4)]
    methods: dict[int, list[int]] = {}
    i = 0
    while i < len(words):
        count = (words[i] >> 18) & 0x7FF
        if not count or i + 1 + count > len(words) or words[i] & 0xE0000003:
            i += 1
            continue
        methods[words[i] & 0xFFFC] = words[i + 1:i + 1 + count]
        i += 1 + count
    return methods


@needs_stock
def test_the_init_code_copies_the_programs_where_it_did_and_the_plain_one_is_untouched(stock, released):
    before, after = init(stock), init(released)
    assert rsx(after, RSX_PLAIN, 16) == rsx(before, RSX_PLAIN, 16) == bytes.fromhex("9e011714c8011c9dc8000001c8003fe1")
    assert rsx(before, RSX_SMOOTH, 8) == bytes.fromhex("94040100a0011c9c")
    code = S.program()[S.HEAD_BYTES:]
    assert rsx(after, RSX_SMOOTH, len(code)) == code
    assert (after.rd(OBJ + 0x30, 8), after.rd(OBJ + 0x48, 8)) == (S.FP_VA, 0x94FD70)


@needs_stock
def test_the_init_code_writes_exactly_the_same_rsx_memory_as_the_stock_one(stock, released):
    """The sharp program takes the place of the smoothing one at the same size, so no byte of the local memory beyond the two
    stock copies is written (the simulator's memory would not notice an overrun, the console might)."""
    before, after = init(stock), init(released)
    assert rsx_writes(after) == rsx_writes(before)
    assert {(a >> 8) for a in rsx_writes(after)} == {0xC00010, 0xC00280}  # 0x1000..0x10ff and 0x28000..0x280ff only
    assert (after.rd(OBJ + 0x40, 4), after.rd(OBJ + 0x58, 4)) == (before.rd(OBJ + 0x40, 4), before.rd(OBJ + 0x58, 4)) == (0x100, 0x10)


@needs_stock
@pytest.mark.parametrize("other", [False, True])
@pytest.mark.parametrize("smoothing,stock_offset,stock_regs", [(False, 0x1001, 2), (True, 0x28001, 4)])
def test_the_picture_routine_always_binds_the_sharp_program_and_declares_its_registers(
        released, released_without, smoothing, stock_offset, stock_regs, other):
    before, after = draw(released_without, smoothing, other), draw(released, smoothing, other)
    assert before[SHADER_PROGRAM] == [stock_offset] and before[SHADER_CONTROL][0] >> 24 == stock_regs
    assert after[SHADER_PROGRAM] == [0x28001]  # the smoothing place, whichever way the flag is set
    assert after[SHADER_CONTROL][0] >> 24 == S.REGISTERS  # the register count the routine reads from the new header
    assert before[SHADER_CONTROL][0] & 0xFFFFFF == after[SHADER_CONTROL][0] & 0xFFFFFF  # the other control bits stay


@needs_stock
@pytest.mark.parametrize("other", [False, True])
@pytest.mark.parametrize("smoothing", [False, True])
def test_the_rest_of_the_picture_is_the_same_and_the_frame_texture_is_linear_and_unnormalised(
        released, released_without, smoothing, other):
    before, after = draw(released_without, smoothing, other), draw(released, smoothing, other)
    keep = {m: v for m, v in after.items() if m not in (SHADER_PROGRAM, SHADER_CONTROL)}
    assert keep == {m: v for m, v in before.items() if m not in (SHADER_PROGRAM, SHADER_CONTROL)}  # the whole command stream
    assert after[FRAME_FILTER] == [0x02052000]  # the magnification filter is LINEAR (2): the hardware blends the band
    offset, fmt = after[FRAME_TEXTURE]
    assert offset == 0x05000000 and fmt >> 8 & 0xFF == 0xE5  # A8R8G8B8 | LN | UN: coordinates in texels, as the shader needs


@needs_stock
def test_the_stock_picture_routine_picks_the_plain_program_when_the_flag_is_clear(stock):
    assert draw(stock, False)[SHADER_PROGRAM] == [0x1001] and draw(stock, True)[SHADER_PROGRAM] == [0x28001]
