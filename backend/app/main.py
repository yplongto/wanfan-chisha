from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import router as v1_router

app = FastAPI(
    title="几人食光 (jiren-shiguang) 智能菜单与买菜清单 API",
    version="0.1.0",
    description="兼容 iOS/Android 微信小程序后端服务 — Phase 1 MVP (智能排菜 + 多菜统筹步骤 + 合规合并买菜清单)",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def inject_wechat_cloudrun_identity(request: Request, call_next):
    """
    自动兼容微信云托管 (WeChat CloudRun) 免鉴权注入请求头 `x-wx-openid`，
    本地开发模式下回退至 `dev_local_openid`，零侵入打通单人开发与云端生产。
    """
    request.state.openid = request.headers.get("x-wx-openid", "dev_local_openid")
    response = await call_next(request)
    response.headers["X-User-OpenID-Mode"] = "cloudrun" if "x-wx-openid" in request.headers else "local-dev"
    return response


@app.get("/health", tags=["System"])
def health_check(request: Request) -> dict[str, str]:
    return {"status": "ok", "service": "jiren-shiguang-backend", "openid": getattr(request.state, "openid", "")}


app.include_router(v1_router)
