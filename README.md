# Personal Portfolio

Felipe Enne's bilingual static portfolio, resume generator, and AI-assisted resume evaluator.

Live site: [felipeenne.github.io/Personal-Portfolio](https://felipeenne.github.io/Personal-Portfolio/)

## Capabilities

- Canonical professional data in `career/*.yaml`.
- Static EN/PT portfolio for GitHub Pages.
- Default, profile-specific, and job-specific resume generation in EN/PT.
- Deterministic resume checks and optional qualitative review with Codex.
- Human-approved private revisions and comparative reevaluation.
- Deterministic, evidence-based matching, ranking, and two-page expansion.
- DOCX/PDF output, automated tests, and explicit public publication.
- A private, versioned career data export for local JobPilot imports.

## Architecture

```text
career/*.yaml
  ├── portfolio  ──> _site/ ──> GitHub Pages
  ├── default resume ──> generated/resumes/default/
  ├── profile resume ──> generated/resumes/profiles/<profile>/
  ├── job resume + description ──> generated/resumes/jobs/<slug>/
  └── JobPilot export ──> generated/integrations/jobpilot/
```

The public resume PDFs in `assets/doc/` are updated only by the explicit
publication step. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the
full architecture and [`resume/README.md`](resume/README.md) for resume details.

## Quick start

Install dependencies as needed, then use the Makefile:

```bash
make test
make portfolio
make jobpilot-export
make resume-job-pt JOB=resume/jobs/vaga.txt
```

### Evaluator quick start

```bash
make resume-default-en   # Run explicitly if the default context is missing.
make evaluate-default-en
make evaluate-default-pt
make test-evaluator
```

Quick evaluation uses existing contexts and available matching documents.
It writes Git-ignored JSON and Markdown reports under
`generated/resumes/evaluation/<run-id>/` and needs no LLM calls. The evaluator
guide covers Codex review, individual approvals, private revisions, and
comparison with the original resume. [Resume Evaluator guide](resume/evaluation/README.md)

## Main commands

```bash
make portfolio
make resume-job-pt
make resume-job-en
make resume-default-pt
make resume-default-en
make resume-profile PROFILE=backend RESUME_LANG=en
make publish-default
make test
make clean
```

Job-specific outputs stay in `generated/resumes/jobs/<slug>/`. Default resume
targets generate files in `generated/resumes/default/` but never publish them.
`publish-default` is the separate, explicitly confirmed step that replaces the
public PDFs in `assets/doc/`.

`make jobpilot-export` writes a private JSON snapshot to
`generated/integrations/jobpilot/career-profile.json`. It is excluded from Git
and the public site. Import it in the JobPilot repository with
`npm run career:import -- <path-to-export>`. The contract excludes contact
details and internal evidence notes; see the JobPilot import documentation.

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — current system architecture.
- [`portfolio/README.md`](portfolio/README.md) — static portfolio pipeline.
- [`resume/README.md`](resume/README.md) — resume generation and publication.
- [`resume/evaluation/README.md`](resume/evaluation/README.md) — evaluation and private revisions.
- [`AGENTS.md`](AGENTS.md) — repository safety and source-of-truth rules.

## License

Distributed under the MIT License. See `LICENSE` for more information.
