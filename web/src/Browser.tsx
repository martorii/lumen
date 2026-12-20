import { useCallback, useEffect, useState } from "react";
import { api, type Entry, type IndexStatus, type Root } from "./api";

const POLL_MS = 500;

export function Browser() {
  const [roots, setRoots] = useState<Root[]>([]);
  const [rootPath, setRootPath] = useState("");
  const [current, setCurrent] = useState<string | null>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [selected, setSelected] = useState<Entry | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [index, setIndex] = useState<IndexStatus | null>(null);
  const [indexError, setIndexError] = useState<string | null>(null);

  const fail = (e: unknown) => setError(e instanceof Error ? e.message : String(e));

  const loadRoots = useCallback(() => api.roots().then(setRoots).catch(fail), []);
  useEffect(() => void loadRoots(), [loadRoots]);

  const indexing = index?.state === "running";
  useEffect(() => {
    if (!indexing) return;
    const timer = setInterval(() => {
      api
        .indexStatus()
        .then(setIndex)
        .catch((e) => setIndexError(e instanceof Error ? e.message : String(e)));
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [indexing]);

  // Runs when a root is opened and on the Rescan button. A rescan that is already running is fine.
  const rescan = (root: Root) => {
    setIndexError(null);
    api
      .rescan(root.id)
      .catch((e) => {
        if (!(e instanceof Error) || !/already running/.test(e.message)) throw e;
      })
      .then(() => api.indexStatus())
      .then(setIndex)
      .catch((e) => setIndexError(e instanceof Error ? e.message : String(e)));
  };

  const openRoot = (root: Root) => {
    go(root.path);
    rescan(root);
  };

  const go = (path: string) => {
    setSelected(null);
    setPreview(null);
    api
      .list(path)
      .then((list) => {
        setCurrent(path);
        setEntries(list);
        setError(null);
      })
      .catch(fail);
  };

  const addRoot = (e: React.FormEvent) => {
    e.preventDefault();
    api
      .addRoot(rootPath.trim())
      .then(() => {
        setRootPath("");
        setError(null);
        return loadRoots();
      })
      .catch(fail);
  };

  const removeRoot = (root: Root) => {
    api
      .removeRoot(root.id)
      .then(() => {
        if (current?.startsWith(root.path)) {
          setCurrent(null);
          setEntries([]);
        }
        return loadRoots();
      })
      .catch(fail);
  };

  const select = (entry: Entry) => {
    if (entry.is_dir) return go(entry.path);
    setSelected(entry);
    setPreview(null);
    api
      .text(entry.path)
      .then((r) => setPreview(r.text))
      .catch((e) => setPreview(`(no preview: ${e instanceof Error ? e.message : e})`));
  };

  const parent = current ? current.slice(0, current.lastIndexOf("/")) || "/" : null;
  const atRoot = roots.some((r) => r.path === current);

  return (
    <section>
      <form onSubmit={addRoot}>
        <label>
          Folder path{" "}
          <input value={rootPath} onChange={(e) => setRootPath(e.target.value)} size={50} />
        </label>{" "}
        <button type="submit">Add folder</button>
      </form>
      {error && <p role="alert">{error}</p>}

      <IndexProgress status={index} error={indexError} />

      <h2>Roots</h2>
      <ul aria-label="Roots">
        {roots.map((root) => (
          <li key={root.id}>
            <button onClick={() => openRoot(root)}>{root.name}</button>{" "}
            <small>{root.path}</small>{" "}
            <button onClick={() => rescan(root)} disabled={indexing} aria-label={`Rescan ${root.name}`}>
              Rescan
            </button>{" "}
            <button onClick={() => removeRoot(root)} aria-label={`Remove ${root.name}`}>
              Remove
            </button>
          </li>
        ))}
      </ul>

      {current && (
        <>
          <h2>{current}</h2>
          {!atRoot && parent && <button onClick={() => go(parent)}>Up</button>}
          <ul aria-label="Files">
            {entries.map((entry) => (
              <li key={entry.path}>
                <button onClick={() => select(entry)}>
                  {entry.is_dir ? `${entry.name}/` : entry.name}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {selected && (
        <>
          <h3>{selected.name}</h3>
          <button onClick={() => api.open(selected.path).catch(fail)}>Open</button>{" "}
          <button onClick={() => api.reveal(selected.path).catch(fail)}>Reveal in Finder</button>
          <pre data-testid="preview">{preview ?? "loading…"}</pre>
        </>
      )}
    </section>
  );
}

function IndexProgress({ status, error }: { status: IndexStatus | null; error: string | null }) {
  const message = error ?? (status?.state === "error" ? status.error : null);
  if (message) return <p data-testid="index-error">Indexing failed: {message}</p>;
  if (!status || status.state === "idle") return null;
  const { files_done: done, files_total: total } = status;
  if (status.state === "running") {
    return (
      <p role="status">
        <progress aria-label="Indexing progress" value={done} max={Math.max(total, 1)} />{" "}
        Indexing {done}/{total}
        {status.current ? `: ${status.current}` : ""}
      </p>
    );
  }
  const failed = status.files_failed ? `, ${status.files_failed} could not be read` : "";
  return <p role="status">Index up to date ({total} files processed{failed}).</p>;
}
