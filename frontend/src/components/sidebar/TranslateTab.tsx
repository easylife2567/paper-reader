import { useEffect, useState } from "react";
import {
  downloadBilingualExportPdf,
  getBilingualExportStatus,
  startBilingualExport,
} from "../../lib/api";
import { isApiKeyMissingError } from "../../lib/format";
import type {
  BilingualExportMode,
  BilingualExportStatus,
  PaperTranslation,
} from "../../types/api";

export interface TranslationEntry extends PaperTranslation {
  id: string;
}

interface TranslateTabProps {
  paperId: string;
  entries: TranslationEntry[];
  loading: boolean;
  errorMessage: string | null;
  hasPdf: boolean;
  currentPage: number;
  onTranslateCurrentPage: () => void;
  onClearHistory: () => void;
  onOpenSettings: () => void;
}

const EXPORT_MODES: Array<{ value: BilingualExportMode; label: string }> = [
  { value: "side_by_side", label: "左右对照" },
  { value: "translated_only", label: "仅译文版" },
];

function makeIdleStatus(mode: BilingualExportMode): BilingualExportStatus {
  return {
    job_id: null,
    status: "idle",
    progress: 0,
    current_page: 0,
    total_pages: 0,
    mode,
    cached: false,
    error: null,
    warning: null,
    download_url: null,
    updated_at: null,
  };
}

export function TranslateTab({
  paperId,
  entries,
  loading,
  errorMessage,
  hasPdf,
  currentPage,
  onTranslateCurrentPage,
  onClearHistory,
  onOpenSettings,
}: TranslateTabProps) {
  const [exportMode, setExportMode] =
    useState<BilingualExportMode>("side_by_side");
  const [exportStatus, setExportStatus] = useState<BilingualExportStatus>(() =>
    makeIdleStatus("side_by_side"),
  );
  const [exportChecking, setExportChecking] = useState(false);
  const [exportSubmitting, setExportSubmitting] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [exportActionError, setExportActionError] = useState<string | null>(
    null,
  );

  // Query persisted export status whenever paper or export mode changes.
  useEffect(() => {
    let cancelled = false;
    setExportActionError(null);
    setExportStatus(makeIdleStatus(exportMode));
    setExportChecking(true);

    getBilingualExportStatus(paperId, exportMode)
      .then((res) => {
        if (!cancelled) {
          setExportStatus(res);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setExportStatus(makeIdleStatus(exportMode));
          if (err instanceof Error && err.message) {
            setExportActionError(err.message);
          }
        }
      })
      .finally(() => {
        if (!cancelled) {
          setExportChecking(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [paperId, exportMode]);

  // Poll every 1.5s while an export job is queued or running.
  const isInFlight =
    exportStatus.status === "queued" || exportStatus.status === "running";

  useEffect(() => {
    if (!isInFlight) return;

    let cancelled = false;
    const timer = window.setInterval(() => {
      getBilingualExportStatus(paperId, exportMode)
        .then((res) => {
          if (!cancelled) {
            setExportStatus(res);
          }
        })
        .catch(() => {
          // Keep polling quietly on transient hiccups.
        });
    }, 1500);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [isInFlight, paperId, exportMode]);

  const handleStartExport = async (refresh: boolean) => {
    if (!hasPdf || exportSubmitting) return;
    setExportActionError(null);
    setExportSubmitting(true);
    try {
      const next = await startBilingualExport(paperId, {
        mode: exportMode,
        refresh,
      });
      setExportStatus(next);
    } catch (err: unknown) {
      const msg =
        err instanceof Error && err.message ? err.message : "启动导出失败";
      setExportActionError(msg);
    } finally {
      setExportSubmitting(false);
    }
  };

  const handleDownload = async () => {
    if (downloading) return;
    setExportActionError(null);
    setDownloading(true);
    try {
      await downloadBilingualExportPdf(
        paperId,
        exportMode,
        exportStatus.download_url,
      );
    } catch (err: unknown) {
      const msg =
        err instanceof Error && err.message ? err.message : "下载双语 PDF 失败";
      setExportActionError(msg);
    } finally {
      setDownloading(false);
    }
  };

  const displayExportError =
    exportActionError ||
    (exportStatus.status === "failed"
      ? exportStatus.error || "导出失败，请稍后重试"
      : null);

  const progressPct = Math.max(0, Math.min(100, exportStatus.progress));

  return (
    <div className="space-y-5 pb-6">
      <div className="flex items-center justify-between pb-2.5 border-b border-[#ECE9E2]">
        {hasPdf ? (
          <button
            type="button"
            disabled={loading}
            onClick={onTranslateCurrentPage}
            className="text-[12.5px] text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7C2B8] disabled:opacity-45 transition-opacity"
          >
            {loading ? "正在翻译…" : `翻译当前页（p.${currentPage}）`}
          </button>
        ) : (
          <span className="text-[12px] text-[#8C877E]">划选摘要文字即时翻译</span>
        )}

        {entries.length > 0 && (
          <button
            type="button"
            onClick={onClearHistory}
            className="text-[12px] text-[#9B968D] hover:text-[#1B1A18] transition-colors"
          >
            清空
          </button>
        )}
      </div>

      {errorMessage && (
        <div className="space-y-1.5">
          <p className="text-[12.5px] text-[#8F3A2B]">{errorMessage}</p>
          {isApiKeyMissingError(errorMessage) && (
            <button
              type="button"
              onClick={onOpenSettings}
              className="text-[12.5px] text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
            >
              前往设置配置 API Key
            </button>
          )}
        </div>
      )}

      {loading && entries.length === 0 && (
        <p className="py-8 text-center text-[13px] text-[#8C877E]">正在翻译…</p>
      )}

      {!loading && entries.length === 0 && !errorMessage && (
        <p className="py-6 text-[13px] leading-[1.65] text-[#8C877E]">
          在对照原文中划选任意段落点击「翻译」，或点击上方一键翻译当前页。
        </p>
      )}

      {entries.length > 0 && (
        <div className="divide-y divide-[#EFECE5]">
          {entries.map((entry) => (
            <article key={entry.id} className="py-4 first:pt-1 space-y-3">
              {entry.page !== null && (
                <p className="text-[11.5px] text-[#9B968D] tabular-nums">
                  第 {entry.page} 页对照
                </p>
              )}
              <blockquote className="pl-3 border-l-2 border-[#E0DCD3] text-[12.5px] leading-[1.6] text-[#6E6A63] whitespace-pre-line line-clamp-6">
                {entry.source_text}
              </blockquote>
              <p className="text-[13.5px] leading-[1.75] text-[#1B1A18] whitespace-pre-line">
                {entry.translation}
              </p>
            </article>
          ))}
        </div>
      )}

      {/* Quiet bottom section: full-document bilingual PDF export */}
      <section
        aria-label="整篇双语导出"
        className="pt-4 border-t border-[#ECE9E2] space-y-3"
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-[12px] font-medium text-[#5A564F]">
            整篇双语导出
          </h3>
          <div className="flex items-center gap-3 text-[12px]">
            {EXPORT_MODES.map((opt) => {
              const active = exportMode === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  disabled={exportSubmitting}
                  onClick={() => setExportMode(opt.value)}
                  className={`pb-0.5 transition-colors ${
                    active
                      ? "text-[#1B1A18] border-b border-[#1B1A18]"
                      : "text-[#9B968D] hover:text-[#4C4943]"
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>

        {exportChecking && (
          <p className="text-[12px] text-[#9B968D]">正在读取导出状态…</p>
        )}

        {!exportChecking && exportStatus.status === "idle" && (
          <div className="space-y-1.5">
            <button
              type="button"
              disabled={!hasPdf || exportSubmitting}
              onClick={() => handleStartExport(false)}
              className="w-full py-2 px-3 rounded border border-[#D8D3C9] bg-[#F5F3EE] hover:bg-[#EFECE4] text-[12.5px] text-[#1B1A18] disabled:opacity-45 disabled:hover:bg-[#F5F3EE] transition-colors"
            >
              {exportSubmitting ? "正在启动导出…" : "导出双语对照 PDF"}
            </button>
            {!hasPdf && (
              <p className="text-[11.5px] text-[#9B968D]">
                请先获取或上传 PDF
              </p>
            )}
          </div>
        )}

        {!exportChecking && isInFlight && (
          <div className="space-y-2 py-0.5">
            <div className="h-[3px] w-full rounded-full bg-[#ECE9E2] overflow-hidden">
              <div
                className="h-full bg-[#4C4943] transition-all duration-300"
                style={{ width: `${Math.max(progressPct, 4)}%` }}
              />
            </div>
            <p className="text-[12px] text-[#6E6A63] tabular-nums">
              {exportStatus.total_pages > 0
                ? `正在翻译第 ${Math.max(exportStatus.current_page, 1)} / ${exportStatus.total_pages} 页（${progressPct}%）`
                : "正在准备导出…"}
            </p>
          </div>
        )}

        {!exportChecking && exportStatus.status === "completed" && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-3">
              <button
                type="button"
                disabled={downloading}
                onClick={handleDownload}
                className="flex-1 py-2 px-3 rounded border border-[#1B1A18] bg-[#1B1A18] hover:bg-[#33312E] text-[12.5px] text-[#FAF9F6] disabled:opacity-50 transition-colors"
              >
                {downloading ? "正在下载…" : "下载双语 PDF"}
              </button>
              <button
                type="button"
                disabled={!hasPdf || exportSubmitting}
                onClick={() => handleStartExport(true)}
                className="shrink-0 text-[12px] text-[#8C877E] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D5D0C6] disabled:opacity-45 transition-colors"
              >
                重新生成
              </button>
            </div>
            {exportStatus.warning && (
              <p className="text-[11.5px] leading-[1.5] text-[#8C877E]">
                {exportStatus.warning}
              </p>
            )}
          </div>
        )}

        {!exportChecking && exportStatus.status === "failed" && (
          <div className="flex items-center justify-between gap-3 pt-0.5">
            <button
              type="button"
              disabled={!hasPdf || exportSubmitting}
              onClick={() => handleStartExport(false)}
              className="py-1.5 px-3 rounded border border-[#D8D3C9] bg-[#F5F3EE] hover:bg-[#EFECE4] text-[12px] text-[#1B1A18] disabled:opacity-45 transition-colors"
            >
              重试
            </button>
          </div>
        )}

        {displayExportError && (
          <div className="space-y-1.5">
            <p className="text-[12px] leading-[1.55] text-[#8F3A2B]">
              {displayExportError}
            </p>
            {isApiKeyMissingError(displayExportError) && (
              <button
                type="button"
                onClick={onOpenSettings}
                className="text-[12px] text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
              >
                前往设置配置 API Key
              </button>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
