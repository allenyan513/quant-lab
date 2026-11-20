"""HTTP 服务（契约 K15）。启动：uvicorn quantlab.api.app:app

    app.py       装配：/v1、/health、旧控制台 /console；有 quantlab.api.internal（M6）时由它接管 /console 和 /api
    auth.py      令牌校验
    v1.py        网站读评级的 /v1
    console/     旧控制台（只读页面）
    internal/    M6 的内部接口和新界面（不归 M4）
"""
