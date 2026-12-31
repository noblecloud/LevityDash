# Dot-matrix glyph tables

`5x7.yaml` and `7x9.yaml` are the `kind: dots` character tables (the word clock's letters use the
same 5x7 table). They are **our own bitmaps**, drawn for LevityDash and released with the project
under its licence (`LICENSE.txt`); no third-party font data was copied. The 7x9 table is a wider
and taller cut of the same 5x7 master (each glyph enlarged so strokes stay as solid).

Each glyph is seven (5x7) or nine (7x9) rows of `1` (lit dot) and `0` (unlit dot). The shared
figure in every file is the character cell: `A: ['01110', ...]`. A character cell is followed by
one dot of gap; the table's `aspect` and `gap` say so for the shared grid layout.

Coverage is printable ASCII (32..126) and `°`. Latin-1 letters and common Latin-1 symbols are in
`approximations`: they fall back to the base letter (the usual 5x7 display treatment), so `é` is
`E`, `ñ` is `N`, `×` is `X`, and so on. Anything else follows the item's `missing:` policy; the
table's `box` glyph (a hollow box) and `placeholder` (the loading diamond) are not characters.
