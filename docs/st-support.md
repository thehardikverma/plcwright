# Structured Text support

PLCwright has its own IEC 61131-3 Structured Text front end: a lexer, a parser,
a type-checking analyzer and a scan-cycle interpreter (`src/plcwright/st/`).
Programs are also compiled with [matiec](https://github.com/beremiz/matiec),
the compiler OpenPLC uses, when it is installed.

The analyzer is deliberately as strict as matiec. It rejects what matiec
rejects, with a precise line, column and fix, so the built-in checker is a
reliable stand-in when matiec is not installed. Where matiec accepts a
program but generates C that does not build, the analyzer rejects it too.

!!! info "How this page is kept honest"
    Every feature below is exercised by the
    [conformance suite](https://github.com/thehardikverma/plcwright/tree/main/tests/conformance).
    Each program there runs in the simulator against a script of inputs and
    expected values, compiles with matiec, and is also built as real
    matiec-generated C with gcc. The C version is run scan by scan, and every
    variable is compared with the simulator: integer wrapping, rounding,
    division, timers, counters, strings, enums, arrays and structs. The shipped
    examples get the same differential test with 60 scans of random inputs.
    A second set of programs must be rejected. For those, the analyzer has to
    report the exact code, line and column, and matiec has to reject them too.

## Support matrix

✅ supported · ⚠️ supported with a caveat · ❌ not supported

| Feature | Simulator | matiec | Notes |
|---|---|---|---|
| `PROGRAM` (one per file) | ✅ | ✅ | A trailing `CONFIGURATION` block is skipped. |
| `FUNCTION` | ✅ | ✅ | Called in expressions only (matiec rejects call statements). No FB instances inside, no recursion. Array inputs must be `VAR_IN_OUT`. |
| `FUNCTION_BLOCK` | ✅ | ✅ | Instances keep state across scans; `VAR_TEMP` restarts every call; nested instances and timers inside FBs work. |
| `VAR_INPUT` / `VAR_OUTPUT` / `VAR` / `VAR_IN_OUT` / `VAR_TEMP` | ✅ | ✅ | `VAR_IN_OUT` is copy-in/copy-out. |
| `CONSTANT`, `RETAIN`, `NON_RETAIN` | ✅ | ✅ | `warm_restart()` keeps `RETAIN` values; `cold_restart()` resets everything. |
| Elementary types | ✅ | ✅ | `BOOL`, `SINT`/`INT`/`DINT`/`LINT`, `USINT`/`UINT`/`UDINT`/`ULINT`, `BYTE`/`WORD`/`DWORD`/`LWORD`, `REAL`/`LREAL`, `TIME`, `DATE`, `TOD`/`TIME_OF_DAY`, `DT`/`DATE_AND_TIME`, `STRING`. Integers wrap to their width like the generated C. |
| `STRING` | ✅ | ⚠️ | Default length 126 (matiec's maximum). `STRING[n]` runs in the simulator but this matiec build rejects it (analyzer warning ST020). |
| `WSTRING`, `LTIME` | ⚠️ | ❌ | Parsed and simulated; analyzer warning ST020 because matiec does not support them. |
| `ARRAY[a..b] OF T`, multi-dimensional `ARRAY[1..3, 1..4]` | ✅ | ✅ | Bounds checked at run time (error names the variable and index); constant indexes checked at compile time. |
| Arrays of `STRUCT` | ✅ | ✅ | `recipes[i].speed := 1.0;` |
| `ARRAY OF ARRAY`, arrays of FB instances | ⚠️ / ❌ | ❌ | Use a multi-dimensional array; declare FB instances separately. |
| Whole-array assignment `a := b;` | ✅ | ⚠️ | Allowed when both sides use the same named array `TYPE`; matiec rejects it for inline `ARRAY` declarations. |
| `TYPE ... STRUCT ... END_STRUCT` | ✅ | ✅ | Nested structs, field defaults, copy-on-assign. |
| Struct / array initialisers | ✅ | ✅ | `(homed := TRUE, limit := 250)`, `[1, 2, 3(0)]` (repeat counts). |
| Enumerations `TYPE Mode : (IDLE, RUN);` | ✅ | ✅ | Default value, qualified literals `Mode#RUN`, CASE on enums. Only `=` and `<>` compare enums (as in matiec). Ambiguous bare values must be qualified. |
| Subranges `INT (0..100)`, aliases with default | ✅ | ✅ | Out-of-range writes are run-time errors in the simulator. |
| `IF` / `ELSIF` / `ELSE` | ✅ | ✅ | Conditions must be `BOOL`. |
| `CASE` with lists, ranges, `ELSE` | ✅ | ✅ | `1, 2:` and `3..5:` labels; overlapping labels are warned about. Integer or enum selector. |
| `FOR ... BY` (positive and negative step) | ✅ | ✅ | Integer loop variable only; it may not be assigned inside the loop. |
| `WHILE`, `REPEAT` | ✅ | ✅ | A 10 000-iteration watchdog stops runaway loops; the safety linter warns (SAF011). |
| `EXIT`, `CONTINUE`, `RETURN` | ✅ | ✅ | `EXIT`/`CONTINUE` leave only the innermost loop. |
| Standard FBs `TON`, `TOF`, `TP`, `CTU`, `CTD`, `CTUD`, `R_TRIG`, `F_TRIG`, `SR`, `RS` | ✅ | ✅ | Named (`:=`, `=>`) and positional arguments. |
| User FB calls with `=>` outputs | ✅ | ✅ | FB outputs are read-only from outside (ST017). |
| Bit access `w.3`, `REF_TO`, pointers, OOP (`METHOD`, `CLASS`) | ❌ | ❌ | Use `SHR`/`AND` masks. |
| SFC, LD, FBD, IL | ❌ | — | Only Structured Text. |

## Literals

| Form | Example | Notes |
|---|---|---|
| Integers, underscores | `1_000_000` | |
| Based | `16#FF`, `2#1010`, `8#17` | |
| Typed | `INT#5`, `WORD#16#BEEF`, `BOOL#1`, `REAL#1.5` | matiec wants a decimal point in typed REALs. |
| Reals | `1.5`, `2.5e-2`, `1.5E3` | matiec needs the decimal point: `1E3` is rejected. |
| Strings | `'it$'s'`, `'$N'`, `'$24'` | `$` escapes (`$$ $' $L $N $P $R $T $hh`). |
| Durations | `T#1h2m3s4ms`, `TIME#1.5s`, `T#-250ms` | |
| Dates and times | `D#2025-01-01`, `TOD#12:34:56`, `DT#2025-01-01-12:51:36` | Stored as milliseconds; `DATE + TIME`, `TOD - TOD` etc. follow IEC rules. |
| Enum values | `RUNNING`, `MachineState#RUNNING` | |

Comments are `(* ... *)`. matiec does not support `//` comments or nested comments.

## Operators and typing

Precedence follows IEC 61131-3: `**`, unary `-`/`NOT`, `* / MOD`, `+ -`,
comparisons, `=`/`<>`, `AND`/`&`, `XOR`, `OR`.

The analyzer applies matiec's strict typing:

- No implicit widening. `INT` and `DINT` do not mix; use `INT_TO_DINT()`.
- A `REAL` expression needs `REAL` literals: `speed * 2.0`, not `speed * 2`.
- Integer literals must fit the target type: `70000` does not fit an `INT`.
- `AND`, `OR`, `XOR`, `NOT` and the shifts work on `BOOL` and bit strings (`BYTE`, `WORD`...), not on `INT`.
- Arithmetic is not allowed on bit strings or strings. Use `WORD_TO_INT()`, or `CONCAT()` for strings.
- `TIME * INT`, `TIME / INT`, `TIME + TIME`, `DT - DT` and `DATE + TIME` work.
- Integer division truncates toward zero, and `MOD` takes the sign of the dividend, as in C.

## Standard functions

| Group | Functions |
|---|---|
| Numeric | `ABS`, `SQRT`, `LN`, `LOG`, `EXP`, `EXPT`, `SIN`, `COS`, `TAN`, `ASIN`, `ACOS`, `ATAN`, `TRUNC`, `ADD`, `SUB`, `MUL`, `DIV`, `MOD`, `MOVE` |
| Selection and comparison | `SEL`, `MUX`, `MIN`, `MAX`, `LIMIT`, `GT`, `GE`, `EQ`, `NE`, `LE`, `LT` |
| Bit strings | `SHL`, `SHR`, `ROL`, `ROR` (on `BYTE`, `WORD`, `DWORD`, `LWORD`) |
| Strings | `LEN`, `LEFT`, `RIGHT`, `MID`, `CONCAT`, `INSERT`, `DELETE`, `REPLACE`, `FIND` |
| Time and date | `ADD_TIME`, `SUB_TIME`, `MULTIME`, `DIVTIME`, `ADD_TOD_TIME`, `ADD_DT_TIME`, `SUB_DATE_DATE`, `SUB_TOD_TOD`, `SUB_DT_DT`, `SUB_DT_TIME`, `SUB_TOD_TIME`, `CONCAT_DATE_TOD`, `DT_TO_DATE`, `DT_TO_TOD` |
| Conversions | Every `X_TO_Y` between the elementary types, e.g. `INT_TO_REAL`, `REAL_TO_INT`, `DINT_TO_TIME`, `INT_TO_STRING`, `STRING_TO_INT`, `WORD_TO_INT` |

Conversions use matiec's semantics, verified against its generated C:

- `REAL_TO_INT` rounds to nearest, with ties to even: 2.5 gives 2, 3.5 gives 4, -2.5 gives -2. `TRUNC` truncates.
- A negative `REAL` converted to an unsigned type or a bit string becomes 0.
- Integer to integer conversions wrap to the target width (`DINT_TO_INT(65535)` is -1).
- Conversions between `TIME` and numbers count **seconds**, as in OpenPLC: `TIME_TO_DINT(T#2s500ms)` is 2 and `DINT_TO_TIME(3)` is `T#3s`. This differs from CODESYS, which counts milliseconds.
- `TIME_TO_STRING` gives `T#0d1h2m3s4ms`, `BYTE_TO_STRING(255)` gives `16#ff`, and `STRING_TO_BOOL` accepts `TRUE` or `1`.

matiec has no `ROUND` function, so the analyzer flags it.

## Names you cannot use

ST names are case-insensitive. matiec loads its standard library before your
program, so a variable, type or POU cannot be called:

- an elementary type (`INT`, `TIME`, `DATE`...);
- a standard function or function block (`MAX`, `LEN`, `SEL`, `TON`, `RS`, `PID`, `RAMP`...);
- one of matiec's typed overloads (`ADD_INT`, `XOR_BOOL`, `CTU_DINT`...);
- an SFC or configuration keyword (`STEP`, `TRANSITION`, `ACTION`, `TASK`, `ON`, `WITH`, `EN`, `ENO`...).

A variable also cannot share a name with a `TYPE` or POU (`mode : Mode;` fails).
The analyzer reports all of these as ST002 with the reason.

## Diagnostics

Every problem is reported with a line and column. Most messages also say how to fix it.

```text
L3:12  ERROR ST008  type mismatch: cannot assign INT to DINT total; convert with INT_TO_DINT()
L3:18  ERROR ST008  cannot combine REAL and INT with '*'; write the number as a REAL literal (2.0, not 2)
L2:7   ERROR ST002  step is a reserved IEC 61131-3 keyword; matiec does not accept it as a variable name - rename it
L7:8   ERROR ST019  IDLE is ambiguous (a value of Mode, Pump); write it as Mode#IDLE
L4:26  SYNTAX       expected OF (found 'INT')
```

| Code | Meaning | Code | Meaning |
|---|---|---|---|
| ST001 | undeclared name | ST012 | array access problem (bounds, dimensions, index type) |
| ST002 | duplicate, clashing or reserved name | ST013 | bad call (arguments, function used as a statement) |
| ST003 | FB instance with an initial value | ST014 | FOR loop variable problem |
| ST004 | function block misuse | ST015 | `EXIT`/`CONTINUE` outside a loop |
| ST005 | unknown member or parameter | ST016 | bad type declaration (recursive, bad bounds) |
| ST006 | condition is not `BOOL` | ST017 | write to a read-only member (FB output) |
| ST007 | bad `CASE` selector | ST018 | FUNCTION rule broken (FB inside, recursion, array input) |
| ST008 | type mismatch | ST019 | enumeration problem |
| ST009 | write to a `CONSTANT` | ST020 | matiec compatibility warning |
| ST010 | FB called inside an expression | ST021 | duplicate or overlapping `CASE` label |
| ST011 | unknown function | | |

Run-time errors in the simulator, such as an array index out of bounds, a
subrange violation, division by zero or a runaway loop, stop the scan with
the line number and the variable involved.

## Safety linter and new constructs

The [safety linter](safety-rules.md) understands the full language:

- Writes through `=>` output bindings and `VAR_IN_OUT` arguments count as
  writes. Double-coil detection (SAF003), input writes (SAF009) and the
  e-stop/interlock probes see outputs driven from inside function blocks.
- Latch (SAF004) and seal-in (SAF005) rules also run inside every
  `FUNCTION_BLOCK` body.
- Timer rules (SAF006) apply inside function blocks. They also flag user FB
  instances that are never called, called twice, or called conditionally or
  inside a loop when the block contains a timer.
- `WHILE`/`REPEAT` warnings (SAF011) cover every POU.
- `plcwright prove` explores `ARRAY` and `STRUCT` state by value. Programs
  with user `FUNCTION_BLOCK` instances are reported as not yet supported by
  the model checker.

## Not supported

- `REF_TO`, pointers, bit access (`w.3`), object-oriented extensions
  (`METHOD`, `CLASS`, `INTERFACE`), `VAR_GLOBAL`/`VAR_EXTERNAL` across
  several POUs, and located variables (`AT %IX0.0`) in expressions.
- SFC, LD, FBD and IL.
- matiec limitations that the analyzer reports: `STRING[n]` (in this build),
  `ARRAY OF ARRAY`, arrays of FB instances, FB instances inside a `STRUCT`,
  constants as array bounds or `CASE` labels, enum ranges in `CASE`, and
  explicit enum values (`(A := 1)`).

Contributions are welcome. Add a program to `tests/conformance/` with its
script, and the suite checks it in the simulator, with matiec, and against
matiec's generated C.
