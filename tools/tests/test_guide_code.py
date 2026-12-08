"""Unit tests of the code-block rules of tools/guide/build.py (docs/code-blocks-design.md, #39).

The source check (R1, R6, R7), the span wrapping of code lines (R4) and of inline code (R8), the
check-block label (R9) and the checks of the printed text (R5, R6, R8) run on synthetic input; no
Chromium or poppler is needed. The tests that render Markdown or
run the command line are skipped where python3-markdown or python3-yaml is missing.
"""

import html
import importlib.util
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
BUILD = TOOLS / "guide" / "build.py"


def load():
    spec = importlib.util.spec_from_file_location("las_guide_build", BUILD)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


build = load()


def have(name):
    return importlib.util.find_spec(name) is not None


def text_of(fragment):
    """The characters a reader gets from rendered HTML: tags removed, entities decoded."""
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def block(lines, kind="code", first=10):
    return {"kind": kind, "line": first, "lines": lines, "linenos": list(range(first, first + len(lines)))}


class TestLocateBlocks(unittest.TestCase):
    RAW = textwrap.dedent(
        """\
        title: T

        1. Run:

                echo one
                echo two

        2. The file:

            {{ include pyproject.toml lines=4-4 }}

        3. Then:

                cat <<'EOF'
                a


                b
                EOF
        """
    )

    def test_written_include_and_collapsed_blank_lines(self):
        rendered = [["echo one", "echo two"], ["[tool.ruff]"], ["cat <<'EOF'", "a", "", "b", "EOF"]]
        got = build.locate_blocks(self.RAW, rendered)
        self.assertEqual([b["kind"] for b in got], ["code", "include", "code"])
        self.assertEqual(got[0]["linenos"], [5, 6])
        self.assertEqual(got[1]["line"], 10)
        # Markdown printed one blank line for two; the lines after it keep their own numbers
        self.assertEqual(got[2]["linenos"], [14, 15, 16, 18, 19])

    def test_unknown_block_fails(self):
        with self.assertRaises(ValueError):
            build.locate_blocks(self.RAW, [["echo three"]])


class TestSourceCheck(unittest.TestCase):
    def test_limit_is_inclusive(self):
        ok = "a" * build.LINE_LIMIT
        long = "b " * 44 + "c"  # 89 characters
        problems = build.check_block_lines("guide/chapters/x.md", [block([ok, long])])
        self.assertEqual(len(problems), 1)
        self.assertIn("x.md:11:", problems[0])
        self.assertIn("89 characters", problems[0])

    def test_trailing_spaces_do_not_count(self):
        line = "a" * build.LINE_LIMIT + "   "
        self.assertEqual(build.check_block_lines("x.md", [block([line])]), [])

    def test_include_blocks_are_exempt(self):
        self.assertEqual(build.check_block_lines("x.md", [block(["z" * 200], kind="include")]), [])

    def test_invisible_characters(self):
        problems = build.check_block_lines("x.md", [block(["nvidia-smi ­pm 1", "a b", "ok"])])
        self.assertEqual(len(problems), 2)
        self.assertIn("U+00AD", problems[0])
        self.assertIn("U+00A0", problems[1])


class TestWrapping(unittest.TestCase):
    LINES = [
        "i=0; until nvidia-smi >/dev/null 2>&1 || [ $i -ge 30 ]; do sleep 2; done; nvidia-smi -pm 1",
        "    --format=csv,noheader <file> & \"quoted\"   'x'",
        "",
        "  - /mnt/tank/ai/appdata/caddy/internal-ca.override.yaml",
    ]

    def test_text_is_exactly_the_source(self):
        for line in self.LINES:
            with self.subTest(line=line):
                out, longs = build.wrap_line(line)
                self.assertEqual(text_of(out), line)
                self.assertEqual(longs, [])

    def test_every_token_is_one_unbreakable_span(self):
        out, _ = build.wrap_line(self.LINES[0])
        spans = re.findall(r'<span class="t">(.*?)</span>', out)
        self.assertEqual([html.unescape(s) for s in spans], self.LINES[0].split())
        # nothing but spaces between the token spans
        between = re.sub(r'<span class="t">.*?</span>', "", out[out.index(">") + 1 : -len("</span>")])
        self.assertEqual(between.strip(" "), "")

    def test_hanging_indent_follows_the_line(self):
        out, _ = build.wrap_line("    --format=csv")
        self.assertIn("padding-left:8ch;text-indent:-8ch", out)
        out, _ = build.wrap_line("--format=csv")
        self.assertNotIn("style=", out)

    def test_long_token_may_break_and_is_reported(self):
        token = "sha256:" + "ab" * 50
        out, longs = build.wrap_line("image: " + token)
        self.assertEqual(longs, [token])
        self.assertIn('class="t brk"', out)
        self.assertEqual(text_of(out), "image: " + token)

    def test_block_adds_no_characters(self):
        out, _ = build.code_html(block(self.LINES))
        self.assertTrue(out.startswith('<pre class="code">'))
        rows = re.findall(r'<span class="ln"[^>]*>(.*?)</span>(?=<span class="ln"|</code>)', out)
        self.assertEqual([text_of(r) for r in rows], self.LINES)
        self.assertNotIn("\n", out)
        self.assertTrue(all(ord(c) < 128 for c in text_of(out)))

    def test_listing_and_long_classes(self):
        out, _ = build.code_html(block(["x"] * 30, kind="include"))
        self.assertTrue(out.startswith('<pre class="code listing long">'))


class TestPrintedCheck(unittest.TestCase):
    CMD = ["sudo nvidia-smi -pm 1", "nvidia-smi --query-gpu=persistence_mode --format=csv"]

    def check(self, text, blocks):
        return build.check_printed("guide/chapters/03-truenas.md", 40, text, blocks)

    def test_intact_lines_pass_with_layout_spacing(self):
        text = (
            "Steps\n 1. Run:\n\n       sudo   nvidia-smi -pm 1\n"
            "       nvidia-smi --query-gpu=persistence_mode --format=csv\n"
        )
        self.assertEqual(self.check(text, [block(self.CMD)]), [])

    def test_split_line_fails_with_line_and_page(self):
        text = "x\fRun:\n   sudo nvidia-smi -\n   pm 1\n   nvidia-smi --query-gpu=persistence_mode --format=csv\n"
        problems = self.check(text, [block(self.CMD, first=120)])
        self.assertEqual(len(problems), 1)
        self.assertIn("03-truenas.md:120:", problems[0])
        self.assertIn("page 41", problems[0])

    def test_block_may_cross_a_page_break(self):
        text = (
            "   sudo nvidia-smi -pm 1\n\n   Footer 12\f   Chapter 3\n"
            "   nvidia-smi --query-gpu=persistence_mode --format=csv\n"
        )
        self.assertEqual(self.check(text, [block(self.CMD)]), [])

    def test_inserted_non_ascii_fails(self):
        text = "   sudo nvidia-smi -pm 1\n   nvidia-smi --query-gpu=persistence_mode --format=csv\n"
        problems = self.check(text, [block(self.CMD)])
        self.assertEqual(len(problems), 1)
        self.assertIn("U+00A0", problems[0])

    def test_source_non_ascii_is_allowed(self):
        line = "echo 'café'"
        self.assertEqual(self.check(f"  {line}\n", [block([line])]), [])

    def test_earlier_include_with_the_same_lines_is_skipped(self):
        listing = block(["include:", "  - path: /a/compose.yaml", "services: {}"], kind="include", first=3)
        written = block(["include:", "  - path:", "      - /a/compose.yaml", "services: {}"], first=30)
        text = (
            "  include:\n    - path: /a/compose.yaml\n  services: {}\n\nSteps\n"
            "  include:\n    - path:\n        - /a/compose.yaml\n  services: {}\n"
        )
        self.assertEqual(self.check(text, [listing, written]), [])
        # the written block missing from the page is reported, not matched to the listing
        problems = self.check(text.split("Steps")[0], [listing, written])
        self.assertTrue(any(":31:" in p for p in problems), problems)

    def test_a_far_away_copy_of_one_line_does_not_count(self):
        text = "  sudo nvidia-smi -pm 1\n" + "prose\n" * 20 + "  nvidia-smi --query-gpu=persistence_mode --format=csv\n"
        problems = self.check(text, [block(self.CMD)])
        self.assertEqual(len(problems), 1)


class TestIncludeFence(unittest.TestCase):
    def test_backtick_fence_inside_an_included_file_stays_inside(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "f.md").write_text("Before\n```\ncode\n```\nAfter\n", encoding="utf-8")
            root, build.ROOT = build.ROOT, Path(tmp)
            try:
                out = build.expand_includes("    {{ include f.md }}\n", "x.md")
            finally:
                build.ROOT = root
        lines = out.split("\n")
        self.assertEqual(lines[0], "    ````")
        self.assertEqual(lines[-1], "    ````")
        nested = build.nest_fences(out)
        self.assertIn("        ```", nested.split("\n"))


class TestPythonColons(unittest.TestCase):
    """R7: no Python block statement in a here-document or a python3 -c argument."""

    def bad(self, text):
        return build.python_colon_lines(textwrap.dedent(text).strip("\n").split("\n"))

    def test_heredoc_from_stdin(self):
        got = self.bad(
            """
            W="$W" python3 - <<'EOF'
            import os
            if not os.environ["W"].isdigit():
                raise SystemExit("no")
            # a comment ends with a colon:
            print({"a": 1})
            EOF
            echo done:
            """
        )
        self.assertEqual(got, [2])

    def test_interpreter_forms(self):
        for opener in ["sudo docker exec -i litellm python3 - <<'EOF'", "python3 -I - <<EOF", "python <<-EOF"]:
            with self.subTest(opener=opener):
                self.assertEqual(self.bad(f"{opener}\nfor x in y:\n  print(x)\nEOF\n"), [1])

    def test_pipe_after_the_heredoc(self):
        text = """
            python3 - <<'EOF' |
            for l in [1]:
                print(l)
            EOF
              while read -r a; do
                echo "$a"
              done
            """
        self.assertEqual(self.bad(text), [1])

    def test_data_heredocs_are_not_python(self):
        text = """
            cat <<'EOF' > notes.txt
            Steps:
            EOF
            python3 tools/deploy.py plan <<'EOF'
            key: value
            nested:
              a: 1
            EOF
            curl -d @- https://x/ <<'EOF' | python3 -c "import json, sys; print(1)"
            {"a":
             1}
            EOF
            """
        self.assertEqual(self.bad(text), [])

    def test_python_file_written_by_cat(self):
        self.assertEqual(self.bad("cat > tool.py <<'EOF'\ndef f():\n    pass\nEOF\n"), [1])

    def test_variable_run_by_python_c(self):
        text = """
            py=$(cat <<'EOF'
            import json, sys
            for m in json.load(sys.stdin):
                print(m)
            EOF
            )
            curl -sS https://x/ | python3 -c "$py"
            other=$(cat <<'EOF'
            label:
            EOF
            )
            """
        self.assertEqual(self.bad(text), [2])

    def test_python_c_argument_over_lines(self):
        text = """
            curl -sS https://x/ |
              python3 -c 'import json, sys
            for k in json.load(sys.stdin):
                print(k)'
            python3 -I \\
                -c "import json; d = {'a': 1}; \\
                print(d['a'])"
            python3 -c "if True: print(1)"
            """
        self.assertEqual(self.bad(text), [2])

    def test_flat_python_passes(self):
        text = """
            python3 - <<'EOF'
            import json, os, subprocess
            w = os.environ.get("W", "")
            assert w.isdigit(), "Set W to a whole number of watts first."
            old = [t for t in json.loads("[]")
                   if t.get("comment") == "x"]
            print("Updated" if old else "Created")
            EOF
            """
        self.assertEqual(self.bad(text), [])

    def test_source_check_names_file_and_line(self):
        lines = ["python3 - <<'EOF'", "for x in y:", "    print(x)", "EOF"]
        problems = build.check_block_lines("guide/chapters/x.md", [block(lines, first=40)])
        self.assertEqual(len(problems), 1)
        self.assertIn("x.md:41:", problems[0])
        self.assertIn("R7", problems[0])


class TestCheckBlocks(unittest.TestCase):
    """R9: a ```check block carries a label and is checked like any written block."""

    RAW = textwrap.dedent(
        """\
        1. Look:

            ```check
            i=0;until timeout 10 nvidia-smi -L
            ```

        2. Run:

            ```
            sudo nvidia-smi -pm 1
            ```
        """
    )

    def test_located_as_check(self):
        got = build.locate_blocks(self.RAW, [["i=0;until timeout 10 nvidia-smi -L"], ["sudo nvidia-smi -pm 1"]])
        self.assertEqual([b["kind"] for b in got], ["code", "code"])
        self.assertEqual([b["check"] for b in got], [True, False])

    def test_label_and_text(self):
        out, _ = build.code_html({**block(["a -pm 1"]), "check": True})
        self.assertIn('<pre class="code check">', out)
        self.assertIn(f'<p class="check-label">{build.CHECK_LABEL}</p>', out)
        self.assertEqual(build.CHECK_LABEL, "For checking, not for copying")
        pre = out[out.index("<pre") :]
        self.assertEqual(text_of(pre), "a -pm 1")
        plain, _ = build.code_html(block(["a -pm 1"]))
        self.assertNotIn("check", plain)

    def test_check_block_lines_are_still_checked(self):
        b = {**block(["x" * 100], first=5), "check": True}
        self.assertEqual(len(build.check_block_lines("x.md", [b])), 1)


class TestInlineCode(unittest.TestCase):
    """R8: inline code tokens cannot break; long ones are flagged; the PDF check finds breaks."""

    def test_inline_spans_keep_the_text(self):
        body = (
            "<p>Run <code>sudo rm /mnt/a/llama-swap/config.yaml  b</code> and"
            " <code>a &lt; b\nc</code>.</p><pre><code>keep -pm 1\n</code></pre>"
        )
        out = build.inline_html(body)
        self.assertIn('<code class="inl"><span class="t">sudo</span> <span class="t">rm</span>', out)
        self.assertIn("<pre><code>keep -pm 1\n</code></pre>", out)
        self.assertEqual(text_of(out), "Run sudo rm /mnt/a/llama-swap/config.yaml  b and a < b c.keep -pm 1\n")
        self.assertNotIn('<span class="t"> ', out)

    def test_tokens_from_the_source(self):
        raw = textwrap.dedent(
            """\
            Run `tools/setup-checks.sh` once, then
            `a-b c/d`.

                echo `not-inline`

            | Key | Value |
            |---|---|
            | x | `python3-venv` |
            """
        )
        blocks = [{"kind": "code", "linenos": [4], "lines": ["echo `not-inline`"]}]
        got = build.inline_tokens(raw, blocks)
        self.assertEqual(
            [(t["line"], t["token"], t["cell"]) for t in got],
            [(1, "tools/setup-checks.sh", False), (2, "a-b", False), (2, "c/d", False), (8, "python3-venv", True)],
        )

    def test_long_tokens_warn_by_place(self):
        tokens = [
            {"line": 3, "token": "p" * build.INLINE_LIMIT, "cell": False},
            {"line": 4, "token": "q" * (build.INLINE_LIMIT + 1), "cell": False},
            {"line": 5, "token": "r" * (build.INLINE_CELL_LIMIT + 1), "cell": True},
        ]
        got = build.check_inline_lines("guide/chapters/x.md", tokens)
        self.assertEqual(len(got), 2)
        self.assertIn("x.md:4:", got[0])
        self.assertIn("x.md:5:", got[1])
        self.assertIn("table cell", got[1])


def xml_page(number, runs, width=892):
    """A pdftohtml -xml page: runs are (top, left, text, font) with font 0 Lato and 1 mono."""
    texts = "".join(
        f'<text top="{t}" left="{x}" width="{len(s) * 7}" height="14" font="{f}">{html.escape(s)}</text>\n'
        for t, x, s, f in runs
    )
    return (
        f'<page number="{number}" position="absolute" top="0" left="0" height="1262" width="{width}">\n{texts}</page>\n'
    )


FONTS = (
    '<fontspec id="0" size="13" family="AAAAAA+Lato" color="#000000"/>\n'
    '<fontspec id="1" size="13" family="DAAAAA+LiberationMono" color="#000000"/>\n'
)


def xml_doc(*pages):
    return '<?xml version="1.0"?>\n<pdf2xml>' + FONTS + "".join(pages) + "</pdf2xml>"


class TestInlinePrinted(unittest.TestCase):
    TOKENS = [{"line": 65, "token": "tools/setup-checks.sh", "cell": True}]

    def check(self, xml, tokens=None, code_lines=frozenset()):
        runs = build.mono_runs(xml)
        return build.check_inline_printed("guide/chapters/02-planning.md", runs, tokens or self.TOKENS, set(code_lines))

    def test_mono_runs_join_and_skip_prose(self):
        xml = xml_doc(xml_page(3, [(100, 60, "Run ", 0), (100, 88, "tools/", 1), (100, 130, "setup", 1)]))
        runs = build.mono_runs(xml)
        self.assertEqual([(r["page"], r["text"]) for r in runs], [(3, "tools/setup")])

    def test_intact_token_passes(self):
        xml = xml_doc(xml_page(28, [(600, 60, "Run ", 0), (600, 100, "tools/setup-checks.sh", 1)]))
        self.assertEqual(self.check(xml), [])

    def test_broken_token_fails_with_line_and_page(self):
        xml = xml_doc(
            xml_page(28, [(600, 400, "tools/setup-", 1), (600, 500, "a later column", 0), (617, 400, "checks.sh", 1)])
        )
        problems = self.check(xml)
        self.assertTrue(any("02-planning.md:65:" in p and "page 28" in p for p in problems), problems)

    def test_break_across_a_page(self):
        xml = xml_doc(xml_page(28, [(1180, 300, "/mnt/a/llama-", 1)]), xml_page(29, [(60, 60, "swap/x.yaml", 1)]))
        tokens = [{"line": 9, "token": "/mnt/a/llama-swap/x.yaml", "cell": False}]
        problems = self.check(xml, tokens)
        self.assertTrue(any(":9:" in p and "breaks after" in p and "page 28" in p for p in problems), problems)

    def test_missing_token_fails(self):
        xml = xml_doc(xml_page(28, [(600, 60, "something-else", 1)]))
        problems = self.check(xml)
        self.assertEqual(len(problems), 1)
        self.assertIn("not printed intact", problems[0])

    def test_code_block_lines_are_not_inline(self):
        xml = xml_doc(
            xml_page(
                28,
                [(600, 60, "echo tools/setup-", 1), (617, 60, "checks.sh", 1), (700, 60, "tools/setup-checks.sh", 1)],
            )
        )
        self.assertEqual(self.check(xml, code_lines={"echo tools/setup-", "checks.sh"}), [])

    def test_a_different_word_on_the_next_line_is_not_a_break(self):
        xml = xml_doc(
            xml_page(
                28,
                [
                    (600, 100, "Run ", 0),
                    (600, 400, "nvidia-smi -", 1),
                    (617, 60, "sudo midclt call", 1),
                    (617, 300, "x", 0),
                ],
            )
        )
        tokens = [{"line": 7, "token": "-s", "cell": False}, {"line": 8, "token": "nvidia-smi", "cell": False}]
        self.assertEqual(self.check(xml, tokens), [])

    def test_two_spans_meeting_at_a_line_end_are_not_a_break(self):
        xml = xml_doc(
            xml_page(
                254,
                [(600, 400, "stack/", 1), (617, 400, "web", 1), (617, 430, "or edge", 0), (700, 60, "stack/web", 1)],
            )
        )
        one = [{"line": 122, "token": "stack/web", "cell": False}]
        both = [*one, {"line": 120, "token": "stack/", "cell": False}, {"line": 122, "token": "web", "cell": False}]
        runs = build.mono_runs(xml)
        self.assertEqual(build.check_inline_printed("x.md", runs, both, set()), [])
        self.assertEqual(len(build.check_inline_printed("x.md", runs, one, set())), 1)

    def test_wrapped_listing_line_is_not_inline_code(self):
        line = "    image: ghcr.io/corytron/local-agent-stack-caddy:2.11.9@sha256:" + "ab" * 32
        xml = xml_doc(
            xml_page(
                92,
                [
                    (590, 67, "image: ghcr.io/corytron/local-agent-stack-", 1),
                    (607, 95, line.split("stack-")[1], 1),
                    (700, 60, "ghcr.io/corytron/local-agent-stack-caddy", 1),
                    (700, 400, "is the image", 0),
                ],
            )
        )
        tokens = [{"line": 3, "token": "ghcr.io/corytron/local-agent-stack-caddy", "cell": False}]
        self.assertEqual(self.check(xml, tokens, code_lines={build.norm(line)}), [])

    def test_trailing_space_does_not_count_at_the_margin(self):
        # 25 characters of 7 units from 680 end at 855; without the 4 trailing spaces, at 827
        xml = xml_doc(xml_page(28, [(600, 680, "tools/setup-checks.sh" + " " * 4, 1)]))
        runs = build.mono_runs(xml)
        self.assertLess(runs[0]["right"], runs[0]["edge"])
        self.assertEqual(self.check(xml), [])

    def test_past_the_margin_fails(self):
        xml = xml_doc(xml_page(28, [(600, 700, "tools/setup-checks.sh", 1)]))  # ends at 847, margin 832
        problems = self.check(xml)
        self.assertEqual(len(problems), 1)
        self.assertIn("02-planning.md:65: code runs past the right margin on page 28", problems[0])


@unittest.skipUnless(have("markdown") and have("yaml"), "python3-markdown and python3-yaml are not installed")
class TestRenderAndCommandLine(unittest.TestCase):
    CHAPTER = textwrap.dedent(
        """\
        title: Test

        # Test

        ## Topic

        1. Run the following command:

                sudo nvidia-smi -pm 1 && echo "a < b"

        2. A fenced block:

            ```
            {long}
            ```

        3. A listing:

            {{{{ include pyproject.toml }}}}
        """
    )

    def write(self, tmp, long):
        path = Path(tmp, "x.md")
        path.write_text(self.CHAPTER.format(long=long), encoding="utf-8")
        return path

    def test_render_marks_blocks_and_finds_long_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            ch = build.render_chapter(str(self.write(tmp, "x " * 50)))
        self.assertEqual([b["kind"] for b in ch["code"]], ["code", "code", "include"])
        self.assertEqual(ch["code"][0]["linenos"], [9])
        self.assertEqual(ch["code"][1]["linenos"], [14])
        self.assertEqual(len(ch["problems"]), 1)
        self.assertIn("x.md:14:", ch["problems"][0])
        self.assertIn('<pre class="code listing', ch["html"])
        self.assertIn("&quot;a &lt; b&quot;", html.escape(text_of(ch["html"])))
        self.assertIn('sudo nvidia-smi -pm 1 && echo "a < b"', text_of(ch["html"]))

    def test_check_lines_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = subprocess.run(
                [sys.executable, "-I", str(BUILD), "--check-lines", str(self.write(tmp, "y " * 50))],
                capture_output=True,
                text=True,
                check=False,
            )
            good = subprocess.run(
                [sys.executable, "-I", str(BUILD), "--check-lines", str(self.write(tmp, "short"))],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("over the limit of 88", bad.stderr)
        self.assertEqual(good.returncode, 0, good.stderr)

    def test_check_lines_fails_on_python_blocks(self):
        chapter = textwrap.dedent(
            """\
            title: Test

            # Test

            ## Topic

            1. Run:

                    python3 - <<'EOF'
                    for x in [1]:
                        print(x)
                    EOF

            2. Check `tools/setup-checks.sh`:

                ```check
                Enabled, W.00 W
                ```
            """
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "y.md")
            path.write_text(chapter, encoding="utf-8")
            ch = build.render_chapter(str(path))
            run = subprocess.run(
                [sys.executable, "-I", str(BUILD), "--check-lines", str(path)],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("y.md:10: Python line ends in ':'", run.stderr)
        self.assertIn('<code class="inl"><span class="t">tools/setup-checks.sh</span></code>', ch["html"])
        self.assertIn('<pre class="code check">', ch["html"])
        self.assertIn(build.CHECK_LABEL, ch["html"])
        self.assertEqual([t["token"] for t in ch["inline"]], ["tools/setup-checks.sh"])


if __name__ == "__main__":
    unittest.main()
