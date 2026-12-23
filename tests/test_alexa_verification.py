"""
Unit tests for Alexa Skills Kit request signature and header verification.
"""

import datetime
import base64
import json
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from fastapi import HTTPException

import cloud.alexa_verification as alexa_verification
from cloud.alexa_verification import (
    validate_cert_url,
    verify_alexa_request,
    verify_request_timestamp,
)

TEST_CERT_URL = "https://s3.amazonaws.com/echo.api/test-certificate.pem"
TEST_SKILL_ID = "amzn1.ask.skill.test-skill-1234"


@pytest.fixture
def alexa_request_signer(monkeypatch):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Alexa request test certificate")]
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before((now - datetime.timedelta(days=1)).replace(tzinfo=None))
        .not_valid_after((now + datetime.timedelta(days=1)).replace(tzinfo=None))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("echo-api.amazon.com")]),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )

    async def get_test_certificate(_cert_url):
        return certificate

    monkeypatch.setattr(alexa_verification, "get_certificate", get_test_certificate)

    def sign(payload):
        raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        signature = private_key.sign(raw_body, padding.PKCS1v15(), hashes.SHA256())
        request = SimpleNamespace(
            headers={
                "SignatureCertChainUrl": TEST_CERT_URL,
                "Signature": base64.b64encode(signature).decode("ascii"),
            }
        )
        return request, raw_body

    return sign


def _alexa_payload(timestamp=None, skill_id=TEST_SKILL_ID):
    request = {"type": "LaunchRequest"}
    if timestamp is not None:
        request["timestamp"] = timestamp
    return {
        "request": request,
        "session": {"application": {"applicationId": skill_id}},
    }


def test_validate_cert_url_valid():
    """Official Amazon certificate URL formats pass validation."""
    valid_urls = [
        "https://s3.amazonaws.com/echo.api/echo-api-cert.pem",
        "https://s3.amazonaws.com/echo.api/echo-api-cert-8.pem",
        "https://s3.amazonaws.com:443/echo.api/echo-api-cert.pem",
        "HTTPS://S3.AMAZONAWS.COM/echo.api/cert.pem",
    ]
    for url in valid_urls:
        assert validate_cert_url(url), f"Failed for valid URL: {url}"


def test_validate_cert_url_invalid():
    """Non-compliant certificate URLs are strictly rejected."""
    invalid_urls = [
        "http://s3.amazonaws.com/echo.api/echo-api-cert.pem",  # HTTP not HTTPS
        "https://not-amazon.com/echo.api/echo-api-cert.pem",  # Malicious domain
        "https://s3.amazonaws.com/other/echo-api-cert.pem",  # Not /echo.api/
        "https://s3.amazonaws.com:8080/echo.api/echo-api-cert.pem",  # Invalid port
        "ftp://s3.amazonaws.com/echo.api/cert.pem",  # Invalid scheme
        "invalid-url-format",
    ]
    for url in invalid_urls:
        assert not validate_cert_url(url), f"Should have rejected invalid URL: {url}"


def test_verify_request_timestamp_fresh():
    """Timestamp within 150 seconds passes verification."""
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Should not raise
    verify_request_timestamp(now_iso, max_drift_seconds=150)


def test_verify_request_timestamp_stale_rejected():
    """Timestamp older than 150 seconds raises ValueError (anti-replay defense)."""
    old_time = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=200)
    old_iso = old_time.isoformat()

    with pytest.raises(ValueError, match="exceeds maximum allowed"):
        verify_request_timestamp(old_iso, max_drift_seconds=150)


@pytest.mark.asyncio
async def test_verify_alexa_request_accepts_valid_signature_and_skill(
    alexa_request_signer,
):
    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    request, raw_body = alexa_request_signer(_alexa_payload(timestamp))

    result = await verify_alexa_request(request, raw_body, TEST_SKILL_ID)

    assert result["session"]["application"]["applicationId"] == TEST_SKILL_ID


@pytest.mark.asyncio
async def test_verify_alexa_request_rejects_invalid_signature(alexa_request_signer):
    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    request, raw_body = alexa_request_signer(_alexa_payload(timestamp))
    request.headers["Signature"] = base64.b64encode(b"invalid signature").decode(
        "ascii"
    )

    with pytest.raises(HTTPException) as exc_info:
        await verify_alexa_request(request, raw_body, TEST_SKILL_ID)

    assert exc_info.value.status_code == 400
    assert "verification failed" in exc_info.value.detail


@pytest.mark.asyncio
async def test_verify_alexa_request_rejects_missing_timestamp(alexa_request_signer):
    request, raw_body = alexa_request_signer(_alexa_payload())

    with pytest.raises(HTTPException) as exc_info:
        await verify_alexa_request(request, raw_body, TEST_SKILL_ID)

    assert exc_info.value.status_code == 400
    assert "timestamp" in exc_info.value.detail


@pytest.mark.asyncio
async def test_verify_alexa_request_rejects_expired_timestamp(alexa_request_signer):
    old_timestamp = (
        datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=200)
    ).isoformat()
    request, raw_body = alexa_request_signer(_alexa_payload(old_timestamp))

    with pytest.raises(HTTPException) as exc_info:
        await verify_alexa_request(request, raw_body, TEST_SKILL_ID)

    assert exc_info.value.status_code == 400
    assert "exceeds maximum allowed" in exc_info.value.detail


@pytest.mark.asyncio
async def test_verify_alexa_request_rejects_incorrect_skill_id(alexa_request_signer):
    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    request, raw_body = alexa_request_signer(
        _alexa_payload(timestamp, skill_id="amzn1.ask.skill.other")
    )

    with pytest.raises(HTTPException) as exc_info:
        await verify_alexa_request(request, raw_body, TEST_SKILL_ID)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Application ID mismatch"
