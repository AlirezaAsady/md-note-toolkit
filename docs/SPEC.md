# Note marker specification

VARS: the ALL-CAPS names below are variables. Wherever one appears in backticks in this file, read it as its value here. They exist only for reading this file; never write them into a note.
LINKS == [MY_STYLE](MY_STYLE.md), [SPEC](SPEC.md), [README](../README.md), [md_batch_ai](../md_batch_ai.md)
STYLE == docs/MY_STYLE.md
README == ../README.md
BATCH == ../md_batch_ai.md

This is the authoring spec for notes processed by this toolkit. It defines the
marker grammar, what the tool generates, and the contract the round trip relies
on. It is deliberately language-agnostic: nothing here assumes Persian, and
every rule that depends on your language is listed in section 7.

Hand this file to an AI along with your own style rules and it can write
conforming notes. `STYLE` is one complete worked example of
such a style - a preset, not a requirement.

---

## 1. The three layers

```
layer 1   raw note            markers only, no HTML        <- you write this
layer 2   colored note        spans + details              <- color stage
layer 3   styled note         + <div dir="rtl"> + <link>   <- RTL stage
```

Layer 1 is the source of truth. `reverse` walks back from layer 3 to layer 1, so
you can regenerate the styled note at any time and the raw file stays readable,
diffable and cheap for an AI to edit.

The round trip is **content-identical, not byte-identical**: blank lines and
wrapper positions are normalized on the way out. Never hand-edit a layer 2 or
layer 3 file - edit layer 1 and re-run.

---

## 2. Marker grammar

### 2.1 Emphasis and highlight

| Marker     | Becomes                        | Intended meaning           |
| ---------- | ------------------------------ | -------------------------- |
| `^^text^^` | `<span class="r">text</span>`  | warning, error, difference |
| `!!text!!` | `<span class="hy">text</span>` | key term, definition       |

- Open and close on the **same line**. Nesting is not supported.
- Non-greedy: `^^a^^ b ^^c^^` produces two spans, not one.
- An **odd** number of `^^` or `!!` on a line is left exactly as written and
  reported as a warning. The tool never guesses where you meant to close.
- The inner text passes through `html.escape`, so `<`, `>` and `&` survive as
  literal characters.

### 2.2 Collapsible block

```text
^! optional short title
anything: prose, tables, code fences, callouts
!^
```

- `^!` and `!^` each stand **alone on their own line**. Leading whitespace is
  allowed on the open marker, not on the close marker.
- Generated shape:

  ```html
  <details dir="rtl">
  <summary>title</summary>

  <div dir="ltr">

  ...block content; RTL groups get their own <div dir="rtl">...

  </div>
  </details>
  ```

- The title may itself contain `^^` and `!!`; they are converted.
- With no title, the summary falls back to `DEFAULT_SUMMARY` in
  `md_color_gui.py`. On `reverse`, a summary equal to that string becomes a bare
  `^!` again. **This default is currently Persian** - see section 5.
- The RTL stage processes a fold body like the rest of the file
  (`FOLD_BODY = True` in `md_rtl_advance_gui.py`): each blank-line group with RTL
  text gets its own `<div dir="rtl">`, while code fences, raw HTML and the
  `<summary>` line stay untouched. Nested folds are handled the same way. With
  `FOLD_BODY = False` everything between the markers passes through raw, exactly
  like inside a code fence.
- A missing `!^` is reported as a warning; nothing is closed for you.

### 2.3 Gloss token

A short superscript used as a pointer to a translation or definition written
elsewhere. It is the cheapest way to keep a technical phrase in the source
language without paying for an inline translation every time it appears.

Default alphabet (`FOOT_OPEN`): `¹²³⁴⁵⁶⁷⁸⁹⁰`

**Inline use - a space on both sides is mandatory:**

```text
readers read an old committed copy ¹ , no waiting
```

The token starts at the superscript character and ends at the next literal
space. A tab, end of line, or table pipe does not count as that space, so
punctuation written without it becomes part of the token. Both spaces stay
**outside** the generated span.

**Definition line - token in column 0, one space, then the text:**

```text
¹ the reader sees an already committed version
```

| Position              | Generated class | Default look |
| --------------------- | --------------- | ------------ |
| inline                | `p s22`         | purple       |
| definition (column 0) | `g s22`         | green        |

- Only the token is colored, never the explanation text.
- `^^¹^^` or `!!¹!!` with the required spaces is stripped and treated
  exactly like a bare `¹`, so the output is identical either way. Do not add
  emphasis markers around a gloss token yourself.
- An existing `<span class="...">¹</span>` in the input is left alone, so
  re-running the color stage is safe.
- Set `FOOT_ENABLED = False`, or empty both classes, to switch the feature off;
  the tokens then stay plain text.
- **Compound tokens are one token.** A superscript followed by any non-space
  characters is a single token, so forms such as `¹^¹` or `¹ᵛ¹` are colored
  exactly like `¹`. The tool does not interpret them: any meaning (a
  back-reference, a chain) is a convention of your style file, see
  `STYLE`. Keep the surrounding spaces as for any token.

### 2.4 Contexts that are never processed

| Context                           | Behavior                                      |
| --------------------------------- | --------------------------------------------- |
| fenced code (` ``` ` or `~~~~`)   | passed through verbatim, markers stay literal |
| inline code (`` `x` ``)           | protected before any substitution             |
| heading lines (`#` at column 0-3) | skipped by the color stage                    |

Consequence: markers inside a heading are **not** converted. Do not write `^^`
or `!!` in a heading - put the emphasis in the body.

### 2.5 Direction marker

| Marker    | Becomes        | Intended meaning                                                                                                                                                |
| --------- | -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `@@ x @@` | `<bdi>x</bdi>` | isolate a fragment whose first or last character is a neutral (bracket, quote, comma, slash) so it does not jump to the other side inside a right-aligned block |

- One space right after the opening `@@` and right before the closing `@@` is
  **part of the marker** and is removed. `@@version` is not a marker: it is
  reported once per line and left as literal text.
- Open and close on the **same line**, never nested, never inside a fenced code
  block, inline code or heading. The two inner spaces are what make `@@ x @@`
  distinguishable from `@@version`.
- Non-greedy: `@@ a @@ b @@ c @@` produces two `<bdi>` tags, not one.
- A `<bdi>` written by hand with attributes (`dir`, `class`) is neither
  converted nor removed. It is reported as _not mapped_, because `reverse` only
  maps the attribute-less form back.
- Runs **last** in the color stage, after `^^`, `!!` and the gloss tokens, so a
  marker may wrap a colored span: `@@ !!x!! @@`.
- `reverse` maps `<bdi>X</bdi>` back to `@@ X @@`, adding one space on each
  inner side and keeping `X` byte-for-byte, so `forward` -> `reverse` ->
  `forward` is byte-identical.
- Switch: `BIDI_ENABLED` in `md_color_gui.py`, with a checkbox in the GUI.
  `False` leaves every `@@` untouched and silent.

### 2.6 RTL skip guards

Put a closed pair around a whole block that must not receive an automatic RTL
wrapper, for example a table whose layout you want to leave alone:

```markdown
<!-- rtl-off -->

| Function  | Result            |
| --------- | ----------------- |
| GETDATE() | Current timestamp |

<!-- /rtl-off -->
```

- Each guard occupies its own line. Matching is literal and case-sensitive
  after stripping leading and trailing whitespace, not a regular expression.
- The RTL stage copies both guard lines and everything between them unchanged,
  without wrapping the body or checking its HTML tags for automatic closing.
  Comment-shaped guards stay invisible in the render; other custom strings may
  be visible. The default comments also survive `reverse`.
- This is an **RTL-only** bypass. In `forward`, the color stage still runs first;
  color markers inside the pair can still become spans. It does not shield
  content from `reverse`, and it does not force a direction of its own: the
  block inherits the surrounding renderer's direction.
- No nesting: the first matching close ends the region. Keep each pair within
  the same fold body when using it inside a fold. Guards inside a code fence
  stay literal rather than starting a skip region.
- An opening guard without a matching close produces an
  `unclosed RTL skip sentinel` warning. The guard is retained and the following
  content is processed normally; it does **not** skip the rest of the file.
- Configure `RTL_SKIP` at the top of `md_rtl_advance_gui.py` as a list of
  `(open, close)` strings. All listed pairs are active; `[]` disables the feature.
  In the RTL window's collapsed advanced settings, enter
  `open => close, open2 => close2`; an empty field disables it for that run.
  Entries without `=>` or with an empty side are ignored. Avoid commas or `=>`
  inside names entered through that field.
- These guard comments are an allowed exception to the raw-note "no HTML"
  rule. Do not replace them with hand-written direction wrappers.

### 2.7 Space symbol

| Marker | Becomes  | Intended meaning                                                         |
| ------ | -------- | ------------------------------------------------------------------------ |
| `␣`    | `&nbsp;` | a gap that survives rendering, or a gap that does not end a Persian word |

- The character is U+2423 (OPEN BOX), written literally. One symbol is one
  `&nbsp;`.
- The color stage replaces it in the text between HTML tags only: a symbol
  inside a tag attribute is left alone, and one inside `^^...^^` or `!!...!!`
  ends up inside the generated span like the rest of the marked text.
- **Not a word boundary.** The BDI stage splits words at U+0020 only, so
  everything glued to a Persian word, including a run that contains the symbol
  (or the `&nbsp;` it became, since the color stage runs first), counts as
  Persian and is not isolated. `خروجی␣:` is one run owned by the
  Persian side. A normal space is a boundary, so what follows is decided on its
  own: in `خروجی : 42 rows` the word ends at the space, `: 42 rows` needs
  isolation as one unit, and the colon lands on the wrong side.
- **Scope is the seam.** Both facts above matter only when a Latin run follows
  the Persian word. With Persian on both sides (`من : سلام`) the run is Persian
  either way, nothing is isolated, and the normal space is the correct input;
  the symbol there changes nothing except making the gap non-breaking.
- The glue is not limited to a list of allowed characters: a Latin letter, a tag,
  an entity and a bracket all count. What the tool does keep is the Persian
  character range (`ARABIC_RE`) that decides whether a run is owned at all.
- Never processed: fenced code, inline code, heading lines (2.4). In a fence or
  an inline span the raw character reaches the render.
- Not skipped: math and link targets. The color stage converts the symbol there
  too, so the entity ends up inside the formula or the URL.
- Escape: `&#x2423;` prints the symbol itself and is never converted.
- Round trip: `reverse` turns `&nbsp;` back into `␣`, so a hand-written
  `&nbsp;` returns as the symbol.
- Switches: `SPACE_SYMBOL_ENABLED`, `SPACE_SYMBOL` and `SPACE_SYMBOL_HTML` in
  `md_color_gui.py`; `SPACE_SYMBOL_CHAR`, `SPACE_SYMBOL_REPLACEMENT` and
  `GLUED_TO_PERSIAN_TOKENS` in the `WEIGHT_TABLE` block of `md_autobidi.py`.

### 2.8 Neutral at a Persian-Latin seam

A neutral character (`:`, `-`, `(`, `)`, `=`, `/`, quotes) at a Persian-Latin
seam has an owner, and the writer decides it before the tool runs. The tool has
no rule for whose character it is; the one-deletion test and both placements of
`␣` are in `STYLE` ("Where a Persian word ends"). This section records only the
contract the tool implements.

- Runs split at U+0020 only (2.7). A character with no normal space between it
  and a Persian word belongs to that word, so it never becomes a separate
  Latin run. `␣` and `&nbsp;` do not end the word.
- Ownership is not isolation. A separator glued to the Persian side leaves the
  Latin run, but a `<bdi>` appears only when that Latin run has an edge neutral
  of its own: `collected 2 items :␣تعداد` gets no wrapper,
  `-q (quiet) :␣فقط` does.
- A paired closing bracket around Latin inside a unit that starts with a Latin
  letter or digit is safe and gets no wrapper (`V3 -q (quiet)`). An empty pair
  or an unmatched closer is an edge neutral and does (`V3 -q ()`,
  `ISNULL a, b)`).
- With Persian on both sides of the gap (`من : سلام`) there is no seam: the
  normal space is correct and `␣` only makes the gap non-breaking.
- A tag written inside inline code or an HTML comment is literal text. Those
  islands are masked before the scan, so the tag is never read as markup and
  never wrapped a second time.
- Switches: `WEIGHT_TABLE`, `GLUED_TO_PERSIAN_TOKENS` and `ARABIC_RE` in
  `md_autobidi.py`.

---

## 3. Structure the tool depends on

- **Blank lines are the unit.** The RTL stage wraps one blank-line-separated
  group at a time, so a table or a list is never cut in half. Keep a blank line
  before and after every block you want treated as a unit.
- **Headings are ATX only** (`#` to `######`). A setext heading (`===` or `---`
  under a line) is not recognized, and a bare `---` reads as a separator.
- **The first line may be a head line.** Whatever matches `HEAD_PATTERN`
  (default: the stylesheet `<link>`) is kept outside every `<div dir="rtl">`,
  followed by exactly one blank line. An empty `HEAD_PATTERN` means no head
  handling.
- **Smart RTL grouping.** With `SMART_RTL = True` a group is wrapped only if it
  contains a character from `RTL_PATTERN`, or if its first line is a heading
  whose level is selected by `HEADING_LEVELS`. With `SMART_RTL = False` every
  non-empty group is wrapped. `HEADING_LEVELS` accepts `"2-6"`, `"1,3-4"`, and
  inverts with a leading `^` or `-`; parts outside 1-6 are ignored.
- **HTML blocks pass through.** With `HANDLE_HTML = True`, a line starting with
  an HTML tag opens a raw block that is copied unchanged until the tags balance,
  so hand-written HTML in the source survives. The one exception is a
  `<details>` fold while `FOLD_BODY` is on: its body is processed as in 2.2.

---

## 4. What the tool generates - never write it yourself

`<div dir="rtl">`, `<div dir="ltr">`, `<details>`, `<summary>`,
`<span class="...">`, `<bdi>` and the `<link rel="stylesheet">` line are all
output. The reverse stage removes exactly these shapes, so anything you write by
hand in that vocabulary risks being stripped or double-wrapped. Write markers
only.

`reverse` maps classes back with `RULES` (default `h=!!, *=^^`): only the
**first** class of a span counts, the first matching prefix wins, and `*` is the
fallback. A custom class starting with `h` comes back as `!!`; anything else
comes back as `^^`. If you add your own color classes to the stylesheet, extend
`RULES` so the round trip stays closed.

A class changed by hand in layer 3 is therefore lost on a full reprocess
(`reverse`, then the color stage): it returns as the default class. To keep it,
compare with version control after reprocessing, or save the hand-colored spans
to a temporary list before `reverse` and re-apply only their classes afterwards.
A one-line change can be made directly in layer 3 without reprocessing.

---

## 5. Deliberate choices and known gaps

Each of these is a decision, not a bug. The code carries a comment at the exact
line so anyone can change it in place.

1. **The default fold summary is Persian** (`DEFAULT_SUMMARY` in
   `md_color_gui.py` and `md_reverse_gui.py`). A fold block with no title
   renders that label for every user. Change it in both files and keep them
   equal, or `reverse` stops recognizing a bare `^!`.
2. **Fold content starts left-to-right.** The generated `<div dir="ltr">`
   inside `<details>` is the direction baseline, so English text and code in a
   fold stay left-to-right. RTL prose is not affected: with `FOLD_BODY` on, the
   RTL stage wraps each RTL group inside the fold in its own `<div dir="rtl">`,
   and `reverse` removes those wrappers again.
3. **An empty `CSS_HREF` still emits `<link rel="stylesheet" href="">`** instead
   of meaning "no stylesheet". Set it to a real path, or delete the line after
   running.
4. **The unclosed-tag scan only tracks ` ``` ` fences**, not `~~~~`. A line
   that looks like an HTML tag inside a tilde fence can be reported as unclosed.
   The color and reverse stages handle both fence styles correctly.
5. **A stray `!^` with no opening marker** switches the rest of the file into raw
   mode until the next `!^`.
6. **`warned=` in the summary counts files, not warnings.** A file with three
   rejected lines still reports `warned=1`. Every rejection is printed on its own
   line with its number and reason, and grepping the log for `Line ` finds them
   all. The summary string is asserted by `tests/test_md_batch.py` and means the same
   thing for every stage, so the detail stays in the log and the count stays a
   count of files to look at.

---

## 6. Failure behavior

Nothing is healed silently. Check the warnings in the log as well as the
output: an unclosed RTL skip guard remains an invisible comment, so its warning
is the signal to repair the pair.

| Situation                               | Result                                                                                      |
| --------------------------------------- | ------------------------------------------------------------------------------------------- |
| odd `^^` or `!!` on a line              | line left unchanged + warning with the line number                                          |
| unclosed, nested or empty `@@` pair     | line left unchanged + warning with the line number                                          |
| `@@` pair containing a `\|`             | line left unchanged + warning; it would cross a table cell                                  |
| `@@` with no inner space                | reported once per line, left as literal text                                                |
| unclosed HTML tag                       | an **empty** closing tag written right after the open one + warning                         |
| unclosed `^!` block                     | warning, file still written                                                                 |
| unclosed RTL skip guard                 | guard retained + `unclosed RTL skip sentinel` warning; following content processed normally |
| invalid `RTL_PATTERN` or `HEAD_PATTERN` | warning, falls back to the default, run continues                                           |
| file already processed                  | `Already fixed. Nothing to do.` and no write                                                |

The empty-tag marker is intentional: searching the output for
`<div[^>]*>\s*\n</div>` finds every place the tool had to compensate, which is
where to look first when a note renders wrong.

---

## 7. Adapting the spec to another language

The scripts apply grammar, not language. To reuse them for another writing
system:

| Goal                                       | Change                                                                                                                                                         |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| a different script counts as right-to-left | `RTL_PATTERN` in `md_rtl_advance_gui.py` (also a GUI field). Keep LTR scripts out - including them wraps Latin or CJK text in an RTL div and breaks the layout |
| notes are fully left-to-right              | leave `SMART_RTL = True` and point `RTL_PATTERN` at a range your text never contains, or run the color stage only and skip RTL                                 |
| different fold markers                     | `FOLD_OPEN` and `FOLD_CLOSE` (GUI fields), plus `DETAILS_OPEN_RE` and `DETAILS_CLOSE` in `md_color_gui.py`                                                     |
| different gloss alphabet                   | `FOOT_OPEN` in both `md_color_gui.py` and `md_reverse_gui.py`                                                                                                  |
| a different space symbol                   | `SPACE_SYMBOL` and `SPACE_SYMBOL_HTML` in `md_color_gui.py`, plus `SPACE_SYMBOL_CHAR` and `SPACE_SYMBOL_REPLACEMENT` in `md_autobidi.py`                       |
| different colors                           | `md.css`, plus `RULES` in `md_reverse_gui.py` so the round trip still closes                                                                                   |
| different head line                        | `HEAD_PATTERN`                                                                                                                                                 |
| your own summary text                      | `DEFAULT_SUMMARY` in both files, kept equal                                                                                                                    |
| section vocabulary, caps, table rules      | your style file - see `STYLE` for the shape of one                                                                                                             |

---

## See also

- `README` - install, quick start, measured token savings
- `BATCH` - compact CLI and API reference for AI agents
- `STYLE` - one complete example style built on this spec
