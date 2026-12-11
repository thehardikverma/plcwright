# Structured Text support

matiec checks full IEC 61131-3 syntax. The built-in simulator executes this subset:

- One `PROGRAM` per file (a trailing `CONFIGURATION` block is ignored).
- Sections: `VAR_INPUT`, `VAR_OUTPUT`, `VAR`, `VAR_IN_OUT`, `VAR_TEMP` (+ `CONSTANT`, `RETAIN`).
- Types: `BOOL`, `INT`, `DINT`, `SINT`, `LINT`, unsigned ints, `BYTE`/`WORD`/`DWORD`, `REAL`, `LREAL`, `TIME`, `STRING` (basic).
- Literals: `TRUE`/`FALSE`, integers, `16#FF`, typed literals (`INT#5`), reals, `T#1m30s`, `T#500ms`.
- Statements: `:=`, `IF/ELSIF/ELSE`, `CASE` (integer labels and ranges), `FOR`, `WHILE`, `REPEAT`, `EXIT`, `RETURN`.
- Operators with IEC precedence: `OR`, `XOR`, `AND`/`&`, `=`, `<>`, `<`, `>`, `<=`, `>=`, `+`, `-`, `*`, `/`, `MOD`, `**`, `NOT`, unary `-`.
- Function blocks: `TON`, `TOF`, `TP`, `R_TRIG`, `F_TRIG`, `CTU`, `CTD`, `CTUD`, `SR`, `RS` (named inputs `:=` and outputs `=>`).
- Functions: `ABS`, `MIN`, `MAX`, `LIMIT`, `SEL`, `MUX`, `MOVE`, `SQRT`, `TRUNC`, and `X_TO_Y` conversions.

Not supported (yet): user-defined `FUNCTION`/`FUNCTION_BLOCK`, `ARRAY`, `STRUCT`,
enumerations, located variables in expressions, `REF_TO`, SFC/LD/FBD.
Contributions welcome.
