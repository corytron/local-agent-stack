# Changelog

## Unreleased

- GPU Post Init: the 1.2 guide printed the command across two lines inside `nvidia-smi -pm 1`, so a copied command could read `- pm 1`, fail silently, and leave persistence mode off and the power limit at the default after a restart. The task is now created or repaired from **System** > **Shell** with one block that checks the command it builds before writing it (a damaged copy stops with an error and writes nothing), repairs a 1.2 task and never touches the reader's own tasks; the stored command logs to `/var/log/gpu.log` and fails unless the card ends at the requested settings. Chapters 3, 9, 10, 11 and 12 (#39).
- Guide code: no command wraps in the PDF any more (every command fits on a line or uses `\` continuations), inline code never breaks inside a word, file listings wrap only at spaces with a hanging indent, Python in commands no longer depends on indentation a PDF viewer may drop, values shown only for checking are labelled "For checking, not for copying", and the build checks the printed PDF against the source so a split command fails the build (#39).

## v1.2 (2026-11-15)

- Release updates download a release's new model files (the two vision projectors in 1.2) before `deploy.py apply`; guide chapter 10 (#33).

- Internal DNS: a step-by-step procedure for a UniFi UDM-Pro SE (five local A records, content-filter, browser DNS-over-HTTPS and public-zone checks) (#32).

- Images: the agent models read images with their vision projector on the CPU (64K context kept); LiteLLM, OpenCode and Open WebUI pass images through; Open WebUI's long-term Memory is on; an optional vision evaluation case (#33).

- `tools/port-inventory.sh`: a read-only check, run on TrueNAS, that ports 80/tcp, 443/tcp and 443/udp are free for Caddy; the guide keeps the TrueNAS web interface on its own ports (444 in the examples) (#31).

## v1.1 (2026-11-15)

- MCP hub: the knowledge-base server's zod is lifted to 4.6.7, fixing a memory-exhaustion advisory (high) in zod 3.x (#25).
- The MCP hub image is pinned to its rebuilt digest; the guide is revision A01 (#25).

## v1.0 (2026-11-15)

- Public under the Apache License 2.0.
- The Caddy and MCP hub images this project builds are pinned by digest (#5).
- `deploy.py`: `content_hashes = false` / `--no-hashes` for a TrueNAS that refuses the hash block; the guide keeps API keys out of every process argument list (#5).
- `deploy.py`: options before or after the command, change detection for config and env files, per-app overrides; `secrets.py gen client`; wrapper YAML files per app (#4).
- `tools/eval.py` and `evals/`: tool-calling, format, coding and document suites with a regression gate tied to a configuration checksum (#5).
- Project scaffold: research contract, guide renderer (vendor-style A4 PDF), guide style contract.
