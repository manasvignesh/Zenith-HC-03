import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { WorkspaceHelp } from "./WorkspaceHelp";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function openGuide(offline = false) {
  const navigate = vi.fn();
  render(<WorkspaceHelp offline={offline} onNavigate={navigate}
    destinations={[{ to: "/call-list", label: "Priority Call List" }]} />);
  fireEvent.click(screen.getByRole("button", { name: "Lumera guide" }));
  return navigate;
}

it("answers P1 offline and clears the conversation without a request", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  openGuide(true);
  fireEvent.change(screen.getByLabelText("Ask a question"), { target: { value: "P1" } });
  fireEvent.click(screen.getByLabelText("Send question"));
  expect(screen.getByText(/P1 means urgent/)).toBeTruthy();
  expect(screen.getByText(/Flagged P3 records still require clinician review/)).toBeTruthy();
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText("Clear conversation"));
  expect(screen.queryByText(/P1 means urgent/)).toBeNull();
});

it.each([
  ["How do I save a call remark?", "Save Remark & Follow-Up"],
  ["How do I export the call list PDF?", "1-Page Call List PDF"],
  ["How do I upload a PDF?", "resolve validation issues"],
])("matches the offline workflow for %s", (question, action) => {
  openGuide(true);
  fireEvent.change(screen.getByLabelText("Ask a question"), { target: { value: question } });
  fireEvent.click(screen.getByLabelText("Send question"));
  expect(screen.getByRole("log").textContent).toContain(action);
});

it("offers a permitted destination from the API answer", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    answer: "Check your weekly assignments.",
    sources: [{ id: "worklist", title: "Weekly list", excerpt: "Use the week selector." }],
  })));
  const navigate = openGuide();
  fireEvent.click(screen.getByText(/What do P1/));
  fireEvent.click(await screen.findByText("Open Priority Call List"));
  expect(navigate).toHaveBeenCalledWith("/call-list");
});

it("recovers from a network failure and keeps restricted destinations hidden", async () => {
  const request = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(Response.json({
    answer: "Check your draft.", sources: [{ id: "intake", title: "Intake", excerpt: "Review the fields." }],
  }));
  vi.stubGlobal("fetch", request);
  openGuide();
  fireEvent.click(screen.getByText("How do I upload a PDF?"));
  expect(await screen.findByText(/Showing offline help/)).toBeTruthy();
  fireEvent.click(screen.getByText("Retry"));
  expect(await screen.findByText("Check your draft.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Open Registration/ })).toBeNull();
});
