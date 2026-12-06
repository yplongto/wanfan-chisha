#!/usr/bin/env python3
"""检查微信开发者工具导入产物、小程序源码、H5 脚本和本地 API。"""

import argparse
import json
from html.parser import HTMLParser
from pathlib import Path
import subprocess
from urllib.parse import urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "miniapp/dist/build/mp-weixin"
H5 = ROOT / "backend/app/static/index.html"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
CORE_FILES = (
    "app.json",
    "app.js",
    "project.config.json",
    "pages/index/index.js",
    "pages/index/index.wxml",
    "pages/grocery/index.js",
    "pages/grocery/index.wxml",
    "pages/cooking/index.js",
)


def check_build():
    if not BUILD.is_dir():
        raise ValueError(f"缺少构建目录 {BUILD}")
    invalid = [name for name in CORE_FILES if not (BUILD / name).is_file() or (BUILD / name).stat().st_size == 0]
    if invalid:
        raise ValueError("入口文件缺失或为空：" + "、".join(invalid))
    return f"构建目录及 {len(CORE_FILES)} 个核心入口完整"


def json_object(data):
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("预期为 JSON 对象")
    return result


def check_url_setting():
    setting = json_object((BUILD / "project.config.json").read_text(encoding="utf-8-sig")).get("setting")
    if not isinstance(setting, dict) or setting.get("urlCheck") is not False:
        raise ValueError("project.config.json 的 setting.urlCheck 必须为 false")
    return "setting.urlCheck = false"


def check_privacy():
    app = json_object((BUILD / "app.json").read_text(encoding="utf-8-sig"))
    private_infos = app.get("requiredPrivateInfos")
    if app.get("__usePrivacyCheck__") is not True:
        raise ValueError("app.json 的 __usePrivacyCheck__ 必须为 true")
    if not isinstance(private_infos, list) or not private_infos or not all(isinstance(info, str) and info.strip() for info in private_infos):
        raise ValueError("app.json 的 requiredPrivateInfos 必须声明至少一项接口")
    return "__usePrivacyCheck__ = true；requiredPrivateInfos = " + "、".join(private_infos)


def check_size():
    if not BUILD.is_dir():
        raise ValueError("缺少构建目录，无法计算主包大小")
    size = sum(path.stat().st_size for path in BUILD.rglob("*") if path.is_file())
    kb = f"{size / 1024:.10f}".rstrip("0").rstrip(".")
    detail = f"{kb} KB（{size:,} 字节），占微信 2 MB 主包上限的 {size / (2 * 1024**2):.2%}"
    if size >= 1800 * 1024:
        raise ValueError(f"{detail}；须严格小于 1800 KB")
    return detail


class InlineScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            attrs = dict(attrs)
            kind = (attrs.get("type") or "").strip().lower()
            if "src" not in attrs and kind in ("", "text/javascript", "application/javascript", "module"):
                self.current = (self.getpos()[0], kind == "module", [])

    def handle_data(self, data):
        if self.current is not None:
            self.current[2].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.current is not None:
            self.scripts.append(self.current)
            self.current = None


def check_h5():
    parser = InlineScripts()
    parser.feed(H5.read_text(encoding="utf-8-sig"))
    parser.close()
    if parser.current is not None:
        raise ValueError(f"index.html 第 {parser.current[0]} 行的内联 <script> 缺少结束标签")
    if not parser.scripts or not any("".join(parts).strip() for _, _, parts in parser.scripts):
        raise ValueError("index.html 没有内联 JavaScript")
    for line, module, parts in parser.scripts:
        # 与原 HTML 行号对齐，使 Node 的语法报错可以直接定位。
        script = "\n" * (line - 1) + "".join(parts)
        command = ["node", "--check", "--input-type=module"] if module else [
            "node", "-e", "new (require('node:vm').Script)(require('node:fs').readFileSync(0, 'utf8'), {filename: 'index.html'})"
        ]
        try:
            result = subprocess.run(command, input=script, capture_output=True, encoding="utf-8", timeout=10)
        except FileNotFoundError as exc:
            raise ValueError("找不到 node，请使用小程序构建环境中的 Node.js") from exc
        if result.returncode:
            lines = result.stderr.splitlines()
            location = next((message for message in lines if message.startswith(("index.html:", "[stdin]:"))), f"index.html:{line}")
            error = next((message for message in lines if message.startswith("SyntaxError:")), "Node 语法检查失败")
            raise ValueError(f"{location} {error}")
    return f"index.html 的 {len(parser.scripts)} 段内联 JavaScript 通过语法检查"


def check_backend(base_url):
    url = urlsplit(base_url)
    if url.scheme not in ("http", "https") or not url.hostname or url.query or url.fragment:
        raise ValueError("--base-url 必须为不含查询参数及片段的 HTTP(S) 地址")
    details = []
    passed = True
    for endpoint in ("/health", "/api/v1/metrics"):
        try:
            with urlopen(base_url.rstrip("/") + endpoint, timeout=5) as response:
                data = json_object(response.read())
            if endpoint == "/health":
                status = data.get("status")
                details.append(f"{endpoint} status={status!r}（要求 'ok'）")
                passed &= status == "ok"
            else:
                recipes, errors = data.get("recipe_count"), data.get("error_requests")
                details.append(f"{endpoint} recipe_count={recipes!r}（≥1300），error_requests={errors!r}（=0）")
                passed &= type(recipes) is int and recipes >= 1300 and type(errors) is int and errors == 0
        except (OSError, ValueError) as exc:
            details.append(f"{endpoint} 探测失败：{exc}")
            passed = False
    detail = "；".join(details)
    if not passed:
        raise ValueError(detail)
    return detail


def check_component_imports():
    miniapp = ROOT / "miniapp"
    files = sorted(path.relative_to(miniapp).as_posix() for path in (miniapp / "src").rglob("*")
                   if path.suffix in (".ts", ".vue") and path.is_file())
    if not files:
        raise ValueError("miniapp/src 下没有 .vue 或 .ts 源码")

    # 用 Vue 和 TypeScript 解析器识别真实导入，保留 SFC 脚本在原文件中的行号。
    script = r"""
const fs = require('node:fs')
const { parse } = require('vue/compiler-sfc')
const ts = require('typescript')
const violations = []

function checkScript(path, source, firstLine, kind) {
  const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, false, kind)
  for (const statement of file.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)) continue
    if (!/\.vue(?:[?#]|$)/i.test(statement.moduleSpecifier.text)) continue
    const clause = statement.importClause
    const bindings = clause?.namedBindings
    if (!bindings || clause.isTypeOnly || !ts.isNamedImports(bindings)) continue
    const names = bindings.elements.filter((element) => !element.isTypeOnly).map((element) => (element.propertyName ?? element.name).text)
    if (names.length === 0) continue
    const { line } = file.getLineAndCharacterOfPosition(statement.getStart(file))
    violations.push(`miniapp/${path}:${firstLine + line} 从 .vue 具名导入运行时符号：${names.join('、')}`)
  }
}

for (const path of JSON.parse(fs.readFileSync(0, 'utf8'))) {
  const source = fs.readFileSync(path, 'utf8')
  if (path.endsWith('.vue')) {
    const { descriptor } = parse(source, { filename: path })
    for (const block of [descriptor.script, descriptor.scriptSetup]) {
      if (!block) continue
      const kind = ['jsx', 'tsx'].includes(block.lang) ? ts.ScriptKind.TSX : ts.ScriptKind.TS
      checkScript(path, block.content, block.loc.start.line, kind)
    }
  } else {
    checkScript(path, source, 1, ts.ScriptKind.TS)
  }
}
process.stdout.write(JSON.stringify(violations))
"""
    try:
        result = subprocess.run(["node", "-e", script], input=json.dumps(files), cwd=miniapp, capture_output=True, encoding="utf-8", timeout=10)
    except FileNotFoundError as exc:
        raise ValueError("找不到 node，请使用小程序构建环境中的 Node.js") from exc
    if result.returncode:
        lines = result.stderr.splitlines()
        detail = next((line for line in lines if line.startswith(("Error:", "SyntaxError:", "TypeError:"))), "Node 执行失败")
        raise ValueError(f"组件导入扫描失败：{detail}")
    violations = json.loads(result.stdout)
    if violations:
        raise ValueError("；".join(violations))
    return f"{len(files)} 个 .vue/.ts 文件的组件导入合规"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"后端地址（默认：{DEFAULT_BASE_URL}）")
    parser.add_argument("--offline", action="store_true", help="检查构建产物、小程序源码和 H5 静态文件，跳过后端探测")
    args = parser.parse_args()

    checks = [
        ("构建入口", check_build),
        ("域名校验", check_url_setting),
        ("隐私声明", check_privacy),
        ("主包大小", check_size),
        ("H5 语法 ", check_h5),
        ("后端接口", None if args.offline else lambda: check_backend(args.base_url)),
        ("组件导入合规", check_component_imports),
    ]
    print("微信开发者工具就绪体检")
    print("| 检查项目 | 结果 | 详情")
    print("| -------- | ---- | ----")
    failures = 0
    for name, check in checks:
        if check is None:
            result, detail = "SKIP", "--offline 跳过网络探测"
        else:
            try:
                result, detail = "PASS", check()
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                result, detail = "FAIL", str(exc)
                failures += 1
        print(f"| {name} | {result} | {detail}")

    print(f"\n微信开发者工具一键导入路径：{BUILD}")
    print("1. 微信开发者工具 → 小程序 → 导入项目，粘贴上述路径，点击「编译」。")
    print("2. 启动后端，在「菜单」生成菜单并进入「买菜」。"
          f"在调试器 Network 核对请求是否发往 {args.base_url.rstrip('/')}。")
    print("3. 检查「买菜」待购清单和平台预估结算，再验证拒绝定位后仍可手选城市。")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
