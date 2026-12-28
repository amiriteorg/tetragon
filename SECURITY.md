# Security

Please report vulnerabilities privately through GitHub's **Report a vulnerability**
(Security › Advisories) on the repository, not in a public issue. Say what is affected, how
to reproduce it and what an attacker gains. You can expect a first answer within a week.

What counts:

- leaking a stored key (Datafordeler, Dataforsyningen, Google Maps Platform) into logs,
  files, tool results or requests to a service other than its own;
- a project file, source document, provider response or MCP call that makes Tetragon run
  code, write outside its workspace, or reach the network beyond the configured services;
- path traversal through project IDs, references, builds or packages.

Tetragon has no arbitrary code execution tool and no network control port. The FreeCAD and
Blender workers run as separate processes without the API keys in their environment.

## Accepted dependency warnings

| Warning | Package | Why it is accepted | Until |
|---|---|---|---|
| CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9) | Pillow 13.0.0 and older | `ImageMath` can crash on integer division. No fixed version exists, and Tetragon doesn't use `ImageMath`. | A fixed Pillow, or 31 March 2027, when `osv-scanner` reports it again |

The repository's owner accepted it for `pip-audit` and `osv-scanner` in December 2026. `tests/test_security_audit.py` fails if Tetragon starts to use
`ImageMath`, if Pillow changes version, or if `osv-scanner.toml` accepts anything else. To
remove it, delete `osv-scanner.toml`, that test, this section, and `--ignore-vuln` in
`.agents/engineering.json`, `.github/workflows/tests.yml` and `README.md`.
