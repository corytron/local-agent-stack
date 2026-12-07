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
  line where possible. Placeholders are in angle brackets and explained: `<truenas-ip>`.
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
- **No commands for one-line UI fields** (R3). A value the reader would paste into a single-line
  field of a web UI (a TrueNAS Init/Shutdown command, a cron job command, any field that strips
  or changes a pasted newline) is never printed for copying. Give a shell command that sets the
  field through the TrueNAS API (`midclt call <namespace>.create|update ...`), building the value
  so that it copies exactly at any line break (for example a Python here-document that
  concatenates short string literals, one per line), or point the field at a script file. The
  resulting value may be shown as a `text` block for checking, with a sentence saying it is not
  for copying.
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
  rejects them.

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
