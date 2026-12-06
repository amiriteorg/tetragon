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
