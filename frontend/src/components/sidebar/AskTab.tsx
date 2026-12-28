import { useEffect, useRef, useState, type FormEvent } from "react";

import { isApiKeyMissingError } from "../../lib/format";
import type { PaperAskCitation } from "../../types/api";

export interface AskTurn {
  id: string;
  question: string;
  quoteSnippet: string | null;
  answer: string;
  citations: PaperAskCitation[];
}

interface AskTabProps {
  turns: AskTurn[];
  draftQuote: string | null;
  loading: boolean;
  expandingId: string | null;
  errorMessage: string | null;
  hasPdf: boolean;
  onClearDraftQuote: () => void;
  onSubmitQuestion: (question: string, quoteSnippet: string | null) => Promise<void>;
  onJumpToPage: (page: number) => void;
  onExpandFromTurn: (turn: AskTurn) => Promise<void>;
  onOpenSettings: () => void;
}

export function AskTab({
  turns,
  draftQuote,
  loading,
  expandingId,
  errorMessage,
  hasPdf,
  onClearDraftQuote,
  onSubmitQuestion,
  onJumpToPage,
  onExpandFromTurn,
  onOpenSettings,
}: AskTabProps) {
  const [question, setQuestion] = useState("");
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (draftQuote) {
      inputRef.current?.focus();
    }
  }, [draftQuote]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || loading) return;
    const currentQuote = draftQuote;
    setQuestion("");
    await onSubmitQuestion(trimmed, currentQuote);
  };

  return (
    <div className="flex flex-col h-full min-h-0">
      <div className="flex-1 min-h-0 overflow-y-auto space-y-5 pb-4">
        {turns.length === 0 && !loading && (
          <p className="py-8 text-[13px] leading-[1.65] text-[#8C877E]">
            {hasPdf
              ? "围绕当前论文自由提问，回答会基于原文分块检索并附上可点击跳转的页码。"
              : "围绕当前论文摘要提问；获取 PDF 后可支持全文检索与页码跳转。"}
          </p>
        )}

        <div className="divide-y divide-[#EFECE5]">
          {turns.map((turn) => (
            <article key={turn.id} className="py-4 first:pt-1 space-y-2.5">
              {turn.quoteSnippet && (
                <p className="pl-2.5 border-l-2 border-[#E0DCD3] text-[12px] leading-[1.5] text-[#8C877E] line-clamp-2">
                  {turn.quoteSnippet}
                </p>
              )}

              <p className="text-[13.5px] font-medium leading-[1.5] text-[#1B1A18]">
                {turn.question}
              </p>

              <p className="text-[13.5px] leading-[1.72] text-[#2A2825] whitespace-pre-line">
                {turn.answer}
              </p>

              <div className="pt-1 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  {turn.citations.map((cit) => (
                    <button
                      key={`${turn.id}-p-${cit.page}`}
                      type="button"
                      onClick={() => onJumpToPage(cit.page)}
                      title={cit.snippet}
                      className="text-[12px] tabular-nums text-[#5C5852] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] transition-colors"
                    >
                      p.{cit.page}
                    </button>
                  ))}
                </div>

                <button
                  type="button"
                  disabled={expandingId === turn.id}
                  onClick={() => void onExpandFromTurn(turn)}
                  className="text-[12px] text-[#6E6A63] hover:text-[#1B1A18] transition-colors disabled:opacity-45"
                >
                  {expandingId === turn.id ? "正在拓展…" : "以此困惑拓展文献 →"}
                </button>
              </div>
            </article>
          ))}
        </div>

        {loading && (
          <p className="text-[12.5px] text-[#8C877E]">正在检索原文并组织回答…</p>
        )}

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

        <div ref={bottomRef} />
      </div>

      {/* Quiet bottom input */}
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="shrink-0 pt-3 border-t border-[#ECE9E2] space-y-2.5"
      >
        {draftQuote && (
          <div className="flex items-start justify-between gap-2 pl-2.5 border-l-2 border-[#C7C2B8]">
            <p className="text-[12px] leading-[1.45] text-[#6E6A63] line-clamp-2">
              {draftQuote}
            </p>
            <button
              type="button"
              onClick={onClearDraftQuote}
              className="text-[11.5px] text-[#9B968D] hover:text-[#1B1A18] shrink-0"
              aria-label="移除引用"
            >
              ×
            </button>
          </div>
        )}

        <div className="bg-white border border-[#E5E2DC] rounded-lg px-3 py-2 focus-within:border-[#B8B2A7] transition-colors">
          <textarea
            ref={inputRef}
            rows={2}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSubmit(e);
              }
            }}
            placeholder="针对这篇论文提问…（Enter 发送）"
            disabled={loading}
            className="w-full resize-none bg-transparent text-[13px] leading-[1.55] text-[#1B1A18] placeholder:text-[#A39E95] outline-none"
          />
          <div className="flex justify-end pt-1">
            <button
              type="submit"
              disabled={loading || !question.trim()}
              className="text-[12px] text-[#1B1A18] hover:underline underline-offset-4 decoration-[#B8B2A7] disabled:opacity-35"
            >
              发送
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
