class FakeEmailSender:
    def __init__(self, fail=None):
        self.sent = []
        self.fail = fail

    def send(self, to, subject, text, html=None, inline_images=None):
        if self.fail is not None:
            raise self.fail
        self.sent.append({
            "to": to, "subject": subject, "text": text, "html": html,
            "inline_images": inline_images or [],
        })
