.PHONY: help test portfolio jobpilot-export resume-default-en resume-default-pt resume-profiles resume-profile resume-job-en resume-job-pt publish-default clean

JOB ?= resume/jobs/vaga.txt
PROFILE ?=
RESUME_LANG ?= en

help:
	@echo "Available targets:"
	@echo "  make portfolio"
	@echo "  make jobpilot-export"
	@echo "  make resume-default-en"
	@echo "  make resume-default-pt"
	@echo "  make resume-profiles"
	@echo "  make resume-profile PROFILE=backend RESUME_LANG=pt"
	@echo "  make resume-job-pt"
	@echo "  make resume-job-pt JOB=resume/jobs/vaga.txt"
	@echo "  make resume-job-en JOB=resume/jobs/vaga.txt"
	@echo "  make publish-default"
	@echo "  make test"
	@echo "  make test-evaluator"
	@echo "  make evaluate-default-en | evaluate-default-pt"
	@echo "  make evaluate-profile PROFILE=backend RESUME_LANG=en"
	@echo "  make evaluate-job JOB='resume/jobs/Vaga PT.txt' CONTEXT=<context.json>"
	@echo "  make evaluate-compare ORIGINAL_CONTEXT=<context.json> REVISED_CONTEXT=<context.json>"
	@echo "  make evaluate-prepare REQUEST=<request.json> STRATEGY=standard"
	@echo "  make evaluate-review REQUEST=<request.json> RUN_ID=<run-id>"
	@echo "  make evaluate-apply REQUEST=<request.json> RUN_ID=<run-id> VARIANT_ID=<variant> PROPOSAL_IDS='<ids>'"
	@echo "  make evaluate-reevaluate REQUEST=<request.json> RUN_ID=<run-id> REVISION_ID=<revision>"
	@echo "  make clean"

test:
	python3 -m unittest discover -s resume/tests -t . -v
	python3 -m unittest discover -s portfolio/tests -t . -v

portfolio:
	python3 portfolio/scripts/context/build_context.py --lang en
	python3 portfolio/scripts/context/build_context.py --lang pt
	python3 portfolio/scripts/site/render_site.py

jobpilot-export:
	python3 portfolio/scripts/integration/jobpilot_export.py

resume-default-en:
	python3 resume/scripts/context/build_context.py --lang en
	python3 resume/scripts/docx/render_docx.py --lang en
	python3 resume/scripts/pdf/render_pdf.py --lang en

resume-default-pt:
	python3 resume/scripts/context/build_context.py --lang pt
	python3 resume/scripts/docx/render_docx.py --lang pt
	python3 resume/scripts/pdf/render_pdf.py --lang pt

resume-profile:
	@test -n "$(PROFILE)" || (echo "Set PROFILE to a configured resume profile"; exit 2)
	python3 resume/scripts/profiles/generate_profile.py --profile "$(PROFILE)" --lang "$(RESUME_LANG)"

resume-profiles:
	@set -e; for profile in full-stack frontend backend data-engineer; do \
		for language in en pt; do \
			python3 resume/scripts/profiles/generate_profile.py --profile "$$profile" --lang "$$language"; \
		done; \
	done

resume-job-en:
	python3 resume/scripts/job/build_job_resume.py \
		--job $(JOB) \
		--lang en

resume-job-pt:
	python3 resume/scripts/job/build_job_resume.py \
		--job $(JOB) \
		--lang pt

# Publication is intentionally separate from generation and keeps the
# interactive YES confirmation; never pass --yes here.
publish-default:
	python3 resume/scripts/publish/publish_default.py

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -type f -name '*.pyc' -delete

EVALUATOR_TARGETS := evaluate-default-en evaluate-default-pt evaluate-profile evaluate-job evaluate-compare evaluate-prepare evaluate-review evaluate-apply evaluate-reevaluate
.PHONY: $(EVALUATOR_TARGETS) test-evaluator

# Pass literal values through the environment. Recipes contain only fixed commands.
$(EVALUATOR_TARGETS): override export RESUME_LANG := $(value RESUME_LANG)
$(EVALUATOR_TARGETS): override export PROFILE := $(value PROFILE)
$(EVALUATOR_TARGETS): override export JOB := $(value JOB)
$(EVALUATOR_TARGETS): override export RUN_ID := $(value RUN_ID)
$(EVALUATOR_TARGETS): override export REQUEST := $(value REQUEST)
$(EVALUATOR_TARGETS): override export CONTEXT := $(value CONTEXT)
$(EVALUATOR_TARGETS): override export PDF := $(value PDF)
$(EVALUATOR_TARGETS): override export DOCX := $(value DOCX)
$(EVALUATOR_TARGETS): override export ORIGINAL_CONTEXT := $(value ORIGINAL_CONTEXT)
$(EVALUATOR_TARGETS): override export ORIGINAL_PDF := $(value ORIGINAL_PDF)
$(EVALUATOR_TARGETS): override export ORIGINAL_DOCX := $(value ORIGINAL_DOCX)
$(EVALUATOR_TARGETS): override export REVISED_CONTEXT := $(value REVISED_CONTEXT)
$(EVALUATOR_TARGETS): override export REVISED_PDF := $(value REVISED_PDF)
$(EVALUATOR_TARGETS): override export REVISED_DOCX := $(value REVISED_DOCX)
$(EVALUATOR_TARGETS): override export STRATEGY := $(value STRATEGY)
$(EVALUATOR_TARGETS): override export VARIANT_ID := $(value VARIANT_ID)
$(EVALUATOR_TARGETS): override export PROPOSAL_ID := $(value PROPOSAL_ID)
$(EVALUATOR_TARGETS): override export PROPOSAL_IDS := $(value PROPOSAL_IDS)
$(EVALUATOR_TARGETS): override export DECISION := $(value DECISION)
$(EVALUATOR_TARGETS): override export REVISION_ID := $(value REVISION_ID)

$(EVALUATOR_TARGETS):
	@python3 -B -m resume.evaluation.make_cli $@

test-evaluator:
	python3 -m unittest discover -s resume/tests/evaluation -t . -v
