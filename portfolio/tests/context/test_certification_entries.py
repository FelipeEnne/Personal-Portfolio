"""Checks for selected public certification records."""

from __future__ import annotations

import unittest

from portfolio.scripts.context.build_context import build_certifications


class CertificationEntriesTests(unittest.TestCase):
    def test_build_certifications_selects_and_preserves_credential_fields(self) -> None:
        canonical = {
            "certifications": [
                {
                    "id": "aws-clf-c02",
                    "name": "AWS Certified Cloud Practitioner (CLF-C02)",
                    "issuer": "Amazon Web Services (AWS)",
                    "level": "Foundational",
                    "issue_date": None,
                    "expiration_date": None,
                    "credential_id": None,
                    "credential_url": None,
                }
            ]
        }

        certifications = build_certifications(canonical, {"include": ["aws-clf-c02"]})

        self.assertEqual(len(certifications), 1)
        self.assertEqual(certifications[0]["name"], "AWS Certified Cloud Practitioner (CLF-C02)")
        self.assertIsNone(certifications[0]["credential_url"])


if __name__ == "__main__":
    unittest.main()
