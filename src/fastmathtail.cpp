// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 ra2-decomp contributors

// The CD stores these zeros between sqrt_tab and the codec tables in the file.
#pragma data_seg(".data")
extern "C" {
unsigned char DAT_008750C4[2048] = { 0 };
}
#pragma data_seg()
