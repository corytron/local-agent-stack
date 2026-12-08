#!/usr/bin/env python3
"""Render the deployment guide (guide/guide.yaml + guide/chapters/*.md) to build/guide/*.pdf.

Pipeline (docs/guide-style.md is the authoring contract):
  1. Render every chapter's Markdown to HTML in parallel (one process per chapter, JOBS caps).
  2. Assemble one HTML document: cover, notes page, contents, chapters, appendices.
  3. Print it with headless Chromium twice: pass 1 finds the page of every heading from the
     PDF's named destinations (pdfinfo -dests), pass 2 prints the contents with those numbers.
     The contents length does not depend on the numbers, so two passes are exact.
  4. Check code blocks (docs/code-blocks-design.md, #39): before printing, every line of a code
     block that a chapter writes (not an include) is at most LINE_LIMIT characters and free of
     invisible or look-alike characters; after printing, every such line appears intact on one
     line of the PDF's text (pdftotext -layout, one process per chapter). Round 2 adds: no
     Python block statement (a line ending in ':') in a here-document or `python3 -c` (R7);
     inline code tokens that cannot break, printed intact and inside the margin (R8, checked
     with pdftohtml -xml); a ```check block printed with a "For checking, not for copying"
     label (R9).

Usage: tools/guide/build.py [--html-only] [--out build/guide]
       tools/guide/build.py --check-lines [chapter.md ...]   (source check only, no Chromium)
Env:   CHROME=<chromium binary>  JOBS=<max processes>
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import html
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "guide"
TEMPLATE = GUIDE / "template"

EXTENSIONS = ["tables", "fenced_code", "admonition", "attr_list", "md_in_html", "sane_lists", "meta", "toc"]
EXT_CONFIG = {"toc": {"permalink": False, "toc_depth": "2-3"}}

# Longest code line a chapter may write (R1). It fits on one printed line at the deepest list
# nesting the guide uses, at the pre font size of guide/template/guide.css.
LINE_LIMIT = 88
# Characters that change what a pasted command does while looking like nothing or like ASCII (R6).
INVISIBLE = {
	"\u00a0": "no-break space", "\u00ad": "soft hyphen", "\u2010": "hyphen", "\u2011": "non-breaking hyphen",
	"\u200b": "zero-width space", "\u200c": "zero-width non-joiner", "\u200d": "zero-width joiner",
	"\u2060": "word joiner", "\ufeff": "zero-width no-break space",
}
PRE = re.compile(r"<pre><code(?: [^>]*)?>(.*?)</code></pre>", re.S)
# A rendered code block or an inline code span (R8: inline code is everything that is not a block).
PRE_OR_CODE = re.compile(r"(<pre><code(?: [^>]*)?>.*?</code></pre>)|<code>(.*?)</code>", re.S)
# Longest inline code token (R8) that fits its place: in prose 80 characters (at the 8.4 pt of
# inline code, 88 fit at the deepest list nesting, less a margin for the text before it on the
# line), in a table cell 50 (at 7.8 pt, 50 characters take 83 mm, under half the 182 mm text
# width, leaving room for the other columns of a 2-5 column table). Over either, --check-lines
# warns; the PDF check fails on any code that really runs past the margin.
INLINE_LIMIT = 80
INLINE_CELL_LIMIT = 50
# The label of a block shown only for checking (R9).
CHECK_LABEL = "For checking, not for copying"
CHECK_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*check\s*$")


def slug_unique(seen: set[str], base: str) -> str:
	s, n = base, 2
	while s in seen:
		s, n = f"{base}-{n}", n + 1
	seen.add(s)
	return s


def nest_fences(text: str) -> str:
	"""Turn indented ``` fences (code inside a list item) into indented code blocks.

	Python-Markdown's fenced_code extension only recognises fences at column 0, so a fence under a
	numbered step would render as inline code. An indented code block (fence indent + 4 spaces)
	is what Markdown nests inside list items.
	"""
	out, lines, i = [], text.split("\n"), 0
	while i < len(lines):
		m = re.match(r"^( +)(`{3,}|~{3,})[^`]*$", lines[i])
		if not m:
			out.append(lines[i])
			i += 1
			continue
		indent, fence = m.group(1), m.group(2)
		j = i + 1
		while j < len(lines) and lines[j].strip() != fence:
			j += 1
		body = lines[i + 1:j]
		if out and out[-1].strip():
			out.append("")
		pad = indent + "    "
		out.extend(pad + (b[len(indent):] if b.startswith(indent) else b.lstrip()) if b.strip() else "" for b in body)
		out.append("")
		i = j + 1
	return "\n".join(out)


INCLUDE = re.compile(r"^( *)\{\{\s*include\s+(\S+)(?:\s+lines=(\d+)-(\d+))?\s*\}\}\s*$", re.M)


def included(m: re.Match, path: str) -> list[str]:
	"""The lines an include macro (an INCLUDE match) quotes; a missing file or range fails."""
	rel = m.group(2)
	src = ROOT / rel
	if not src.is_file():
		raise SystemExit(f"{path}: include of missing file {rel}")
	lines = src.read_text(encoding="utf-8").rstrip("\n").split("\n")
	if m.group(3):
		a, b = int(m.group(3)), int(m.group(4))
		if not 1 <= a <= b <= len(lines):
			raise SystemExit(f"{path}: include {rel} lines={a}-{b} out of range (1-{len(lines)})")
		lines = lines[a - 1:b]
	return lines


def expand_includes(text: str, path: str) -> str:
	"""Replace `{{ include <repo-relative path> [lines=A-B] }}` with a fenced copy of that file.

	The guide quotes stack/ and clients/ files this way, so the printed text is always the file
	that ships (docs/guide-style.md). A missing file or line range fails the build.
	"""
	def repl(m: re.Match) -> str:
		indent, lines = m.group(1), included(m, path)
		body = "\n".join(indent + ln if ln else "" for ln in lines)
		# a fence longer than any backtick run in the file, so a ``` line inside cannot close it
		fence = "`" * max(3, 1 + max((len(r) for r in re.findall(r"`+", body)), default=0))
		return f"{indent}{fence}\n{body}\n{indent}{fence}"
	return INCLUDE.sub(repl, text)


def rel(path: str | Path) -> str:
	p = Path(path).resolve()
	return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(path)


def locate_blocks(raw: str, blocks: list[list[str]]) -> list[dict]:
	"""Find where each rendered code block comes from in the chapter's source, in document order.

	Returns one {"kind": "code" | "include", "line": <1-based source line>, "lines": [...],
	"linenos": [source line of each line]} per block. A chapter-written block is a run of source
	lines that each end with the block's line (after the block's indentation), where Markdown may
	have shortened a run of blank lines; an include block comes from the next `{{ include }}`
	line (its linenos all name that line). Code blocks render in source order, so a cursor that
	only moves forward keeps them apart.
	"""
	src = [ln.rstrip() for ln in raw.expandtabs(4).split("\n")]

	def first_line(lines: list[str]) -> str:
		return next((ln.expandtabs(4).strip() for ln in lines if ln.strip()), "")
	includes = [i for i, ln in enumerate(src) if INCLUDE.match(ln)]

	def written_at(k: int, lines: list[str]) -> list[int] | None:
		nos, i = [], k
		for j, code in enumerate(lines):
			c = code.rstrip()
			if i >= len(src):
				return None
			if not c:
				if src[i]:
					return None
				nos.append(i + 1)
				i += 1
				# a run of blank code lines may stand for a longer run in the source
				last_blank = j + 1 == len(lines) or lines[j + 1].strip()
				while last_blank and i < len(src) and not src[i]:
					i += 1
				continue
			r = src[i]
			if not (r.endswith(c) and not r[: len(r) - len(c)].strip()):
				return None
			nos.append(i + 1)
			i += 1
		return nos

	out, cursor = [], 0
	for n, lines in enumerate(blocks):
		nxt = next((i for i in includes if i >= cursor), len(src))
		nos = None
		for k in range(cursor, nxt):
			nos = written_at(k, lines)
			if nos:
				break
		if nos:
			# a block fenced as ```check (R9): the line before its first line is that fence
			check = nos[0] >= 2 and bool(CHECK_FENCE.match(src[nos[0] - 2]))
			out.append({"kind": "code", "line": nos[0], "lines": lines, "linenos": nos, "check": check})
			cursor = nos[-1]
		elif nxt < len(src) and first_line(lines) == first_line(included(INCLUDE.match(src[nxt]), "include")):
			out.append({"kind": "include", "line": nxt + 1, "lines": lines, "linenos": [nxt + 1] * len(lines)})
			cursor = nxt + 1
		else:
			raise ValueError(f"code block {n + 1} ({lines[0][:40]!r}) not found in the source")
	return out


def wrap_line(line: str) -> tuple[str, list[str]]:
	"""One code line -> (HTML, tokens longer than LINE_LIMIT) for R4.

	Every run of non-space characters goes in a span that cannot break (.t), so a line can wrap
	only at a space, and the line gets a hanging indent of its own indentation plus four columns,
	so a continuation is visibly indented. Only the source characters are emitted, escaped; a
	token longer than LINE_LIMIT is the one thing allowed to break inside (.t.brk).
	"""
	lead = len(line) - len(line.lstrip(" "))
	parts, longs = [], []
	for piece in re.split(r"( +)", line):
		if not piece:
			continue
		if piece[0] == " ":
			parts.append(piece)
			continue
		cls = "t"
		if len(piece) > LINE_LIMIT:
			cls, longs = "t brk", [*longs, piece]
		parts.append(f'<span class="{cls}">{html.escape(piece, quote=False)}</span>')
	style = f' style="padding-left:{lead + 4}ch;text-indent:-{lead + 4}ch"' if lead else ""
	return f'<span class="ln"{style}>{"".join(parts)}</span>', longs


def code_html(block: dict) -> tuple[str, list[str]]:
	"""A located block -> (<pre> HTML, long tokens). Lines are block spans, so no newline is added."""
	rows, longs = [], []
	for line in block["lines"]:
		h, lg = wrap_line(line)
		rows.append(h)
		longs += lg
	check = block.get("check", False)
	cls = (["code"] + (["listing"] if block["kind"] == "include" else []) + (["check"] if check else [])
		+ (["long"] if len(block["lines"]) > 25 else []))
	pre = f'<pre class="{" ".join(cls)}"><code>{"".join(rows)}</code></pre>'
	if check:
		pre = f'<div class="checkblock"><p class="check-label">{CHECK_LABEL}</p>{pre}</div>'
	return pre, longs


# R7: where a block runs Python. A here-document is Python when the line that opens it runs an
# interpreter that reads its program from standard input (`python3 - <<'EOF'`, `python3 <<EOF`,
# options allowed), writes a .py file (`cat > x.py <<EOF`), or stores it in a variable that a
# later `python3 -c "$var"` runs (`py=$(cat <<'EOF'`).
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_][\w.-]*)\1")
PY_STDIN = re.compile(r"\bpython[0-9.]*(?:\s+-[A-Za-z]+)*\s+(?:-(?=\s|$)|<<)")
PY_FILE = re.compile(r"(?:>|\btee\s+(?:-a\s+)?)\s*\S+\.py\b[^<]*<<")
VAR_HEREDOC = re.compile(r"\b([A-Za-z_]\w*)=\$\(\s*cat\s+<<")
PY_C = re.compile(r"\bpython[0-9.]*(?:(?:\s|\\\n)+-[A-Za-z]+)*?(?:\s|\\\n)+-c(?:\s|\\\n)+")
VAR_REF = re.compile(r"^\$\{?([A-Za-z_]\w*)\}?$")


def python_colon_lines(lines: list[str]) -> list[int]:
	"""R7: indexes of the lines of a code block that end a Python line with ':'.

	A ':' at the end of a Python line opens an indented block (`if`, `for`, `def`, `with`, `try`),
	whose meaning a PDF viewer's copy can destroy by dropping the leading spaces. Checked are the
	body lines of a Python here-document and every line of a `python3 -c` argument that another
	line of the argument follows; comment lines are skipped.
	"""
	text = "\n".join(lines)
	starts = [0]
	for ln in lines:
		starts.append(starts[-1] + len(ln) + 1)

	def line_of(pos: int) -> int:
		return next(i for i in range(len(lines)) if starts[i + 1] > pos)

	def colon(seg: str) -> bool:
		s = seg.rstrip()
		return s.endswith(":") and not s.lstrip().startswith("#")

	bad: set[int] = set()
	py_vars: set[str] = set()
	# `python3 -c` arguments: scan the quoted argument across lines
	for m in PY_C.finditer(text):
		i, q = m.end(), text[m.end():m.end() + 1]
		if q not in ("'", '"'):
			ref = VAR_REF.match(re.split(r"[\s;|&)]", text[i:], maxsplit=1)[0])
			if ref:
				py_vars.add(ref.group(1))
			continue
		j, arg = i + 1, []
		while j < len(text) and text[j] != q:
			if q == '"' and text[j] == "\\" and j + 1 < len(text):
				arg.append(text[j:j + 2])
				j += 2
				continue
			arg.append(text[j])
			j += 1
		body = "".join(arg)
		ref = VAR_REF.match(body)
		if ref:
			py_vars.add(ref.group(1))
			continue
		segs = body.split("\n")
		first = line_of(i + 1)
		for k, seg in enumerate(segs[:-1]):
			if colon(seg):
				bad.add(first + k)
	# here-documents
	k = 0
	while k < len(lines):
		opener = lines[k]
		delims = [d.group(2) for d in HEREDOC.finditer(opener)]
		if not delims:
			k += 1
			continue
		var = VAR_HEREDOC.search(opener)
		is_py = bool(PY_STDIN.search(opener) or PY_FILE.search(opener) or (var and var.group(1) in py_vars))
		k += 1
		for d in delims:
			while k < len(lines) and lines[k].strip() != d:
				if is_py and colon(lines[k]):
					bad.add(k)
				k += 1
			k += 1
	return sorted(bad)


def check_block_lines(path: str, blocks: list[dict]) -> list[str]:
	"""R1, R6 and R7 on the source: every line of a chapter-written block, as file:line: problem."""
	problems = []
	for b in blocks:
		if b["kind"] != "code":
			continue
		for k in python_colon_lines(b["lines"]):
			problems.append(f"{rel(path)}:{b['linenos'][k]}: Python line ends in ':' (an indented block, which a"
				" copy from the PDF can break; R7: write flat Python, or list a repository file)")
		for no, line in zip(b["linenos"], b["lines"], strict=True):
			where = f"{rel(path)}:{no}"
			n = len(line.rstrip())
			if n > LINE_LIMIT:
				problems.append(f"{where}: code line is {n} characters, over the limit of {LINE_LIMIT}")
			for ch, name in INVISIBLE.items():
				if ch in line:
					problems.append(f"{where}: code line contains U+{ord(ch):04X} ({name})")
	return problems


def inline_html(body: str) -> str:
	"""R8: every run of non-space characters of an inline code span in a span that cannot break.

	Code blocks are left alone. A line ending inside a span becomes a space (as Markdown means
	it), and the span keeps its spaces (guide.css: pre-wrap), so the printed text, and a copy of
	it, is exactly the code's characters; nothing is added.
	"""
	def repl(m: re.Match) -> str:
		if m.group(1):
			return m.group(1)
		parts = []
		for piece in re.split(r"(\s+)", m.group(2)):
			if not piece:
				continue
			if piece[0].isspace():
				parts.append(" " * len(piece) if "\n" not in piece else " ")
			else:
				parts.append(f'<span class="t">{piece}</span>')
		return f'<code class="inl">{"".join(parts)}</code>'
	return PRE_OR_CODE.sub(repl, body)


def inline_tokens(raw: str, blocks: list[dict]) -> list[dict]:
	"""The inline code tokens a chapter writes, in order: {"line", "token", "cell"} (R8).

	Read from the source, with the lines of code blocks, fences and includes blanked out first;
	a token is a run of non-space characters inside single backticks, `cell` is true in a table
	row (a line that starts with `|`).
	"""
	src = raw.expandtabs(4).split("\n")
	skip = {no for b in blocks for no in b["linenos"]}
	keep = ["" if (n + 1 in skip or CHECK_FENCE.match(ln) or re.match(r"^\s*(`{3,}|~{3,})", ln)
		or INCLUDE.match(ln)) else ln for n, ln in enumerate(src)]
	text = "\n".join(keep)
	out = []
	for m in re.finditer(r"(?<!`)`([^`]+)`(?!`)", text):
		for t in re.finditer(r"\S+", m.group(1)):
			at = m.start(1) + t.start()
			no = text.count("\n", 0, at)
			out.append({"line": no + 1, "token": t.group(0), "cell": keep[no].lstrip().startswith("|")})
	return out


def check_inline_lines(path: str, tokens: list[dict]) -> list[str]:
	"""R8 on the source: inline code tokens too long for their place, as warnings."""
	out = []
	for t in tokens:
		limit, place = (INLINE_CELL_LIMIT, "a table cell") if t["cell"] else (INLINE_LIMIT, "prose")
		if len(t["token"]) > limit:
			out.append(f"{rel(path)}:{t['line']}: inline code token of {len(t['token'])} characters in {place}"
				f" (limit {limit}) may not fit its place: {t['token'][:60]}")
	return out


def code_blocks(path: str, body: str) -> tuple[str, list[dict]]:
	"""Rendered chapter HTML -> (HTML with R4 code blocks, located blocks)."""
	raw = Path(path).read_text(encoding="utf-8")
	found = [html.unescape(m).rstrip("\n").split("\n") for m in PRE.findall(body)]
	try:
		blocks = locate_blocks(raw, found)
	except ValueError as e:
		raise SystemExit(f"{rel(path)}: {e}") from None
	for b in blocks:
		b["html"], b["long_tokens"] = code_html(b)
	it = iter(blocks)
	return PRE.sub(lambda _m: next(it)["html"], body), blocks


def render_chapter(path: str) -> dict:
	"""Markdown -> {title, kind, html, headings[(level, id, text)], blocks, problems, warnings}.

	Runs in a worker process.
	"""
	import markdown

	text = nest_fences(expand_includes(Path(path).read_text(encoding="utf-8"), path))
	md = markdown.Markdown(extensions=EXTENSIONS, extension_configs=EXT_CONFIG)
	body, blocks = code_blocks(path, inline_html(md.convert(text)))
	problems = check_block_lines(path, blocks)
	inline = inline_tokens(Path(path).read_text(encoding="utf-8"), blocks)
	warnings = [f"{rel(path)}:{b['line']}: token of {len(t)} characters may break inside: {t[:60]}"
		for b in blocks for t in b["long_tokens"]] + check_inline_lines(path, inline)
	meta = {k: " ".join(v) for k, v in md.Meta.items()}
	title = meta.get("title")
	m = re.search(r"<h1[^>]*>(.*?)</h1>\s*", body, re.S)
	if m:
		title = title or re.sub(r"<[^>]+>", "", m.group(1)).strip()
		body = body[: m.start()] + body[m.end():]
	if not title:
		raise SystemExit(f"{path}: no title (meta 'title:' or a '# ' heading)")
	# intro = everything before the first h2: goes above the Topics list, as the vendor guide does
	m2 = re.search(r"<h2[\s>]", body)
	intro, rest = (body[: m2.start()], body[m2.start():]) if m2 else (body, "")
	headings = [(int(l), i, re.sub(r"<[^>]+>", "", t).strip())
		for l, i, t in re.findall(r'<h([23]) id="([^"]+)">(.*?)</h\1>', rest, re.S)]
	return {"path": path, "title": title, "kind": meta.get("kind", "chapter"), "intro": intro,
		"html": rest, "headings": headings, "problems": problems, "warnings": warnings,
		"code": [{k: b[k] for k in ("kind", "linenos", "lines")} for b in blocks],
		"inline": inline}


def number_figures(doc: str) -> str:
	doc = doc.replace('src="../figures/', f'src="{(GUIDE / "figures").as_uri()}/')
	n = 0

	def repl(m: re.Match) -> str:
		nonlocal n
		n += 1
		return f"<figcaption>Figure {n}. {m.group(1)}</figcaption>"
	return re.sub(r"<figcaption>\s*Figure:\s*(.*?)</figcaption>", repl, doc, flags=re.S)


def number_tables(doc: str) -> str:
	n = 0

	def repl(m: re.Match) -> str:
		nonlocal n
		n += 1
		return f'<p class="table-caption">Table {n}. {m.group(1)}</p>\n<table'
	return re.sub(r"<p>Table:\s*(.*?)</p>\s*<table", repl, doc, flags=re.S)


def build_html(cfg: dict, chapters: list[dict], pages: dict[str, int] | None) -> str:
	seen: set[str] = set()
	css_pages, body_parts, toc_rows = [], [], []
	ch_no, app_no = 0, 0
	for i, ch in enumerate(chapters):
		if ch["kind"] == "appendix":
			label = chr(ord("A") + app_no)
			app_no += 1
			toc_label = f"Appendix {label}: {ch['title']}"
		else:
			ch_no += 1
			label = str(ch_no)
			toc_label = f"Chapter {label}: {ch['title']}"
		cid = slug_unique(seen, f"ch-{label.lower()}")
		ch["cid"], ch["label"] = cid, toc_label
		# make heading ids unique across the whole document
		body = ch["html"]
		heads = []
		for lvl, hid, text in ch["headings"]:
			uid = slug_unique(seen, hid)
			if uid != hid:
				body = body.replace(f'id="{hid}"', f'id="{uid}"', 1)
			heads.append((lvl, uid, text))
		# H4/H5 task labels ("Steps", "Prerequisites") repeat in every task: make their ids unique too
		body = re.sub(r'<h([45]) id="([^"]+)">', lambda m: f'<h{m.group(1)} id="{slug_unique(seen, m.group(2))}">', body)
		page = f"c{i}"
		title_css = ch["title"].replace("\\", "\\\\").replace('"', '\\"')
		css_pages.append(
			f'@page {page}:left {{ @bottom-left {{ content: counter(page) "\\2003\\2003 {title_css}"; padding-left: 14mm; }} }}\n'
			f'@page {page}:right {{ @bottom-right {{ content: "{title_css}\\2003\\2003 " counter(page); padding-right: 14mm; }} }}')
		topics = "".join(f'<li><a href="#{h[1]}">{html.escape(h[2])}</a></li>' for h in heads if h[0] == 2)
		topics_html = f'<div class="topics"><h4>Topics:</h4><ul>{topics}</ul></div>' if topics else ""
		tab_cls = "tab appendix" if ch["kind"] == "appendix" else "tab"
		body_parts.append(
			f'<section class="chapter" style="page: {page}">'
			f'<div class="opener"><div class="{tab_cls}">{label}</div>'
			f'<h1 id="{cid}">{html.escape(ch["title"])}</h1></div>'
			f'{ch["intro"]}{topics_html}{body}</section>')

		def pg(anchor: str) -> str:
			return str(pages.get(anchor, "")) if pages else "0"
		toc_rows.append(f'<li class="lvl1"><a class="row" href="#{cid}"><span class="label">{html.escape(toc_label)}</span>'
			f'<span class="dots"></span><span class="pg">{pg(cid)}</span></a></li>')
		for lvl, uid, text in heads:
			toc_rows.append(f'<li class="lvl{lvl}"><a class="row" href="#{uid}"><span class="label">{html.escape(text)}</span>'
				f'<span class="dots"></span><span class="pg">{pg(uid)}</span></a></li>')

	css_pages.append('@page toc:left { @bottom-left { content: counter(page) "\\2003\\2003 Contents"; padding-left: 14mm; } }\n'
		'@page toc:right { @bottom-right { content: "Contents\\2003\\2003 " counter(page); padding-right: 14mm; } }')
	css = (TEMPLATE / "guide.css").read_text(encoding="utf-8")
	esc = html.escape
	notes = (
		'<div class="admonition note"><p class="admonition-title">Note</p><p>A NOTE indicates important information that helps you make better use of the stack.</p></div>'
		'<div class="admonition caution"><p class="admonition-title">Caution</p><p>A CAUTION indicates either potential damage to hardware or loss of data and tells you how to avoid the problem.</p></div>'
		'<div class="admonition warning"><p class="admonition-title">Warning</p><p>A WARNING indicates a potential for exposure of data or credentials, or loss of service, and tells you how to avoid it.</p></div>')
	doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{esc(cfg['product'])} {esc(cfg['version'])} {esc(cfg['doc'])}</title>
<meta name="author" content="{esc(cfg.get('author', ''))}">
<style>{css}
{chr(10).join(css_pages)}
.toc {{ page: toc; }}
</style></head><body>
<div class="cover"><div class="title-block"><h1>{esc(cfg['product'])} {esc(cfg['version'])}</h1>
<p class="subtitle">{esc(cfg['doc'])}</p></div>
<div class="band"><div class="meta">{esc(cfg['date'])}<br>Rev. {esc(cfg['rev'])}</div>
<div class="wordmark">{cfg['wordmark']}</div></div></div>
<div class="notes-page"><h2>Notes, cautions, and warnings</h2>{notes}
<p class="legal">{esc(cfg.get('legal', ''))}</p></div>
<nav class="toc"><div class="toc-head">Contents</div><ol>{''.join(toc_rows)}</ol></nav>
{''.join(body_parts)}
</body></html>"""
	doc = re.sub(r"<pre>(.*?)</pre>", lambda m: ('<pre class="long">' if m.group(1).count("\n") > 24 else "<pre>") + m.group(1) + "</pre>", doc, flags=re.S)
	return number_figures(number_tables(doc))


def chrome_bin() -> str:
	for c in [os.environ.get("CHROME"), "chromium", "chromium-browser", "google-chrome", "google-chrome-stable"]:
		if c and shutil.which(c):
			return c
	raise SystemExit("no Chromium found; set CHROME")


def print_pdf(src: Path, pdf: Path) -> None:
	cmd = [chrome_bin(), "--headless", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
		"--generate-pdf-document-outline", f"--print-to-pdf={pdf}", src.as_uri()]
	r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
	if r.returncode != 0 or not pdf.exists():
		sys.stderr.write(r.stderr)
		raise SystemExit("Chromium failed to print the guide")


def read_dests(pdf: Path) -> dict[str, int]:
	out = subprocess.run(["pdfinfo", "-dests", str(pdf)], capture_output=True, text=True, check=True).stdout
	pages = {}
	for line in out.splitlines():
		m = re.match(r'\s*(\d+)\s+\[.*\]\s+"(.*)"\s*$', line)
		if m:
			pages[m.group(2)] = int(m.group(1))
	return pages


def norm(s: str) -> str:
	return " ".join(s.split())


# Printed lines allowed between two lines of one block: a page footer and the next page's top.
BLOCK_GAP = 8


def find_block(printed: list[tuple], cursor: int, wants: list[str]) -> list[int | None]:
	"""Where the lines of one block are printed: one index into `printed` (or None) per line.

	Each line after a found one must come within BLOCK_GAP printed lines of it. Every printed line
	equal to the block's first line is a candidate start; the first candidate that places every
	line wins, else the one placing the most (a block whose first line is broken is tried too).
	"""

	def greedy(start: int, items: list[str], prev: int | None) -> list[int | None]:
		hits, pos = [], start
		for want in items:
			stop = len(printed) if prev is None else min(len(printed), prev + 1 + BLOCK_GAP)
			hit = next((i for i in range(pos, stop) if printed[i][2] == want), None)
			hits.append(hit)
			if hit is not None:
				prev, pos = hit, hit + 1
		return hits

	best = [None, *greedy(cursor, wants[1:], None)]
	for c in range(cursor, len(printed)):
		if printed[c][2] != wants[0]:
			continue
		hits = [c, *greedy(c + 1, wants[1:], c)]
		if None not in hits:
			return hits
		if sum(h is not None for h in hits) > sum(h is not None for h in best):
			best = hits
	return best


def check_printed(path: str, first_page: int, text: str, blocks: list[dict]) -> list[str]:
	"""R5 and R6 on the PDF: every chapter-written code line is one printed line, intact.

	`text` is pdftotext -layout output for the chapter's pages (pages separated by form feeds,
	the first being `first_page`); `blocks` are the chapter's code blocks in order, includes too.
	Lines compare with runs of spaces collapsed, since pdftotext rebuilds spaces from glyph
	positions; a non-ASCII character on the printed line that the source line does not contain
	fails too. Include blocks are only located, so that the next block is searched after them;
	their lines may wrap (R4) and are not checked.
	"""
	printed = []
	for n, page in enumerate(text.split("\f")):
		printed += [(first_page + n, ln, norm(ln)) for ln in page.split("\n") if ln.strip()]
	problems, cursor = [], 0
	for b in blocks:
		rows = [(no, line) for no, line in zip(b["linenos"], b["lines"], strict=True) if norm(line)]
		if not rows:
			continue
		hits = find_block(printed, cursor, [norm(line) for _no, line in rows])
		found = [h for h in hits if h is not None]
		if b["kind"] == "code":
			for k, ((no, line), hit) in enumerate(zip(rows, hits, strict=True)):
				where = f"{rel(path)}:{no}"
				if hit is None:
					# the page of the nearest line of the block that was found, else where the search began
					near = [h for h in hits[k:] if h is not None] + [h for h in reversed(hits[:k]) if h is not None]
					at = near[0] if near else min(cursor, len(printed) - 1)
					page = printed[at][0] if printed else first_page
					problems.append(
						f"{where}: code line is not on one printed line, intact (page {page}): {line.strip()[:60]}")
					continue
				page = printed[hit][0]
				extra = sorted({c for c in printed[hit][1] if ord(c) > 127} - set(line))
				if extra:
					names = ", ".join(f"U+{ord(c):04X}" for c in extra)
					problems.append(f"{where}: printed line (page {page}) has characters the source lacks: {names}")
		if found:
			cursor = max(found) + 1
	return problems


FONTSPEC = re.compile(r'<fontspec id="(\d+)"[^>]*family="([^"]*)"')
TEXT_RUN = re.compile(r'<text top="(-?\d+)" left="(-?\d+)" width="(\d+)" height="(\d+)" font="(\d+)">(.*?)</text>', re.S)
PAGE = re.compile(r'<page number="(\d+)"[^>]*width="(\d+)"')
# The text column's side margin (guide.css: body padding 14 mm), in pdftohtml's units, which are
# 1.5 per point at its default zoom. Justified prose ends up to 6 units past it (pdftohtml rounds
# glyph boxes up), so a run fails when it ends SLACK units past, less than one code character (7).
MARGIN_MM, SLACK = 14, 6.5


def mono_runs(xml: str) -> list[dict]:
	"""pdftohtml -xml output -> the runs of text in a monospace font: {page, top, left, right, text,
	edge, prose} (edge: the page's right margin; prose: other text shares the printed line),
	adjacent runs on one line joined. `right` leaves out trailing spaces."""
	fonts = {i: fam for i, fam in FONTSPEC.findall(xml)}
	runs: list[dict] = []
	prose: set[tuple[int, int]] = set()
	for pm in re.finditer(r"<page .*?</page>", xml, re.S):
		h = PAGE.match(pm.group(0))
		page, width = int(h.group(1)), int(h.group(2))
		edge = width - MARGIN_MM / 25.4 * 72 * width / 595.28
		for top, left, w, _h, font, raw in TEXT_RUN.findall(pm.group(0)):
			text = html.unescape(re.sub(r"<[^>]+>", "", raw))
			if "mono" not in fonts.get(font, "").lower():
				if text.strip():
					prose.add((page, int(top)))
				continue
			right = int(left) + int(w) * len(text.rstrip()) / max(1, len(text))
			r = {"page": page, "top": int(top), "left": int(left), "right": right, "text": text, "edge": edge}
			last = runs[-1] if runs else None
			if last and last["page"] == page and abs(last["top"] - r["top"]) <= 2 and 0 <= r["left"] - last["right"] <= 2:
				last["text"] += text
				last["right"] = r["right"]
			else:
				runs.append(r)
	for r in runs:
		r["prose"] = any((r["page"], t) in prose for t in range(r["top"] - 3, r["top"] + 4))
	return runs


def check_inline_printed(path: str, runs: list[dict], tokens: list[dict], code_lines: set[str]) -> list[str]:
	"""R8 on the PDF: every inline code token with a '-' or '/' is printed intact on one line, and no
	code runs past the right margin.

	`runs` are the chapter's monospace runs (mono_runs), `tokens` its inline tokens (inline_tokens;
	those with a '-' or '/' are checked), `code_lines` the normalized lines of its code blocks, whose runs are
	not taken for inline code (a run alone on its printed line whose text is part of a code line).
	A token fails when no run contains it, or when a run's last word is its first part and the
	first word of a run on one of the next printed lines, at or left of where the first part
	began, is the rest (a line broken inside the token). When both parts are inline tokens of
	the chapter on their own (`stack/` at a line's end, `web` starting the next), two spans are
	taken to meet there, not one to break. A run past the margin names the source lines of the
	longest inline token it contains, if any.
	"""
	problems = []
	words = {t["token"] for t in tokens}
	inline = [r for r in runs if r["prose"] or not any(norm(r["text"]) in c for c in code_lines)]
	where: dict[str, list[int]] = {}
	for t in tokens:
		if "-" in t["token"] or "/" in t["token"]:
			where.setdefault(t["token"], []).append(t["line"])
	for tok, lines in where.items():
		at = f"{rel(path)}:{lines[0]}" + (f" (also lines {', '.join(map(str, lines[1:]))})" if len(lines) > 1 else "")
		broken = []
		for i, r in enumerate(inline):
			head = r["text"].rstrip()
			last = head.split()[-1] if head.strip() else ""
			if not last or last == tok or not tok.startswith(last):
				continue
			k = len(last)
			if last in words and tok[k:] in words:
				continue
			start = r["right"] - (r["right"] - r["left"]) * k / max(1, len(head))
			nxt = [n for n in inline[i + 1:i + 8]
				if (n["page"], n["top"]) > (r["page"], r["top"] + 2) and n["left"] <= start + 2
				and (n["page"] > r["page"] or n["top"] - r["top"] < 40)]
			if any((n["text"].split() or [""])[0] == tok[k:] for n in nxt[:3]):
				broken.append(f"{at}: inline code {tok[:60]} breaks after {tok[:k]!r} (page {r['page']})")
		problems += broken
		if not broken and not any(tok in r["text"] for r in runs):
			pages = f"pages {runs[0]['page']}-{runs[-1]['page']}" if runs else "no code printed"
			problems.append(f"{at}: inline code {tok[:60]} is not printed intact on one line ({pages})")
	for r in runs:
		if r["right"] > r["edge"] + SLACK:
			inside = [t["token"] for t in tokens if t["token"] in r["text"]]
			best = max(inside, key=len) if inside else None
			lines = sorted({t["line"] for t in tokens if t["token"] == best})
			at = f"{rel(path)}:{lines[0]}" if lines else rel(path)
			if len(lines) > 1:
				at += f" (or lines {', '.join(map(str, lines[1:6]))})"
			problems.append(f"{at}: code runs past the right margin on page {r['page']}: {r['text'].strip()[:60]}")
	return problems


def check_pdf(pdf: Path, chapters: list[dict], jobs: int) -> list[str]:
	"""Run check_printed on every chapter's page range, one pdftotext per chapter, in parallel."""
	pages = read_dests(pdf)
	starts = [pages.get(ch.get("cid", ""), 0) for ch in chapters]
	if not all(starts):
		return ["PDF check: a chapter's first page is missing from the PDF's named destinations"]

	def one(i: int) -> list[str]:
		ch = chapters[i]
		rng = ["-f", str(starts[i])]
		if i + 1 < len(chapters):
			rng += ["-l", str(max(starts[i], starts[i + 1] - 1))]
		problems = []
		if any(b["kind"] == "code" for b in ch["code"]):
			cmd = ["pdftotext", "-layout", "-enc", "UTF-8", *rng, str(pdf), "-"]
			text = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
			problems += check_printed(ch["path"], starts[i], text, ch["code"])
		cmd = ["pdftohtml", "-xml", "-i", "-q", "-stdout", *rng, str(pdf)]
		xml = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
		code_lines = {norm(ln) for b in ch["code"] for ln in b["lines"] if norm(ln)}
		return problems + check_inline_printed(ch["path"], mono_runs(xml), ch.get("inline", []), code_lines)

	with cf.ThreadPoolExecutor(max_workers=max(1, min(jobs, len(chapters)))) as ex:
		return [p for ps in ex.map(one, range(len(chapters))) for p in ps]


def render_all(files: list[str], jobs: int) -> list[dict]:
	with cf.ProcessPoolExecutor(max_workers=max(1, min(jobs, len(files)))) as ex:
		return list(ex.map(render_chapter, files))


def report_lines(chapters: list[dict]) -> int:
	"""Print the source check's warnings and problems; return the number of problems."""
	for ch in chapters:
		for w in ch["warnings"]:
			print(f"warning: {w}", file=sys.stderr)
	problems = [p for ch in chapters for p in ch["problems"]]
	for p in problems:
		print(p, file=sys.stderr)
	return len(problems)


def main() -> None:
	import yaml

	ap = argparse.ArgumentParser()
	ap.add_argument("--out", default=str(ROOT / "build" / "guide"))
	ap.add_argument("--html-only", action="store_true")
	ap.add_argument("--check-lines", nargs="*", metavar="CHAPTER",
		help="only check the code lines of these chapters (default: every chapter) and exit")
	a = ap.parse_args()
	cfg = yaml.safe_load((GUIDE / "guide.yaml").read_text(encoding="utf-8"))
	files = [str(GUIDE / f) for f in cfg["chapters"]]
	jobs = int(os.environ.get("JOBS", os.cpu_count() or 1))
	if a.check_lines is not None:
		chosen = [str(Path(f).resolve()) for f in a.check_lines] or files
		n = report_lines(render_all(chosen, jobs))
		if n:
			raise SystemExit(f"{n} code line problem(s) in {len(chosen)} file(s) (docs/code-blocks-design.md)")
		print(f"code lines OK in {len(chosen)} file(s) (limit {LINE_LIMIT} characters)")
		return
	chapters = render_all(files, jobs)
	n = report_lines(chapters)
	if n:
		raise SystemExit(f"{n} code line problem(s); nothing printed (docs/code-blocks-design.md)")
	out = Path(a.out).resolve()
	out.mkdir(parents=True, exist_ok=True)
	stem = cfg.get("filename", "deployment-guide")
	src = out / f"{stem}.html"
	src.write_text(build_html(cfg, chapters, None), encoding="utf-8")
	if a.html_only:
		print(src)
		return
	pdf = out / f"{stem}.pdf"
	print_pdf(src, pdf)
	pages = read_dests(pdf)
	src.write_text(build_html(cfg, chapters, pages), encoding="utf-8")
	print_pdf(src, pdf)
	missing = [c for c in chapters if not pages]
	if missing:
		raise SystemExit("no named destinations found in the PDF; contents has no page numbers")
	problems = check_pdf(pdf, chapters, jobs)
	for p in problems:
		print(p, file=sys.stderr)
	if problems:
		raise SystemExit(f"{len(problems)} code line(s) do not print intact on one line (docs/code-blocks-design.md)")
	print(pdf)


if __name__ == "__main__":
	main()
