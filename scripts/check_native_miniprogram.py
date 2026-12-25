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
MAX_PACKAGE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
JS_LITERAL = r"(?P<quote>['\"`])(?P<path>[^\n]*?)(?P=quote)"
REQUIRE = re.compile(
    r"(?<![\w$.])require\s*\(\s*(?P<quote>['\"`])(?P<path>\.{1,2}(?:/(?:(?!(?P=quote))[^\n])*)?)(?P=quote)\s*(?:,|\))"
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
    app_cfg = read_json(MINIPROGRAM / "app.json", errors)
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

    # Enforce WeChat Mini Program hard size limits: < 2 MiB per package, < 20 MiB total.
    subpkg_roots = {
        str(entry.get("root") or "").strip("/")
        for entry in (app_cfg.get("subPackages") or app_cfg.get("subpackages") or [])
        if isinstance(entry, dict) and str(entry.get("root") or "").strip("/")
    }
    pkg_bytes = {"main": 0, **{root: 0 for root in sorted(subpkg_roots)}}
    for path in native_files:
        rel = path.relative_to(MINIPROGRAM).parts
        bucket = rel[0] if rel and rel[0] in subpkg_roots else "main"
        pkg_bytes[bucket] += path.stat().st_size
    size = sum(pkg_bytes.values())
    if size >= MAX_TOTAL_BYTES:
        errors.append(f"Total Mini Program size {size:,} B exceeds 20 MiB hard limit ({MAX_TOTAL_BYTES:,} B)")
    for bucket, b_size in pkg_bytes.items():
        if b_size >= MAX_PACKAGE_BYTES:
            errors.append(f"Package '{bucket}' size {b_size:,} B exceeds 2 MiB hard limit ({MAX_PACKAGE_BYTES:,} B)")

    # Verify WASM static vocab buffer capacity against BOTH source and compiled vision-kernels.wasm.
    kernels_c = ROOT / "scripts/vision-kernels.c"
    kernels_wasm = MINIPROGRAM / "utils/vision-kernels.wasm"
    vocab_weights = MINIPROGRAM / "dishvocab/vocab-weights.js"
    vocab_info = ""
    if node:
        if not kernels_c.is_file() or not vocab_weights.is_file():
            errors.append("Missing scripts/vision-kernels.c or miniprogram/dishvocab/vocab-weights.js for WASM vocab check")
        elif not kernels_wasm.is_file():
            errors.append("Missing compiled miniprogram/utils/vision-kernels.wasm for WASM vocab check")
        else:
            m_cap = re.search(r"static\s+byte\s+vocab\[(\d+)\]", kernels_c.read_text(encoding="utf-8"))
            if not m_cap:
                errors.append("Could not find static byte vocab[...] declaration in scripts/vision-kernels.c")
            else:
                c_cap = int(m_cap.group(1))
                probe_js = (
                    "const fs = require('fs');"
                    "const w = require(process.argv[1]);"
                    "const wasmPath = process.argv[2];"
                    "let pos = 0;"
                    "const alloc = (bytes) => { pos += bytes; pos = (pos + 3) & ~3; };"
                    "const layer = (inDim, outDim, hasB) => { alloc(inDim*outDim); alloc(outDim*4); if (hasB) alloc(outDim*4); alloc(outDim*4); };"
                    "alloc(1024*4);"
                    "layer(1024, w.mlp1.outDim, !!w.mlp1.b);"
                    "layer(w.mlp1.outDim, 512, !!w.mlp2.b);"
                    "layer(512, w.vNames.length, false);"
                    "layer(512, w.names.length, false);"
                    "if (w.pNames && w.pNames.length) layer(512, w.pNames.length, false);"
                    "let wasmCap = 0;"
                    "if (wasmPath && fs.existsSync(wasmPath)) {"
                    "  const mod = new WebAssembly.Module(fs.readFileSync(wasmPath));"
                    "  const inst = new WebAssembly.Instance(mod);"
                    "  if (inst.exports.fn_vocab_end && inst.exports.fn_vocab_ptr) {"
                    "    wasmCap = (inst.exports.fn_vocab_end() >>> 0) - (inst.exports.fn_vocab_ptr() >>> 0);"
                    "  }"
                    "}"
                    "console.log(pos + ' ' + wasmCap);"
                )
                checked = subprocess.run([node, "-e", probe_js, str(vocab_weights), str(kernels_wasm)], capture_output=True, text=True)
                parts = checked.stdout.strip().split()
                if checked.returncode == 0 and len(parts) == 2 and all(p.isdigit() for p in parts):
                    used, wasm_cap = int(parts[0]), int(parts[1])
                    if wasm_cap <= 0:
                        errors.append("Compiled vision-kernels.wasm missing valid fn_vocab_ptr/fn_vocab_end exports")
                    else:
                        rem = wasm_cap - used
                        vocab_info = f"WASM vocab: {used:,} / {wasm_cap:,} B (rem {rem:,} B)"
                        if wasm_cap != c_cap:
                            errors.append(f"Compiled vision-kernels.wasm vocab capacity ({wasm_cap:,} B) differs from vision-kernels.c ({c_cap:,} B) — rebuild WASM")
                        if used > wasm_cap:
                            errors.append(f"dishvocab/vocab-weights.js requires {used:,} B, exceeding WASM vocab[{wasm_cap:,}]")
                else:
                    errors.append(f"WASM vocab capacity probe failed: {checked.stderr.strip()}")

    pkg_summary = ", ".join(f"{k}={v:,}B(rem {MAX_PACKAGE_BYTES - v:,}B)" for k, v in pkg_bytes.items())
    print(f"Native Mini Program: {len(native_files)} files, {size / 1024:,.2f} KB ({size / 1024**2:,.2f} MiB)")
    print(f"Packages: {pkg_summary}")
    if vocab_info:
        print(vocab_info)
    print(f"Scope: {len(native_js)} native JS, {len(cloud_js)} cloud JS, {require_count} require paths, {wxml_count} WXML references, {len(routes)} API routes")
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print("PASS: native Mini Program integrity checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
