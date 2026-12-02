import { useEffect, useState } from "react";
import { CheckCircle2, ExternalLink, LogIn, LogOut, RefreshCw } from "lucide-react";
import type { AntigravityStatus, LlmSettingsData } from "../types";

interface LlmSettingsSectionProps {
  form: LlmSettingsData;
  apiKeyInput: string;
  clearApiKey: boolean;
  onChangeForm: (next: LlmSettingsData) => void;
  onChangeApiKey: (val: string) => void;
  onToggleClearApiKey: (val: boolean) => void;
}

export function LlmSettingsSection({
  form,
  apiKeyInput,
  clearApiKey,
  onChangeForm,
  onChangeApiKey,
  onToggleClearApiKey,
}: LlmSettingsSectionProps) {
  const [probing, setProbing] = useState(false);
  const [availableModels, setAvailableModels] = useState<string[]>([]);
  const [probeMsg, setProbeMsg] = useState<string | null>(null);

  // Direct Antigravity OAuth UI state
  const [agStatus, setAgStatus] = useState<AntigravityStatus>(
    form.antigravity_status || { connected: false, email: "", project_id: "", expires_at: null }
  );
  const [oauthState, setOauthState] = useState<string>("");
  const [oauthUrl, setOauthUrl] = useState<string>("");
  const [callbackInput, setCallbackInput] = useState<string>("");
  const [oauthBusy, setOauthBusy] = useState<boolean>(false);
  const [oauthMsg, setOauthMsg] = useState<string | null>(null);

  const activePreset = form.presets.find((p) => p.id === form.provider) || form.presets[0];
  const isAntigravityDirect = form.provider === "antigravity_direct";

  // Poll Antigravity status automatically while waiting for local :51121 callback
  useEffect(() => {
    if (!oauthState || agStatus.connected) return;
    const timer = setInterval(async () => {
      try {
        const res = await fetch("/api/llm/antigravity/status");
        if (!res.ok) return;
        const st: AntigravityStatus = await res.json();
        if (st.connected) {
          setAgStatus(st);
          setOauthState("");
          setOauthUrl("");
          setCallbackInput("");
          setOauthMsg(`Login berhasil! Terhubung sebagai ${st.email || "Akun Google"}.`);
        }
      } catch {
        // ignore transient poll error
      }
    }, 2000);
    return () => clearInterval(timer);
  }, [oauthState, agStatus.connected]);

  const handleProviderChange = (providerId: string) => {
    const preset = form.presets.find((p) => p.id === providerId);
    if (!preset) return;
    setAvailableModels([]);
    setProbeMsg(null);
    onChangeForm({
      ...form,
      provider: preset.id,
      protocol: preset.protocol,
      base_url: preset.default_base_url,
      model: preset.default_model,
    });
  };

  const handleStartAntigravityOAuth = async () => {
    setOauthBusy(true);
    setOauthMsg(null);
    try {
      const res = await fetch("/api/llm/antigravity/start", { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Gagal memulai login OAuth");
      setOauthState(data.state);
      setOauthUrl(data.auth_url);
      window.open(data.auth_url, "_blank", "noopener,noreferrer");
      setOauthMsg(
        data.local_callback_active
          ? "Halaman login Google dibuka. Jika berjalan di lokal, login otomatis tersimpan; jika di server/VPS, paste URL callback di bawah."
          : "Halaman login Google dibuka. Setelah login, salin URL dari address bar (http://localhost:51121/oauth-callback?...) lalu paste di bawah."
      );
    } catch (err) {
      setOauthMsg(err instanceof Error ? err.message : "Gagal memulai login");
    } finally {
      setOauthBusy(false);
    }
  };

  const handleCompleteAntigravityOAuth = async () => {
    if (!callbackInput.trim()) return;
    setOauthBusy(true);
    setOauthMsg(null);
    try {
      const res = await fetch("/api/llm/antigravity/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ callback_url: callbackInput.trim(), state: oauthState }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Gagal memverifikasi callback URL");
      setAgStatus(data as AntigravityStatus);
      setOauthState("");
      setOauthUrl("");
      setCallbackInput("");
      setOauthMsg(`Login berhasil! Terhubung sebagai ${data.email || "Akun Google"}.`);
    } catch (err) {
      setOauthMsg(err instanceof Error ? err.message : "Verifikasi callback gagal");
    } finally {
      setOauthBusy(false);
    }
  };

  const handleLogoutAntigravity = async () => {
    setOauthBusy(true);
    try {
      await fetch("/api/llm/antigravity/logout", { method: "POST" });
      setAgStatus({ connected: false, email: "", project_id: "", expires_at: null });
      setAvailableModels([]);
      setOauthMsg("Akun Antigravity diputuskan.");
    } finally {
      setOauthBusy(false);
    }
  };

  const handleProbeModels = async () => {
    setProbing(true);
    setProbeMsg(null);
    try {
      const res = await fetch("/api/llm/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: form.provider,
          base_url: form.base_url,
          api_key: apiKeyInput,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal (${res.status})`);
      }
      const list: string[] = data.models || [];
      setAvailableModels(list);
      setProbeMsg(`Ditemukan ${list.length} model tersedia.`);
      if (list.length > 0 && !list.includes(form.model)) {
        onChangeForm({ ...form, model: list[0] });
      }
    } catch (err) {
      setProbeMsg(err instanceof Error ? err.message : "Gagal memeriksa daftar model");
    } finally {
      setProbing(false);
    }
  };

  return (
    <div className="space-y-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-slate-50 px-3 py-2 dark:border-slate-800 dark:bg-[#070B14]">
        <label className="flex cursor-pointer items-center gap-2 font-medium">
          <input
            type="checkbox"
            checked={form.enabled}
            onChange={(e) => onChangeForm({ ...form, enabled: e.target.checked })}
            className="rounded border-slate-300"
          />
          <span>Aktifkan AI News &amp; Strategy Analyst</span>
        </label>

        <label className="flex cursor-pointer items-center gap-2 font-medium">
          <input
            type="checkbox"
            checked={form.veto_enabled}
            onChange={(e) => onChangeForm({ ...form, veto_enabled: e.target.checked })}
            className="rounded border-slate-300"
          />
          <span>Aktifkan Risk Veto Gate</span>
        </label>
      </div>

      {/* Provider Preset Dropdown */}
      <div>
        <label className="mb-1 block font-medium">Provider LLM</label>
        <select
          value={form.provider}
          onChange={(e) => handleProviderChange(e.target.value)}
          className="w-full cursor-pointer rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-[#070B14]"
        >
          {form.presets.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
        {activePreset && (
          <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">{activePreset.hint}</p>
        )}
      </div>

      {/* Standalone Direct Antigravity OAuth Card (Works Local + Deployed VPS!) */}
      {isAntigravityDirect && (
        <div className="space-y-2.5 rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-[#070B14]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              {agStatus.connected ? (
                <>
                  <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                  <div>
                    <div className="font-semibold text-emerald-600 dark:text-emerald-400">
                      Terhubung: {agStatus.email || "Google Account"}
                    </div>
                    <div className="font-mono text-[10px] text-slate-400">
                      Project: {agStatus.project_id}
                    </div>
                  </div>
                </>
              ) : (
                <span className="font-medium text-amber-600 dark:text-amber-400">
                  Belum login akun Google Antigravity
                </span>
              )}
            </div>

            {agStatus.connected ? (
              <button
                type="button"
                disabled={oauthBusy}
                onClick={handleLogoutAntigravity}
                className="inline-flex cursor-pointer items-center gap-1 rounded border border-rose-500/40 px-2.5 py-1 text-[11px] font-medium text-rose-500 hover:bg-rose-500/10 disabled:opacity-50"
              >
                <LogOut className="h-3 w-3" />
                Putuskan
              </button>
            ) : (
              <button
                type="button"
                disabled={oauthBusy}
                onClick={handleStartAntigravityOAuth}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded bg-emerald-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                <LogIn className="h-3.5 w-3.5" />
                {oauthBusy ? "Memproses..." : "Login Google Antigravity"}
              </button>
            )}
          </div>

          {/* Remote/VPS Paste Callback Box */}
          {oauthState && !agStatus.connected && (
            <div className="space-y-2 border-t border-slate-200 pt-2.5 dark:border-slate-800">
              <div className="flex items-center justify-between text-[11px]">
                <span className="text-slate-500 dark:text-slate-400">
                  Mode Deploy / VPS (atau jika tab redirect gagal):
                </span>
                {oauthUrl && (
                  <a
                    href={oauthUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-emerald-500 underline"
                  >
                    Buka Ulang Login <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={callbackInput}
                  onChange={(e) => setCallbackInput(e.target.value)}
                  placeholder="Paste URL http://localhost:51121/oauth-callback?state=...&code=..."
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11px] dark:border-slate-700 dark:bg-[#0E1223]"
                />
                <button
                  type="button"
                  disabled={oauthBusy || !callbackInput.trim()}
                  onClick={handleCompleteAntigravityOAuth}
                  className="shrink-0 cursor-pointer rounded bg-blue-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-800 disabled:opacity-50"
                >
                  Selesaikan
                </button>
              </div>
            </div>
          )}

          {oauthMsg && <p className="text-[11px] text-slate-500 dark:text-slate-300">{oauthMsg}</p>}
        </div>
      )}

      {/* Optional 9Router portal link */}
      {!isAntigravityDirect && activePreset?.oauth_portal_url && (
        <div className="flex items-center justify-between gap-2 rounded border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-[11px] text-emerald-700 dark:text-emerald-300">
          <span>Portal OAuth 9Router lokal:</span>
          <a
            href={activePreset.oauth_portal_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex shrink-0 items-center gap-1 font-mono font-semibold underline hover:no-underline"
          >
            Buka 9Router
            <ExternalLink className="h-3 w-3" />
          </a>
        </div>
      )}

      {/* Base URL (hidden for direct Antigravity OAuth since endpoints are managed automatically) */}
      {!isAntigravityDirect && (
        <div>
          <label className="mb-1 block font-medium">Base URL</label>
          <input
            type="text"
            value={form.base_url}
            onChange={(e) => onChangeForm({ ...form, base_url: e.target.value })}
            className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-[#070B14]"
          />
        </div>
      )}

      {/* Model Input + Live Model Probe */}
      <div>
        <div className="mb-1 flex items-center justify-between">
          <label className="font-medium">Model ID</label>
          <button
            type="button"
            disabled={probing}
            onClick={handleProbeModels}
            className="inline-flex cursor-pointer items-center gap-1 text-[11px] font-medium text-emerald-600 hover:underline disabled:opacity-50 dark:text-emerald-400"
          >
            <RefreshCw className={`h-3 w-3 ${probing ? "animate-spin" : ""}`} />
            {probing ? "Mengecek..." : "Cek Daftar Model"}
          </button>
        </div>

        {availableModels.length > 0 && (
          <select
            value={availableModels.includes(form.model) ? form.model : ""}
            onChange={(e) => {
              if (e.target.value) onChangeForm({ ...form, model: e.target.value });
            }}
            className="mb-1.5 w-full cursor-pointer rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-[#070B14]"
          >
            <option value="">-- Pilih dari {availableModels.length} model tersedia --</option>
            {availableModels.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        )}

        <input
          type="text"
          value={form.model}
          onChange={(e) => onChangeForm({ ...form, model: e.target.value })}
          placeholder="contoh: gemini-3.8-flash-medium, claude-sonnet-4-6, deepseek-chat"
          className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-[#070B14]"
        />
        {probeMsg && <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">{probeMsg}</p>}
      </div>

      {/* API Key (hidden for direct Antigravity OAuth) */}
      {!isAntigravityDirect && (
        <div>
          <div className="mb-1 flex items-center justify-between">
            <label className="font-medium">
              API Key {activePreset && !activePreset.requires_api_key ? "(Opsional untuk lokal)" : ""}
            </label>
            {form.has_api_key && (
              <span className="font-mono text-[10px] text-emerald-600 dark:text-emerald-400">
                Tersimpan ({form.api_key_masked})
              </span>
            )}
          </div>
          <input
            type="password"
            value={apiKeyInput}
            onChange={(e) => {
              onChangeApiKey(e.target.value);
              if (e.target.value) onToggleClearApiKey(false);
            }}
            placeholder={form.has_api_key ? "Biarkan kosong untuk pakai key tersimpan" : "Masukkan API Key (sk-...)"}
            className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-[#070B14]"
          />
          {form.has_api_key && (
            <label className="mt-1 flex cursor-pointer items-center gap-1.5 text-[11px] text-rose-500">
              <input
                type="checkbox"
                checked={clearApiKey}
                onChange={(e) => onToggleClearApiKey(e.target.checked)}
                className="rounded border-slate-300"
              />
              <span>Hapus API key tersimpan</span>
            </label>
          )}
        </div>
      )}
    </div>
  );
}
