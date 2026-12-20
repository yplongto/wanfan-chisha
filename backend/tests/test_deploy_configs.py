import ast
import json
import re
from pathlib import Path, PurePosixPath

import yaml


ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"
HEALTH_URL = "http://127.0.0.1:8000/health"


def test_cloudrun_health_and_environment_template():
    config = json.loads((DEPLOY / "cloudrun.json").read_text(encoding="utf-8"))
    assert config["containerPort"] == config["healthCheck"]["port"] == 8000
    assert config["healthCheck"]["path"] == "/health"
    assert config["healthCheck"]["timeoutSeconds"] < config["healthCheck"]["periodSeconds"]
    assert config["minNum"] == config["maxNum"] == 1  # Keep one replica with its local SQLite database.
    assert config["requestTimeoutSeconds"] == 60
    assert (ROOT / config["buildDir"] / config["dockerfilePath"]).is_file()
    env = config["envParams"]
    assert env["LLM_API_KEY"] == env["AMAP_WEB_SERVICE_KEY"] == ""
    assert all(value == "" for name, value in env.items() if name.endswith("_KEY"))


def test_dockerfile_runs_as_non_root_with_healthcheck_and_one_worker():
    dockerfile = (DEPLOY / "Dockerfile").read_text(encoding="utf-8").replace("\\\n", "")
    assert re.search(r"^FROM python:3\.12-slim\s*$", dockerfile, re.MULTILINE)
    healthcheck = re.search(r"^HEALTHCHECK\b.*$", dockerfile, re.MULTILINE)
    assert healthcheck and HEALTH_URL in healthcheck[0]
    users = re.findall(r"^USER\s+(\S+)", dockerfile, re.MULTILINE)
    assert users and users[-1].split(":", 1)[0] not in {"0", "root"}
    command = re.search(r"^CMD\s+(\[.*\])$", dockerfile, re.MULTILINE)
    assert command
    args = json.loads(command[1])
    assert args[args.index("--workers") + 1] == "1"
    assert args[args.index("--port") + 1] == "8000"
    assert "OMP_NUM_THREADS=1" in dockerfile
    assert "OPENBLAS_NUM_THREADS=1" in dockerfile
    assert "MALLOC_ARENA_MAX=2" in dockerfile
    assert "COPY backend/app/ ./app/" in dockerfile
    assert "find /app/app -type f ! -perm -0004 -exec chmod 0644 {} +" in dockerfile
    assert "find /app/models -type f ! -perm -0004 -exec chmod 0644 {} +" in dockerfile
    data_dir = ROOT / "backend" / "app" / "data"
    for asset in ("dish_fast.onnx", "dish_fast_meta.npz", "dish_unified_clip.npz", "recipe_subjects.npz"):
        assert (data_dir / asset).is_file(), asset


def test_compose_preserves_sqlite_volume_and_waits_for_permissions():
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text(encoding="utf-8"))
    api = compose["services"]["wanfan-chisha-api"]
    assert api["restart"] == "unless-stopped"
    assert any(HEALTH_URL in arg for arg in api["healthcheck"]["test"])
    for service in (api, compose["services"]["nginx"]):
        assert service["ports"] and all(port.startswith("127.0.0.1:") for port in service["ports"])
    db_dir = PurePosixPath(api["environment"]["DB_PATH"]).parent
    assert db_dir == PurePosixPath("/app/data")
    assert f"app_data:{db_dir}" in api["volumes"]
    assert compose["volumes"]["app_data"]["name"] == "wanfan_chisha_data"
    assert api["depends_on"]["sqlite-volume-init"]["condition"] == "service_completed_successfully"
    assert f"app_data:{db_dir}" in compose["services"]["sqlite-volume-init"]["volumes"]


def test_compose_exposes_only_app_settings_with_empty_secret_defaults():
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text(encoding="utf-8"))
    api = compose["services"]["wanfan-chisha-api"]
    assert "env_file" not in api  # Interpolate the allowlisted names on the host.
    env = api["environment"]
    app_env_names = set()
    for path in (ROOT / "backend" / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "getenv":
                if node.args and isinstance(node.args[0], ast.Constant):
                    app_env_names.add(node.args[0].value)
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_PROVIDER_KEY_ENV":
                for names in ast.literal_eval(node.value).values():
                    app_env_names.update(names)

    assert set(env) <= app_env_names
    assert {"LLM_API_KEY", "AMAP_WEB_SERVICE_KEY"} <= set(env)
    for name, value in env.items():
        if name.endswith("_KEY"):
            assert value == "${" + name + ":-}", name


def test_nginx_routes_include_proxy_and_security_directives():
    config = (DEPLOY / "nginx.conf").read_text(encoding="utf-8")
    config = re.sub(r"(?m)^\s*#.*$", "", config)
    for path in ("= /health", "/api/v1/", "/api/v1/ai/"):
        assert re.search(rf"location\s+{re.escape(path)}\s*\{{[^}}]*\bproxy_pass\s+http://wanfan_chisha_upstream;", config), path

    for name, value in {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "strict-origin-when-cross-origin"}.items():
        assert re.search(rf"\badd_header\s+{name}\s+{value}\s+always;", config), name
    for name in ("X-Real-IP", "X-Forwarded-For", "X-Forwarded-Proto"):
        assert re.search(rf"\bproxy_set_header\s+{name}\s+\S+;", config), name
    assert re.search(r"\bproxy_read_timeout\s+60s;", config)
    assert re.search(r"\bclient_max_body_size\s+[1-9]\d*m;", config)
    gzip_types = re.search(r"\bgzip_types\s+([^;]+);", config)
    assert gzip_types and {"application/json", "text/css", "application/javascript"} <= set(gzip_types[1].split())


def test_nginx_ai_routes_share_the_dedicated_rate_limit():
    config = (DEPLOY / "nginx.conf").read_text(encoding="utf-8")
    config = re.sub(r"(?m)^\s*#.*$", "", config)
    assert re.search(r"(?m)^\s*limit_req_zone\s+\$binary_remote_addr\s+zone=ai_gateway_limit:\S+\s+rate=15r/m;", config)
    assert re.search(r"(?m)^\s*limit_req_status\s+429;", config)

    routes = {
        "/api/v1/ai/": None,
        "~ ^/api/v1/recipes/import-note/?$": None,
        "~ ^/api/v1/(menus/[^/]+/)?fridge/scan-image/?$": "8m",
    }
    for selector, body_limit in routes.items():
        block = re.search(rf"(?m)^\s*location\s+{re.escape(selector)}\s*\{{([^}}]*)\}}", config)
        assert block, selector
        assert re.search(r"\blimit_req\s+zone=ai_gateway_limit\s+burst=6\s+nodelay;", block[1]), selector
        assert re.search(r"\bproxy_pass\s+http://wanfan_chisha_upstream;", block[1]), selector
        limits = re.findall(r"\bclient_max_body_size\s+([^;]+);", block[1])
        assert limits == ([body_limit] if body_limit else []), selector


def test_nginx_strips_untrusted_openid_before_proxying():
    config = (DEPLOY / "nginx.conf").read_text(encoding="utf-8")
    config = re.sub(r"(?m)^\s*#.*$", "", config)
    server = re.search(r"(?m)^\s*server\s*\{([^{}]*)", config)
    assert server
    assert re.findall(r"(?im)^\s*proxy_set_header\s+x-wx-openid\s+([^;]+);", server[1]) == ['""']

    # A location-level proxy_set_header list replaces the inherited server-level list.
    locations = re.findall(r"(?m)^\s*location\s+[^{}]+\{([^{}]*)\}", config)
    assert locations and all(not re.search(r"\bproxy_set_header\b", block) for block in locations)
