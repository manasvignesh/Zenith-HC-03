import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import App from "./App";
import { SimpleBars } from "./components/SimpleBars";
import { AnatomyFocusViewer, resolveAnatomyFocus } from "./components/AnatomyFocusViewer";
import { ConnectedCarePage } from "./pages/ConnectedCarePage";
import { isPathAllowedForRole, roleHomePath } from "./context/AuthContext";

describe("Lumera HC-03 Frontend Unit Tests", () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders Lumera Botanical Light landing page without staff role cards", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: /Predict readmission risk\. Focus every call\./i })).toBeInTheDocument();
    expect(screen.getAllByText(/LUM/i).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: /Workspace|Enter Lumera/i }).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Nurse Priya/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Enter Workbench as Role/i)).not.toBeInTheDocument();
  });

  it("renders SimpleBars with accessible list items and handles empty state", () => {
    const { rerender } = render(<SimpleBars items={[{ label: "Nurse outreach", value: 29 }]} />);
    expect(screen.getByText("Nurse outreach")).toBeInTheDocument();
    expect(screen.getByText("29")).toBeInTheDocument();

    rerender(<SimpleBars items={[]} />);
    expect(screen.getByText(/No records for selected cohort/i)).toBeInTheDocument();
  });

  it("renders ConnectedCarePage as Planned Integration without fabricated live readings", () => {
    render(<ConnectedCarePage />);
    expect(screen.getByText(/Planned Integration — Hardware Not Implemented Yet/i)).toBeInTheDocument();
    expect(screen.getByText(/Heart Rate/i)).toBeInTheDocument();
    expect(screen.getByText(/Blood Pressure/i)).toBeInTheDocument();
    expect(screen.getByText(/No Live Hardware Connected/i)).toBeInTheDocument();
  });

  it("enforces distinct role home paths and strict workspace isolation boundaries", () => {
    expect(roleHomePath("registration_officer")).toBe("/registration");
    expect(roleHomePath("nurse")).toBe("/call-list");
    expect(roleHomePath("pharmacist")).toBe("/care-journey");
    expect(roleHomePath("clinical_reviewer")).toBe("/agent-activity");
    expect(roleHomePath("admin")).toBe("/config");

    expect(isPathAllowedForRole("registration_officer", "/registration")).toBe(true);
    expect(isPathAllowedForRole("registration_officer", "/config")).toBe(false);
    expect(isPathAllowedForRole("registration_officer", "/call-list")).toBe(false);

    expect(isPathAllowedForRole("nurse", "/call-list")).toBe(true);
    expect(isPathAllowedForRole("nurse", "/recovery")).toBe(true);
    expect(isPathAllowedForRole("nurse", "/registration")).toBe(false);
    expect(isPathAllowedForRole("nurse", "/config")).toBe(false);

    expect(isPathAllowedForRole("admin", "/config")).toBe(true);
    expect(isPathAllowedForRole("admin", "/audit")).toBe(true);
  });

  it("maps ICD-10 diagnosis and surgical procedures to the correct human anatomy site", () => {
    expect(resolveAnatomyFocus({ dxCode: "T81.3", department: "Surgery", procedures: "Laparotomy" }).id).toBe("abdomen_surgical");
    expect(resolveAnatomyFocus({ dxCode: "I50.0", department: "Cardiology" }).id).toBe("cardiac");
    expect(resolveAnatomyFocus({ dxCode: "S72.0", department: "Orthopaedics" }).id).toBe("ortho_hip");

    render(
      <AnatomyFocusViewer
        dxCode="T81.3"
        department="Surgery"
        procedures="Emergency laparotomy"
        categoryCode="SURGICAL_OPERATION"
        categoryLabel="Operation / Surgical Care"
        riskScore={0.39}
        compact
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "2D body map" }));
    expect(screen.getByRole("img", { name: /Abdomen & Operative Site/i })).toBeInTheDocument();
    expect(screen.getByText(/Operative \/ High Attention/i)).toBeInTheDocument();
  });
});
