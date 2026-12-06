import importlib.util
import json
import shutil
import subprocess
import sys
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/check_wechat_devtools_ready.py"
BUILD_ENTRIES = (
    "app.json",
    "app.js",
    "project.config.json",
    "pages/index/index.js",
    "pages/index/index.wxml",
    "pages/grocery/index.js",
    "pages/grocery/index.wxml",
    "pages/cooking/index.js",
)


@pytest.fixture
def checks(tmp_path):
    script = tmp_path / "scripts" / SCRIPT.name
    script.parent.mkdir()
    shutil.copyfile(SCRIPT, script)
    spec = importlib.util.spec_from_file_location("check_wechat_devtools_ready", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.BUILD.mkdir(parents=True)
    return module


@pytest.fixture
def complete_build(checks):
    for name in BUILD_ENTRIES:
        entry = checks.BUILD / name
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text("{}", encoding="utf-8")


def test_build_accepts_eight_nonempty_entries(checks, complete_build):
    assert "8 个核心入口完整" in checks.check_build()


@pytest.mark.parametrize("missing_entry", ["app.json", "pages/grocery/index.wxml"])
def test_build_reports_missing_entry(checks, complete_build, missing_entry):
    (checks.BUILD / missing_entry).unlink()
    with pytest.raises(ValueError, match="入口文件缺失或为空") as error:
        checks.check_build()
    assert missing_entry in str(error.value)


@pytest.mark.parametrize("missing_script", ["pages/index/index.js", "pages/grocery/index.js", "pages/cooking/index.js"])
def test_build_rejects_missing_page_script(checks, complete_build, missing_script):
    (checks.BUILD / missing_script).unlink()
    with pytest.raises(ValueError, match="入口文件缺失或为空") as error:
        checks.check_build()
    assert missing_script in str(error.value)


def test_url_setting_accepts_disabled_validation(checks):
    (checks.BUILD / "project.config.json").write_text('{"setting": {"urlCheck": false}}', encoding="utf-8-sig")
    assert checks.check_url_setting() == "setting.urlCheck = false"


@pytest.mark.parametrize(
    ("contents", "error_type", "message"),
    [
        ('{"setting": {"urlCheck": true}}', ValueError, r"setting\.urlCheck"),
        ('{"setting":', json.JSONDecodeError, "Expecting value"),
    ],
    ids=["validation-enabled", "invalid-json"],
)
def test_url_setting_rejects_invalid_config(checks, contents, error_type, message):
    (checks.BUILD / "project.config.json").write_text(contents, encoding="utf-8")
    with pytest.raises(error_type, match=message):
        checks.check_url_setting()


def test_privacy_accepts_declared_location_apis(checks):
    config = {"__usePrivacyCheck__": True, "requiredPrivateInfos": ["getLocation", "chooseLocation"]}
    (checks.BUILD / "app.json").write_text(json.dumps(config), encoding="utf-8")
    assert checks.check_privacy() == "__usePrivacyCheck__ = true；requiredPrivateInfos = getLocation、chooseLocation"


@pytest.mark.parametrize(
    ("config", "missing_setting"),
    [
        ({"requiredPrivateInfos": ["getLocation", "chooseLocation"]}, "__usePrivacyCheck__"),
        ({"__usePrivacyCheck__": True}, "requiredPrivateInfos"),
        ({"__usePrivacyCheck__": True, "requiredPrivateInfos": []}, "requiredPrivateInfos"),
    ],
    ids=["missing-flag", "missing-api-list", "empty-api-list"],
)
def test_privacy_rejects_missing_declarations(checks, config, missing_setting):
    (checks.BUILD / "app.json").write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match=missing_setting):
        checks.check_privacy()


@pytest.mark.parametrize(
    ("size", "expectation"),
    [
        (1024**2, nullcontext()),
        (1800 * 1024 - 1, nullcontext()),
        (1800 * 1024, pytest.raises(ValueError, match="须严格小于 1800 KB")),
        (2 * 1024**2 + 1, pytest.raises(ValueError, match="须严格小于 1800 KB")),
    ],
    ids=["one-mib", "just-below-limit", "at-limit", "above-two-mib"],
)
def test_size_counts_nested_files_and_enforces_limit(checks, size, expectation):
    (checks.BUILD / "app.js").write_bytes(b";")
    entry = checks.BUILD / "pages/grocery/index.js"
    entry.parent.mkdir(parents=True)
    with entry.open("wb") as artifact:
        artifact.truncate(size - 1)

    with expectation:
        assert f"{size:,} 字节" in checks.check_size()


def test_h5_accepts_classic_and_module_scripts_without_running_them(checks):
    checks.H5.parent.mkdir(parents=True)
    checks.H5.write_text(
        '<script src="/external.js"></script>\n'
        '<script type="application/json">{"value": true}</script>\n'
        '<script>throw new Error("syntax check only");</script>\n'
        '<script type="module">import "./unavailable.js"; export const value = 1;</script>\n',
        encoding="utf-8",
    )
    assert "2 段内联 JavaScript 通过语法检查" in checks.check_h5()


@pytest.mark.parametrize("script_tag", ["<script>", '<script type="module">'], ids=["classic", "module"])
def test_h5_reports_syntax_error_with_html_line(checks, script_tag):
    checks.H5.parent.mkdir(parents=True)
    checks.H5.write_text(f"<!doctype html>\n<p>Test</p>\n{script_tag}\nconst broken = ;\n</script>\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"(?:index\.html|\[stdin\]):4 SyntaxError:"):
        checks.check_h5()


@pytest.fixture(params=["ts", "vue"])
def component_source(checks, request):
    miniapp = checks.ROOT / "miniapp"
    source = miniapp / "src/pages/grocery" / f"index.{request.param}"
    source.parent.mkdir(parents=True)
    (miniapp / "node_modules").symlink_to(ROOT / "miniapp/node_modules", target_is_directory=True)

    def write_import(statement):
        script = f"// Test import\n{statement}\n"
        if source.suffix == ".vue":
            script = f'<template><view /></template>\n<script setup lang="ts">\n{script}</script>\n'
        source.write_text(script, encoding="utf-8")
        return source.relative_to(checks.ROOT).as_posix()

    return write_import


@pytest.mark.parametrize("import_clause", ["Foo", "type { Bar }", "{ type Bar }"], ids=["default", "import-type", "inline-type"])
def test_component_imports_accept_default_and_type_imports(checks, component_source, import_clause):
    component_source(f"import {import_clause} from '@/components/Foo.vue'")
    assert "1 个 .vue/.ts 文件的组件导入合规" in checks.check_component_imports()


@pytest.mark.parametrize("import_clause", ["Foo, { helper }", "{ helper }"], ids=["default-and-named", "named"])
def test_component_imports_report_runtime_name_file_and_line(checks, component_source, import_clause):
    source_path = component_source(f"import {import_clause} from '@/components/Foo.vue'")
    expected_line = 4 if source_path.endswith(".vue") else 2
    with pytest.raises(ValueError, match="从 .vue 具名导入运行时符号") as error:
        checks.check_component_imports()
    assert f"{source_path}:{expected_line} 从 .vue 具名导入运行时符号：helper" in str(error.value)


@pytest.mark.parametrize(
    ("health_status", "recipe_count", "error_requests", "expectation"),
    [
        ("ok", 1300, 0, nullcontext()),
        ("down", 1300, 0, pytest.raises(ValueError, match="/health status='down'")),
        ("ok", 1299, 0, pytest.raises(ValueError, match="recipe_count=1299")),
        ("ok", 1300, 1, pytest.raises(ValueError, match="error_requests=1")),
    ],
    ids=["healthy", "unhealthy", "too-few-recipes", "error-requests"],
)
def test_backend_validates_health_and_metrics_offline(checks, monkeypatch, health_status, recipe_count, error_requests, expectation):
    base_url = "http://127.0.0.1:8000"
    responses = {
        f"{base_url}/health": {"status": health_status},
        f"{base_url}/api/v1/metrics": {"recipe_count": recipe_count, "error_requests": error_requests},
    }

    def open_response(url, *, timeout):
        return BytesIO(json.dumps(responses[url]).encode("utf-8"))

    monkeypatch.setattr(checks, "urlopen", open_response)
    with expectation:
        detail = checks.check_backend(f"{base_url}/")
        assert "/health status='ok'" in detail
        assert "/api/v1/metrics recipe_count=1300" in detail
        assert "error_requests=0" in detail


def test_real_repository_offline_smoke(tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--offline"],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output

    rows = [line.split("|", maxsplit=3)[1:3] for line in result.stdout.splitlines() if line.startswith("|")]
    statuses = [(name.strip(), status.strip()) for name, status in rows[2:]]
    assert statuses == [
        ("构建入口", "PASS"),
        ("域名校验", "PASS"),
        ("隐私声明", "PASS"),
        ("主包大小", "PASS"),
        ("H5 语法", "PASS"),
        ("后端接口", "SKIP"),
        ("组件导入合规", "PASS"),
    ], output
