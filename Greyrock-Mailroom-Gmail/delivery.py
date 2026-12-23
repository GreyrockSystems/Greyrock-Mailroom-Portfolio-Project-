"""One private message per recipient. Only send through the signed-in mailbox."""

import re
import smtplib
import ssl
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid
from urllib.parse import quote


def provider(email):
    return email.rpartition("@")[-1].lower() in ("gmail.com", "googlemail.com")


def secret_for(email, value):
    if not provider(email) or not isinstance(value, str):
        return ""
    secret = "".join(value.split())
    return secret if re.fullmatch("[A-Za-z0-9]{16}", secret) else ""


def message(c, recipient, subject, body, test=False):
    sender = c["sender"] or "demo@example.com"
    msg = EmailMessage(policy=SMTP)
    msg["From"] = Address(display_name=c["name"] or "Demo", addr_spec=sender)
    msg["To"] = Address(addr_spec=recipient)
    msg["Reply-To"] = Address(addr_spec=sender)
    msg["Subject"] = ("[Test] " if test else "") + subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.rpartition("@")[-1])
    if c["commercial"]:
        msg["List-Unsubscribe"] = (
            "<mailto:" + quote(sender, safe="@.+-") + "?subject=Unsubscribe>"
        )
        body += (
            "\n\n—\nAdvertisement from "
            + (c["name"] or "Demo")
            + "\n"
            + (c["address"] or "[Business mailing address]")
            + "\nTo stop these emails, reply with “Unsubscribe”."
        )
    msg.set_content(body, subtype="plain", charset="utf-8", cte="quoted-printable")
    return msg


class Session:
    def __init__(self, sender, secret):
        self.sender = sender
        self.secret = secret_for(sender, secret)
        self.conn = None

    def connect(self):
        if not self.secret:
            raise ValueError("Check your Gmail address and app password.")
        self.conn = smtplib.SMTP_SSL(
            "smtp.gmail.com", 465, timeout=30, context=ssl.create_default_context()
        )
        self.conn.login(self.sender, self.secret)

    def close(self):
        self.secret = ""
        if self.conn:
            try:
                self.conn.quit()
            except Exception:
                try:
                    self.conn.close()
                except Exception:
                    pass
            self.conn = None

    def deliver(self, msg):
        try:
            if self.conn is None:
                self.connect()
        except smtplib.SMTPAuthenticationError:
            return (
                "Declined",
                "Sign-in failed. Check your personal address, two-step verification and the provider-issued app password.",
            )
        except Exception:
            return (
                "Declined",
                "Could not open a secure mailbox connection. Check your connection and account settings.",
            )
        try:
            refused = self.conn.send_message(
                msg, from_addr=self.sender, to_addrs=[msg["To"].addresses[0].addr_spec]
            )
            return (
                ("Rejected", "Recipient refused by the provider.")
                if refused
                else ("Accepted", "")
            )
        except smtplib.SMTPRecipientsRefused as e:
            code = next(iter(e.recipients.values()), (0,))[0]
            if code in (550, 551, 553):
                return (
                    "Rejected",
                    f"Mailbox rejected the recipient ({code}). Review this address and provider notices.",
                )
            return (
                "Declined",
                f"Recipient declined ({code}). Check the mailbox for details.",
            )
        except smtplib.SMTPResponseException as e:
            return (
                "Declined",
                f"The provider declined the email (SMTP {e.smtp_code}). Check your account and sending limits before continuing.",
            )
        except Exception:
            return (
                "Uncertain",
                "The connection ended without confirmation. This recipient is excluded from retries. Check your sent mail.",
            )
