"""
开源菜谱 (HowToCook / CookLikeHOC Markdown) 与私域菜谱 (YAML / JSON) 统一清洗转换管线 (ETL)

用法示例:
  1. 导入私域 YAML 菜谱并校验合并:
     python scripts/etl_recipes.py --private app/data/private_recipe_template.yaml --dry-run
  2. 解析开源 HowToCook 风格 Markdown 菜谱文件:
     python scripts/etl_recipes.py --oss-md path/to/dish.md --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.schemas import (
    CookingStep,
    DishCategory,
    IngredientItem,
    Recipe,
    ScalingType,
    SourceType,
    StepPhase,
)

PANTRY_KEYWORDS = ("盐", "生抽", "老抽", "酱油", "醋", "蚝油", "糖", "冰糖", "葱", "姜", "蒜", "食用油", "淀粉", "料酒", "豆瓣酱")
MEAT_KEYWORDS = ("猪", "五花肉", "排骨", "牛", "羊", "鸡", "鸭", "肉")
SEAFOOD_KEYWORDS = ("虾", "鱼", "蟹", "蛤", "鱿", "海鲜")


def infer_ingredient_meta(name: str) -> tuple[str, ScalingType, bool, float]:
    """根据食材名称自动推断分类、非线性缩放类型、是否常备调料及基准单价"""
    if any(k in name for k in PANTRY_KEYWORDS):
        return "厨房常备调料", ScalingType.LOG if "葱" not in name and "姜" not in name and "蒜" not in name else ScalingType.STEP, True, 0.015
    if any(k in name for k in SEAFOOD_KEYWORDS):
        return "水产海鲜", ScalingType.LINEAR, False, 0.055
    if any(k in name for k in MEAT_KEYWORDS) or "蛋" in name:
        return "肉禽蛋", ScalingType.LINEAR, False, 0.042
    if "豆腐" in name or "菇" in name or "木耳" in name or "紫菜" in name:
        return "豆制品与菌菇", ScalingType.LINEAR, False, 0.018
    return "新鲜蔬菜", ScalingType.LINEAR, False, 0.012


def infer_step_phase(text: str) -> tuple[StepPhase, bool, float]:
    """根据步骤描述推断统筹阶段 (备菜 / 并行煲蒸 / 独占快炒)"""
    is_marinate = "腌" in text or "泡发" in text
    min_match = re.search(r"(\d+)\s*分钟", text)
    duration = float(min_match.group(1)) if min_match else 3.0
    if any(w in text for w in ("切", "洗", "去皮", "打散", "抓匀", "腌", "焯水")):
        return StepPhase.PREP, is_marinate, duration
    if any(w in text for w in ("炖", "煲", "蒸", "焖煮", "电饭煲", "砂锅")) and duration >= 8:
        return StepPhase.PARALLEL_COOK, False, duration
    return StepPhase.ACTIVE_FRY, False, duration


def parse_howtocook_markdown(md_path: Path) -> Recipe:
    """解析开源 HowToCook 风格精确克重 Markdown 为标准 Recipe 模型"""
    content = md_path.read_text(encoding="utf-8")
    title_match = re.search(r"^#\s+(.+?)(?:的做法)?$", content, flags=re.MULTILINE)
    name = title_match.group(1).strip() if title_match else md_path.stem
    slug = "oss_" + hashlib.md5(name.encode("utf-8")).hexdigest()[:8]

    # 提取形如 `- 五花肉 300g` 或 `* 鸡蛋 3个` 的结构化配料行
    ing_pattern = re.compile(r"^[\-\*]\s*([^\d\n:：]+?)[\s:：]*(\d+(?:\.\d+)?)\s*(g|ml|个|克|毫升)", re.MULTILINE)
    ingredients: list[IngredientItem] = []
    for raw_name, raw_amt, raw_unit in ing_pattern.findall(content):
        clean_name = raw_name.strip(" -*·")
        unit = "g" if raw_unit == "克" else ("ml" if raw_unit == "毫升" else raw_unit)
        cat, scaling, is_pantry, ref_price = infer_ingredient_meta(clean_name)
        ing_id = "ing_" + hashlib.md5(clean_name.encode("utf-8")).hexdigest()[:8]
        ingredients.append(
            IngredientItem(
                ingredient_id=ing_id,
                name=clean_name,
                category=cat,  # type: ignore[arg-type]
                amount=float(raw_amt),
                unit=unit,
                scaling_type=scaling,
                is_pantry_staple=is_pantry,
                ref_price_per_unit=ref_price,
            )
        )

    # 提取步骤行
    step_lines = re.findall(r"^(?:\d+\.|[\-\*])\s+(.{8,})$", content, flags=re.MULTILINE)
    steps: list[CookingStep] = []
    for idx, line in enumerate(step_lines, start=1):
        if any(u in line for u in ("g", "ml", "克")) and len(line) < 22:
            continue
        phase, is_marinate, dur = infer_step_phase(line)
        steps.append(
            CookingStep(
                step_no=len(steps) + 1,
                phase=phase,
                instruction=line.strip(),
                duration_minutes=dur,
                is_marinate=is_marinate,
            )
        )

    has_meat = any(i.category in ("肉禽蛋", "水产海鲜") and not i.is_pantry_staple for i in ingredients)
    has_veg = any(i.category in ("新鲜蔬菜", "豆制品与菌菇") for i in ingredients)
    category = (
        DishCategory.SOUP
        if "汤" in name or "羹" in name
        else (DishCategory.MIXED if has_meat and has_veg else (DishCategory.MEAT if has_meat else DishCategory.VEG))
    )

    return Recipe(
        id=slug,
        name=name,
        cuisine="家常菜",
        category=category,
        source_type=SourceType.OSS,
        base_servings=2,
        ingredients=ingredients,
        steps=steps,
    )


def load_private_yaml(yaml_path: Path) -> Recipe:
    """加载并强校验私域 YAML 菜谱"""
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    raw.setdefault("source_type", SourceType.PRIVATE.value)
    return Recipe.model_validate(raw)


def merge_into_seed_db(recipe: Recipe, seed_json_path: Path, dry_run: bool = True) -> None:
    existing_raw = json.loads(seed_json_path.read_text(encoding="utf-8"))
    by_id = {item["id"]: item for item in existing_raw}
    by_id[recipe.id] = recipe.model_dump(mode="json")
    print(f"[ETL OK] 已通过 Pydantic 强校验: {recipe.name} ({recipe.id}, 来源={recipe.source_type.value})")
    if not dry_run:
        seed_json_path.write_text(
            json.dumps(list(by_id.values()), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[ETL SAVED] 已写入种子库: {seed_json_path} (当前共 {len(by_id)} 道菜谱)")


def main() -> None:
    parser = argparse.ArgumentParser(description="几人食开源/私域菜谱清洗转换工具")
    parser.add_argument("--private", type=Path, help="私域 YAML 菜谱文件路径")
    parser.add_argument("--oss-md", type=Path, help="开源 HowToCook 风格 Markdown 菜谱路径")
    parser.add_argument(
        "--target",
        type=Path,
        default=ROOT_DIR / "app" / "data" / "seed_recipes.json",
        help="输出目标 JSON 菜谱库路径",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅校验打印不覆写目标库")
    args = parser.parse_args()

    if args.private:
        recipe = load_private_yaml(args.private)
        merge_into_seed_db(recipe, args.target, dry_run=args.dry_run)
    elif args.oss_md:
        recipe = parse_howtocook_markdown(args.oss_md)
        merge_into_seed_db(recipe, args.target, dry_run=args.dry_run)
    elif args.dry_run:
        seed_items = json.loads(args.target.read_text(encoding="utf-8"))
        validated = [Recipe.model_validate(item) for item in seed_items]
        tpl_path = ROOT_DIR / "app" / "data" / "private_recipe_template.yaml"
        if tpl_path.is_file():
            tpl_recipe = load_private_yaml(tpl_path)
            merge_into_seed_db(tpl_recipe, args.target, dry_run=True)
        print(f"[ETL OK] 种子菜谱库共 {len(validated)} 道标准菜谱全部通过 Pydantic V2 强校验！")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
