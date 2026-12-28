import { useEffect, useState, type FormEvent } from "react";

import {
  getLLMSettings,
  getRecommenderSettings,
  updateAuthProfile,
  updateLLMSettings,
  updateRecommenderSettings,
} from "../lib/api";
import { SeedDropZone } from "./SeedDropZone";
import type { AuthStatus, LLMSettings, RecommenderWeights } from "../types/api";

interface SettingsModalProps {
  open: boolean;
  initialFocus?: "llm" | "seed";
  allowSeedSection?: boolean;
  authStatus: AuthStatus | null;
  onAuthStatusChange: (status: AuthStatus) => void;
  onLogout: () => Promise<void>;
  onClose: () => void;
  onImportNewSeed: (payload: {
    file: File | null;
    identifier: string;
    goal: string;
  }) => Promise<void>;
  onWeightsUpdated: () => void;
}

const WEIGHT_LABELS: Array<{ key: keyof RecommenderWeights; label: string }> = [
  { key: "topic_relevance", label: "主题与疑问相关度" },
  { key: "role_match", label: "方向角色匹配" },
  { key: "citation_strength", label: "引用关系强度" },
  { key: "venue_weight", label: "顶会 / 期刊权重" },
  { key: "time_fit", label: "时间合理性" },
];

export function SettingsModal({
  open,
  initialFocus = "llm",
  allowSeedSection = true,
  authStatus,
  onAuthStatusChange,
  onLogout,
  onClose,
  onImportNewSeed,
  onWeightsUpdated,
}: SettingsModalProps) {
  const [profileName, setProfileName] = useState("");
  const [profileEmail, setProfileEmail] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileNotice, setProfileNotice] = useState<string | null>(null);
  const [profileError, setProfileError] = useState<string | null>(null);

  const [passcodePanelOpen, setPasscodePanelOpen] = useState(false);
  const [currentPasscode, setCurrentPasscode] = useState("");
  const [newPasscode, setNewPasscode] = useState("");
  const [savingPasscode, setSavingPasscode] = useState(false);
  const [passcodeNotice, setPasscodeNotice] = useState<string | null>(null);
  const [passcodeError, setPasscodeError] = useState<string | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);

  const [llmSettings, setLlmSettings] = useState<LLMSettings | null>(null);
  const [baseUrl, setBaseUrl] = useState("https://api.openai.com/v1");
  const [model, setModel] = useState("gpt-4o-mini");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [savingLlm, setSavingLlm] = useState(false);
  const [llmNotice, setLlmNotice] = useState<string | null>(null);
  const [llmError, setLlmError] = useState<string | null>(null);

  const [weightsOpen, setWeightsOpen] = useState(false);
  const [weights, setWeights] = useState<RecommenderWeights | null>(null);
  const [savingWeights, setSavingWeights] = useState(false);
  const [weightsNotice, setWeightsNotice] = useState<string | null>(null);

  const [seedOpen, setSeedOpen] = useState(initialFocus === "seed");
  const [seedSubmitting, setSeedSubmitting] = useState(false);
  const [seedError, setSeedError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setSeedOpen(initialFocus === "seed");
    setProfileName(authStatus?.display_name ?? "");
    setProfileEmail(authStatus?.email ?? "");
    setProfileNotice(null);
    setProfileError(null);
    setPasscodePanelOpen(false);
    setCurrentPasscode("");
    setNewPasscode("");
    setPasscodeNotice(null);
    setPasscodeError(null);
    setLlmNotice(null);
    setLlmError(null);
    setWeightsNotice(null);
    setSeedError(null);
    setApiKeyInput("");

    void getLLMSettings()
      .then((data) => {
        setLlmSettings(data);
        setBaseUrl(data.base_url);
        setModel(data.model);
      })
      .catch(() => {
        // keep defaults
      });

    void getRecommenderSettings()
      .then((data) => {
        setWeights(data.weights);
      })
      .catch(() => {
        // ignore
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialFocus]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const handleSaveProfile = async (event: FormEvent) => {
    event.preventDefault();
    const cleanedName = profileName.trim();
    if (!cleanedName) {
      setProfileError("称呼不能为空");
      return;
    }
    setSavingProfile(true);
    setProfileError(null);
    setProfileNotice(null);
    try {
      const updated = await updateAuthProfile({
        display_name: cleanedName,
        email: profileEmail.trim() || null,
      });
      onAuthStatusChange(updated);
      setProfileNotice("已保存本地档案");
    } catch (err) {
      setProfileError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSavingProfile(false);
    }
  };

  const handleSavePasscode = async (event: FormEvent) => {
    event.preventDefault();
    const cleanedNew = newPasscode.trim();
    if (!cleanedNew) {
      setPasscodeError("请输入新口令");
      return;
    }
    if (authStatus?.passcode_enabled && !currentPasscode.trim()) {
      setPasscodeError("请先输入当前口令");
      return;
    }
    setSavingPasscode(true);
    setPasscodeError(null);
    setPasscodeNotice(null);
    try {
      const updated = await updateAuthProfile({
        passcode: cleanedNew,
        current_passcode: authStatus?.passcode_enabled ? currentPasscode.trim() : undefined,
      });
      onAuthStatusChange(updated);
      setCurrentPasscode("");
      setNewPasscode("");
      setPasscodeNotice(authStatus?.passcode_enabled ? "口令已更新" : "已开启访问口令");
    } catch (err) {
      setPasscodeError(err instanceof Error ? err.message : "更新口令失败");
    } finally {
      setSavingPasscode(false);
    }
  };

  const handleDisablePasscode = async () => {
    if (!currentPasscode.trim()) {
      setPasscodeError("关闭口令前请先输入当前口令");
      return;
    }
    setSavingPasscode(true);
    setPasscodeError(null);
    setPasscodeNotice(null);
    try {
      const updated = await updateAuthProfile({
        disable_passcode: true,
        current_passcode: currentPasscode.trim(),
      });
      onAuthStatusChange(updated);
      setCurrentPasscode("");
      setNewPasscode("");
      setPasscodeNotice("已关闭访问口令");
    } catch (err) {
      setPasscodeError(err instanceof Error ? err.message : "关闭口令失败");
    } finally {
      setSavingPasscode(false);
    }
  };

  const handleLogoutClick = async () => {
    setLoggingOut(true);
    try {
      await onLogout();
    } finally {
      setLoggingOut(false);
    }
  };

  const handleSaveLlm = async (event: FormEvent) => {
    event.preventDefault();
    setLlmError(null);
    setLlmNotice(null);
    setSavingLlm(true);
    try {
      const updated = await updateLLMSettings({
        base_url: baseUrl.trim(),
        model: model.trim(),
        api_key: apiKeyInput.trim(),
      });
      setLlmSettings(updated);
      setApiKeyInput("");
      setLlmNotice("已保存");
    } catch (err) {
      setLlmError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSavingLlm(false);
    }
  };

  const handleClearApiKey = async () => {
    setLlmError(null);
    setLlmNotice(null);
    setSavingLlm(true);
    try {
      const updated = await updateLLMSettings({ clear_api_key: true });
      setLlmSettings(updated);
      setApiKeyInput("");
      setLlmNotice("已清除本地 API Key");
    } catch (err) {
      setLlmError(err instanceof Error ? err.message : "清除失败");
    } finally {
      setSavingLlm(false);
    }
  };

  const handleSaveWeights = async () => {
    if (!weights) return;
    setSavingWeights(true);
    setWeightsNotice(null);
    try {
      const updated = await updateRecommenderSettings(weights);
      setWeights(updated.weights);
      setWeightsNotice("权重已更新并刷新推荐");
      onWeightsUpdated();
    } catch (err) {
      setWeightsNotice(err instanceof Error ? err.message : "更新失败");
    } finally {
      setSavingWeights(false);
    }
  };

  const handleImportSeed = async (payload: {
    file: File | null;
    identifier: string;
    goal: string;
  }) => {
    setSeedError(null);
    setSeedSubmitting(true);
    try {
      await onImportNewSeed(payload);
      onClose();
    } catch (err) {
      setSeedError(err instanceof Error ? err.message : "导入失败");
    } finally {
      setSeedSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-[#1B1A18]/25 backdrop-blur-[1px] flex items-center justify-center p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div className="w-full max-w-[520px] max-h-[86vh] overflow-y-auto bg-[#FAF9F6] border border-[#E5E2DC] rounded-xl shadow-[0_20px_50px_rgba(27,26,24,0.14)]">
        <div className="px-6 py-4 border-b border-[#ECE9E2] flex items-center justify-between">
          <h2 className="font-paper-serif text-[16px] font-medium text-[#1B1A18]">
            {initialFocus === "seed" ? "导入新种子论文" : "设置"}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="text-[13px] text-[#8C877E] hover:text-[#1B1A18] transition-colors"
            aria-label="关闭"
          >
            关闭
          </button>
        </div>

        <div className="px-6 py-5 space-y-6">
          {/* Local Profile & Passcode Section */}
          {initialFocus !== "seed" && authStatus?.initialized && (
            <section className="border-b border-[#ECE9E2] pb-5 space-y-4">
              <div className="flex items-baseline justify-between gap-3">
                <div>
                  <h3 className="text-[13px] font-medium text-[#4C4943]">本地档案</h3>
                  <p className="mt-0.5 text-[12px] text-[#8C877E]">
                    {authStatus.passcode_enabled ? "已开启访问口令" : "未设置访问口令"}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={loggingOut}
                  onClick={() => void handleLogoutClick()}
                  className="text-[12.5px] text-[#6E6A63] hover:text-[#8F3A2B] disabled:opacity-45 transition-colors"
                >
                  {loggingOut ? "退出中…" : "退出登录"}
                </button>
              </div>

              <form onSubmit={(e) => void handleSaveProfile(e)} className="space-y-3">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label className="block space-y-1">
                    <span className="text-[12px] text-[#7A756D]">称呼</span>
                    <input
                      type="text"
                      value={profileName}
                      onChange={(e) => setProfileName(e.target.value)}
                      disabled={savingProfile}
                      className="w-full px-3 py-2 text-[13px] bg-white border border-[#E5E2DC] rounded-md text-[#1B1A18] outline-none focus:border-[#ABA59B]"
                    />
                  </label>
                  <label className="block space-y-1">
                    <span className="text-[12px] text-[#7A756D]">邮箱（可选）</span>
                    <input
                      type="email"
                      value={profileEmail}
                      onChange={(e) => setProfileEmail(e.target.value)}
                      placeholder="留空则不保存"
                      disabled={savingProfile}
                      className="w-full px-3 py-2 text-[13px] bg-white border border-[#E5E2DC] rounded-md text-[#1B1A18] placeholder:text-[#A39E95] outline-none focus:border-[#ABA59B]"
                    />
                  </label>
                </div>

                <div className="flex items-center justify-between">
                  <div className="text-[12px]">
                    {profileError && <span className="text-[#8F3A2B]">{profileError}</span>}
                    {profileNotice && <span className="text-[#5C5852]">{profileNotice}</span>}
                  </div>
                  <button
                    type="submit"
                    disabled={savingProfile || !profileName.trim()}
                    className="px-3 py-1 text-[12.5px] rounded-md border border-[#DCD7CE] bg-white text-[#1B1A18] hover:border-[#ABA59B] disabled:opacity-45 transition-colors"
                  >
                    {savingProfile ? "保存中…" : "保存档案"}
                  </button>
                </div>
              </form>

              <div className="pt-2 border-t border-[#F0EDE6]">
                <button
                  type="button"
                  onClick={() => {
                    setPasscodePanelOpen((v) => !v);
                    setPasscodeError(null);
                    setPasscodeNotice(null);
                  }}
                  className="w-full flex items-center justify-between text-left text-[12.5px] text-[#5C5852] hover:text-[#1B1A18]"
                >
                  <span>
                    {authStatus.passcode_enabled ? "修改或关闭访问口令" : "开启访问口令"}
                  </span>
                  <span className="text-[12px] text-[#8C877E]">
                    {passcodePanelOpen ? "收起" : "展开"}
                  </span>
                </button>

                {passcodePanelOpen && (
                  <form onSubmit={(e) => void handleSavePasscode(e)} className="mt-3 space-y-3">
                    {authStatus.passcode_enabled && (
                      <label className="block space-y-1">
                        <span className="text-[12px] text-[#7A756D]">当前口令</span>
                        <input
                          type="password"
                          value={currentPasscode}
                          onChange={(e) => setCurrentPasscode(e.target.value)}
                          placeholder="修改或关闭口令时必填"
                          autoComplete="current-password"
                          disabled={savingPasscode}
                          className="w-full px-3 py-2 text-[13px] bg-white border border-[#E5E2DC] rounded-md text-[#1B1A18] placeholder:text-[#A39E95] outline-none focus:border-[#ABA59B]"
                        />
                      </label>
                    )}

                    <label className="block space-y-1">
                      <span className="text-[12px] text-[#7A756D]">
                        {authStatus.passcode_enabled ? "新口令" : "设置访问口令"}
                      </span>
                      <input
                        type="password"
                        value={newPasscode}
                        onChange={(e) => setNewPasscode(e.target.value)}
                        placeholder={
                          authStatus.passcode_enabled ? "输入新口令（关闭口令可留空）" : "输入访问口令"
                        }
                        autoComplete="new-password"
                        disabled={savingPasscode}
                        className="w-full px-3 py-2 text-[13px] bg-white border border-[#E5E2DC] rounded-md text-[#1B1A18] placeholder:text-[#A39E95] outline-none focus:border-[#ABA59B]"
                      />
                    </label>

                    <div className="flex items-center justify-between gap-3">
                      <div className="text-[12px] min-w-0">
                        {passcodeError && <span className="text-[#8F3A2B]">{passcodeError}</span>}
                        {passcodeNotice && <span className="text-[#5C5852]">{passcodeNotice}</span>}
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        {authStatus.passcode_enabled && (
                          <button
                            type="button"
                            disabled={savingPasscode}
                            onClick={() => void handleDisablePasscode()}
                            className="px-3 py-1 text-[12.5px] rounded-md border border-[#E5D5D0] bg-white text-[#8F3A2B] hover:border-[#C89F95] disabled:opacity-45 transition-colors"
                          >
                            关闭口令
                          </button>
                        )}
                        <button
                          type="submit"
                          disabled={savingPasscode || !newPasscode.trim()}
                          className="px-3 py-1 text-[12.5px] rounded-md bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] disabled:opacity-45 transition-opacity"
                        >
                          {savingPasscode
                            ? "保存中…"
                            : authStatus.passcode_enabled
                              ? "更新口令"
                              : "开启口令"}
                        </button>
                      </div>
                    </div>
                  </form>
                )}
              </div>
            </section>
          )}

          {/* Collapsible / primary Seed import when opened from '+ 新种子' */}
          {(allowSeedSection || initialFocus === "seed") && (
            <section className={initialFocus === "seed" ? "space-y-3" : "border-b border-[#ECE9E2] pb-5"}>
              {initialFocus !== "seed" ? (
                <button
                  type="button"
                  onClick={() => setSeedOpen((v) => !v)}
                  className="w-full flex items-center justify-between text-left text-[13px] font-medium text-[#4C4943] hover:text-[#1B1A18]"
                >
                  <span>导入新种子论文</span>
                  <span className="text-[12px] text-[#8C877E]">{seedOpen ? "收起" : "展开"}</span>
                </button>
              ) : null}

              {seedOpen && (
                <div className={initialFocus === "seed" ? "" : "mt-3.5"}>
                  <SeedDropZone
                    embedded
                    submitLabel="导入并阅读"
                    onSubmit={handleImportSeed}
                    isSubmitting={seedSubmitting}
                    errorMessage={seedError}
                  />
                </div>
              )}
            </section>
          )}

          {/* OpenAI-compatible LLM Settings */}
          <form onSubmit={(e) => void handleSaveLlm(e)} className="space-y-4">
            <div className="flex items-baseline justify-between">
              <h3 className="text-[13px] font-medium text-[#4C4943]">模型接口（OpenAI 兼容）</h3>
              {llmSettings?.has_api_key && (
                <button
                  type="button"
                  disabled={savingLlm}
                  onClick={() => void handleClearApiKey()}
                  className="text-[12px] text-[#8C877E] hover:text-[#8F3A2B] transition-colors"
                >
                  清除 Key
                </button>
              )}
            </div>

            <div className="space-y-3">
              <label className="block space-y-1">
                <span className="text-[12px] text-[#7A756D]">Base URL</span>
                <input
                  type="text"
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="https://api.openai.com/v1"
                  className="w-full px-3 py-2 text-[13px] bg-white border border-[#E5E2DC] rounded-md text-[#1B1A18] placeholder:text-[#A39E95] outline-none focus:border-[#ABA59B]"
                />
              </label>

              <label className="block space-y-1">
                <span className="text-[12px] text-[#7A756D]">Model</span>
                <input
                  type="text"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder="gpt-4o-mini"
                  className="w-full px-3 py-2 text-[13px] bg-white border border-[#E5E2DC] rounded-md text-[#1B1A18] placeholder:text-[#A39E95] outline-none focus:border-[#ABA59B]"
                />
              </label>

              <label className="block space-y-1">
                <span className="text-[12px] text-[#7A756D]">API Key（仅保存在本地）</span>
                <input
                  type="password"
                  value={apiKeyInput}
                  onChange={(e) => setApiKeyInput(e.target.value)}
                  placeholder={
                    llmSettings?.has_api_key
                      ? `已配置 (${llmSettings.api_key_hint ?? "****"})，留空保持不变`
                      : "sk-..."
                  }
                  autoComplete="off"
                  className="w-full px-3 py-2 text-[13px] bg-white border border-[#E5E2DC] rounded-md text-[#1B1A18] placeholder:text-[#A39E95] outline-none focus:border-[#ABA59B]"
                />
              </label>
            </div>

            <div className="flex items-center justify-between pt-1">
              <div className="text-[12.5px]">
                {llmError && <span className="text-[#8F3A2B]">{llmError}</span>}
                {llmNotice && <span className="text-[#5C5852]">{llmNotice}</span>}
              </div>
              <button
                type="submit"
                disabled={savingLlm}
                className="px-3.5 py-1.5 text-[12.5px] rounded-md bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] disabled:opacity-45 transition-opacity"
              >
                {savingLlm ? "保存中…" : "保存配置"}
              </button>
            </div>
          </form>

          {/* Collapsible Advanced: Recommender Weights */}
          <section className="pt-5 border-t border-[#ECE9E2]">
            <button
              type="button"
              onClick={() => setWeightsOpen((v) => !v)}
              className="w-full flex items-center justify-between text-left text-[13px] font-medium text-[#4C4943] hover:text-[#1B1A18]"
            >
              <span>高级：推荐权重</span>
              <span className="text-[12px] text-[#8C877E]">{weightsOpen ? "收起" : "展开"}</span>
            </button>

            {weightsOpen && weights && (
              <div className="mt-4 space-y-3">
                {WEIGHT_LABELS.map(({ key, label }) => (
                  <div key={key} className="flex items-center gap-3">
                    <span className="w-32 text-[12.5px] text-[#5C5852] shrink-0">{label}</span>
                    <input
                      type="range"
                      min="0"
                      max="1"
                      step="0.02"
                      value={weights[key]}
                      onChange={(e) =>
                        setWeights((prev) =>
                          prev ? { ...prev, [key]: Number(e.target.value) } : prev,
                        )
                      }
                      className="flex-1 accent-[#1B1A18]"
                    />
                    <span className="w-10 text-right text-[12px] tabular-nums text-[#6E6A63]">
                      {weights[key].toFixed(2)}
                    </span>
                  </div>
                ))}

                <div className="flex items-center justify-between pt-2">
                  <span className="text-[12px] text-[#6E6A63]">{weightsNotice ?? ""}</span>
                  <button
                    type="button"
                    disabled={savingWeights}
                    onClick={() => void handleSaveWeights()}
                    className="px-3 py-1 text-[12.5px] rounded-md border border-[#DCD7CE] bg-white text-[#1B1A18] hover:border-[#ABA59B] disabled:opacity-45 transition-colors"
                  >
                    {savingWeights ? "应用中…" : "应用权重"}
                  </button>
                </div>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
