import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { NameInput, RenameButton, stemEnd } from "./inline-name";

describe("stemEnd", () => {
  it("selects the name before its last suffix, or all of a name without one", () => {
    expect(stemEnd("model.py")).toBe(5);
    expect(stemEnd("a.tar.gz")).toBe("a.tar".length);
    expect(stemEnd("Makefile")).toBe("Makefile".length);
    expect(stemEnd(".env")).toBe(".env".length); // a leading dot isn't a suffix
  });
});

describe("NameInput", () => {
  const setup = (onSave = vi.fn(() => Promise.resolve()), value = "untitled.ipynb") => {
    const onCancel = vi.fn();
    render(<NameInput value={value} label="New name" verb="rename" onSave={onSave} onCancel={onCancel} />);
    return { box: screen.getByRole("textbox", { name: "New name" }) as HTMLInputElement, onSave, onCancel };
  };

  it("opens focused with the name before the suffix selected", () => {
    const { box } = setup();
    expect(document.activeElement).toBe(box);
    expect([box.selectionStart, box.selectionEnd]).toEqual([0, "untitled".length]);
  });

  it("Enter saves the trimmed name; Esc cancels without saving", async () => {
    const { box, onSave, onCancel } = setup();
    fireEvent.change(box, { target: { value: "  explore  " } });
    await act(async () => fireEvent.keyDown(box, { key: "Enter" }));
    expect(onSave).toHaveBeenCalledWith("explore");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(onCancel).toHaveBeenCalled();
  });

  it("an unchanged or empty name cancels instead of saving", async () => {
    const { box, onSave, onCancel } = setup();
    await act(async () => fireEvent.keyDown(box, { key: "Enter" }));
    fireEvent.change(box, { target: { value: "   " } });
    await act(async () => fireEvent.blur(box));
    expect(onSave).not.toHaveBeenCalled();
    expect(onCancel).toHaveBeenCalledTimes(2);
  });

  it("leaving the box saves; a refusal shows under it and the box stays open", async () => {
    const { box, onSave } = setup(vi.fn(() => Promise.reject(new Error("“explore.ipynb” already exists."))));
    fireEvent.change(box, { target: { value: "explore" } });
    await act(async () => fireEvent.blur(box));
    expect(onSave).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alert").textContent).toMatch(/already exists/);
    expect(box.getAttribute("aria-invalid")).toBe("true");
    await act(async () => fireEvent.blur(box)); // not retried on every blur while the refusal shows
    expect(onSave).toHaveBeenCalledTimes(1);
    fireEvent.change(box, { target: { value: "explore-2" } });
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("RenameButton", () => {
  it("is disabled with the reason as its title", () => {
    render(<RenameButton label="Rename a.ipynb" onClick={() => undefined} disabled reason="Stop its kernel first" />);
    const b = screen.getByRole("button", { name: "Rename a.ipynb" }) as HTMLButtonElement;
    expect(b.disabled).toBe(true);
    expect(b.title).toBe("Stop its kernel first");
  });
});
