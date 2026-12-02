import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class CredentialDecryptionError(Exception):
    """Raised when stored ciphertext cannot be decrypted or authenticated."""


class CredentialVault:
    """Encrypts OAuth tokens and API keys at rest with MultiFernet key rotation."""

    def __init__(self, master_keys: list[bytes], active_key_version: int = 1) -> None:
        if not master_keys:
            raise ValueError("CredentialVault requires at least one Fernet key")
        self._fernets = [Fernet(k) for k in master_keys]
        self._multi = MultiFernet(self._fernets)
        self.active_key_version = active_key_version

    def encrypt_payload(self, payload: dict[str, Any]) -> tuple[bytes, int]:
        serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ciphertext = self._multi.encrypt(serialized)
        return ciphertext, self.active_key_version

    def decrypt_payload(self, ciphertext: bytes) -> dict[str, Any]:
        try:
            plaintext = self._multi.decrypt(ciphertext)
            data = json.loads(plaintext.decode("utf-8"))
        except (InvalidToken, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CredentialDecryptionError("Failed to decrypt credential payload") from exc
        if not isinstance(data, dict):
            raise CredentialDecryptionError("Decrypted credential payload must be a JSON object")
        return data

    def rotate_ciphertext(self, ciphertext: bytes) -> tuple[bytes, int]:
        try:
            rotated = self._multi.rotate(ciphertext)
        except InvalidToken as exc:
            raise CredentialDecryptionError("Cannot rotate invalid credential ciphertext") from exc
        return rotated, self.active_key_version
