"""Exercise approved canonical paths, reference boundaries, and snapshot identity."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import yaml

from resume.evaluation.evidence_resolver import CanonicalReference, EvidenceResolutionError, load_canonical_snapshot
from resume.scripts.context.build_context import CANONICAL_FILES


def fixture_documents() -> dict[str, dict[str, object]]:
    """Build the five synthetic canonical documents for resolver tests."""
    return {
        "profile": {
            "profile": {
                "title": {"en": "Engineer", "pt": "Engenheira"},
                "summary": {"en": "Builds services.", "pt": "Cria serviços."},
                "contact": {"email": "private@example.invalid"},
                "links": {"portfolio": "https://example.invalid"},
            },
            "skills": {"backend/web": ["GraphQL"], "credentials": ["private"]},
        },
        "experiences": {"experiences": [{
            "id": "job", "technologies": ["GraphQL"], "source_notes": {"en": "private notes"},
        }]},
        "projects": {"projects": [{"id": "project", "name": "Project", "technologies": ["Databricks"]}]},
        "education": {"education": [{"id": "school", "topics": ["SQL"]}]},
        "certifications": {"certifications": [{"id": "course", "skills": ["Docker"]}]},
    }


def write_fixture(directory: Path, documents: dict[str, dict[str, object]]) -> None:
    """Write only synthetic canonical documents under a temporary career directory."""
    directory.mkdir(exist_ok=True)
    for key, filename in CANONICAL_FILES.items():
        (directory / filename).write_text(
            yaml.safe_dump(documents[key], allow_unicode=True), encoding="utf-8",
        )


class EvidenceResolverTests(TestCase):
    def test_resolves_all_canonical_sources_and_preserves_localized_fields(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "career"
            write_fixture(root, fixture_documents())
            (root / "backup.yaml").write_text("!!python/object:unsafe {}", encoding="utf-8")
            snapshot = load_canonical_snapshot(root)
        cases = (
            ("profile", None, "/profile/title/pt", "Engenheira", "profile"),
            ("profile", None, "/skills/backend~1web/0", "GraphQL", "profile"),
            ("experience", "job", "/technologies/0", "GraphQL", "professional"),
            ("projects", "project", "/technologies/0", "Databricks", "project"),
            ("education", "school", "/topics/0", "SQL", "education"),
            ("certifications", "course", "/skills/0", "Docker", "study"),
        )
        for file, record_id, path, value, level in cases:
            with self.subTest(file=file, path=path):
                ref: CanonicalReference = {
                    "file": f"career/{file}.yaml", "record_id": record_id, "field_path": path,
                }
                result = snapshot.resolve(ref, expected_revision=snapshot.revision)
                self.assertEqual((result.value, result.level), (value, level))
                self.assertEqual(result.fingerprint, snapshot.fingerprints[ref["file"]])
        self.assertEqual(len(snapshot.fingerprints), 5)

    def test_reference_rejects_unsafe_files_record_ids_and_field_paths(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "career"
            write_fixture(root, fixture_documents())
            snapshot = load_canonical_snapshot(root)
        valid = {"file": "career/experience.yaml", "record_id": "job", "field_path": "/technologies/0"}
        with self.assertRaises(EvidenceResolutionError):
            snapshot.resolve([valid], expected_revision=snapshot.revision)
        for override in (
            {"file": "/career/experience.yaml"}, {"file": "career/../experience.yaml"},
            {"file": "career/private.yaml"}, {"record_id": "missing"},
            {"record_id": "project"}, {"record_id": None},
            {"field_path": "technologies/0"}, {"field_path": "/technologies/~2"},
            {"field_path": "/technologies/-1"}, {"field_path": "/technologies/1"},
            {"field_path": "/technologies"}, {"field_path": "/technologies/0/extra"},
            {"field_path": "/../id"}, {"field_path": "/source_notes/en"},
            {"file": "career/profile.yaml", "record_id": None, "field_path": "/profile/contact/email"},
            {"file": "career/profile.yaml", "record_id": None, "field_path": "/skills/credentials/0"},
            {"file": "career/profile.yaml", "record_id": "job", "field_path": "/profile/title/en"},
        ):
            with self.subTest(override=override), self.assertRaises(EvidenceResolutionError):
                snapshot.resolve({**valid, **override}, expected_revision=snapshot.revision)

    def test_snapshot_isolated_from_file_changes_and_rejects_stale_digests(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "career"
            documents = fixture_documents()
            write_fixture(root, documents)
            old = load_canonical_snapshot(root)
            documents["experiences"]["experiences"][0]["technologies"][0] = "Python"
            write_fixture(root, documents)
            latest = load_canonical_snapshot(root)
            with self.assertRaisesRegex(EvidenceResolutionError, "Stale"):
                load_canonical_snapshot(root, expected_revision=old.revision)
        ref = {"file": "career/experience.yaml", "record_id": "job", "field_path": "/technologies/0"}
        self.assertEqual(old.resolve(ref, expected_revision=old.revision).value, "GraphQL")
        with self.assertRaisesRegex(EvidenceResolutionError, "Stale"):
            latest.resolve(ref, expected_revision=old.revision)
        with self.assertRaisesRegex(EvidenceResolutionError, "fingerprint"):
            latest.resolve(ref, expected_revision=latest.revision, expected_fingerprint=old.fingerprints[ref["file"]])
        copied = old.canonical_data()
        copied["experiences"]["experiences"][0]["technologies"][0] = "Edited"
        self.assertEqual(old.resolve(ref, expected_revision=old.revision).value, "GraphQL")

    def test_file_and_ancestor_symlinks_are_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / "career"
            write_fixture(root, fixture_documents())
            directory_alias = parent / "alias"
            directory_alias.symlink_to(parent, target_is_directory=True)
            with self.assertRaises(EvidenceResolutionError):
                load_canonical_snapshot(directory_alias / "career")
            outside = parent / "private.yaml"
            outside.write_text("private: synthetic-secret", encoding="utf-8")
            target = root / "profile.yaml"
            target.unlink()
            target.symlink_to(outside)
            with self.assertRaises(EvidenceResolutionError) as error:
                load_canonical_snapshot(root)
            self.assertNotIn("synthetic-secret", str(error.exception))

    def test_duplicate_record_ids_and_ambiguous_yaml_are_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "career"
            documents = fixture_documents()
            documents["experiences"]["experiences"].append({"id": "job"})
            write_fixture(root, documents)
            with self.assertRaisesRegex(EvidenceResolutionError, "unique nonempty record IDs"):
                load_canonical_snapshot(root)
            write_fixture(root, fixture_documents())
            for source in (
                "profile: {}\nprofile: {}\n",
                "profile: &p {title: *p}\n",
                "profile: !!python/object:untrusted {}\n",
            ):
                with self.subTest(source=source):
                    (root / "profile.yaml").write_text(source, encoding="utf-8")
                    with self.assertRaises(EvidenceResolutionError):
                        load_canonical_snapshot(root)
