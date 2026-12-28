"""Rank subjects on the original photo, before the background mask removes context."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

from app import dish_detail


_TEXT_BIAS_BETA = 0.65


@lru_cache(maxsize=1)
def _subject_data():
    with np.load(Path(__file__).parent / "data" / "recipe_subjects.npz", allow_pickle=False) as data:
        names = data["names"].tolist()
        groups = data["groups"].tolist()
        items = data["items"].tolist()
        vectors = data["vectors"].astype(np.float32)
        bias = data["text_bias"].astype(np.float32) if "text_bias" in data else None
        if bias is not None and (bias.shape != (len(names),) or not np.isfinite(bias).all()):
            bias = None
    shift = None
    if bias is not None:
        food_mask = np.array([g == "菜品" for g in groups], dtype=bool)
        if food_mask.any():
            med = float(np.median(bias[food_mask]))
            shift = np.zeros(len(names), dtype=np.float32)
            shift[food_mask] = _TEXT_BIAS_BETA * (bias[food_mask] - med)
    return names, groups, items, vectors, shift


def _labels():
    names, groups, items, vectors, _ = _subject_data()
    return names, groups, items, vectors


def _food_bias_shift(words: list[str]) -> np.ndarray | None:
    real_words, _, _, _, shift = _subject_data()
    if shift is None or words is not real_words:
        return None
    return shift


def classify(views: np.ndarray, pantry: np.ndarray, names: list[str], household: set[str]) -> dict | None:
    """Compare whole and center views. Scores are similarities, not probabilities."""
    return evaluate(views, pantry, names, household)[0]


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - float(np.max(logits))
    exp = np.exp(shifted)
    return exp / max(float(exp.sum()), 1e-12)


def _curated_items(name: str) -> list[str]:
    words, _, ingredients, _ = _labels()
    if name in words:
        raw = ingredients[words.index(name)]
        return raw.split() if raw else []
    return []


def _open_vocab_summary(clip_vec: np.ndarray, supervised_set: set[str]):
    """Compare a single 512-d unit CLIP embedding against all open-vocab subjects."""
    words, groups, items, vectors = _labels()
    raw_sims = np.einsum("ij,j->i", vectors, clip_vec)
    shift = _food_bias_shift(words)
    sims = raw_sims - shift if shift is not None else raw_sims

    # Food-vs-nonfood gating uses unshifted raw cosine similarity so debiasing
    # food hubness never inflates non-food photos into food matches.
    raw_order = np.argsort(-raw_sims)
    top_idx = int(raw_order[0])
    top_group = groups[top_idx]
    top_sim = float(raw_sims[top_idx])
    second_sim = float(raw_sims[int(raw_order[1])]) if len(raw_order) > 1 else 0.0

    best_raw_k_idx = best_raw_u_idx = best_nonfood_idx = -1
    for idx in raw_order:
        i = int(idx)
        if groups[i] != "菜品":
            if best_nonfood_idx < 0:
                best_nonfood_idx = i
        elif words[i] in supervised_set:
            if best_raw_k_idx < 0:
                best_raw_k_idx = i
        elif best_raw_u_idx < 0:
            best_raw_u_idx = i
        if best_raw_k_idx >= 0 and best_raw_u_idx >= 0 and best_nonfood_idx >= 0:
            break

    # Food-vs-food ranking uses hubness-debiased cosine similarity.
    deb_order = raw_order if shift is None else np.argsort(-sims)
    best_k_idx = best_u_idx = second_u_idx = -1
    for idx in deb_order:
        i = int(idx)
        if groups[i] != "菜品":
            continue
        if words[i] in supervised_set:
            if best_k_idx < 0:
                best_k_idx = i
        elif best_u_idx < 0:
            best_u_idx = i
        elif second_u_idx < 0:
            second_u_idx = i
        if best_k_idx >= 0 and second_u_idx >= 0:
            break

    return {
        "words": words, "groups": groups, "items": items,
        "sims": sims, "raw_sims": raw_sims, "debiased": shift is not None,
        "top_idx": top_idx, "top_name": words[top_idx], "top_group": top_group,
        "top_sim": top_sim, "top_gap": top_sim - second_sim,
        "best_k_sim": float(sims[best_k_idx]) if best_k_idx >= 0 else -1.0,
        "best_raw_k_sim": float(raw_sims[best_raw_k_idx]) if best_raw_k_idx >= 0 else -1.0,
        "best_raw_u_sim": float(raw_sims[best_raw_u_idx]) if best_raw_u_idx >= 0 else -1.0,
        "best_nonfood_sim": float(raw_sims[best_nonfood_idx]) if best_nonfood_idx >= 0 else -1.0,
        "u_name": words[best_u_idx] if best_u_idx >= 0 else None,
        "u_sim": float(sims[best_u_idx]) if best_u_idx >= 0 else -1.0,
        "u_raw_sim": float(raw_sims[best_u_idx]) if best_u_idx >= 0 else -1.0,
        "u_items": items[best_u_idx].split() if best_u_idx >= 0 and items[best_u_idx] else [],
        "u2_name": words[second_u_idx] if second_u_idx >= 0 else None,
        "u2_sim": float(sims[second_u_idx]) if second_u_idx >= 0 else -1.0,
    }


# Broad supervised super-classes whose fine-grained open-vocab subtypes
# (e.g. 蛋糕 -> 提拉米苏/芝士蛋糕, 面包 -> 三明治/汉堡/热狗/松饼/华夫饼, 沙拉 -> 蔬菜沙拉,
# 炸鸡/肉排 -> 牛排/煎三文鱼, 面/粉 -> 日式拉面/泰式炒河粉/越南河粉) must escalate to MobileCLIP2
# whenever a plausible open-vocab dish competes closely with the supervised class.
_BROAD_SUPERVISED_CLASSES = frozenset({
    "蛋糕", "面包", "饼干", "甜点", "点心", "布丁", "蛋挞", "派",
    "炒面", "汤面", "拌面", "拉面", "米粉", "炒粉", "炒河粉", "河粉", "意面",
    "沙拉", "蔬菜", "凉拌菜", "煎饺", "春卷", "饺子", "包子", "烧卖", "汤圆",
    "烤肉", "烤鱼", "煎鱼", "牛腩", "炖汤", "浓汤", "海鲜", "刺身", "寿司", "披萨",
})


def evaluate_fast(fast_pred) -> dict | None:
    """Fast-path single-model decision from RepViT-M0.9 (~11 ms).

    Confirm only strong in-distribution dishes. Clear but less certain food
    votes keep alternatives and never prefill unverified ingredients.
    """
    if (fast_pred is None or fast_pred.centers is None or fast_pred.limits is None
            or fast_pred.global_center is None):
        return None
    names = fast_pred.names
    logits = fast_pred.logits
    if len(names) < 3 or len(logits) != len(names):
        return None
    # Temperature-calibrated RepViT logits (T=0.68 matches MobileCLIP2 dispersion while keeping raw OOD scale)
    scaled = logits * (1.0 / 0.68)
    probs = _softmax(scaled)
    order = np.argsort(-logits, kind="stable")
    top, second, third = int(order[0]), int(order[1]), int(order[2])
    p1 = float(probs[top])
    gap = float(scaled[top] - scaled[second])
    raw_top = float(logits[top])
    s_name = names[top]

    ov = _open_vocab_summary(fast_pred.clip_emb, set(names))
    if ov["top_group"] != "菜品" or ov["top_sim"] < 0.220:
        return None
    s_idx = ov["words"].index(s_name) if s_name in ov["words"] else -1
    s_text_sim = float(ov["sims"][s_idx]) if s_idx >= 0 else -1.0
    s_raw_sim = float(ov["raw_sims"][s_idx]) if s_idx >= 0 else -1.0
    # An open dish has no class centroid. Require a clear lead in both
    # debiased food ranking and raw food-vs-nonfood similarity.
    if (ov["u_name"] and ov["u_sim"] >= .295 and ov["u_raw_sim"] >= .240
            and ov["u_sim"] - max(s_text_sim, ov["best_k_sim"]) >= .040
            and ov["u_raw_sim"] - ov["best_nonfood_sim"] >= .035):
        choices = (ov["u2_name"], s_name, names[second])
        return {
            "name": ov["u_name"], "kind": "食物", "source": "semantic",
            "tentative": True, "items": [],
            "alternatives": list(dict.fromkeys(c for c in choices if c and c != ov["u_name"]))[:2],
        }
    proto_sim = float(np.dot(fast_pred.clip_emb, fast_pred.centers[top]))
    if (proto_sim < float(fast_pred.limits[0, top])
            or float(np.dot(fast_pred.clip_emb, fast_pred.global_center)) < .36
            or ov["best_raw_k_sim"] - ov["best_nonfood_sim"] < .020):
        return None
    if ov["debiased"] and s_idx >= 0 and s_raw_sim < 0.180:
        # Predicted supervised dish has weak raw CLIP text alignment — escalate to MobileCLIP2.
        return None
    u_raw_floor = 0.200 if ov["debiased"] else 0.0
    if ov["u_sim"] >= 0.235 and ov["u_raw_sim"] >= u_raw_floor and ov["u_sim"] >= max(s_text_sim, ov["best_k_sim"]) + 0.010:
        # Potential unfamiliar dish — escalate to true MobileCLIP2 zero-shot!
        return None
    # Hierarchy conflict guard: broad supervised super-classes (like 蛋糕 / 面包 / 沙拉 / 炒面)
    # must escalate to MobileCLIP2 whenever a specific open-vocab subtype is competitive.
    if (s_name in _BROAD_SUPERVISED_CLASSES and ov["u_name"]
            and ov["u_sim"] >= 0.220 and ov["u_raw_sim"] >= u_raw_floor
            and ov["u_sim"] >= s_text_sim - 0.055):
        return None

    # Confident in-distribution supervised dish -> fast return (~15-28ms total)!
    if raw_top >= 0.8 and ((p1 >= 0.72 and gap >= 1.55) or (p1 >= 0.84 and gap >= 1.05)):
        alts = [names[second], names[third]] if p1 < 0.92 else []
        return {
            "name": s_name, "kind": "食物", "source": "semantic",
            "tentative": False, "items": _curated_items(s_name),
            "alternatives": [a for a in alts if a != s_name][:2],
        }
    if (raw_top >= .8 and p1 >= .42 and gap >= .95 and s_raw_sim >= .210
            and s_raw_sim - ov["best_nonfood_sim"] >= .025
            and s_text_sim >= ov["best_k_sim"] - .012 and s_text_sim >= ov["u_sim"]):
        return {
            "name": s_name, "kind": "食物", "source": "semantic",
            "tentative": True, "items": [], "alternatives": [names[second], names[third]],
        }
    return None


def _evaluate_unified(views: np.ndarray, fallback: dict | None, *, preview: bool = False,
                      fast_pred=None, _unified=None) -> dict | None:
    """Unified 203-class ensemble (RepViT + MobileCLIP2) + Open-Set OOD gate for unfamiliar dishes."""
    if views.shape[1] != 3072:
        return None
    if fallback and fallback["kind"] != "食物":
        return fallback
    unified = _unified if _unified is not None else dish_detail.unified_scores(views, preview=preview)
    if unified is None:
        return None
    names, clip_logits_views, cosine_views, limits, global_center = unified
    clip_mean_emb = views[:, :512].mean(axis=0)
    clip_norm = float(np.linalg.norm(clip_mean_emb))
    if clip_norm > 1e-8:
        clip_mean_emb = clip_mean_emb / clip_norm
    affinity = float(np.dot(clip_mean_emb, global_center))
    below_affinity_floor = affinity < (0.24 if preview else 0.26)
    if below_affinity_floor and fallback is None:
        return None

    clip_logits = clip_logits_views.mean(axis=0)
    # Fixed-temperature fusion calibrated on internal dev (preserves absolute OOD evidence; never per-image Z-score).
    if fast_pred is not None and fast_pred.names == names:
        ens_logits = 0.45 * (fast_pred.logits * (1.0 / 0.72)) + 0.55 * clip_logits
        raw_cap = float(max(fast_pred.logits.max(), clip_logits.max()))
        backbones_agree = int(np.argmax(fast_pred.logits)) == int(np.argmax(clip_logits))
    else:
        ens_logits = clip_logits
        raw_cap = float(clip_logits.max())
        backbones_agree = False

    order = np.argsort(-ens_logits)
    top, second, third = int(order[0]), int(order[1]), int(order[2])
    s_name = names[top]
    probs = _softmax(ens_logits)
    p1 = float(probs[top])
    max_raw = min(float(ens_logits[top]), raw_cap)
    gap = float(ens_logits[top] - ens_logits[second])

    proto_cos = float(cosine_views[:, top].mean())
    p15, p50, p85 = map(float, limits[:, top])
    proto_z = (proto_cos - p50) / max((p85 - p15) / 2.073, 0.02)
    in_dist_ok = proto_cos >= p15 and proto_z >= -1.25

    ov = _open_vocab_summary(clip_mean_emb, set(names))
    s_text_sim = float(ov["sims"][ov["words"].index(s_name)]) if s_name in ov["words"] else -1.0
    u_name, u_sim = ov["u_name"], ov["u_sim"]
    in_dist_strong = proto_z >= 0.0 and p1 >= 0.80 and gap >= 1.8 and s_text_sim >= u_sim - 0.018
    in_dist_confident = (in_dist_ok and proto_z >= -0.65 and p1 >= 0.62 and gap >= 1.45) or (
        ov["debiased"] and backbones_agree and p1 >= 0.75 and gap >= 2.0 and affinity >= 0.42
    )
    food_evidence = max(ov["best_raw_k_sim"], ov["best_raw_u_sim"]) - ov["best_nonfood_sim"]
    if food_evidence < -0.015 and not in_dist_strong:
        if ov["top_group"] in ("宠物", "生活用品") and ov["top_gap"] >= 0.020 and ov["top_sim"] >= 0.22:
            return {"name": ov["top_name"], "kind": ov["top_group"], "source": "semantic",
                    "tentative": bool(ov["top_sim"] < 0.25)}
        return None

    if ov["debiased"]:
        open_floor = 0.268 if in_dist_confident else 0.235
        s_margin = 0.045 if in_dist_confident else 0.015
        k_margin = 0.045 if in_dist_confident else 0.006
        u_raw_floor = 0.200
    else:
        open_floor = 0.248 if in_dist_confident else 0.235
        s_margin = 0.024 if in_dist_confident else 0.015
        k_margin = 0.024 if in_dist_confident else 0.006
        u_raw_floor = 0.0
    if (not below_affinity_floor and u_name and not in_dist_strong
            and u_sim >= open_floor and ov["u_raw_sim"] >= u_raw_floor
            and ov["u_raw_sim"] >= ov["best_nonfood_sim"] + 0.008
            and u_sim > s_text_sim + s_margin and u_sim >= ov["best_k_sim"] + k_margin
            and (u_sim - ov["u2_sim"] >= 0.005 or u_sim >= 0.275)):
        alts = [c for c in (s_name, ov["u2_name"], names[second]) if c and c != u_name]
        uncertain = bool(u_sim < 0.280 or (u_sim - s_text_sim) < 0.035)
        return {
            "name": u_name, "kind": "食物", "source": "semantic",
            "tentative": uncertain,
            "items": [] if uncertain else ov["u_items"],
            "alternatives": list(dict.fromkeys(alts))[:2],
        }

    # A text-only fallback must not re-confirm a supervised dish rejected as OOD.
    if below_affinity_floor or (affinity < 0.40 and not in_dist_ok and p1 < 0.55):
        if fallback and fallback["name"] in names:
            return {**fallback, "tentative": True, "items": []}
        return fallback

    confirmed = bool(in_dist_ok and max_raw >= 1.2 and ((p1 >= 0.62 and gap >= 1.25) or (p1 >= 0.78 and gap >= 1.0)))
    alts = [names[second], names[third]]
    if u_name and u_sim > s_text_sim + 0.005:
        alts = [u_name, names[second]]
    if fallback and fallback["name"] != s_name and fallback["kind"] == "食物":
        alts.append(fallback["name"])
    return {
        "name": s_name, "kind": "食物", "source": "semantic",
        "tentative": not confirmed,
        "items": _curated_items(s_name) if confirmed else [],
        "alternatives": list(dict.fromkeys(c for c in alts if c and c != s_name))[:2],
    }


def evaluate(views: np.ndarray, pantry: np.ndarray, names: list[str], household: set[str], *,
             preview: bool = False, fast_pred=None, unified=None) -> tuple[dict | None, bool]:
    """The flag blocks ingredient guesses for an explicitly excluded scene."""
    fallback = _semantic(views[:, :512], pantry, names, household)
    if fallback and fallback["kind"] == "忽略":
        return None, True
    if fallback and fallback["kind"] != "食物":
        return fallback, False
    # Prefer unified 203-class ensemble + open-set OOD gate when available.
    # Once dish_unified_clip.npz succeeds, never fall through to legacy heads
    # (which would load ~22 MB of dish_detail/dish_expanded/dish_head weights
    # into RAM and second-guess unified non-food/OOD rejections).
    if views.shape[1] == 3072:
        try:
            if unified is None:
                unified = dish_detail.unified_scores(views, preview=preview)
            if unified is not None:
                return _evaluate_unified(
                    views, fallback, preview=preview, fast_pred=fast_pred, _unified=unified,
                ), False
        except (OSError, ValueError, KeyError, IndexError):
            pass
    try:
        subject = _trained(views, fallback, preview=preview)
    except (OSError, ValueError, KeyError, IndexError):
        # Old installations may only have the original text vectors.
        return fallback, False
    try:
        return _expand(views, subject, fallback), False
    except (OSError, ValueError, KeyError, IndexError):
        return subject, False


def _expand(views, subject, fallback):
    """Let a new dish compete only where the original vote is uncertain.

    The new head also knows every old class. A strong vote for an old dish
    or any non-food result is never relabelled by the expansion.
    """
    if (views.shape[1] != 3072 or (subject and (subject["kind"] != "食物" or not subject.get("tentative")))
            or (fallback and fallback["kind"] != "食物")):
        return subject
    known, center, _, _ = _dish_head()
    embedding = views[:, :512].mean(axis=0)
    if np.dot(embedding, center) < .39 * np.linalg.norm(center):
        return subject
    expanded = dish_detail.expanded_scores(views, known)
    if expanded is None:
        return subject
    labels, scores = expanded
    mean = scores.mean(axis=0)
    best, runner = np.argsort(-mean)[:2]
    name = labels[best]
    if name in known or (subject and name == subject["name"]) or mean[best] < 2.25:
        return subject
    gap = mean[best] - mean[runner]
    consistent = len(views) > 1 and np.all(scores.argmax(axis=1) == best)
    supported = fallback and name == fallback["name"]
    # A close prediction is still useful as a choice, but never attach a
    # previous dish's ingredients to a title that has just been changed.
    if ((consistent and mean[best] >= 3.6 and gap >= 1.05)
            or (supported and gap >= .35) or (mean[best] >= 4.8 and gap >= 2.0)):
        choices = [subject["name"], *subject.get("alternatives", [])] if subject else []
        choices.append(labels[runner])
        return {"name": name, "kind": "食物", "source": "semantic", "tentative": True, "items": [],
                "alternatives": list(dict.fromkeys(c for c in choices if c != name))[:2]}
    if subject and gap >= .25:
        choices = dict.fromkeys([name, *subject.get("alternatives", [])])
        return {**subject, "alternatives": list(choices)[:2]}
    return subject


def _semantic(views: np.ndarray, pantry: np.ndarray, names: list[str], household: set[str]) -> dict | None:
    labels, groups, items, vectors = _labels()
    scores = np.einsum("ij,kj->ik", views, vectors)
    means = scores.mean(axis=0)
    order = np.argsort(-means)
    top, second = order[:2]
    score, gap = means[top], means[top] - means[second]
    group = groups[top]
    if group == "忽略":
        return {"name": labels[top], "kind": group}
    # Ingredient prompts also describe things in a meal, including plates
    # and garnishes. Prefer a prepared dish unless the raw item clearly wins.
    raw = pantry.mean(axis=0)
    first, runner = np.argsort(-raw)[:2]
    # Two nearly tied ingredients are common in plated meals. Do not
    # displace a viable dish unless the item has independent support.
    # An ingredient can be prominent in the name of a prepared dish.
    # Keep a distinct dish match ahead of a close component, e.g. cheese.
    prepared = group == "菜品" and gap >= .025 and score >= .245
    if prepared and labels[top] in ("咖啡", "绿茶", "橙汁", "奶茶"):
        # A dark sauce on a saucer and a drink in a cup can look similar.
        # Require two compatible sauce prompts rather than guessing the type.
        sauce_names = {"生抽", "老抽", "酱油"}
        if {names[first], names[runner]} <= sauce_names and raw[runner] > score + .01:
            return {"name": "酱油", "kind": "食物", "source": "semantic", "tentative": True}
    if (raw[first] >= max(.238, score + (.045 if prepared else .018)) and pantry[:, first].min() >= .21
            and (raw[first] - raw[runner] >= .012 or score < .235)):
        name = names[first]
        close = raw[first] - raw[runner] < .025
        result = {"name": name, "kind": "生活用品" if name in household else "食物",
                  "source": "semantic", "tentative": bool(raw[first] < .27 or close)}
        if close and name not in household and names[runner] not in household:
            result["alternatives"] = [names[runner]]
        return result
    if score < .20 or scores[:, top].min() < .185:
        return None
    agree = bool(np.all(scores.argmax(axis=1) == top))
    if group != "菜品":
        if gap < .018 or not agree:
            return None
        return {"name": labels[top], "kind": group, "source": "semantic", "tentative": bool(score < .23)}
    if score < .235:
        return None
    if not agree and gap < .004 and score < .27:
        # The center and the whole photo may switch the same two dishes.
        # Offer those choices only if both views corroborate the pair.
        pairs = np.argsort(-scores, axis=1)[:, :2]
        if groups[second] != group or not np.all(np.isin(pairs, [top, second])):
            return None
    uncertain = bool(not agree or score < .265 or gap < .023)
    result = {"name": labels[top], "kind": "食物", "source": "semantic", "tentative": uncertain, "items": []}
    if uncertain:
        result["alternatives"] = [labels[j] for j in order[1:3] if groups[j] == group and score - means[j] < .032]
    elif items[top]:
        result["items"] = items[top].split()
    return result


@lru_cache(maxsize=1)
def _dish_head():
    with np.load(Path(__file__).parent / "data" / "dish_head.npz", allow_pickle=False) as data:
        labels = data["names"].tolist()
        center = data["center"]
        weights = data["weights"].astype(np.float32)
        bias = data["bias"]
    if weights.shape != (len(labels), 512) or bias.shape != (len(labels),) or center.shape != (512,):
        raise ValueError("Invalid dish classifier shape")
    return labels, center, weights, bias


@lru_cache(maxsize=1)
def _context_head():
    with np.load(Path(__file__).parent / "data" / "dish_head.npz", allow_pickle=False) as data:
        if "hidden" not in data:
            return None
        return (data["names"].tolist(), data["mean"], data["hidden"].astype(np.float32),
                data["shift"], data["output"].astype(np.float32), data["intercept"])


def _base_scores(views, head):
    """Use both classifiers without a second pass through the visual encoder."""
    labels, center, weights, bias = head
    embedding = views[:, :512]
    x = embedding - center
    x /= np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-8)
    linear = np.einsum("ij,kj->ik", x, weights) + bias
    context = _context_head()
    if not context or context[0] != labels:
        return linear
    _, mean, layer, shift, output, intercept = context
    normalized = embedding - mean
    normalized /= np.maximum(np.linalg.norm(normalized, axis=1, keepdims=True), 1e-8)
    values = np.einsum("ij,kj->ik", normalized, layer) + shift
    # GELU approximation keeps inference NumPy-only. Align the new logits
    # with the existing margin scale, which is not a probability.
    values *= .5 * (1 + np.tanh(.79788456 * (values + .044715 * values**3)))
    logits = np.einsum("ij,kj->ik", values, output) + intercept
    return .25 * linear + .75 * (logits - 4.) / 4.


def _combine(views, head, *, preview=False):
    base = _base_scores(views, head)
    extra = dish_detail.scores(views, head[0])
    if extra is None:
        return base, None
    evidence = dish_detail.similarities(views, head[0], preview=preview)
    details = (dish_detail.adjust(extra, evidence, preview=preview) - 4.15) / 4.
    agree = base.argmax(axis=1) == details.argmax(axis=1)
    return .08 * base + .92 * details, bool(agree.all())


def _dish_scores(views, head):
    return _combine(views, head)[0]


def _trained(views: np.ndarray, fallback: dict | None, *, preview: bool = False) -> dict | None:
    if views.shape[1] not in (512, 3072) or (fallback and fallback["kind"] != "食物"):
        return fallback
    labels, center, weights, bias = _dish_head()
    affinity = float(np.dot(views[:, :512].mean(axis=0), center) / np.linalg.norm(center))
    # A closed-set food model always has a winner, including for a cat.
    # Only allow it to compete on views close to the training distribution.
    if affinity < (.24 if preview else .26):
        return fallback
    head = (labels, center, weights, bias)
    scores, consensus = _combine(views, head, preview=preview)
    mean = scores.mean(axis=0)
    order = np.argsort(-mean)
    # A narrow lead between two trained dishes is fragile. If the
    # alternative also has independent semantic support, rank it first.
    first, runner = order[:2]
    if fallback and fallback["name"] not in labels and mean[first] - mean[runner] < .12:
        support = {fallback["name"], *fallback.get("alternatives", [])}
        if labels[runner] in support and labels[first] not in support:
            order[0], order[1] = runner, first
    top, second = order[:2]
    best, gap = float(mean[top]), float(mean[top] - mean[second])
    evidence = dish_detail.similarities(views, labels, preview=preview)
    backed = False
    if evidence is not None:
        cosine, limits = evidence
        average = cosine.mean(axis=0)
        backed = bool(average[top] >= limits[0, top] and average.max() - average[top] < .055)
    # JPEG thumbnails lose detail. Apply the relaxed policy only on the
    # explicitly requested preview endpoint, never on full-resolution covers.
    floor, lead = (-.30, .15) if preview else (-.15, .22)
    if affinity < .41 and not (backed and best > floor and gap > lead):
        return fallback
    minimum = (-.78 if backed else -.60) if preview else (-.74 if backed else -.54)
    if not np.isfinite(best + gap) or best < minimum:
        return fallback
    name = labels[top]
    agree = bool(np.all(scores.argmax(axis=1) == top))
    confirmed = (agree and best >= -.1 and gap >= .35) or (best >= .25 and gap >= .65)
    if fallback and name == fallback["name"]:
        confirmed |= best >= -.25 and gap >= .12
    if fallback and name != fallback["name"]:
        # When both titles have real examples, let the classifier trained
        # on dishes break a tie. Keep a close alternative for user review.
        trusted_text = not fallback.get("tentative")
        covered = fallback["name"] in labels
        if not covered:
            strong = best > .38 and gap > .55 and consensus is not False
            plausible = (fallback.get("tentative") and affinity >= .50 and best > -.45
                         and (consensus is True or gap > .15))
            if not strong and not plausible:
                # When the text wins but a competing dish has support in
                # both crops, keep both titles and withhold recipe-specific
                # items (e.g. noodles inferred from a similar tomato broth).
                if (fallback.get("items") and len(views) == 2 and consensus is True
                        and agree and gap >= .25 and affinity >= .55):
                    choices = dict.fromkeys([name, *fallback.get("alternatives", [])])
                    fallback = {**fallback, "tentative": True, "items": [],
                                "alternatives": list(choices)[:2]}
                # Both views must independently support the same dish to
                # displace an out-of-catalog name. Preserve clear text votes.
                minimum, lead = (-.43, .08) if preview else (-.35, .14)
                corroborated = backed and best > minimum and gap >= lead and (agree or consensus is True)
                if not corroborated and (len(views) < 2 or affinity < .51 or best < -.25 or not agree
                                         or gap < .16 or (consensus is False and gap < .35)):
                    return fallback
                _, _, _, vectors = _labels()
                semantic = np.einsum("ij,j->i", vectors, views[:, :512].mean(axis=0))
                if (trusted_text and semantic.max() - np.partition(semantic, -2)[-2] > .034
                        and not (backed and agree and gap > .5 and best > .1)):
                    return fallback
            if plausible and not strong and best < 0:
                words, _, _, vectors = _labels()
                semantic = np.einsum("ij,j->i", vectors, views[:, :512].mean(axis=0))
                if fallback["name"] in words and semantic.max() - np.partition(semantic, -2)[-2] >= .02:
                    alternatives = dict.fromkeys([name, *fallback.get("alternatives", [])])
                    return {**fallback, "alternatives": list(alternatives)[:2]}
        elif not backed:
            proximity, minimum, lead = (.42, -.54, .025) if preview else (.47, -.49, .035)
            if affinity < proximity or best < minimum or (not agree and gap < lead):
                return fallback
        if not agree or best < .25 or gap < .55 or trusted_text:
            confirmed = False
    if not fallback and best < -.35 and not backed and consensus is not True and (gap < .12 or not agree):
        return None
    if affinity < .47 or (consensus is False and (gap < .55 or best < .3)):
        confirmed = False
    result = {"kind": "食物", "source": "semantic", "name": name, "items": [], "tentative": not confirmed}
    if confirmed:
        words, _, ingredients, _ = _labels()
        if name in words:
            result["items"] = ingredients[words.index(name)].split()
    else:
        candidates = [labels[j] for j in order[1:3] if best - mean[j] < .85]
        if fallback:
            candidates = [fallback["name"], *candidates, *fallback.get("alternatives", [])]
        result["alternatives"] = list(dict.fromkeys(s for s in candidates if s != name))[:2]
    return result


def clear_dish(features: np.ndarray, *, preview: bool = False, unified_out: list | None = None) -> bool:
    """Skip a center crop only for strongly separated, in-domain dishes."""
    if features.shape not in ((1, 512), (1, 3072)):
        return False
    try:
        features = features.copy()
        row = features[0, :512]
        row /= max(float(np.linalg.norm(row)), 1e-8)
        # Prefer unified 203-class head when available and input is 3072-d
        if features.shape == (1, 3072):
            unified = dish_detail.unified_scores(features, preview=preview)
            if unified is not None:
                u_names, u_scores, u_cos, u_limits, u_gc = unified
                if float(np.dot(row, u_gc)) < (0.44 if preview else 0.50):
                    return False
                s = u_scores[0]
                best, second = np.argsort(-s)[:2]
                probs = _softmax(s)
                gap = float(s[best] - s[second])
                if probs[best] < (0.72 if preview else 0.78) or gap < (1.2 if preview else 1.5):
                    return False
                if float(u_cos[0, best]) < float(u_limits[0, best]):
                    return False
                ov = _open_vocab_summary(row, set(u_names))
                if ov["top_group"] != "菜品":
                    return False
                s_sim = float(ov["sims"][ov["words"].index(u_names[best])]) if u_names[best] in ov["words"] else -1.0
                u_raw_floor = 0.200 if ov["debiased"] else 0.0
                if ov["u_name"] and ov["u_sim"] >= 0.23 and ov["u_raw_sim"] >= u_raw_floor and ov["u_sim"] > s_sim:
                    return False
                if unified_out is not None:
                    unified_out.append(unified)
                return True
        labels, center, weights, bias = _dish_head()
        if np.dot(row, center) < (.48 if preview else .55) * np.linalg.norm(center):
            return False
        head = (labels, center, weights, bias)
        combined, consensus = _combine(features, head, preview=preview)
        if consensus is False:
            return False
        scores = combined[0]
        best, second = np.argsort(-scores)[:2]
        gap = scores[best] - scores[second]
        # On a thumbnail, both classifiers must still agree and the text
        # vote below must not contradict them. A close cover keeps both crops.
        if scores[best] < -.16 or gap < (.28 if preview else .36):
            return False
        words, groups, _, vectors = _labels()
        visual = np.einsum("ij,j->i", vectors, row)
        choice = int(visual.argmax())
        if groups[choice] != "菜品":
            return False
        # A second crop helps when texture and whole-photo votes disagree.
        # Strong text evidence for a dish outside this head still needs review.
        if consensus and (labels[best] == words[choice] or visual[choice] - np.partition(visual, -2)[-2] < .018):
            return True
        return labels[best] == words[choice] or (
            scores[best] >= .15 and gap > .65
            and visual[choice] - np.partition(visual, -2)[-2] < .015
        )
    except (OSError, ValueError, KeyError, IndexError):
        return False
