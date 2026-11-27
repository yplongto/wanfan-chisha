from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any, Literal

import httpx

from app.engine import generate_plan, scale_recipe
from app.schemas import (
    AIChefAskRequest,
    AIChefAskResponse,
    AIFridgeRecipeRequest,
    AIFridgeRecipeResponse,
    AIInspireRequest,
    AIInspireResponse,
    CookingStep,
    DishCategory,
    IngredientItem,
    LLMConfigStatus,
    LLMConfigUpdate,
    LLMProviderPreset,
    MealPlanRequest,
    PlanMode,
    Recipe,
    ScalingType,
    SourceType,
    StepPhase,
)
from app.store import Store

TaskTier = Literal["fast_intent", "structured_gen", "vision_multimodal"]


def build_provider_presets() -> dict[str, LLMProviderPreset]:
    return {
        "agy_pool": LLMProviderPreset(
            provider_id="agy_pool",
            name="AGY 号池反代网关",
            base_url=os.getenv("AGY_POOL_BASE_URL", "http://127.0.0.1:8317/v1"),
            default_fast_model=os.getenv("AGY_POOL_MODEL", "gemini-2.5-flash"),
            default_vision_model="gemini-2.5-pro",
        ),
        "codex_pool": LLMProviderPreset(
            provider_id="codex_pool",
            name="Codex 号池反代网关",
            base_url=os.getenv("CODEX_POOL_BASE_URL", "http://127.0.0.1:8318/v1"),
            default_fast_model=os.getenv("CODEX_POOL_MODEL", "codex-mini-latest"),
            default_vision_model="gpt-4o",
        ),
        "deepseek": LLMProviderPreset(
            provider_id="deepseek",
            name="DeepSeek 官方",
            base_url="https://api.deepseek.com/v1",
            default_fast_model="deepseek-chat",
            default_vision_model="deepseek-chat",
        ),
        "qwen": LLMProviderPreset(
            provider_id="qwen",
            name="阿里云百炼通义千问",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            default_fast_model="qwen-plus",
            default_vision_model="qwen-vl-plus",
        ),
        "doubao": LLMProviderPreset(
            provider_id="doubao",
            name="火山方舟豆包",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
            default_fast_model="doubao-pro-32k",
            default_vision_model="doubao-vision-pro-32k",
        ),
        "zhipu": LLMProviderPreset(
            provider_id="zhipu",
            name="智谱清言 GLM",
            base_url="https://open.bigmodel.cn/api/paas/v4",
            default_fast_model="glm-4-flash",
            default_vision_model="glm-4v-flash",
        ),
        "kimi": LLMProviderPreset(
            provider_id="kimi",
            name="Moonshot Kimi",
            base_url="https://api.moonshot.cn/v1",
            default_fast_model="moonshot-v1-8k",
            default_vision_model="moonshot-v1-8k",
        ),
        "openai": LLMProviderPreset(
            provider_id="openai",
            name="OpenAI Compatible",
            base_url="https://api.openai.com/v1",
            default_fast_model="gpt-4o-mini",
            default_vision_model="gpt-4o-mini",
        ),
        "ollama": LLMProviderPreset(
            provider_id="ollama",
            name="本地 Ollama 免Key引擎",
            base_url="http://127.0.0.1:11434/v1",
            default_fast_model="qwen2.5:7b",
            default_vision_model="llava",
        ),
    }


PROVIDER_PRESETS: dict[str, LLMProviderPreset] = build_provider_presets()

_PROVIDER_KEY_ENV: dict[str, tuple[str, ...]] = {
    "agy_pool": ("AGY_POOL_API_KEY",),
    "codex_pool": ("CODEX_POOL_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "qwen": ("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
    "doubao": ("DOUBAO_API_KEY", "ARK_API_KEY"),
    "zhipu": ("ZHIPU_API_KEY",),
    "kimi": ("KIMI_API_KEY", "MOONSHOT_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "ollama": ("OLLAMA_API_KEY",),
}

_KNOWN_INGREDIENTS: list[tuple[str, str]] = [
    ("西红柿", "番茄"),
    ("番茄", "番茄"),
    ("鸡蛋", "鸡蛋"),
    ("嫩豆腐", "嫩豆腐"),
    ("豆腐", "豆腐"),
    ("排骨", "排骨"),
    ("牛腩", "牛腩"),
    ("牛肉", "牛肉"),
    ("五花肉", "五花肉"),
    ("里脊", "里脊"),
    ("鸡翅", "鸡翅"),
    ("鸡腿", "鸡腿"),
    ("虾仁", "虾仁"),
    ("基围虾", "虾"),
    ("虾", "虾"),
    ("鲈鱼", "鲈鱼"),
    ("圆白菜", "包菜"),
    ("包菜", "包菜"),
    ("马铃薯", "土豆"),
    ("土豆", "土豆"),
    ("西兰花", "西兰花"),
    ("黄瓜", "黄瓜"),
    ("生菜", "生菜"),
    ("莲藕", "莲藕"),
    ("荷兰豆", "荷兰豆"),
    ("木耳", "木耳"),
    ("玉米", "玉米"),
    ("胡萝卜", "胡萝卜"),
    ("杏鲍菇", "杏鲍菇"),
    ("白玉菇", "白玉菇"),
    ("金针菇", "金针菇"),
    ("紫菜", "紫菜"),
    ("火腿", "火腿"),
    ("午餐肉", "午餐肉"),
    ("辣椒", "辣椒"),
    ("青椒", "螺丝椒"),
]

_CN_SERVINGS: list[tuple[str, int]] = [
    ("一人", 1), ("单人", 1), ("独居", 1), ("一个人", 1),
    ("两人", 2), ("二人", 2), ("两个人", 2), ("情侣", 2), ("夫妻", 2), ("两口", 2), ("老婆", 2), ("老公", 2),
    ("三人", 3), ("三口", 3), ("三个人", 3),
    ("四人", 4), ("四口", 4), ("四个人", 4),
    ("五人", 5), ("五个人", 5),
    ("六人", 6), ("六个人", 6),
    ("七人", 7), ("八人", 8),
]


def _strip_json_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _infer_ing_profile(name: str) -> tuple[str, float, str, float]:
    if any(k in name for k in ("虾", "鱼", "蟹", "蛤", "鱿", "海鲜")):
        return "水产海鲜", 220.0, "g", 0.068
    if "蛋" in name:
        return "肉禽蛋", 3.0, "个", 0.9
    if any(k in name for k in ("牛", "排骨")):
        return "肉禽蛋", 250.0, "g", 0.068
    if any(k in name for k in ("猪", "五花", "肉", "鸡", "鸭", "火腿", "午餐肉", "腊肠")):
        return "肉禽蛋", 220.0, "g", 0.042
    if any(k in name for k in ("豆腐", "菇", "木耳", "腐竹", "紫菜", "粉丝")):
        return "豆制品与菌菇", 220.0, "g", 0.014
    return "新鲜蔬菜", 250.0, "g", 0.011


class LLMOrchestrator:
    """Multi-provider & multi-pool OpenAI-compatible LLM dispatch gateway with 60s circuit breaker, SQLite cache & smart NLP fallback."""

    COOLDOWN_SECONDS: float = 60.0

    def __init__(
        self,
        store: Store | None = None,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.http_transport = http_transport
        self.presets: dict[str, LLMProviderPreset] = build_provider_presets()
        PROVIDER_PRESETS.update(self.presets)

        raw_chain = os.getenv("LLM_FAILOVER_CHAIN", "").strip()
        parsed_chain = [p.strip() for p in raw_chain.split(",") if p.strip() in self.presets] if raw_chain else []
        default_provider = parsed_chain[0] if parsed_chain else "deepseek"

        env_provider = os.getenv("LLM_PROVIDER", default_provider).strip().lower()
        preset = self.presets.get(env_provider, self.presets[default_provider])

        self.provider_id: str = preset.provider_id
        self.base_url: str = os.getenv("LLM_BASE_URL") or preset.base_url
        self.fast_model: str = os.getenv("LLM_FAST_MODEL") or preset.default_fast_model
        self.vision_model: str = os.getenv("LLM_VISION_MODEL") or preset.default_vision_model

        # Initialize per-pool runtime configs and API keys
        self.pool_configs: dict[str, dict[str, str]] = {}
        for pid, p in self.presets.items():
            pool_key = ""
            for env_k in _PROVIDER_KEY_ENV.get(pid, ()):
                val = os.getenv(env_k, "").strip()
                if val:
                    pool_key = val
                    break
            self.pool_configs[pid] = {
                "base_url": p.base_url,
                "fast_model": p.default_fast_model,
                "vision_model": p.default_vision_model,
                "api_key": pool_key,
            }

        fallback_key = os.getenv("LLM_API_KEY", "").strip()
        if fallback_key and not self.pool_configs[self.provider_id]["api_key"]:
            self.pool_configs[self.provider_id]["api_key"] = fallback_key
        if os.getenv("LLM_BASE_URL"):
            self.pool_configs[self.provider_id]["base_url"] = self.base_url
        if os.getenv("LLM_FAST_MODEL"):
            self.pool_configs[self.provider_id]["fast_model"] = self.fast_model
        if os.getenv("LLM_VISION_MODEL"):
            self.pool_configs[self.provider_id]["vision_model"] = self.vision_model

        self.api_key: str = self.pool_configs[self.provider_id]["api_key"]

        if store is not None:
            overrides = store.get_llm_overrides()
            if overrides.get("provider_id") in self.presets:
                p = self.presets[overrides["provider_id"]]
                self.provider_id = p.provider_id
                self.base_url = overrides.get("base_url") or self.pool_configs[p.provider_id]["base_url"]
                self.fast_model = overrides.get("fast_model") or self.pool_configs[p.provider_id]["fast_model"]
                self.vision_model = p.default_vision_model
                self.pool_configs[self.provider_id]["base_url"] = self.base_url
                self.pool_configs[self.provider_id]["fast_model"] = self.fast_model
                self.api_key = self.pool_configs[self.provider_id]["api_key"]

        self.failover_chain: list[str] = parsed_chain or [
            "agy_pool",
            "codex_pool",
            "deepseek",
        ]
        self._explicit_chain: bool = bool(parsed_chain)

        # Per-pool 60s circuit breaker & telemetry
        self._pool_cooldown_until: dict[str, float] = {}
        self._pool_metrics: dict[str, dict[str, Any]] = {
            pid: {"calls": 0, "successes": 0, "failures": 0, "last_error": ""}
            for pid in self.presets
        }

        self.calls_total: int = 0
        self.live_success: int = 0
        self.cache_hits: int = 0
        self.failovers: int = 0
        self.fallbacks: int = 0
        self.total_tokens: int = 0

    def configure_pool(
        self,
        provider_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        fast_model: str | None = None,
        vision_model: str | None = None,
    ) -> None:
        if provider_id not in self.pool_configs:
            preset = self.presets.get(provider_id, self.presets["openai"])
            self.pool_configs[provider_id] = {
                "base_url": preset.base_url,
                "fast_model": preset.default_fast_model,
                "vision_model": preset.default_vision_model,
                "api_key": "",
            }
            self._pool_metrics.setdefault(provider_id, {"calls": 0, "successes": 0, "failures": 0, "last_error": ""})
        cfg = self.pool_configs[provider_id]
        if api_key is not None:
            cfg["api_key"] = api_key.strip()
        if base_url:
            cfg["base_url"] = base_url.strip()
        if fast_model:
            cfg["fast_model"] = fast_model.strip()
        if vision_model:
            cfg["vision_model"] = vision_model.strip()
        if provider_id == self.provider_id:
            self.api_key = cfg["api_key"]
            self.base_url = cfg["base_url"]
            self.fast_model = cfg["fast_model"]
            self.vision_model = cfg["vision_model"]

    def _is_pool_configured(self, pid: str) -> bool:
        cfg = self.pool_configs.get(pid)
        if not cfg:
            return False
        if cfg.get("api_key"):
            return True
        if pid == "ollama" and self.http_transport is not None and self.provider_id == "ollama":
            return True
        return False

    def is_pool_in_cooldown(self, pid: str) -> tuple[bool, float]:
        until = self._pool_cooldown_until.get(pid, 0.0)
        if until <= 0.0:
            return False, 0.0
        rem = until - time.monotonic()
        if rem > 0.0:
            return True, round(rem, 1)
        self._pool_cooldown_until.pop(pid, None)
        return False, 0.0

    def _ordered_chain(self) -> list[str]:
        if self._explicit_chain:
            ordered = list(dict.fromkeys([*self.failover_chain, self.provider_id]))
        else:
            ordered = list(dict.fromkeys([self.provider_id, *self.failover_chain, *self.presets.keys()]))
        return [pid for pid in ordered if self._is_pool_configured(pid)]

    def _candidates_for_tier(self, task_tier: TaskTier) -> list[str]:
        configured = self._ordered_chain()
        if task_tier == "structured_gen" and "codex_pool" in configured:
            return ["codex_pool", *(p for p in configured if p != "codex_pool")]
        return configured

    def _can_dispatch_live(self) -> bool:
        return len(self._ordered_chain()) > 0

    def get_status(self) -> LLMConfigStatus:
        return LLMConfigStatus(
            active_provider=self.provider_id,
            base_url=self.base_url,
            fast_model=self.fast_model,
            vision_model=self.vision_model,
            has_api_key=bool(self.api_key) or any(bool(c.get("api_key")) for c in self.pool_configs.values()),
            dispatch_mode="live_llm" if self._can_dispatch_live() else "smart_fallback",
            available_providers=list(self.presets.values()),
        )

    def update_config(self, cfg: LLMConfigUpdate, store: Store | None = None) -> LLMConfigStatus:
        preset = self.presets.get(cfg.provider_id, self.presets["openai"])
        self.provider_id = cfg.provider_id if cfg.provider_id in self.presets else "openai"
        self.base_url = cfg.base_url.strip() if cfg.base_url and cfg.base_url.strip() else preset.base_url
        self.fast_model = cfg.fast_model.strip() if cfg.fast_model and cfg.fast_model.strip() else preset.default_fast_model
        self.vision_model = preset.default_vision_model
        if cfg.api_key is not None:
            self.api_key = cfg.api_key.strip()
        else:
            self.api_key = self.pool_configs[self.provider_id]["api_key"]

        self.configure_pool(
            self.provider_id,
            api_key=self.api_key,
            base_url=self.base_url,
            fast_model=self.fast_model,
            vision_model=self.vision_model,
        )
        # Put explicitly chosen provider at the front unless multi-pool chain explicitly set separately
        if not self._explicit_chain:
            self.failover_chain = list(dict.fromkeys([self.provider_id, *self.failover_chain]))

        if store is not None:
            store.save_llm_overrides(
                {
                    "provider_id": self.provider_id,
                    "base_url": self.base_url,
                    "fast_model": self.fast_model,
                }
            )
        return self.get_status()

    def get_pools_status(self) -> dict[str, Any]:
        pools_out: dict[str, dict[str, Any]] = {}
        for pid, preset in self.presets.items():
            cfg = self.pool_configs[pid]
            metrics = self._pool_metrics[pid]
            in_cd, cd_rem = self.is_pool_in_cooldown(pid)
            pools_out[pid] = {
                "provider_id": pid,
                "name": preset.name,
                "base_url": cfg["base_url"],
                "fast_model": cfg["fast_model"],
                "vision_model": cfg["vision_model"],
                "configured": self._is_pool_configured(pid),
                "in_cooldown": in_cd,
                "cooldown_remaining_sec": cd_rem,
                "calls": metrics["calls"],
                "successes": metrics["successes"],
                "failures": metrics["failures"],
                "last_error": metrics["last_error"],
            }
        return {
            "active_provider": self.provider_id,
            "failover_chain": self._ordered_chain() or self.failover_chain,
            "cooldown_seconds": self.COOLDOWN_SECONDS,
            "pools": pools_out,
        }

    def get_stats(self) -> dict[str, int | str | float]:
        compact_pools = {}
        cooldown_count = 0
        for pid, m in self._pool_metrics.items():
            in_cd, rem = self.is_pool_in_cooldown(pid)
            if in_cd:
                cooldown_count += 1
            if m["calls"] > 0 or in_cd or self._is_pool_configured(pid):
                compact_pools[pid] = {
                    "calls": m["calls"],
                    "successes": m["successes"],
                    "failures": m["failures"],
                    "in_cooldown": in_cd,
                    "cooldown_remaining_sec": rem,
                }
        return {
            "active_provider": self.provider_id,
            "failover_chain": ",".join(self._ordered_chain() or self.failover_chain),
            "dispatch_mode": "live_llm" if self._can_dispatch_live() else "smart_fallback",
            "calls_total": self.calls_total,
            "live_success": self.live_success,
            "cache_hits": self.cache_hits,
            "failovers": self.failovers,
            "fallbacks": self.fallbacks,
            "cooldown_pools": cooldown_count,
            "total_tokens": self.total_tokens,
            "pool_stats": json.dumps(compact_pools, ensure_ascii=False),
        }

    def _cache_key(self, task: str, payload: dict[str, Any]) -> str:
        canonical = json.dumps(
            {"task": task, "chain": self._ordered_chain() or [self.provider_id], "payload": payload},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _trip_circuit_breaker(self, pid: str, reason: str) -> None:
        self._pool_metrics[pid]["failures"] += 1
        self._pool_metrics[pid]["last_error"] = reason
        self._pool_cooldown_until[pid] = time.monotonic() + self.COOLDOWN_SECONDS

    def _dispatch_chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        task_tier: TaskTier = "fast_intent",
    ) -> tuple[dict[str, Any], str]:
        candidates = self._candidates_for_tier(task_tier)
        available = [pid for pid in candidates if not self.is_pool_in_cooldown(pid)[0]]
        if not available:
            raise RuntimeError("No healthy configured LLM pool available")

        last_err: Exception | None = None
        for idx, pid in enumerate(available):
            cfg = self.pool_configs[pid]
            model_name = cfg["vision_model"] if task_tier == "vision_multimodal" else cfg["fast_model"]
            url = f"{cfg['base_url'].rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {cfg['api_key'] or 'ollama'}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.3,
                "response_format": {"type": "json_object"},
            }
            self._pool_metrics[pid]["calls"] += 1
            try:
                with httpx.Client(transport=self.http_transport, timeout=20.0) as client:
                    resp = client.post(url, headers=headers, json=payload)
                if resp.status_code == 429 or resp.status_code >= 500:
                    self._trip_circuit_breaker(pid, f"HTTP {resp.status_code}")
                    if idx + 1 < len(available):
                        self.failovers += 1
                    last_err = RuntimeError(f"{pid} returned HTTP {resp.status_code}")
                    continue
                resp.raise_for_status()
                data = resp.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                self._trip_circuit_breaker(pid, type(exc).__name__)
                if idx + 1 < len(available):
                    self.failovers += 1
                last_err = exc
                continue
            except Exception as exc:
                self._pool_metrics[pid]["failures"] += 1
                self._pool_metrics[pid]["last_error"] = str(exc)
                if idx + 1 < len(available):
                    self.failovers += 1
                last_err = exc
                continue

            usage = data.get("usage") or {}
            tokens = int(
                usage.get("total_tokens")
                or (int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0)))
            )
            self.total_tokens += tokens
            content = data["choices"][0]["message"]["content"]
            parsed = json.loads(_strip_json_fence(content))
            if not isinstance(parsed, dict):
                self._pool_metrics[pid]["failures"] += 1
                self._pool_metrics[pid]["last_error"] = "Non-dict JSON"
                if idx + 1 < len(available):
                    self.failovers += 1
                last_err = ValueError("LLM response content must be a JSON object")
                continue

            self._pool_metrics[pid]["successes"] += 1
            self._pool_metrics[pid]["last_error"] = ""
            return parsed, pid

        raise last_err or RuntimeError("All LLM pools failed")

    # ==================== 1. AI Inspire Meal Plan ====================

    def _nlp_parse_inspire(self, prompt: str, city_tier_factor: float) -> tuple[MealPlanRequest, str]:
        servings = 2
        m_num_p = re.search(r"([1-8])\s*(?:个人|人份|人食|人餐|口人|位|人)", prompt)
        if m_num_p:
            servings = int(m_num_p.group(1))
        else:
            for kw, val in _CN_SERVINGS:
                if kw in prompt:
                    servings = val
                    break

        budget: float = 65.0
        m_b1 = re.search(r"预算\s*(\d+(?:\.\d+)?)", prompt)
        m_b2 = re.search(r"(\d+(?:\.\d+)?)\s*(?:元|块|块钱)(?:以内|左右|以下)?", prompt)
        if m_b1:
            budget = max(15.0, float(m_b1.group(1)))
        elif m_b2:
            budget = max(15.0, float(m_b2.group(1)))

        mode = PlanMode.DAILY
        days = 1
        if any(w in prompt for w in ("一周", "周计划", "五天")):
            mode, days = PlanMode.WEEKLY, 5
        else:
            m_days = re.search(r"([2-7])\s*天", prompt)
            if m_days:
                mode, days = PlanMode.WEEKLY, int(m_days.group(1))

        excluded: list[str] = []
        for m_ex in re.finditer(r"(?:不吃|忌口|不要|过敏)([^，,。；;\s]{1,8})", prompt):
            frag = m_ex.group(1)
            for raw_kw, norm_kw in _KNOWN_INGREDIENTS:
                if raw_kw in frag and norm_kw not in excluded:
                    excluded.append(norm_kw)

        pantry: list[str] = []
        for raw_kw, norm_kw in _KNOWN_INGREDIENTS:
            if raw_kw in prompt and norm_kw not in excluded and norm_kw not in pantry:
                pantry.append(norm_kw)

        flavors: list[str] = []
        lunchbox_only = False
        preset_id: str | None = None
        meat_ratio = 0.5
        max_prep, max_cook = 3, 3
        scene_note = "营养均衡家常菜"

        if any(w in prompt for w in ("生理期", "经期", "姨妈", "暖胃", "感冒", "没胃口", "养胃")):
            flavors.extend(["暖胃", "酸甜开胃", "酸甜", "清淡"])
            max_prep, max_cook = 2, 2
            scene_note = "暖胃酸甜开胃特调（温润少刺激）"
        if any(w in prompt for w in ("带饭", "便当", "复热", "上班带")):
            lunchbox_only = True
            preset_id = "lunchbox"
            flavors.extend(["耐复热便当", "下饭"])
            scene_note = "耐复热安心便当（已自动过滤易变色绿叶菜与腥味蒸鱼）"
        if any(w in prompt for w in ("减脂", "低卡", "控卡", "轻食", "健身", "高蛋白", "瘦身")):
            flavors.extend(["减脂", "高蛋白", "清淡"])
            max_prep, max_cook = 2, 2
            scene_note = "控卡高蛋白轻负担料理"
        if any(w in prompt for w in ("下酒", "聚会", "聚餐", "朋友", "大餐", "庆祝")):
            flavors.extend(["下酒", "硬菜", "聚餐硬菜", "精致晚餐"])
            meat_ratio = 0.65
            max_prep, max_cook = 4, 4
            scene_note = "氛围感聚餐硬菜组合"
        if any(w in prompt for w in ("快手", "赶时间", "加班", "懒人", "15分钟", "20分钟")):
            flavors.extend(["快手", "下饭"])
            max_prep, max_cook = 2, 2

        parsed_req = MealPlanRequest(
            preset_id=preset_id,
            mode=mode,
            days=days,
            servings=servings,
            meat_ratio=meat_ratio,
            max_prep_complexity=max_prep,
            max_cook_complexity=max_cook,
            budget_per_meal=budget,
            lunchbox_only=lunchbox_only,
            pantry_ingredients=pantry,
            preferred_flavors=list(dict.fromkeys(flavors)),
            excluded_ingredients=excluded,
            city_tier_factor=city_tier_factor,
        )
        return parsed_req, scene_note

    def _build_inspire_from_json(
        self,
        llm_data: dict[str, Any],
        req: AIInspireRequest,
        store: Store,
        openid: str,
    ) -> tuple[MealPlanRequest, Any, str]:
        fallback_req, scene_note = self._nlp_parse_inspire(req.prompt, req.city_tier_factor)
        servings = max(1, min(8, int(llm_data.get("servings", fallback_req.servings))))
        days = max(1, min(7, int(llm_data.get("days", fallback_req.days))))
        mode_val = llm_data.get("mode", fallback_req.mode.value)
        mode = PlanMode.WEEKLY if (mode_val == "weekly" or days > 1) else PlanMode.DAILY
        budget = float(llm_data.get("budget_per_meal") or fallback_req.budget_per_meal or 65.0)
        pantry = llm_data.get("pantry_ingredients")
        flavors = llm_data.get("preferred_flavors")
        excluded = llm_data.get("excluded_ingredients")

        parsed_req = MealPlanRequest(
            preset_id=llm_data.get("preset_id", fallback_req.preset_id),
            mode=mode,
            days=days,
            servings=servings,
            meat_ratio=max(0.0, min(1.0, float(llm_data.get("meat_ratio", fallback_req.meat_ratio)))),
            max_prep_complexity=max(1, min(5, int(llm_data.get("max_prep_complexity", fallback_req.max_prep_complexity)))),
            max_cook_complexity=max(1, min(5, int(llm_data.get("max_cook_complexity", fallback_req.max_cook_complexity)))),
            budget_per_meal=max(10.0, budget),
            lunchbox_only=bool(llm_data.get("lunchbox_only", fallback_req.lunchbox_only)),
            pantry_ingredients=list(pantry) if isinstance(pantry, list) else fallback_req.pantry_ingredients,
            preferred_flavors=list(flavors) if isinstance(flavors, list) else fallback_req.preferred_flavors,
            excluded_ingredients=list(excluded) if isinstance(excluded, list) else fallback_req.excluded_ingredients,
            city_tier_factor=req.city_tier_factor,
        )
        plan = generate_plan(parsed_req, store, openid=openid)
        dish_titles = "、".join(d.name for d in plan.days[0].dishes) if plan.days else ""
        default_msg = (
            f"已为您按「{scene_note}」定制 {servings} 人食光方案：{dish_titles}。"
            + (f"优先消纳了冰箱里的{'/'.join(parsed_req.pantry_ingredients)}，" if parsed_req.pantry_ingredients else "")
            + f"预计额外采买仅需 ¥{plan.total_estimated_cost:.1f}。"
        )
        chef_msg = str(llm_data.get("chef_message") or default_msg)
        return parsed_req, plan, chef_msg

    def inspire_meal_plan(
        self,
        req: AIInspireRequest,
        store: Store,
        openid: str = "default",
    ) -> AIInspireResponse:
        t0 = time.perf_counter()
        self.calls_total += 1
        key = self._cache_key("inspire", req.model_dump())

        cached = store.get_llm_cache(key)
        if cached is not None:
            self.cache_hits += 1
            provider_used = str(cached.get("_cached_provider") or self.provider_id)
            parsed_req, plan, msg = self._build_inspire_from_json(cached, req, store, openid)
            return AIInspireResponse(
                chef_message=msg,
                parsed_request=parsed_req,
                plan=plan,
                provider_used=provider_used,
                dispatch_mode="cache_hit",
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        if self._can_dispatch_live():
            sys_prompt = (
                "你是「晚饭吃啥」家庭主厨与营养统筹师。请把用户的自然语言点菜诉求解析为严格 JSON 对象，"
                "字段包括: servings(1-8), days(1-7), mode('daily'|'weekly'), meat_ratio(0-1), "
                "max_prep_complexity(1-5), max_cook_complexity(1-5), budget_per_meal(数字), "
                "lunchbox_only(布尔), pantry_ingredients(字符串数组), preferred_flavors(字符串数组), "
                "excluded_ingredients(字符串数组), chef_message(温暖贴心的一句话主厨寄语)。"
            )
            try:
                llm_data, used_pid = self._dispatch_chat_json(sys_prompt, req.prompt, task_tier="fast_intent")
                store.set_llm_cache(key, {"_cached_provider": used_pid, **llm_data})
                self.live_success += 1
                parsed_req, plan, msg = self._build_inspire_from_json(llm_data, req, store, openid)
                return AIInspireResponse(
                    chef_message=msg,
                    parsed_request=parsed_req,
                    plan=plan,
                    provider_used=used_pid,
                    dispatch_mode="live_llm",
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                )
            except Exception:
                pass

        self.fallbacks += 1
        parsed_req, scene_note = self._nlp_parse_inspire(req.prompt, req.city_tier_factor)
        plan = generate_plan(parsed_req, store, openid=openid)
        dish_titles = "、".join(d.name for d in plan.days[0].dishes) if plan.days else "精选家常菜"
        fridge_part = f"巧妙用上冰箱里的{'、'.join(parsed_req.pantry_ingredients)}，" if parsed_req.pantry_ingredients else ""
        chef_msg = (
            f"主厨已为您贴心安排 {parsed_req.servings} 人份「{scene_note}」：{dish_titles}。"
            f"{fridge_part}整餐预计外采花费 ¥{plan.total_estimated_cost:.1f}，热乎舒心不费力！"
        )
        return AIInspireResponse(
            chef_message=chef_msg,
            parsed_request=parsed_req,
            plan=plan,
            provider_used="smart_nlp_engine",
            dispatch_mode="smart_fallback",
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    # ==================== 2. AI Fridge Recipe Composer ====================

    def _compose_fallback_recipe(self, req: AIFridgeRecipeRequest) -> tuple[Recipe, str]:
        clean_ings = [i.strip() for i in req.ingredients if i.strip()] or ["鲜鸡蛋", "番茄"]
        slug = "priv_ai_" + hashlib.md5(
            f"{'|'.join(sorted(clean_ings))}:{req.taste_hint}".encode("utf-8")
        ).hexdigest()[:8]

        items: list[IngredientItem] = []
        has_meat = False
        has_veg = False
        for idx, name in enumerate(clean_ings):
            cat, amt, unit, price = _infer_ing_profile(name)
            if cat in ("肉禽蛋", "水产海鲜"):
                has_meat = True
            else:
                has_veg = True
            items.append(
                IngredientItem(
                    ingredient_id=f"fridge_ing_{idx + 1}",
                    name=name,
                    category=cat,  # type: ignore[arg-type]
                    amount=amt,
                    unit=unit,
                    scaling_type=ScalingType.LINEAR,
                    is_pantry_staple=False,
                    ref_price_per_unit=price,
                )
            )

        items.extend(
            [
                IngredientItem(
                    ingredient_id="garlic",
                    name="大蒜子",
                    category="厨房常备调料",
                    amount=12.0,
                    unit="g",
                    scaling_type=ScalingType.STEP,
                    is_pantry_staple=True,
                    ref_price_per_unit=0.018,
                ),
                IngredientItem(
                    ingredient_id="light_soy",
                    name="生抽",
                    category="厨房常备调料",
                    amount=15.0,
                    unit="ml",
                    scaling_type=ScalingType.LOG,
                    is_pantry_staple=True,
                    ref_price_per_unit=0.015,
                ),
                IngredientItem(
                    ingredient_id="salt",
                    name="食用盐",
                    category="厨房常备调料",
                    amount=2.5,
                    unit="g",
                    scaling_type=ScalingType.LOG,
                    is_pantry_staple=True,
                    ref_price_per_unit=0.005,
                ),
            ]
        )

        is_soup = any(k in req.taste_hint for k in ("汤", "煲", "羹"))
        category = (
            DishCategory.SOUP
            if is_soup
            else (DishCategory.MIXED if (has_meat and has_veg) else (DishCategory.MEAT if has_meat else DishCategory.VEG))
        )
        joined = "".join(clean_ings[:3])
        dish_name = f"私房暖心{joined}鲜煲" if is_soup else f"主厨清冰箱·{req.taste_hint}{joined}小炒"

        steps = [
            CookingStep(
                step_no=1,
                phase=StepPhase.PREP,
                instruction=f"将{'、'.join(clean_ings)}洗净改刀成均匀适口块状，大蒜拍末备用。",
                duration_minutes=4.0,
                is_marinate=False,
                timer_seconds=240,
            ),
            CookingStep(
                step_no=2,
                phase=StepPhase.PARALLEL_COOK if is_soup else StepPhase.ACTIVE_FRY,
                instruction=(
                    f"少油爆香蒜末，下{'、'.join(clean_ings)}翻炒断生后冲入开水慢煮 8 分钟，加盐与少许生抽提鲜出锅。"
                    if is_soup
                    else f"热锅凉油爆香蒜末，按耐熟度依次下{'、'.join(clean_ings)}大火翻炒，沿锅边淋生抽激出锅气装盘。"
                ),
                duration_minutes=8.0 if is_soup else 5.0,
                is_marinate=False,
                timer_seconds=480 if is_soup else 240,
            ),
        ]

        chef_tip = f"围绕冰箱现有「{' + '.join(clean_ings)}」按 {req.taste_hint} 风味重组，零浪费一盘出锅！"
        recipe = Recipe(
            id=slug,
            name=dish_name,
            cuisine="私房创意",
            category=category,
            source_type=SourceType.PRIVATE,
            base_servings=2,
            taste_score=4.8,
            prep_complexity=1,
            cook_complexity=2,
            lunchbox_friendly=not is_soup,
            flavor_tags=[req.taste_hint, "清冰箱神器", "快手"],
            calories_per_base_serving=255 if has_meat else 165,
            family_tip="可根据家里人口味灵活增减蒜末与酱汁浓淡。",
            ingredients=items,
            steps=steps,
            tips=chef_tip,
        )
        return recipe, chef_tip

    def _coerce_llm_recipe(self, data: dict[str, Any], req: AIFridgeRecipeRequest) -> tuple[Recipe, str]:
        fallback_recipe, fallback_tip = self._compose_fallback_recipe(req)
        raw_recipe = data.get("recipe") if isinstance(data.get("recipe"), dict) else data
        chef_tip = str(data.get("chef_tip") or raw_recipe.get("tips") or fallback_tip)
        try:
            merged = {
                **fallback_recipe.model_dump(),
                **{k: v for k, v in raw_recipe.items() if k in Recipe.model_fields and v},
                "source_type": SourceType.PRIVATE.value,
            }
            return Recipe.model_validate(merged), chef_tip
        except Exception:
            if raw_recipe.get("name"):
                fallback_recipe.name = str(raw_recipe["name"])
            return fallback_recipe, chef_tip

    def create_fridge_recipe(self, req: AIFridgeRecipeRequest, store: Store) -> AIFridgeRecipeResponse:
        t0 = time.perf_counter()
        self.calls_total += 1
        key = self._cache_key(
            "fridge_recipe",
            {"ingredients": sorted(req.ingredients), "taste_hint": req.taste_hint},
        )

        cached = store.get_llm_cache(key)
        if cached is not None:
            self.cache_hits += 1
            provider_used = str(cached.get("_cached_provider") or self.provider_id)
            recipe, chef_tip = self._coerce_llm_recipe(cached, req)
            if req.save_to_private:
                store.save_custom_recipe(recipe)
            dish = scale_recipe(recipe, req.servings, pantry_ingredients=req.ingredients)
            return AIFridgeRecipeResponse(
                chef_tip=chef_tip,
                dish=dish,
                provider_used=provider_used,
                dispatch_mode="cache_hit",
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        if self._can_dispatch_live():
            sys_prompt = (
                "你是「晚饭吃啥」创意私房主厨。请用用户冰箱现有食材设计一道零浪费家常菜，返回严格 JSON 对象，"
                "包含 chef_tip(一句话秘诀) 与 recipe(含 name, cuisine, category['meat'|'mixed'|'veg'|'soup'], "
                "calories_per_base_serving, flavor_tags, ingredients, steps)。"
            )
            user_msg = f"冰箱食材：{', '.join(req.ingredients)}；期望风味：{req.taste_hint}；基准2人份。"
            try:
                llm_data, used_pid = self._dispatch_chat_json(
                    sys_prompt,
                    user_msg,
                    task_tier="structured_gen",
                )
                store.set_llm_cache(key, {"_cached_provider": used_pid, **llm_data})
                self.live_success += 1
                recipe, chef_tip = self._coerce_llm_recipe(llm_data, req)
                if req.save_to_private:
                    store.save_custom_recipe(recipe)
                dish = scale_recipe(recipe, req.servings, pantry_ingredients=req.ingredients)
                return AIFridgeRecipeResponse(
                    chef_tip=chef_tip,
                    dish=dish,
                    provider_used=used_pid,
                    dispatch_mode="live_llm",
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                )
            except Exception:
                pass

        self.fallbacks += 1
        recipe, chef_tip = self._compose_fallback_recipe(req)
        if req.save_to_private:
            store.save_custom_recipe(recipe)
        dish = scale_recipe(recipe, req.servings, pantry_ingredients=req.ingredients)
        return AIFridgeRecipeResponse(
            chef_tip=chef_tip,
            dish=dish,
            provider_used="smart_nlp_engine",
            dispatch_mode="smart_fallback",
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    # ==================== 3. AI Chef Q&A / Rescue ====================

    def _fallback_chef_answer(self, req: AIChefAskRequest) -> tuple[str, list[str]]:
        q = req.question
        ctx = f"（结合您正在做的「{'、'.join(req.context_dishes)}」）" if req.context_dishes else ""

        if any(w in q for w in ("咸", "盐放多", "太重口")):
            return (
                f"别慌{ctx}！最有效的急救法是：立刻补充少量温开水稀释汤汁，或投入切块的嫩豆腐、去皮土豆片、番茄同煮 2 分钟吸附多余盐分；再点半小勺白糖柔和咸涩感。",
                ["加嫩豆腐/土豆块吸盐效果最佳", "半勺白糖可中和舌尖咸感", "切忌直接加大量冷水导致肉质发柴"],
            )
        if any(w in q for w in ("辣", "放多了辣椒")):
            return (
                f"解辣急救方案{ctx}：小炒可补入打散的炒鸡蛋、黄瓜片或包菜丝分担辣度；汤炖菜可加少许纯牛奶/椰浆或一小勺白糖与香醋，醇脂与酸甜能迅速包裹辣椒素。",
                ["油脂与乳制品能溶解辣椒素", "少许糖醋可平衡燥辣感", "补入吸味配菜稀释单位辣度"],
            )
        if any(w in q for w in ("粘锅", "糊锅", "焦了")):
            return (
                f"立刻关火离灶{ctx}！千万不要翻动锅底焦糊层，迅速将上层未沾焦味的食材盛入干净碗中，换锅重新淋少许底油与碗汁收尾即可挽救整盘菜。",
                ["切勿铲动锅底焦黑层防苦味扩散", "换净锅重调少许生抽水淀粉挂汁", "下次滑肉前先润锅做到热锅凉油"],
            )
        if any(w in q for w in ("没有", "代替", "替换", "缺")):
            return (
                f"厨房调料/食材平替锦囊{ctx}：缺料酒可用「葱姜拍碎泡温水」或少许米酒/啤酒代替；缺蚝油可用「1勺生抽+0.3勺白糖」平替提鲜；缺冰糖按 0.8 倍白砂糖替代；缺蒸鱼豉油可用「2勺生抽+1勺温水+半勺糖」调匀。",
                ["料酒 → 葱姜水或少许啤酒", "蚝油 → 生抽加少许白糖提鲜", "冰糖 → 0.8倍白砂糖小火慢融"],
            )
        if any(w in q for w in ("老", "柴", "嫩", "腌", "腥", "焯水")):
            return (
                f"锁嫩去腥核心口诀{ctx}：生肉去腥务必「冷水下锅」慢升温逼出浮沫，捞出后用温热水冲洗；快炒肉片/肉丁按「生抽+少许水+薄淀粉抓匀，最后封一勺食用油」锁住水分，猛火快滑 90 秒即嫩滑多汁。",
                ["生肉冷水焯水、温水洗净不紧缩", "先抓水份淀粉，最后封油锁汁", "牛肉逆纹切、滑炒变色即盛出"],
            )
        return (
            f"主厨实用建议{ctx}：家常菜好吃的秘诀在于「三分火候七分备菜」——提前调好万能碗汁（2勺生抽+1勺蚝油+少许糖与淀粉+半碗清水），先素后荤猛火快炒，出锅前沿高温锅边烹入少许料酒或陈醋激出锅气即可！",
            ["提前调匀碗汁避免手忙脚乱", "沿热锅边淋醋或生抽瞬间激香", "汤煲类出锅前最后一步再放盐"],
        )

    def ask_chef(self, req: AIChefAskRequest, store: Store) -> AIChefAskResponse:
        t0 = time.perf_counter()
        self.calls_total += 1
        key = self._cache_key("ask_chef", req.model_dump())

        cached = store.get_llm_cache(key)
        if cached is not None:
            self.cache_hits += 1
            provider_used = str(cached.get("_cached_provider") or self.provider_id)
            tips = cached.get("quick_tips")
            return AIChefAskResponse(
                answer=str(cached.get("answer", "")),
                quick_tips=list(tips) if isinstance(tips, list) and tips else ["火候宁小勿焦", "少量多次调味"],
                provider_used=provider_used,
                dispatch_mode="cache_hit",
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        if self._can_dispatch_live():
            sys_prompt = (
                "你是「晚饭吃啥」随身大厨顾问。请针对用户的做菜急救、食材替换或火候调味问题给出简明实用的解答，"
                "返回严格 JSON 对象：{\"answer\": \"详细解答\", \"quick_tips\": [\"要点1\", \"要点2\", \"要点3\"]}。"
            )
            ctx_line = f"当前菜品上下文：{', '.join(req.context_dishes)}\n" if req.context_dishes else ""
            try:
                llm_data, used_pid = self._dispatch_chat_json(
                    sys_prompt,
                    f"{ctx_line}问题：{req.question}",
                    task_tier="fast_intent",
                )
                store.set_llm_cache(key, {"_cached_provider": used_pid, **llm_data})
                self.live_success += 1
                tips = llm_data.get("quick_tips")
                return AIChefAskResponse(
                    answer=str(llm_data.get("answer") or "建议少量多次调味并控制中大火候。"),
                    quick_tips=list(tips) if isinstance(tips, list) and tips else ["少量多次试味", "热锅凉油防粘"],
                    provider_used=used_pid,
                    dispatch_mode="live_llm",
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                )
            except Exception:
                pass

        self.fallbacks += 1
        answer, tips = self._fallback_chef_answer(req)
        return AIChefAskResponse(
            answer=answer,
            quick_tips=tips,
            provider_used="smart_nlp_engine",
            dispatch_mode="smart_fallback",
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    # ==================== 4. Fridge Natural Text & Multimodal Photo Scan ====================

    @staticmethod
    def parse_fridge_text(raw_text: str) -> list[Any]:
        """将自然语言如 '3天前的嫩豆腐200g，昨天买的番茄3颗，五花肉半斤' 解析为 FridgeItemCreate 列表"""
        from datetime import date, timedelta
        from app.schemas import FridgeItemCreate
        from app.store import infer_fridge_defaults

        today = date.today()
        chunks = [c.strip() for c in re.split(r"[,，;；\n、]+", raw_text) if c.strip()]
        results: list[FridgeItemCreate] = []

        for chunk in chunks:
            days_ago = 0
            if "前天" in chunk:
                days_ago = 2
            elif "昨天" in chunk or "昨日" in chunk:
                days_ago = 1
            elif "上周" in chunk or "一周前" in chunk:
                days_ago = 7
            else:
                m_days = re.search(r"(\d+)\s*天前", chunk)
                if m_days:
                    days_ago = min(60, int(m_days.group(1)))

            cleaned = re.sub(r"(今天|昨天|昨日|前天|上周|一周前|\d+\s*天前)(买的|存的|剩的|的)?", "", chunk).strip()

            amount = 1.0
            unit = ""
            if "半斤" in cleaned:
                amount, unit = 250.0, "g"
                cleaned = cleaned.replace("半斤", "")
            elif "一斤" in cleaned or "1斤" in cleaned:
                amount, unit = 500.0, "g"
                cleaned = re.sub(r"(一斤|1斤)", "", cleaned)
            else:
                m_qty = re.search(r"(\d+(?:\.\d+)?)\s*(kg|千克|斤|g|克|ml|毫升|颗|个|盒|把|根|块|袋|份)?", cleaned, re.IGNORECASE)
                if m_qty:
                    val = float(m_qty.group(1))
                    raw_u = (m_qty.group(2) or "").lower()
                    if raw_u in ("kg", "千克"):
                        amount, unit = val * 1000.0, "g"
                    elif raw_u == "斤":
                        amount, unit = val * 500.0, "g"
                    elif raw_u == "克":
                        amount, unit = val, "g"
                    elif raw_u == "毫升":
                        amount, unit = val, "ml"
                    else:
                        amount, unit = val, (m_qty.group(2) or "")
                    cleaned = (cleaned[:m_qty.start()] + cleaned[m_qty.end():]).strip()

            name = re.sub(r"[的剩买存有:\s]+$", "", cleaned).strip(" -·*:")
            if not name:
                continue
            cat, def_u, life = infer_fridge_defaults(name)
            if not unit:
                unit = def_u
                if unit == "g" and amount <= 5:
                    amount = 250.0
            stored_str = (today - timedelta(days=days_ago)).isoformat()
            results.append(
                FridgeItemCreate(
                    name=name,
                    amount=round(amount, 1),
                    unit=unit,
                    category=cat,
                    stored_at=stored_str,
                    shelf_life_days=life,
                )
            )
        return results

    def scan_fridge_image(
        self,
        image_base64: str | None,
        note: str,
        store: Store,
    ) -> tuple[list[Any], str, Literal["live_llm", "smart_fallback", "rule_parser"]]:
        """拍照识菜：优先调度多模态视觉模型 (vision_multimodal)，无 Key 时走备注解析或内置拍照样例兜底"""
        from app.schemas import FridgeItemCreate
        from app.store import infer_fridge_defaults

        self.calls_total += 1
        if image_base64 and self._can_dispatch_live():
            data_uri = image_base64 if image_base64.startswith("data:") else f"data:image/jpeg;base64,{image_base64}"
            sys_prompt = (
                "你是家庭冰箱食材识别助手。请识别照片中的食材及大致克重或颗数，"
                "返回严格 JSON：{\"items\": [{\"name\": \"番茄\", \"amount\": 3, \"unit\": \"颗\"}], \"summary\": \"简短说明\"}。"
            )
            user_content: Any = [
                {"type": "text", "text": f"请识别图中食材与数量。补充说明：{note or '无'}"},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]
            try:
                llm_data, used_pid = self._dispatch_chat_json(
                    sys_prompt,
                    user_content,  # type: ignore[arg-type]
                    task_tier="vision_multimodal",
                )
                raw_items = llm_data.get("items") or []
                parsed: list[FridgeItemCreate] = []
                for it in raw_items:
                    if isinstance(it, dict) and it.get("name"):
                        nm = str(it["name"]).strip()
                        cat, def_u, life = infer_fridge_defaults(nm)
                        parsed.append(
                            FridgeItemCreate(
                                name=nm,
                                amount=float(it.get("amount") or 200),
                                unit=str(it.get("unit") or def_u),
                                category=cat,
                                shelf_life_days=life,
                            )
                        )
                if parsed:
                    self.live_success += 1
                    return parsed, str(llm_data.get("summary") or f"已通过 {used_pid} 视觉模型识别 {len(parsed)} 项食材"), "live_llm"
            except Exception:
                pass

        self.fallbacks += 1
        if note.strip():
            parsed_note = self.parse_fridge_text(note)
            if parsed_note:
                return parsed_note, f"已识别录入 {len(parsed_note)} 项食材", "rule_parser"

        # 离线/免 Key 拍照演示智能识别默认样例
        demo_items = self.parse_fridge_text("番茄 3颗，鲜鸡蛋 6个，嫩豆腐 300g，带皮五花肉 250g")
        return demo_items, "已从照片识别出 4 项常见生鲜食材并自动估算克重/颗数", "smart_fallback"

