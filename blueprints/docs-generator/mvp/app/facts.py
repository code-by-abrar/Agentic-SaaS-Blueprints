"""Facts about a repository, found by code (no AI): files, public symbols, HTTP routes,
environment variables, scripts, Docker files, license and links.

    extract(snapshot) -> RepoFacts

Every fact gets a short ID: F3 (file), D1 (folder), S12 (symbol), R2 (route), E1
(environment variable). Claude refers to facts by ID and code turns the IDs back into
names, so a generated doc can't name a function, route or variable the code doesn't
have. IDs follow sorted paths, so the same repository always gets the same IDs (and the
same prompt, which keeps the prompt cache warm when you regenerate).

Code is only parsed, never imported or run: `ast.parse` for Python, regular
expressions for JavaScript and TypeScript. Regular expressions miss unusual code;
that is fine for an MVP because a missed symbol is only a gap in the docs, never a
wrong claim. Other languages are read as text, without symbols.
"""

from __future__ import annotations

import ast
import copy
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath
from typing import Any

from .ingest import ENV_EXAMPLES, Snapshot

LANGUAGES = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin",
    ".rb": "ruby", ".php": "php", ".cs": "csharp", ".c": "c", ".h": "c", ".cpp": "cpp", ".swift": "swift",
    ".sh": "shell", ".sql": "sql", ".html": "html", ".css": "css", ".md": "markdown", ".rst": "text",
    ".txt": "text", ".json": "json", ".toml": "toml", ".yaml": "yaml", ".yml": "yaml",
}
CODE_LANGUAGES = frozenset(
    {"python", "javascript", "typescript", "go", "rust", "java", "kotlin", "ruby", "php", "csharp", "c", "cpp",
     "swift", "shell"}
)
MANIFESTS = frozenset(
    {
        "package.json", "pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "go.mod", "Cargo.toml", "Gemfile",
        "composer.json", "Makefile", "Procfile", "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
        "compose.yml", "compose.yaml", "tsconfig.json", "mkdocs.yml", ".python-version", ".nvmrc",
    }
)
COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
ENTRY_NAMES = frozenset(
    {"main.py", "app.py", "__main__.py", "cli.py", "manage.py", "wsgi.py", "asgi.py", "server.js", "index.js",
     "app.js", "main.js", "server.ts", "index.ts", "main.ts", "app.ts"}
)
TEST_DIRS = frozenset({"tests", "test", "__tests__", "spec", "specs"})
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}

URL_RE = re.compile(r"https?://[^\s<>\"'`)\]}]+")
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
MAX_URLS = 2000
MAX_NAMES = 30_000


# ---------- the facts ----------


@dataclass
class FileFact:
    id: str
    path: str
    language: str
    role: str  # readme, docs, manifest, license, test, entry, source, other
    lines: int
    doc: str = ""  # the module docstring's first paragraph (Python)


@dataclass
class DirFact:
    id: str
    path: str


@dataclass
class Symbol:
    id: str
    file: str
    name: str  # NoteStore.add for a method
    kind: str  # function, class, method
    signature: str
    line: int
    doc: str  # the docstring's (or JSDoc's) first paragraph; empty if none


@dataclass
class Route:
    id: str
    method: str  # GET, POST, ... (WS for a websocket)
    path: str  # with the router prefixes applied: /notes/{note_id}
    handler: str
    file: str
    line: int
    doc: str


@dataclass
class EnvVar:
    id: str
    name: str
    default: str | None  # None: no default in the code, so it must be set
    uses: list[str]  # "app/config.py:8"
    in_example: bool  # listed in .env.example


@dataclass
class RepoFacts:
    name: str = ""  # from package.json, pyproject.toml or setup.py
    files: list[FileFact] = field(default_factory=list)
    dirs: list[DirFact] = field(default_factory=list)
    symbols: list[Symbol] = field(default_factory=list)
    routes: list[Route] = field(default_factory=list)
    env: list[EnvVar] = field(default_factory=list)
    npm_scripts: dict[str, str] = field(default_factory=dict)
    package_manager: str = ""  # npm, yarn or pnpm
    bins: list[str] = field(default_factory=list)  # package.json "bin" commands
    py_scripts: dict[str, str] = field(default_factory=dict)  # pyproject [project.scripts]
    make_targets: list[str] = field(default_factory=list)
    # Package names from requirements*.txt, pyproject.toml and package.json, normalised
    # (lower case, "-" for "_" and "."), so `python -m some_tool` can be checked.
    dependencies: list[str] = field(default_factory=list)
    python_requires: str = ""
    node_engine: str = ""
    dockerfile: str = ""
    compose_file: str = ""
    ports: list[str] = field(default_factory=list)  # Dockerfile EXPOSE
    license_name: str = ""
    license_file: str = ""
    urls: list[str] = field(default_factory=list)  # every link that appears in the repository
    names: list[str] = field(default_factory=list)  # every identifier, for the "unknown name" check
    notes: list[str] = field(default_factory=list)  # files that couldn't be parsed

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RepoFacts:
        types = {"files": FileFact, "dirs": DirFact, "symbols": Symbol, "routes": Route, "env": EnvVar}
        kwargs = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        for key, kind in types.items():
            kwargs[key] = [kind(**item) for item in data.get(key, [])]
        return cls(**kwargs)

    # ---------- lookups ----------

    def by_id(self) -> dict[str, Any]:
        table: dict[str, Any] = {}
        for group in (self.files, self.dirs, self.symbols, self.routes, self.env):
            for item in group:
                table[item.id] = item
        return table

    def file_paths(self) -> set[str]:
        return {f.path for f in self.files}

    def dir_paths(self) -> set[str]:
        """Every folder that holds a kept file, at any depth."""
        out: set[str] = set()
        for path in self.file_paths():
            parts = path.split("/")[:-1]
            out.update("/".join(parts[: i + 1]) for i in range(len(parts)))
        return out

    def file(self, path: str) -> FileFact | None:
        return next((f for f in self.files if f.path == path), None)

    @property
    def has_tests(self) -> bool:
        return any(f.role == "test" for f in self.files)


# ---------- small helpers ----------


def first_paragraph(text: str | None, limit: int = 300) -> str:
    if not text:
        return ""
    para = re.split(r"\n\s*\n", text.strip(), maxsplit=1)[0]
    para = " ".join(para.split())
    return para if len(para) <= limit else para[: limit - 1].rstrip() + "…"


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def join_route(*parts: str) -> str:
    """'/notes' + '' + '/{id}' -> '/notes/{id}'. Never empty, never a double slash."""
    path = "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    return "/" + path


def language_of(path: str) -> str:
    name = PurePosixPath(path).name
    if name == "Dockerfile" or name.startswith("Dockerfile."):
        return "dockerfile"
    if name == "Makefile":
        return "make"
    return LANGUAGES.get(PurePosixPath(path).suffix.lower(), "")


def role_of(path: str, language: str) -> str:
    p = PurePosixPath(path)
    name, lower = p.name, p.name.lower()
    if lower.startswith("readme"):
        return "readme"
    if lower.startswith(("license", "licence", "copying")):
        return "license"
    if name in MANIFESTS or name in ENV_EXAMPLES or name.startswith("Dockerfile") or (
        lower.startswith("requirements") and lower.endswith(".txt")
    ):
        return "manifest"
    if language in CODE_LANGUAGES and (
        any(part in TEST_DIRS for part in p.parts[:-1])
        or re.match(r"^(test_.*\.py|.*_test\.(py|go)|.*\.(test|spec)\.[jt]sx?)$", name)
    ):
        return "test"
    if language in ("markdown", "text") and lower.endswith((".md", ".rst", ".txt")):
        return "docs"
    if language in CODE_LANGUAGES:
        return "entry" if name in ENTRY_NAMES else "source"
    return "other"


# ---------- Python ----------


@dataclass
class _PyRoute:
    method: str
    path: str
    handler: str
    line: int
    doc: str
    router: str  # the variable the decorator was on: app, router, bp


@dataclass
class _PyFile:
    doc: str = ""
    symbols: list[tuple[str, str, str, int, str]] = field(default_factory=list)  # name, kind, signature, line, doc
    routes: list[_PyRoute] = field(default_factory=list)
    prefixes: dict[str, str] = field(default_factory=dict)  # router variable -> its own prefix
    # include_router(target, prefix): (module path or None for this file, variable name, prefix)
    includes: list[tuple[str | None, str, str]] = field(default_factory=list)
    env: list[tuple[str, str | None, int]] = field(default_factory=list)  # name, default, line


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef, *, method: bool, name: str) -> str:
    args = copy.deepcopy(node.args)
    if method:
        positional = args.posonlyargs or args.args
        if positional and positional[0].arg in ("self", "cls"):
            positional.pop(0)
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
    return f"{prefix}{name}({ast.unparse(args)}){ret}"


def _class_signature(node: ast.ClassDef) -> str:
    init = next((b for b in node.body if isinstance(b, ast.FunctionDef) and b.name == "__init__"), None)
    if init is not None:
        return "class " + _signature(init, method=True, name=node.name).split(" -> ")[0]
    is_dataclass = any(
        (isinstance(d, ast.Name) and d.id == "dataclass")
        or (isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "dataclass")
        or (isinstance(d, ast.Attribute) and d.attr == "dataclass")
        for d in node.decorator_list
    )
    if is_dataclass:
        fields = []
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                text = f"{item.target.id}: {ast.unparse(item.annotation)}"
                if item.value is not None:
                    text += f" = {ast.unparse(item.value)}"
                fields.append(text)
        return f"class {node.name}({', '.join(fields)})"
    bases = ", ".join(ast.unparse(b) for b in node.bases)
    return f"class {node.name}({bases})" if bases else f"class {node.name}"


def _str_const(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_os_environ(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ" and isinstance(node.value, ast.Name)
            and node.value.id == "os") or (isinstance(node, ast.Name) and node.id == "environ")


def _env_call(call: ast.Call) -> bool:
    """os.getenv(...), getenv(...), os.environ.get(...)"""
    f = call.func
    if isinstance(f, ast.Attribute) and f.attr == "getenv" and isinstance(f.value, ast.Name) and f.value.id == "os":
        return True
    if isinstance(f, ast.Name) and f.id == "getenv":
        return True
    return isinstance(f, ast.Attribute) and f.attr == "get" and _is_os_environ(f.value)


def _default_text(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant):
        return None if node.value is None else str(node.value)
    return "(computed)"


def _env_helpers(tree: ast.Module) -> dict[str, int]:
    """Functions that read an env var named by one of their parameters: def _env_int(name, default)."""
    helpers: dict[str, int] = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        params = [a.arg for a in node.args.args]
        for inner in ast.walk(node):
            target = None
            if isinstance(inner, ast.Call) and _env_call(inner) and inner.args:
                target = inner.args[0]
            elif isinstance(inner, ast.Subscript) and _is_os_environ(inner.value):
                target = inner.slice
            if isinstance(target, ast.Name) and target.id in params:
                helpers[node.name] = params.index(target.id)
    return helpers


def _python_env(tree: ast.Module) -> list[tuple[str, str | None, int]]:
    found: list[tuple[str, str | None, int]] = []
    helpers = _env_helpers(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _env_call(node) and node.args:
            name = _str_const(node.args[0])
            if name:
                default = node.args[1] if len(node.args) > 1 else _keyword(node, "default")
                found.append((name, _default_text(default), node.lineno))
        elif isinstance(node, ast.Subscript) and _is_os_environ(node.value):
            name = _str_const(node.slice)
            if name and isinstance(node.ctx, ast.Load):
                found.append((name, None, node.lineno))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers:
            index = helpers[node.func.id]
            if len(node.args) > index:
                name = _str_const(node.args[index])
                if name:
                    default = node.args[index + 1] if len(node.args) > index + 1 else None
                    found.append((name, _default_text(default), node.lineno))
    return found


def _route_decorator(dec: ast.AST) -> tuple[str, list[str], str] | None:
    """@app.get("/x") -> ("app", ["GET"], "/x")"""
    if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and isinstance(dec.func.value, ast.Name)):
        return None
    attr = dec.func.attr
    path = _str_const(dec.args[0]) if dec.args else _str_const(_keyword(dec, "path") or _keyword(dec, "rule"))
    if path is None:
        return None
    if attr in HTTP_METHODS:
        methods = [attr.upper()]
    elif attr in ("route", "api_route"):
        methods_node = _keyword(dec, "methods")
        methods = [m.upper() for m in (_str_const(e) for e in getattr(methods_node, "elts", [])) if m] or ["GET"]
    elif attr == "websocket":
        methods = ["WS"]
    else:
        return None
    return dec.func.value.id, methods, path


def _imports(tree: ast.Module, module_path: str) -> dict[str, tuple[str, str | None]]:
    """Local name -> (dotted module, attribute or None). Relative imports are made absolute."""
    package = module_path.rsplit("/", 1)[0].split("/") if "/" in module_path else []
    out: dict[str, tuple[str, str | None]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = package[: len(package) - (node.level - 1)] if node.level else []
            dotted = ".".join([*base, *(node.module.split(".") if node.module else [])])
            for alias in node.names:
                out[alias.asname or alias.name] = (dotted, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    out[alias.asname] = (alias.name, None)
    return out


def _parse_python(path: str, text: str) -> _PyFile:
    tree = ast.parse(text, filename=path)
    result = _PyFile(doc=first_paragraph(ast.get_docstring(tree)))
    public_all: set[str] | None = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                public_all = {v for v in (_str_const(e) for e in node.value.elts) if v}

    def public(name: str) -> bool:
        return not name.startswith("_") and (public_all is None or name in public_all)

    # Routes at any depth: apps built in a factory (def create_app(): @app.get(...)) are common.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                found = _route_decorator(dec)
                if found:
                    router, methods, route_path = found
                    doc = first_paragraph(ast.get_docstring(node))
                    result.routes.extend(_PyRoute(m, route_path, node.name, node.lineno, doc, router) for m in methods)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if public(node.name):
                result.symbols.append((node.name, "function", _signature(node, method=False, name=node.name),
                                       node.lineno, first_paragraph(ast.get_docstring(node))))
        elif isinstance(node, ast.ClassDef) and public(node.name):
            result.symbols.append((node.name, "class", _class_signature(node), node.lineno,
                                   first_paragraph(ast.get_docstring(node))))
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("_"):
                    name = f"{node.name}.{item.name}"
                    result.symbols.append((name, "method", _signature(item, method=True, name=name), item.lineno,
                                           first_paragraph(ast.get_docstring(item))))
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            # router = APIRouter(prefix="/notes")  or  bp = Blueprint("x", __name__, url_prefix="/x")
            func = node.value.func
            func_name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            prefix = _str_const(_keyword(node.value, "prefix") or _keyword(node.value, "url_prefix"))
            if func_name in ("APIRouter", "Blueprint") and prefix:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        result.prefixes[target.id] = prefix

    imports = _imports(tree, path)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "include_router" and node.args):
            continue
        prefix = _str_const(_keyword(node, "prefix")) or ""
        target = node.args[0]
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
            module, attr = imports.get(target.value.id, (None, None))
            if module is not None:
                # from app.routers import notes -> notes.router lives in app.routers.notes
                dotted = f"{module}.{attr}" if attr else module
                result.includes.append((dotted, target.attr, prefix))
        elif isinstance(target, ast.Name):
            module, attr = imports.get(target.id, (None, None))
            if module is not None and attr:
                result.includes.append((module, attr, prefix))
            else:
                result.includes.append((None, target.id, prefix))
    result.env = _python_env(tree)
    return result


def _resolve_module(dotted: str, paths: set[str]) -> str | None:
    base = dotted.replace(".", "/")
    for root in ("", "src/"):
        for candidate in (f"{root}{base}.py", f"{root}{base}/__init__.py"):
            if candidate in paths:
                return candidate
    return None


# ---------- JavaScript / TypeScript ----------

_JS_NAME = r"[A-Za-z_$][\w$]*"
JS_FUNCTION = re.compile(
    rf"^[ \t]*(export[ \t]+(?:default[ \t]+)?)?(async[ \t]+)?function[ \t]*\*?[ \t]*({_JS_NAME})[ \t]*(?:<[^>\n]*>)?"
    r"[ \t]*\(([^)]*)\)",
    re.M,
)
JS_CLASS = re.compile(rf"^[ \t]*(export[ \t]+(?:default[ \t]+)?)?class[ \t]+({_JS_NAME})", re.M)
JS_ARROW = re.compile(
    rf"^[ \t]*(export[ \t]+)?const[ \t]+({_JS_NAME})[ \t]*(?::[^=\n]+)?=[ \t]*(async[ \t]+)?"
    rf"(?:function[ \t]*\(([^)]*)\)|\(([^)]*)\)[ \t]*(?::[^=\n]+)?=>|({_JS_NAME})[ \t]*=>)",
    re.M,
)
JS_CJS_OBJECT = re.compile(r"module\.exports[ \t]*=[ \t]*\{([^}]*)\}", re.S)
JS_CJS_SINGLE = re.compile(rf"(?:module\.)?exports\.({_JS_NAME})[ \t]*=")
JS_ROUTE = re.compile(rf"\b({_JS_NAME})\.(get|post|put|patch|delete|all)\(\s*(['\"`])([^'\"`\n]+)\3([^\n]*)")
JS_USE = re.compile(rf"\b({_JS_NAME})\.use\(\s*(['\"`])([^'\"`\n]+)\2\s*,([^\n]*)")
JS_REQUIRE = re.compile(rf"(?:const|let|var)[ \t]+({_JS_NAME})[ \t]*=[ \t]*require\(\s*['\"](\.{{1,2}}/[^'\"]+)['\"]\s*\)")
JS_IMPORT = re.compile(rf"import[ \t]+({_JS_NAME})[ \t]+from[ \t]+['\"](\.{{1,2}}/[^'\"]+)['\"]")
JS_INLINE_REQUIRE = re.compile(r"require\(\s*['\"](\.{1,2}/[^'\"]+)['\"]\s*\)")
JS_ENV = re.compile(r"process\.env(?:\.([A-Za-z_][A-Za-z0-9_]*)|\[\s*['\"]([^'\"]+)['\"]\s*\])"
                    r"(?:\s*(?:\|\||\?\?)\s*(['\"]?)([^'\"\s,;)]+)\3)?")
JS_EXTENSIONS = ("", ".js", ".ts", ".mjs", ".cjs", ".jsx", ".tsx", "/index.js", "/index.ts")


def _is_js_router(name: str) -> bool:
    return name in ("app", "router", "server", "api", "routes") or name.endswith(("Router", "router", "App"))


def _jsdoc_before(text: str, offset: int) -> str:
    """The /** ... */ block (or // lines) right above a declaration: first paragraph, tags dropped."""
    before = text[:offset].rstrip()
    if before.endswith("*/"):
        start = before.rfind("/**")
        if start == -1:
            return ""
        body = before[start + 3 : -2]
        lines = [re.sub(r"^\s*\*?\s?", "", line) for line in body.split("\n")]
        kept: list[str] = []
        for line in lines:
            if line.strip().startswith("@"):
                break
            kept.append(line)
        return first_paragraph("\n".join(kept))
    comments: list[str] = []
    for line in reversed(before.split("\n")):
        stripped = line.strip()
        if not stripped.startswith("//"):
            break
        comments.insert(0, stripped[2:].strip())
    return first_paragraph(" ".join(comments))


def _parse_js(text: str) -> dict[str, Any]:
    exported: set[str] = set()
    for match in JS_CJS_OBJECT.finditer(text):
        for part in match.group(1).split(","):
            name = part.split(":")[-1].strip()
            if re.fullmatch(_JS_NAME, name):
                exported.add(name)
    exported.update(JS_CJS_SINGLE.findall(text))

    symbols: list[tuple[str, str, str, int, str]] = []
    for m in JS_FUNCTION.finditer(text):
        if m.group(1) or m.group(3) in exported:
            prefix = "async " if m.group(2) else ""
            params = " ".join(m.group(4).split())
            symbols.append((m.group(3), "function", f"{prefix}{m.group(3)}({params})", _line_of(text, m.start(3)),
                            _jsdoc_before(text, m.start())))
    for m in JS_ARROW.finditer(text):
        if m.group(1) or m.group(2) in exported:
            params = m.group(4) if m.group(4) is not None else (m.group(5) if m.group(5) is not None else m.group(6))
            prefix = "async " if m.group(3) else ""
            symbols.append((m.group(2), "function", f"{prefix}{m.group(2)}({' '.join((params or '').split())})",
                            _line_of(text, m.start(2)), _jsdoc_before(text, m.start())))
    for m in JS_CLASS.finditer(text):
        if m.group(1) or m.group(2) in exported:
            symbols.append((m.group(2), "class", f"class {m.group(2)}", _line_of(text, m.start(2)),
                            _jsdoc_before(text, m.start())))

    routes = []
    for m in JS_ROUTE.finditer(text):
        # Only Express-style servers: `axios.get("/x")` in front-end code or `map.get("key")` are not routes.
        if not _is_js_router(m.group(1)) or not m.group(4).startswith(("/", "*")):
            continue
        rest = m.group(5)
        names = re.findall(rf"(?:,\s*)({_JS_NAME}(?:\.{_JS_NAME})*)\s*(?=[,)])", rest)
        inline = "=>" in rest or "function" in rest
        handler = "" if inline or not names else names[-1]
        method = "ALL" if m.group(2) == "all" else m.group(2).upper()
        routes.append({"router": m.group(1), "method": method, "path": m.group(4), "handler": handler,
                       "line": _line_of(text, m.start()), "doc": _jsdoc_before(text, m.start())})

    imports = {name: spec for name, spec in JS_REQUIRE.findall(text)}
    imports.update({name: spec for name, spec in JS_IMPORT.findall(text)})
    mounts = []
    for m in JS_USE.finditer(text):
        rest = m.group(4)
        inline = JS_INLINE_REQUIRE.search(rest)
        spec = inline.group(1) if inline else None
        if spec is None:
            names = re.findall(_JS_NAME, rest)
            spec = next((imports[n] for n in reversed(names) if n in imports), None)
        if spec:
            mounts.append((m.group(3), spec))

    env = []
    for m in JS_ENV.finditer(text):
        name = m.group(1) or m.group(2)
        default = m.group(4)
        if default is not None and not m.group(3) and not re.fullmatch(r"-?\d+(\.\d+)?|true|false", default):
            default = "(computed)"  # `|| config.key`: a value from somewhere else, not a literal
        env.append((name, default, _line_of(text, m.start())))
    return {"symbols": symbols, "routes": routes, "mounts": mounts, "env": env}


def _resolve_js(from_path: str, spec: str, paths: set[str]) -> str | None:
    base = PurePosixPath(from_path).parent
    parts: list[str] = [p for p in base.parts if p not in ("", ".")]
    for piece in spec.split("/"):
        if piece == "..":
            if not parts:
                return None
            parts.pop()
        elif piece not in ("", "."):
            parts.append(piece)
    joined = "/".join(parts)
    for ext in JS_EXTENSIONS:
        if joined + ext in paths:
            return joined + ext
    return None


# ---------- manifests ----------


def _toml_tables(text: str) -> dict[str, dict[str, str]]:
    """Just enough TOML for pyproject.toml: string values in [tables]. (tomllib needs Python 3.11.)"""
    tables: dict[str, dict[str, str]] = {"": {}}
    current = ""
    for raw in text.split("\n"):
        line = raw.strip()
        header = re.match(r"^\[([^\[\]]+)\]$", line)
        if header:
            current = header.group(1).strip()
            tables.setdefault(current, {})
            continue
        pair = re.match(r"""^("[^"]+"|[A-Za-z0-9_.-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""", line)
        if pair:
            value = pair.group(2) if pair.group(2) is not None else pair.group(3)
            tables.setdefault(current, {})[pair.group(1).strip('"')] = value
    return tables


def normalize_package(name: str) -> str:
    """PEP 503 style: 'Flask_Login' and 'flask.login' -> 'flask-login'."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_name(spec: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
    return normalize_package(match.group(1)) if match else ""


def _requirements_deps(text: str) -> set[str]:
    names = set()
    for line in text.split("\n"):
        line = line.split(" #", 1)[0].strip()
        if line and not line.startswith(("#", "-")):
            names.add(_requirement_name(line))
    return names - {""}


def _pyproject_deps(text: str) -> set[str]:
    """[project] dependencies, optional dependencies, dependency groups and Poetry's tables."""
    names: set[str] = set()
    current, in_array = "", False
    for raw in text.split("\n"):
        line = raw.split(" #", 1)[0].strip()
        header = re.match(r"^\[([^\[\]]+)\]$", line)
        if header:
            current, in_array = header.group(1).strip(), False
            continue
        if in_array:
            names.update(_requirement_name(s) for s in re.findall(r"""["']([^"']+)["']""", line))
            in_array = "]" not in line
            continue
        pair = re.match(r"^([A-Za-z0-9_.\"-]+)\s*=\s*(.*)$", line)
        if not pair:
            continue
        key, value = pair.group(1).strip('"'), pair.group(2)
        array_table = (current == "project" and key == "dependencies") or current in (
            "project.optional-dependencies", "dependency-groups"
        )
        if array_table and value.startswith("["):
            names.update(_requirement_name(s) for s in re.findall(r"""["']([^"']+)["']""", value))
            in_array = "]" not in value
        elif current.startswith("tool.poetry") and current.endswith("dependencies") and key != "python":
            names.add(normalize_package(key))
    return names - {""}


def _license_name(text: str) -> str:
    head = " ".join(text[:1500].split()).lower()
    checks = [
        ("gnu affero general public license", "AGPL-3.0"),
        ("gnu lesser general public license", "LGPL"),
        ("gnu general public license", "GPL-3.0" if "version 3" in head else "GPL-2.0"),
        ("apache license", "Apache-2.0"),
        ("mozilla public license", "MPL-2.0"),
        ("mit license", "MIT"),
        ("permission is hereby granted, free of charge", "MIT"),
        ("the unlicense", "Unlicense"),
        ("this is free and unencumbered software", "Unlicense"),
        ("redistribution and use in source and binary forms", "BSD"),
    ]
    return next((name for needle, name in checks if needle in head), "Custom (see the license file)")


def _manifests(facts: RepoFacts, files: dict[str, str], skipped: set[str]) -> None:
    deps: set[str] = set()
    for path, text in files.items():
        name = PurePosixPath(path).name.lower()
        if name.startswith("requirements") and name.endswith(".txt"):
            deps |= _requirements_deps(text)

    pkg_text = files.get("package.json")
    if pkg_text:
        try:
            pkg = json.loads(pkg_text)
        except json.JSONDecodeError:
            pkg = {}
            facts.notes.append("package.json: not valid JSON")
        if isinstance(pkg, dict):
            facts.name = str(pkg.get("name") or "")
            scripts = pkg.get("scripts")
            if isinstance(scripts, dict):
                facts.npm_scripts = {str(k): str(v) for k, v in scripts.items()}
            engines = pkg.get("engines")
            if isinstance(engines, dict) and engines.get("node"):
                facts.node_engine = str(engines["node"])
            bins = pkg.get("bin")
            if isinstance(bins, dict):
                facts.bins = sorted(str(k) for k in bins)
            elif isinstance(bins, str) and facts.name:
                facts.bins = [facts.name.split("/")[-1]]
            for key in ("dependencies", "devDependencies"):
                if isinstance(pkg.get(key), dict):
                    deps.update(normalize_package(str(k)) for k in pkg[key])
        facts.package_manager = "yarn" if "yarn.lock" in skipped else "pnpm" if "pnpm-lock.yaml" in skipped else "npm"

    pyproject = files.get("pyproject.toml")
    if pyproject:
        tables = _toml_tables(pyproject)
        project = tables.get("project", {})
        facts.name = facts.name or project.get("name", "") or tables.get("tool.poetry", {}).get("name", "")
        facts.python_requires = project.get("requires-python", "")
        facts.py_scripts = dict(tables.get("project.scripts", {})) or dict(tables.get("tool.poetry.scripts", {}))
        deps |= _pyproject_deps(pyproject)
    facts.dependencies = sorted(deps)
    setup_py = files.get("setup.py")
    if setup_py and not facts.name:
        match = re.search(r"""\bname\s*=\s*['"]([^'"]+)['"]""", setup_py)
        facts.name = match.group(1) if match else ""
    if not facts.python_requires and files.get(".python-version"):
        facts.python_requires = files[".python-version"].strip().split("\n")[0]
    if not facts.node_engine and files.get(".nvmrc"):
        facts.node_engine = files[".nvmrc"].strip().split("\n")[0]

    makefile = files.get("Makefile")
    if makefile:
        targets = re.findall(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*:(?!=)", makefile, re.M)
        facts.make_targets = sorted(set(targets))

    if "Dockerfile" in files:
        facts.dockerfile = "Dockerfile"
        facts.ports = re.findall(r"^\s*EXPOSE\s+(\d+)", files["Dockerfile"], re.M | re.I)
    facts.compose_file = next((c for c in COMPOSE_FILES if c in files), "")

    for path, text in files.items():
        if "/" not in path and role_of(path, "") == "license":
            facts.license_file = path
            facts.license_name = _license_name(text)
            break


# ---------- putting it together ----------


def extract(snapshot: Snapshot) -> RepoFacts:
    files = snapshot.files
    paths = set(files)
    skipped = {PurePosixPath(s["path"]).name for s in snapshot.skipped}
    facts = RepoFacts()

    # Files and folders, in sorted order (the snapshot is sorted).
    py: dict[str, _PyFile] = {}
    js: dict[str, dict[str, Any]] = {}
    for number, (path, text) in enumerate(files.items(), start=1):
        language = language_of(path)
        role = role_of(path, language)
        fact = FileFact(id=f"F{number}", path=path, language=language, role=role, lines=text.count("\n") + 1)
        facts.files.append(fact)
        if language == "python":
            try:
                py[path] = _parse_python(path, text)
                fact.doc = py[path].doc
            except (SyntaxError, ValueError, RecursionError):
                facts.notes.append(f"{path}: could not parse as Python 3, read as text only")
        elif language in ("javascript", "typescript"):
            js[path] = _parse_js(text)
    dirs = sorted({d for d in facts.dir_paths() if d.count("/") < 2})
    facts.dirs = [DirFact(id=f"D{i}", path=d) for i, d in enumerate(dirs, start=1)]

    # Symbols, in file order then line order. Test files have no public API to document.
    raw_symbols: list[tuple[str, str, str, str, int, str]] = []
    for fact in facts.files:
        path = fact.path
        if fact.role == "test":
            continue
        source = py[path].symbols if path in py else js.get(path, {}).get("symbols", [])
        raw_symbols.extend((path, *s) for s in sorted(source, key=lambda s: s[3]))
    facts.symbols = [
        Symbol(id=f"S{i}", file=path, name=name, kind=kind, signature=sig, line=line, doc=doc)
        for i, (path, name, kind, sig, line, doc) in enumerate(raw_symbols, start=1)
    ]

    # Routes, with router prefixes applied.
    raw_routes: list[tuple[str, int, str, str, str, str]] = []  # file, line, method, path, handler, doc
    include_prefix: dict[tuple[str, str], str] = {}
    for path, parsed in py.items():
        for module, var, prefix in parsed.includes:
            target = path if module is None else _resolve_module(module, paths)
            if target:
                include_prefix[(target, var)] = prefix
    for path, parsed in py.items():
        for r in parsed.routes:
            full = join_route(include_prefix.get((path, r.router), ""), parsed.prefixes.get(r.router, ""), r.path)
            raw_routes.append((path, r.line, r.method, full, r.handler, r.doc))
    js_prefix: dict[str, str] = {}
    for path, parsed in js.items():
        for prefix, spec in parsed["mounts"]:
            target = _resolve_js(path, spec, paths)
            if target:
                js_prefix[target] = prefix
    for path, parsed in js.items():
        for r in parsed["routes"]:
            prefix = js_prefix.get(path, "") if r["router"] != "app" else ""
            raw_routes.append((path, r["line"], r["method"], join_route(prefix, r["path"]), r["handler"], r["doc"]))
    raw_routes.sort(key=lambda r: (r[0], r[1], r[2]))
    facts.routes = [
        Route(id=f"R{i}", method=method, path=route_path, handler=handler, file=path, line=line, doc=doc)
        for i, (path, line, method, route_path, handler, doc) in enumerate(raw_routes, start=1)
    ]

    # Environment variables: read in code, or listed in .env.example.
    env: dict[str, dict[str, Any]] = {}
    for path in files:
        found = py[path].env if path in py else js.get(path, {}).get("env", [])
        for name, default, line in found:
            entry = env.setdefault(name, {"default": None, "uses": [], "in_example": False})
            if default is not None and entry["default"] is None:
                entry["default"] = default
            entry["uses"].append(f"{path}:{line}")
    for path, text in files.items():
        if PurePosixPath(path).name in ENV_EXAMPLES:
            for name in re.findall(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", text, re.M):
                env.setdefault(name, {"default": None, "uses": [], "in_example": False})["in_example"] = True
    facts.env = [
        EnvVar(id=f"E{i}", name=name, default=data["default"], uses=data["uses"], in_example=data["in_example"])
        for i, (name, data) in enumerate(sorted(env.items()), start=1)
    ]

    _manifests(facts, files, skipped)

    urls: set[str] = set()
    names: set[str] = set()
    for text in files.values():
        if len(urls) < MAX_URLS:
            urls.update(u.rstrip(".,;:!?") for u in URL_RE.findall(text))
        if len(names) < MAX_NAMES:
            names.update(NAME_RE.findall(text))
    facts.urls = sorted(urls)[:MAX_URLS]
    facts.names = sorted(names)[:MAX_NAMES]
    return facts
