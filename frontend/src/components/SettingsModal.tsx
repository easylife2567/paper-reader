import { useEffect, useState, type FormEvent } from "react";

import {
  getLLMSettings,
  getRecommenderSettings,
  updateLLMSettings,
  updateRecommenderSettings,
} from "../lib/api";
import { SeedDropZone } from "./SeedDropZone";
import type { LLMSettings, RecommenderWeights } from "../types/api";

interface SettingsModalProps {
  open: boolean;
  initialFocus?: "llm" | "seed";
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
  onClose,
  onImportNewSeed,
  onWeightsUpdated,
}: SettingsModalProps) {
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
          {/* Collapsible / primary Seed import when opened from '+ 新种子' */}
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
