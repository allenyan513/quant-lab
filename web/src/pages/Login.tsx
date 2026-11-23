import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { get, setToken } from "../api/client";
import { Button, fieldStyle } from "../components/console";
import { Field } from "../design/tool-ui";
import { Panel, PanelFoot, PanelHead, Pill } from "../design/ui";

/** 填令牌：就是 QCLAB_API_TOKEN（和网站、GitHub 用的同一把）。存在这个浏览器里，填一次就行。 */
export default function Login() {
  const [params] = useSearchParams();
  const [token, setValue] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    setToken(token.trim());
    try {
      await get("/products"); // 试一下这把令牌对不对
      const next = params.get("next");
      location.assign(next && next.startsWith("/console") ? next : "/console");
    } catch (err) {
      setToken(null);
      setError((err as Error).message);
      setBusy(false);
    }
  };
  return (
    <div className="cx-login">
      <form onSubmit={submit}>
        <Panel flush>
          <PanelHead title="打开后台" note="令牌存在这个浏览器里" />
          <div className="cx-dialog-body">
            <Field label="令牌（QCLAB_API_TOKEN）">
              <input type="password" value={token} onChange={(e) => setValue(e.target.value)} autoFocus autoComplete="current-password" style={fieldStyle} />
            </Field>
            {error && (
              <div className="cx-inline">
                <Pill tone="down">令牌不对</Pill>
                <span className="c-down">{error}</span>
              </div>
            )}
          </div>
          <PanelFoot>
            <span />
            <Button kind="primary" type="submit" disabled={busy || !token.trim()}>
              {busy ? "检查中…" : "进入"}
            </Button>
          </PanelFoot>
        </Panel>
      </form>
    </div>
  );
}
