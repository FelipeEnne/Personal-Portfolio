# Resume Evaluator

The evaluator reviews existing resume contexts and optional DOCX/PDF
artifacts against the canonical facts in `career/*.yaml`. The module provides
versioned JSON contracts, a rubric, and deterministic aggregation.

## Prerequisites

Use Python 3.10 or newer and GNU Make. Install the Python dependencies
with `python3 -m pip install -r resume/requirements.txt` from the repository
root. Poppler's `pdftotext` and `pdfinfo` support PDF checks. Controlled
revision rendering requires LibreOffice and `pdfinfo`. Context-only Quick
evaluation runs locally without an LLM. Qualitative passes require an
interactive Codex session.

## Directory structure

- `schemas/` contains the request, agent result, and evaluation report contracts.
- `agents/` contains the [ATS](agents/ats.md), [Recruiter](agents/recruiter.md),
  [Technical](agents/technical.md), [Job Match](agents/job_match.md),
  [Evidence](agents/evidence.md), [Improvement](agents/improvement.md), and
  [Supervisor](agents/supervisor.md) instructions.
- `checks/` provides local extraction, deterministic observations, and rubric inputs.
- `config/rubric-v1.yaml` defines dimension weights and scoring criteria.
- `scoring.py` validates the rubric and aggregates supplied assessments.
- `report.py` renders the finalized evaluation as JSON and localized Markdown.
- `review.py`, `apply_proposals.py`, and `reevaluate.py` provide the local review,
  private revision, and comparison request commands.
- `resume/tests/evaluation/` contains synthetic contract, scoring, and extraction tests.

## Evaluation modes

Every request specifies `schema_version`, `mode`, `report_language` (`en` or
`pt`), and one or more labeled variants. Each variant has an ID and a
`context_path`, with optional `pdf_path` and `docx_path` fields.

| Mode | Variants | Target |
| --- | --- | --- |
| `default` | One | General professional profile |
| `profile` | One | Required `profile_id` |
| `job` | One | Required `job_description_path` |
| `comparative` | Exactly two | General presentation, or one shared profile or job target |

## Data contracts

Use the Draft 2020-12 validators with all evaluator schemas registered locally by
`$id`. Contract version `1.0.0` applies to each document.

- [Evaluation request](schemas/evaluation-request.schema.json) describes the inputs.
- [Agent result](schemas/agent-result.schema.json) records the role, variant, and
  execution status. Completed results may have zero findings. Failed, skipped,
  and inapplicable results carry a limitation and an empty findings array.
  Each finding cites a resume location, a requirement ID, or both.
- [Evaluation report](schemas/evaluation-report.schema.json) records the
  canonical revision and SHA-256 input fingerprints, execution mode, agent
  states, deterministic observations, attributed findings, and limitations.
  Variant fingerprints identify their variant. Shared job and profile inputs
  are fingerprinted at run level. A null observation value means the check
  could not produce a measurement. Proposals link to findings and always carry
  the status `pending_review`. Optional scoring, variant labels, and target
  metadata preserve compatibility with earlier reports.
- [Review decision](schemas/review-decision.schema.json) records one explicit
  human decision, its UTC timestamp, and exact proposal and input bindings.
- [Revision manifest](schemas/revision-manifest.schema.json) records one
  application outcome, decision references, and fingerprints for artifacts
  that passed rendering and pagination.

Canonical references provide `file`, `record_id`, and `field_path`. A reference
to a collection uses a canonical record ID and a record-relative JSON Pointer,
such as `/technologies/0`. A reference to `career/profile.yaml` uses a null
`record_id` and a document-relative pointer, such as `/skills/backend/0`.
Findings and proposals about career facts require applicable evidence. An
extraction limitation or a gap with no canonical support may use an empty
evidence array.

Claim observations distinguish supported, partially supported, unsupported,
contradicted, ambiguous, and not verifiable. Unresolved observations remain
visible even when they are outside the measured claim-support denominator.
An absent or truncated excerpt alone leaves a claim for verification.

## Rubric and scoring

| Dimension | Default | Profile | Job |
| --- | ---: | ---: | ---: |
| ATS compatibility | 25 | 20 | 20 |
| Recruiter impression | 25 | 20 | 15 |
| Technical strength | 25 | 30 | 20 |
| Job compatibility | 0 | 0 | 25 |
| Evidence quality | 15 | 20 | 15 |
| Formatting | 10 | 10 | 5 |

The rubric lists each criterion's measurement, relative weight, and 0, 50,
and 100 anchors. It distinguishes deterministic measurements from qualitative
assessments. The scoring layer accepts both as inputs and calculates every
aggregate locally. Job skill measurements use the existing matcher and
evidence classifier when observations are supplied. ATS compatibility is a
heuristic about extraction and document structure. It cannot predict results
from a specific vendor's parser or ranking system.
Read partial scores together with coverage. Scores describe measured rubric
criteria and carry no hiring probability. A measured page count can coexist
with an unmeasured formatting dimension.

Each applicable criterion has effective weight
`dimension_weight × criterion_weight / sum(applicable criterion weights in that dimension)`.
The **measured score** is `sum(effective weight × measured score) / sum(measured effective weights)`.
Use the same formula within a dimension for its score. **Coverage** is
`100 × sum(measured effective weights) / sum(applicable effective weights)`.

Missing and failed criteria retain their applicable weight in the coverage
denominator. They have no score. Disabled dimensions and rubric-permitted
inapplicable criteria are excluded. Mark a variant `partial` whenever applicable
measurements are missing or failed. With no measured weight, report a null
score and classification and zero coverage. Use two decimal places with
half-up rounding at output. Classify the rounded score by the inclusive floors
90 (`excellent`), 80 (`very_good`), 70 (`good`), 60
(`needs_improvement`), and 40 (`weak`). Lower scores are `deficient`.

Use `load_rubric()` and `score_evaluation(rubric, mode, variants)` to populate a
report's `scoring` field and set the report's `rubric_version` to `rubric.version`.
For comparisons, pass the baseline first and the candidate second. The caller
supplies assessments made against one shared target and selects its policy with
`target_mode`, which defaults to `default` for general comparisons. Each
variant retains its own coverage. The direct comparison weights the criteria
applicable to both variants and scores only those measured on both. Score and
coverage deltas are candidate minus baseline, computed before rounding.
Unshared measurements are listed and an empty shared set yields a null score
delta.

Unresolved critical factual findings remain linked by ID to the report's
validated findings. They set `approval_blocked` for the affected variant
without changing its numerical score. Human review and application can record
corrections while the original blocker remains visible. Only fresh evaluation
can establish whether the revision resolves it.

## ATS Agent

The ATS Agent reviews section naming and reading order, likely parsing
ambiguity, terminology, keyword relevance, and possible differences between
the context and the extracted artifact. It uses the deterministic observations
as supplied and returns findings in the existing agent-result format.

Use `extract_input(path, kind)` for a generated resume JSON context, PDF, DOCX,
or an optional UTF-8 job description. PDF extraction uses local Poppler
`pdftotext` and `pdfinfo`. DOCX extraction uses Python's ZIP and XML readers to
recover main-body text in document order. Inputs are size-limited and
fingerprinted with SHA-256 when their bytes can be read. Textless extraction,
unavailable tools, and failed reads are reported separately. Raw extracted text
and job requirement wording are private, untrusted inputs.

Pass the extraction results and canonical records to
`evaluate_ats(variant_id, context, canonical, pdf=..., docx=..., job=...)`.
Checks cover text availability, PDF page count, recoverable fields, bilingual
section headings and sample text, and canonical skills seen or omitted.
Required and preferred coverage use unique recognized canonical skills as
denominators. The numerator counts skills both supported by a canonical record
and visible in the selected input. Recognized and unresolved posting lines
remain separate, and coverage with a zero denominator has no score. The visible
canonical skill diagnostic uses the supported skill inventory as its denominator.
Profile-only entries are visible mentions when present and do not count as
supported evidence.

When both artifacts are supplied, the PDF is the primary scoring source and
DOCX observations are diagnostic. A failed PDF check never substitutes DOCX
or expected context text. With context alone, skill coverage describes the
projected resume wording. The document extraction criteria remain unmeasured.
`rubric_assessments()` supplies `extractable_sections` and `structured_fields`
and, when a posting was supplied, `required_coverage` and `preferred_coverage`.
Page count is an observation. The formatting criterion also requires A4 page
sizes. `report_observations()` exports scalar values, statuses, numerators, and
denominators compatible with the existing report schema.

Matching is a text heuristic. An unrecognized heading or discrepancy can be
caused by wrapping, terminology, or extraction order. Skill mentions alone
cannot establish proficiency or resolve qualifiers such as years of experience.
Unlabeled posting lines remain unclassified instead of being assigned
importance. DOCX main-body extraction omits headers, footers, and link targets.
There is no OCR, visual layout inspection, or commercial ATS verification.

## Recruiter Agent

Pass a validated context from `extract_input(path, "context")` to
`evaluate_recruiter(variant_id, context, document=...)`. The optional document
comes from the same PDF or DOCX extractor. The checks work per variant across
all modes. In a comparative review, evaluate both variants against one shared
target using the same [Recruiter Agent instructions](agents/recruiter.md).

Context observations cover headline and summary presence, summary length,
experience chronology, bullet length and counts, section content distribution,
repeated wording, missing presentation fields, and numeric expressions in
achievement prose. Project descriptions and grouped highlights are counted as
separate expected bullets, reflecting the current renderer. Source locations
identify findings without echoing private content. Date comparisons preserve
year-only precision and report only demonstrable ordering inconsistencies.
Concurrent roles are permitted. Optional extracted text provides separate word
counts and repeated-line observations. These checks cannot recover visual
layout or reliably reconstruct structured fields from text alone.

The counts and numeric signals inform `opening_clarity` and `scanability` in
the existing `recruiter_impression` dimension. Numeric signals are unverified
and may include durations or counts that describe responsibilities. A missing
metric or a particular word count carries no penalty. The observations export
through `report_observations()`. Both qualitative criteria remain
`not_measured` until an agent supplies an assessment against the existing
anchors. Python handles any later numerical aggregation.

## Technical Agent

Pass a validated context and canonical career records to
`evaluate_technical(variant_id, context, canonical)`. The checks normalize
declared skills and recognize known technologies in selected wording using the
existing matcher. They link exact canonical fields and record IDs across
professional experience, projects, education, study, and profile inventory.
Career-wide strength uses the existing strongest-evidence ordering:
professional, project, education, study, then profile.

The result separates career-wide support, canonical records selected in the
context, and technology mentions visible in the expected resume wording.
A technology can have professional evidence across the career yet show only
project evidence in one resume. Embedded technology arrays can support
diagnostics without appearing in the rendered text. A visible record link
requires both a mention in that record's expected wording and a matching
canonical field on the same record. The checks flag record-backed omissions,
unresolved explicit terms, and record mentions with no matching canonical
field. Evidence distribution counts distinct technologies per level, so one
technology can appear in several levels.

Use these observations with the existing `implementation_detail` and
`technical_scope` criteria in `technical_strength`. Both remain
`not_measured` until qualitative review. The same checks apply to each
variant in all four modes. The Technical Agent uses the selected target to
judge relevance and depth. A lexical match or record link cannot authenticate a
claim or establish production experience, proficiency, years of experience,
or seniority. Free prose is matched against known terms, and actual PDF or DOCX
text verification remains with ATS extraction checks.

## Job Match Agent

Use `evaluate_job_match(request, variants, canonical, job=...)` with one
posting extracted as `job_description` and a `JobMatchVariant` per request
variant. Supply the validated resume context and its ATS and Technical
observations. A comparative request uses one shared posting for both variants.
Default, profile, and comparative reviews without a posting target are
inapplicable. A requested but unreadable posting is reported as unavailable.

Observations preserve requirement wording and stable IDs for required,
preferred, responsibility, and unclassified lines, including ambiguous and
unrecognized text. Existing job matching identifies canonical technology
mentions. Technical observations also expose record-backed terms outside the
profile inventory. Selected text may be ranked for review using the existing
highlight ranking signal. This ranking cannot establish a qualification.

Plain known skills and explicitly joined lists can be classified as
`supported_and_visible`, `supported_but_omitted`, `partially_supported`, or
`unsupported` where the evidence permits. Alternatives can be satisfied by
one backed and visible option. Years, proficiency, production, seniority,
education, and credential qualifiers need qualitative review even when a skill
matches. Unknown or ambiguous lines remain `unclear` or `partially_supported`
if there is relevant skill evidence. Unsupported means insufficient evidence
in the available records. Career-wide support, selected evidence, context
wording, and rendered-text visibility remain separate.

Requirement-line counts include every line in their denominators, with
separate counts for unclear and partial lines. They are diagnostic counts.
The only numerical rubric inputs are the existing ATS `required_coverage`
and `preferred_coverage` measurements, reused when their recognized skills
represent the eligible requirements. Alternatives, qualifiers, or vocabulary
disagreements that would distort these measurements leave the affected
criterion unmeasured. Zero eligible skills produce no score. ATS coverage
from a different posting is withheld. Embedded job metadata is checked against
fresh analysis of the supplied posting and discrepancies are reported using
field paths.

## Evidence Agent

Use `load_canonical_snapshot()` to read exactly the five canonical YAML files
and record the returned `revision` and per-file `fingerprints` for the run.
Resolve a reference with `snapshot.resolve(ref, expected_revision=...)`.
The resolver checks the run digest, optionally checks a file fingerprint, and
permits only approved scalar fields and bounded JSON Pointer traversal. Profile
references explicitly select a localized title, summary, or skill item.
Duplicate IDs, ambiguous YAML keys, aliases, symlinks, and references to
unapproved files or fields are rejected. The hashes describe the exact bytes
parsed into the snapshot. Raw canonical data is private and for local checks
only. Reports carry references and observations without raw context, contacts,
links, or source notes.

Pass a validated context and the expected revision to
`evaluate_evidence(variant_id, context, snapshot, expected_revision=..., ats=...)`.
Available Technical observations are derived from that same snapshot.
Fingerprint-matched ATS observations can flag possible rendered-text
discrepancies without treating extraction gaps as contradictions. The checks
classify claims as `supported`, `partially_supported`, `unsupported`,
`contradicted`, `ambiguous`, or `not_verifiable`. Exact localized passages
carry stronger support than paraphrases or isolated numbers. Overlapping dates
with different precision, naming variants, and semantic claims can require
review. A changed, unqualified percentage can be flagged when the rest of the
assertion matches a unique canonical passage. Canonical consistency does not
independently establish real-world truth.

Use `report_findings()` and `scoring_variant()` to retain unresolved critical IDs
in the existing report and approval gate. The deterministic blockers cover
explicit material conflicts, unknown identity-bearing resume records, and
unsupported technical use clearly placed in professional experience. A possible
paraphrase or missing PDF text alone does not block approval. Further semantic
review can identify material issues. `claim_support` uses only deterministically
decided claims, with the denominator and unresolved count reported separately.
`evidence_level_alignment` remains unmeasured until qualitative assessment.
Critical findings block approval independently of the score. Evaluation leaves
resume content and publication separate.

## Improvement Agent

The Improvement Agent turns validated specialist findings into pending proposals
for factual corrections, alignment with the evaluation target, and clearer
presentation. Use `validate_proposals(report, contexts, snapshot)` with the
evaluated contexts by variant ID and the canonical snapshot for that run. The
report schema still reads legacy proposals. The runtime validator requires the
actionable contract for new proposals.

Each proposal includes a stable ID, related finding IDs, exact context target,
original and proposed content, rationale, priority, affected rubric criteria,
canonical evidence references, the canonical revision, and the variant and
shared input fingerprints. The original content must match the evaluated
context exactly. Record selections use complete ordered lists of canonical IDs
within the same collection. The validator checks the supplied report and the
same loaded context bytes. The report pins shared vacancy, profile, and
rendered-document digests for the run.

| Operation | Allowed proposal |
| --- | --- |
| `rewrite`, `replace`, `shorten`, `clarify` | Headline, summary, experience or project highlights, or project description. Wording must match scoped localized canonical text or a complete sentence excerpt. The headline must match the localized canonical profile title. |
| `reorder` | An exact permutation of existing skill groups, skills in a group, highlights, or selected career record IDs. |
| `add_supported` | Add record-backed skills from the canonical group, complete canonical highlights from the same record, or selected canonical experiences or projects. Preserve existing order. |
| `remove` | Remove a highlight or select an ordered subset of a supported collection. |
| `replace` for selections | Replace selected experiences or projects with IDs resolved in the same canonical collection. |
| `request_review` | Record a concern at an approved location with the original content and a null proposed value. Approved factual fields such as employment dates are review-only. |

Validation rejects unknown or cross-variant findings, stale fingerprints,
invalid canonical references, overlapping proposals, protected field edits,
and command or path patterns in new wording and rationale. Material Evidence
findings must stay linked to corrections, and critical IDs remain untouched.
Free-form factual rewrites, ambiguous corrections, and changes beyond the
approved presentation targets require human review. Even a valid excerpt can
change what a reader infers. Accepted proposals remain `pending_review`, and
the validator provides no application or publication operation. A score stays
attached to its evaluated input version. Hypothetical gains are excluded.

## Running an evaluation

`prepare_evaluation(request)` validates the request, snapshots the approved
inputs, and runs the deterministic checks. `EvaluationRun` coordinates role
packets, validates returned JSON, assembles a structured report, and calls the
existing scorer. The mode defines the target. The execution strategy controls
which roles are scheduled.

| Strategy | Behavior |
| --- | --- |
| Quick | Deterministic checks only. Qualitative measurements remain unavailable and the report records `deterministic` execution. This is the standalone Python default. |
| Standard | Run the relevant selected specialists. Enable Improvement and Supervisor explicitly when needed. Use sequential Codex passes or actual subagents when available. This is the recommended interactive strategy. |
| Deep | Schedule the relevant selected specialists, Improvement, and Supervisor. Prefer actual independent subagents and use sequential passes when the host lacks delegation. |

Paths in a request are repository-relative. Context JSON and optional PDF/DOCX
inputs come from `generated/resumes/`. Within the evaluation output directory,
only verified revision artifacts are accepted as inputs.
Postings come from `resume/jobs/`; a profile ID resolves to a configuration
under `resume/config/profiles/`. The evaluator rejects paths outside these
roots, traversal, symlinks, nonregular files, and oversized inputs. Canonical
resolution uses the five approved files. The orchestration PDF path feeds
bounded snapshots to local Poppler through stdin and caps subprocess time and
extracted output. Optional missing or unreadable artifacts leave extraction
measurements unavailable. Required invalid contexts or targets stop
preparation.

Run Quick with a JSON request on stdin. By default it emits report JSON to
stdout. Pass `--save` to write both formats and print the path to `report.json`.

```bash
python3 -B -m resume.evaluation.orchestrator --save < request.json
```

For example, save the following as `request.json` after generating the
default English context. Add `pdf_path` or `docx_path` only when the files
correspond to that context.

```json
{
  "schema_version": "1.0.0",
  "mode": "default",
  "report_language": "en",
  "variants": [
    {
      "id": "baseline",
      "label": "Example baseline",
      "context_path": "generated/resumes/resume-context-en.json"
    }
  ]
}
```

### Interactive Codex workflow

1. In a persistent Python session, load a trusted request file as data and
   create the run from the repository root.

   ```python
   from pathlib import Path
   from resume.evaluation.contracts import parse_json
   from resume.evaluation.orchestrator import EvaluationRun, ExecutionPolicy
   from resume.evaluation.prepare import prepare_evaluation

   request = parse_json(Path("request.json").read_bytes())
   run = EvaluationRun(prepare_evaluation(request), ExecutionPolicy("standard"))
   ```

2. Call `run.ready_roles()`. For each returned `(variant_id, role)`, call
   `run.save_packet(variant_id, role)` and read the matching instructions
   under `resume/evaluation/agents/`. Give the role only its packet and role
   instructions, with read-only access. Use separate sequential role passes
   in the current Codex session by default. When the host actually exposes
   independent delegation and the session permits it, set
   `delegation_available=True` when constructing the policy and use the host's
   `spawn_agent` capability for each independent pass. Start each subagent
   with isolated history, provide the packet and role instructions, and wait
   for its returned JSON. Python never spawns an agent.
3. The role returns a JSON envelope containing `binding` copied from its
   packet and `result` matching the existing agent-result schema. Optional
   `assessments` map role-owned qualitative criterion IDs to an existing
   `anchor` and supporting `finding_ids` from that result. Improvement uses a
   `proposals` array and Supervisor uses the `summary` from its instructions.
   The controller saves the JSON as data at
   `run.result_path(variant_id, role)` and calls
   `run.ingest_saved(variant_id, role)`. Use `delivery="subagents"` only for
   a result actually returned by an independent subagent. A controller with
   JSON already available as data can pass it directly to `run.ingest()`.
   Do not paste agent text into executable Python.
4. Finish the specialist stage before calling `run.advance()`. Repeat
   packet and ingest for the enabled Improvement stage, then for Supervisor
   after the next advance. Call `run.save_report()` to validate and save both
   report formats. `run.finalize()` returns the structured report without writing
   it. Closing or finalizing a stage marks outstanding packets with missing
   results as failed and unrequested passes as skipped. It never fabricates
   a completed review.

### Validation and limits

The controller rejects stale context, target, artifact, or canonical inputs at
packet issue, ingest, and finalization. The packet binding pins the run,
variant, role, attempt, and scope. Ingestion checks schemas, identities,
finding IDs, rubric anchors, resume locations, requirement IDs, and canonical
references against the issued packet. Invalid agent results become failed
passes. Accepted findings keep their attribution and critical IDs. Supervisor
summaries link existing findings and proposal IDs. They cannot change scores,
remove blockers, or approve pending proposals.

`ExecutionPolicy` selects specialists with `specialists` and bounds packet and
result sizes with `max_packet_bytes` and `max_result_bytes` (32,000 and 64,000
bytes by default). Packets contain selected context fields and scoped evidence
excerpts. Larger packets indicate truncation, and malformed or oversized
results are rejected. `max_retries` and `max_rounds` default to zero retries
and one round. They limit explicit attempts per role and variant. No calls are
retried automatically, and completed roles are never rescheduled.

Execution is recorded as `deterministic`, `single_session`, `subagents`,
`mocked`, or `mixed` based on controller delivery receipts. Use `mocked` for
synthetic results. Independent Codex delegation
was not exercised in the automated tests. Those tests supply mock envelopes
and receipts. When delegation is unavailable, use sequential passes and record
them accordingly. The controller must supply truthful delivery receipts and
enforce its host's read-only role access. No token or cost statistics are
estimated.

### Reports and private output

The ignored directory `generated/resumes/evaluation/<run-id>/` holds packets,
`report.json`, and `report.md`. Both reports use the finalized result and
preserve its run ID, fingerprints, canonical revision, rubric version, scores,
and coverage. Markdown localizes headings and statuses in English or Portuguese
and keeps finding wording and evidence attribution. It includes observations,
agent states, findings, blockers, pending proposals, and limitations when
applicable. Executive summaries draw only from validated linked findings.
Quick reports identify deterministic execution and leave qualitative criteria
unmeasured.

Comparative reports display labeled variants side by side under the shared
target and rubric. They show criteria measured on just one variant and report
score deltas only from the existing shared-criterion comparison. Unresolved
critical blockers remain visible for each variant.

Both files are rendered and staged before their final names are created, with
`report.json` published last as the completion signal. Review requires both
files, including a nonempty, regular Markdown companion. A handled write
failure rolls back files created by that
attempt. If either final name already exists, a repeat fails without replacing
it. Abrupt interruption can leave a staged file or a lone Markdown file.
Use a new run ID and preserve the interrupted artifacts for inspection.
These checks provide a completion boundary under the trusted local user
model. Full crash durability has not been verified.

Reports omit structured contacts, raw extracts, and unrelated canonical data.
The renderer rejects references to private canonical fields, redacts common
contact and credential patterns and labeled private notes, and escapes raw
HTML, Markdown syntax, and automatic links in display text. Agent packets
use field allowlists and redact known identity and contact values alongside
common credential and labeled note patterns. Unstructured prose can still
contain private information. Codex processing is subject to the user's
workspace and data settings.

Canonical consistency checks establish consistency with the evaluation
snapshot. Layout and other unmeasured criteria stay unavailable. ATS scores
are heuristic estimates. The reports preserve pending human review and stay
separate from approval, proposal application, generation, and publication.

### Human review and private revisions

Run these commands locally from the repository root with the original
evaluation request on stdin. Save the initial report before recording a
decision. `list` shows original and proposed content with the separate decision
for each proposal. Review the actual wording and its evidence in the report.
The `decide` command accepts `approved`, `rejected`, or `deferred` and requires
typing the displayed proposal-specific confirmation on the controlling terminal.

```bash
python3 -B -m resume.evaluation.review list RUN_ID < request.json
python3 -B -m resume.evaluation.review decide RUN_ID PROPOSAL_ID approved < request.json
python3 -B -m resume.evaluation.apply_proposals RUN_ID VARIANT_ID PROPOSAL_ID < request.json
```

Specify every approved proposal ID for that variant on the application
command. The second terminal confirmation binds the exact approved set and
its decision fingerprints. There is no bulk approval. The original report,
its pending proposals, and each decision record stay immutable. Rejected and
deferred proposals cannot be applied. Use a new evaluation when reconsidering
a recorded decision or retrying a consumed application.

The application rechecks report and proposal fingerprints, original inputs,
canonical evidence, original content, and conflicts before rendering and
rechecks the approval and input bindings before publishing the revision.
Supported changes include reordering or removing existing selections,
removing a presentation bullet, adding record-backed skills or verbatim
canonical highlights, and replacing presentation wording with a complete
verbatim localized canonical passage. Semantic paraphrases, sentence
excerpts, new record additions, factual field edits, and review-only requests
require manual handling. Defer such items to keep them outside the application
set.

Decisions, an application receipt, and revision outcomes stay under
`generated/resumes/evaluation/<run-id>/`. A successful
`revision-<digest>/` contains `manifest.json`, `resume.json`, `resume.docx`,
and `resume.pdf`. The revision uses the original language and templates and
the existing DOCX layout and LibreOffice conversion code. Rendering requires
local LibreOffice and Poppler's `pdfinfo`. The original
context and artifacts are preserved. PDF page count must be available and
within two pages. A `stale` or `failed` outcome contains only the manifest,
with a reason and any recorded rendering or pagination observations. An
interrupted process or storage failure may leave a receipt without an
outcome. Receipts prevent replay even in that case.
An applied manifest requires all three revision artifacts to be present as
nonempty regular files. Evaluator inputs are checked against their recorded
fingerprints before use.

The workflow uses the local terminal as the human authorization boundary.
Run it as the trusted reviewer and keep evaluator agents read-only. The
private decision files are local records without signatures or protection
against another process running as the same user. Revision manifests carry
fingerprints and decision references. Private revision artifacts can
retain the original resume's contact information and approved hyperlinks.

Prepare a new comparison explicitly using the successful revision ID.

```bash
python3 -B -m resume.evaluation.reevaluate RUN_ID REVISION_ID < request.json > comparison.json
python3 -B -m resume.evaluation.orchestrator --save < comparison.json
```

The comparison uses the original target and rubric and validates revision
artifact fingerprints. The second command uses Quick execution. A fresh
evaluation is required to assess score changes or factual blockers. Applying
a proposal leaves the original blockers and reports intact and does not
publish the revision.

Run the full local regression suite with `make test`. Run evaluator tests
alone with `python3 -m unittest discover -s resume/tests/evaluation -t . -v`.
These tests use deterministic evaluation and synthetic agent results.

### Makefile commands

Run from the repository root. The evaluation targets save private Quick
reports and use existing context files. Generate missing inputs explicitly
with the matching resume generation target. The default targets discover
the standard PDF and DOCX when using the standard context. Supply matching
artifacts with `PDF` and `DOCX` for other contexts.

```sh
make evaluate-default-en
make evaluate-default-pt
make evaluate-profile PROFILE=backend RESUME_LANG=en
make evaluate-job RESUME_LANG=pt JOB='resume/jobs/Vaga São Paulo.txt' CONTEXT=generated/resumes/jobs/exemplo/resume-context-pt.json
make evaluate-compare ORIGINAL_CONTEXT=generated/resumes/resume-context-en.json REVISED_CONTEXT=generated/resumes/profiles/backend/resume-context-en.json
make evaluate-compare REQUEST=comparison.json RESUME_LANG=en
make test-evaluator
```

Comparisons accept `ORIGINAL_PDF`, `ORIGINAL_DOCX`, `REVISED_PDF`, and
`REVISED_DOCX`. Use `REQUEST` for a comparison with a shared job or profile
target. Context and document inputs must stay under the evaluator's approved
paths. Keep the exact request for subsequent human review.

```sh
make evaluate-prepare REQUEST=request.json STRATEGY=standard
make evaluate-review REQUEST=request.json RUN_ID=run-id
make evaluate-review REQUEST=request.json RUN_ID=run-id PROPOSAL_ID=proposal-id DECISION=approved
make evaluate-apply REQUEST=request.json RUN_ID=run-id VARIANT_ID=variant-id PROPOSAL_IDS='proposal-1 proposal-2'
make -s evaluate-reevaluate REQUEST=request.json RUN_ID=run-id REVISION_ID=revision-id > comparison.json
```

Preparation opens the persistent Python session for the interactive Codex
workflow above. Use `STRATEGY=deep` to prepare a Deep run. The Makefile starts
no agents. Use `run.save_report()` to finalize in that same session after
ingesting the agent results. For independent delegation, initialize the run
with `delegation_available=True` using the documented Codex workflow when the
host permits it. Review and application retain the existing terminal
confirmation prompts.

### Troubleshooting and verified limits

| Symptom | What to check |
| --- | --- |
| Missing context or wrong target | Generate the matching context explicitly. Check the repository-relative paths, mode, and target in the original request. |
| Missing PDF checks or pagination | Verify that the corresponding PDF is readable and the Poppler commands are on `PATH`. A revision needs a verified page count within two pages. |
| Failed or missing qualitative result | Check the role and variant, packet binding, criterion anchors, and evidence references. Finalize the partial run and retain the failure in its report. |
| Stale decision or consumed receipt | Start a new evaluation and review its own proposal set. Keep the original report and receipt for inspection. |

Recruiter, Technical, and Evidence were exercised through independent Codex
subagents in a controlled Standard run. Other qualitative roles have role
instructions and deterministic or synthetic coverage. Standalone
external-provider orchestration is outside the implemented workflow.
