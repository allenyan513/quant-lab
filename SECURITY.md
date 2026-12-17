# Security

## Reporting a vulnerability

Please don't open a public issue. Report it privately on GitHub: the repository's **Security** tab, then
**Report a vulnerability**. You'll get an answer there, and the fix is published once it is ready.

Include what you found, how to reproduce it, and what it lets someone do. Never include a real key or token, yours or
anyone's.

## What counts

- A key or token that could leak: QuantLab printing, logging or writing your FMP key (or a cloud token) where others can
  read it, or committing it.
- The optional cloud service (`quantlab/cloud/`): a way past its token checks, or `/files` serving anything beyond the
  daily result files in `results/`.
- Running code you didn't mean to run: a crafted data file, notebook or strategy folder that runs commands when QuantLab
  only reads it.

A strategy you write runs as Python on your own machine with your own rights, as any script does: that is how it works,
not a vulnerability.

## Supported versions

Only the latest `main`.
