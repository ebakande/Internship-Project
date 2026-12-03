import io
import re
import sqlite3
import hashlib
import hmac
import secrets
from datetime import date, datetime
from pathlib import Path

import fitz
import pandas as pd
import plotly.express as px
import streamlit as st

try:
    from PIL import Image
    import pytesseract
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False

DB_PATH = Path(__file__).parent / "health_data.db"
MAX_PDF_BYTES = 15 * 1024 * 1024

st.set_page_config(page_title="Health Data Trend Tracker", page_icon="🩺", layout="wide")

# -------------------- Database --------------------
def initialize_database():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS reports (
                report_id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                test_date TEXT NOT NULL,
                uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                user_id INTEGER REFERENCES users(user_id) ON DELETE CASCADE
            )
        """)
        # Migrate databases created by earlier single-user versions.
        report_columns = {row[1] for row in conn.execute("PRAGMA table_info(reports)").fetchall()}
        if "user_id" not in report_columns:
            conn.execute("ALTER TABLE reports ADD COLUMN user_id INTEGER REFERENCES users(user_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS test_results (
                result_id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_id INTEGER NOT NULL,
                test_name TEXT NOT NULL,
                value REAL NOT NULL,
                unit TEXT,
                reference_range TEXT,
                raw_line TEXT,
                FOREIGN KEY (report_id) REFERENCES reports(report_id) ON DELETE CASCADE
            )
        """)
        conn.commit()


def load_saved_results(user_id):
    with sqlite3.connect(DB_PATH) as conn:
        return pd.read_sql_query("""
            SELECT t.result_id, r.report_id, r.filename AS pdf_file,
                   r.test_date, r.uploaded_at, t.test_name, t.value,
                   t.unit, t.reference_range, t.raw_line
            FROM test_results t
            JOIN reports r ON r.report_id = t.report_id
            WHERE r.user_id = ?
            ORDER BY r.test_date, t.test_name
        """, conn, params=(int(user_id),))


def save_results(user_id, filename, test_date, reviewed_results):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        cur = conn.execute(
            "INSERT INTO reports (filename, test_date, user_id) VALUES (?, ?, ?)",
            (filename, test_date.isoformat(), int(user_id))
        )
        report_id = cur.lastrowid
        for _, row in reviewed_results.iterrows():
            conn.execute("""
                INSERT INTO test_results
                (report_id, test_name, value, unit, reference_range, raw_line)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                report_id, str(row["Test name"]).strip(), float(row["Value"]),
                str(row["Unit"]).strip(), str(row["Reference range"]).strip(),
                str(row["Raw PDF row"]).strip()
            ))
        conn.commit()
    return report_id


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 310000)
    return digest.hex(), salt


def verify_password(password, stored_hash, salt):
    candidate, _ = hash_password(password, salt)
    return hmac.compare_digest(candidate, stored_hash)


def authenticate_user(username, password):
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT user_id, username, password_hash, password_salt FROM users WHERE username = ? COLLATE NOCASE",
            (username.strip(),)
        ).fetchone()
    if row and verify_password(password, row[2], row[3]):
        return {"user_id": row[0], "username": row[1]}
    return None


def create_user(username, password):
    password_hash, salt = hash_password(password)
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, password_salt) VALUES (?, ?, ?)",
            (username.strip(), password_hash, salt)
        )
        user_id = cur.lastrowid
        # Claim any legacy single-user records for the first account only.
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1:
            conn.execute("UPDATE reports SET user_id = ? WHERE user_id IS NULL", (user_id,))
        conn.commit()
    return {"user_id": user_id, "username": username.strip()}


def build_pdf_report(data, username):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage, PageBreak
    import matplotlib.pyplot as plt

    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(letter), rightMargin=0.45*inch, leftMargin=0.45*inch, topMargin=0.45*inch, bottomMargin=0.45*inch)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="SmallNote", parent=styles["BodyText"], fontSize=8, leading=10, textColor=colors.HexColor("#555555")))
    story = [Paragraph("Health Data Trend Tracker", styles["Title"]),
             Paragraph(f"Personal health records summary · Prepared for {username}", styles["Normal"]),
             Paragraph(f"Generated {datetime.now().strftime('%B %d, %Y at %I:%M %p')}", styles["SmallNote"]), Spacer(1, 12)]
    if data.empty:
        story.append(Paragraph("No measurements are available for this report.", styles["BodyText"]))
    else:
        story.append(Paragraph(f"{len(data)} measurements across {data['report_id'].nunique()} reports and {data['test_name'].nunique()} test names.", styles["Heading2"]))
        rows = [["Date", "Test", "Result", "Unit", "Lab reference range", "Comparison", "Source report"]]
        for _, row in data.sort_values(["test_date", "test_name"]).iterrows():
            rows.append([str(row["test_date"])[:10], str(row["test_name"]), f"{float(row['value']):g}", str(row["unit"] or ""), str(row["reference_range"] or ""), status_label(float(row["value"]), row["reference_range"]), str(row["pdf_file"])])
        table = Table(rows, repeatRows=1, colWidths=[0.75*inch, 1.45*inch, 0.65*inch, 0.65*inch, 1.15*inch, 1.25*inch, 2.0*inch])
        table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#176B55")), ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"), ("FONTSIZE", (0,0), (-1,-1), 7), ("LEADING", (0,0), (-1,-1), 9), ("GRID", (0,0), (-1,-1), 0.35, colors.HexColor("#D9E2E0")), ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#F2F7F5")]), ("VALIGN", (0,0), (-1,-1), "TOP"), ("LEFTPADDING", (0,0), (-1,-1), 4), ("RIGHTPADDING", (0,0), (-1,-1), 4)]))
        story.extend([table, Spacer(1, 14)])
        # Include a compact trend chart for each test with at least two dated values.
        for test_name, group in data.groupby("test_name"):
            group = group.sort_values("test_date")
            units = {str(x).strip() for x in group["unit"].dropna() if str(x).strip()}
            if len(group) < 2 or len(units) > 1:
                continue
            fig, ax = plt.subplots(figsize=(7.5, 2.1))
            ax.plot(pd.to_datetime(group["test_date"]), group["value"], marker="o")
            ax.set_title(f"{test_name} trend ({next(iter(units), 'unit not recorded')})", fontsize=10)
            ax.set_ylabel("Result", fontsize=8)
            ax.tick_params(axis="both", labelsize=7)
            ax.grid(True, alpha=0.25)
            fig.tight_layout()
            img = io.BytesIO()
            fig.savefig(img, format="png", dpi=130, bbox_inches="tight")
            plt.close(fig)
            img.seek(0)
            story.extend([RLImage(img, width=6.5*inch, height=1.85*inch), Spacer(1, 8)])
    story.extend([Spacer(1, 10), Paragraph("Important: This document organizes user-entered or extracted information. It is not a diagnosis or treatment recommendation. Confirm all values and reference ranges against the original laboratory report and consult a qualified clinician for medical interpretation.", styles["SmallNote"])])
    doc.build(story)
    output.seek(0)
    return output.getvalue()


# -------------------- PDF extraction --------------------
def extract_pdf(pdf_bytes, use_ocr=False):
    page_texts = []
    page_words = []
    with fitz.open(stream=pdf_bytes, filetype="pdf") as pdf:
        for page_number, page in enumerate(pdf):
            page_texts.append(f"--- Page {page_number + 1} ---\n{page.get_text('text')}")
            words = page.get_text("words")
            # Scanned-page OCR is used only when selectable text is absent.
            if use_ocr and len(words) < 8:
                if not OCR_AVAILABLE:
                    raise RuntimeError("Install Pillow and pytesseract, plus the Tesseract program, to use OCR.")
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                image = Image.open(io.BytesIO(pix.tobytes("png")))
                ocr_data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
                words = []
                for i, token in enumerate(ocr_data["text"]):
                    token = token.strip()
                    if token and int(ocr_data["conf"][i]) > 25:
                        x, y = ocr_data["left"][i], ocr_data["top"][i]
                        words.append((x, y, x + ocr_data["width"][i], y + ocr_data["height"][i], token, 0, 0, 0))
            page_words.append((page_number + 1, words))
    return "\n".join(page_texts), page_words


def clean_cell(words):
    return " ".join(str(w) for w in words).strip()


def is_number_token(token):
    return bool(re.fullmatch(r"[-+]?\d[\d,]*(?:\.\d+)?", token.strip().replace("*", "")))


def parse_range_tokens(tokens):
    """Recognize ranges such as 70-99, 70–99, <200, and 40 or higher."""
    s = clean_cell(tokens).replace("−", "-")
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""
    if re.search(r"(?:<=|>=|<|>)\s*\d", s):
        return s
    if re.search(r"\d\s*(?:-|–|to)\s*\d", s, re.I):
        return s
    if re.search(r"\b(?:below|above|less than|greater than)\b", s, re.I):
        return s
    if re.search(r"\d+\s+or\s+(?:higher|lower)", s, re.I):
        return s
    return ""


def parse_pdf_results(page_words):
    """
    Reconstruct table rows from PDF word coordinates.
    Column positions are inferred from headings (Test, Result, Units, Reference).
    This avoids assuming that a complete lab result is on one text line.
    """
    results = []
    seen = set()

    for page_number, words in page_words:
        if not words:
            continue
        # Group words into visual rows using their vertical position.
        words = sorted(words, key=lambda w: (round(float(w[1]) / 3) * 3, float(w[0])))
        rows = []
        for word in words:
            x0, y0, x1, y1, token = word[:5]
            y = (float(y0) + float(y1)) / 2
            placed = False
            for row in rows:
                if abs(row["y"] - y) <= 3.2:
                    row["words"].append((float(x0), str(token)))
                    row["y"] = (row["y"] + y) / 2
                    placed = True
                    break
            if not placed:
                rows.append({"y": y, "words": [(float(x0), str(token))]})
        rows.sort(key=lambda r: r["y"])

        # Find column headings on this page; coordinates are the column anchors.
        header = None
        for row in rows:
            txt = " ".join(t.lower() for _, t in row["words"])
            if "test" in txt and "result" in txt and ("unit" in txt or "reference" in txt):
                anchors = {}
                for x, token in row["words"]:
                    low = token.lower().strip(":")
                    if low in {"test", "result", "units", "unit", "reference", "flag"}:
                        anchors.setdefault(low, x)
                if "test" in anchors and "result" in anchors:
                    test_x = anchors["test"]
                    result_x = anchors["result"]
                    unit_x = anchors.get("units", anchors.get("unit", result_x + 65))
                    ref_x = anchors.get("reference", unit_x + 65)
                    flag_x = anchors.get("flag", ref_x + 100)
                    header = (test_x, result_x, unit_x, ref_x, flag_x, row["y"])
                    break

        if header:
            test_x, result_x, unit_x, ref_x, flag_x, header_y = header
            b1 = (test_x + result_x) / 2
            b2 = (result_x + unit_x) / 2
            b3 = (unit_x + ref_x) / 2
            b4 = (ref_x + flag_x) / 2
            for row in rows:
                if row["y"] <= header_y + 3:
                    continue
                cells = [[], [], [], [], []]
                for x, token in sorted(row["words"]):
                    idx = 0 if x < b1 else 1 if x < b2 else 2 if x < b3 else 3 if x < b4 else 4
                    cells[idx].append(token)
                name = clean_cell(cells[0])
                value_tokens = [t for t in cells[1] if is_number_token(t)]
                if not name or not value_tokens:
                    continue
                value_token = value_tokens[0].replace(",", "").replace("*", "")
                try:
                    value = float(value_token)
                except ValueError:
                    continue
                unit = clean_cell(cells[2])
                ref = parse_range_tokens(cells[3])
                flag = clean_cell(cells[4])
                # Exclude headings/metadata and section labels.
                if name.lower() in {"test", "patient", "date", "page", "specimen"}:
                    continue
                raw = f"{name} | {value_token} | {unit} | {clean_cell(cells[3])} | {flag}"
                key = (name.casefold(), value, unit.casefold(), ref.casefold(), page_number)
                if key not in seen:
                    seen.add(key)
                    results.append({
                        "Include": True, "Test name": name, "Value": value,
                        "Unit": unit, "Reference range": ref, "Raw PDF row": raw
                    })

    # Fallback for simple PDFs where text is already one result per line.
    if not results:
        for page_number, words in page_words:
            by_y = {}
            for w in words:
                y = round(float(w[1]) / 3) * 3
                by_y.setdefault(y, []).append((float(w[0]), str(w[4])))
            for y, row_words in by_y.items():
                line = clean_cell([t for _, t in sorted(row_words)])
                m = re.match(r"^(.+?)\s+([-+]?\d[\d,]*(?:\.\d+)?)\s*(.*)$", line)
                if not m:
                    continue
                name, number, tail = m.groups()
                if len(name) > 65 or name.lower() in {"date", "page", "patient", "report"}:
                    continue
                value = float(number.replace(",", ""))
                parts = tail.split()
                range_idx = next((i for i in range(len(parts)) if parse_range_tokens(parts[i:])), None)
                unit = clean_cell(parts[:range_idx]) if range_idx is not None else tail
                ref = parse_range_tokens(parts[range_idx:]) if range_idx is not None else ""
                results.append({
                    "Include": True, "Test name": name.strip(), "Value": value,
                    "Unit": unit, "Reference range": ref, "Raw PDF row": line
                })
    return results


def find_report_date(text):
    patterns = [
        r"(?:collection date|date collected|specimen collected|test date)\s*[:\-]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
        r"(?:collection date|date collected|specimen collected|test date)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2})",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.I)
        if m:
            for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d"):
                try:
                    return datetime.strptime(m.group(1), fmt).date()
                except ValueError:
                    pass
    return None


def interpret_range(value, reference_range):
    raw = str(reference_range or "").strip().replace("–", "-").replace("−", "-")
    if not raw:
        return "Range unavailable"
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(?:-|to)\s*(-?\d+(?:\.\d+)?)\s*", raw, re.I)
    if m:
        low, high = map(float, m.groups())
        return "Below stated range" if value < low else "Above stated range" if value > high else "Within stated range"
    m = re.fullmatch(r"\s*(?:<|<=)\s*(-?\d+(?:\.\d+)?)\s*", raw)
    if m:
        limit = float(m.group(1))
        return "Within stated range" if value <= limit else "Above stated range"
    m = re.fullmatch(r"\s*(?:>|>=)\s*(-?\d+(?:\.\d+)?)\s*", raw)
    if m:
        limit = float(m.group(1))
        return "Within stated range" if value >= limit else "Below stated range"
    return "Review range manually"


# -------------------- Interface --------------------
initialize_database()

# -------------------- Local user authentication --------------------
if "authenticated_user" not in st.session_state:
    st.session_state["authenticated_user"] = None

if st.session_state["authenticated_user"] is None:
    st.markdown("## 🩺 HealthTrack")
    st.caption("Private, local health-record workspace")
    login_tab, signup_tab = st.tabs(["Sign in", "Create account"])
    with login_tab:
        with st.form("login_form"):
            login_name = st.text_input("Username")
            login_password = st.text_input("Password", type="password")
            login_submit = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if login_submit:
            user = authenticate_user(login_name, login_password)
            if user:
                st.session_state["authenticated_user"] = user
                st.rerun()
            else:
                st.error("Username or password was not recognized.")
    with signup_tab:
        st.info("Accounts are stored in this app's local SQLite database. This is suitable for a local prototype, not a public multi-user deployment.")
        with st.form("signup_form"):
            new_name = st.text_input("Choose a username", key="new_username")
            new_password = st.text_input("Create a password", type="password", key="new_password")
            confirm_password = st.text_input("Confirm password", type="password")
            signup_submit = st.form_submit_button("Create account", type="primary", use_container_width=True)
        if signup_submit:
            if len(new_name.strip()) < 3:
                st.error("Username must contain at least 3 characters.")
            elif len(new_password) < 12:
                st.error("Use a password with at least 12 characters.")
            elif new_password != confirm_password:
                st.error("The passwords do not match.")
            else:
                try:
                    st.session_state["authenticated_user"] = create_user(new_name, new_password)
                    st.success("Account created.")
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("That username is already taken. Choose another.")
    st.stop()

current_user = st.session_state["authenticated_user"]

# Keep the existing SQLite tables and columns so the upgraded app can use
# the user's existing health_data.db without deleting saved records.
st.markdown("""
<style>
.block-container {padding-top: 1.7rem; padding-bottom: 3rem; max-width: 1450px;}
[data-testid="stSidebar"] {border-right: 1px solid rgba(128,128,128,.18);}
[data-testid="stMetric"] {background: rgba(128,128,128,.07); padding: 16px 18px; border: 1px solid rgba(128,128,128,.12); border-radius: 14px;}
[data-testid="stMetricLabel"] p {font-size: .85rem;}
div[data-testid="stVerticalBlock"] div[data-testid="stAlert"] {border-radius: 12px;}
.hero {padding: 1.35rem 1.5rem; border-radius: 18px; background: linear-gradient(115deg, rgba(22,128,94,.16), rgba(66,153,225,.08)); border: 1px solid rgba(22,128,94,.2); margin-bottom: 1.2rem;}
.hero h1 {font-size: 2rem; margin: 0 0 .25rem 0;}
.hero p {margin: 0; color: var(--text-color); opacity: .78;}
.section-note {color: var(--text-color); opacity: .7; font-size: .9rem;}
</style>
""", unsafe_allow_html=True)


def categorize_test(name):
    n = str(name).lower()
    groups = {
        "Blood Count (CBC)": ["wbc", "white blood", "rbc", "red blood", "hemoglobin", "hematocrit", "platelet", "mcv", "mch", "mchc", "rdw", "neutrophil", "lymphocyte", "monocyte", "eosinophil", "basophil"],
        "Chemistry & Metabolic": ["glucose", "sodium", "potassium", "chloride", "carbon dioxide", "bicarbonate", "bun", "urea", "creatinine", "calcium", "albumin", "protein", "bilirubin", "alt", "ast", "alkaline phosphatase", "egfr"],
        "Cholesterol & Lipids": ["cholesterol", "hdl", "ldl", "triglyceride", "vldl"],
        "Thyroid": ["tsh", "thyroid", "t3", "t4", "free t4"],
        "Vitamins & Minerals": ["vitamin", "ferritin", "iron", "b12", "folate", "magnesium", "phosphorus", "zinc"],
        "Other Tests": []
    }
    for category, keywords in groups.items():
        if any(k in n for k in keywords):
            return category
    return "Other Tests"


def status_label(value, reference):
    result = interpret_range(float(value), reference)
    if result == "Within stated range":
        return "Within stated range"
    if result in ("Above stated range", "Below stated range"):
        return result
    return result


def safe_text(value):
    return "" if pd.isna(value) else str(value)


def get_reports(data):
    if data.empty:
        return pd.DataFrame(columns=["report_id", "pdf_file", "test_date", "uploaded_at", "measurements"])
    return (data.groupby(["report_id", "pdf_file", "test_date", "uploaded_at"], dropna=False)
            .agg(measurements=("result_id", "count"))
            .reset_index().sort_values("test_date", ascending=False))


st.sidebar.markdown("## 🩺 HealthTrack")
st.sidebar.caption("Personal health records & trends")
page = st.sidebar.radio(
    "WORKSPACE",
    ["Overview", "Health Records", "Test Results", "Trends & Charts", "AI Summary", "Upload Report", "Add Measurement", "Export & Data"],
    label_visibility="visible"
)
st.sidebar.divider()
st.sidebar.caption(f"Signed in as **{current_user['username']}**")
if st.sidebar.button("Sign out", use_container_width=True):
    st.session_state["authenticated_user"] = None
    st.rerun()
st.sidebar.caption("Records are stored locally in a SQLite database on this computer.")

st.markdown('<div class="hero"><h1>Health Data Trend Tracker</h1><p>Organize laboratory reports, review measurements, and understand changes over time.</p></div>', unsafe_allow_html=True)
st.warning("This is an informational prototype, not a medical device. PDF extraction may be inaccurate. Verify every result against the original report and discuss medical questions with a qualified clinician. Use fictional or de-identified records while testing.")

all_data = load_saved_results(current_user["user_id"])
if not all_data.empty:
    all_data["test_date"] = pd.to_datetime(all_data["test_date"], errors="coerce")
    all_data["value"] = pd.to_numeric(all_data["value"], errors="coerce")
    all_data["category"] = all_data["test_name"].apply(categorize_test)
    all_data = all_data.dropna(subset=["test_date", "value"])

# -------------------- Overview --------------------
if page == "Overview":
    st.subheader("Your health records at a glance")
    st.markdown('<p class="section-note">A simple overview of the information you have saved in this tracker.</p>', unsafe_allow_html=True)
    reports = get_reports(all_data)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Saved reports", f"{len(reports):,}")
    c2.metric("Measurements", f"{len(all_data):,}")
    c3.metric("Tests tracked", f"{all_data['test_name'].nunique() if not all_data.empty else 0:,}")
    c4.metric("Categories", f"{all_data['category'].nunique() if not all_data.empty else 0:,}")
    left, right = st.columns([1.25, 1])
    with left:
        st.markdown("### Recent reports")
        if reports.empty:
            st.info("No reports have been saved yet. Choose **Upload Report** to add your first PDF.")
        else:
            for _, report in reports.head(5).iterrows():
                with st.container(border=True):
                    a, b = st.columns([3, 1])
                    a.markdown(f"**📄 {report['pdf_file']}**")
                    a.caption(f"Report date: {report['test_date']} · {int(report['measurements'])} measurements")
                    b.caption(f"Report #{int(report['report_id'])}")
    with right:
        st.markdown("### Measurements by category")
        if all_data.empty:
            st.info("Category summaries will appear after you save results.")
        else:
            counts = all_data.groupby("category").size().reset_index(name="Measurements")
            fig = px.pie(counts, names="category", values="Measurements", hole=.58)
            fig.update_layout(height=300, margin=dict(l=5, r=5, t=10, b=10), legend_title_text="")
            st.plotly_chart(fig, use_container_width=True)
    st.markdown("### Recently recorded measurements")
    if not all_data.empty:
        recent = all_data.sort_values("test_date", ascending=False).head(8).copy()
        recent["test_date"] = recent["test_date"].dt.strftime("%b %d, %Y")
        recent["value_display"] = recent.apply(lambda r: f"{r['value']:g} {safe_text(r['unit'])}".strip(), axis=1)
        st.dataframe(recent[["test_date", "test_name", "value_display", "reference_range", "pdf_file"]].rename(columns={"test_date":"Date", "test_name":"Test", "value_display":"Result", "reference_range":"Lab reference range", "pdf_file":"Source report"}), use_container_width=True, hide_index=True)

# -------------------- Health Records --------------------
elif page == "Health Records":
    st.subheader("My Health Records")
    st.caption("Each uploaded PDF is saved as a report record, with its verified measurements linked to it.")
    reports = get_reports(all_data)
    if reports.empty:
        st.info("No saved reports yet. Upload a PDF to create your first record.")
    else:
        search = st.text_input("Search reports", placeholder="Search by PDF filename...")
        filtered = reports[reports["pdf_file"].str.contains(search, case=False, na=False)] if search else reports
        for _, report in filtered.iterrows():
            with st.expander(f"📄 {report['pdf_file']}  ·  {report['test_date']}  ·  {int(report['measurements'])} measurements", expanded=False):
                detail = all_data[all_data["report_id"] == report["report_id"]].copy()
                detail["Result"] = detail.apply(lambda r: f"{r['value']:g} {safe_text(r['unit'])}".strip(), axis=1)
                st.caption(f"Report ID: {int(report['report_id'])} · Uploaded: {report['uploaded_at']}")
                st.dataframe(detail[["test_name", "Result", "reference_range", "category"]].rename(columns={"test_name":"Test", "reference_range":"Lab reference range", "category":"Category"}), use_container_width=True, hide_index=True)
                if st.button("Delete this report and its measurements", key=f"delete_report_{int(report['report_id'])}"):
                    with sqlite3.connect(DB_PATH) as conn:
                        conn.execute("PRAGMA foreign_keys = ON")
                        conn.execute("DELETE FROM reports WHERE report_id = ? AND user_id = ?", (int(report["report_id"]), current_user["user_id"]))
                        conn.commit()
                    st.success("Report deleted.")
                    st.rerun()

# -------------------- Test Results --------------------
elif page == "Test Results":
    st.subheader("Test Results Library")
    st.caption("Browse your saved measurements by category, date, or test name.")
    if all_data.empty:
        st.info("No measurements saved yet.")
    else:
        f1, f2, f3 = st.columns(3)
        categories = ["All categories"] + sorted(all_data["category"].unique().tolist())
        cat = f1.selectbox("Category", categories)
        names = ["All tests"] + sorted(all_data["test_name"].unique().tolist())
        name = f2.selectbox("Test", names)
        query = f3.text_input("Search", placeholder="Search a result...")
        view = all_data.copy()
        if cat != "All categories": view = view[view["category"] == cat]
        if name != "All tests": view = view[view["test_name"] == name]
        if query: view = view[view["test_name"].str.contains(query, case=False, na=False) | view["pdf_file"].str.contains(query, case=False, na=False)]
        view = view.sort_values("test_date", ascending=False)
        view["Date"] = view["test_date"].dt.strftime("%b %d, %Y")
        view["Result"] = view.apply(lambda r: f"{r['value']:g} {safe_text(r['unit'])}".strip(), axis=1)
        view["Lab range comparison"] = view.apply(lambda r: status_label(r["value"], r["reference_range"]), axis=1)
        st.dataframe(view[["Date", "test_name", "Result", "reference_range", "Lab range comparison", "pdf_file"]].rename(columns={"test_name":"Test", "reference_range":"Lab reference range", "pdf_file":"Source report"}), use_container_width=True, hide_index=True)
        st.caption("Range comparisons are calculated only when the report provides a supported numeric reference range. They are not a diagnosis.")

# -------------------- Trends & Charts --------------------
elif page == "Trends & Charts":
    st.subheader("Trends & Charts")
    st.caption("Choose one measurement to review its history across report dates.")
    if all_data.empty:
        st.info("Save results from at least one report to start tracking trends.")
    else:
        test_names = sorted(all_data["test_name"].dropna().unique().tolist())
        selected_test = st.selectbox("Select a measurement", test_names)
        series = all_data[all_data["test_name"] == selected_test].sort_values("test_date").copy()
        units = sorted({str(x).strip() for x in series["unit"].dropna() if str(x).strip()})
        if len(units) > 1:
            st.warning("This measurement has been recorded with multiple units. Confirm the units are compatible before comparing values.")
        latest = series.iloc[-1]
        p, q, r = st.columns(3)
        p.metric("Most recent result", f"{latest['value']:g}")
        q.metric("Unit", safe_text(latest["unit"]) or "Not recorded")
        r.metric("Report date", latest["test_date"].strftime("%b %d, %Y"))
        fig = px.line(series, x="test_date", y="value", markers=True, hover_data=["unit", "reference_range", "pdf_file"], labels={"test_date":"Report date", "value":"Result"}, title=f"{selected_test} history")
        fig.update_layout(hovermode="x unified", height=420, margin=dict(l=15, r=15, t=55, b=15))
        st.plotly_chart(fig, use_container_width=True)
        st.markdown("### Measurement history")
        hist = series.copy()
        hist["Date"] = hist["test_date"].dt.strftime("%b %d, %Y")
        hist["Result"] = hist.apply(lambda x: f"{x['value']:g} {safe_text(x['unit'])}".strip(), axis=1)
        hist["Range comparison"] = hist.apply(lambda x: status_label(x["value"], x["reference_range"]), axis=1)
        st.dataframe(hist[["Date", "Result", "reference_range", "Range comparison", "pdf_file"]].rename(columns={"reference_range":"Lab reference range", "pdf_file":"Source report"}), use_container_width=True, hide_index=True)
        if len(series) == 1:
            st.info("Only one measurement is saved for this test. Add another report later to compare results over time.")

# -------------------- AI Summary --------------------
elif page == "AI Summary":
    st.subheader("AI-assisted report summary")
    st.caption("Get a plain-language explanation of selected measurements. This is educational, not medical advice.")
    if all_data.empty:
        st.info("Save at least one report before requesting a summary.")
    else:
        tests = sorted(all_data["test_name"].dropna().unique().tolist())
        selected = st.multiselect("Choose measurements to include", tests, default=tests[:min(8, len(tests))])
        summary_data = all_data[all_data["test_name"].isin(selected)].sort_values("test_date")
        st.dataframe(summary_data[["test_date", "test_name", "value", "unit", "reference_range"]], use_container_width=True, hide_index=True)
        st.warning("Privacy notice: If you enable AI, the selected measurement names, values, dates, units, and reference ranges will be sent to the AI provider configured with your API key. Do not proceed unless you are comfortable sharing this information. Avoid names, dates of birth, addresses, and other identifiers.")
        consent = st.checkbox("I understand and consent to sending only the selected measurements to the configured AI provider.")
        if st.button("Generate plain-language summary", type="primary", disabled=(not consent or summary_data.empty)):
            try:
                from openai import OpenAI
                api_key = st.secrets.get("OPENAI_API_KEY", "")
                if not api_key:
                    st.error("No OpenAI API key found. Add OPENAI_API_KEY to .streamlit/secrets.toml (see README).")
                else:
                    client = OpenAI(api_key=api_key)
                    records = summary_data[["test_date", "test_name", "value", "unit", "reference_range"]].copy()
                    records["test_date"] = records["test_date"].astype(str)
                    prompt_data = records.to_dict(orient="records")
                    response = client.responses.create(
                        model="gpt-4.1-mini",
                        instructions=("Explain the supplied laboratory measurements in clear, neutral language. "
                                      "Do not diagnose, predict disease, recommend treatment, or call a result healthy/unhealthy. "
                                      "Use the lab-provided reference range only when present. Explain that ranges vary by lab and context. "
                                      "Point out missing ranges, mixed units, or insufficient history. Encourage the user to confirm results with a clinician. "
                                      "Do not infer age, sex, pregnancy status, conditions, or symptoms."),
                        input="Summarize these user-selected measurements for educational understanding only:\n" + str(prompt_data)
                    )
                    st.markdown("### Your summary")
                    st.write(response.output_text)
                    st.caption("AI-generated explanation. Verify every measurement against the original report; this is not a diagnosis.")
            except ImportError:
                st.error("Install the OpenAI package with: python3 -m pip install openai")
            except Exception as exc:
                st.error(f"Could not generate summary: {exc}")

# -------------------- Upload Report --------------------
elif page == "Upload Report":
    st.subheader("Upload a Laboratory Report")
    st.caption("Upload a PDF, review the extracted measurements, correct any mistakes, and save only verified values.")
    uploaded_file = st.file_uploader("Choose a laboratory report (PDF)", type=["pdf"], help="Maximum file size: 15 MB")
    use_ocr = st.checkbox("Use OCR for scanned pages (requires Tesseract installed)", value=False)
    if uploaded_file is not None:
        pdf_bytes = uploaded_file.getvalue()
        if len(pdf_bytes) > MAX_PDF_BYTES:
            st.error("Please upload a PDF smaller than 15 MB.")
        elif st.button("Extract measurements", type="primary", use_container_width=True):
            try:
                extracted_text, page_words = extract_pdf(pdf_bytes, use_ocr)
                found = parse_pdf_results(page_words)
                detected_date = find_report_date(extracted_text)
                st.session_state["extracted_text"] = extracted_text
                st.session_state["review_df"] = pd.DataFrame(found)
                st.session_state["source_filename"] = uploaded_file.name
                st.session_state["suggested_date"] = detected_date
                st.session_state["upload_date"] = detected_date or date.today()
                st.session_state["upload_ready"] = True
            except Exception as exc:
                st.error(f"Could not process PDF: {exc}")
    if st.session_state.get("upload_ready"):
        if st.session_state.get("suggested_date"):
            st.success(f"Detected report date: {st.session_state['suggested_date']}")
        else:
            st.info("No report date was detected. Select the date shown on the laboratory report.")
        chosen_date = st.date_input("Date of test / collection", value=st.session_state["upload_date"], key="chosen_test_date")
        with st.expander("Preview extracted PDF text"):
            st.text(st.session_state.get("extracted_text", "")[:30000])
        review_df = st.session_state.get("review_df", pd.DataFrame())
        if review_df.empty:
            st.error("No measurements were detected. The PDF may use a different layout or may require OCR.")
        else:
            st.markdown(f"### Review {len(review_df)} possible measurement(s)")
            st.info("Check every test name, value, unit, and reference range against the original PDF. Uncheck any row that is not a test result.")
            edited = st.data_editor(review_df, key="review_editor", num_rows="dynamic", use_container_width=True, column_config={"Include":st.column_config.CheckboxColumn("Save", default=True), "Value":st.column_config.NumberColumn("Result value", format="%.4f"), "Test name":st.column_config.TextColumn("Test name", required=True), "Unit":st.column_config.TextColumn("Unit"), "Reference range":st.column_config.TextColumn("Lab reference range")})
            if st.button("Save verified measurements", type="primary", use_container_width=True):
                selected = edited[edited["Include"] == True].copy()
                selected["Value"] = pd.to_numeric(selected["Value"], errors="coerce")
                selected["Test name"] = selected["Test name"].fillna("").astype(str).str.strip()
                selected = selected.dropna(subset=["Value"])
                selected = selected[selected["Test name"] != ""]
                if selected.empty:
                    st.error("Select at least one valid measurement before saving.")
                else:
                    with sqlite3.connect(DB_PATH) as conn:
                        duplicate = conn.execute("SELECT report_id FROM reports WHERE filename = ? AND test_date = ? AND user_id = ?", (st.session_state["source_filename"], chosen_date.isoformat(), current_user["user_id"])).fetchone()
                    if duplicate:
                        st.warning(f"A report with this filename and date already exists (report #{duplicate[0]}). Check the Health Records page before saving to avoid duplicates.")
                    rid = save_results(current_user["user_id"], st.session_state["source_filename"], chosen_date, selected)
                    for key in ["extracted_text", "review_df", "source_filename", "suggested_date", "upload_date", "upload_ready"]:
                        st.session_state.pop(key, None)
                    st.success(f"Saved {len(selected)} verified measurement(s) as report #{rid}.")
                    st.rerun()

# -------------------- Manual Entry --------------------
elif page == "Add Measurement":
    st.subheader("Add a Measurement Manually")
    st.caption("Use this when you have a result that is not available in a PDF.")
    with st.form("manual_result_form", clear_on_submit=True):
        col1, col2 = st.columns(2)
        test_name = col1.text_input("Test / measurement name", placeholder="e.g. Glucose")
        value = col2.number_input("Result value", value=0.0, format="%.4f")
        col3, col4 = st.columns(2)
        unit = col3.text_input("Unit", placeholder="e.g. mg/dL")
        reference = col4.text_input("Lab reference range (optional)", placeholder="e.g. 70-99")
        test_day = st.date_input("Date of test", value=date.today())
        source = st.text_input("Source / note", value="Manual entry")
        submitted = st.form_submit_button("Save measurement", type="primary", use_container_width=True)
    if submitted:
        if not test_name.strip():
            st.error("Enter a test name.")
        else:
            manual = pd.DataFrame([{"Test name":test_name.strip(), "Value":float(value), "Unit":unit.strip(), "Reference range":reference.strip(), "Raw PDF row":source.strip()}])
            rid = save_results(current_user["user_id"], source.strip() or "Manual entry", test_day, manual)
            st.success(f"Measurement saved as report #{rid}.")

# -------------------- Export & Data --------------------
elif page == "Export & Data":
    st.subheader("Export & Data Management")
    st.caption("Download a copy of your saved measurements for your own records.")
    if all_data.empty:
        st.info("There is no saved data to export yet.")
    else:
        st.metric("Available measurements", len(all_data))
        csv_data = all_data.drop(columns=["category"], errors="ignore").to_csv(index=False).encode("utf-8")
        st.download_button("⬇️ Download all measurements (CSV)", csv_data, "health_data_tracker_export.csv", "text/csv", type="primary", use_container_width=True)
        st.markdown("### Professional PDF report")
        st.caption("Create a printable report containing your saved measurements, lab reference ranges, range comparisons, and charts for tests with multiple dated results and matching units.")
        pdf_bytes = build_pdf_report(all_data, current_user["username"])
        st.download_button("📄 Download health summary (PDF)", pdf_bytes, "health_data_summary.pdf", "application/pdf", use_container_width=True)
        st.markdown("### Database location")
        st.code(str(DB_PATH), language="text")
        st.caption("The SQLite database is stored in the same folder as app.py. Make a secure backup of health_data.db before moving or updating the project. CSV exports do not include the original PDF files.")
        with st.expander("Privacy and safety reminders"):
            st.markdown("- Keep the project folder on a device you control.\n- Do not publish the app publicly without adding authentication and secure storage.\n- Do not upload identifiable health information while testing.\n- Back up the database securely and limit who can access it.\n- The app organizes information; it does not diagnose conditions or recommend treatment.")
