from __future__ import annotations

from app.models.schemas import (
    DishCategory,
    OrchestratedTimelineResponse,
    Recipe,
    StepPhase,
    TimelineNode,
)
from app.services.scaling import load_recipes


def build_orchestrated_timeline(
    recipe_ids: list[str],
    servings: int = 2,
    ready_to_cook_ids: list[str] | None = None,
) -> OrchestratedTimelineResponse:
    """
    一餐多菜并行统筹编排算法:
      1. 优先提取所有 [腌制/泡发] 备菜步骤置顶执行（利用后续切菜时间静置入味）
      2. 启动长耗时 [煲汤/焖炖/清蒸] 菜品的必要备菜与后台并行炖煮（砂锅/蒸锅不占炒锅）
      3. 集中完成剩余所有菜品的洗切备菜
      4. 主灶按 [先清淡素菜 -> 后浓油赤酱荤菜] 串行快炒，确保全桌菜同时热腾腾上桌
    """
    ready_set = set(ready_to_cook_ids or [])
    recipe_map = {r.id: r for r in load_recipes()}
    selected: list[Recipe] = [recipe_map[rid] for rid in recipe_ids if rid in recipe_map]

    serial_total = 0.0
    marinate_steps: list[tuple[Recipe, object]] = []
    long_simmer_recipes: list[Recipe] = []
    normal_prep_steps: list[tuple[Recipe, object]] = []
    active_fry_steps: list[tuple[Recipe, object]] = []

    for r in selected:
        is_rtc = r.id in ready_set and r.ready_to_cook is not None
        for st in r.steps:
            if is_rtc and st.phase == StepPhase.PREP:
                # 快手净菜包免去洗切备菜耗时
                continue
            serial_total += st.duration_minutes
            if st.phase == StepPhase.PREP:
                if st.is_marinate:
                    marinate_steps.append((r, st))
                else:
                    normal_prep_steps.append((r, st))
            elif st.phase == StepPhase.PARALLEL_COOK:
                long_simmer_recipes.append(r)
            else:
                active_fry_steps.append((r, st))

    # 调整顺序：长煲炖菜品的备菜优先做完立刻下砂锅/蒸锅，让等待时间与炒其他菜重叠！
    long_ids = {r.id for r in long_simmer_recipes}
    early_prep = [(r, st) for (r, st) in normal_prep_steps if r.id in long_ids]
    later_prep = [(r, st) for (r, st) in normal_prep_steps if r.id not in long_ids]

    # 快炒阶段排序：素菜(VEG) -> 半荤半素(MIXED) -> 纯荤重口(MEAT)，减少中途刷锅次数
    cat_priority = {
        DishCategory.VEG: 1,
        DishCategory.SOUP: 2,
        DishCategory.MIXED: 3,
        DishCategory.MEAT: 4,
    }
    active_fry_steps.sort(key=lambda pair: cat_priority.get(pair[0].category, 3))

    nodes: list[TimelineNode] = []
    cursor = 0.0
    max_bg_end = 0.0

    def append_node(r: Recipe, st, label: str, hint: str | None = None, is_parallel_bg: bool = False) -> None:
        nonlocal cursor, max_bg_end
        start = round(cursor, 1)
        dur = float(st.duration_minutes)
        if is_parallel_bg:
            # 投入砂锅/蒸锅的操作本身约占 2 分钟人工，其余时间后台自动炖蒸！
            hands_on = min(2.0, dur)
            bg_end = round(start + dur, 1)
            max_bg_end = max(max_bg_end, bg_end)
            end = round(start + hands_on, 1)
            cursor = end
            parallel_note = hint or f"下锅后后台慢炖/蒸制 {int(dur)} 分钟（预计第 {bg_end} 分钟出锅），立即继续下一步切炒其他菜！"
            nodes.append(
                TimelineNode(
                    order=len(nodes) + 1,
                    start_minute=start,
                    end_minute=bg_end,
                    phase=st.phase,
                    phase_label=label,
                    recipe_id=r.id,
                    dish_name=r.name,
                    action=st.instruction,
                    parallel_hint=parallel_note,
                    timer_seconds=st.timer_seconds,
                )
            )
        else:
            end = round(start + dur, 1)
            cursor = end
            nodes.append(
                TimelineNode(
                    order=len(nodes) + 1,
                    start_minute=start,
                    end_minute=end,
                    phase=st.phase,
                    phase_label=label,
                    recipe_id=r.id,
                    dish_name=r.name,
                    action=st.instruction,
                    parallel_hint=hint,
                    timer_seconds=st.timer_seconds,
                )
            )

    # 1. 优先腌制
    for r, st in marinate_steps:
        append_node(r, st, "优先备菜腌制", "提前抓腌静置入味，无需干等")

    # 2. 长耗时煲蒸菜备菜并立刻上锅并行烹煮
    handled_simmer_steps: set[tuple[str, int]] = set()
    for r, st in early_prep:
        append_node(r, st, "煲蒸前备菜")
        for s_step in r.steps:
            if s_step.phase == StepPhase.PARALLEL_COOK and (r.id, s_step.step_no) not in handled_simmer_steps:
                # 若该菜需要先炒糖色再慢炖（如红烧肉 step 2 -> step 3），先执行前置炒糖色
                pre_fries = [
                    x for x in r.steps
                    if x.phase == StepPhase.ACTIVE_FRY and x.step_no < s_step.step_no
                ]
                for pf in pre_fries:
                    append_node(r, pf, "炖前煸炒上色")
                    active_fry_steps = [pair for pair in active_fry_steps if not (pair[0].id == r.id and pair[1].step_no == pf.step_no)]
                handled_simmer_steps.add((r.id, s_step.step_no))
                append_node(r, s_step, "后台并行煲蒸", is_parallel_bg=True)

    # 兜底处理无前置备菜的纯汤品并行步骤（如快手汤或净菜包直接煲）
    for r in selected:
        for s_step in r.steps:
            if s_step.phase == StepPhase.PARALLEL_COOK and (r.id, s_step.step_no) not in handled_simmer_steps:
                handled_simmer_steps.add((r.id, s_step.step_no))
                append_node(r, s_step, "后台并行煲蒸", is_parallel_bg=True)

    # 3. 集中备齐其余快炒菜配料
    for r, st in later_prep:
        append_node(r, st, "集中备菜切配", "一次性备齐主辅料，待会儿开火一气呵成")

    # 4. 先素后荤依次猛火快炒出锅
    for idx, (r, st) in enumerate(active_fry_steps):
        order_hint = "先炒清爽素菜，锅底干净免洗锅" if r.category == DishCategory.VEG and idx == 0 else None
        append_node(r, st, "猛火快炒出锅", order_hint)

    orchestrated_total = round(max(cursor, max_bg_end), 1)
    serial_total = round(max(serial_total, orchestrated_total), 1)

    return OrchestratedTimelineResponse(
        servings=servings,
        dish_count=len(selected),
        serial_total_minutes=serial_total,
        orchestrated_total_minutes=orchestrated_total,
        saved_minutes=round(max(0.0, serial_total - orchestrated_total), 1),
        keep_screen_on_recommended=True,
        nodes=nodes,
    )
