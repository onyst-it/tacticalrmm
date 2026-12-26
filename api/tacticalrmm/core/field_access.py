"""Names reserved for credential management or verified Windows inventory."""

import re
import unicodedata


def protected_field(name: str) -> bool:
    key = re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", name).casefold())
    return any(
        part in key
        for part in (
            "bitlocker",
            "password",
            "recoverykey",
            "privatekey",
            "apikey",
            "accesstoken",
            "secret",
            "credential",
            "adminpw",
            "onystadmin",
            "rustdeskpw",
            "tpmstatus",
            "tpmversion",
        )
    )
