# bid-commercial-check

Claude/Codex skill for pre-submission commercial compliance checks on scanned bid PDFs.

It checks stamps, signatures, dates, pricing, certificates, consistency, cross references, formatting, blank pages, and bid bond evidence.

## Contents

- `SKILL.md` - skill entry and workflow
- `references/` - checker prompts for each review domain
- `scripts/` - PDF rendering, metadata extraction, and seal detection helpers

## Typical Use

Use `$bid-commercial-check` to audit a finalized bid PDF before submission.

