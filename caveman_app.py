#!/usr/bin/env python3
"""Caveman Concept Explainer.

Barebones caveman-themed GUI app. Enter an API key (OpenAI, Anthropic,
Gemini, or OpenRouter), type a concept, and get it explained step by step.
Toggle "Caveman mode" for broken simple English ("me Tarzan, you Jane").
Follow-up questions remember the last few turns. Key + provider are saved
to .caveman_config.json in the repo so you don't re-enter them.

No external dependencies: uses only the Python standard library (tkinter +
urllib).
"""

import json
import os
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import urllib.request
import urllib.error

CONFIG_FILE = ".caveman_config.json"
MAX_HISTORY = 6  # turns to keep for follow-up memory

PROVIDERS = {
    "OpenAI": {
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer",
        "style": "openai",
    },
    "Anthropic": {
        "endpoint": "https://api.anthropic.com/v1/messages",
        "auth_header": "x-api-key",
        "auth_prefix": "",
        "style": "anthropic",
    },
    "Gemini": {
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash-latest:generateContent",
        "auth_header": None,  # key passed in URL query
        "auth_prefix": "",
        "style": "gemini",
    },
    "OpenRouter": {
        "endpoint": "https://openrouter.ai/api/v1/chat/completions",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer",
        "style": "openai",
    },
}

# Suggested models per provider. The combobox is editable, so you can type any
# model id your provider accepts (helpful when older ones retire).
MODELS = {
    "OpenAI": ["gpt-4o-mini", "gpt-4o", "gpt-4-turbo", "gpt-3.5-turbo"],
    "Anthropic": [
        "claude-sonnet-4-20250514",
        "claude-opus-4-20250514",
        "claude-haiku-3-5-20241022",
        "claude-3-sonnet-20240229",
    ],
    "Gemini": ["gemini-1.5-flash", "gemini-1.5-pro", "gemini-2.0-flash", "gemini-2.0-flash-lite"],
    "OpenRouter": ["openrouter/auto", "openrouter/auto:free"],
}


def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def save_config(config):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
    except OSError as exc:
        messagebox.showwarning("Save warning", f"Could not save config: {exc}")


class CavemanApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Caveman Concept Explainer")
        self.root.geometry("720x580")

        self.config = load_config()
        self.history = []  # list of {"role": ..., "content": ...}

        self._build_ui()
        self._refresh_models()
        self._load_saved()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        # --- top: provider + api key ---
        top = ttk.Frame(self.root, padding=10)
        top.pack(fill="x")

        ttk.Label(top, text="Provider:").grid(row=0, column=0, sticky="w")
        self.provider_var = tk.StringVar(value=self.config.get("provider", "OpenAI"))
        self.provider_combo = ttk.Combobox(
            top, textvariable=self.provider_var,
            values=list(PROVIDERS.keys()), state="readonly", width=16,
        )
        self.provider_combo.grid(row=0, column=1, sticky="w", padx=(6, 10))
        self.provider_combo.bind("<<ComboboxSelected>>", lambda e: self._refresh_models())

        ttk.Label(top, text="Model:").grid(row=0, column=2, sticky="w")
        self.model_var = tk.StringVar(value=self.config.get("model", ""))
        self.model_combo = ttk.Combobox(
            top, textvariable=self.model_var, width=26,
        )
        self.model_combo.grid(row=0, column=3, sticky="w", padx=(6, 10))

        ttk.Label(top, text="API key:").grid(row=0, column=4, sticky="w")
        self.key_var = tk.StringVar(value=self.config.get("api_key", ""))
        self.key_entry = ttk.Entry(top, textvariable=self.key_var, show="*", width=34)
        self.key_entry.grid(row=0, column=5, sticky="w", padx=(6, 10))

        self.save_var = tk.BooleanVar(value=bool(self.config.get("api_key")))
        ttk.Checkbutton(top, text="Save key", variable=self.save_var).grid(
            row=0, column=6, sticky="w"
        )

        # --- middle: concept + caveman toggle ---
        mid = ttk.Frame(self.root, padding=10)
        mid.pack(fill="x")

        ttk.Label(mid, text="Concept to explain:").grid(row=0, column=0, sticky="w")
        self.concept_var = tk.StringVar()
        self.concept_entry = ttk.Entry(mid, textvariable=self.concept_var, width=52)
        self.concept_entry.grid(row=0, column=1, sticky="we", padx=(6, 10))
        mid.columnconfigure(1, weight=1)

        self.caveman_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            mid,
            text="Caveman mode (me Tarzan, you Jane)",
            variable=self.caveman_var,
        ).grid(row=0, column=2, sticky="w")

        btn_frame = ttk.Frame(mid)
        btn_frame.grid(row=1, column=0, columnspan=3, sticky="we", pady=(8, 0))
        ttk.Button(btn_frame, text="Explain", command=self._on_explain).pack(side="left")
        ttk.Button(btn_frame, text="Clear", command=self._on_clear).pack(side="left", padx=(6, 0))

        # --- output area ---
        out_frame = ttk.Frame(self.root, padding=(10, 0, 10, 10))
        out_frame.pack(fill="both", expand=True)
        out_frame.columnconfigure(0, weight=1)
        out_frame.rowconfigure(0, weight=1)

        self.output = scrolledtext.ScrolledText(out_frame, wrap="word", height=14)
        self.output.grid(row=0, column=0, sticky="nsew")
        self.output.configure(state="disabled")

        # --- follow-up ---
        fu = ttk.Frame(self.root, padding=10)
        fu.pack(fill="x")
        fu.columnconfigure(1, weight=1)

        ttk.Label(fu, text="Follow-up:").grid(row=0, column=0, sticky="w")
        self.followup_var = tk.StringVar()
        self.followup_entry = ttk.Entry(fu, textvariable=self.followup_var, width=52)
        self.followup_entry.grid(row=0, column=1, sticky="we", padx=(6, 10))
        ttk.Button(fu, text="Ask follow-up", command=self._on_followup).grid(
            row=0, column=2, sticky="w"
        )

        # status bar
        self.status_var = tk.StringVar(value="Ready")
        self.status_label = ttk.Label(
            self.root, textvariable=self.status_var, relief="sunken",
            anchor="w", padding=(6, 2),
        )
        self.status_label.pack(fill="x", side="bottom")

        # Enter key shortcuts
        self.concept_entry.bind("<Return>", lambda e: self._on_explain())
        self.followup_entry.bind("<Return>", lambda e: self._on_followup())

    # -------------------------------------------------------------- helpers
    def _load_saved(self):
        provider = self.provider_var.get()
        model = self.model_var.get()
        if self.config.get("api_key"):
            self.status_var.set(
                f"Loaded saved key — {provider} ({model}). Ready."
            )
        else:
            self.status_var.set(f"{provider} ({model}). Enter an API key to begin.")

    def _refresh_models(self):
        provider = self.provider_var.get()
        options = MODELS.get(provider, [])
        self.model_combo.configure(values=options)
        if not self.model_var.get():
            # fall back to first suggested model for the provider
            self.model_var.set(options[0] if options else "")

    def _set_output(self, text):
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)
        self.output.configure(state="disabled")
        self.output.see("1.0")

    def _append_output(self, text):
        self.output.configure(state="normal")
        self.output.insert("end", text)
        self.output.configure(state="disabled")
        self.output.see("end")

    def _system_prompt(self):
        if self.caveman_var.get():
            return (
                "You are a caveman explaining concepts to a friend. "
                "Use very simple words and short sentences. Talk like 'me Tarzan, you Jane' "
                "— broken, simple English. No big words, no complex grammar. "
                "Break the concept down into simple steps. "
                "At the end, list 'Extra resources' and 'Sources' with a few simple links or names. "
                "Keep it friendly and easy to grasp."
            )
        return (
            "You explain concepts clearly and simply to someone learning them for themselves. "
            "Break the concept down into easy steps. Use plain language. "
            "At the end, include 'Extra resources' and 'Sources' sections with helpful links or names. "
            "Be friendly and encouraging. But avoid unneccessary dialogue"
        )

    def _build_messages(self, user_text):
        messages = [{"role": "system", "content": self._system_prompt()}]
        for turn in self.history[-MAX_HISTORY:]:
            messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": user_text})
        return messages

    # ---------------------------------------------------------------- API
    def _call_api(self, provider, api_key, messages, model):
        spec = PROVIDERS[provider]
        style = spec["style"]

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "caveman-app/1.0",
        }
        if spec["auth_header"]:
            headers[spec["auth_header"]] = f"{spec['auth_prefix']} {api_key}".strip()

        if style == "openai":
            body = {
                "model": model,
                "messages": messages,
                "temperature": 0.7,
            }
            data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(
                spec["endpoint"], data=data, headers=headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            return result["choices"][0]["message"]["content"]

        if style == "anthropic":
            sys_prompt = ""
            msg_list = []
            for m in messages:
                if m["role"] == "system":
                    sys_prompt = m["content"]
                else:
                    msg_list.append({"role": m["role"], "content": m["content"]})
            body = {
                "model": model,
                "system": sys_prompt,
                "messages": msg_list,
                "max_tokens": 1000,
                "temperature": 0.7,
            }
            headers["anthropic-version"] = "2023-06-01"
            data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(
                spec["endpoint"], data=data, headers=headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            return result["content"][0]["text"]

        if style == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1/models/{model}:generateContent?key=" + api_key
            contents = []
            for m in messages:
                role = "user" if m["role"] in ("user", "system") else "model"
                contents.append({"role": role, "parts": [{"text": m["content"]}]})
            body = {
                "contents": contents,
                "generationConfig": {"temperature": 0.7},
            }
            data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            return result["candidates"][0]["content"]["parts"][0]["text"]

        raise ValueError(f"Unknown provider style: {style}")

    def _run_explain(self, user_text, is_followup):
        provider = self.provider_var.get()
        model = self.model_var.get()
        api_key = self.key_var.get().strip()
        if not api_key:
            messagebox.showwarning("Missing API key", "Please enter an API key.")
            return
        if not model:
            messagebox.showwarning("Missing model", "Please enter or choose a model.")
            return

        if self.save_var.get():
            self.config["provider"] = provider
            self.config["model"] = model
            self.config["api_key"] = api_key
            save_config(self.config)

        messages = self._build_messages(user_text)

        self.status_var.set(f"Asking {provider} ({model}) ...")
        self.root.update_idletasks()

        # Network call on a background thread so the GUI stays responsive.
        thread = threading.Thread(
            target=self._api_thread,
            args=(provider, model, api_key, messages, user_text, is_followup),
            daemon=True,
        )
        thread.start()

    def _api_thread(self, provider, model, api_key, messages, user_text, is_followup):
        try:
            reply = self._call_api(provider, api_key, messages, model)
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                body = str(exc)
            self.root.after(
                0, self._on_api_error, f"HTTP {exc.code}: {body[:500]}", provider, model
            )
            return
        except Exception as exc:
            self.root.after(
                0, self._on_api_error, str(exc), provider, model
            )
            return
        self.root.after(0, self._on_api_success, reply, user_text, is_followup)

    def _on_api_success(self, reply, user_text, is_followup):
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": reply})
        if is_followup:
            self._append_output("\n\n--- Follow-up ---\n\n" + reply)
        else:
            self._set_output(reply)
        self.status_var.set("Done.")

    def _on_api_error(self, body, provider, model):
        messagebox.showerror(
            "API error", f"Provider: {provider}\nModel: {model}\n{body}"
        )
        self.status_var.set(f"API error ({provider}).")

    # -------------------------------------------------------------- actions
    def _on_explain(self):
        concept = self.concept_var.get().strip()
        if not concept:
            messagebox.showwarning("Missing concept", "Please type a concept to explain.")
            return
        self.history = []  # fresh explanation resets conversation memory
        self._run_explain(f"Explain this concept: {concept}", is_followup=False)

    def _on_followup(self):
        text = self.followup_var.get().strip()
        if not text:
            messagebox.showwarning("Missing follow-up", "Please type a follow-up question.")
            return
        if not self.history:
            messagebox.showinfo(
                "No prior explanation", "Explain a concept first before asking a follow-up."
            )
            return
        self._run_explain(text, is_followup=True)
        self.followup_var.set("")

    def _on_clear(self):
        self.concept_var.set("")
        self.followup_var.set("")
        self.history = []
        self._set_output("")


def main():
    root = tk.Tk()
    CavemanApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
