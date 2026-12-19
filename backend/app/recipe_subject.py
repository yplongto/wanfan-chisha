"""Rank subjects on the original photo, before the background mask removes context."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

from app import dish_detail


@lru_cache(maxsize=1)
def _labels():
    with np.load(Path(__file__).parent / "data" / "recipe_subjects.npz", allow_pickle=False) as data:
        return (data["names"].tolist(), data["groups"].tolist(), data["items"].tolist(),
                data["vectors"].astype(np.float32))


def classify(views: np.ndarray, pantry: np.ndarray, names: list[str], household: set[str]) -> dict | None:
    """Compare whole and center views. Scores are similarities, not probabilities."""
    return evaluate(views, pantry, names, household)[0]


def evaluate(views: np.ndarray, pantry: np.ndarray, names: list[str], household: set[str], *, preview: bool = False) -> tuple[dict | None, bool]:
    """The flag blocks ingredient guesses for an explicitly excluded scene."""
    fallback = _semantic(views[:, :512], pantry, names, household)
    if fallback and fallback["kind"] == "忽略":
        return None, True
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


def clear_dish(features: np.ndarray, *, preview: bool = False) -> bool:
    """Skip a center crop only for strongly separated, in-domain dishes."""
    if features.shape not in ((1, 512), (1, 3072)):
        return False
    try:
        labels, center, weights, bias = _dish_head()
        features = features.copy()
        row = features[0, :512]
        row /= max(float(np.linalg.norm(row)), 1e-8)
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
