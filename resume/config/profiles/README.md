# Resume Profiles

Each YAML file defines one bilingual resume profile: `full-stack`, `frontend`,
`backend`, or `data-engineer`.

Profiles select and emphasize facts from `career/*.yaml`; they do not duplicate
career history or create experience claims. Keep summaries grounded in
professional, project, or education evidence and identify project-based
experience accurately.

Generate every profile in English and Portuguese with `make resume-profiles`.
Generate one language with `make resume-profile PROFILE=backend RESUME_LANG=pt`.
Contexts, DOCX files, and PDFs stay under `generated/resumes/profiles/<profile>/`
and are never published by these commands.
