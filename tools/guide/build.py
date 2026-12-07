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
     line of the PDF's text (pdftotext -layout, one process per chapter).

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
			out.append({"kind": "code", "line": nos[0], "lines": lines, "linenos": nos})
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
	cls = ["code"] + (["listing"] if block["kind"] == "include" else []) + (["long"] if len(block["lines"]) > 25 else [])
	return f'<pre class="{" ".join(cls)}"><code>{"".join(rows)}</code></pre>', longs


def check_block_lines(path: str, blocks: list[dict]) -> list[str]:
	"""R1 and R6 on the source: every line of a chapter-written block, as file:line: problem."""
	problems = []
	for b in blocks:
		if b["kind"] != "code":
			continue
		for no, line in zip(b["linenos"], b["lines"], strict=True):
			where = f"{rel(path)}:{no}"
			n = len(line.rstrip())
			if n > LINE_LIMIT:
				problems.append(f"{where}: code line is {n} characters, over the limit of {LINE_LIMIT}")
			for ch, name in INVISIBLE.items():
				if ch in line:
					problems.append(f"{where}: code line contains U+{ord(ch):04X} ({name})")
	return problems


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
	body, blocks = code_blocks(path, md.convert(text))
	problems = check_block_lines(path, blocks)
	warnings = [f"{rel(path)}:{b['line']}: token of {len(t)} characters may break inside: {t[:60]}"
		for b in blocks for t in b["long_tokens"]]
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
		"code": [{k: b[k] for k in ("kind", "linenos", "lines")} for b in blocks]}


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


def check_pdf(pdf: Path, chapters: list[dict], jobs: int) -> list[str]:
	"""Run check_printed on every chapter's page range, one pdftotext per chapter, in parallel."""
	pages = read_dests(pdf)
	starts = [pages.get(ch.get("cid", ""), 0) for ch in chapters]
	if not all(starts):
		return ["PDF check: a chapter's first page is missing from the PDF's named destinations"]

	def one(i: int) -> list[str]:
		ch = chapters[i]
		if not any(b["kind"] == "code" for b in ch["code"]):
			return []
		cmd = ["pdftotext", "-layout", "-enc", "UTF-8", "-f", str(starts[i])]
		if i + 1 < len(chapters):
			cmd += ["-l", str(max(starts[i], starts[i + 1] - 1))]
		text = subprocess.run([*cmd, str(pdf), "-"], capture_output=True, text=True, check=True).stdout
		return check_printed(ch["path"], starts[i], text, ch["code"])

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
	out = Path(a.out)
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
