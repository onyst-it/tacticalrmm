"""Contract with CortenDesk's v1 address book API and the owned Windows agent."""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import requests
from cryptography.fernet import Fernet

RUSTDESK_ID = re.compile(r"[A-Za-z0-9_-]{1,32}", re.ASCII)


class CortenDeskError(Exception):
    pass


@dataclass(frozen=True)
class CortenDeskConfig:
    origin: str
    client_api_origin: str
    automation_origin: str
    client_books: dict[int, int]
    operator_ids: frozenset[int]
    id_server: str
    relay_server: str
    public_key: str
    client_sha256: str
    client_library_sha256: str
    ca_bundle: str | bool
    token: str = field(repr=False)
    vault: Fernet = field(repr=False)
    pilot_agent_ids: frozenset[str]
    allow_cli_password_rotation: bool = False
    use_websocket: bool = False

    @classmethod
    def load(cls, network=None):
        path = os.environ.get("TRMM_CORTENDESK_CONFIG_FILE")
        if not path:
            return None
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            if network:
                raw.update(network)
            origin = cls.https_origin(raw["origin"])
            client_api_origin = cls.https_origin(raw.get("client_api_origin", origin))
            automation_origin = cls.https_origin(raw.get("automation_origin", origin))
            books = {
                int(client): int(book) for client, book in raw["client_books"].items()
            }
            if len(set(books.values())) != len(books) or any(
                min(client, book) < 1 for client, book in books.items()
            ):
                raise ValueError
            token = raw["token"]
            if not re.fullmatch(r"[!-~]{16,512}", token):
                raise ValueError
            binary_hashes = [
                raw[key] for key in ("client_sha256", "client_library_sha256")
            ]
            if any(not re.fullmatch(r"[a-f0-9]{64}", value) for value in binary_hashes):
                raise ValueError
            endpoint = [raw[key] for key in ("id_server", "relay_server", "public_key")]
            if any(not re.fullmatch(r"[!-~]{1,255}", value) for value in endpoint):
                raise ValueError
            operators = frozenset(int(user) for user in raw["operator_ids"])
            if any(user < 1 for user in operators):
                raise ValueError
            pilot_agents = frozenset(raw["pilot_agent_ids"])
            if not isinstance(raw["pilot_agent_ids"], list) or any(
                not isinstance(agent, str) or not agent or len(agent) > 255
                for agent in pilot_agents
            ):
                raise ValueError
            ca_bundle = raw.get("ca_bundle", True)
            if ca_bundle is not True and (
                not isinstance(ca_bundle, str) or not Path(ca_bundle).is_absolute()
            ):
                raise ValueError
            allow_cli_password_rotation = raw.get("allow_cli_password_rotation", False)
            use_websocket = raw.get("use_websocket", False)
            if not isinstance(allow_cli_password_rotation, bool) or not isinstance(
                use_websocket, bool
            ):
                raise ValueError
            return cls(
                origin,
                client_api_origin,
                automation_origin,
                books,
                operators,
                *endpoint,
                *binary_hashes,
                ca_bundle,
                token,
                Fernet(raw["vault_key"].encode("ascii")),
                pilot_agents,
                allow_cli_password_rotation,
                use_websocket,
            )
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            raise CortenDeskError("CortenDesk configuration is invalid.") from None

    @staticmethod
    def https_origin(value):
        normalized = value.rstrip("/")
        parts = urlsplit(normalized)
        if (
            parts.scheme != "https"
            or len(normalized) > 200
            or not parts.hostname
            or parts.username is not None
            or parts.path
            or parts.query
            or parts.fragment
            or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?", parts.netloc)
            or (parts.port is not None and not 1 <= parts.port <= 65535)
        ):
            raise ValueError
        return normalized


class AddressBook:
    def __init__(self, config, book_id):
        self.config = config
        self.book_id = book_id
        self.path = f"/api/v1/address-books/{book_id}"

    def request(self, method, suffix="", payload=None):
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.request(
                    method,
                    self.config.automation_origin + self.path + suffix,
                    headers={
                        "Authorization": f"Bearer {self.config.token}",
                        "Accept": "application/json",
                    },
                    json=payload,
                    timeout=(3, 5),
                    allow_redirects=False,
                    verify=self.config.ca_bundle,
                ) as response:
                    if not 200 <= response.status_code < 300:
                        raise CortenDeskError(
                            f"CortenDesk rejected the address book request (HTTP {response.status_code})."
                        )
                    data = response.json()
                    if isinstance(data, dict) and data.get("code") == 0:
                        return data["data"]
        except (requests.RequestException, KeyError, ValueError):
            pass
        raise CortenDeskError("CortenDesk returned no usable address book response.")

    def check_shared(self):
        data = self.request("GET")
        if (
            not isinstance(data, dict)
            or data.get("id") != self.book_id
            or data.get("is_personal") is not False
        ):
            raise CortenDeskError(
                "CortenDesk did not verify the configured shared address book."
            )

    def sync_password(self, rustdesk_id, hostname, password):
        rows = self.request("GET", "/peers")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise CortenDeskError("CortenDesk returned an invalid peer list.")
        matches = [row for row in rows if row.get("rustdesk_id") == rustdesk_id]
        if len(matches) > 1:
            raise CortenDeskError(
                "The CortenDesk address book contains duplicate RustDesk IDs."
            )
        if matches:
            peer_id = matches[0].get("id")
            if type(peer_id) is not int or peer_id < 1:
                raise CortenDeskError("CortenDesk returned an invalid peer ID.")
            result = self.request("PUT", f"/peers/{peer_id}", {"password": password})
        else:
            result = self.request(
                "POST",
                "/peers",
                {
                    "rustdesk_id": rustdesk_id,
                    "hostname": hostname,
                    "alias": hostname,
                    "platform": "Windows",
                    "password": password,
                },
            )
        if (
            not isinstance(result, dict)
            or result.get("rustdesk_id") != rustdesk_id
            or result.get("has_password") is not True
        ):
            raise CortenDeskError(
                "CortenDesk did not confirm the peer password update."
            )
