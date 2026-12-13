import { render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

afterEach(() => vi.unstubAllGlobals());

function stubFetch(health: { ok: boolean; status?: number; body?: unknown }) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/api/health") {
        return { ok: health.ok, status: health.status ?? 200, json: async () => health.body };
      }
      return { ok: true, status: 200, json: async () => [] }; // /api/roots and the rest
    }),
  );
}

test("shows ok when the health endpoint answers ok", async () => {
  stubFetch({ ok: true, body: { status: "ok" } });
  render(<App />);
  expect(await screen.findByTestId("health")).toHaveTextContent("ok");
  expect(await screen.findByLabelText(/Folder path/)).toBeInTheDocument();
});

test("shows error when the health endpoint fails", async () => {
  stubFetch({ ok: false, status: 401 });
  render(<App />);
  expect(await screen.findByText("error")).toBeInTheDocument();
  expect(screen.queryByLabelText(/Folder path/)).not.toBeInTheDocument();
});
