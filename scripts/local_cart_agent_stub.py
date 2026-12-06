#!/usr/bin/env python3
"""Export and preview a personal grocery task. This CLI only calls the Wanfan API."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import httpx


EXPORT_PATH = "/api/v1/grocery/export-agent-task"
GROCERY_LIST_PATH = "/api/v1/grocery/list"
PLATFORMS = ("xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo")
TASK_RULES = {
    "schema_version": "wanfan-local-cart-agent/v1",
    "usage_scope": "personal_self_use_only",
    "stop_before_payment": True,
}


def recipe_ids(values: list[str]) -> list[str]:
    if not values or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("需要至少一个非空 recipe_id，逗号之间不能留空。")
    return list(dict.fromkeys(value.strip() for value in values))


def recommended_recipes(client: httpx.Client, servings: int) -> list[str]:
    response = client.post("/api/v1/plans/generate", json={"mode": "daily", "days": 1, "servings": servings})
    response.raise_for_status()
    try:
        dishes = response.json()["days"][0]["dishes"]
        return recipe_ids([dish["recipe_id"] for dish in dishes])
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("今日排菜接口未返回有效的推荐菜，请用 --recipes 指定菜谱。") from exc


def export_task(client: httpx.Client, request: dict[str, object], platform: str, tolerance: float) -> dict:
    response = client.post(EXPORT_PATH, json={**request, "target_platform": platform, "price_tolerance_ratio": tolerance})
    response.raise_for_status()
    task = response.json()
    if not isinstance(task, dict) or any(not isinstance(task.get(field), list) for field in ("items", "ready_to_cook_items")):
        raise ValueError("导出任务缺少有效的采购条目列表。")
    expected = {**TASK_RULES, "target_platform": platform, "servings": request["servings"]}
    for field, value in expected.items():
        if type(task[field]) is not type(value) or task[field] != value:
            raise ValueError(f"导出任务的 {field} 与交接契约或请求不一致。")
    return task


def grocery_item_details(client: httpx.Client, request: dict[str, object]) -> dict[tuple[str, str], dict]:
    response = client.post(GROCERY_LIST_PATH, json=request)
    if response.status_code in (404, 405):
        response = client.post("/api/v1/grocery", json=request)
    response.raise_for_status()
    return {(item["ingredient_id"], item["unit"]): item for item in response.json()["items"]}


def preview_lines(task: dict, ids: list[str], tolerance: float, details: dict[tuple[str, str], dict]) -> list[str]:
    lines = [
        f"DRY RUN | 履约平台 {task['platform_name']} ({task['target_platform']}) | {task['servings']} 人份 | 价格容差 ×{tolerance:g}",
        f"菜谱 ID {'、'.join(ids)}",
        f"预计实付 ¥{task['estimated_checkout_payable_total']:.2f}",
        "安全提示：严禁自动付款。到付款前停止，由本人核对并确认。",
        "食材\t待购量\t搜索词\t参考规格\t包装数\t单包上限（元）\t货架分区\t折算价（重量食材按斤）",
    ]
    for item in task["items"]:
        price = item["max_acceptable_pack_price"]
        limit = f"{price:.2f}" if price > 0 else "待本人核对"
        grocery_item = details.get((item["ingredient_id"], item["unit"]), {})
        aisle = grocery_item.get("aisle_label") or "—"
        unit_price = grocery_item.get("unit_price_label") or "—"
        lines.append(
            f"{item['name']}\t{item['required_amount']:g} {item['unit']}\t{item['search_keyword']}\t"
            f"{item['pack_label']}\t{item['packs_needed']}\t{limit}\t{aisle}\t{unit_price}"
        )
    for item in task["ready_to_cook_items"]:
        lines.append(f"净菜\t{item['sku_keyword']}\t参考价 ¥{item['estimated_price']:.2f}\t待本人核对")
    if not task["items"] and not task["ready_to_cook_items"]:
        return [*lines, "当前清单无待购项。"]

    return [
        *lines,
        "\n预留执行步骤（仅演练）",
        "1. 读取平台商品页，核对规格、库存和同规格价格。",
        "2. 按待购量核对包装数和单包上限。超限、缺价或规格不明时交由本人处理。",
        "3. 将符合条件的商品加入购物车，再核对件数、配送费和实付金额。",
        "4. 停在结算核对页，本人接管并确认付款。",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="导出并演练本机买菜任务，仅限个人自用。")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="晚饭吃啥 API 地址")
    parser.add_argument("--recipes", help="逗号分隔的 recipe_id，省略则使用今日推荐菜")
    parser.add_argument("--servings", type=int, choices=range(1, 9), default=2, help="用餐人数（默认 2）")
    parser.add_argument("--platform", choices=PLATFORMS, default="xiaoxiang", help="目标平台（默认 xiaoxiang）")
    parser.add_argument("--city", help="用于报价的城市，如广州")
    parser.add_argument("--member-platform", choices=PLATFORMS, action="append", help="使用会员优惠的平台，可重复指定")
    parser.add_argument("--disabled-platform", choices=PLATFORMS, action="append", help="比价时屏蔽的平台，可重复指定")
    parser.add_argument("--preferred-platform", choices=PLATFORMS, action="append", help="比价时优先考虑的平台，可重复指定")
    parser.add_argument("--tolerance", type=float, default=1.25, help="可比单包参考价的倍率上限（默认 1.25）")
    parser.add_argument("--output-json", type=Path, help="以 UTF-8 保存任务清单")
    parser.add_argument("--dry-run", action="store_true", default=True, help="打印核对表与步骤（默认开启）")
    args = parser.parse_args()
    if not math.isfinite(args.tolerance) or args.tolerance <= 0:
        parser.error("--tolerance 必须是有限正数。")

    try:
        with httpx.Client(base_url=args.base_url, timeout=15.0) as client:
            ids = recipe_ids(args.recipes.split(",")) if args.recipes is not None else recommended_recipes(client, args.servings)
            request: dict[str, object] = {"recipe_ids": ids, "servings": args.servings}
            options = {
                "city": args.city,
                "member_platforms": args.member_platform,
                "disabled_platforms": args.disabled_platform,
                "preferred_platforms": args.preferred_platform,
            }
            request.update({key: value for key, value in options.items() if value is not None})
            task = export_task(client, request, args.platform, args.tolerance)
            details = grocery_item_details(client, request) if task["items"] or args.disabled_platform or args.preferred_platform else {}
        lines = preview_lines(task, ids, args.tolerance, details)
        if args.output_json is not None:
            output = json.dumps(task, ensure_ascii=False, indent=2, allow_nan=False)
            args.output_json.write_text(output + "\n", encoding="utf-8")
        if args.dry_run:
            print("\n".join(lines))
    except httpx.HTTPStatusError as exc:
        print(f"请求 {exc.request.url.path} 失败（HTTP {exc.response.status_code}）。", file=sys.stderr)
        return 1
    except (httpx.RequestError, httpx.InvalidURL, OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        print(f"无法预览买菜任务（{type(exc).__name__}） {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
