from cryptography.fernet import Fernet
import pytest

from app.core.config import Settings
from app.core.locks import ConcurrencyCoordinator, InMemoryLockBackend
from app.core.logging import REDACTED, scrub_sensitive_data
from app.core.security import CredentialDecryptionError, CredentialVault
from app.modules.connectors.contracts import VerificationStage
from app.modules.connectors.registry import build_documented_provider_registry


def test_configurable_provider_api_versions_propagate_to_registry() -> None:
    settings = Settings(
        meta_graph_api_version="v26.0",
        google_ads_api_version="v25",
        linkedin_api_version="202610",
        openai_ads_api_version="v1",
        google_sheets_api_version="v4",
    )
    registry = build_documented_provider_registry(settings)

    assert registry["meta_ads"].configured_api_version == "v26.0"
    assert registry["google_ads"].configured_api_version == "v25"
    assert registry["linkedin_ads"].configured_api_version == "202610"
    assert registry["openai_ads"].configured_api_version == "v1"
    for cap in registry.values():
        assert cap.verification_stage == VerificationStage.DOCUMENTED_UNVERIFIED
        assert len(cap.official_docs_urls) >= 1


def test_invalid_linkedin_version_rejected() -> None:
    with pytest.raises(ValueError, match="YYYYMM"):
        Settings(linkedin_api_version="v2026")


def test_credential_vault_encryption_and_key_rotation() -> None:
    old_key = Fernet.generate_key()
    new_key = Fernet.generate_key()

    vault_v1 = CredentialVault([old_key], active_key_version=1)
    ciphertext_v1, ver1 = vault_v1.encrypt_payload(
        {"access_token": "tok_live_123", "refresh_token": "ref_456"}
    )
    assert ver1 == 1
    assert b"tok_live_123" not in ciphertext_v1

    # Rotate with [new_key, old_key] -> decrypts v1 seamlessly and re-encrypts under new_key
    vault_v2 = CredentialVault([new_key, old_key], active_key_version=2)
    assert vault_v2.decrypt_payload(ciphertext_v1)["access_token"] == "tok_live_123"

    rotated_ct, ver2 = vault_v2.rotate_ciphertext(ciphertext_v1)
    assert ver2 == 2

    # Retire old_key completely -> rotated ciphertext still decrypts under new_key alone
    vault_only_new = CredentialVault([new_key], active_key_version=2)
    assert vault_only_new.decrypt_payload(rotated_ct)["refresh_token"] == "ref_456"
    with pytest.raises(CredentialDecryptionError):
        vault_only_new.decrypt_payload(ciphertext_v1)


def test_secret_redaction_scrubs_tokens_and_bearer_headers() -> None:
    raw_event = {
        "event": "oauth_exchange_failed",
        "access_token": "ya29.super-secret",
        "nested": {
            "client_secret": "my-secret",
            "headers": {"Authorization": "Bearer sk-live-openai-ads-key"},
            "safe_field": "campaign_daily",
        },
        "Authorization_note": "Bearer abc.def.ghi",
    }
    cleaned = scrub_sensitive_data(raw_event)
    assert cleaned["access_token"] == REDACTED
    assert cleaned["nested"]["client_secret"] == REDACTED
    assert cleaned["nested"]["headers"]["Authorization"] == REDACTED
    assert cleaned["nested"]["safe_field"] == "campaign_daily"
    assert "[REDACTED]" in cleaned["Authorization_note"]


def test_worksheet_concurrency_lock_enforces_owner_token() -> None:
    coordinator = ConcurrencyCoordinator(InMemoryLockBackend())
    ws_key = coordinator.worksheet_write_key("1BxiMVs0XRA5", "Campaign Daily")

    lease_1 = coordinator.acquire(ws_key, ttl_seconds=60)
    assert lease_1 is not None

    # Concurrent export to same spreadsheet + tab (even with different casing/spaces) is blocked
    same_ws_key = coordinator.worksheet_write_key("1BxiMVs0XRA5", "  campaign daily ")
    assert coordinator.acquire(same_ws_key, ttl_seconds=60) is None

    # Non-owner cannot release lock
    forged_lease = type(lease_1)(key=ws_key, owner_token="wrong-owner")
    assert coordinator.release(forged_lease) is False

    # True owner releases lock cleanly
    assert coordinator.release(lease_1) is True
    assert coordinator.acquire(ws_key, ttl_seconds=60) is not None
