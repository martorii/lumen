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
