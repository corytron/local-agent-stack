# Guide authoring contract

The deployment guide is written in Markdown, one file per chapter under `guide/chapters/`, and
rendered by `tools/guide/build.py` into a vendor-style A4 PDF (`build/guide/*.pdf`). The order
of chapters is `guide/guide.yaml`. Every chapter writer follows this file.

## File shape

```
title: <Chapter title>
kind: chapter            (or: appendix)

# <Chapter title>

One or two paragraphs introducing the chapter. The build puts a "Topics:" list of the
chapter's H2 headings under this introduction by itself; do not write one.

## <Topic>              (H2: a topic, listed in Topics and the contents)

### <Task or concept>   (H3: in the contents)

#### Prerequisites      (H4: task-block labels, not in the contents)
#### About this task
#### Steps
#### Results
#### Next steps
```

- The first line block is Python-Markdown `meta`: `title:` and optional `kind: appendix`.
  Appendices are lettered A, B, C in order; chapters numbered 1, 2, 3.
- H2 and H3 headings go in the contents with page numbers. Keep them short (one line).
  Headings must be unique across the whole guide (the build de-duplicates ids, but links break).
- Cross-references: `[Install the NVIDIA driver](#install-the-nvidia-driver)`, the anchor
  being the heading lowercased with spaces as hyphens.

## Voice (match a commercial vendor guide)

- Second person, present tense, imperative steps: "Click **Save**." "Run the following command."
- UI elements in bold, paths with `>`: **Apps** > **Configuration** > **Settings**.
- A task is: optional **Prerequisites**, **About this task** (what and why, one paragraph),
  **Steps** (numbered; each step one action; sub-results as a plain paragraph under the step,
  indented four spaces), **Results** (what the reader should now see), optional **Next steps**.
- Every command the reader types is in a fenced code block, copy-pasteable, one command per
  line where possible, never in inline code (R8). Placeholders are in angle brackets and
  explained: `<truenas-ip>`.
- Verification after every major step: what to run and the exact expected output (or the shape
  of it).
- No marketing, no first person, no "simply", "just", "easy".
- Private data never appears: the server is `192.0.2.10` (`truenas.lab.example.com`), the workstation
  `192.0.2.20` (`c4dev`), the domain `lab.example.com`, the pool `tank`, keys `sk-local-...`.

## Elements

Callouts (indented four spaces under the line):

```
!!! note
    Text.

!!! caution
    Text about possible data loss or hardware damage (rendered bold).

!!! warning
    Text about credential exposure or loss of service (rendered bold).
```

Tables: a paragraph `Table: <Title>` directly above a pipe table; the build numbers tables
across the guide ("Table 7. Port assignments"). Keep tables to 2-5 columns.

Code: fenced blocks with no language tag needed, also inside numbered steps (indent the fence
with the step; the build nests it), or code blocks indented four spaces under the step. The
rules of [Code blocks](#code-blocks) come from `docs/code-blocks-design.md` (#39, a command that broke when copied from
the PDF); the build enforces them.

Figures: `<figure markdown><img src="../figures/x.svg"><figcaption>Figure: ...</figcaption></figure>`
(the build numbers them "Figure N." and resolves `../figures/` to `guide/figures/`)
(only when a diagram genuinely helps; inline SVG under `guide/figures/`).

## Code blocks

- **88 characters per line at most** (R1). Every line of a code block the chapter writes is at
  most 88 characters, counted after removing the block's own indentation. 88 characters fit on
  one printed line at the deepest nesting the guide uses (a code block in a bulleted list inside
  a numbered step; measured: 95 fit there, 91 inside a callout at that depth). The build fails
  before printing on any longer line and names the file, the line and its length. Check your
  files while you write: `python3 tools/guide/build.py --check-lines guide/chapters/<file>.md`
  (no Chromium; with no file it checks every chapter). Lines quoted by `{{ include }}` are
  exempt.
- **Split a long shell command with `\` continuations** (R2), at a space between arguments, each
  continuation line indented four spaces more than the first:

        ~/.local/share/local-agent-stack/deploy-venv/bin/python tools/deploy.py \
            --file ~/.config/local-agent-stack/desired.toml plan --app ai-edge

  Joining the lines gives back the original command. A pipeline may break after `|`, and a list
  after `&&` or `||`, with no backslash. Never break inside a quoted string; if a command cannot
  be split, shorten it: set a variable on the line before, use a here-document, or put the
  logic in a file in `stack/`.
- **Never break inside a quoted string** (R10). A `\` continuation inside double quotes, or a
  newline inside a single-quoted JSON body (`-d '{...}'`), is rewritten, not tolerated: build
  the value in a variable on the lines before, or send the body with a here-document
  (`-d @- <<'EOF'`).
- **No commands for one-line UI fields** (R3). A value the reader would paste into a single-line
  field of a web UI (a TrueNAS Init/Shutdown command, a cron job command, any field that strips
  or changes a pasted newline) is never printed for copying. Give a shell command that sets the
  field through the TrueNAS API (`midclt call <namespace>.create|update ...`), building the value
  so that it copies exactly at any line break (for example a Python here-document that
  concatenates short string literals, one per line), or point the field at a script file. The
  resulting value may be shown for checking in a `check` block (R9).
- **Nothing a reader copies depends on leading indentation** (R7). PDF viewers often drop
  leading spaces when text is copied (the PDF positions the indentation rather than printing
  space characters), so Python with an indented block (`if`, `for`, `def`, `with`, `try`) breaks
  when pasted. In a Python here-document (`python3 - <<'EOF'`, a `.py` file written with `cat`,
  a variable run with `python3 -c "$py"`) or a `python3 -c` argument, write flat Python:
  comprehensions, conditional expressions (`a if c else b`), `assert`, `or` fallbacks, and
  `print(..., sep=...)`; a parenthesised expression may continue over lines, because its
  indentation does not matter. The build fails on a line of such Python that ends in `:` (a
  comment line excepted). A block whose meaning depends on indentation (YAML, Python, a
  Caddyfile) is a listing of a repository file: quote it with `{{ include }}`, name the file
  and its path in the release, and tell the reader to copy it from there, not from the PDF.
- **Blocks for checking** (R9). A block that shows a value to compare against, not to copy (the
  stored Post Init command, an expected output split into pieces), is fenced as ```` ```check ````
  (indented with its step like any fence). The build prints it with a dashed rule and the label
  "For checking, not for copying" above it. Its lines are checked like every other written
  block (R1, R5, R7). There is no other way to mark a block: only `{{ include }}` blocks are
  listings.
- **Inline code never breaks inside a token** (R8). The build keeps every run of non-space
  characters of an inline code span together, so `llama-swap/config.yaml` prints whole. A
  command the reader is meant to run is a code block, never inline code. A token too long for
  its place is a writing problem: `--check-lines` warns on an inline token over 80 characters in
  prose (88 fit at the deepest nesting at inline code's 8.4 pt, less room for text before it)
  and over 50 in a table cell (83 mm at 7.8 pt, under half the text width, so the other
  columns keep room). Move a long command into a code block, and a long path out of a narrow
  table cell into the text below the table. After printing, the build fails on an inline token
  with a `-` or `/` that is not printed whole on one line, and on any code past the right
  margin, naming the chapter, the source line and the page.
- **Shortened output says so** (R11). When an output sample leaves out part of a line or lines,
  the sentence before it says so ("the end of the line is shortened here"); a bare `...` is not
  enough. A prompt the reader types keeps its wording; a long prompt may break over the lines
  of a `text` block instead of being reworded.
- **Listings may wrap, only at spaces** (R4). A file quoted with `{{ include }}` may have lines
  longer than a printed line. The build keeps every run of non-space characters together, so a
  break never falls inside a path, flag or URL, and indents the continuation four columns more
  than the line (a hanging indent), so a wrapped line is visibly not a new one. A single token
  longer than 88 characters (an image digest, a regular expression) is the only thing that may
  break inside; the build lists each one as a warning.
- **The PDF is checked against the source** (R5, R6). After printing, the build extracts the
  PDF's text and fails on any chapter-written code line that is not on one printed line,
  intact, or that gained a character the source does not have (a soft or non-breaking hyphen,
  a zero-width or no-break space). Do not type such characters in code either: the source check
  rejects them. The same check covers inline code (R8, above).

## Self-contained

The guide is the only document the reader needs (CLAUDE.md). If a README, contract, research
note or agent hand-back says something the reader must do, know or check, it goes into a chapter.
Never write "see `stack/web/README.md`" as a substitute for the steps.

Quote repository files with the include macro, on a line by itself (indent it to nest in a step):

```
{{ include stack/web/searxng/settings.yml }}
{{ include stack/inference/compose.yaml lines=120-160 }}
```

The build copies the file (or the line range) into a code block at render time and fails if the
file or range does not exist, so the printed text is always what ships.

## Accuracy

Every version, image tag, flag, environment variable, UI label and port comes from the research
notes in `docs/research/` (which cite their sources) or from a primary source you checked. If
something is not verified, do not write it as fact: say what to check, or leave it out.
The files the guide tells the reader to install live in `stack/` and the guide quotes them;
when the guide and `stack/` disagree, `stack/` wins and the guide is the bug.
