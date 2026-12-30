"""Build and send account password setup/reset emails."""

from pathlib import Path
from urllib.parse import urlencode

from ..emailing import InlineImage

STATIC_DIR = Path(__file__).resolve().parents[2] / "web" / "static"


class AccountEmailService:
    def __init__(self, sender, templates, public_base_url: str, admin_path: str):
        self.sender = sender
        self.templates = templates
        self.public_base_url = (public_base_url or "").rstrip("/")
        self.admin_path = (admin_path or "").rstrip("/")

    def _send(self, to: str, raw_token: str, *, purpose: str, ttl_text: str) -> None:
        reset_url = (
            f"{self.public_base_url}{self.admin_path}/reset-password?"
            f"{urlencode({'token': raw_token})}"
        )
        if purpose == "activation":
            subject = "Set up your My Restaurant staff account"
            text = (
                "Hi,\n\n"
                "Your My Restaurant staff account has been enabled.\n\n"
                f"Set your password within {ttl_text}: {reset_url}\n\n"
                "This link can be used once. If you were not expecting this, please contact the Super Admin.\n\n"
                "— My Restaurant"
            )
            template_name = "email/password_setup.html"
        else:
            subject = "Reset your My Restaurant admin password"
            text = (
                "Hi,\n\n"
                "We received a request to reset the password for the My Restaurant admin account.\n\n"
                f"Reset your password within {ttl_text}: {reset_url}\n\n"
                "This link can be used once. If you did not request this reset, you can safely ignore this email — your password will not change.\n\n"
                "— My Restaurant"
            )
            template_name = "email/password_reset.html"
        html = self.templates.env.get_template(template_name).render(
            reset_url=reset_url, ttl_text=ttl_text,
        )
        logo_path = STATIC_DIR / "logo.png"
        inline_images = []
        if logo_path.exists():
            inline_images.append(InlineImage(
                content_id="brand-logo", data=logo_path.read_bytes(), filename="logo.png",
            ))
        self.sender.send(to, subject, text, html=html, inline_images=inline_images)

    def send_setup_link(self, to: str, raw_token: str, ttl_text: str) -> None:
        self._send(to, raw_token, purpose="activation", ttl_text=ttl_text)

    def send_reset_link(self, to: str, raw_token: str, ttl_text: str) -> None:
        self._send(to, raw_token, purpose="reset", ttl_text=ttl_text)
