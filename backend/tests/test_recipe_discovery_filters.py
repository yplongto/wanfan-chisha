from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import Store

RECIPES = "/api/v1/recipes"
COMMUNITIES = {"xiaohongshu", "dianping", "xiachufang"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "discovery.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        with TestClient(app, headers={"x-wx-openid": "recipe-discovery-tests"}) as test_client:
            yield test_client


def _recipes(client: TestClient, **params: str | int | float) -> list[dict]:
    response = client.get(RECIPES, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _reference_cost(recipe: dict) -> float:
    return sum(item["amount"] * item["ref_price_per_unit"] for item in recipe["ingredients"] if not item["is_pantry_staple"])


def _minutes(recipe: dict) -> float:
    return sum(step["duration_minutes"] for step in recipe["steps"])


def _high_protein(recipe: dict) -> bool:
    return "高蛋白" in recipe["dietary_tags"] or recipe["estimated_protein_grams"] / recipe["base_servings"] >= 12


def _add_recipe(client: TestClient, recipe_id: str, price: float, *, amount: float = 100, minutes: float = 15, prep_complexity: int = 2) -> None:
    response = client.post(f"{RECIPES}/private", json={
        "id": recipe_id, "name": f"发现筛选回归 {recipe_id}", "cuisine": "测试菜系", "category": "meat", "prep_complexity": prep_complexity,
        "ingredients": [
            {"ingredient_id": "chicken_breast", "name": "鸡胸肉", "category": "肉禽蛋", "amount": amount, "ref_price_per_unit": price / amount},
            {"ingredient_id": "salt", "name": "盐", "category": "厨房常备调料", "amount": 1, "ref_price_per_unit": 50, "is_pantry_staple": True},
        ],
        "steps": [{"step_no": 1, "phase": "active_fry", "instruction": "炒熟鸡胸肉", "duration_minutes": minutes}],
    })
    assert response.status_code == 200, response.text


def test_max_cost_includes_upper_bound_and_excludes_unpriced_recipes(client: TestClient) -> None:
    for recipe_id, price in (("unpriced", 0), ("below-budget", 10), ("at-budget", 20), ("over-budget", 20.25)):
        _add_recipe(client, recipe_id, price)

    params = {"q": "发现筛选回归", "source_type": "private"}
    assert {recipe["id"] for recipe in _recipes(client, **params)} == {"unpriced", "below-budget", "at-budget", "over-budget"}
    filtered = _recipes(client, **params, max_cost=20, sort_by="cheapest")
    assert [recipe["id"] for recipe in filtered] == ["below-budget", "at-budget"]
    assert [_reference_cost(recipe) for recipe in filtered] == [10, 20]


@pytest.mark.parametrize(("goal", "tag", "excluded_id"), [
    ("high_protein", "高蛋白", "oss_suanrongshengcai"),
    ("low_carb", "控糖低碳", "oss_congyoubanmian"),
    ("gentle_family", "老少皆宜", "oss_gongbaojiding"),
    ("solo_quick", "15分钟快手", "oss_suanrongfensixia"),
])
def test_dietary_goals_filter_seed_catalog(client: TestClient, goal: str, tag: str, excluded_id: str) -> None:
    catalog = _recipes(client)
    filtered = _recipes(client, dietary_goal=goal)
    if goal == "high_protein":
        expected = [recipe for recipe in catalog if _high_protein(recipe)]
    elif goal == "solo_quick":
        expected = [recipe for recipe in catalog if round(_minutes(recipe), 1) <= 18 and recipe["prep_complexity"] <= 2]
    else:
        expected = [recipe for recipe in catalog if tag in recipe["dietary_tags"]]
    ids = {recipe["id"] for recipe in filtered}
    assert "oss_fanqiechaodan" in ids and excluded_id not in ids
    assert filtered == expected


def test_high_protein_matches_per_serving_threshold_without_tag(client: TestClient) -> None:
    _add_recipe(client, "below-protein-threshold", 10, amount=119.5)
    _add_recipe(client, "at-protein-threshold", 10, amount=120)

    [matched] = _recipes(client, q="发现筛选回归", source_type="private", dietary_goal="high_protein")
    assert matched["id"] == "at-protein-threshold"
    assert matched["estimated_protein_grams"] / matched["base_servings"] == 12
    assert "高蛋白" not in matched["dietary_tags"]


def test_solo_quick_includes_18_minutes_and_excludes_complex_prep(client: TestClient) -> None:
    _add_recipe(client, "quick-boundary", 10, minutes=18)
    _add_recipe(client, "too-slow", 10, minutes=18.1)
    _add_recipe(client, "complex-prep", 10, minutes=12, prep_complexity=3)

    [quick] = _recipes(client, q="发现筛选回归", source_type="private", dietary_goal="solo_quick")
    assert quick["id"] == "quick-boundary"
    assert "15分钟快手" not in quick["dietary_tags"]


def test_dietary_goal_all_preserves_default_page(client: TestClient) -> None:
    assert _recipes(client, dietary_goal="all", limit=3, offset=2) == _recipes(client, limit=3, offset=2)


@pytest.mark.parametrize(("source", "label", "inferred_id", "excluded_id"), [
    ("xiaohongshu", "小红书", "oss_gongbaojiding", "oss_qingzhengluyu"),
    ("dianping", "大众点评", "oss_hongshaorou", "oss_qingzhengluyu"),
    ("xiachufang", "下厨房", "oss_qingzhengluyu", "oss_hongshaorou"),
])
def test_recommend_source_matches_platform_labels_and_strongest_scores(
    client: TestClient, source: str, label: str, inferred_id: str, excluded_id: str,
) -> None:
    catalog = _recipes(client, source_type="oss")
    filtered = _recipes(client, source_type="oss", recommend_source=source)
    expected = []
    for recipe in catalog:
        community_scores = {rating["source"]: rating["score"] for rating in recipe["social_ratings"] if rating["source"] in COMMUNITIES}
        if recipe["source_label"].startswith(label) or community_scores[source] == max(community_scores.values()) >= 85:
            expected.append(recipe)

    ids = {recipe["id"] for recipe in filtered}
    assert any(recipe["source_label"].startswith(label) for recipe in filtered)
    assert any(recipe["id"] == inferred_id and not recipe["source_label"].startswith(label) for recipe in filtered)
    assert excluded_id not in ids
    assert filtered == expected


def test_high_protein_sort_is_descending_and_preserves_tie_order(client: TestClient) -> None:
    catalog = _recipes(client)
    ranked = _recipes(client, sort_by="high_protein")
    assert len({recipe["estimated_protein_grams"] for recipe in ranked}) > 1
    assert ranked == sorted(catalog, key=lambda recipe: recipe["estimated_protein_grams"], reverse=True)


def test_combines_cost_dietary_goal_and_time_filters(client: TestClient) -> None:
    catalog = _recipes(client)
    filtered = _recipes(client, max_cost=20, dietary_goal="high_protein", max_minutes=20)
    assert filtered
    assert filtered == [
        recipe for recipe in catalog
        if 0 < _reference_cost(recipe) <= 20 and _high_protein(recipe) and recipe["steps"] and _minutes(recipe) <= 20
    ]


def test_offset_and_limit_apply_after_discovery_filters_and_sort(client: TestClient) -> None:
    params = {"max_cost": 20, "dietary_goal": "high_protein", "recommend_source": "dianping", "sort_by": "high_protein"}
    ranked = _recipes(client, **params)
    assert len(ranked) >= 4
    assert _recipes(client, **params, offset=1, limit=3) == ranked[1:4]
    assert _recipes(client, **params, offset=len(ranked), limit=3) == []


@pytest.mark.parametrize(("name", "value"), [
    ("max_cost", 0), ("max_cost", -1), ("max_cost", 500.01), ("max_cost", "NaN"), ("max_cost", "inf"), ("max_cost", "-inf"),
    ("dietary_goal", "keto"), ("recommend_source", "howtocook"), ("sort_by", "protein"), ("offset", -1), ("limit", 501),
])
def test_recipe_discovery_rejects_invalid_query_parameters(client: TestClient, name: str, value: str | int | float) -> None:
    response = client.get(RECIPES, params={name: value})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", name]
