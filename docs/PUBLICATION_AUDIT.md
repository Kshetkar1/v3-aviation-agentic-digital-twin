# Source publication audit

Reviewed November 26, 2026 (local date) before the initial private-repository publication. This is a filesystem/source audit; it does not publish, stage or commit anything.

## Intended source set

Stage only these paths after the final README/documentation edits are complete:

```text
.gitignore
AGENTS.md
IMPLEMENTATION_PLAN.md
README.md
config/
docs/
fixtures/
scripts/
server.py
tests/
v3/
web/
```

The inspected source set, excluding `outputs/`, contained 88 files and approximately 1.37 MB before this audit file was added. The largest included file was the bundled DM Sans font (approximately 240 KB), accompanied by its license. Source configuration and test fixtures use labeled invented scenarios and parameters. No real case dataset, database, private run, environment file or credential file was found in this intended source set.

## Required exclusions

- Preserve the existing exclusion of `runtime/`: it contains real source data, reference answers, saved model responses, local pricing/settings, generated reports and local dependencies.
- Keep `outputs/` in `.gitignore` and do not stage it. It contains approximately 641 MB of generated explainer media, frames, QA artifacts, source bundles and downloaded voice dependencies, including a 326 MB model file. Those assets are not necessary to run or review the product source.
- Preserve exclusions for `.env*`, virtual environments, Python bytecode and operating-system metadata. Never stage local Keychain exports or values.
- The historical verification audit contains local absolute pointers to course files and private transcript locations. It is now excluded by `.gitignore` and retained locally. A later portable edition would need source descriptions in place of those local paths; do not copy the referenced private files into the repository.

The generated explainer storyboards inspected describe an invented toy-airplane example, rather than a real accident transcript. Nevertheless all generated `outputs/` are excluded from this source publication. They can remain available locally.

## Checks performed

- Enumerated untracked files, sizes and archive members without staging them.
- Scanned text candidates and text-sized members of both explainer ZIPs for recognizable OpenAI, Anthropic, GitHub, AWS and private-key patterns. No credential-pattern matches were detected. No actual credential or Keychain value was read.
- Verified that representative run, settings, pricing and real-research paths are ignored by Git.
- Inspected the fixed demo fixture and synthetic configuration labels.
- Searched the intended source text for the specific real-case cause wording used in the private walkthrough; no matches were found outside ignored runtime data.

Pattern scans cannot establish the absence of every possible secret. Repeat the scan and inspect the final staged file list after concurrent documentation changes, and confirm `runtime/` and `outputs/` are absent. Keep the repository private as authorized.

After these exclusions, the prospective source set was rechecked: 88 files, approximately 1.35 MB, no credential-pattern or absolute private-path matches. A plain historical-audit reference remaining in the implementation plan was reported for portable-link cleanup.

The final staged set contains 90 source/documentation files after the new indexed guides were added. The local-only audit reference was replaced with a portable checkpoint link. A second staged-path and credential-pattern check found no excluded runtime/media paths or matching credential values. The largest staged file is the licensed bundled font, below GitHub's file-size limit.
