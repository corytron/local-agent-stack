# Local Agent Stack

A self-hosted, local-model equivalent of Claude Code for one home lab: open-weight models served
from containers on a TrueNAS SCALE server with one NVIDIA RTX 4080 (16 GB), a terminal coding
agent on the workstations, a web GUI, retrieval over the owner's documents (RAG), web search,
and tools that reach remote hosts over SSH. The deliverable is a vendor-style **deployment guide**
(`guide/` → `build/guide/*.pdf`) plus the files it installs (`stack/`). **Public on GitHub under
the Apache License 2.0 since 2026-11-15** (`LICENSE`, `NOTICE`).

## How I want you to work

- **Plan first, then build.** For any new feature or fix, explore, then state the approach and
  the files you'll touch. **Standing approval: I approve everything, every time** — plans,
  installs, merges, deletes. Don't stop to ask me to confirm; do it and report. Ask only when a
  real design choice needs my answer or something needs my hands (the TrueNAS web UI, a
  reboot, a physical check of the GPU).
- **Contracts before code.** Anything several agents build together gets its contract under
  `docs/` first (an interface, a file layout, a port map, the guide's style). Research and
  design notes cite primary sources and separate verified from assumed
  (`docs/research-contract.md` is the template).
- **Verified facts only.** Image names, tags, flags, environment variables, API fields and UI
  labels come from primary sources (official docs, release notes, model cards, `--help`).
  Never invent one. When uncertain, say what you verified and what you're assuming.
- **The guide is self-contained** (owner, 2026-11-15). Everything the reader needs to install,
  configure, verify, operate, back up and remove the stack is in the deployment guide itself:
  every step, click path, command, value, first-run setting, file the reader creates or copies,
  caveat and known limitation. READMEs, contracts and research notes under `stack/`, `clients/`
  and `docs/` are for developers and agents; nothing may live only there. When a builder's
  hand-back or a README says "the guide must say X", X goes into a chapter in the same PR.
  Files the reader installs are quoted with `{{ include <path> }}` (never retyped), and
  Appendix E prints every one of them. Before a release a reviewer agent audits the repo
  against the guide and lists anything missing; the release waits until the list is empty.
- **The guide and the stack agree.** The guide quotes files in `stack/`; when they disagree,
  `stack/` wins and the guide is the bug. Every procedure in the guide ends with a verification
  step the reader can run.
- **Everything runs through GitHub.** Issue first (`gh issue create`, labels from
  `.github/labels.json`, added to the project board), branch from `main` with the issue number
  in its name, PR early with "Closes #N", merge when the required checks pass, close the issue
  with a one-line comment naming the PR. Never push to `main`. Decisions for me go into an issue
  labelled `question`.
- **A changelog for every release.** `CHANGELOG.md` `## Unreleased` gets a line per PR that
  changes the stack or the guide. Releases are tags `vX.Y` with the guide PDF attached.
- Commit in small, working steps with clear messages.
- **The repository is public.** Never commit secrets or private data: API keys, SSH keys, DNS
  provider tokens, LAN addresses, the owner's domain, names. Placeholders only: `192.0.2.10`
  TrueNAS, `192.0.2.20` workstation, domain `lab.example.com`, pool `tank`, keys `sk-local-...`.
  The workstation's name `c4dev` is fine. `.env` files are gitignored; `stack/*.env.example`
  documents them. Never copy passages of login-walled or restrictively licensed docs.
- **Code scanning:** act on open alerts when a `security` issue exists; issue and PR per real
  finding, dismiss false positives with a reason.
- **Discussions:** releases only. Reports and reviews go in their issue or PR.

## Working with agents

Follow the cost rules in `~/.claude/CLAUDE.md`: inline by default, agents only for large
disjoint work, one writer per file, contract in `docs/` first when several agents share it.

## Hardware and environment

- **Server:** TrueNAS SCALE (Docker-based apps), NVIDIA RTX 4080 16 GB (Ada, sm_89). One GPU,
  shared by every model; VRAM is the budget that decides everything.
- **Workstation:** this Ubuntu VM (c4dev, 32 cores), where the coding agent and this repo live.
  The owner drives sessions from a Mac (Claude Desktop over SSH) and has a Windows VM.
- **Everything runs on TrueNAS** (owner, 2026-11-15): every service is a container on the
  server. Workstations run only what the owner starts (the agent CLI, a browser, the stdio MCP
  children the CLI spawns). No daemon, container or timer of this stack on c4dev; agents may run
  short local tests (a `docker build`, `compose config`) and remove everything they create.
- **Local only for the core path:** models, RAG and tools run on the LAN. Web search goes out
  through self-hosted SearXNG. No cloud fallback for inference.

## Repository layout

```
stack/          docker compose files and configs installed on TrueNAS (one dir per app)
guide/          guide.yaml, chapters/*.md, figures/, template/ (CSS)
docs/           contracts, research/, design notes, status.md
tools/          check.sh, guide/build.py, evals and benchmarks, deploy helpers
build/          generated output (gitignored)
```

## Commands

- Checks: `tools/check.sh` before every commit (the same checks CI runs; runs them in parallel,
  reports in a fixed order; `JOBS=N` caps processes).
- Guide: `python3 tools/guide/build.py` → `build/guide/local-agent-stack-<ver>-deployment-guide.pdf`
  (Markdown chapters rendered in parallel, printed twice by headless Chromium so the contents
  carries page numbers). Authoring rules: `docs/guide-style.md`.
- **Use all cores:** every tool runs independent work concurrently across `nproc`; new tools are
  designed parallel from the start. Left serial on purpose: anything that talks to the GPU server
  under load (benchmarks, evals run one model at a time).

## Current state

`docs/status.md` is the summary and points at the issues.
