"""The fragment program assembler: field layout, symbolic encoding against the stock compiler's own words, and a
decode/encode round trip over every instruction of the emulator's programs (needs PS2_NETEMU_SELF for the last)."""
import os
import random
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fpasm as F
import ps2_netemu_patch as P
import selfio

# the CgBinaryProgram of every fragment program of the emulator (virtual address)
STOCK_PROGRAMS = (0x821160, 0x821430, 0x821C80, 0x823A00, 0x825250, 0x94FD70, 0x94FEC0)
needs_stock = pytest.mark.skipif("PS2_NETEMU_SELF" not in os.environ, reason="stock SELF not provided")


def stock_words(elf: bytes, va: int) -> tuple[int, ...]:
    """The microcode words of the program at `va` (header: size at +0x18, offset at +0x1c)."""
    off = P.va_to_off(elf, va, 0x20)
    size, code = struct.unpack(">II", elf[off + 0x18:off + 0x20])
    return struct.unpack(f">{size // 4}I", elf[off + code:off + code + size])


@pytest.fixture(scope="module")
def stock() -> bytes:
    return selfio.unpack(Path(os.environ["PS2_NETEMU_SELF"]).read_bytes())


@pytest.mark.parametrize("layout", F.LAYOUT)
def test_every_word_layout_covers_exactly_32_bits(layout):
    assert sum(width for _, width in layout) == 32


def test_pack_and_unpack_are_inverses():
    rng = random.Random(1)
    for layout in F.LAYOUT:
        for _ in range(200):
            word = rng.getrandbits(32)
            assert F.pack(F.unpack(word, layout), layout) == word


def test_pack_refuses_a_value_that_does_not_fit():
    with pytest.raises(ValueError, match="does not fit"):
        F.pack({"dest": 64}, F.OPDEST)


def test_a_constant_block_round_trips_through_the_half_swapped_form():
    block = (255.0, 0.5, -0.25, 16.0)
    assert F.const_values(F.const_words(block)) == list(block)


def test_the_opcode_numbers_are_the_ones_the_stock_programs_use():
    assert (F.OPCODE["MOV"], F.OPCODE["MUL"], F.OPCODE["ADD"], F.OPCODE["MAD"]) == (1, 2, 3, 4)
    assert (F.OPCODE["FLR"], F.OPCODE["TEX"], F.OPCODE["RCP"]) == (0x11, 0x17, 0x1A)
    assert (F.OPCODE["MIN"], F.OPCODE["MAX"], F.OPCODE["DDX"], F.OPCODE["DDY"]) == (8, 9, 0x15, 0x16)


@pytest.mark.parametrize("ins,words", [
    # the plain picture program: TEX R0, f[TEX0], tex10 with the end flag (perspective flag 0, as the whole emulator)
    (F.Inst("TEX", 0, "xyzw", (F.TEX0(),), None, 10, True, {"persp": 0}), [0x9E011714, 0xC8011C9D, 0xC8000001, 0xC8003FE1]),
    # the smoothing program: MOV R2.yw, f[TEX0].xxyy
    (F.Inst("MOV", 2, "yw", (F.TEX0("xxyy"),), extra={"persp": 0}), [0x94040100, 0xA0011C9C, 0xC8000001, 0xC8003FE1]),
    # the smoothing program: TEX R2.xz, f[TEX0], tex11
    (F.Inst("TEX", 2, "xz", (F.TEX0(),), None, 11, extra={"persp": 0}), [0x8A041716, 0xC8011C9D, 0xC8000001, 0xC8003FE1]),
    # the smoothing program: MAD R3.xy, -R2.xzzw, #c.xxxx, R2.ywzw with c = (0.5, 0, 0, 0)
    (F.Inst("MAD", 3, "xy", (F.R(2, "xzzw", neg=True), F.C("xxxx"), F.R(2, "ywzw")), (0.5, 0.0, 0.0, 0.0)),
     [0x06060400, 0xD0081C9F, 0x00020000, 0xDA080001, 0x3F00, 0, 0, 0]),
])
def test_symbolic_encoding_matches_the_stock_compilers_words(ins, words):
    assert F.encode(ins) == words


def test_a_constant_without_a_block_or_a_block_without_a_constant_is_refused():
    with pytest.raises(ValueError, match="mismatch"):
        F.encode(F.Inst("ADD", 0, "x", (F.R(0), F.C("x"))))
    with pytest.raises(ValueError, match="mismatch"):
        F.encode(F.Inst("ADD", 0, "x", (F.R(0), F.R(1)), (1.0, 0.0, 0.0, 0.0)))


def test_the_last_instruction_of_a_program_gets_the_end_flag():
    words = F.assemble([F.Inst("MOV", 0, "x", (F.R(1),)), F.Inst("MOV", 2, "y", (F.R(3),))])
    first, second = F.split(words)
    assert F.fields(first[0])[0]["end"] == 0 and F.fields(second[0])[0]["end"] == 1


def test_the_description_names_op_mask_and_sources():
    words = F.encode(F.Inst("ADD", 3, "xy", (F.TEX0("xy"), F.R(2, neg=True))))
    assert F.describe(words) == "ADD R3.xy f[TEX0].xyyy, -R2, R0"


def test_the_perspective_flag_of_an_interpolant_defaults_to_the_one_of_the_ps1_emulator():
    on = F.encode(F.Inst("MOV", 0, "xy", (F.TEX0(),)))
    off = F.encode(F.Inst("MOV", 0, "xy", (F.TEX0(),), extra={"persp": 0}))
    assert F.fields(on)[3]["persp"] == 1 and F.fields(off)[3]["persp"] == 0
    assert [a == b for a, b in zip(on, off)] == [True, True, True, False]


@needs_stock
def test_every_stock_instruction_survives_decode_then_encode(stock):
    count = 0
    for va in STOCK_PROGRAMS:
        for ins, consts in F.split(stock_words(stock, va)):
            assert F.words_of(F.fields(ins)) == ins
            count += 1
            assert (consts is not None) == F.uses_const(F.fields(ins))
    assert count > 300


@needs_stock
def test_every_stock_program_ends_exactly_at_its_microcode_size(stock):
    for va in STOCK_PROGRAMS:
        words = stock_words(stock, va)
        used = sum(8 if c is not None else 4 for _, c in F.split(words))
        assert used == len(words), hex(va)


@needs_stock
def test_the_listed_programs_are_the_fragment_programs_of_the_image(stock):
    for va in STOCK_PROGRAMS:
        off = P.va_to_off(stock, va, 4)
        assert struct.unpack(">I", stock[off:off + 4])[0] == 0x1B5C, hex(va)  # profile 7004: a fragment program


@needs_stock
def test_the_stock_picture_programs_are_what_the_encoder_makes_of_their_listing(stock):
    plain, smooth = stock_words(stock, 0x94FD70), stock_words(stock, 0x94FEC0)
    assert F.assemble([F.Inst("TEX", 0, "xyzw", (F.TEX0(),), None, 10, extra={"persp": 0})]) == list(plain)
    assert [F.describe(i, c) for i, c in F.split(smooth)][:2] == [
        "MOV R2.yw f[TEX0].xxyy, R0, R0", "TEX R2.xz f[TEX0], R0, R0"]
