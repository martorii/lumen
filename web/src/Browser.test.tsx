import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { Browser } from "./Browser";

afterEach(() => vi.unstubAllGlobals());

function stubFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        return { ok: false, status: 403, json: async () => ({ detail: "nope" }) };
      }
      const hit = Object.entries(routes).find(([prefix]) => url.startsWith(prefix));
      if (!hit) return { ok: false, status: 404, json: async () => ({ detail: "nope" }) };
      return { ok: true, status: 200, json: async () => hit[1] };
    }),
  );
}

test("lists roots and opens one", async () => {
  stubFetch({
    "/api/roots": [{ id: 1, path: "/data/docs", name: "docs" }],
    "/api/fs/list": [{ name: "a.txt", path: "/data/docs/a.txt", is_dir: false, size: 1, mtime: 0 }],
  });
  render(<Browser />);
  await userEvent.click(await screen.findByRole("button", { name: "docs" }));
  expect(await screen.findByRole("button", { name: "a.txt" })).toBeInTheDocument();
});

test("shows the server's error message", async () => {
  stubFetch({ "/api/roots": [] });
  render(<Browser />);
  await userEvent.type(await screen.findByLabelText(/Folder path/), "/etc");
  await userEvent.click(screen.getByRole("button", { name: "Add folder" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("nope");
});

test("opening a root starts a rescan and shows polled progress", async () => {
  let polls = 0;
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
      if (url === "/api/roots/1/rescan") return { ok: true, status: 202, json: async () => ({ started: true }) };
      if (url === "/api/index/status") {
        polls += 1;
        const base = { root_id: 1, files_total: 4, files_failed: 0, error: null, stale: false };
        return ok(
          polls < 3
            ? { ...base, state: "running", files_done: polls, current: "a.txt" }
            : { ...base, state: "done", files_done: 4, current: null },
        );
      }
      if (url.startsWith("/api/roots")) return ok([{ id: 1, path: "/data/docs", name: "docs" }]);
      return ok([]);
    }),
  );
  render(<Browser />);
  await userEvent.click(await screen.findByRole("button", { name: "docs" }));
  const bar = await screen.findByRole("progressbar", { name: "Indexing progress" });
  expect(bar).toHaveAttribute("max", "4");
  expect(await screen.findByText(/Index up to date \(4 files processed\)/)).toBeInTheDocument();
  expect(calls).toContain("POST /api/roots/1/rescan");
});

test("a failed rescan shows the reason and browsing still works", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
      if (init?.method === "POST") {
        return { ok: false, status: 502, json: async () => ({ detail: "model server is down" }) };
      }
      if (url.startsWith("/api/roots")) return ok([{ id: 1, path: "/data/docs", name: "docs" }]);
      return ok([{ name: "a.txt", path: "/data/docs/a.txt", is_dir: false, size: 1, mtime: 0 }]);
    }),
  );
  render(<Browser />);
  await userEvent.click(await screen.findByRole("button", { name: "docs" }));
  expect(await screen.findByTestId("index-error")).toHaveTextContent("model server is down");
  expect(await screen.findByRole("button", { name: "a.txt" })).toBeInTheDocument();
});
