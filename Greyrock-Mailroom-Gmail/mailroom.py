"""Greyrock Mailroom. Local single-user campaigns, for personal Gmail accounts."""

import csv
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import webbrowser
from collections import Counter, defaultdict
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import delivery

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get("MAILROOM_HOME", Path.home() / ".greyrock_mailroom_gmail"))
DB = HOME / "mailroom.db"
TOKEN = secrets.token_urlsafe(32)
LOCK = threading.RLock()
ACTIVE = None
MAX_ROWS = 2500
MAX_SEND = 100
STEP_TIME = 1.0
BASE = {
    "name": "Greyrock Systems",
    "sender": "",
    "address": "",
    "commercial": True,
    "subject": "A question for {{company}}",
    "body": """Hi {{first_name}},

I’m Dakota from Greyrock Systems. I help businesses cut down on repetitive work such as copying invoice details between spreadsheets and preparing the same reports every week.

Is there a task at {{company}} that your team would like to spend less time on? Reply with an example and I’ll send you a short automation idea.

Best,
Dakota Jones
Greyrock Systems""",
}
INBOX = set(
    "gmail.com googlemail.com yahoo.com ymail.com rocketmail.com outlook.com live.com hotmail.com msn.com icloud.com me.com mac.com aol.com protonmail.com pm.me proton.me fastmail.com mail.com gmx.com gmx.net yahoo.co.uk yahoo.co.in yahoo.ca yahoo.de yahoo.fr outlook.co.uk hotmail.co.uk live.co.uk verizon.net comcast.net att.net sbcglobal.net bellsouth.net cox.net charter.net spectrum.net earthlink.net hey.com zoho.com tutanota.com tuta.com qq.com 163.com 126.com yandex.com yandex.ru mail.ru inbox.com mailinator.com example.com example.org example.net".split()
)
RESERVED = set("localhost test invalid example local".split())
RULES = set()
for l in (ROOT / "public_suffix_list.dat").read_text(encoding="utf8").splitlines():
    if l and not l.startswith("//"):
        RULES.add(l.strip().lower())


class Error(Exception):
    pass


def require(ok, why):
    if not ok:
        raise Error(why)


def compact(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def hashval(data):
    return hashlib.sha256(compact(data).encode()).hexdigest()


def one(x):
    return " ".join(str(x or "").split())


def clean(x, limit=180):
    s = one(x)
    require(
        len(s) <= limit
        and not re.search(r"[\x00-\x1f\x7f<>]|\{\{|\}\}|-gr_[a-z]+-", s, re.I),
        "Check long fields, control characters or reserved merge codes in your list.",
    )
    return s


def registry(domain):
    labels = domain.split(".")
    suffix = 1
    for index in range(len(labels)):
        tail = ".".join(labels[index:])
        if "!" + tail in RULES:
            suffix = len(labels) - index - 1
            break
        if tail in RULES:
            suffix = max(suffix, len(labels) - index)
        if index and "*." + tail in RULES:
            suffix = max(suffix, len(labels) - index + 1)
    return ".".join(labels[-suffix - 1 :]) if len(labels) > suffix else ""


def mailbox(v):
    s = str(v or "").strip().lower()
    if s.count("@") != 1 or len(s) > 254:
        return ""
    user, domain = s.split("@")
    if (
        not re.fullmatch(r"[a-z0-9!#$%&'*+/=?^_`{|}~.-]{1,64}", user)
        or ".." in user
        or user.startswith(".")
        or user.endswith(".")
    ):
        return ""
    if (
        "." not in domain
        or len(domain) > 253
        or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", domain.split(".")[-1])
    ):
        return ""
    if any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p)
        for p in domain.split(".")
    ):
        return ""
    if not registry(domain):
        return ""
    return s


def example(email):
    dom = email.split("@")[-1]
    return (
        registry(dom) in {"example.com", "example.org", "example.net"}
        or dom.split(".")[-1] in RESERVED
    )


def business(email):
    domain = registry(email.rsplit("@", 1)[-1])
    if domain in INBOX or domain.partition(".")[0] in (
        "gmail",
        "hotmail",
        "yahoo",
        "outlook",
        "live",
        "icloud",
        "gmx",
        "protonmail",
        "googlemail",
        "aol",
        "msn",
    ):
        return ""
    return domain


INDUSTRIES = sorted(
    "plumbing heating cooling hvac contractors contracting services solutions mechanical electrical electric systems landscaping distributors construction logistics freight trucking roofing supply supplies motors automotive auto repair detailing consulting realty properties management security cleaning dental dentistry medical clinic insurance agency studio design fitness equipment manufacturing printing builders interiors masonry concrete maintenance technologies transport transportation engineering associates partners group restaurant rentals construction painting marketing remodeling".split(),
    key=len,
    reverse=True,
)


def infer(domain):
    if not domain:
        return ""
    label = domain.split(".")[0]
    if label.startswith("xn--") or label.isdigit():
        return ""
    words = []
    for part in label.split("-"):
        if not part:
            continue
        for suffix in INDUSTRIES:
            if part.endswith(suffix) and len(part) >= len(suffix) + 2:
                words.append(part[: -len(suffix)])
                part = suffix
                break
        words.append(part)
    return " ".join(
        x.upper()
        if (
            len(x) <= 3
            and x
            not in (
                "the",
                "and",
                "of",
                "inc",
                "pro",
                "new",
                "air",
                "one",
                "two",
                "bay",
                "sun",
            )
        )
        or x == "hvac"
        else x.capitalize()
        for x in words
    )


@contextmanager
def db():
    conn = sqlite3.connect(DB, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    HOME.mkdir(parents=True, mode=0o700, exist_ok=True)
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS suppression(email TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS draft(id INTEGER PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, kind TEXT, subject TEXT, created INTEGER, status TEXT, config TEXT, note TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS recipients(job INTEGER, pos INTEGER, email TEXT, company TEXT, first_name TEXT, status TEXT, receipt TEXT DEFAULT '', fingerprint TEXT, PRIMARY KEY(job,email));
        CREATE INDEX IF NOT EXISTS seen ON recipients(fingerprint,status);
        CREATE INDEX IF NOT EXISTS queue ON recipients(job,status,pos);
        """)
        con.execute("UPDATE recipients SET status='Uncertain' WHERE status='Sending'")
        con.execute(
            "UPDATE jobs SET status='Paused',note='Interrupted. Uncertain recipients are held out of retries.' WHERE status IN ('Running','Pausing')"
        )


def header(s):
    return re.sub("[^a-z0-9]", "", s.lower())


def parse(text):
    require(
        isinstance(text, str) and text.strip(),
        "Paste addresses or select a CSV file first.",
    )
    text = text.lstrip("\ufeff").strip()
    first = text.splitlines()[0]
    delimiter = max([",", "\t", ";"], key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        tab = [r for r in reader if any(x.strip() for x in r)]
    except csv.Error as e:
        raise Error("CSV format error. Check quotes and column separators.") from e
    require(tab, "No rows found.")
    aliases = {
        "email": {
            "email",
            "emailaddress",
            "workemail",
            "businessemail",
            "contactemail",
        },
        "company": {
            "company",
            "companyname",
            "organization",
            "organisation",
            "business",
            "businessname",
            "accountname",
        },
        "first_name": {"first", "firstname", "givenname"},
        "consent": {
            "consent",
            "optin",
            "optedin",
            "subscribed",
            "permission",
            "marketingconsent",
        },
        "optout": {"optout", "unsubscribed", "donotcontact", "suppressed"},
    }
    fields = {}
    for k, names in aliases.items():
        indexes = [i for i, v in enumerate(tab[0]) if header(v) in names]
        require(len(indexes) < 2, "Use just one " + k + " column.")
        if indexes:
            fields[k] = indexes[0]
    if "email" in fields:
        tab = tab[1:]
    else:
        if all("@" in v for r in tab for v in r if v.strip()):
            tab = [
                [email.strip()]
                for r in tab
                for v in r
                for email in v.split()
                if email.strip()
            ]
        require(
            all(len(r) == 1 for r in tab),
            "For several columns, include a header such as email,company,first_name.",
        )
        fields = {"email": 0}
    require(0 < len(tab) <= MAX_ROWS, f"Provide 1 to {MAX_ROWS:,} rows per campaign.")
    rows = []
    blocked = set()
    names = defaultdict(set)
    counts = Counter()
    for rec in tab:

        def get(k):
            return (
                rec[fields[k]].strip() if k in fields and fields[k] < len(rec) else ""
            )

        email = mailbox(get("email"))
        if not email:
            counts["invalid"] += 1
            continue
        if (
            "consent" in fields
            and get("consent").lower()
            not in ("yes", "true", "1", "subscribed", "opted in", "opt-in", "y")
        ) or (
            "optout" in fields
            and get("optout").lower() not in ("", "0", "no", "false", "n")
        ):
            blocked.add(email)
        try:
            company = clean(get("company"))
            name = clean(get("first_name"), 80)
        except Error:
            counts["invalid"] += 1
            continue
        domain = business(email)
        if domain and company:
            names[domain].add(company)
        rows.append((email, company, name, domain))
    with db() as con:
        blocked.update(x[0] for x in con.execute("SELECT email FROM suppression"))
    contacts = {}
    for email, company, name, domain in rows:
        if email in blocked:
            counts["excluded"] += 1
            continue
        if email in contacts:
            counts["duplicates"] += 1
            old = contacts[email]
            if not old["first_name"]:
                old["first_name"] = name
            if company and old["source"] != "CSV":
                old.update(company=company, source="CSV")
            continue
        source = "CSV"
        if not company:
            options = names.get(domain, set())
            if len(options) == 1:
                company = next(iter(options))
                source = "Matched"
            elif len(options) > 1:
                source = "Missing"
            else:
                company = infer(domain)
                source = "Suggested" if company else "Missing"
        contacts[email] = dict(
            email=email,
            company=company,
            first_name=name,
            source=source,
            domain=domain,
            skip=False,
        )
    require(
        contacts,
        "No usable contacts. Check email addresses, consent flags and your suppression list.",
    )
    return {"rows": list(contacts.values()), "counts": dict(counts)}


def sanitize_config(obj, live):
    c = {k: obj.get(k, default) for k, default in BASE.items()}
    for k in ("name", "address", "sender"):
        c[k] = clean(c[k], 300)
    subject = str(c["subject"]).strip()
    require(
        0 < len(subject) <= 200 and not re.search(r"[\x00-\x1f\x7f]", subject),
        "Use a single-line subject up to 200 characters.",
    )
    body = str(c["body"]).strip()
    require(
        0 < len(body) <= 30000 and "\0" not in body,
        "Enter a message up to 30,000 characters.",
    )
    c.update(body=body, subject=subject)
    for val in (body, subject):
        stripped = val.replace("{{company}}", "").replace("{{first_name}}", "")
        require(
            not re.search(r"\{\{|\}\}|<%|-gr_[a-z]+-", stripped, re.I),
            "Supported merge fields are {{company}} and {{first_name}}.",
        )
    require(type(c["commercial"]) is bool, "Choose a message category.")
    if live:
        c["sender"] = mailbox(c["sender"])
        require(
            c["name"] and c["sender"] and delivery.provider(c["sender"]),
            "Use your own @gmail.com address and display name in Gmail settings.",
        )
        if c["commercial"]:
            require(
                c["address"],
                "Enter your valid business mailing address for marketing email.",
            )
    return c


def merge(template, r):
    return template.replace("{{company}}", r["company"]).replace(
        "{{first_name}}", r["first_name"] or "there"
    )


def fingerprint(c, r):
    return hashval(
        [c["sender"], r["email"], merge(c["subject"], r), merge(c["body"], r)]
    )


def payload(c, row, kind):
    return delivery.message(
        c, row["email"], merge(c["subject"], row), merge(c["body"], row), kind == "test"
    )


def check_login(d):
    sender = mailbox(d.get("sender"))
    key = delivery.secret_for(sender, d.get("key"))
    require(
        sender and key,
        "Use your personal Gmail and the 16-character Google app password. Do not use your normal sign-in password.",
    )
    client = delivery.Session(sender, key)
    try:
        client.connect()
    except delivery.smtplib.SMTPAuthenticationError:
        raise Error(
            "Gmail refused sign-in. Confirm the Gmail account and generate a new app password for that account."
        )
    except Exception:
        raise Error(
            "Could not connect to Gmail securely. Check your connection and mailbox settings."
        )
    finally:
        client.close()
    return {"verified": True}


def review(d):
    kind = d.get("kind")
    require(kind in ("live", "test", "demo"), "Unknown campaign type.")
    c = sanitize_config(d["config"], kind != "demo")
    if kind != "demo":
        require(
            delivery.secret_for(c["sender"], d.get("key")),
            "Enter a 16-character Google app password in Gmail settings.",
        )
    data = d.get("rows", [])
    require(
        isinstance(data, list) and 0 < len(data) <= MAX_ROWS,
        "Import your contacts first.",
    )
    if kind == "test":
        require(
            0 <= int(d.get("preview", 0)) < len(data),
            "Select a sample recipient to preview.",
        )
        data = [dict(data[int(d.get("preview", 0))], email=c["sender"], skip=False)]
    rows = []
    seen = set()
    counts = Counter()
    with db() as con:
        blocked = {r[0] for r in con.execute("SELECT email FROM suppression")}
        prior = (
            {
                r[0]
                for r in con.execute(
                    "SELECT fingerprint FROM recipients WHERE status IN ('Accepted','Sending','Uncertain','Pending','Declined') AND job IN (SELECT id FROM jobs WHERE kind='live')"
                )
            }
            if kind == "live"
            else set()
        )
    for r in data:
        if r.get("skip"):
            counts["skipped"] += 1
            continue
        email = mailbox(r.get("email"))
        if not email or email in seen or email in blocked:
            counts["blocked"] += 1
            continue
        company = clean(r.get("company"))
        first = clean(r.get("first_name"), 80)
        if not company and "{{company}}" in (c["subject"] + c["body"]):
            counts["missing"] += 1
            continue
        if kind == "live" and example(email):
            counts["example"] += 1
            continue
        rec = dict(email=email, company=company, first_name=first)
        if fingerprint(c, rec) in prior:
            counts["previous"] += 1
            continue
        seen.add(email)
        rows.append(rec)
    require(
        rows,
        "No eligible recipients. Check company names, example addresses, suppressions and prior identical campaigns.",
    )
    require(
        len(rows) <= MAX_SEND,
        f"{len(rows)} contacts are selected. Choose up to {MAX_SEND} for this campaign.",
    )
    return c, rows, dict(counts), hashval([kind, c, rows])


def set_job(con, j, status, note=""):
    con.execute("UPDATE jobs SET status=?,note=? WHERE id=?", (status, note, j))


def run(j, key):
    global ACTIVE
    client = None
    try:
        with db() as con:
            job = con.execute("SELECT * FROM jobs WHERE id=?", (j,)).fetchone()
            c = json.loads(job["config"])
            kind = job["kind"]
        if kind != "demo":
            client = delivery.Session(c["sender"], key)
        key = None
        while True:
            with LOCK, db() as con:
                state = con.execute(
                    "SELECT status FROM jobs WHERE id=?", (j,)
                ).fetchone()[0]
                if state != "Running":
                    if state == "Pausing":
                        set_job(con, j, "Paused", "Paused between messages.")
                    break
                con.execute(
                    "UPDATE recipients SET status='Excluded' WHERE job=? AND status='Pending' AND email IN (SELECT email FROM suppression)",
                    (j,),
                )
                row = con.execute(
                    "SELECT * FROM recipients WHERE job=? AND status='Pending' ORDER BY pos LIMIT 1",
                    (j,),
                ).fetchone()
                if not row:
                    attention = con.execute(
                        "SELECT COUNT(*) FROM recipients WHERE job=? AND status IN ('Uncertain','Rejected')",
                        (j,),
                    ).fetchone()[0]
                    set_job(
                        con,
                        j,
                        "Review" if attention else "Complete",
                        "Review the report and your Gmail mailbox for any unresolved recipients."
                        if attention
                        else "",
                    )
                    break
                msg = payload(c, row, kind)
                con.execute(
                    "UPDATE recipients SET status='Sending',receipt=? WHERE job=? AND email=?",
                    (str(msg["Message-ID"]), j, row["email"]),
                )
            if kind == "demo":
                msg.as_bytes()
                result, note = "Simulated", ""
            else:
                result, note = client.deliver(msg)
            with LOCK, db() as con:
                con.execute(
                    "UPDATE recipients SET status=? WHERE job=? AND email=?",
                    (result, j, row["email"]),
                )
                if result in ("Declined", "Uncertain", "Rejected"):
                    set_job(con, j, "Paused", note)
                    break
            if kind == "live":
                time.sleep(STEP_TIME)
    except Exception:
        with db() as con:
            con.execute(
                "UPDATE recipients SET status='Uncertain' WHERE job=? AND status='Sending'",
                (j,),
            )
            set_job(
                con,
                j,
                "Paused",
                "Local operation interrupted. Check the report and your Gmail Sent folder.",
            )
    finally:
        if client:
            client.close()
        with LOCK:
            ACTIVE = None


def launch(j, key):
    global ACTIVE
    ACTIVE = j
    threading.Thread(target=run, args=(j, key), daemon=True).start()


def submit(d):
    with LOCK:
        require(ACTIVE is None, "Finish or pause the current campaign first.")
        kind = d.get("kind")
        c, rows, counts, token = review(d)
        require(
            token == d.get("token"),
            "The campaign changed. Review the latest count first.",
        )
        if kind == "live":
            require(
                d.get("consent") is True, "Confirm the recipients expect your message."
            )
            require(
                d.get("confirm") == f"SEND {len(rows)}",
                "Type the exact confirmation shown.",
            )
        with db() as con:
            j = con.execute(
                "INSERT INTO jobs(kind,subject,created,status,config) VALUES(?,?,?,?,?)",
                (kind, c["subject"], int(time.time()), "Running", compact(c)),
            ).lastrowid
            con.executemany(
                "INSERT INTO recipients(job,pos,email,company,first_name,status,fingerprint) VALUES(?,?,?,?,?,'Pending',?)",
                [
                    (j, i, r["email"], r["company"], r["first_name"], fingerprint(c, r))
                    for i, r in enumerate(rows)
                ],
            )
        launch(j, d.get("key", ""))
        return {"id": j}


def change(d):
    with LOCK:
        j = int(d["id"])
        action = d.get("action")
        with db() as con:
            job = con.execute("SELECT * FROM jobs WHERE id=?", (j,)).fetchone()
            require(job, "Unknown campaign.")
            if action == "pause" and job["status"] == "Running":
                set_job(con, j, "Pausing", "Waiting for the current message to finish.")
            elif action == "cancel" and job["status"] == "Paused":
                con.execute(
                    "UPDATE recipients SET status='Canceled' WHERE job=? AND status IN ('Pending','Declined')",
                    (j,),
                )
                set_job(
                    con,
                    j,
                    "Canceled",
                    "Stopped unsent recipients. Accepted messages cannot be recalled.",
                )
            elif action == "resume" and job["status"] == "Paused":
                require(ACTIVE is None, "A campaign is still running.")
                require(
                    job["kind"] == "demo"
                    or (
                        json.loads(job["config"])["sender"] == mailbox(d.get("sender"))
                        and delivery.secret_for(mailbox(d.get("sender")), d.get("key"))
                    ),
                    "Use the original sender Gmail address and its Google app password to resume.",
                )
                n = con.execute(
                    "SELECT count(*) FROM recipients WHERE job=? AND status IN ('Pending','Declined')",
                    (j,),
                ).fetchone()[0]
                require(n, "There are no safe pending recipients to resume.")
                if job["kind"] == "live":
                    require(
                        d.get("confirm") == "RESUME " + str(n),
                        "Review the updated remaining count.",
                    )
                con.execute(
                    "UPDATE recipients SET status='Pending' WHERE job=? AND status='Declined'",
                    (j,),
                )
                set_job(con, j, "Running")
            else:
                raise Error("The job status changed. Refresh history.")
        if action == "resume":
            launch(j, d.get("key", ""))
    return {}


def draft(d):
    # No key or other secrets in the saved config.
    data = d.get("config", {})
    saved = {k: data.get(k, v) for k, v in BASE.items()}
    with db() as con:
        con.execute("INSERT OR REPLACE INTO draft VALUES(1,?)", (compact(saved),))
    return {}


def history():
    with db() as con:
        jobs = []
        for j in con.execute(
            "SELECT id,kind,subject,created,status,note FROM jobs ORDER BY id DESC LIMIT 100"
        ):
            counts = dict(
                con.execute(
                    "SELECT status,count(*) FROM recipients WHERE job=? GROUP BY status",
                    (j["id"],),
                )
            )
            jobs.append({**dict(j), "counts": counts, "total": sum(counts.values())})
        return {
            "jobs": jobs,
            "suppressed": con.execute("SELECT COUNT(*) FROM suppression").fetchone()[0],
        }


def download(j):
    stream = io.StringIO(newline="")
    out = csv.writer(stream)
    out.writerow(["email", "company", "first_name", "status", "message_id"])
    with db() as con:
        for r in con.execute(
            "SELECT email,company,first_name,status,receipt FROM recipients WHERE job=? ORDER BY pos",
            (int(j),),
        ):
            out.writerow(
                [
                    ("'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s)
                    for s in r
                ]
            )
    return ("\ufeff" + stream.getvalue()).encode()


def api(path, d):
    if path == "login":
        return check_login(d)
    if path == "initial":
        with db() as con:
            cfg = con.execute("SELECT value from draft where id=1").fetchone()
        return {"config": json.loads(cfg[0]) if cfg else BASE, **history()}
    if path == "history":
        return history()
    if path == "draft":
        return draft(d)
    if path == "parse":
        return parse(d["text"])
    if path == "samples":
        depts = [
            "Summit Tools",
            "Willow Office Supply",
            "North Coast Electric",
            "Blue Mesa Plumbing",
            "Juniper Works",
            "Pine Street Design",
        ]
        s = io.StringIO()
        w = csv.writer(s)
        w.writerow(["email", "company", "first_name"])
        for idx in range(100):
            w.writerow(
                [
                    f"sample{idx + 1:04d}@example.com",
                    depts[idx % 6],
                    ["Riley", "Avery", "Eli", "Sasha", "Casey"][idx % 5],
                ]
            )
        return parse(s.getvalue())
    if path == "suppress":
        raw = re.split(r"[,\s;]+", str(d["text"]).strip())
        emails = {mailbox(v) for v in raw if v}
        require(
            emails and "" not in emails,
            "Paste valid email addresses separated by commas or lines.",
        )
        with LOCK, db() as con:
            con.executemany(
                "INSERT OR IGNORE INTO suppression VALUES(?)", [(x,) for x in emails]
            )
        return history()
    if path == "check":
        c, rows, counts, token = review(d)
        first = rows[0]
        return dict(
            n=len(rows),
            sender=c["sender"],
            excluded=counts,
            token=token,
            to=first["email"],
            subject=merge(c["subject"], first),
            body=merge(c["body"], first),
        )
    if path == "send":
        return submit(d)
    if path == "change":
        return change(d)
    raise Error("Unknown action.")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, content, mime="application/json", status=200, filename=""):
        if isinstance(content, str):
            content = content.encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; style-src 'self' 'unsafe-inline'",
        )
        if filename:
            self.send_header(
                "Content-Disposition", 'attachment; filename="' + filename + '"'
            )
        self.end_headers()
        self.wfile.write(content)

    def allowed(self):
        return (
            self.headers.get("Host") == self.server.host
            and self.headers.get("Origin", "http://" + self.server.host)
            == "http://" + self.server.host
        )

    def do_GET(self):
        files = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
            "/contacts.csv": ("contacts.csv", "text/csv"),
        }
        if not self.allowed() or self.path not in files:
            return self.reply("Unavailable", "text/plain", 404)
        f, mime = files[self.path]
        self.reply(
            (ROOT / f).read_bytes(), mime, filename=f if f.endswith("csv") else ""
        )

    def do_POST(self):
        if not self.allowed() or not secrets.compare_digest(
            TOKEN.encode(), self.headers.get("X-Mailroom", "").encode()
        ):
            return self.reply(
                compact({"error": "Reopen the link printed in the launcher."}),
                status=403,
            )
        try:
            size = int(self.headers.get("Content-Length", "0"))
            require(
                0 < size <= 20000000
                and self.headers.get_content_type() == "application/json",
                "Provide JSON under 20 MB.",
            )
            d = json.loads(self.rfile.read(size))
            if self.path == "/export":
                return self.reply(
                    download(d["id"]), "text/csv", filename="campaign.csv"
                )
            self.reply(compact(api(self.path.strip("/"), d)))
        except Error as e:
            self.reply(compact({"error": str(e)}), status=400)
        except Exception:
            self.reply(
                compact(
                    {
                        "error": "Unable to complete the operation. Check the inputs and campaign history."
                    }
                ),
                status=400,
            )


def main():
    import sys

    if os.name != "nt":
        os.umask(0o077)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 8767), Handler)
    except OSError:
        sys.exit(
            "Mailroom is already running or port 8767 is busy. Close the old window before restarting."
        )
    server.host = "127.0.0.1:8767"
    init()
    url = "http://" + server.host + "/#" + TOKEN
    print(
        "Greyrock Mailroom - Personal Gmail   |   Keep this window open. Use Ctrl+C to stop.\nPrivate launch link (do not share)\n"
        + url
        + "\nData folder: "
        + str(HOME),
        flush=True,
    )
    if "--no-browser" not in sys.argv:
        threading.Timer(0.65, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
