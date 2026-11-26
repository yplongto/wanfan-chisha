from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import ScalingType
from app.services.scaling import scale_amount
from scripts.etl_recipes import load_private_yaml

client = TestClient(app)


def test_health_and_cloudrun_header() -> None:
    res = client.get("/health", headers={"x-wx-openid": "wx_user_abc123"})
    assert res.status_code == 200
    assert res.json()["openid"] == "wx_user_abc123"
    assert res.headers["X-User-OpenID-Mode"] == "cloudrun"


def test_nonlinear_cooking_scaling() -> None:
    # 基准2人食 -> 6人食：五花肉主料近似线性增长，而食盐对数平滑增长（绝不变成3倍死咸！）
    meat_6p = scale_amount(300, base_servings=2, target_servings=6, scaling_type=ScalingType.LINEAR, unit="g")
    salt_6p = scale_amount(3.0, base_servings=2, target_servings=6, scaling_type=ScalingType.LOG, unit="g")
    scallion_6p = scale_amount(15.0, base_servings=2, target_servings=6, scaling_type=ScalingType.STEP, unit="g")

    assert 750 <= meat_6p <= 850
    assert 4.5 <= salt_6p <= 5.5  # 3g * (1 + 0.65 * ln(3)) ≈ 5.1g (远小于 9g)
    assert scallion_6p == 30.0


def test_generate_daily_and_weekly_meal_plan_and_swap() -> None:
    res = client.post(
        "/api/v1/meal-plans/generate",
        json={
            "mode": "daily",
            "servings": 4,
            "meat_ratio": 0.6,
            "max_prep_complexity": 3,
            "max_cook_complexity": 3,
            "budget_per_meal": 90.0,
            "preferred_flavors": ["下饭"],
            "excluded_ingredients": ["香菜"],
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["servings"] == 4
    assert len(data["days"]) == 1
    dishes = data["days"][0]["dishes"]
    assert len(dishes) == 4  # 4人食：三菜一汤
    assert data["days"][0]["orchestrated_time_minutes"] <= data["days"][0]["serial_time_minutes"]

    # 测试单菜“换一换”
    first_dish = dishes[0]
    swap_res = client.post(
        "/api/v1/meal-plans/swap",
        json={
            "current_recipe_id": first_dish["recipe_id"],
            "exclude_recipe_ids": [d["recipe_id"] for d in dishes],
            "servings": 4,
        },
    )
    assert swap_res.status_code == 200
    swapped = swap_res.json()
    assert swapped["recipe_id"] != first_dish["recipe_id"]


def test_orchestrated_timeline_saves_time_with_parallel_soup() -> None:
    # 排骨汤(长煲炖) + 宫保鸡丁(需提前腌制) + 手撕包菜(素菜先炒)
    res = client.post(
        "/api/v1/cooking/timeline",
        json={
            "recipe_ids": ["priv_yumipaigutang", "oss_gongbaojiding", "oss_shousibaocai"],
            "servings": 3,
        },
    )
    assert res.status_code == 200
    tl = res.json()
    assert tl["saved_minutes"] > 10.0
    # 第一个节点应当是宫保鸡丁的抓腌步骤（置顶静置入味）
    assert "腌" in tl["nodes"][0]["action"]


def test_merged_grocery_list_and_compliant_platform_relay() -> None:
    # 红烧肉与农家小炒肉共用五花肉(pork_belly)与生抽(light_soy)，测试跨菜合并与常备调料剔除
    res = client.post(
        "/api/v1/grocery-list/merge",
        json={
            "recipe_ids": ["oss_hongshaorou", "oss_qingjiaorousi", "oss_suanrongxilanhua"],
            "ready_to_cook_recipe_ids": [],
            "servings": 2,
            "exclude_pantry_staples": True,
            "city_tier_factor": 1.12,
        },
    )
    assert res.status_code == 200
    gl = res.json()

    pork = next(item for item in gl["items"] if item["ingredient_id"] == "pork_belly")
    assert pork["total_amount"] == 530.0  # 350g + 180g 自动合并！
    assert len(pork["used_in_dishes"]) == 2
    # 常备调料被折叠至 pantry_staples_folded，不在必买生鲜主列表中
    assert all(not item["is_pantry_staple"] for item in gl["items"])
    assert len(gl["pantry_staples_folded"]) >= 3
    # 校验三大平台报价与合规接力配置完整返回
    assert {q["platform_id"] for q in gl["platform_quotes"]} == {"xiaoxiang", "dingdong", "hema"}


def test_private_recipe_yaml_etl() -> None:
    template_path = Path(__file__).resolve().parents[1] / "app" / "data" / "private_recipe_template.yaml"
    recipe = load_private_yaml(template_path)
    assert recipe.source_type.value == "private"
    assert recipe.name == "外婆秘制油焖春笋"
