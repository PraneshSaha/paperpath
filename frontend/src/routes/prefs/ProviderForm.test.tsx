import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Catalogue } from "../../lib/api";
import { ProviderForm, validate } from "./ProviderForm";

const catalogue: Catalogue = {
  api: [
    { id: "anthropic", installed: true, install_hint: null },
    { id: "xai", installed: true, install_hint: null },
    { id: "groq", installed: false, install_hint: 'uv add "pydantic-ai-slim[groq]"' },
  ],
  codex: { logged_in: true, mode: "apikey", usable: false, hint: "Run `codex login` and choose ChatGPT.", default_model: "gpt-5.6", cli: true },
  claude_code: { cli: true },
  terms: { warning: { claude_code: "needs approval", codex: "unverified" }, url: "https://example.invalid", subscription_kinds: ["claude_code", "codex"] },
  ollama: { reachable: true, models: [{ name: "qwen3:1.7b", size_gb: 1.4, family: "qwen3" }] },
  roles: ["default", "quiz"],
};

describe("validate", () => {
  it("requires provider, model and key for API providers", () => {
    const d = { kind: "api" as const, name: "A", provider: null, model: null, base_url: null };
    expect(validate(d, false)).toMatch(/provider/);
    expect(validate({ ...d, provider: "anthropic" }, false)).toMatch(/model/);
    expect(validate({ ...d, provider: "anthropic", model: "m" }, false)).toMatch(/API key/);
    expect(validate({ ...d, provider: "anthropic", model: "m" }, true)).toBeNull(); // editing keeps the stored key
    expect(validate({ ...d, provider: "anthropic", model: "m", api_key: "sk" }, false)).toBeNull();
  });
  it("requires a model for Ollama and a name for everything", () => {
    expect(validate({ kind: "ollama", name: "O", provider: null, model: null, base_url: null }, false)).toMatch(/Ollama model/);
    expect(validate({ kind: "claude_code", name: " ", provider: null, model: null, base_url: null }, false)).toMatch(/name/);
  });
});

describe("ProviderForm", () => {
  it("submits a generic API provider picked from the pydantic-ai catalogue", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<ProviderForm catalogue={catalogue} onSubmit={onSubmit} onCancel={() => {}} />);
    await user.selectOptions(screen.getByLabelText("Kind"), "api");
    const providerSel = screen.getByLabelText("Provider");
    expect(screen.getByRole("option", { name: /groq \(needs/ })).toBeDisabled();
    await user.selectOptions(providerSel, "xai");
    await user.type(screen.getByLabelText("Model"), "grok-4");
    await user.click(screen.getByRole("button", { name: "Add provider" }));
    expect(screen.getByRole("alert")).toHaveTextContent("API key is required");
    expect(onSubmit).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText("API key"), "xai-secret");
    await user.click(screen.getByRole("button", { name: "Add provider" }));
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "api", provider: "xai", name: "xai", model: "grok-4", api_key: "xai-secret" }),
    );
  });

  it("shows why Codex can't be used and prefills its model", async () => {
    const user = userEvent.setup();
    render(<ProviderForm catalogue={catalogue} onSubmit={vi.fn()} onCancel={() => {}} />);
    await user.selectOptions(screen.getByLabelText("Kind"), "codex");
    // the CLI isn't usable, so the catalogue's hint for fixing it is shown
    expect(screen.getByText(catalogue.codex.hint!, { exact: false })).toBeInTheDocument();
    expect(screen.getByLabelText("Model (optional)")).toHaveValue("gpt-5.6");
  });

  it("offers local Ollama models", async () => {
    const user = userEvent.setup();
    render(<ProviderForm catalogue={catalogue} onSubmit={vi.fn()} onCancel={() => {}} />);
    await user.selectOptions(screen.getByLabelText("Kind"), "ollama");
    const opts = [...document.querySelectorAll("datalist#ollama-models option")].map((o) => o.getAttribute("value"));
    expect(opts).toEqual(catalogue.ollama.models.map((m) => m.name));
    // the model input is wired to that list, so the models are offered as suggestions
    expect(screen.getByLabelText("Model")).toHaveAttribute("list", "ollama-models");
  });

  it("surfaces a server error from onSubmit", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockRejectedValue(new Error("an API key is required for kind=api"));
    render(<ProviderForm catalogue={catalogue} onSubmit={onSubmit} onCancel={() => {}} />);
    await user.selectOptions(screen.getByLabelText("Kind"), "claude_code");
    await user.click(screen.getByRole("button", { name: "Add provider" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("an API key is required");
  });

  it("defaults to an API key and warns on subscription logins, which can't be default", async () => {
    const user = userEvent.setup();
    render(<ProviderForm catalogue={catalogue} onSubmit={vi.fn()} onCancel={() => {}} />);
    expect(screen.getByLabelText("Kind")).toHaveValue("api");
    expect(screen.getByLabelText("Make this the default provider")).toBeInTheDocument();
    expect(screen.queryByRole("note")).toBeNull();
    for (const kind of ["claude_code", "codex"] as const) {
      await user.selectOptions(screen.getByLabelText("Kind"), kind);
      // the warning shown is the catalogue's terms text for this kind
      expect(screen.getByRole("note")).toHaveTextContent(catalogue.terms!.warning[kind]!);
      expect(screen.queryByLabelText("Make this the default provider")).toBeNull();
    }
  });

  it("editing: blank key keeps the stored one", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(
      <ProviderForm
        catalogue={catalogue}
        initial={{ id: "p1", kind: "api", provider: "anthropic", name: "Anthropic", model: "claude-sonnet-5-5", base_url: null, is_default: true, has_key: true }}
        onSubmit={onSubmit}
        onCancel={() => {}}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("api_key");
  });
});
