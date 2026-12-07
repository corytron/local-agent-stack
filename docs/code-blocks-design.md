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

R4. **Listings of files** (`{{ include }}` blocks, and blocks a chapter marks as a listing) may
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
  i=0;until timeout 10 nvidia-smi -L >/dev/null 2>&1||[ $i -ge 60 ];do i=$((i+1));sleep 2;done;{ date;timeout 30 nvidia-smi -pm 1;timeout 30 nvidia-smi -pl W;nvidia-smi --query-gpu=persistence_mode,enforced.power.limit --format=csv,noheader;} 2>&1|tee /var/log/gpu.log|grep "Enabled, W"
  ```

  It waits up to two minutes for the driver, bounds every `nvidia-smi` call, writes what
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
