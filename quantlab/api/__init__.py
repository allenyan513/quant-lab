"""HTTP 服务。启动：uvicorn quantlab.api.app:app

    app.py       装配：/v1、/tasks、/health，再挂 internal 的 /api 和 /console
    auth.py      令牌校验（/v1、/tasks）
    v1.py        网站读评级的 /v1
    internal/    后台的接口和页面
"""
