import { isApiKeyMissingError } from "../../lib/format";
import type { PaperTranslation } from "../../types/api";

export interface TranslationEntry extends PaperTranslation {
  id: string;
}

interface TranslateTabProps {
  entries: TranslationEntry[];
  loading: boolean;
  errorMessage: string | null;
  hasPdf: boolean;
  currentPage: number;
  onTranslateCurrentPage: () => void;
  onClearHistory: () => void;
  onOpenSettings: () => void;
}

export function TranslateTab({
  entries,
  loading,
  errorMessage,
  hasPdf,
  currentPage,
  onTranslateCurrentPage,
  onClearHistory,
  onOpenSettings,
}: TranslateTabProps) {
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
        <p className="py-8 text-[13px] leading-[1.65] text-[#8C877E]">
          在左侧选中任意段落并点击「翻译」，或点击上方一键翻译当前页。
        </p>
      )}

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
    </div>
  );
}
