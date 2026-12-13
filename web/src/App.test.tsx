import { render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

afterEach(() => vi.unstubAllGlobals());

test("shows ok when the health endpoint answers ok", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => ({ status: "ok" }) }));
  render(<App />);
  expect(await screen.findByText("ok")).toBeInTheDocument();
});

test("shows error when the health endpoint fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 401 }));
  render(<App />);
  expect(await screen.findByText("error")).toBeInTheDocument();
});
