# Greyrock Mailroom

**Personal Gmail Edition 1.1** · Greyrock Systems

Greyrock Mailroom is a local mail merge app for Windows. Import up to **2,500 contacts**, preview a personalized subject and message for each person, then send up to **100 individual emails per campaign** through Gmail. Each recipient sees only their own address.

[Quick start](#quick-start) · [Contact lists](#contact-lists) · [Templates](#templates) · [Gmail setup](#gmail-setup) · [Campaign history](#campaign-history) · [Development](#development)

## Quick start

Try a full campaign locally without a Gmail account. Use [Python for Windows](https://www.python.org/downloads/windows/) 3.11–3.14. No extra Python packages are required.

1. Extract the whole ZIP into a writable folder and double-click **Start.bat**.
2. Keep the launcher open. If your browser does not open, use the private link printed in the launcher.
3. Select **Try 100 sample contacts**. Open **Message** and switch recipients in **Personalized preview** to see the names change.
4. Open **Review & send** → **Simulate locally** → **Run simulation**.

On a fresh workspace, **History** should show **Complete** with **Simulated 100**. Choose **Export CSV** to inspect the results. Simulation sends no email, and Mailroom blocks the sample addresses from live campaigns.

## Contact lists

Return to **Campaign** → **Contacts** and choose **Replace list** to clear the samples. Upload a UTF-8 CSV, TSV, or TXT file, or paste rows and select **Import contacts**. Only `email` is required. You can paste one address per line without a header.

```csv
email,company,first_name,consent,unsubscribed
alex@example.com,North Coast Electric,Alex,yes,no
office@example.org,Blue Mesa Plumbing,,yes,no
former@example.net,Pine Street Design,Sam,yes,yes
```

This imports two contacts and skips the unsubscribed third row. You can also start with [contacts.csv](contacts.csv).

- If you include `consent`, use `yes` for confirmed permission. Blank, negative, or unrecognized values exclude the address. An opt-out takes priority across duplicate rows.
- Mailroom fills blank company names from matching business domains or suggests a spelling. Review **Suggested** and **Missing** rows. **Apply edits by domain** preserves names supplied in the file.
- The header checkbox affects **all rows**, including those hidden by filters. Clear it before choosing a smaller group. Mailroom never splits a list into additional campaigns.

**Save draft** keeps your template and sender settings. Reloading clears the contact editor. Use **Export list** first to save selected names and addresses. Keep your original permission records because the export omits consent and opt-out columns.

## Templates

In **Message**, replace the default Greyrock text and signature with your own. Use either merge field in the subject (up to 200 characters) or plain-text body (up to 30,000 characters).

**Subject** `Your weekly report for {{company}}`

```text
Hi {{first_name}},

The weekly report you requested for {{company}} is ready.
Would you like me to include a breakdown by location next week?

Thanks,
Greyrock Systems
```

In **Personalized preview**, select `alex@example.com` to see “Hi Alex,” then `office@example.org` to see “Hi there,” the fallback for a blank first name. If your template uses `{{company}}`, Mailroom skips contacts with no company name.

## Gmail setup

Use a personal Gmail account that supports app passwords. Send only to people who expect your message. A public email address alone does not indicate permission.

1. Enable [2-Step Verification](https://myaccount.google.com/signinoptions/two-step-verification) and create a [Google app password](https://myaccount.google.com/apppasswords) for Mailroom.
2. In **Gmail settings**, enter your display name, Gmail address, and 16-character app password. **Never enter your regular Google password.** Choose **Check Gmail sign-in** to test authentication without sending.
3. For marketing email, leave the promotion checkbox selected and enter a valid business mailing address. Mailroom adds an advertising disclosure, the address, and reply-based unsubscribe instructions. Select **Save settings**. You’ll need to re-enter the app password after restarting.
4. From **Review & send**, choose **Send one test to my sender address** → **Send test email**. This sends one real email to your own account using the selected preview. Check the greeting, subject, and footer in Gmail.
5. With your real list selected, choose **Review live send**. Check the final eligible count, confirm permission, and type the exact phrase shown, such as `SEND 12`. Click the send button and keep the computer awake until the run finishes.

Mailroom checks for repeat live messages using the sender, recipient, personalized subject, and personalized body. Gmail’s own account limits still apply.

## Campaign history

In **History**, choose **Export CSV** for recipient statuses and message IDs. **Pause** takes effect after the current message. **Cancel pending** stops remaining work in a paused campaign. It cannot recall mail Gmail has already accepted.

| Recipient status | What to do |
| --- | --- |
| Accepted | Gmail accepted the message for processing. Check for later bounce notices. Inbox delivery is unconfirmed. |
| Declined | Check the campaign note, sign-in, and Gmail account notices. Resolve the problem before resuming. |
| Rejected | Check the address and provider response. Resume skips this recipient. |
| Uncertain | Check Gmail Sent and the report before taking action. Mailroom skips this recipient on resume to avoid sending twice. |

To resume a paused live campaign, use the original sender account, enter its app password, and type the displayed confirmation, such as `RESUME 4`. Mailroom uses the original saved message.

**Mailroom does not read your inbox.** Add opt-outs and bounced addresses manually in **History** → **Exclusions**, one per line. Include prior opt-outs before your first live send. Exclusions apply only to the current workspace.

## Local data and troubleshooting

- The local server listens on `127.0.0.1:8767`. Keep the launch link private and use the current one after a restart. If the port is busy, check for an existing launcher.
- Mailroom does not save the app password to SQLite. Decline browser prompts to remember it. **Clear app password** clears the current tab while active sends continue. If you cannot create one, check [Google’s account guidance](https://support.google.com/accounts/answer/185833?hl=en).
- The default SQLite database is `%USERPROFILE%\.greyrock_mailroom_gmail\mailroom.db`. It contains drafts, recipient details, message content, exclusions, and campaign history. Stop the launcher with **Ctrl+C** before copying it. Keep the database, reports, and real contact files out of source control.

## Development

Run these commands from the folder containing `mailroom.py`. The test suite uses temporary databases and mocked SMTP connections.

```powershell
# Run offline tests
py -3 -m unittest -q

# Start the local server and open its private link manually
py -3 mailroom.py --no-browser
```

Set `MAILROOM_HOME` to a separate data directory before launch to isolate development runs. A new directory starts with its own empty history and exclusions.

| File | Responsibility |
| --- | --- |
| `mailroom.py` | Local HTTP server, contact parsing, campaign queue, and SQLite storage |
| `delivery.py` | Message formatting and Gmail SMTP over TLS on port 465 |
| `index.html`, `app.js`, `style.css` | Contact editor, message preview, confirmation, and history |
| `test_mailroom.py` | Offline tests for imports, delivery, duplicate protection, and recovery |

The bundled [Public Suffix List](https://publicsuffix.org/) supports business-domain matching. Its data file, `public_suffix_list.dat`, is distributed under the [Mozilla Public License 2.0](https://mozilla.org/MPL/2.0/).
