# Code blocks that copy exactly (#39)

Status: contract for the fix of issue #39. Every agent working on it builds against this text.

## The defect

The 1.2 PDF printed the Post Init command of chapter 3 (section "Set persistence mode and the
power limit") across two lines, breaking after the hyphen of `-pm`:

```text
i=0; until nvidia-smi >/dev/null 2>&1 || [ $i -ge 30 ]; do i=$((i+1)); sleep 2; done; nvidia-smi -
pm 1
```

The owner copied it into TrueNAS, the line break became a space, and the stored command read
`nvidia-smi - pm 1`. That fails without a trace (TrueNAS discards a Post Init command's output),
so persistence mode never came on and the power limit was lost when `nvidia-smi -pl` exited.
Nothing in the build noticed.

Two causes: `guide/template/guide.css` lets `pre` wrap (`white-space: pre-wrap;
overflow-wrap: anywhere`), and Chromium's line breaker may break after any hyphen, inside
`nvidia-smi`, `-pm`, `--format=csv`, a URL or a path; and nothing limits how long a code line
may be. 176 lines of chapter code blocks are longer than one printed line today.

## Rules

R1. **No code line wraps in the PDF unless it is a listing of a file.** Every line of a code
block that the chapter writes (not an `{{ include }}`) is at most **88 characters**, counted
after removing the block's own indentation. The build fails (`tools/guide/build.py`, before
printing) on any longer line and names the file, the line and its length. 88 characters fit on
one printed line at the deepest list level the guide uses; the renderer agent verifies this in
the PDF and lowers the number in this file, the check and the guide style if it does not hold.

R2. **A long shell command is split with `\` continuations**, at a space between arguments,
each continuation line indented four more spaces than the first. Joining the lines (deleting
each backslash-newline and the indentation after it) gives back exactly the original command,
apart from runs of spaces collapsing to one where the break was. A pipeline may break after
`|`, a list after `&&` or `||` (no backslash needed there). Never break inside a quoted string;
if a command cannot be split, shorten it (a variable set on a line before, a here-document, a
file in the stack).

R3. **A command meant for a one-line field of a web UI** (a TrueNAS Init/Shutdown command, a
cron job command, any field where a pasted newline is stripped or changes meaning) is never
printed for the reader to copy. Give a shell command that sets the field through the TrueNAS API
instead (`midclt call <namespace>.create|update ...`), building the value in a way that copies
exactly at any line break (for example a Python here-document whose string is concatenated from
short literals, one per line), or point the field at a script file. The guide may still show
the resulting value as a `text` block for checking, marked as not for copying.

R4. **Listings of files** (`{{ include }}` blocks) may
wrap, but only at spaces: the renderer keeps every run of non-space characters together, so a
break can never fall inside a token, and indents the continuation of a wrapped line (a hanging
indent) so a reader can tell a wrapped line from a new one. A single token longer than the line
is the only thing allowed to break inside, and the build lists those as warnings.

R5. **The PDF is checked against the source.** After printing, the build extracts the text of
the PDF (`pdftotext -layout`) and confirms that every line of every chapter-written code block
appears on one printed line, intact. It fails on any code line that the PDF splits or alters,
naming the chapter, the source line and the printed page. This is the check that would have
caught #39.

R6. Commands keep working when copied from the PDF in a desktop PDF viewer: no soft hyphens, no
non-breaking hyphens, no zero-width characters, no ligatures in code (the build already uses a
monospace font without ligatures; the check rejects any non-ASCII character in a code block that
the source does not contain).

## The Post Init section (chapter 3, and every place that refers to it)

The section "Set persistence mode and the power limit" becomes one task that the reader does
from **System** > **Shell**, not by typing into the Init/Shutdown card:

- One shell command creates the task through `midclt call initshutdownscript.create`, or, when a
  task with the description `GPU persistence mode` already exists, updates it with
  `initshutdownscript.update <id>` (so rerunning it, or running it on a box set up from the 1.2
  guide, fixes the stored command). Fields: `type` `COMMAND`, `when` `POSTINIT`, `enabled`
  true, `timeout` 150, `comment` `GPU persistence mode`, `command` below. These are the fields
  `initshutdownscript.query` returns on TrueNAS 25.10.8.
- The stored command, for a limit of W watts (the reader sets W once, at the top; the default
  is the card's own `power.default_limit`, so "no cap" is the same command):

  ```text
  i=0;until timeout 10 nvidia-smi -L||[ $i -ge 60 ];do i=$((i+1));sleep 2;done;{ date;timeout 30 nvidia-smi -pm 1;timeout 30 nvidia-smi -pl W;timeout 30 nvidia-smi --query-gpu=persistence_mode,enforced.power.limit --format=csv,noheader;} 2>&1|tee /var/log/gpu.log|grep "Enabled, W.00 W"
  ```

  It tries the driver up to 60 times, two seconds apart, each try bounded at 10 seconds (the
  wait loop needs no output redirect: TrueNAS discards it), bounds every `nvidia-smi` call, writes what
  happened to `/var/log/gpu.log` (a failed log write does not stop the settings), and exits
  non-zero unless the card ends at persistence `Enabled` and the requested enforced limit, so
  TrueNAS's own failure log records a failure.
- Facts to state, verified in the TrueNAS 25.10.8 middleware source: the NVIDIA driver is loaded
  before Post Init runs; the Timeout stops TrueNAS waiting but does not kill the command;
  TrueNAS discards the command's output. Hence the log file.
- Apply now (`sudo nvidia-smi -pm 1`, `sudo nvidia-smi -pl W`) and verify
  (`nvidia-smi --query-gpu=persistence_mode,power.limit,enforced.power.limit --format=csv`).
- Verify the boot path for real: the existing "Restart and verify the GPU and memory settings"
  task reads `/var/log/gpu.log` after the restart, checks that its last line is
  `Enabled, W.00 W`, and checks persistence mode and the limit **before** starting any GPU app
  (a running GPU client keeps the GPU initialized, which hides a missing persistence mode).
- Show the stored value for checking: `sudo midclt call initshutdownscript.query` and what to
  look for.
- The optional "Cap the GPU power limit" task becomes the choice of W inside the one task (show
  how to read the card's default, minimum and maximum first). No section tells the reader to
  append text to the command in the UI.

Every other place that refers to the command follows: troubleshooting rows in chapter 11
(missing/disabled task, `- pm` style damage, read `/var/log/gpu.log`, a GPU app hiding the
problem), the update and restart checks of chapter 10, the uninstall step of chapter 12 (delete
the task, by the UI or by `midclt call initshutdownscript.delete <id>`), and the validation
record of chapter 9. The 1.2 power value in examples stays 280 W; the stored command shows `W`.

## Round 2 (review findings of round 1)

R7. **Code a reader copies never depends on leading indentation.** PDF viewers often drop
leading spaces on copy (Chromium's PDF positions indentation instead of printing space glyphs;
`pdftotext -raw` shows the loss). So no indented Python block statements (`if:`, `for:`, `def:`,
`with:`, `try:`) in here-documents or `python3 -c`: write flat Python (comprehensions,
conditional expressions, `assert`, `or` fallbacks; a parenthesised expression may continue over
lines because its indentation does not matter). A block whose meaning depends on indentation
(YAML, Python, a Caddyfile) is a listing of a repository file: name the file and its path in the
release, and say to copy it from there, not from the PDF. The build fails on a line ending in
`:` inside a Python here-document or `python3 -c` of a chapter-written block.

R8. **Inline code never breaks inside a token either.** The same defect hit inline code in prose
and tables (`llama-` / `swap/config.yaml`, `tools/setup-` / `checks.sh`). Inline code tokens do
not break; a token too long for its place is a writing problem (move a copyable command into a
code block; a path in a narrow table cell goes in the text below the table). The PDF check
covers inline code tokens that contain a hyphen or slash. A command the reader is meant to run
is always a code block, never inline code.

R9. A block shown only for checking is fenced as ```` ```check ```` and the renderer prints it
with a visible "For checking, not for copying" label. The contract's "blocks a chapter marks as
a listing" is dropped: only includes are listings.

R10. Breaks inside quoted strings (R2) are fixed, not tolerated: a `\` continuation inside
double quotes or a newline inside a single-quoted JSON body is rewritten (a here-document, a
variable built on lines before).

R11. Shortened output samples say they are shortened (as chapter 3 does: "the end of the line is
shortened here"). Prompts the reader types keep their wording; a long prompt may break over
lines of a `text` block.

Post Init script, round 2:
- Which task it updates: the task whose description is exactly `GPU persistence mode`; else
  POSTINIT COMMAND tasks whose command contains `nvidia` (a 1.2-guide task, possibly damaged,
  e.g. `nvidia- smi`); with several matches, update the first by id and list the others for the
  reader to delete; never touch a task of another `when` or type. Chapter 12 uses the same rule.
- W is checked against the card's `power.min_limit` and `power.max_limit` (read with
  `nvidia-smi`) before anything is written.
- The stored command is the one above (timeout on the final query; `grep "Enabled, W.00 W"`
  so a failed `-pl` cannot match a prefix; 288 characters for W=280, under the 300 of the
  database column).
- The guide does not promise that any line damage is harmless: it says the block either works
  or fails with a Python or shell error before writing anything, and what to do then.
- Reading the stored value: print the `command` field with a flat Python one-liner (not the
  escaped JSON).
- Every read of `/var/log/gpu.log` uses `sudo`.
- Chapter 11's log row: describe what the log really shows when the driver never answers (the
  error lines of the three calls) and when a call hangs (nothing after the date).

## Round 3 (review findings of round 2)

Post Init script, round 3 (replaces the selection rule of round 2):
- **Exact task:** any task whose description is exactly `GPU persistence mode`, whatever its
  When or Type, is ours: the block updates it with all the fields (type, when, enabled, timeout,
  comment, command), which also repairs a wrong When or Type. Several exact tasks: update the
  lowest id, and print the others (id, When, Type, command) for the reader to delete.
- **Legacy task (a 1.2-guide task under another description):** a POSTINIT COMMAND task whose
  command, with all spaces removed, contains `nvidia-smi-pm1` or `nvidia-smi-pl` (this catches
  `nvidia- smi - pm 1`). Nothing else counts: a reader's own `modprobe nvidia_uvm` or
  `nvidia-smi -c ...` task is never ours. With no exact task, the block updates the lowest-id
  legacy task, printing its old description and command first. With an exact task, legacy
  tasks are printed for the reader to delete, never left unmentioned.
- **W:** ASCII digits only (`re.fullmatch("[0-9]+", w)`), normalised with `str(int(w))`,
  inside the card's limits read as numbers; the message prints the limits as the card reports
  them; an unreadable limit gives the guide's message, not a traceback.
- **Self-check before any write:** the block compares a SHA-256 of the built command (with the
  watts put back to `W`) to a constant printed in the guide, and stops with a clear message on
  a mismatch. A dropped or damaged literal line, or `- ` inserted inside a token, can then
  never reach the database.
- No step says "delete the one with the higher id": the block prints exactly what to delete.
  Step 6's query shows the result of the same rule. Chapter 12 uses the same rule.

R12. **Every Python here-document ends safely.** A reader's copy may leave a trailing space after
the closing `EOF`, which leaves the shell waiting at a `>` prompt. Every Python here-document in
the guide gets the same `EOF = None` last line as the Post Init block, and the guide says once,
in the conventions section where it explains how to copy commands (chapter 1 or wherever the
guide explains conventions), what to do at a `>` prompt.

R10 is enforced by the build: inside a chapter-written block, a newline inside a single-quoted
string, or a backslash-newline inside a double-quoted string, fails `--check-lines` (a small
shell quote scanner; here-document bodies are skipped). Chapter 4's multi-line `sh -c '...'`
scripts become `sh <<'EOF'` here-documents, as chapters 9 to 11 already do.

R8 is tightened: inline code in a table cell is at most 30 characters (a failure, not a
warning, in `--check-lines`); longer paths and URLs go in the text below the table. Every
command the reader is told to run is a code block (the list in the round-2 findings).

## Ownership

| Owner | Files |
|---|---|
| Renderer | `tools/guide/build.py`, `guide/template/guide.css`, `tools/tests/test_guide_*.py` (new), `docs/guide-style.md` |
| Post Init | `guide/chapters/03-truenas.md`, `guide/chapters/11-troubleshooting.md` |
| Lines A | `guide/chapters/04-inference.md`, `05-edge.md`, `06-rag-web.md` |
| Lines B | `guide/chapters/07-workstation.md`, `08-workflow.md`, `09-validation.md`, `10-operations.md` |
| Lines C | `guide/chapters/12-uninstall.md`, `a-backup.md`, `d-internal-ca.md`, and any other chapter not listed above |
| Coordinator | this file, `CHANGELOG.md`, `docs/status.md`, `guide/guide.yaml`, `tools/check.sh` |

The chapter owners apply R1 to R3 to every code block in their files (Lines B and C also update
the Post Init references in chapters 9, 10 and 12) and verify with
`python3 tools/guide/build.py --check-lines <files>` once the renderer has added it, or with
the 88-character rule by hand until then.
