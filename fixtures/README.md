# Synthetic assessment fixtures

All records are fictional. The evaluation date is fixed in manifest.json.
The manifest hashes all five canonical inputs, invalid examples and expected.json.
Only assessment.pdf, findings.json and inventory.xlsx are listed workspace samples;
network.xml and patch-policy.yaml supply built-in configuration and evidence.

Install tooling with `python -m pip install --require-hashes -r requirements-fixtures.txt`.
Run checks with `python -m unittest discover -s tests -v`.
The generator uses [openpyxl](https://openpyxl.readthedocs.io/en/stable/tutorial.html)
and [ReportLab](https://docs.reportlab.com/reportlab/userguide/ch1_intro/).

For a deliberate fixture revision, run
`python scripts/generate_fixtures.py --output /tmp/citeframe-fixture-review`.
Review new bytes, hashes and expected results together before replacing fixtures.
Bump fixture_version for a content change. Future seeding must read these
committed bytes, never regenerate PDF or XLSX archives during startup.
The invalid directory is test input only and must never be seeded.
