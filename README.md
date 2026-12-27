# Env Doctor

**"Works on my machine, fails in CI" — usually one missing environment variable.**

Env Doctor compares the four places your config lives and shows exactly where they drift apart:

1. `.env` (your machine)
2. `.env.example` (what teammates are told)
3. GitHub workflow `env:` / `secrets.*` / `vars.*` references (CI)
4. Your code — every `os.environ`, `os.getenv`, `process.env`, `import.meta.env` read

**Values are never printed.** Findings show key names, files and lines only — safe to paste into an issue or CI log.

## Install

```bash
pip install env-file-doctor
```

## Use

```bash
env-doctor .                 # scan current project
env-doctor . --graph         # include the code-usage graph
env-doctor . --format json   # table | json | markdown | html
env-doctor . --format html --output report.html
env-doctor . --strict        # fail CI on medium and above
env-doctor . --write-example # append missing keys to .env.example (placeholders only)
env-doctor . --watch         # re-run when env/workflow files change
```

Example output:

```
Env Doctor — drift score 62/100 (serious drift)
critical 0  high 2  medium 1  low 1

[HIGH    ] ED010 AWS_REGION  .env
           AWS_REGION is in .env.example but missing from .env
           fix: add AWS_REGION= to .env
[HIGH    ] ED018 DEPLOY_TOKEN  app.py:4
           code reads DEPLOY_TOKEN (1 site(s)) but it is in neither .env nor .env.example
           fix: add DEPLOY_TOKEN= to .env.example and set it in .env / CI secrets
```

## What it finds

| Rule | Problem |
|---|---|
| ED001/002 | `.env` tracked by git, or not in `.gitignore` |
| ED003/004/005 | duplicate keys, invalid lines, non-UPPER_SNAKE names |
| ED006/007 | real-looking secret committed in `.env.example` |
| ED008/009 | empty values, placeholders (`changeme`) left in `.env` |
| ED010/011 | missing from `.env`, undocumented in `.env.example` |
| ED012/013 | example without `.env`, or `.env` without an example |
| ED014–017 | workflow secrets/vars/env not documented; literal secrets in workflow YAML |
| ED018/019 | code reads a variable that is documented nowhere |
| ED020 | documented variable no code reads (stale config) |
| ED021 | weak secret (estimated entropy, value never shown) |

Every run ends in a **drift score** (100 = all four sources agree) so you can watch it improve.

## CI

```yaml
- run: pip install env-file-doctor
- run: env-doctor . --strict
```

Exit codes: `0` clean (or below `--fail-on`), `1` findings at/above threshold, `2` error.

Zero dependencies, Python 3.10+, MIT.

Made by [Manas Jena](https://github.com/jenam977-dot). Feedback and issues welcome.
