# Security Policy

## Supported versions

Security fixes land on the `main` branch and ship in the next published
release. Run the latest release from the
[releases page](https://github.com/mistral-review/workflow/releases) and
verify its archive against `checksums.txt` before extraction. Fixes are
developed and verified on `main` (see [CONTRIBUTING.md](CONTRIBUTING.md)).

## Reporting a vulnerability

Report security issues privately through **GitHub Private Vulnerability
Reporting**:

<https://github.com/mistral-review/workflow/security/advisories/new>

This opens a private advisory visible only to you and the maintainers.
**Do not** report vulnerabilities in public issues, discussions, or pull
requests.

Note: a repository administrator must enable Private Vulnerability
Reporting in the repository settings for this channel to accept reports.

## What to include

- A description of the issue and its potential impact.
- Steps to reproduce or a proof of concept.
- The affected component (worker, packaging script, deploy configuration)
  and the version or commit SHA you tested.

## What not to include

- **Never paste real credentials, API keys, tokens, or private keys.** Use
  placeholder values and reproduce with test accounts you own.
- Do not include other users' data, code from private repositories, or
  webhook payloads containing secrets.

## Response

This project is maintained on a best-effort basis: there is no guaranteed
response time and no service-level agreement. The maintainers investigate
valid reports and coordinate the fix and its disclosure with you through
the private advisory.
