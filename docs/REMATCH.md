# Functions to re-match

No function still needs a construct solely to steer VC6's code generation. One group of
globals needs to stay together when relinking to preserve the retail program's behaviour.

Verdicts:
- **FORCING**: without the construct the function itself no longer matches. The score is
  the checker's result after removal (our bytes / original bytes).
- **SIDE-EFFECT**: without the construct the function still matches, but the functions
  listed stop matching.
- **RELINK LAYOUT**: every function matches without the construct; it keeps data in its
  retail layout when the exe is relinked from source.

| address | function | file | construct | verdict |
|---|---|---|---|---|
| 0x00793280 | WOL player readiness dialog | src/wonline.cpp | `ReadinessDialogState` groups the server, null cell and eight ready flags. Retail reads seven checkbox states from bytes preceding the first flag (see docs/BUGS.md). The grouping preserves that layout after relinking. The retail accesses establish the offsets but do not establish an original struct. | RELINK LAYOUT |

FORCING 0, SIDE-EFFECT 0, RELINK LAYOUT 1.

## Map generation

`MapGeneratorClass::Generate_Random_Map` (0x00598960) now sets up the progress dialog
in place, as in TibSun and the RA2 twin. It shares the loop that resets region and spread
IDs with `Seed_Land`. Both callers check the grid before calling `Reset_Cell_Data`.
The generator deletes regions by index. `Destroy_Cell_Regions` keeps TibSun's null check
on the region pointer.

This preserves the distinction between the two loops in the generator. VC6 expands
`VectorClass<Cell>::Clear` after `Create_Tiberium` and calls it at 0x0042F7C0 inside
`Cleanup`. Check the entire module, including the generator destructor (0x005958E0)
and the region deleting destructor (0x005AC290).

## Address-based names

Four matched functions in [the manifest](../data/manifest.csv) still use `FUN_`.
Each consists of a single return instruction. No incoming code or data reference
was found in the Steam build. The surrounding definitions narrow the search for
a counterpart. They do not establish a function's purpose.

| CD 1.001 | English CD 1.000 | Instruction | Preceding function | Following function |
|---|---|---|---|---|
| 0x004A3650 | 0x004A3560 | `ret` | `Texture3DCache::Clear_Triangles` | `Texture3DCache::Flush` |
| 0x00522A50 | 0x00522780 | `ret 4` | `InfantryClass::Enter_Occupiable` | `InfantryClass::Handle_Notification` |
| 0x0053B3F0 | 0x0053B120 | `ret` | `PsyDom::Fire` | `PsyDom::Active` |
| 0x0069B8B0 | 0x0069AF40 | `ret 8` | `SessionClass::Set_Color` | `SessionClass::Assign_Random_Choices` |

Both neighbours match across the two releases after accounting for relocations.
Each pair gives the same address shift for the return between them. IDA found
no incoming references to any of the four returns on the 1.000 disc either.

The 56 remaining `DAT_` definitions each occur once in the C++ source and
headers. IDA found no direct reference to any byte of their declared extents,
including array interiors. A scan for absolute pointers found none in `.data`
or `.rdata`. All 40 candidate byte sequences in `.text` crossed instruction
boundaries or included opcode bytes. This leaves indirect and computed uses
open. [The bindings](../data/names.csv) record what establishes each address,
including cases where a gap between neighbours is the only evidence of width.

For the 1.000 cross-check, addresses of data referenced by unchanged code
served as anchors on either side of each candidate. One apparent reference
near `DAT_00AC1BE0` illustrates why a single image-wide offset is unsafe.
In 1.000, `0x0060CDD0` reads the guard at `0x00AC0C0C` and `0x0060CDE9`
updates it. The corresponding 1.001 instructions at `0x0060D540` and
`0x0060D559` refer to `0x00AC1B9C`, the initialization guard for
`OwnerDraw::ComboDropWinCtrlProc`'s brush. The guard changed position
relative to the caption buffer. Neither access names the 192-byte gap.

## Reconstructed assembly

The six routines in [the reconstruction register](../data/reconstructed.csv)
build to the expected bytes. [The matching rules](AGENTS.md) require independent
source evidence to change their status. The search covered the relevant C++
files and assembly in EA's public C&C releases and the local TibSun reference.

| Entry | Closest evidence and the remaining difference |
|---|---|
| 0x0047EFE0 | No corresponding inline assembly for `CellClass::Draw_Shroud_Or_Fog_Shape` was found in the checked releases. The clipping and second loop come from the executable. |
| 0x00492830 | [Renegade](https://github.com/electronicarts/CnC_Renegade/blob/3e00c3a1b97381bb28be89a35b856375e0629a08/Code/wwlib/blitblit.h#L348-L363) and [Generals](https://github.com/electronicarts/CnC_Generals_Zero_Hour/blob/0a05454d8574207440a5fb15241b98ad0b435590/Generals/Code/Libraries/Source/WWVegas/WWLib/blitblit.h#L348-L363) have a three-argument C++ loop for `BlitTransLucent50::BlitForward`. YR uses an extended signature and an assembly loop. |
| 0x007C5F3D | [Red Alert's CPU detector](https://github.com/electronicarts/CnC_Red_Alert/blob/0dc09bb1d6188d1ec79ab4765b22a48b75ffee32/CODE/CPUID.ASM#L76-L175) and TibSun's `detproc.asm` lack the YR combination of preserving EDX and recording `CPUModel`. |
| 0x007C60C0 | TibSun's `Iso_Blit_Asm1` advances by 48. YR takes the step from an argument. The adjacent `Iso_Blit_Asm2` already matches. |
| 0x007DF7C0 and 0x007DF8C0 | TibSun's `winasm.asm` writes `VoxelDrawBuffer` a second time. YR omits that store in the regular and reverse normals routines and uses 32-byte alignment. |

### The 90-byte translucent blitter

A VC6 SP3 experiment with the project's release flags varied the loop,
source and destination pointer increments, color and accumulator types,
mask and table locals, and the order of the two blend terms. The 26,712
combinations produced 289 distinct instruction streams in isolated methods
with the same signature and data layout. Of these, 26 had the right length.
None used the original EBP frame or decremented the count at `[ebp+10h]`.
This leaves open the possibility of a different pure C++ formulation.

Compiling the actual `src/convert.cpp` template with a temporary header
explains the apparent self-copy of the length parameter. Initialize an
`int` count from the length, an `int` mask from `Mask` and a `T const *`
from `TranslateTable`, in that order. With the pixel loop from
`src/ra2asm/convert.asm` in an inline assembly block using those locals,
VC6 assigns the count to the original parameter slot and emits both
the load and the store. The compiler supplies the prologue and epilogue.
All 90 bytes match, with no relocations, and the other 443 emitted functions
keep their bytes. The experiment reuses the reconstructed loop and supplies
no independent source for it, so its classification stays `RECONSTRUCTED`.

The 32-bit MSVC build now declares the virtual method and resolves the
16-bit pixel implementation from MASM. Previously VC6 emitted the generic
C++ loop as well, so plain assembly and the C++ object collided at LINK
with LNK2005. Keeping a single definition also lets the ordered link retain
the compiler's neighbouring functions and frame records. The six trailing
NOPs fill the paragraph after the 90-byte method, outside its checked body.

### Shroud and fog clipping

An isolated VC6 SP3 build of `src/cell.cpp` reproduced all 621 bytes and
21 relocations of `CellClass::Draw_Shroud_Or_Fog_Shape`. The C++ part
loads the two shape sets, selects one based on fog of war, clips it as in
`Draw_Fog_Shape`, and handles the path that wraps the alpha buffer.
The second path declares the clipped height followed by the width and uses
the unwrapped loop in `src/ra2asm/cell.asm`, referring to the C++ locals
by name. The all-C++ version tested emitted 627 bytes and 19 relocations.

Both experiments together also passed the full CD 1.001 byte comparison
under `/OPT:NOREF` and `/OPT:REF /OPT:NOICF` with manifest retention. The
two corresponding MASM objects were omitted from those links after checking
the generated bodies, relocation offsets, types, addends and targets. Other
layout passes still ran. Both loops depend on the existing reconstructions,
so neither experiment supplies the missing original source.
