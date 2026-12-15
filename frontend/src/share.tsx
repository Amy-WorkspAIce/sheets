/**
 * Share a document: who owns it, who it's shared with, and (for the owner) changing that
 * (AMY-54). Talks to amy_common.sharing's routes: /api/shares/{id} and /api/people.
 * The same file is in Sheets and Slides (keep them the same).
 */
import { useCallback, useEffect, useState } from "react";
import { Icon } from "./icons";

type Role = "viewer" | "editor";
type Share = { username: string; role: Role };
type Info = { owner: string | null; role: string; can_share: boolean; shares: Share[] };
type Client = { raw(path: string, init?: RequestInit): Promise<Response> };

const label = (u: string) => (u === "*" ? "Everyone signed in" : u);
const json = async <T,>(r: Promise<Response>) => (await (await r).json()) as T;

/** "Share" on a document. Hidden when nobody signs in (just the app's key: nothing to share). */
export function ShareButton({ api, id, noun, appName, onError, onRole }: {
  api: Client;
  id: string;
  noun: string; // "workbook", "deck"
  appName: string; // "Sheets"
  onError: (e: unknown) => void;
  onRole?: (role: string) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="secondary" title={`Who can see this ${noun}`} onClick={() => setOpen(true)}>
        <Icon name="share" /> Share
      </button>
      {open && <ShareDialog api={api} id={id} noun={noun} appName={appName} onClose={() => setOpen(false)} onError={onError} onRole={onRole} />}
    </>
  );
}

function ShareDialog({ api, id, noun, appName, onClose, onError, onRole }: {
  api: Client;
  id: string;
  noun: string;
  appName: string;
  onClose: () => void;
  onError: (e: unknown) => void;
  onRole?: (role: string) => void;
}) {
  const [info, setInfo] = useState<Info | null>(null);
  const [people, setPeople] = useState<string[]>([]);
  const [who, setWho] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [giveTo, setGiveTo] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setInfo(await json<Info>(api.raw(`/api/shares/${id}`)));
    } catch (e) {
      onError(e);
      onClose();
    }
  }, [api, id, onError, onClose]);

  useEffect(() => {
    void load();
    json<{ username: string }[]>(api.raw("/api/people"))
      .then((u) => setPeople(u.map((x) => x.username)))
      .catch(() => {});
  }, [load, api]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  async function run(call: () => Promise<Response>) {
    setBusy(true);
    try {
      const out = (await (await call()).json()) as Info;
      setInfo(out);
      if (out.role) onRole?.(out.role);
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }
  const change = (username: string, r: Role | null) =>
    run(() =>
      r
        ? api.raw(`/api/shares/${id}`, { method: "PUT", body: JSON.stringify({ username, role: r }) })
        : api.raw(`/api/shares/${id}?username=${encodeURIComponent(username)}`, { method: "DELETE" }),
    );
  const give = (username: string) =>
    run(() => api.raw(`/api/shares/${id}/owner`, { method: "PUT", body: JSON.stringify({ username }) }));

  const taken = new Set([...(info?.shares.map((s) => s.username.toLowerCase()) ?? []), (info?.owner ?? "").toLowerCase()]);
  const choices = people.filter((p) => !taken.has(p.toLowerCase()));
  const everyone = info?.shares.find((s) => s.username === "*");
  const others = people.filter((p) => p.toLowerCase() !== (info?.owner ?? "").toLowerCase());

  return (
    <div className="dialog-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog share-dialog" role="dialog" aria-label="Share">
        <div className="share-head">
          <h2>Share {noun}</h2>
          <button className="link" aria-label="Close" onClick={onClose}>
            <Icon name="close" />
          </button>
        </div>
        <p className="muted small">People you add see this {noun} when they open {appName} with their own account.</p>
        {!info ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <ul className="share-list">
              <li>
                <span className="avatar">{(info.owner ?? "?").slice(0, 1).toUpperCase()}</span>
                <span className="share-name">{info.owner ?? "The install's owner"}</span>
                <span className="muted small">owner</span>
              </li>
              {info.shares
                .filter((s) => s.username !== "*")
                .map((s) => (
                  <li key={s.username}>
                    <span className="avatar">{s.username.slice(0, 1).toUpperCase()}</span>
                    <span className="share-name">{label(s.username)}</span>
                    {info.can_share ? (
                      <>
                        <select value={s.role} disabled={busy} aria-label={`${s.username}'s access`} onChange={(e) => void change(s.username, e.target.value as Role)}>
                          <option value="viewer">Viewer</option>
                          <option value="editor">Editor</option>
                        </select>
                        <button className="link small danger" disabled={busy} aria-label={`Stop sharing with ${s.username}`} title="Stop sharing" onClick={() => void change(s.username, null)}>
                          <Icon name="close" size={14} />
                        </button>
                      </>
                    ) : (
                      <span className="muted small">{s.role}</span>
                    )}
                  </li>
                ))}
            </ul>
            {info.can_share ? (
              <>
                <form
                  className="share-add"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const name = who.trim().replace(/^@/, "");
                    if (name) void change(name, role).then(() => setWho(""));
                  }}
                >
                  <input list="share-people" placeholder="Hub username" aria-label="Username" value={who} onChange={(e) => setWho(e.target.value)} />
                  <datalist id="share-people">
                    {choices.map((p) => (
                      <option key={p} value={p} />
                    ))}
                  </datalist>
                  <select value={role} aria-label="Access" onChange={(e) => setRole(e.target.value as Role)}>
                    <option value="viewer">Viewer</option>
                    <option value="editor">Editor</option>
                  </select>
                  <button className="primary" type="submit" disabled={busy || !who.trim()}>
                    Add
                  </button>
                </form>
                <p className="muted small">
                  Viewers can look; editors can also change it and move it to the trash. Only you can share it or delete it for good.
                  {choices.length === 0 && ` People appear here once they've opened ${appName}; you can also type a hub username.`}
                </p>
                <label className="share-everyone">
                  <input type="checkbox" checked={!!everyone} disabled={busy} onChange={() => void change("*", everyone ? null : "viewer")} />
                  <span>Everyone signed in</span>
                  {everyone && (
                    <select value={everyone.role} disabled={busy} aria-label="Everyone's access" onChange={(e) => void change("*", e.target.value as Role)}>
                      <option value="viewer">Viewer</option>
                      <option value="editor">Editor</option>
                    </select>
                  )}
                </label>
                {others.length > 0 && (
                  <form
                    className="share-add share-give"
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (giveTo) void give(giveTo);
                    }}
                  >
                    <select value={giveTo} aria-label="New owner" onChange={(e) => setGiveTo(e.target.value)}>
                      <option value="">Give it to…</option>
                      {others.map((p) => (
                        <option key={p} value={p}>
                          {p}
                        </option>
                      ))}
                    </select>
                    <button className="secondary" type="submit" disabled={busy || !giveTo}>
                      Make owner
                    </button>
                  </form>
                )}
              </>
            ) : (
              <p className="muted small">
                {everyone && `Everyone signed in can ${everyone.role === "editor" ? "edit" : "see"} it. `}
                You can {info.role === "viewer" ? "look at" : "change"} it. Only {info.owner ?? "its owner"} can share it.
              </p>
            )}
          </>
        )}
      </div>
    </div>
  );
}
