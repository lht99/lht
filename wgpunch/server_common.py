import hashlib


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
