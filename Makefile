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
