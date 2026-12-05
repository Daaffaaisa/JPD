# Security Policy

## Supported Versions

Security fixes are provided on the latest release branch of **Just Press Download**.

| Version | Supported |
| --- | --- |
| Latest (`main` / `0.1.x`) | Yes |
| Older pre-release snapshots | No |

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, please report them privately using one of the following channels:

1. **GitHub Private Vulnerability Reporting** (preferred): Open a private security advisory under the repository's **Security -> Advisories** tab.
2. **Maintainer Security Email:** `<SECURITY_EMAIL>` *(TODO: replace placeholder before publishing)*

Please include:
- A clear description of the vulnerability and impact
- Reproduction steps or a minimal proof-of-concept
- Affected component (desktop app, loopback IPC server, native messaging host, protocol handler, or browser extension)
- Windows version and browser version (if applicable)

You can expect an initial acknowledgement within **72 hours** and a remediation timeline once the report is validated.

## Security Architecture

For full technical details on our loopback IPC hardening, HMAC server-ownership verification, extension allowlisting, filename sanitization, two-tier executable warnings, NTFS Mark of the Web (`Zone.Identifier`), and log secret scrubbing, see [`docs/SECURITY.md`](docs/SECURITY.md).
