# Health Data Trend Tracker

A Python + Streamlit prototype for uploading laboratory PDF reports, reviewing extracted measurements, organizing results, tracking changes over time, and exporting reports.

## Features

- Local user accounts with salted PBKDF2 password hashes
- PDF upload and assisted extraction of laboratory measurements
- Review and organize results by report and test
- Manual measurement entry
- Interactive measurement trend charts
- Optional AI-assisted plain-language summaries (requires your own API key and explicit consent)
- PDF report generation

## Technology

Python, Streamlit, SQLite, Pandas, PyMuPDF, Plotly, ReportLab, and the OpenAI Python SDK (optional AI feature).

## Important: prototype and health-data safety

**This project is a development/educational prototype. It is not a medical device, diagnostic service, HIPAA-compliant platform, or production-ready multi-user health-record system.**

- Do not upload real patient information or identifiable health records to a public demo.
- Use only fictional/synthetic data when testing a publicly hosted instance.
- The app uses a local SQLite database (`health_data.db`). Streamlit Community Cloud's local filesystem is not a durable shared database for a public multi-user service; data can be lost on restart/redeployment, and this setup is not suitable for shared real-user records.
- The app's local accounts do not provide production-grade identity management, encryption at rest, MFA, rate limiting, or security monitoring.
- Before accepting real users or health data, replace local SQLite storage with a properly secured persistent database and file storage, implement production authentication/authorization and encryption, and complete an appropriate privacy/security review.
- AI summaries are optional and educational, may be inaccurate, and are not medical advice. The selected measurement information is sent to the configured AI provider only after the user consents. Review that provider's current privacy and retention terms first.
- Never commit API keys, passwords, uploaded reports, exports, or `health_data.db` to GitHub.

## Run locally (macOS)

Use Python 3.10 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
streamlit run app.py
```

Open the local URL shown in Terminal (normally `http://localhost:8501`).

## Optional AI summaries

The app works without an API key. AI summaries require your own OpenAI API key and may incur usage charges.

1. Create `.streamlit/secrets.toml` (the folder and file are ignored by Git).
2. Add:

   ```toml
   OPENAI_API_KEY = "your-api-key"
   ```
3. Restart Streamlit.

Do not commit `secrets.toml` or paste your API key into source code.

## Publish the source on GitHub

1. Create a new GitHub repository. Choose **Public** if you want anyone to view and fork it, or **Private** if you want to invite selected collaborators only.
2. Do not upload `health_data.db`, PDFs, exports, `.venv`, or `.streamlit/secrets.toml`.
3. From this project folder, run:

   ```bash
   git init
   git add .
   git status
   git commit -m "Initial Health Data Trend Tracker release"
   git branch -M main
   git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git
   git push -u origin main
   ```

4. Replace the example remote URL with the HTTPS URL from your own GitHub repository.
5. Invite collaborators in GitHub under **Settings → Collaborators** (personal repository) or **Settings → Collaborators and teams** (organization repository). For open-source contributions, contributors can fork the repository and submit pull requests.

## Optional public demo with Streamlit Community Cloud

A hosted demo is useful for showing the interface, but **do not use this SQLite prototype for real multi-user health data**.

1. Push the source to GitHub first.
2. Sign in to Streamlit Community Cloud with GitHub and authorize access to the repository.
3. Create an app, select this repository, branch `main`, and main file `app.py`.
4. Add `OPENAI_API_KEY` in the app's **Settings → Secrets** only if you want AI summaries enabled. Do not add a key to GitHub.
5. Deploy and test using fictional records only.

Hosting does not automatically make the app secure or provide durable shared storage. For a real public service, first design and test a production architecture with persistent storage, authentication, authorization, backups, encryption, and privacy controls.

## Existing local data

If upgrading an earlier local installation, back up `health_data.db` before replacing code. Keep the database outside GitHub. Follow the migration instructions from the version-specific setup notes and verify records locally before deleting any backup.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the suggested workflow for issues, branches, and pull requests.

## License

No license has been selected yet. Add a license only after deciding how you want others to use, modify, and redistribute this project.
