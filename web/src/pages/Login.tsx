import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { post } from "../api/client";
import { Button, fieldStyle } from "../components/console";
import { Field } from "../design/tool-ui";
import { Panel, PanelFoot, PanelHead, Pill } from "../design/ui";

export default function Login() {
  const [params] = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await post("/login", { email, password });
      const next = params.get("next");
      location.assign(next && next.startsWith("/console") ? next : "/console");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };
  return (
    <div className="cx-login">
      <form onSubmit={submit}>
        <Panel flush>
          <PanelHead title="登录后台" note="登录状态保留 30 天" />
          <div className="cx-dialog-body">
            <Field label="邮箱">
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus autoComplete="username" style={fieldStyle} />
            </Field>
            <Field label="密码">
              <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" style={fieldStyle} />
            </Field>
            {error && (
              <div className="cx-inline">
                <Pill tone="down">没登录上</Pill>
                <span className="c-down">{error}</span>
              </div>
            )}
          </div>
          <PanelFoot>
            <span />
            <Button kind="primary" type="submit" disabled={busy || !email || !password}>
              {busy ? "登录中…" : "登录"}
            </Button>
          </PanelFoot>
        </Panel>
      </form>
    </div>
  );
}
