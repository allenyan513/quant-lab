/** A source file with syntax colours (prism-react-renderer, 2026-12-01: Python and JSON on a strategy's Code tab), in the same frame as
 * CodeLines (.cx-code: line numbers, scrolls by itself). Colours are Terminal tokens only, each at least 4.5:1 on the code background.
 * Other files (logs, plain text) stay in CodeLines. */
import { Highlight, type PrismTheme } from "prism-react-renderer";
import { CodeLines } from "./console";

export const THEME: PrismTheme = {
  plain: { color: "var(--text)", backgroundColor: "var(--panel-2)" },
  styles: [
    { types: ["comment"], style: { color: "var(--muted)", fontStyle: "italic" } },
    { types: ["keyword", "operator-word"], style: { color: "var(--series-4)" } },
    { types: ["string", "triple-quoted-string", "string-interpolation", "char"], style: { color: "var(--up)" } },
    { types: ["number", "boolean", "null"], style: { color: "var(--down)" } },
    { types: ["function", "class-name", "property"], style: { color: "var(--accent-ink)" } },
    { types: ["builtin"], style: { color: "var(--accent-ink)" } },
    { types: ["decorator", "annotation"], style: { color: "var(--warn)" } },
    { types: ["punctuation", "operator"], style: { color: "var(--text-2)" } },
  ],
};

const LANGUAGE: Record<string, string> = { py: "python", json: "json" };

/** The language Prism should use for a file name; null for files shown as plain text. */
export const languageOf = (file: string) => LANGUAGE[file.split(".").pop() ?? ""] ?? null;

export function CodeView({ file, code }: { file: string; code: string }) {
  const language = languageOf(file);
  if (!language) return <CodeLines lines={code.split("\n")} />;
  return (
    <Highlight code={code.replace(/\n$/, "")} language={language} theme={THEME}>
      {({ tokens, getTokenProps }) => (
        <div className="cx-code">
          <table>
            <tbody>
              {tokens.map((line, i) => (
                <tr key={i}>
                  <td className="cx-ln">{i + 1}</td>
                  <td>
                    {line.map((token, k) => (
                      <span key={k} {...getTokenProps({ token })} />
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Highlight>
  );
}
