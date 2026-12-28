import { isApiKeyMissingError } from "../../lib/format";
import type { PaperSummaryCard } from "../../types/api";

interface SummaryTabProps {
  summary: PaperSummaryCard | null;
  checkingCache: boolean;
  loading: boolean;
  errorMessage: string | null;
  onGenerate: (refresh: boolean) => void;
  onOpenSettings: () => void;
}

function SummarySection({
  title,
  text,
  items,
}: {
  title: string;
  text?: string;
  items?: string[];
}) {
  const hasContent = Boolean(text?.trim()) || Boolean(items && items.length > 0);
  if (!hasContent) return null;

  return (
    <section className="space-y-1.5">
      <h4 className="text-[12px] font-medium tracking-wide text-[#7A756D]">{title}</h4>
      {text && (
        <p className="text-[13.5px] leading-[1.7] text-[#2A2825] whitespace-pre-line">
          {text}
        </p>
      )}
      {items && items.length > 0 && (
        <ul className="space-y-1.5 text-[13.5px] leading-[1.65] text-[#2A2825]">
          {items.map((item, idx) => (
            <li key={idx} className="pl-3.5 relative">
              <span
                className="absolute left-0 top-[9px] w-1 h-1 rounded-full bg-[#B5AFA4]"
                aria-hidden="true"
              />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function SummaryTab({
  summary,
  checkingCache,
  loading,
  errorMessage,
  onGenerate,
  onOpenSettings,
}: SummaryTabProps) {
  if (loading) {
    return (
      <div className="py-12 text-center text-[13px] text-[#8C877E]">
        正在提炼论文阅读卡…
      </div>
    );
  }

  if (!summary && checkingCache) {
    return (
      <div className="py-12 text-center text-[13px] text-[#9B968D]">
        正在加载已保存总结…
      </div>
    );
  }

  if (!summary) {
    return (
      <div className="py-10 space-y-4">
        <p className="text-[13px] leading-[1.65] text-[#6E6A63]">
          基于当前论文的摘要与正文前几页，提炼核心问题、方法、贡献、局限与前置知识。
        </p>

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

        <button
          type="button"
          onClick={() => onGenerate(false)}
          className="px-3.5 py-1.5 text-[13px] rounded-md bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] transition-colors"
        >
          生成总结
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6 pb-6">
      <div className="flex items-center justify-between pb-2 border-b border-[#ECE9E2]">
        <span className="text-[12px] text-[#8C877E]">
          {summary.cached ? "已缓存阅读卡" : "刚刚生成"}
        </span>
        <button
          type="button"
          onClick={() => onGenerate(true)}
          className="text-[12px] text-[#6E6A63] hover:text-[#1B1A18] transition-colors"
        >
          重新生成
        </button>
      </div>

      {errorMessage && (
        <p className="text-[12.5px] text-[#8F3A2B]">{errorMessage}</p>
      )}

      <SummarySection title="核心问题" text={summary.problem} />
      <SummarySection title="核心方法" text={summary.method} />
      <SummarySection title="主要贡献" items={summary.contributions} />
      <SummarySection title="局限与边界" items={summary.limitations} />
      <SummarySection title="前置知识" items={summary.prerequisites} />
    </div>
  );
}
