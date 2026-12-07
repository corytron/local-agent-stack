"""Unit tests of the code-block rules of tools/guide/build.py (docs/code-blocks-design.md, #39).

The source check (R1, R6), the span wrapping of code lines (R4) and the check of the printed
text (R5, R6) run on synthetic input; no Chromium is needed. The tests that render Markdown or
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


if __name__ == "__main__":
    unittest.main()
