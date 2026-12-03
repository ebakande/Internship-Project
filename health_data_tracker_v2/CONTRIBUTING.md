# Contributing

Thanks for your interest in improving Health Data Trend Tracker!

## Before you contribute

- Open an issue to describe a bug, feature idea, or question before starting major work.
- Never include real patient information, medical reports, API keys, passwords, database files, or other private data in issues, commits, screenshots, or test fixtures.
- Use fictional/synthetic test data only.
- Keep changes focused and explain how you tested them.

## Suggested workflow

1. Fork the repository (or create a feature branch if you have collaborator access).
2. Create a branch with a descriptive name, such as `feature/export-improvements` or `fix/pdf-parser`.
3. Install dependencies and run the app locally:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python3 -m pip install -r requirements.txt
   streamlit run app.py
   ```

4. Make and test your changes with synthetic data.
5. Commit with a clear message and open a pull request describing the change, test steps, and any limitations.

## Health and privacy safeguards

This is an educational prototype, not a diagnostic product or production health-record service. Do not add features that imply a diagnosis, replace clinician judgment, or expose private user data. Any change involving authentication, data storage, file uploads, AI processing, or sharing should include a security and privacy review.
