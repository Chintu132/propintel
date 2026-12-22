"""Contact details: replaced by keyed tokens before anything is stored.

The token is an HMAC, so the same email gives the same token in every feed (a prospect can be linked to a
lease) but nobody can rebuild the email without the key. The original goes only to one encrypted table.
Both keys come from the environment and are never logged.
"""
import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import os
import re

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_IN_TEXT = {  # contact details typed into a field that is mapped to something else
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "phone": re.compile(r"(?<![\d-])(?:\+?\d{1,2}[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4,5}(?![\d-])"),
}


@dataclass(frozen=True)
class Keys:
    token: bytes = field(repr=False)
    vault: bytes = field(repr=False)

    @classmethod
    def from_env(cls):
        values = [os.getenv(name, "") for name in ("LAKEHOUSE_TOKEN_KEY", "LAKEHOUSE_VAULT_KEY")]
        if not all(len(v) >= 16 for v in values) or values[0] == values[1]:
            raise SystemExit("Set LAKEHOUSE_TOKEN_KEY and LAKEHOUSE_VAULT_KEY to two different values of 16+ characters.")
        return cls(*(v.encode() for v in values))

    def cipher(self):
        derived = HKDF(algorithm=SHA256(), length=32, salt=None, info=b"propintel contact vault").derive(self.vault)
        return Fernet(base64.urlsafe_b64encode(derived))


def tidy(kind, value):
    """The form that is hashed, so ' A@B.com' and 'a@b.com' give one token."""
    return re.sub(r"\D", "", value) if kind == "phone" else " ".join(value.lower().split())


class Masker:
    """Swaps contact values for tokens and collects the encrypted originals."""

    def __init__(self, keys):
        self.key, self.fernet = keys.token, keys.cipher()
        self.found = {}  # token -> (kind, encrypted original)

    def token(self, kind, value):
        digest = hmac.new(self.key, f"{kind}:{tidy(kind, value)}".encode(), hashlib.sha256).hexdigest()
        token = f"tok_{kind}_{digest[:32]}"
        if token not in self.found:
            self.found[token] = (kind, self.fernet.encrypt(value.encode()).decode())
        return token

    def text(self, value):
        """Mask an email or phone number inside any other text. A name in free text is not detected."""
        if "@" not in value and len(value) < 12:
            return value  # too short to hold a phone number
        for kind, pattern in _IN_TEXT.items():
            value = pattern.sub(lambda m, kind=kind: self.token(kind, m.group(0)), value)
        return value
