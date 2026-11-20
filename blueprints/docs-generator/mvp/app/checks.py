"""Code checks on the generated docs. They run on Claude's README and again on every edit.

    check_readme(text, view)  -> flags
    check_pages(pages)        -> flags (secrets in the API reference)
    has_blocking(flags)       -> True if the export must wait

Blocking flags stop the export: a secret, a placeholder, or a command that can't work
in this repository (a missing npm script, file, module, Makefile target or folder).
Warnings are for a person to look at: a link, path, name or route the repository
doesn't have, a required variable the README doesn't mention, a placeholder inside a
command, or a "download a script and run it" command.

Why code and not a second AI pass: each of these is a lookup with a yes/no answer
("does package.json have a setup-telemetry script?"). Code answers it every time, for
free, and can show the developer the reason. Commands are only checked inside
bash/sh/shell/console code blocks; nothing is ever run.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from .facts import COMPOSE_FILES, URL_RE, RepoFacts, normalize_package
from .mdtext import LINK_RE, blocks, code, inline_code, is_relative_link, without_code
from .redact import find_secrets

BLOCKING = frozenset({"secret", "placeholder", "broken_command"})
FLAG_MESSAGES = {
    "secret": "This looks like a secret. Remove it: a README is public.",
    "placeholder": "A placeholder was left in. Replace it with the real text or remove it.",
    "broken_command": "This command can't work in this repository.",
    "command_placeholder": "Replace the <...> part before running this: as written, the shell reads < and > as "
    "redirects.",
    "pipe_to_shell": "This command downloads a script and runs it at once. Make sure readers should do that.",
    "unknown_link": "This link isn't anywhere in the repository. Check that it is right.",
    "unknown_path": "This file or folder isn't in the repository.",
    "unknown_name": "This name isn't in the code. Check the spelling, or that it still exists.",
    "unknown_route": "No route in the code matches this request.",
    "undocumented_env": "The code needs this environment variable, but the README doesn't mention it.",
}

SHELL_LANGUAGES = frozenset({"bash", "sh", "shell", "zsh", "console", "shell-session", "sh-session", "terminal"})
PROMPT_LANGUAGES = frozenset({"console", "shell-session", "sh-session", "terminal"})  # only "$ " lines are commands
SEPARATORS = frozenset({"&&", "||", ";", "&", ";;"})
WRITE_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>"})
# Paths a README may use without the repository having them: made by the developer or by an install step.
ALWAYS_PRESENT = frozenset({".env", ".venv", "venv", "env", "node_modules", "__pycache__"})
# `python -m X` that work without X being in the repository or its dependencies.
TOOL_MODULES = frozenset(
    {
        "pip", "venv", "ensurepip", "unittest", "doctest", "http", "json", "pdb", "cProfile", "profile", "timeit",
        "zipapp", "compileall", "py_compile", "site", "webbrowser", "pydoc", "trace", "sysconfig", "platform",
        "calendar", "base64", "gzip", "zipfile", "tarfile", "uuid", "idlelib", "asyncio", "sqlite3", "mimetypes",
        "tokenize", "ast", "dis", "pstats", "tracemalloc", "smtpd", "build", "twine", "pipx", "black", "ruff",
        "mypy", "flake8", "isort", "pylint", "coverage", "tox", "nox", "mkdocs", "pre_commit", "wheel",
        "setuptools", "virtualenv", "pytest",
    }
)
YARN_BUILTINS = frozenset(
    {
        "add", "audit", "autoclean", "bin", "cache", "check", "config", "constraints", "create", "dedupe", "dlx",
        "exec", "explain", "generate-lock-entry", "global", "help", "import", "info", "init", "install",
        "licenses", "link", "list", "login", "logout", "node", "npm", "outdated", "owner", "pack", "patch",
        "plugin", "policies", "publish", "rebuild", "remove", "search", "set", "stage", "tag", "team", "unlink",
        "unplug", "up", "upgrade", "upgrade-interactive", "version", "versions", "why", "workspace", "workspaces",
    }
)
PNPM_BUILTINS = frozenset(
    {
        "add", "approve-builds", "audit", "bin", "ci", "config", "create", "dedupe", "deploy", "dlx", "doctor",
        "env", "exec", "fetch", "help", "i", "import", "init", "install", "install-test", "it", "licenses", "link",
        "list", "ls", "outdated", "pack", "patch", "patch-commit", "prune", "publish", "rebuild", "remove", "rm",
        "root", "self-update", "server", "setup", "store", "uninstall", "unlink", "up", "update", "why", "x",
    }
)
PIP_VALUE_FLAGS = frozenset(
    {"-i", "--index-url", "--extra-index-url", "-t", "--target", "-f", "--find-links", "--prefix", "--root",
     "--python-version", "--platform", "--implementation", "--abi", "--src", "--upgrade-strategy", "--progress-bar"}
)
PYTEST_VALUE_FLAGS = frozenset(
    {"-k", "-m", "-p", "-c", "-o", "--rootdir", "--maxfail", "-n", "--cov-report", "--junitxml", "--log-level",
     "--durations", "--tb", "-W", "--basetemp", "--deselect", "--ignore", "--confcutdir", "--import-mode"}
)
DOCKER_BUILD_VALUE_FLAGS = frozenset(
    {"-t", "--tag", "--build-arg", "--target", "--platform", "--network", "--label", "--secret", "--ssh",
     "--cache-from", "--cache-to", "--progress", "-o", "--output", "--add-host", "--iidfile", "--shm-size", "-m",
     "--memory", "--build-context"}
)
GIT_CLONE_VALUE_FLAGS = frozenset(
    {"--depth", "-b", "--branch", "-o", "--origin", "-c", "--config", "--reference", "--separate-git-dir",
     "--filter", "-j", "--jobs", "-u", "--upload-pack", "--template", "--shallow-since", "--shallow-exclude"}
)
CURL_VALUE_FLAGS = frozenset(
    {"-H", "--header", "-o", "--output", "-u", "--user", "-A", "--user-agent", "-e", "--referer", "-b", "--cookie",
     "-c", "--cookie-jar", "-m", "--max-time", "--connect-timeout", "-w", "--write-out", "-T", "--upload-file",
     "-x", "--proxy", "--retry", "-K", "--config"}
)
CURL_DATA_FLAGS = frozenset({"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--json", "-F", "--form"})
FASTAPI_BUILTIN_ROUTES = frozenset({"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"})

PYTHON_RE = re.compile(r"python[\d.]*|py")
PIP_RE = re.compile(r"pip[\d.]*")
APP_RE = re.compile(r"^([A-Za-z_][\w.]*):([A-Za-z_]\w*)(\(.*\))?$")
LOCAL_URL_RE = re.compile(r"^(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d+)?(/[^\s?#]*)?")
PIPE_TO_SHELL_RE = re.compile(
    r"\b(?:curl|wget|iwr|irm)\b[^|\n]*\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:(?:ba|z|da|k)?sh|python[\d.]*|iex|node)\b"
    r"|\b(?:ba|z)?sh\s+<\(\s*(?:curl|wget)\b",
    re.IGNORECASE,
)
COMMAND_PLACEHOLDER_RE = re.compile(r"<[A-Za-z][\w.-]*(?:[ -][\w.-]+)*>")

BRACKET_RE = re.compile(r"(?<![\]\\!])\[([^\[\]\n]{1,60})\](?![(\[:])")
PLACEHOLDER_RES = [
    re.compile(r"\b(?:TODO|TBD|FIXME)\b"),
    re.compile(r"\blorem ipsum\b", re.IGNORECASE),
    re.compile(r"\{\{[^}\n]{0,60}\}\}"),
    re.compile(r"<(?:your|insert|enter|add)[ _-][^>\n]{0,40}>", re.IGNORECASE),
]
PATH_TOKEN_RE = re.compile(r"^(?:\.{1,2}/)?[\w@.+-]+(?:/[\w@.+-]+)*/?$")
IDENT_RE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\(\))?$")
PATH_EXTENSIONS = frozenset(
    {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".toml", ".yaml", ".yml", ".md", ".txt", ".cfg",
     ".ini", ".sh", ".html", ".css", ".sql", ".go", ".rs", ".rb", ".java", ".lock", ".example", ".sample", ".env",
     ".xml", ".csv", ".ipynb"}
)
KNOWN_FILENAMES = frozenset({"Dockerfile", "Makefile", "LICENSE", "Procfile", "Gemfile", "Pipfile"})
MIME_TOPS = frozenset({"application", "text", "image", "audio", "video", "multipart", "font", "model"})
EXAMPLE_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "example.com", "example.org", "example.net"})
COMMON_WORDS = frozenset(
    {
        "true", "false", "null", "none", "undefined", "nan", "get", "post", "put", "patch", "delete", "head",
        "options", "json", "yaml", "toml", "html", "http", "https", "url", "uri", "api", "cli", "sql", "sqlite",
        "utf", "utf8", "localhost", "npm", "npx", "yarn", "pnpm", "node", "nodejs", "python", "python3", "pip",
        "pip3", "pipx", "uv", "poetry", "pytest", "uvicorn", "gunicorn", "docker", "git", "make", "curl", "wget",
        "bash", "zsh", "powershell", "venv", "virtualenv", "mkdocs", "env", "dotenv", "main", "master", "stdin",
        "stdout", "stderr", "sudo", "brew", "apt", "winget", "conda", "deno", "bun", "cargo", "java", "maven",
        "gradle", "ruby", "gem", "php", "composer", "dotnet", "jest", "mocha", "vitest", "eslint", "prettier",
        "ruff", "black", "mypy", "tox", "nox", "nvm", "pyenv", "readme", "license",
    }
)


def flag(code_: str, detail: str = "", line: int | None = None) -> dict[str, Any]:
    return {"code": code_, "message": FLAG_MESSAGES[code_], "blocking": code_ in BLOCKING, "detail": detail,
            "line": line}


def has_blocking(flags: list[dict[str, Any]]) -> bool:
    return any(f["blocking"] for f in flags)


# ---------- what the docs may refer to ----------


@dataclass
class RepoView:
    """The repository as the checks see it: its facts, plus files that exist without having
    been read (.env, lockfiles, node_modules/) and the files the export adds (mkdocs.yml)."""

    facts: RepoFacts
    extra_paths: set[str] = field(default_factory=set)
    project_names: set[str] = field(default_factory=set)  # the folder a `git clone` makes
    repo_url: str = ""

    def __post_init__(self) -> None:
        self.files = self.facts.file_paths()
        self.dirs = self.facts.dir_paths()
        extra = {p.rstrip("/") for p in self.extra_paths if p and p != "…"}
        self.extra = extra
        self.extra_dirs = {"/".join(p.split("/")[: i + 1]) for p in extra for i in range(p.count("/"))}
        self.basenames = {PurePosixPath(p).name for p in self.files | extra}
        self.names = {n.lower() for n in self.facts.names}
        self.urls = {u.rstrip("/") for u in self.facts.urls}
        self.dependencies = set(self.facts.dependencies)
        self.fastapi = "fastapi" in self.names
        self.python_tests = any(f.role == "test" and f.language == "python" for f in self.facts.files)

    def exists(self, path: str) -> bool:
        path = path.rstrip("/")
        return (path in ("", ".") or path in self.files or path in self.dirs or path in self.extra
                or path in self.extra_dirs or path.split("/")[0] in ALWAYS_PRESENT)

    def is_dir(self, path: str) -> bool:
        path = path.rstrip("/")
        return path == "" or path in self.dirs or path in self.extra_dirs or (path in self.extra and path not in self.files)


# ---------- reading commands out of the README ----------


def shell_commands(text: str) -> list[tuple[int, str]]:
    """(line number, command) for each command in bash/sh/shell/console blocks.
    Comment lines are skipped and lines ending in a backslash are joined."""
    out: list[tuple[int, str]] = []
    for block in blocks(text):
        if block.kind != "code" or block.lang not in SHELL_LANGUAGES:
            continue
        pending, start = "", 0
        for offset, raw in enumerate(block.text.split("\n")):
            number = block.line + offset
            line = raw.strip()
            if not pending:
                if block.lang in PROMPT_LANGUAGES:
                    if not line.startswith(("$ ", "% ")):
                        continue  # command output, not a command
                    line = line[2:].strip()
                else:
                    line = re.sub(r"^\$\s+", "", line)
                if not line or line.startswith("#"):
                    continue
                start = number
            if line.endswith("\\"):
                pending += line[:-1].rstrip() + " "
                continue
            out.append((start, pending + line))
            pending = ""
        if pending.strip():
            out.append((start, pending.strip()))
    return out


def strip_comment(line: str) -> str:
    """Cut a shell comment: a # at the start of a word, outside quotes (not the # in a URL)."""
    quote, previous = "", " "
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and previous.isspace():
            return line[:i].rstrip()
        previous = ch
    return line


def split_command(line: str) -> tuple[list[list[list[str]]], list[str]] | None:
    """'a x && b | c > out' -> ([[['a', 'x']], [['b'], ['c']]], ['out']): commands, each a pipeline
    of argument lists, and the files written by > redirects. None if the quoting is broken."""
    lexer = shlex.shlex(strip_comment(line), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    commands: list[list[list[str]]] = []
    pipeline: list[list[str]] = []
    argv: list[str] = []
    written: list[str] = []
    skip: str | None = None  # the redirect whose target comes next
    for token in tokens:
        if skip is not None:
            if skip in WRITE_REDIRECTS:
                written.append(token)
            skip = None
            continue
        if token in SEPARATORS:
            if argv:
                pipeline.append(argv)
            if pipeline:
                commands.append(pipeline)
            pipeline, argv = [], []
        elif token in ("|", "|&"):
            if argv:
                pipeline.append(argv)
            argv = []
        elif token and set(token) <= set("<>&|"):
            if argv and argv[-1].isdigit():
                argv.pop()  # 2>&1
            skip = token
        elif token in ("(", ")", "{", "}"):
            continue
        else:
            argv.append(token)
    if argv:
        pipeline.append(argv)
    if pipeline:
        commands.append(pipeline)
    return commands, written


def clean_argv(argv: list[str]) -> list[str]:
    """Drop what comes before the real program: VAR=value, sudo, env. `export ...` checks nothing."""
    i = 0
    while i < len(argv):
        token = argv[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", token):
            i += 1
        elif token in ("sudo", "env", "command", "exec", "time", "nohup"):
            i += 1
            while i < len(argv) and argv[i].startswith("-"):
                i += 1
        elif token in ("export", "set", "unset", "echo", "printf"):
            return []
        else:
            break
    return argv[i:]


def route_regex(path: str) -> re.Pattern[str]:
    """'/notes/{note_id}' or '/rates/:item' -> a pattern that matches '/notes/3'."""
    parts = []
    for segment in path.strip("/").split("/"):
        if not segment:
            continue
        if re.fullmatch(r"\{[^}:]+:path\}|\*\w*|:\w+\*|<path:[^>]+>", segment):
            parts.append(".+")
            continue
        pieces = re.split(r"(\{[^}]+\}|:\w+\??|<[^>]+>)", segment)
        parts.append("".join("[^/]+" if re.fullmatch(r"\{[^}]+\}|:\w+\??|<[^>]+>", p) else re.escape(p)
                             for p in pieces if p))
    return re.compile("^/" + "/".join(parts) + "/?$")


class _CommandChecker:
    """Follows the README's commands in order, like a reader typing them, from the repository root."""

    def __init__(self, view: RepoView):
        self.view = view
        self.cwd: str | None = ""  # None: somewhere we can't follow, so paths aren't checked
        self.created: set[str] = set()
        self.installed: set[str] = set()  # packages installed by `pip install name`
        self.clone_dirs: set[str] = set()
        self.flags: list[dict[str, Any]] = []
        self.line = 0
        self.source = ""

    # ---------- helpers ----------

    def broken(self, reason: str) -> None:
        shown = self.source if len(self.source) <= 120 else self.source[:117] + "..."
        self.flags.append(flag("broken_command", f"{code(shown)}: {reason}", self.line))

    def warn(self, code_: str, detail: str) -> None:
        self.flags.append(flag(code_, detail, self.line))

    def path(self, raw: str) -> str | None:
        """The path from the repository root, or None when it can't be checked."""
        if self.cwd is None or not raw or raw.startswith(("/", "~", "$")) or re.match(r"^[A-Za-z]:", raw):
            return None
        if any(ch in raw for ch in "*?$`\\"):
            return None
        joined = posixpath.normpath(posixpath.join(self.cwd, raw))
        if joined == ".":
            return ""
        return None if joined.startswith("..") else joined

    def exists(self, path: str) -> bool:
        return self.view.exists(path) or any(path == c or path.startswith(c + "/") for c in self.created)

    def need(self, raw: str, what: str) -> bool:
        """False (and a flag) if the path is certainly missing."""
        path = self.path(raw)
        if path is None or self.exists(path):
            return True
        self.broken(f"{what} {code(raw)} isn't in the repository")
        return False

    def create(self, raw: str) -> None:
        path = self.path(raw)
        if path:
            self.created.add(path.rstrip("/"))

    def local_module(self, module: str, base: str = "") -> bool | None:
        """True: found; False: not in the repository; None: can't tell."""
        root = self.path(base or ".")
        if root is None:
            return None
        rel = module.replace(".", "/")
        for prefix in (root, posixpath.join(root, "src") if root else "src"):
            for candidate in (f"{rel}.py", f"{rel}/__init__.py", f"{rel}/__main__.py"):
                if self.exists(posixpath.join(prefix, candidate) if prefix else candidate):
                    return True
        return False

    # ---------- the walk ----------

    def run(self, text: str) -> list[dict[str, Any]]:
        for number, line in shell_commands(text):
            self.line, self.source = number, line
            if PIPE_TO_SHELL_RE.search(line):
                self.warn("pipe_to_shell", code(line))
            if COMMAND_PLACEHOLDER_RE.search(line):
                self.warn("command_placeholder", code(line))
                continue  # the <...> part would be misread as redirects
            parsed = split_command(line)
            if parsed is None:
                continue
            commands, written = parsed
            for pipeline in commands:
                for argv in pipeline:
                    argv = clean_argv(argv)
                    if argv:
                        self.check(argv)
            for target in written:
                self.create(target)
        return self.flags

    def check(self, argv: list[str]) -> None:
        program, args = argv[0], argv[1:]
        name = PurePosixPath(program).name
        if name in ("npm", "yarn", "pnpm"):
            self.package_script(name, args)
        elif name == "node":
            self.node(args)
        elif PYTHON_RE.fullmatch(name):
            self.python(args)
        elif PIP_RE.fullmatch(name):
            self.pip(args)
        elif name == "uv":
            if args[:2] == ["pip", "install"]:
                self.pip(args[1:])
            elif args[:1] == ["venv"]:
                self.create(next((a for a in args[1:] if not a.startswith("-")), ".venv"))
            elif args[:1] == ["run"] and len(args) > 1:
                self.check(args[1:])
        elif name in ("poetry", "pdm", "pipenv", "hatch") and args[:1] == ["run"] and len(args) > 1:
            self.check(args[1:])
        elif name in ("pytest", "py.test"):
            self.pytest(args)
        elif name in ("uvicorn", "gunicorn", "hypercorn"):
            self.asgi(args)
        elif name == "docker" and args[:1] == ["compose"]:
            self.compose(args[1:])
        elif name == "docker-compose":
            self.compose(args)
        elif name == "docker" and (args[:1] == ["build"] or args[:2] in (["image", "build"], ["buildx", "build"])):
            self.docker_build(args[2:] if args[0] != "build" else args[1:])
        elif name == "make":
            self.make(args)
        elif name == "cd":
            self.cd(args)
        elif name in ("cp", "mv"):
            self.copy(args)
        elif name in ("mkdir", "touch"):
            for a in args:
                if not a.startswith("-"):
                    self.create(a)
        elif name in ("bash", "sh", "zsh"):
            if args and "-c" not in args and not args[0].startswith("-"):
                self.need(args[0], "the script")
        elif name in ("source", "."):
            if args:
                self.need(args[0], "the file")
        elif name == "virtualenv":
            self.create(next((a for a in args if not a.startswith("-")), "venv"))
        elif name == "git" and args[:1] == ["clone"]:
            self.clone(args[1:])
        elif name == "curl":
            self.curl(args)
        elif "/" in program and not program.startswith(("/", "~", "$")):
            self.need(program, "the script")

    # ---------- per program ----------

    def package_script(self, tool: str, args: list[str]) -> None:
        positional = [a for a in args if not a.startswith("-")]
        sub = positional[0] if positional else ("install" if tool != "npm" else "")
        script: str | None = None
        if sub in ("run", "run-script", "rum", "urn"):
            script = positional[1] if len(positional) > 1 else None
        elif sub in ("start", "test", "t", "tst"):
            script = "test" if sub in ("t", "tst") else sub
        elif sub in ("install", "i", "ci", "add") and len(positional) <= 1 and "-g" not in args:
            self.need("package.json", "the file")
            self.create("node_modules")
            return
        elif tool == "yarn" and sub and sub not in YARN_BUILTINS:
            script = sub
        elif tool == "pnpm" and sub and sub not in PNPM_BUILTINS:
            script = sub
        if script is None or self.cwd != "":
            return  # facts.py read the root package.json only
        if "package.json" not in self.view.files:
            self.broken("there is no package.json")
            return
        scripts = self.view.facts.npm_scripts
        if script in scripts or (script == "start" and "server.js" in self.view.files):
            return  # without a start script, `npm start` runs `node server.js`
        have = ", ".join(sorted(scripts)) or "none"
        self.broken(f'package.json has no "{script}" script (it has: {have})')

    def node(self, args: list[str]) -> None:
        skip = ("-e", "--eval", "-p", "--print", "-r", "--require", "--import", "--loader", "-i", "--interactive")
        if any(a in skip or a.startswith(("--eval=", "--require=", "--import=", "--loader=")) for a in args):
            return
        script = next((a for a in args if not a.startswith("-")), None)
        path = self.path(script) if script else None
        if path is None:
            return  # `node --test`, the REPL, or a path we can't check
        candidates = [path, *(path + ext for ext in (".js", ".mjs", ".cjs", ".ts")), path + "/index.js"]
        if not any(self.exists(c) for c in candidates):
            self.broken(f"the file {code(script)} isn't in the repository")

    def python(self, args: list[str]) -> None:
        i = 0
        while i < len(args):
            a = args[i]
            if a == "-m":
                if i + 1 < len(args):
                    self.module(args[i + 1], args[i + 2:])
                return
            if a.startswith("-m") and len(a) > 2:
                self.module(a[2:], args[i + 1:])
                return
            if a.startswith("-c") or a == "-":
                return
            if a in ("-W", "-X"):
                i += 2
                continue
            if a.startswith("-"):
                i += 1
                continue
            self.need(a, "the file")
            return

    def module(self, module: str, rest: list[str]) -> None:
        top = module.split(".")[0]
        if top == "pip":
            self.pip(rest)
        elif top in ("venv", "virtualenv"):
            self.create(next((a for a in rest if not a.startswith("-")), ".venv"))
        elif top == "pytest":
            self.pytest(rest)
        elif top in ("uvicorn", "gunicorn", "hypercorn"):
            self.dependency(top)
            self.asgi(rest)
        else:
            found = self.local_module(module)
            if found is not False or top in TOOL_MODULES:
                return
            if not self.dependency(top, flag_missing=False):
                self.broken(f"there is no module {code(module)} in the repository, and {code(top)} isn't one of "
                            "its dependencies")

    def dependency(self, package: str, *, flag_missing: bool = True) -> bool:
        name = normalize_package(package)
        ok = name in self.view.dependencies or name in self.installed
        if not ok and flag_missing:
            self.broken(f"{code(package)} isn't in the repository's dependencies, so it won't be installed")
        return ok

    def pip(self, args: list[str]) -> None:
        if not args or args[0] != "install":
            return
        args = args[1:]
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("-r", "--requirement", "-c", "--constraint"):
                if i + 1 < len(args):
                    self.need(args[i + 1], "the file")
                i += 2
            elif a.startswith(("--requirement=", "--constraint=")):
                self.need(a.split("=", 1)[1], "the file")
                i += 1
            elif re.match(r"^-[rc]\S", a):
                self.need(a[2:], "the file")
                i += 1
            elif a in ("-e", "--editable"):
                if i + 1 < len(args):
                    self.local_project(args[i + 1])
                i += 2
            elif a in PIP_VALUE_FLAGS:
                i += 2
            elif a.startswith("-"):
                i += 1
            else:
                if a == "." or a.startswith(("./", "../", ".[")):
                    self.local_project(a)
                else:
                    self.installed.add(normalize_package(re.split(r"[\[<>=!~;@ ]", a)[0]))
                i += 1

    def local_project(self, raw: str) -> None:
        raw = re.sub(r"\[[^\]]*\]$", "", raw)  # ".[dev]" -> "."
        if "://" in raw or raw.startswith("git+"):
            return
        path = self.path(raw)
        if path is None:
            return
        markers = ("pyproject.toml", "setup.py", "setup.cfg")
        if not any(self.exists(posixpath.join(path, m) if path else m) for m in markers):
            self.broken(f"{code(raw)} has no pyproject.toml or setup.py, so pip can't install it")

    def pytest(self, args: list[str]) -> None:
        if not self.view.python_tests:
            self.broken("the repository has no Python test files for pytest to run")
            return
        i = 0
        while i < len(args):
            a = args[i]
            if a in PYTEST_VALUE_FLAGS:
                i += 2
                continue
            if not a.startswith("-"):
                self.need(a.split("::")[0], "the test path")
            i += 1

    def asgi(self, args: list[str]) -> None:
        base, target = "", None
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("--app-dir", "--chdir") and i + 1 < len(args):
                base = args[i + 1]
                i += 2
                continue
            if a.startswith(("--app-dir=", "--chdir=")):
                base = a.split("=", 1)[1]
            elif target is None and APP_RE.match(a):
                target = a
            i += 1
        if target is None:
            return
        module, attr = APP_RE.match(target).group(1, 2)  # type: ignore[union-attr]
        found = self.local_module(module, base)
        if found is False:
            self.broken(f"the module {code(module)} isn't in the repository")
        elif found and attr.lower() not in self.view.names:
            self.broken(f"{code(attr)} isn't defined anywhere in the code")

    def compose(self, args: list[str]) -> None:
        files = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-f", "--file")]
        files += [a.split("=", 1)[1] for a in args if a.startswith("--file=")]
        if files:
            for f in files:
                self.need(f, "the compose file")
            return
        if self.cwd is None:
            return
        if not any(self.exists(posixpath.join(self.cwd, c) if self.cwd else c) for c in COMPOSE_FILES):
            self.broken("there is no compose file (compose.yaml or docker-compose.yml)")

    def docker_build(self, args: list[str]) -> None:
        dockerfile, context = None, None
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("-f", "--file"):
                dockerfile = args[i + 1] if i + 1 < len(args) else None
                i += 2
            elif a.startswith("--file="):
                dockerfile = a.split("=", 1)[1]
                i += 1
            elif a in DOCKER_BUILD_VALUE_FLAGS:
                i += 2
            else:
                if not a.startswith("-"):
                    context = a
                i += 1
        if context is None or context == "-" or "://" in context or context.startswith("git@"):
            return
        if dockerfile:
            self.need(dockerfile, "the Dockerfile")
            return
        if not self.need(context, "the build folder"):
            return
        path = self.path(context)
        if path is not None and not self.exists(posixpath.join(path, "Dockerfile") if path else "Dockerfile"):
            self.broken(f"there is no Dockerfile in {code(context)}")

    def make(self, args: list[str]) -> None:
        if any(a.startswith(("-C", "-f", "--directory", "--file", "--makefile")) for a in args) or self.cwd != "":
            return
        if not any(n in self.view.files for n in ("Makefile", "makefile", "GNUmakefile")):
            self.broken("there is no Makefile")
            return
        targets = set(self.view.facts.make_targets)
        if not targets:
            return
        for a in args:
            if not a.startswith("-") and "=" not in a and a not in targets:
                self.broken(f'the Makefile has no "{a}" target (it has: {", ".join(sorted(targets))})')

    def cd(self, args: list[str]) -> None:
        args = [a for a in args if not a.startswith("-")]
        if not args or args[0] == "~":
            self.cwd = None
            return
        target = args[0].rstrip("/") or "/"
        if target in self.clone_dirs:
            self.cwd = ""  # into the folder `git clone` just made: the repository root
            return
        path = self.path(target)
        if path is None:
            self.cwd = None
        elif self.view.is_dir(path) or path in self.created:
            self.cwd = path
        elif target in self.view.project_names:
            self.cwd = ""  # "cd notes-api": the reader is assumed to have the repository in that folder
        else:
            self.broken(f"there is no folder {code(target)} in the repository")
            self.cwd = None

    def copy(self, args: list[str]) -> None:
        positional = [a for a in args if not a.startswith("-")]
        if len(positional) < 2:
            return
        *sources, destination = positional
        for source in sources:
            self.need(source, "the file")
        self.create(destination)

    def clone(self, args: list[str]) -> None:
        positional = []
        i = 0
        while i < len(args):
            if args[i] in GIT_CLONE_VALUE_FLAGS:
                i += 2
                continue
            if not args[i].startswith("-"):
                positional.append(args[i])
            i += 1
        if not positional:
            return
        url = positional[0].rstrip("/")
        folder = positional[1] if len(positional) > 1 else url.rsplit("/", 1)[-1].removesuffix(".git")
        self.clone_dirs.add(folder.rstrip("/"))

    def curl(self, args: list[str]) -> None:
        method: str | None = None
        data = False
        urls: list[str] = []
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("-X", "--request"):
                method = args[i + 1].upper() if i + 1 < len(args) else None
                i += 2
                continue
            if re.match(r"^-X[A-Za-z]+$", a) or a.startswith("--request="):
                method = a[2:].upper() if a.startswith("-X") else a.split("=", 1)[1].upper()
            elif a in CURL_DATA_FLAGS:
                data = True
                i += 2
                continue
            elif a.startswith(("--data=", "--data-raw=", "--json=", "--form=")) or re.match(r"^-d\S", a):
                data = True
            elif a in ("-I", "--head"):
                method = method or "HEAD"
            elif a == "--url" and i + 1 < len(args):
                urls.append(args[i + 1])
                i += 2
                continue
            elif a in CURL_VALUE_FLAGS:
                i += 2
                continue
            elif not a.startswith("-"):
                urls.append(a)
            i += 1
        method = method or ("POST" if data else "GET")
        for url in urls:
            match = LOCAL_URL_RE.match(url)
            if match:
                self.route(method, unquote(match.group(1) or "/"))

    def route(self, method: str, path: str) -> None:
        routes = self.view.facts.routes
        if not routes or (self.view.fastapi and path.rstrip("/") in FASTAPI_BUILTIN_ROUTES):
            return
        matching = [r for r in routes if route_regex(r.path).match(path)]
        if any(r.method in (method, "ALL") or (method == "HEAD" and r.method == "GET") for r in matching):
            return
        detail = f"{code(method + ' ' + path)}"
        if matching:
            detail += f" (the code has {', '.join(sorted({r.method for r in matching}))} for this path)"
        self.warn("unknown_route", detail)


# ---------- prose ----------


def looks_like_path(span: str) -> bool:
    if not PATH_TOKEN_RE.match(span) or span.startswith("/"):
        return False
    trimmed = span.rstrip("/")
    if "/" in trimmed:
        return span.split("/")[0] not in MIME_TOPS
    if span.endswith("/"):
        return True
    name = PurePosixPath(trimmed).name
    return (PurePosixPath(name).suffix.lower() in PATH_EXTENSIONS or name in KNOWN_FILENAMES
            or (name.startswith(".") and len(name) > 1 and "." not in name[1:].rstrip(".")))


def _url_known(url: str, view: RepoView) -> bool:
    clean = url.rstrip("/.,;:!?")
    host = (urlsplit(clean).hostname or "").lower()
    if host in EXAMPLE_HOSTS or host.endswith((".example.com", ".example.org", ".example.net", ".local", ".localhost")):
        return True
    if clean in view.urls:
        return True
    repo = view.repo_url.rstrip("/")
    return bool(repo) and (clean == repo or clean.startswith(repo + "/") or clean == repo + ".git")


def _prose_checks(text: str, view: RepoView, created: set[str]) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    defined_refs = {r.lower() for r in re.findall(r"^ {0,3}\[([^\]\n]+)\]:\s*\S", text, re.M)}

    def path_known(raw: str) -> bool:
        path = posixpath.normpath(unquote(raw.removeprefix("./"))).rstrip("/")
        if path.startswith("..") or path == ".":
            return True  # outside the repository, or the root: nothing to check
        if view.exists(path) or path in created or any(path.startswith(c + "/") for c in created):
            return True
        return "/" not in path and path in view.basenames

    for block in blocks(text):
        if block.kind != "prose":
            continue
        bare = without_code(block.text)
        for offset, line in enumerate(bare.split("\n")):
            number = block.line + offset
            for match in BRACKET_RE.finditer(line):
                inside = match.group(1)
                if inside.strip() in ("", "x", "X") or inside.startswith(("^", "!")) or inside.lower() in defined_refs:
                    continue
                if inside == "REDACTED_SECRET":
                    continue  # reported as a secret
                flags.append(flag("placeholder", code(match.group(0)), number))
            for pattern in PLACEHOLDER_RES:
                for match in pattern.finditer(line):
                    flags.append(flag("placeholder", code(match.group(0)), number))
            for match in LINK_RE.finditer(line):
                target = match.group(2).strip("<>")
                if not is_relative_link(target):
                    continue
                path = target.split("#", 1)[0].split("?", 1)[0]
                if path and not path_known(path):
                    flags.append(flag("unknown_path", code(path), number))
        for offset, span in inline_code(block.text):
            number = block.line + offset
            if looks_like_path(span):
                if not path_known(span):
                    flags.append(flag("unknown_path", code(span), number))
            elif IDENT_RE.match(span) and span.lower().removesuffix("()") not in COMMON_WORDS:
                parts = [p for p in span.removesuffix("()").split(".") if len(p) >= 3]
                if parts and any(p.lower() not in view.names for p in parts):
                    flags.append(flag("unknown_name", code(span), number))

    for number, line in enumerate(text.split("\n"), start=1):
        for url in URL_RE.findall(line):
            if not _url_known(url, view):
                flags.append(flag("unknown_link", url.rstrip(".,;:!?"), number))
    return flags


def _secret_flags(text: str, where: str = "") -> list[dict[str, Any]]:
    prefix = f"{where}: " if where else ""
    return [flag("secret", f"{prefix}{kind}", line) for line, kind in find_secrets(text)]


def _dedupe(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out = []
    for f in flags:
        key = (f["code"], f["detail"], f["line"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return sorted(out, key=lambda f: (not f["blocking"], f["line"] or 0, f["code"]))


def check_readme(text: str, view: RepoView) -> list[dict[str, Any]]:
    """Every problem found in a README, blocking first, then by line."""
    commands = _CommandChecker(view)
    flags = commands.run(text)
    flags += _prose_checks(text, view, commands.created)
    for env in view.facts.env:
        if env.default is None and env.uses and not re.search(rf"\b{re.escape(env.name)}\b", text):
            flags.append(flag("undocumented_env", f"{code(env.name)} (read in {env.uses[0]})"))
    flags += _secret_flags(text)
    return _dedupe(flags)


def check_pages(pages: dict[str, str]) -> list[dict[str, Any]]:
    """The API reference is built from code facts plus Claude's summaries; check it for secrets."""
    flags: list[dict[str, Any]] = []
    for path, text in pages.items():
        flags += _secret_flags(text, path)
    return _dedupe(flags)
