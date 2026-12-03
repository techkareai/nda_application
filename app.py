import streamlit as st
import psycopg2
from psycopg2.extras import RealDictCursor
import hashlib
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timezone
import pandas as pd

# ==========================================
# PAGE CONFIG
# ==========================================
st.set_page_config(
    page_title="Team NDA & Idea Vault",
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
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'member',
                        nda_signed INTEGER NOT NULL DEFAULT 0,
                        signed_name TEXT,
                        signed_at TEXT
                    )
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

                # Seed Admin from st.secrets if available
                try:
                    admin_email = st.secrets["admin"]["email"].strip().lower()
                    admin_pass = st.secrets["admin"]["password"]
                    admin_name = st.secrets["admin"].get("name", "Admin")
                except Exception:
                    admin_email = "admin@example.com"
                    admin_pass = "admin123"
                    admin_name = "Default Admin"

                now_str = utc_now_str()
                c.execute(
                    """INSERT INTO allowed_emails (email, added_by, added_at)
                       VALUES (%s, %s, %s)
                       ON CONFLICT (email) DO NOTHING""",
                    (admin_email, "SYSTEM", now_str)
                )
                c.execute(
                    """INSERT INTO users (email, full_name, password_hash, role, nda_signed)
                       VALUES (%s, %s, %s, 'admin', 0)
                       ON CONFLICT (email) DO NOTHING""",
                    (admin_email, admin_name, hash_password(admin_pass))
                )
    finally:
        conn.close()

init_db()

# ==========================================
# EMAIL NOTIFICATION ENGINE
# ==========================================
def send_nda_signed_notifications(signer_name: str, signer_email: str, signed_at: str):
    """Sends an email to all registered users and allowlisted emails (including Admin)."""
    try:
        smtp_server = st.secrets["smtp"]["server"]
        smtp_port = int(st.secrets["smtp"]["port"])
        sender_email = st.secrets["smtp"]["sender_email"]
        sender_password = st.secrets["smtp"]["sender_password"]
    except Exception:
        return False, "SMTP secrets not configured. Signature saved in Supabase, but emails were not sent."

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

    subject = f"NDA Signed: {signer_name} has joined the Team Idea Vault"
    body = f"""Hello Team,

This is an automated confirmation that a team member has reviewed and digitally signed the Mutual Non-Disclosure and Non-Use Agreement.

Signer Details:
- Name: {signer_name}
- Email: {signer_email}
- Timestamp: {signed_at}

All shared ideas inside the Team Idea Vault remain strictly protected under the Mutual NDA.

Regards,
Team NDA & Idea Vault System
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
            server.sendmail(sender_email, recipient, msg.as_string())

        server.quit()
        return True, f"Notification emails sent to {len(recipients)} team members."
    except Exception as e:
        return False, f"Signature saved in Supabase, but email delivery failed: {e}"

# ==========================================
# NDA DOCUMENT TEXT
# ==========================================
def get_nda_text(team_members_list: list[str]) -> str:
    members_formatted = "\n".join([f"- {m}" for m in team_members_list])
    return f"""### MUTUAL NON-DISCLOSURE AND NON-USE AGREEMENT

**1. The Parties**  
This Mutual Non-Disclosure and Non-Use Agreement ("Agreement") is entered into by and among the undersigned team members (collectively, the **"Team"**):  
{members_formatted}

**2. Purpose**  
The Team is collaborating to brainstorm, evaluate, and develop potential startup concepts, software products, and business opportunities (the **"Purpose"**).

**3. Confidential Information**  
"Confidential Information" includes all non-public startup ideas, technical designs, prototypes, business models, customer insights, and notes submitted to the Team Idea Vault or discussed within the Team.

**4. Strict Non-Disclosure and Non-Use**  
Each Team Member agrees to:
- **Keep Ideas Confidential:** Never disclose, publish, or share Confidential Information with anyone outside the Team without prior written consent from the idea's creator.
- **No Unauthorized Use:** Use shared ideas **solely** to evaluate or build the venture together as a Team. No member may take, build, or commercialize another member's idea independently or with outside parties.

**5. Intellectual Property (IP) Ownership**  
- Submitting an idea to the vault creates a timestamped record of authorship.  
- The submitting member retains **100% ownership** of their original idea until a separate Founder or IP Assignment Agreement is executed.

**6. Term & Governing Law**  
Confidentiality and non-use obligations remain binding for **3 years** from the date each idea is disclosed. Governed by applicable local commercial and contract laws.
"""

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
    st.title("🔒 Team NDA & Idea Vault")
    st.caption("Sign the Mutual NDA before viewing or pitching startup ideas.")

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
            reg_name = st.text_input("Full Legal Name (used for NDA signature)")
            reg_email = st.text_input("Invited Email Address").strip().lower()
            reg_pass = st.text_input("Create Password", type="password")
            reg_pass_confirm = st.text_input("Confirm Password", type="password")
            reg_btn = st.form_submit_button("Create Account", use_container_width=True)

            if reg_btn:
                if not reg_name or not reg_email or not reg_pass:
                    st.warning("All fields are required.")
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
                                        """INSERT INTO users (email, full_name, password_hash, role, nda_signed)
                                           VALUES (%s, %s, %s, 'member', 0)""",
                                        (reg_email, reg_name.strip(), hash_password(reg_pass))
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

        if user["nda_signed"]:
            st.success("✅ Mutual NDA Signed")
        else:
            st.warning("⚠️ NDA Signature Pending")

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
        st.header("Mutual Non-Disclosure & Non-Use Agreement")

        conn = get_conn()
        try:
            with conn.cursor() as c:
                c.execute("SELECT email FROM allowed_emails ORDER BY email ASC")
                all_members = [row["email"] for row in c.fetchall()]
        finally:
            conn.close()

        with st.container(border=True):
            st.markdown(get_nda_text(all_members))

        st.divider()

        if user["nda_signed"]:
            st.success(
                f"**Signed electronically by {user['signed_name']}** on `{user['signed_at']}`."
            )
            st.info("You now have full access to the **Team Idea Vault** in the sidebar.")
        else:
            st.subheader("Electronic Signature")
            st.write("Type your full legal name below to legally execute this Mutual NDA.")

            with st.form("sign_nda_form"):
                agree_check = st.checkbox(
                    "I have read and agree to be bound by the Mutual Non-Disclosure and Non-Use Agreement."
                )
                typed_sig = st.text_input(
                    "Type Full Name as Digital Signature",
                    placeholder=user["full_name"]
                )
                sign_btn = st.form_submit_button("✍️ Sign NDA & Notify Team", type="primary")

                if sign_btn:
                    if not agree_check:
                        st.error("Please check the agreement box first.")
                    elif len(typed_sig.strip()) < 2:
                        st.error("Please enter your full legal name.")
                    else:
                        timestamp = utc_now_str(include_seconds=True)
                        conn = get_conn()
                        try:
                            with conn:
                                with conn.cursor() as c:
                                    c.execute(
                                        """UPDATE users
                                           SET nda_signed = 1, signed_name = %s, signed_at = %s
                                           WHERE email = %s""",
                                        (typed_sig.strip(), timestamp, user["email"])
                                    )
                        finally:
                            conn.close()

                        with st.spinner("Recording signature and emailing team members..."):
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
            st.error("🔒 Access Restricted: You must sign the Mutual NDA before viewing or submitting ideas.")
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
        st.header("⚙️ Admin Team Management")

        col_add, col_status = st.columns([1, 2])

        with col_add:
            st.subheader("Invite Team Member")
            with st.form("add_email_form", clear_on_submit=True):
                new_email = st.text_input("Team Member Email").strip().lower()
                add_btn = st.form_submit_button("Authorize Email", type="primary", use_container_width=True)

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
                        st.success(f"Added `{new_email}` to the allowlist.")
                        st.rerun()

        with col_status:
            st.subheader("Team NDA Compliance Status")
            conn = get_conn()
            try:
                with conn.cursor() as c:
                    c.execute("""
                        SELECT
                            a.email AS "Email",
                            COALESCE(u.full_name, 'Not Registered Yet') AS "Name",
                            CASE WHEN u.nda_signed = 1 THEN '✅ Signed' ELSE '⏳ Pending' END AS "Status",
                            COALESCE(u.signed_at, '-') AS "Signed_Timestamp"
                        FROM allowed_emails a
                        LEFT JOIN users u ON a.email = u.email
                        ORDER BY a.email ASC
                    """)
                    rows = c.fetchall()
            finally:
                conn.close()

            df = pd.DataFrame([dict(r) for r in rows])
            st.dataframe(df, use_container_width=True, hide_index=True)

# ==========================================
# APP ENTRY POINT
# ==========================================
current_user = get_current_user()
if current_user is None:
    render_auth_page()
else:
    render_dashboard(current_user)
