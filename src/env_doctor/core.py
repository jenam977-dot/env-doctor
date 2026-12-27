"""Env Doctor core: compare .env, .env.example and GitHub workflow env/secret refs.

Values are read only to classify them (empty / placeholder / secret-like).
They are never stored in findings and never printed.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SEVERITY_ORDER = {"low": 1, "medium": 2, "high": 3, "critical": 4}

SECRET_KEY_RE = re.compile(
    r"(SECRET|TOKEN|PASSWORD|PASSWD|API_?KEY|PRIVATE|CREDENTIAL|AUTH|DSN|DATABASE_URL)", re.I
)
SECRET_VALUE_RES = [
    re.compile(r"^sk-[A-Za-z0-9_\-]{16,}$"),                    # OpenAI-style
    re.compile(r"^gh[pousr]_[A-Za-z0-9]{20,}$"),                # GitHub token
    re.compile(r"^github_pat_[A-Za-z0-9_]{20,}$"),
    re.compile(r"^AKIA[0-9A-Z]{16}$"),                          # AWS access key
    re.compile(r"^xox[baprs]-[A-Za-z0-9\-]{10,}$"),             # Slack
    re.compile(r"^AIza[0-9A-Za-z_\-]{20,}$"),                   # Google API key
    re.compile(r"^-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"^eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+$"),  # JWT
    re.compile(r"^[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s:@]+@"),  # URL with password
]
PLACEHOLDER_RE = re.compile(
    r"^(|changeme|change-me|xxx+|your[-_].*|<.*>|\$\{.*\}|example.*|placeholder|todo|none|null|0{4,}|test|dummy|sample.*)$",
    re.I,
)
KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ASSIGN_RE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
SECRET_REF_RE = re.compile(r"\$\{\{\s*secrets\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
VARS_REF_RE = re.compile(r"\$\{\{\s*vars\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
ENV_REF_RE = re.compile(r"\$\{\{\s*env\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
# workflow literal env:  KEY: value   (indented, inside env: block tracked by caller)
YAML_KV_RE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*):\s*(.+?)\s*$")


@dataclass
class Entry:
    key: str
    line: int
    empty: bool
    placeholder: bool
    secret_like_value: bool
    secret_like_key: bool


@dataclass
class ParsedEnv:
    path: str
    entries: dict[str, Entry] = field(default_factory=dict)
    duplicates: list[tuple[str, int]] = field(default_factory=list)
    invalid_lines: list[int] = field(default_factory=list)


@dataclass
class Finding:
    rule: str
    severity: str
    key: str
    file: str
    line: int
    message: str
    fix: str

    def to_dict(self):
        return {
            "rule": self.rule, "severity": self.severity, "key": self.key,
            "file": self.file, "line": self.line,
            "message": self.message, "fix": self.fix,
        }


def _classify(value: str) -> tuple[bool, bool, bool]:
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    elif " #" in v:  # unquoted inline comment
        v = v.split(" #", 1)[0].strip()
    empty = v == ""
    placeholder = bool(PLACEHOLDER_RE.match(v))
    secret = any(r.match(v) for r in SECRET_VALUE_RES)
    return empty, placeholder, secret


def parse_env_file(path: Path) -> ParsedEnv:
    parsed = ParsedEnv(path=str(path))
    for lineno, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = ASSIGN_RE.match(line)
        if not m:
            parsed.invalid_lines.append(lineno)
            continue
        key, value = m.group(1), m.group(2)
        empty, placeholder, secret = _classify(value)
        if key in parsed.entries:
            parsed.duplicates.append((key, lineno))
        parsed.entries[key] = Entry(
            key=key, line=lineno, empty=empty, placeholder=placeholder,
            secret_like_value=secret, secret_like_key=bool(SECRET_KEY_RE.search(key)),
        )
    return parsed


def scan_workflows(root: Path):
    """Return (secret_refs, vars_refs, env_refs, literal_env) keyed by name -> (file, line, secret_like)."""
    secret_refs, vars_refs, env_refs, literal_env = {}, {}, {}, {}
    wf_dir = root / ".github" / "workflows"
    files = []
    if wf_dir.is_dir():
        files = sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml"))
    for wf in files:
        in_env_block = False
        env_indent = None
        for lineno, raw in enumerate(wf.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for regex, store in ((SECRET_REF_RE, secret_refs), (VARS_REF_RE, vars_refs), (ENV_REF_RE, env_refs)):
                for name in regex.findall(raw):
                    store.setdefault(name, (str(wf), lineno, False))
            stripped = raw.strip()
            indent = len(raw) - len(raw.lstrip())
            if stripped == "env:" or stripped.startswith("env:"):
                in_env_block, env_indent = True, indent
                continue
            if in_env_block:
                if stripped and indent <= env_indent:
                    in_env_block = False
                else:
                    m = YAML_KV_RE.match(raw)
                    if m and "${{" not in m.group(3):
                        key, value = m.group(2), m.group(3)
                        _, placeholder, secret = _classify(value)
                        literal_env.setdefault(key, (str(wf), lineno, secret or (
                            bool(SECRET_KEY_RE.search(key)) and not placeholder)))
    return secret_refs, vars_refs, env_refs, literal_env


def _git_tracked(root: Path, rel: str) -> bool:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--error-unmatch", rel],
            capture_output=True, text=True, timeout=10,
        )
        return out.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _gitignored(root: Path, rel: str) -> bool:
    gi = root / ".gitignore"
    if not gi.is_file():
        return False
    for raw in gi.read_text(encoding="utf-8", errors="replace").splitlines():
        pat = raw.strip()
        if pat in (rel, "/" + rel, ".env*", "*.env") or pat == rel + "*":
            return True
    return False


def diagnose(root: Path, env_name=".env", example_name=".env.example") -> list[Finding]:
    findings: list[Finding] = []
    env_path, ex_path = root / env_name, root / example_name
    env = parse_env_file(env_path) if env_path.is_file() else None
    example = parse_env_file(ex_path) if ex_path.is_file() else None
    secret_refs, vars_refs, env_refs, literal_env = scan_workflows(root)

    def add(rule, sev, key, file, line, msg, fix):
        findings.append(Finding(rule, sev, key, file, line, msg, fix))

    if env is None and example is None and not (secret_refs or literal_env):
        raise FileNotFoundError(
            f"no {env_name}, {example_name} or workflow env/secret refs found in {root}")

    # --- committed / unignored .env ---
    if env is not None:
        if _git_tracked(root, env_name):
            add("ED001", "critical", env_name, str(env_path), 0,
                f"{env_name} is tracked by git — its secrets may already be in history",
                f"git rm --cached {env_name}, add it to .gitignore, and rotate every secret in it")
        elif (root / ".git").exists() and not _gitignored(root, env_name):
            add("ED002", "high", env_name, str(root / ".gitignore"), 0,
                f"{env_name} is not covered by .gitignore — one `git add .` commits your secrets",
                f"add a line '{env_name}' to .gitignore")

    # --- per-file checks ---
    for parsed, is_example in ((env, False), (example, True)):
        if parsed is None:
            continue
        for key, line in parsed.duplicates:
            add("ED003", "medium", key, parsed.path, line,
                f"{key} is defined more than once — the last value silently wins",
                "keep one definition")
        for line in parsed.invalid_lines:
            add("ED004", "low", "", parsed.path, line,
                "line is not KEY=value, a comment, or blank — most parsers skip or choke on it",
                "fix or remove the line")
        for e in parsed.entries.values():
            if e.key != e.key.upper():
                add("ED005", "low", e.key, parsed.path, e.line,
                    f"{e.key} is not UPPER_SNAKE_CASE — many tools and CI systems treat names case-sensitively",
                    "rename to upper case everywhere")
            if is_example and e.secret_like_value:
                add("ED006", "critical", e.key, parsed.path, e.line,
                    f"{e.key} in the example file looks like a real secret, not a placeholder",
                    "replace with a placeholder and rotate that secret")
            elif is_example and e.secret_like_key and not e.empty and not e.placeholder:
                add("ED007", "high", e.key, parsed.path, e.line,
                    f"{e.key} is secret-named but the example value is not an obvious placeholder",
                    "use an empty value or 'changeme' in the example")
            if not is_example and e.empty:
                add("ED008", "medium", e.key, parsed.path, e.line,
                    f"{e.key} is set but empty — apps often crash or silently use a default",
                    "fill it, or remove the line if it is optional")
            if not is_example and e.placeholder and not e.empty:
                add("ED009", "high", e.key, parsed.path, e.line,
                    f"{e.key} still holds a placeholder value from the example",
                    "replace it with the real value")

    # --- cross-file comparison ---
    if env is not None and example is not None:
        for key, e in example.entries.items():
            if key not in env.entries:
                add("ED010", "high", key, str(env_path), 0,
                    f"{key} is in {example_name} but missing from {env_name} — 'works on my machine' starts here",
                    f"add {key}= to {env_name}")
        for key, e in env.entries.items():
            if key not in example.entries:
                add("ED011", "medium", key, str(env_path), e.line,
                    f"{key} is in {env_name} but not documented in {example_name} — teammates and CI will miss it",
                    f"add {key}= (placeholder) to {example_name}")
    elif example is not None and env is None:
        add("ED012", "high", env_name, str(env_path), 0,
            f"{example_name} exists but {env_name} does not — copy it and fill in real values",
            f"cp {example_name} {env_name}")
    elif env is not None and example is None:
        add("ED013", "medium", example_name, str(ex_path), 0,
            f"no {example_name} — nobody else knows which variables this app needs",
            f"create {example_name} with every key and placeholder values")

    # --- workflow comparison ---
    documented = set(example.entries) if example else set()
    local = set(env.entries) if env else set()
    for name, (file, line, _) in secret_refs.items():
        if name in ("GITHUB_TOKEN",):
            continue
        if documented and name not in documented:
            add("ED014", "medium", name, file, line,
                f"workflow uses secrets.{name} but it is not documented in {example_name}",
                f"add {name}= to {example_name} and set the secret in repo settings")
    for name, (file, line, _) in vars_refs.items():
        if documented and name not in documented:
            add("ED015", "low", name, file, line,
                f"workflow uses vars.{name} but it is not documented in {example_name}",
                f"document {name} in {example_name}")
    for name, (file, line, secret_like) in literal_env.items():
        if secret_like:
            add("ED016", "critical", name, file, line,
                f"workflow sets {name} to a literal secret-like value in plain text",
                f"move it to repo secrets and use ${{{{ secrets.{name} }}}}")
        elif documented and name not in documented and name not in local:
            add("ED017", "low", name, file, line,
                f"workflow defines env {name} which appears in neither {env_name} nor {example_name}",
                "document it, or remove it if stale")

    findings.sort(key=lambda f: (-SEVERITY_ORDER[f.severity], f.rule, f.key))
    return findings


# ---------------- advanced: code usage, entropy, drift ----------------
import math
from collections import Counter

CODE_EXTS = {".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".go", ".rb", ".php", ".java", ".sh", ".bash"}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".next", "target"}
CODE_PATTERNS = [
    re.compile(r"""os\.environ(?:\.get)?\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""),
    re.compile(r"""os\.environ\[\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""),
    re.compile(r"""os\.getenv\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""),
    re.compile(r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"""process\.env\[\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""),
    re.compile(r"import\.meta\.env\.([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"""(?:os\.Getenv|System\.getenv|getenv|ENV\[)\s*\(?\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""),
]


def shannon_entropy_bits(value: str) -> float:
    """Rough entropy estimate. The value itself is never returned or printed."""
    if not value:
        return 0.0
    counts = Counter(value)
    n = len(value)
    per_char = -sum((c / n) * math.log2(c / n) for c in counts.values())
    return round(per_char * n, 1)


def scan_code_usage(root: Path):
    """Map env var name -> list of (file, line) where code reads it. Dependency graph edges."""
    usage: dict[str, list[tuple[str, int]]] = {}
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix not in CODE_EXTS or not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            for pat in CODE_PATTERNS:
                for name in pat.findall(line):
                    usage.setdefault(name, []).append((str(path), lineno))
    return usage


def drift_score(findings) -> tuple[int, str]:
    weights = {"critical": 25, "high": 10, "medium": 4, "low": 1}
    score = max(0, 100 - sum(weights[f.severity] for f in findings))
    grade = ("healthy" if score >= 90 else "minor drift" if score >= 70
             else "serious drift" if score >= 40 else "broken / unsafe")
    return score, grade


def diagnose_advanced(root: Path, env_name=".env", example_name=".env.example"):
    """diagnose() + code-usage graph + weak-secret entropy. Returns (findings, usage)."""
    findings = diagnose(root, env_name, example_name)
    env_path, ex_path = root / env_name, root / example_name
    env = parse_env_file(env_path) if env_path.is_file() else None
    example = parse_env_file(ex_path) if ex_path.is_file() else None
    usage = scan_code_usage(root)
    documented = set(example.entries) if example else set()
    local = set(env.entries) if env else set()

    def add(rule, sev, key, file, line, msg, fix):
        findings.append(Finding(rule, sev, key, file, line, msg, fix))

    for name, sites in sorted(usage.items()):
        if name not in documented and name not in local:
            f, line = sites[0]
            add("ED018", "high", name, f, line,
                f"code reads {name} ({len(sites)} site(s)) but it is in neither {env_name} nor {example_name} — fresh clones and CI will break",
                f"add {name}= to {example_name} and set it in {env_name} / CI secrets")
        elif documented and name not in documented:
            f, line = sites[0]
            add("ED019", "medium", name, f, line,
                f"code reads {name} but {example_name} does not document it",
                f"add {name}= (placeholder) to {example_name}")
    if usage and example:
        for name, e in example.entries.items():
            if name not in usage:
                add("ED020", "low", name, str(ex_path), e.line,
                    f"{name} is documented but no code reads it — stale config or read dynamically",
                    "remove it, or keep if a framework reads it implicitly")
    # weak secret entropy (value never printed, only the estimate)
    if env:
        for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = ASSIGN_RE.match(raw.strip())
            if not m:
                continue
            key, value = m.group(1), m.group(2).strip().strip("\"'")
            if SECRET_KEY_RE.search(key) and value and not PLACEHOLDER_RE.match(value):
                bits = shannon_entropy_bits(value)
                if bits < 50:
                    e = env.entries.get(key)
                    add("ED021", "medium", key, str(env_path), e.line if e else 0,
                        f"{key} looks weak (estimated entropy ~{bits:.0f} bits) — short or low-variety secrets are guessable",
                        "use a long random value (32+ characters) from a password manager")
    findings.sort(key=lambda f: (-SEVERITY_ORDER[f.severity], f.rule, f.key))
    return findings, usage


def missing_documented_keys(root: Path, env_name=".env", example_name=".env.example") -> list[str]:
    """Keys that should be added to .env.example (names only, never values)."""
    env_path, ex_path = root / env_name, root / example_name
    documented = set(parse_env_file(ex_path).entries) if ex_path.is_file() else set()
    wanted = set()
    if env_path.is_file():
        wanted |= set(parse_env_file(env_path).entries)
    wanted |= set(scan_code_usage(root))
    secret_refs, vars_refs, _, _ = scan_workflows(root)
    wanted |= {k for k in secret_refs if k != "GITHUB_TOKEN"} | set(vars_refs)
    return sorted(wanted - documented)


def write_example(root: Path, env_name=".env", example_name=".env.example") -> list[str]:
    """Append missing keys to .env.example with empty placeholders. Never copies values."""
    missing = missing_documented_keys(root, env_name, example_name)
    if not missing:
        return []
    ex_path = root / example_name
    existing = ex_path.read_text(encoding="utf-8") if ex_path.is_file() else ""
    block = ("\n" if existing and not existing.endswith("\n") else "") + \
            "# Added by env-doctor (fill in real values in .env / CI secrets, never here)\n" + \
            "".join(f"{k}=\n" for k in missing)
    ex_path.write_text(existing + block, encoding="utf-8")
    return missing
