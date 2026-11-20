import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { post } from "../api/client";

export default function Login() {
  const [params] = useSearchParams();
  const [token, setToken] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await post("/login", { token });
      const next = params.get("next");
      location.assign(next && next.startsWith("/console") ? next : "/console");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };
  return (
    <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", padding: 16 }}>
      <form className="panel stack" style={{ width: 360 }} onSubmit={submit}>
        <h1>quant·lab 后台</h1>
        <label className="field">
          令牌（QCLAB_API_TOKEN）
          <input type="password" value={token} onChange={(e) => setToken(e.target.value)} autoFocus autoComplete="current-password" />
        </label>
        {error && <div className="alert block">{error}</div>}
        <button className="primary" disabled={busy || !token}>
          {busy ? "登录中…" : "登录"}
        </button>
        <div className="meta">登录状态保留 30 天。</div>
      </form>
    </div>
  );
}
