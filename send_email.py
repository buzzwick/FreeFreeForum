#!/usr/bin/env python3
import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart


GMAIL_USER = os.environ["GMAIL_USER"]  # your full Gmail address
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]  # Gmail app password


def send_email(to_address: str, subject: str, html_body: str, text_body: str | None = None):
    if text_body is None:
        text_body = "This email contains HTML content. Please view it in an HTML-capable client."

    msg = MIMEMultipart("alternative")
    msg["From"] = GMAIL_USER
    msg["To"] = to_address
    msg["Subject"] = subject

    part_text = MIMEText(text_body, "plain", "utf-8")
    part_html = MIMEText(html_body, "html", "utf-8")

    msg.attach(part_text)
    msg.attach(part_html)

    with smtplib.SMTP("smtp.gmail.com", 587) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_USER, [to_address], msg.as_string())


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: send_email.py <to-address>")
        raise SystemExit(1)

    to = sys.argv[1]
    send_email(
        to_address=to,
        subject="Test Free Forum Update",
        html_body="<p>This is a test email from your OpenClaw mail sender.</p>",
        text_body="This is a test email from your OpenClaw mail sender.",
    )
    print(f"Sent test email to {to}")
