class CustomerAuthError(Exception):
    def __init__(self, reason: str):
        self.reason = reason


class AdminAuthError(Exception):
    pass
