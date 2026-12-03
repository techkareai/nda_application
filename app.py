import streamlit as st
import psycopg2
from psycopg2.extras import RealDictCursor
import hashlib
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
from datetime import datetime, timezone
import pandas as pd
import re

# ==========================================
# PAGE CONFIG
# ==========================================
st.set_page_config(
    page_title="TechKareAI Team NDA & Idea Vault",
    page_icon="🔒",
    layout="wide"
)

# ==========================================
# POSTGRESQL (SUPABASE) CONNECTION & HELPERS
# ==========================================
def get_db_url() -> str:
    try:
        return st.secrets["postgres"]["url"]
    except Exception as e:
        st.error(f"Missing `[postgres] url` in Streamlit Secrets: {e}")
        st.stop()

def get_app_url() -> str:
    try:
        return st.secrets["admin"].get("app_url", "your Streamlit App URL")
    except Exception:
        return "your Streamlit App URL"

def get_conn():
    return psycopg2.connect(get_db_url(), cursor_factory=RealDictCursor)

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def utc_now_str(include_seconds: bool = False) -> str:
    fmt = "%Y-%m-%d %H:%M:%S UTC" if include_seconds else "%Y-%m-%d %H:%M UTC"
    return datetime.now(timezone.utc).strftime(fmt)

def init_db():
    conn = get_conn()
    try:
        with conn:
            with conn.cursor() as c:
                # 1. Allowlisted emails added by Admin
                c.execute("""
                    CREATE TABLE IF NOT EXISTS allowed_emails (
                        email TEXT PRIMARY KEY,
                        added_by TEXT,
                        added_at TEXT
                    )
                """)

                # 2. Registered Users
                c.execute("""
                    CREATE TABLE IF NOT EXISTS users (
                        email TEXT PRIMARY KEY,
                        full_name TEXT NOT NULL,
                        city_address TEXT NOT NULL DEFAULT 'Not Provided',
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'member',
                        nda_signed INTEGER NOT NULL DEFAULT 0,
                        signed_name TEXT,
                        signed_at TEXT
                    )
                """)

                c.execute("""
                    ALTER TABLE users
                    ADD COLUMN IF NOT EXISTS city_address TEXT NOT NULL DEFAULT 'Not Provided'
                """)

                # 3. Submitted Ideas
                c.execute("""
                    CREATE TABLE IF NOT EXISTS ideas (
                        id SERIAL PRIMARY KEY,
                        title TEXT NOT NULL,
                        category TEXT NOT NULL,
                        description TEXT NOT NULL,
                        author_email TEXT NOT NULL,
                        author_name TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)

                # 4. NDA Settings
                c.execute("""
                    CREATE TABLE IF NOT EXISTS nda_settings (
                        id INTEGER PRIMARY KEY,
                        effective_date TEXT NOT NULL,
                        term_years TEXT NOT NULL,
                        governing_law TEXT NOT NULL
                    )
                """)

                default_effective_date = datetime.now(timezone.utc).strftime("%B %d, %Y")
                c.execute(
                    """INSERT INTO nda_settings (id, effective_date, term_years, governing_law)
                       VALUES (1, %s, %s, %s)
                       ON CONFLICT (id) DO NOTHING""",
                    (default_effective_date, "25", "India")
                )

                # Seed Admin
                try:
                    admin_email = st.secrets["admin"]["email"].strip().lower()
                    admin_pass = st.secrets["admin"]["password"]
                    admin_name = st.secrets["admin"].get("name", "Admin")
                    admin_city = st.secrets["admin"].get("city_address", "Coimbatore, Tamil Nadu, India")
                except Exception:
                    admin_email = "admin@example.com"
                    admin_pass = "admin123"
                    admin_name = "Default Admin"
                    admin_city = "Coimbatore, Tamil Nadu, India"

                now_str = utc_now_str()
                c.execute(
                    """INSERT INTO allowed_emails (email, added_by, added_at)
                       VALUES (%s, %s, %s)
                       ON CONFLICT (email) DO NOTHING""",
                    (admin_email, "SYSTEM", now_str)
                )
                c.execute(
                    """INSERT INTO users (email, full_name, city_address, password_hash, role, nda_signed)
                       VALUES (%s, %s, %s, %s, 'admin', 0)
                       ON CONFLICT (email) DO NOTHING""",
                    (admin_email, admin_name, admin_city, hash_password(admin_pass))
                )
    finally:
        conn.close()

init_db()

# ==========================================
# FULL 9-SECTION NDA DOCUMENT GENERATOR
# ==========================================
def fetch_nda_context():
    """Fetches current parties and NDA settings from Supabase."""
    conn = get_conn()
    try:
        with conn.cursor() as c:
            c.execute("""
                SELECT
                    a.email,
                    u.full_name,
                    u.city_address,
                    u.nda_signed,
                    u.signed_name,
                    u.signed_at
                FROM allowed_emails a
                LEFT JOIN users u ON a.email = u.email
                ORDER BY a.added_at ASC, a.email ASC
            """)
            parties_rows = c.fetchall()

            c.execute("SELECT * FROM nda_settings WHERE id = 1")
            settings = c.fetchone()
    finally:
        conn.close()
    return parties_rows, settings

def get_nda_text(parties_rows: list[dict], settings: dict, plain_text: bool = False) -> str:
    if parties_rows:
        party_lines = []
        for p in parties_rows:
            name = p.get("full_name") or f"[Pending Registration: {p['email']}]"
            city = p.get("city_address") or "[City/Address Pending]"
            if plain_text:
                party_lines.append(f"- {name}, residing at {city} ({p['email']})")
            else:
                party_lines.append(f"* **{name}**, residing at {city} (`{p['email']}`)")
        parties_formatted = "\n".join(party_lines)
    else:
        parties_formatted = "- [Team Members Pending Registration]"

    sig_blocks = []
    for idx, p in enumerate(parties_rows, start=1):
        name = p.get("full_name") or p["email"]
        if p.get("nda_signed") == 1:
            if plain_text:
                sig_val = f"/s/ {p.get('signed_name')} (Verified Electronic Signature)"
            else:
                sig_val = f"`/s/ {p.get('signed_name')}` (Verified Electronic Signature)"
            printed_val = p.get("signed_name") or name
            date_val = p.get("signed_at") or "-"
        else:
            sig_val = "___________________________ (Pending Signature)"
            printed_val = name
            date_val = "________________________________"

        if plain_text:
            sig_blocks.append(
                f"Team Member {idx}\n"
                f"Signature: {sig_val}\n"
                f"Printed Name: {printed_val}\n"
                f"Date: {date_val}"
            )
        else:
            sig_blocks.append(
                f"**Team Member {idx}**  \n"
                f"Signature: {sig_val}  \n"
                f"Printed Name: {printed_val}  \n"
                f"Date: {date_val}"
            )

    signatures_formatted = "\n\n".join(sig_blocks) if sig_blocks else "No team members added yet."

    md_doc = f"""### MUTUAL NON-DISCLOSURE AND NON-USE AGREEMENT

**Effective Date:** {settings['effective_date']}

**1. The Parties**  
This Mutual Non-Disclosure and Non-Use Agreement ("Agreement") is entered into by and among the undersigned individuals (each a **"Team Member"** and collectively the **"Team"**):  
{parties_formatted}

**2. Purpose**  
The Team is meeting to brainstorm, evaluate, and explore potential startup concepts, product ideas, and business opportunities (the **"Purpose"**). During these discussions, any Team Member may disclose confidential information (as a **"Discloser"**) to the other Team Members (each a **"Recipient"**).

**3. Definition of Confidential Information**  
"Confidential Information" means any non-public business idea, technical concept, software architecture, prototype, design, market research, customer insight, financial projection, or business plan shared by a Team Member during Team discussions, whether disclosed orally, visually, or in writing.

**4. Strict Non-Disclosure and Non-Use Obligations**  
Each Recipient agrees to:
* **Keep Ideas Secret:** Hold all Confidential Information in strict confidence and not share, publish, or disclose it to any third party outside the Team without the Discloser's prior written consent.
* **No Unauthorized Use (Non-Use):** Use Confidential Information **solely** to evaluate or collaborate on the Purpose as part of the Team. No Team Member may take, develop, commercialize, or use another Team Member’s Confidential Information for their own personal benefit, for a separate business, or with any outside party without a separate written agreement signed by the Discloser.

**5. Exclusions**  
Confidential Information does not include information that:
* Is or becomes publicly available without a breach of this Agreement;
* Was already known by a Recipient prior to disclosure by the Discloser, as proven by dated written records; or
* Is independently developed by a Recipient without any reference to or use of the Discloser's Confidential Information.

**6. Intellectual Property (IP) Ownership**  
* **Retention of Rights:** Sharing an idea does not transfer ownership. Each Discloser retains 100% of all right, title, and interest in and to their own Confidential Information and pre-existing intellectual property.
* **No Implied License:** Nothing in this Agreement grants any Team Member a license, partnership, or equity stake in another Team Member's idea. If the Team decides to launch a venture based on a specific idea, the Team will negotiate and sign a separate Founder or IP Assignment Agreement.

**7. Term and Duration**  
This Agreement covers disclosures made from the Effective Date until terminated in writing by any Team Member. Each Recipient's obligations of confidentiality and non-use shall survive termination and remain binding for **{settings['term_years']}** years from the date of disclosure.

**8. Remedies**  
The Team acknowledges that unauthorized use or disclosure of an idea would cause irreparable harm that money damages alone cannot fix. Therefore, a Discloser is entitled to seek injunctive relief (a court order stopping unauthorized use) in addition to any other legal remedies available.

**9. Governing Law**  
This Agreement shall be governed by and construed in accordance with the laws of **{settings['governing_law']}**.

---

**AGREED AND ACCEPTED BY:**

{signatures_formatted}
"""
    if plain_text:
        clean = re.sub(r"\*\*(.*?)\*\*", r"\1", md_doc)
        clean = clean.replace("### ", "").replace("---", "=" * 60)
        return clean
    return md_doc

# ==========================================
# EMAIL NOTIFICATION ENGINE
# ==========================================
def get_smtp_creds():
    try:
        return (
            st.secrets["smtp"]["server"],
            int(st.secrets["smtp"]["port"]),
            st.secrets["smtp"]["sender_email"],
            st.secrets["smtp"]["sender_password"],
        )
    except Exception:
        return None

def send_invite_email(invitee_email: str, invited_by: str):
    """Sends a signup invitation email when Admin adds an email to the allowlist."""
    creds = get_smtp_creds()
    if not creds:
        return False, "SMTP secrets not configured. Email added to allowlist, but invite email was not sent."

    smtp_server, smtp_port, sender_email, sender_password = creds
    app_url = get_app_url()

    subject = "Invitation: Join the TechKareAI Team NDA & Idea Vault"
    body = f"""Hello,

You have been invited by {invited_by} to join the TechKareAI Team NDA & Idea Vault.

Next Steps:
1. Open the portal: {app_url}
2. Go to the "Create Account (Invited Members)" tab.
3. Register using this exact email address ({invitee_email}), your Full Legal Name, and your City/Address.
4. Review and digitally sign the Mutual Non-Disclosure and Non-Use Agreement to unlock the Team Idea Vault.

Regards,
TechKareAI Team NDA & Idea Vault System
"""
    try:
        server = smtplib.SMTP(smtp_server, smtp_port)
        server.starttls()
        server.login(sender_email, sender_password)

        msg = MIMEMultipart()
        msg["From"] = sender_email
        msg["To"] = invitee_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))
        server.sendmail(sender_email, invitee_email, msg.as_string())
        server.quit()
        return True, f"Invitation email sent to `{invitee_email}`."
    except Exception as e:
        return False, f"Email added to allowlist, but invite email failed: {e}"

def send_nda_signed_notifications(signer_name: str, signer_email: str, signed_at: str):
    """Sends the COMPLETE signed NDA form (in body + attachment) to all users including Admin."""
    creds = get_smtp_creds()
    if not creds:
        return False, "SMTP secrets not configured. Signature saved in Supabase, but emails were not sent."

    smtp_server, smtp_port, sender_email, sender_password = creds

    conn = get_conn()
    try:
        with conn.cursor() as c:
            c.execute("SELECT email FROM users")
            user_emails = {row["email"] for row in c.fetchall()}
            c.execute("SELECT email FROM allowed_emails")
            allowed_emails = {row["email"] for row in c.fetchall()}
    finally:
        conn.close()

    recipients = sorted(user_emails.union(allowed_emails))
    if not recipients:
        return False, "No recipient emails found."

    parties_rows, settings = fetch_nda_context()
    complete_signed_nda = get_nda_text(parties_rows, settings, plain_text=True)

    subject = f"Executed Mutual NDA: Signed by {signer_name}"
    body = f"""Hello Team,

{signer_name} ({signer_email}) has digitally signed the Mutual Non-Disclosure and Non-Use Agreement on {signed_at}.

Attached to this email (and reproduced in full below) is the complete Mutual Non-Disclosure and Non-Use Agreement reflecting all current team signatures.

============================================================
COMPLETE EXECUTED AGREEMENT
============================================================

{complete_signed_nda}
"""

    try:
        server = smtplib.SMTP(smtp_server, smtp_port)
        server.starttls()
        server.login(sender_email, sender_password)

        for recipient in recipients:
            msg = MIMEMultipart()
            msg["From"] = sender_email
            msg["To"] = recipient
            msg["Subject"] = subject
            msg.attach(MIMEText(body, "plain"))

            attachment = MIMEApplication(complete_signed_nda.encode("utf-8"), Name="Executed_Mutual_NDA.txt")
            attachment["Content-Disposition"] = 'attachment; filename="Executed_Mutual_NDA.txt"'
            msg.attach(attachment)

            server.sendmail(sender_email, recipient, msg.as_string())

        server.quit()
        return True, f"Complete signed NDA form emailed to {len(recipients)} team members."
    except Exception as e:
        return False, f"Signature saved in Supabase, but email delivery failed: {e}"

def send_resign_request_email(target_emails: list[str], reason: str):
    """Notifies users that Admin has requested a new signature on the NDA."""
    creds = get_smtp_creds()
    if not creds:
        return False, "Signature status reset in Supabase, but SMTP secrets are not configured to send emails."

    smtp_server, smtp_port, sender_email, sender_password = creds
    app_url = get_app_url()

    subject = "Action Required: Please Re-Sign the Updated Team Mutual NDA"
    body = f"""Hello Team Member,

The Team Admin has requested that you review and re-sign the Mutual Non-Disclosure and Non-Use Agreement.

Reason / Note from Admin:
{reason}

Your access to the Team Idea Vault is temporarily paused until your updated signature is recorded.

Please sign in and complete your signature here:
{app_url}

Regards,
TechKareAI Team NDA & Idea Vault System
"""
    try:
        server = smtplib.SMTP(smtp_server, smtp_port)
        server.starttls()
        server.login(sender_email, sender_password)

        for recipient in target_emails:
            msg = MIMEMultipart()
            msg["From"] = sender_email
            msg["To"] = recipient
            msg["Subject"] = subject
            msg.attach(MIMEText(body, "plain"))
            server.sendmail(sender_email, recipient, msg.as_string())

        server.quit()
        return True, f"Re-signature request sent to {len(target_emails)} member(s)."
    except Exception as e:
        return False, f"Signature status reset, but email delivery failed: {e}"

# ==========================================
# SESSION STATE MANAGEMENT
# ==========================================
if "user_email" not in st.session_state:
    st.session_state.user_email = None

def get_current_user():
    if not st.session_state.user_email:
        return None
    conn = get_conn()
    try:
        with conn.cursor() as c:
            c.execute("SELECT * FROM users WHERE email = %s", (st.session_state.user_email,))
            return c.fetchone()
    finally:
        conn.close()

# ==========================================
# AUTHENTICATION VIEW (LOGIN & REGISTER)
# ==========================================
def render_auth_page():
    st.title("🔒 TechKareAI Team NDA & Idea Vault")
    st.caption("Sign the Mutual Non-Disclosure & Non-Use Agreement before viewing or pitching startup ideas.")

    tab_login, tab_register = st.tabs(["Sign In", "Create Account (Invited Members)"])

    with tab_login:
        with st.form("login_form"):
            email = st.text_input("Email Address").strip().lower()
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign In", use_container_width=True)

            if submitted:
                conn = get_conn()
                try:
                    with conn.cursor() as c:
                        c.execute(
                            "SELECT * FROM users WHERE email = %s AND password_hash = %s",
                            (email, hash_password(password))
                        )
                        user = c.fetchone()
                finally:
                    conn.close()

                if user:
                    st.session_state.user_email = user["email"]
                    st.rerun()
                else:
                    st.error("Invalid email or password.")

    with tab_register:
        st.info("Only email addresses pre-approved by the Admin can register an account.")
        with st.form("register_form"):
            reg_name = st.text_input("Full Legal Name (appears in Section 1 & Signature)")
            reg_city = st.text_input(
                "City / Residential Address (appears in Section 1 of the NDA)",
                placeholder="e.g., India"
            )
            reg_email = st.text_input("Invited Email Address").strip().lower()
            reg_pass = st.text_input("Create Password", type="password")
            reg_pass_confirm = st.text_input("Confirm Password", type="password")
            reg_btn = st.form_submit_button("Create Account", use_container_width=True)

            if reg_btn:
                if not reg_name.strip() or not reg_city.strip() or not reg_email or not reg_pass:
                    st.warning("All fields (including City / Address for the NDA) are required.")
                elif reg_pass != reg_pass_confirm:
                    st.error("Passwords do not match.")
                else:
                    conn = get_conn()
                    try:
                        with conn:
                            with conn.cursor() as c:
                                c.execute("SELECT * FROM allowed_emails WHERE email = %s", (reg_email,))
                                allowed = c.fetchone()

                                c.execute("SELECT * FROM users WHERE email = %s", (reg_email,))
                                existing = c.fetchone()

                                if not allowed:
                                    st.error("This email is not on the Admin invite list. Ask your Admin to add your email first.")
                                elif existing:
                                    st.warning("An account already exists for this email. Please sign in.")
                                else:
                                    c.execute(
                                        """INSERT INTO users (email, full_name, city_address, password_hash, role, nda_signed)
                                           VALUES (%s, %s, %s, %s, 'member', 0)""",
                                        (reg_email, reg_name.strip(), reg_city.strip(), hash_password(reg_pass))
                                    )
                                    st.success("Account created! Switch to the 'Sign In' tab to log in and sign the NDA.")
                    finally:
                        conn.close()

# ==========================================
# MAIN APPLICATION VIEW
# ==========================================
def render_dashboard(user):
    with st.sidebar:
        st.subheader(f"👤 {user['full_name']}")
        st.caption(f"{user['email']} • Role: **{user['role'].upper()}**")
        st.caption(f"📍 {user['city_address']}")

        if user["nda_signed"]:
            st.success("✅ Mutual NDA Signed")
        else:
            st.warning("⚠️ NDA Signature Required")

        st.divider()
        menu_options = ["📜 Mutual NDA & Sign", "💡 Team Idea Vault"]
        if user["role"] == "admin":
            menu_options.append("⚙️ Admin Panel")

        choice = st.radio("Navigation", menu_options)

        st.divider()
        if st.button("Log Out", use_container_width=True):
            st.session_state.user_email = None
            st.rerun()

    # ------------------------------------------
    # TAB 1: MUTUAL NDA & SIGNATURE
    # ------------------------------------------
    if choice == "📜 Mutual NDA & Sign":
        st.header("Mutual Non-Disclosure and Non-Use Agreement")

        parties_rows, settings = fetch_nda_context()
        nda_markdown = get_nda_text(parties_rows, settings, plain_text=False)
        nda_plain = get_nda_text(parties_rows, settings, plain_text=True)

        with st.container(border=True):
            st.markdown(nda_markdown)

        st.download_button(
            label="⬇️ Download Complete NDA Form (.txt)",
            data=nda_plain,
            file_name="Mutual_NDA_Agreement.txt",
            mime="text/plain"
        )

        st.divider()

        if user["nda_signed"]:
            st.success(
                f"**Signed electronically by {user['signed_name']}** on `{user['signed_at']}`."
            )
            st.info("You now have full access to the **Team Idea Vault** in the sidebar.")
        else:
            st.subheader("Electronic Signature")
            st.write("Review all 9 clauses above and type your full legal name below to execute this Agreement.")

            with st.form("sign_nda_form"):
                city_confirm = st.text_input(
                    "Confirm City / Residential Address (Section 1)",
                    value=user["city_address"]
                )
                agree_check = st.checkbox(
                    "I have read and agree to be bound by all terms of the Mutual Non-Disclosure and Non-Use Agreement."
                )
                typed_sig = st.text_input(
                    "Type Full Legal Name as Digital Signature",
                    placeholder=user["full_name"]
                )
                sign_btn = st.form_submit_button("✍️ Sign NDA & Email Complete Form to Team", type="primary")

                if sign_btn:
                    if not agree_check:
                        st.error("Please check the agreement box first.")
                    elif len(typed_sig.strip()) < 2 or not city_confirm.strip():
                        st.error("Please enter both your City/Address and your full legal name.")
                    else:
                        timestamp = utc_now_str(include_seconds=True)
                        conn = get_conn()
                        try:
                            with conn:
                                with conn.cursor() as c:
                                    c.execute(
                                        """UPDATE users
                                           SET city_address = %s,
                                               nda_signed = 1,
                                               signed_name = %s,
                                               signed_at = %s
                                           WHERE email = %s""",
                                        (city_confirm.strip(), typed_sig.strip(), timestamp, user["email"])
                                    )
                        finally:
                            conn.close()

                        with st.spinner("Recording signature and emailing complete signed NDA to all team members..."):
                            ok, msg = send_nda_signed_notifications(
                                typed_sig.strip(), user["email"], timestamp
                            )
                        if ok:
                            st.success(f"NDA Signed! {msg}")
                        else:
                            st.warning(msg)
                        st.rerun()

    # ------------------------------------------
    # TAB 2: TEAM IDEA VAULT (GATED BY NDA)
    # ------------------------------------------
    elif choice == "💡 Team Idea Vault":
        st.header("💡 Protected Team Idea Vault")

        if not user["nda_signed"]:
            st.error("🔒 Access Restricted: You must sign (or re-sign) the Mutual NDA before viewing or submitting ideas.")
            st.write("Go to **📜 Mutual NDA & Sign** in the left menu to complete your signature.")
            return

        with st.expander("➕ Submit a New Startup Idea", expanded=False):
            with st.form("new_idea_form", clear_on_submit=True):
                idea_title = st.text_input("Idea Title / Concept Name")
                idea_cat = st.selectbox(
                    "Category",
                    ["SaaS / B2B", "AI & Automation", "FinTech", "Consumer App", "Hardware / IoT", "Other"]
                )
                idea_desc = st.text_area(
                    "Problem, Solution & Core Value Proposition",
                    height=150,
                    placeholder="Describe the problem you are solving, your target users, and how it works..."
                )
                submit_idea = st.form_submit_button("Publish Idea to Vault", type="primary")

                if submit_idea:
                    if not idea_title.strip() or not idea_desc.strip():
                        st.warning("Please provide both a title and description.")
                    else:
                        now_str = utc_now_str()
                        conn = get_conn()
                        try:
                            with conn:
                                with conn.cursor() as c:
                                    c.execute(
                                        """INSERT INTO ideas (title, category, description, author_email, author_name, created_at)
                                           VALUES (%s, %s, %s, %s, %s, %s)""",
                                        (
                                            idea_title.strip(),
                                            idea_cat,
                                            idea_desc.strip(),
                                            user["email"],
                                            user["full_name"],
                                            now_str
                                        )
                                    )
                        finally:
                            conn.close()
                        st.success("Idea timestamped and added to the vault!")
                        st.rerun()

        conn = get_conn()
        try:
            with conn.cursor() as c:
                c.execute("SELECT * FROM ideas ORDER BY id DESC")
                ideas = c.fetchall()
        finally:
            conn.close()

        st.subheader(f"Shared Ideas ({len(ideas)})")
        if not ideas:
            st.info("No ideas submitted yet. Click 'Submit a New Startup Idea' above to pitch the first one!")
        else:
            for idea in ideas:
                with st.container(border=True):
                    col1, col2 = st.columns([4, 1])
                    with col1:
                        st.markdown(f"### {idea['title']}")
                    with col2:
                        st.caption(f"🏷️ `{idea['category']}`")
                    st.write(idea["description"])
                    st.caption(
                        f"🛡️ **Original Creator (IP Owner):** {idea['author_name']} ({idea['author_email']}) • "
                        f"🕒 Timestamp: `{idea['created_at']}`"
                    )

    # ------------------------------------------
    # TAB 3: ADMIN PANEL
    # ------------------------------------------
    elif choice == "⚙️ Admin Panel" and user["role"] == "admin":
        st.header("⚙️ Admin Team & NDA Management")

        col_add, col_status = st.columns([1, 2])

        with col_add:
            # 1. Invite & Auto-Email Signup Link
            st.subheader("1. Invite Team Member")
            with st.form("add_email_form", clear_on_submit=True):
                new_email = st.text_input("Team Member Email").strip().lower()
                add_btn = st.form_submit_button("Authorize & Send Invite Email", type="primary", use_container_width=True)

                if add_btn:
                    if "@" not in new_email or "." not in new_email.split("@")[-1]:
                        st.error("Enter a valid email address.")
                    else:
                        now_str = utc_now_str()
                        conn = get_conn()
                        try:
                            with conn:
                                with conn.cursor() as c:
                                    c.execute(
                                        """INSERT INTO allowed_emails (email, added_by, added_at)
                                           VALUES (%s, %s, %s)
                                           ON CONFLICT (email) DO NOTHING""",
                                        (new_email, user["email"], now_str)
                                    )
                        finally:
                            conn.close()

                        with st.spinner(f"Sending signup invitation to {new_email}..."):
                            ok, msg = send_invite_email(new_email, user["full_name"])
                        if ok:
                            st.success(msg)
                        else:
                            st.warning(msg)
                        st.rerun()

            st.divider()

            # 2. Request Re-Signature
            st.subheader("2. Request NDA Re-Signature")
            st.caption("Resets signature status so selected members must re-sign before accessing ideas.")

            conn = get_conn()
            try:
                with conn.cursor() as c:
                    c.execute("SELECT email, full_name, nda_signed FROM users ORDER BY email ASC")
                    registered_users = c.fetchall()
            finally:
                conn.close()

            user_options = [u["email"] for u in registered_users]
            with st.form("resign_request_form"):
                selected_emails = st.multiselect(
                    "Select Team Members (or leave empty & check 'All' below)",
                    options=user_options
                )
                select_all = st.checkbox("Request re-signature from ALL registered members")
                resign_reason = st.text_input(
                    "Reason / Message to Team",
                    value="Updated NDA terms / new team members added. Please review and re-sign."
                )
                resign_btn = st.form_submit_button("🔄 Reset & Email Re-Sign Request", use_container_width=True)

                if resign_btn:
                    targets = user_options if select_all else selected_emails
                    if not targets:
                        st.warning("Select at least one member or check 'Request re-signature from ALL'.")
                    else:
                        conn = get_conn()
                        try:
                            with conn:
                                with conn.cursor() as c:
                                    c.execute(
                                        """UPDATE users
                                           SET nda_signed = 0, signed_name = NULL, signed_at = NULL
                                           WHERE email = ANY(%s)""",
                                        (targets,)
                                    )
                        finally:
                            conn.close()

                        with st.spinner("Sending re-signature requests..."):
                            ok, msg = send_resign_request_email(targets, resign_reason.strip())
                        if ok:
                            st.success(msg)
                        else:
                            st.warning(msg)
                        st.rerun()

            st.divider()

            # 3. NDA Terms Configuration
            st.subheader("3. NDA Terms Configuration")
            conn = get_conn()
            try:
                with conn.cursor() as c:
                    c.execute("SELECT * FROM nda_settings WHERE id = 1")
                    curr_settings = c.fetchone()
            finally:
                conn.close()

            with st.form("nda_settings_form"):
                eff_date = st.text_input("Effective Date", value=curr_settings["effective_date"])
                term_yrs = st.selectbox(
                    "Confidentiality Duration (Section 7)",
                    options=["25", "30"],
                    index=0 if curr_settings["term_years"] == "25" else 1
                )
                gov_law = st.text_input(
                    "Governing Law (Section 9)",
                    value=curr_settings["governing_law"]
                )
                save_settings_btn = st.form_submit_button("Update NDA Terms", use_container_width=True)

                if save_settings_btn:
                    conn = get_conn()
                    try:
                        with conn:
                            with conn.cursor() as c:
                                c.execute(
                                    """UPDATE nda_settings
                                       SET effective_date = %s, term_years = %s, governing_law = %s
                                       WHERE id = 1""",
                                    (eff_date.strip(), term_yrs, gov_law.strip())
                                )
                    finally:
                        conn.close()
                    st.success("NDA Terms updated!")
                    st.rerun()

        with col_status:
            st.subheader("TechKareAI Team NDA Compliance Status")
            conn = get_conn()
            try:
                with conn.cursor() as c:
                    c.execute("""
                        SELECT
                            a.email AS "Email",
                            COALESCE(u.full_name, 'Not Registered Yet') AS "Name",
                            COALESCE(u.city_address, '-') AS "City_Address",
                            CASE WHEN u.nda_signed = 1 THEN '✅ Signed' ELSE '⏳ Pending' END AS "Status",
                            COALESCE(u.signed_at, '-') AS "Signed_Timestamp"
                        FROM allowed_emails a
                        LEFT JOIN users u ON a.email = u.email
                        ORDER BY a.added_at ASC, a.email ASC
                    """)
                    rows = c.fetchall()
            finally:
                conn.close()

            df = pd.DataFrame([dict(r) for r in rows])
            st.dataframe(df, use_container_width=True, hide_index=True)

            # Quick resend invite option for unregistered members
            unregistered = [r["Email"] for r in rows if r["Name"] == "Not Registered Yet"]
            if unregistered:
                st.divider()
                st.subheader("Resend Signup Invitation")
                col_sel, col_btn = st.columns([3, 1])
                with col_sel:
                    resend_target = st.selectbox("Select pending email", unregistered, label_visibility="collapsed")
                with col_btn:
                    if st.button("Resend Invite", use_container_width=True):
                        ok, msg = send_invite_email(resend_target, user["full_name"])
                        if ok:
                            st.success(msg)
                        else:
                            st.warning(msg)

# ==========================================
# APP ENTRY POINT
# ==========================================
current_user = get_current_user()
if current_user is None:
    render_auth_page()
else:
    render_dashboard(current_user)
