# Security Architecture and Hardening

Controlling a personal Windows computer remotely requires rigorous defense-in-depth across every network boundary. This document outlines the security controls implemented in this project.

---

## 1. Threat Model & Mitigations

| Threat | Attack Vector | Mitigation Implemented |
| :--- | :--- | :--- |
| **Arbitrary Remote Code Execution (RCE)** | Attacker sends malicious shell command (e.g. `rmdir /s /q C:\`) | **Strict Predefined Allowlist**: The agent only executes hard-coded functions registered in `command_registry.py`. No raw command strings or shell input are ever accepted. Subprocesses are invoked with `shell=False`. |
| **Command Injection via Parameters** | Malicious arguments in slots (e.g. `youtube; calc.exe`) | **Strict Allowlist & Sanitization**: Website opening accepts only approved keys matching `APPROVED_WEBSITES`. Arbitrary URLs or shell metacharacters are rejected. |
| **Unauthorized Broker Access** | Port scanner attempts to enqueue commands or impersonate the agent | **Required Credentials**: The cloud service and Windows Agent require the same high-entropy bearer token (at least 32 characters); known development defaults are rejected. REST and WebSocket authentication use constant-time token comparison. |
| **Forged Alexa Requests** | Attacker sends fake HTTP POST to `/alexa` endpoint | **Mandatory Amazon ASK Verification**: Signature verification cannot be disabled. The service verifies the certificate URL and SAN, validates the RSA-SHA256 signature, enforces the configured Skill ID, and requires a valid timestamp. |
| **Replay Attacks** | Re-transmitting previously recorded requests | **Required Timestamp Window**: Alexa requests must have a timestamp within 150 seconds of current UTC time. Command records enforce a 30-second TTL. |
| **Command History Disclosure** | Unauthenticated caller reads execution records or agent diagnostics | **Dashboard Authentication**: Command history, command status, agent diagnostics, and the dashboard require configured HTTP Basic credentials. |
| **Cross-Origin Browser Access** | An untrusted site attempts credentialed access to the broker | **No CORS Middleware**: The dashboard is same-origin and the Alexa and Windows Agent clients do not require browser CORS access. |
| **Accidental Destructive Execution** | Ambiguous voice request triggers shutdown | **Two-Step Confirmation**: Shutdown and restart commands require explicit verbal confirmation ("Are you sure you want to shut down? Say yes to confirm"). |
| **Accidental Duplicate Execution** | Network drops causing client to retry POST request | **Idempotency Keys**: Commands track idempotency keys. Repeated submissions within the validity window return the existing command result without re-executing. |
| **Credential Leakage in Logs** | Secrets accidentally printed to stdout or log files | **Sensitive Data Filter**: `SensitiveDataFilter` scrubs bearer tokens, passwords, and secrets from console and file logs. |
| **Denial of Service / Flooding** | Rapid spamming of authenticated command enqueue requests | **Sliding Window Rate Limiter**: Limits the enqueue endpoint per IP (120 req/min by default) without restricting legitimate burst usage. |

---

## 2. Alexa Skills Kit Cryptographic Verification

Amazon requires that all public HTTPS custom skill endpoints verify incoming requests cryptographically. Our implementation in `cloud/alexa_verification.py` enforces the complete official Amazon verification standard:

1. **Certificate URL Validation**:
   - URL scheme must be `https`.
   - Hostname must be `s3.amazonaws.com` (case-insensitive).
   - Port must be `443`.
   - Path must start with `/echo.api/`.
2. **Certificate Properties Check**:
   - Certificate must be currently valid (current time between `not_valid_before` and `not_valid_after`).
   - Subject Alternative Name (SAN) extension must contain `echo-api.amazon.com`.
3. **RSA Signature Verification**:
   - Extracts the public key from the validated certificate.
   - Decodes the `Signature` header from Base64.
   - Verifies the RSA-SHA256 signature against the raw HTTP request body bytes.
4. **Replay Defense**:
   - Inspects `request.timestamp` in the JSON body.
   - Enforces that the drift does not exceed 150 seconds.
5. **Application ID Verification**:
   - Matches `session.application.applicationId` against the configured `ALEXA_SKILL_ID`.

---

## 3. Strict Predefined Command Allowlist

Arbitrary shell execution is completely prevented:

1. **No External Shell Strings**: External requests specify only a `command_id` (e.g. `open_chrome`, `lock_pc`).
2. **No `shell=True`**: All system subprocesses are executed with explicit argument lists (e.g. `["shutdown.exe", "/s", "/t", "60"]`) without invoking `cmd.exe` or `powershell.exe`.
3. **Parameter Allowlisting**: The `open_website` command only accepts site identifiers configured in `APPROVED_WEBSITES` (e.g. `google`, `youtube`, `github`). Passing arbitrary URLs like `http://attacker-site.com` or malicious shell arguments is immediately rejected with an `UNAPPROVED_URL` error.

---

## 4. Secret Management Best Practices

1. **Never Commit Secrets**: The repository includes `.env.example` with blank required credentials. The `.gitignore` file strictly excludes `.env`, `*.key`, `*.pem`, and `*.db`.
2. **Required Production Configuration**: Set `AGENT_AUTH_TOKEN`, `ALEXA_SKILL_ID`, `ALEXA_VERIFY_SIGNATURE=true`, `DASHBOARD_USERNAME`, and `DASHBOARD_PASSWORD` in Render. The agent token must also be set privately in the Windows Agent's `.env`; use the same randomly generated value on both sides.
3. **Rotating Tokens**: Rotate the agent token by updating `AGENT_AUTH_TOKEN` in Render and in the Windows Agent's private `.env`, then restart the agent.
4. **No Secrets in URLs**: WebSocket authentication uses the `Authorization: Bearer` header. Never put tokens in `BROKER_WS_URL` query parameters.
5. **Zero Windows Credentials**: The system never requires, prompts for, or stores your Windows account password.

The broker currently stores records in SQLite. On Render, use a persistent disk for the SQLite file if command history must survive restarts; a PostgreSQL URL is not supported by the current SQLite-only database layer.
