import { useEffect, useState } from "react";
import { getPref, setPref, type Api, type SystemInfo } from "../api";
import { SuiteThemeNote, useSuiteTheme } from "@amy-workspaice/suite/theme";

type Theme = "dark" | "light" | "system";

function applyTheme(theme: Theme) {
  if (theme === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
}

export function SettingsView({ api, onSignOut }: { api: Api; onSignOut: () => void }) {
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [theme, setTheme] = useState<Theme>(((getPref("theme") as Theme) || "dark"));
  const suite = useSuiteTheme();

  useEffect(() => {
    api.system().then(setInfo).catch(() => {});
  }, [api]);

  return (
    <div className="page settings">
      <h1>Settings</h1>

      <section className="card setting">
        <h2>Amy</h2>
        <p className="muted small">
          Amy can find, read, fill in and calculate with your spreadsheets from chat ("total my expenses by month", "add a
          sheet comparing the three quotes"). Installed from the hub next to the AI Platform, Sheets connects by itself: it's
          listed under <strong>Connected apps</strong> in the AI Platform's Settings. Every change Amy makes is saved in the
          workbook's History, so you can undo it.
        </p>
        <p className="muted small">
          Any other MCP client can use Sheets too: the endpoint is <code>{location.origin}/mcp</code>, with Sheets' API key as a
          bearer token.
        </p>
      </section>

      <AiSettings api={api} />

      <section className="card setting">
        <h2>Appearance</h2>
        {suite ? (
          <SuiteThemeNote suite={suite} />
        ) : (
          <div className="segmented" role="group" aria-label="Theme">
            {(["dark", "light", "system"] as Theme[]).map((t) => (
              <button
                key={t}
                className={theme === t ? "active" : ""}
                onClick={() => {
                  setTheme(t);
                  setPref("theme", t);
                  applyTheme(t);
                }}
              >
                {t === "system" ? "Match system" : t[0].toUpperCase() + t.slice(1)}
              </button>
            ))}
          </div>
        )}
      </section>

      <section className="card setting">
        <h2>API key</h2>
        <p className="muted small">
          This browser remembers the key you signed in with. Scripts and other apps use the same key (see{" "}
          <code>/data/secrets/api_key</code>, or the hub's <strong>Copy API key</strong>).
        </p>
        <div>
          <button className="secondary" onClick={onSignOut}>
            Sign out of this browser
          </button>
        </div>
      </section>

      <section className="card setting">
        <h2>About</h2>
        <p className="muted small">
          Amy-WorkspAIce Sheets {info ? `v${info.version}` : ""}
          {info && ` · deleted workbooks are kept ${info.trash_days} days`}
        </p>
      </section>
    </div>
  );
}

/** Which AI Platform model the grid's AI features use. */
function AiSettings({ api }: { api: Api }) {
  const [settings, setSettings] = useState<{
    ai_model: string | null;
    ai: boolean;
    suite_default?: { model: string | null; name: string | null } | null;
  } | null>(null);
  const [models, setModels] = useState<{ id: string }[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    api.settings().then(setSettings).catch(() => {});
    api.aiModels().then(setModels).catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [api]);
  if (!settings) return null;
  return (
    <section className="card setting">
      <h2>AI in the grid</h2>
      {!settings.ai ? (
        <p className="muted small">
          Not connected. Installed from the hub next to the AI Platform, Sheets is connected for you; otherwise set AMY_AI_URL and AMY_AI_KEY.
        </p>
      ) : (
        <>
          <p className="muted small">Ask about your data, explain formulas and fill columns from an instruction (the AI button above the grid).</p>
          <label className="field">
            <span className="field-label">Model</span>
            <select
              value={settings.ai_model ?? ""}
              onChange={async (e) => setSettings(await api.saveSettings({ ai_model: e.target.value || null }))}
            >
              <option value="">
                {settings.suite_default
                  ? `Suite default (${settings.suite_default.name ?? settings.suite_default.model ?? "none installed"})`
                  : "The first available model"}
              </option>
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.id}
                </option>
              ))}
            </select>
          </label>
          <p className="muted small">The suite default is the chat model chosen once in the AI Platform's Settings, for every app.</p>
          {error && <p className="small warn">{error}</p>}
        </>
      )}
    </section>
  );
}
