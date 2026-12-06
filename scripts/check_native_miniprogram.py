#!/usr/bin/env python3
"""Check the native WeChat Mini Program, cloud functions, and API routes."""

import ast
import json
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MINIPROGRAM = ROOT / "miniprogram"
BACKEND_CLIENT = MINIPROGRAM / "utils/backend-client.js"
BACKEND_MAIN = ROOT / "backend/app/main.py"
CSS_TOKENS = ("--tray-bg", "--espresso", "--tangerine", "--green")
JS_LITERAL = r"(?P<quote>['\"`])(?P<path>[^\n]*?)(?P=quote)"
REQUIRE = re.compile(
    r"(?<![\w$.])require\s*\(\s*(?P<quote>['\"`])(?P<path>\.{1,2}(?:/(?:(?!(?P=quote))[^\n])*)?)(?P=quote)\s*\)"
    r"|//[^\n]*|/\*[\s\S]*?\*/|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`"
)
ROUTE_PARAM = re.compile(r"\$?\{[^{}]+\}")


class WxmlReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        if tag in {"import", "include"}:
            self.references.append((self.getpos()[0], tag, dict(attrs).get("src")))


def read_text(path, errors):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        errors.append(f"{path.relative_to(ROOT)}: {error}")
        return ""


def read_json(path, errors):
    try:
        data = json.loads(read_text(path, errors))
    except json.JSONDecodeError as error:
        errors.append(f"{path.relative_to(ROOT)}: invalid JSON ({error})")
        return {}
    if not isinstance(data, dict):
        errors.append(f"{path.relative_to(ROOT)}: expected a JSON object")
        return {}
    return data


def module_exists(path):
    return any(candidate.is_file() for candidate in (path, Path(f"{path}.js"), Path(f"{path}.json"), path / "index.js", path / "index.json"))


def client_routes(source):
    prefix = re.search(r"\bconst\s+API\s*=\s*(['\"])(/[^'\"\n]+)\1", source)
    if prefix is None:
        raise ValueError("could not find the API path prefix")
    api = prefix[2]
    routes = set()
    for match in re.finditer(rf"(?<![\w$.])(?P<method>get|post)\s*\(\s*{JS_LITERAL}", source):
        method, path = match["method"], match["path"]
        if path.startswith("/"):
            routes.add((method.upper(), api + path))
    for match in re.finditer(rf"\bpath\s*:\s*(?P<prefix>API\s*\+\s*)?{JS_LITERAL}(?:\s*,\s*method\s*:\s*['\"](?P<method>[A-Z]+)['\"])?", source):
        path, method = match["path"], match["method"]
        if match["prefix"]:
            path = api + path
        path = path.replace("${API}", api)
        if path.startswith("/"):
            routes.add((method or "GET", path))
    if ("GET", "/health") not in routes or not any(path.startswith(api + "/") for _, path in routes):
        raise ValueError("expected /health and versioned API paths")
    return routes


def backend_routes(source):
    routes = set()
    for node in ast.walk(ast.parse(source, filename=str(BACKEND_MAIN))):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call) or not decorator.args or not isinstance(decorator.func, ast.Attribute):
                continue
            target, method = decorator.func.value, decorator.func.attr.upper()
            path = decorator.args[0]
            if isinstance(target, ast.Name) and target.id == "app" and isinstance(path, ast.Constant) and isinstance(path.value, str):
                routes.add((method, ROUTE_PARAM.sub("{}", path.value)))
    return routes


def main():
    errors = []
    project = read_json(ROOT / "project.config.json", errors)
    for field, expected in {"miniprogramRoot": "miniprogram/", "cloudfunctionRoot": "cloudfunctions/"}.items():
        if project.get(field) != expected:
            errors.append(f"project.config.json: {field} must be {expected!r}, got {project.get(field)!r}")
    read_json(MINIPROGRAM / "app.json", errors)
    read_text(MINIPROGRAM / "config.js", errors)
    styles = re.sub(r"/\*[\s\S]*?\*/", "", read_text(MINIPROGRAM / "app.wxss", errors))
    for token in CSS_TOKENS:
        if not re.search(rf"(?<![\w-]){token}\s*:\s*[^;\s}}]", styles):
            errors.append(f"miniprogram/app.wxss: missing {token} definition")
    if not re.search(r"\bChillRoundM\b", styles):
        errors.append("miniprogram/app.wxss: missing ChillRoundM font")

    native_files = sorted(path for path in MINIPROGRAM.rglob("*") if path.is_file())
    native_js = [path for path in native_files if path.suffix == ".js"]
    cloud_js = sorted(path for path in (ROOT / "cloudfunctions").rglob("*.js") if path.is_file())
    node = shutil.which("node")
    if node is None:
        errors.append("node was not found on PATH; install Node.js to check JavaScript syntax")
    else:
        for path in native_js + cloud_js:
            checked = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
            if checked.returncode:
                errors.append(f"{path.relative_to(ROOT)}: node --check failed\n{checked.stderr.strip()}")

    require_count = 0
    for path in native_js:
        for match in REQUIRE.finditer(read_text(path, errors)):
            reference = match["path"]
            if reference is None or "${" in reference:
                continue
            require_count += 1
            if not module_exists(path.parent / reference):
                errors.append(f"{path.relative_to(ROOT)}: require({reference!r}) does not resolve")

    wxml_count = 0
    for path in (path for path in native_files if path.suffix == ".wxml"):
        parser = WxmlReferences()
        parser.feed(read_text(path, errors))
        parser.close()
        for line, tag, reference in parser.references:
            wxml_count += 1
            target = (MINIPROGRAM if reference and reference.startswith("/") else path.parent) / (reference or "").lstrip("/")
            if not target.is_file():
                errors.append(f"{path.relative_to(ROOT)}:{line}: <{tag}> src {reference!r} does not resolve")

    routes = set()
    try:
        routes = client_routes(read_text(BACKEND_CLIENT, errors))
        registered = backend_routes(read_text(BACKEND_MAIN, errors))
        for method, path in sorted(routes):
            if (method, ROUTE_PARAM.sub("{}", path)) not in registered:
                errors.append(f"{BACKEND_CLIENT.relative_to(ROOT)}: {method} {path} has no matching route in {BACKEND_MAIN.relative_to(ROOT)}")
    except (SyntaxError, ValueError) as error:
        errors.append(f"API route check: {error}")

    size = sum(path.stat().st_size for path in native_files)
    print(f"Native Mini Program: {len(native_files)} files, {size / 1024:,.2f} KB ({size / 1024**2:,.2f} MiB)")
    print(f"Scope: {len(native_js)} native JS, {len(cloud_js)} cloud JS, {require_count} require paths, {wxml_count} WXML references, {len(routes)} API routes")
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print("PASS: native Mini Program integrity checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
