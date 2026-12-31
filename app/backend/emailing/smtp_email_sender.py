import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from .email_image import InlineImage


class SmtpEmailSender:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        from_email: str,
        from_name: str = "",
        starttls: bool = True,
        use_ssl: bool = False,
        timeout: float = 20,
        category_header: str = "",
        category: str = "",
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.from_email = from_email
        self.from_name = from_name
        self.starttls = starttls
        self.use_ssl = use_ssl
        self.timeout = timeout
        self.category_header = category_header
        self.category = category

    def send(
        self,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        inline_images: list[InlineImage] | None = None,
    ) -> None:
        message = EmailMessage()
        message["From"] = formataddr((self.from_name, self.from_email)) if self.from_name else self.from_email
        message["To"] = to
        message["Subject"] = subject
        if self.category_header and self.category:
            message[self.category_header] = self.category
        message.set_content(text)
        if html:
            message.add_alternative(html, subtype="html")
            html_part = message.get_body(preferencelist=("html",))
            for image in inline_images or []:
                html_part.add_related(
                    image.data,
                    maintype="image",
                    subtype=image.subtype,
                    cid=f"<{image.content_id}>",
                    filename=image.filename,
                    disposition="inline",
                )
        if self.use_ssl:
            with smtplib.SMTP_SSL(
                self.host, self.port, timeout=self.timeout, context=ssl.create_default_context()
            ) as client:
                client.login(self.username, self.password)
                client.send_message(message)
            return
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as client:
            client.ehlo()
            if self.starttls:
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            client.login(self.username, self.password)
            client.send_message(message)
