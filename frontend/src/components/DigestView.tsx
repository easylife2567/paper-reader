import { useRef, useState } from "react";

import {
  formatAuthors,
  formatQuestionDirection,
  formatYearVenue,
  isApiKeyMissingError,
} from "../lib/format";
import type {
  LayoutMode,
  Paper,
  PaperDigest,
  QuestionDirection,
  ReadingStatus,
} from "../types/api";
import { SelectionPopover } from "./SelectionPopover";

export interface DigestExpandRequest {
  key: string;
  question: string;
  direction: QuestionDirection;
  quoteSnippet?: string | null;
}

interface DigestViewProps {
  paper: Paper;
  digest: PaperDigest | null;
  checkingCache: boolean;
  loading: boolean;
  errorMessage: string | null;
  layoutMode: LayoutMode;
  readingStatus: ReadingStatus;
  expandingKey: string | null;
  expandedKeys: Record<string, boolean>;
  onGenerate: (refresh: boolean) => void;
  onJumpToPage: (page: number) => void;
  onToggleCompare: () => void;
  onFetchArxivPdf: () => Promise<void>;
  onUploadPdf: (file: File) => Promise<void>;
  onExpandItem: (req: DigestExpandRequest) => Promise<void>;
  onMarkStatus: (status: ReadingStatus) => void;
  onAskSelection: (text: string) => void;
  onExpandSelection: (text: string) => void;
  onOpenSettings: () => void;
}

function PageAnchors({
  pages,
  onJumpToPage,
}: {
  pages: number[];
  onJumpToPage: (page: number) => void;
}) {
  if (!pages || pages.length === 0) return null;

  return (
    <span className="inline-flex items-baseline gap-1 ml-1.5 select-none">
      {pages.map((page) => (
        <button
          key={page}
          type="button"
          onClick={() => onJumpToPage(page)}
          title={`对照原文第 ${page} 页`}
          className="text-[12px] leading-none tabular-nums text-[#8C7B60] hover:text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7BFA9] transition-colors cursor-pointer"
        >
          [p.{page}]
        </button>
      ))}
    </span>
  );
}

function SectionHeading({
  index,
  title,
}: {
  index: string;
  title: string;
}) {
  return (
    <h2 className="flex items-baseline gap-2.5 text-[12px] tracking-[0.12em] text-[#8C877E] font-medium mb-4 select-none">
      <span className="font-paper-serif text-[13px] text-[#B5AEA2] tabular-nums">
        {index}
      </span>
      <span>{title}</span>
    </h2>
  );
}

function DigestSkeleton() {
  return (
    <div className="pt-8 space-y-9 animate-pulse" aria-live="polite">
      <p className="text-[13px] text-[#8C877E]">
        正在深度精读论文，提炼核心逻辑与原文页码锚点…
      </p>

      <div className="border-l-2 border-[#E2DDD2] pl-5 space-y-2.5 py-1">
        <div className="h-4 w-5/6 rounded bg-[#ECE8DF]" />
        <div className="h-4 w-3/5 rounded bg-[#ECE8DF]" />
      </div>

      <div className="space-y-3 pt-2">
        <div className="h-3 w-20 rounded bg-[#EFECE5]" />
        <div className="h-3.5 w-full rounded bg-[#ECE8DF]" />
        <div className="h-3.5 w-11/12 rounded bg-[#ECE8DF]" />
        <div className="h-3.5 w-4/5 rounded bg-[#ECE8DF]" />
      </div>

      <div className="space-y-3">
        <div className="h-3 w-24 rounded bg-[#EFECE5]" />
        <div className="h-3.5 w-full rounded bg-[#ECE8DF]" />
        <div className="h-3.5 w-5/6 rounded bg-[#ECE8DF]" />
      </div>

      <div className="space-y-3">
        <div className="h-3 w-20 rounded bg-[#EFECE5]" />
        <div className="h-3.5 w-3/4 rounded bg-[#ECE8DF]" />
        <div className="h-3.5 w-full rounded bg-[#ECE8DF]" />
        <div className="h-3.5 w-2/3 rounded bg-[#ECE8DF]" />
      </div>
    </div>
  );
}

export function DigestView({
  paper,
  digest,
  checkingCache,
  loading,
  errorMessage,
  layoutMode,
  readingStatus,
  expandingKey,
  expandedKeys,
  onGenerate,
  onJumpToPage,
  onToggleCompare,
  onFetchArxivPdf,
  onUploadPdf,
  onExpandItem,
  onMarkStatus,
  onAskSelection,
  onExpandSelection,
  onOpenSettings,
}: DigestViewProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [fetchingPdf, setFetchingPdf] = useState(false);
  const [uploadingPdf, setUploadingPdf] = useState(false);
  const [pdfActionError, setPdfActionError] = useState<string | null>(null);

  const handleFetchPdf = async () => {
    setPdfActionError(null);
    setFetchingPdf(true);
    try {
      await onFetchArxivPdf();
    } catch (err) {
      setPdfActionError(err instanceof Error ? err.message : "获取 PDF 失败");
    } finally {
      setFetchingPdf(false);
    }
  };

  const handleUploadFile = async (file: File | null) => {
    if (!file) return;
    setPdfActionError(null);
    setUploadingPdf(true);
    try {
      await onUploadPdf(file);
    } catch (err) {
      setPdfActionError(err instanceof Error ? err.message : "上传 PDF 失败");
    } finally {
      setUploadingPdf(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const isCompleted = readingStatus === "mastered" || readingStatus === "skimmed";
  const isCompare = layoutMode === "compare";
  const hasPdfActionsBusy = fetchingPdf || uploadingPdf;

  const hasPrerequisites = Boolean(digest?.prerequisites?.length);
  const hasFollowUps = Boolean(digest?.follow_up_questions?.length);

  return (
    <div className="flex flex-col h-full min-h-0 bg-[#FAF9F6] relative">
      <input
        ref={fileInputRef}
        type="file"
        accept="application/pdf,.pdf"
        className="hidden"
        onChange={(e) => void handleUploadFile(e.target.files?.[0] ?? null)}
      />

      <div
        ref={scrollRef}
        className={`flex-1 min-h-0 overflow-y-auto ${
          isCompare ? "px-7 sm:px-10 py-9" : "px-8 sm:px-14 py-11 sm:py-14"
        }`}
      >
        <article className="max-w-[68ch] mx-auto pb-16">
          {/* Editorial masthead: Year/Venue + Serif Title + Authors */}
          <header className="pb-7 border-b border-[#ECE9E2]">
            <p className="text-[12.5px] text-[#8C877E] tabular-nums tracking-[0.01em]">
              {formatYearVenue(paper)}
              {paper.arxiv_id ? ` · arXiv:${paper.arxiv_id}` : ""}
            </p>

            <h1
              className={`mt-2.5 font-paper-serif font-medium text-[#1B1A18] tracking-[-0.01em] ${
                isCompare
                  ? "text-[23px] sm:text-[26px] leading-[1.32]"
                  : "text-[26px] sm:text-[30px] leading-[1.3]"
              }`}
            >
              {paper.title}
            </h1>

            {paper.authors.length > 0 && (
              <p className="mt-3 text-[13.5px] leading-relaxed text-[#6E6A63]">
                {formatAuthors(paper.authors, 10)}
              </p>
            )}

            {/* One-liner standfirst when digest is ready */}
            {digest && digest.one_liner && !loading && (
              <p className="mt-7 pl-5 border-l-2 border-[#C7BFA9] font-paper-serif text-[17px] sm:text-[18px] leading-[1.72] text-[#1B1A18]">
                {digest.one_liner}
              </p>
            )}

            {/* Quiet meta/action line when digest exists */}
            {digest && !loading && (
              <div className="mt-6 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-[12.5px] text-[#8C877E]">
                <span>
                  {digest.source === "full_text"
                    ? "全文中文精读 · 点击页码锚点对照原文"
                    : "当前基于摘要生成，获取 PDF 后可重生成全文精读"}
                </span>

                <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1">
                  {digest.source === "abstract_only" && !paper.has_pdf && (
                    <>
                      {paper.arxiv_id && (
                        <button
                          type="button"
                          disabled={hasPdfActionsBusy}
                          onClick={() => void handleFetchPdf()}
                          className="text-[#4C4943] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] disabled:opacity-45 transition-colors"
                        >
                          {fetchingPdf ? "获取中…" : "获取 PDF"}
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={hasPdfActionsBusy}
                        onClick={() => fileInputRef.current?.click()}
                        className="text-[#4C4943] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] disabled:opacity-45 transition-colors"
                      >
                        {uploadingPdf ? "上传中…" : "上传 PDF"}
                      </button>
                    </>
                  )}

                  {digest.source === "abstract_only" && paper.has_pdf && (
                    <button
                      type="button"
                      onClick={() => onGenerate(true)}
                      className="text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7BFA9] transition-colors"
                    >
                      基于全文重新生成
                    </button>
                  )}

                  {digest.source === "full_text" && (
                    <button
                      type="button"
                      onClick={() => onGenerate(true)}
                      className="text-[#6E6A63] hover:text-[#1B1A18] transition-colors"
                    >
                      基于全文重新生成
                    </button>
                  )}

                  {digest.source === "abstract_only" && !paper.has_pdf && (
                    <button
                      type="button"
                      onClick={() => onGenerate(true)}
                      className="text-[#6E6A63] hover:text-[#1B1A18] transition-colors"
                    >
                      重新生成
                    </button>
                  )}

                  {!isCompare && (
                    <button
                      type="button"
                      onClick={onToggleCompare}
                      className="text-[#6E6A63] hover:text-[#1B1A18] transition-colors"
                    >
                      对照原文
                    </button>
                  )}
                </div>
              </div>
            )}

            {pdfActionError && (
              <p className="mt-3 text-[12.5px] text-[#8F3A2B]">{pdfActionError}</p>
            )}
          </header>

          {/* State 1: Generating skeleton */}
          {loading && <DigestSkeleton />}

          {/* State 2: Quiet read-only cache check */}
          {!loading && !digest && checkingCache && (
            <div className="py-16 text-center text-[13px] text-[#9B968D]">
              正在读取已缓存精读…
            </div>
          )}

          {/* State 3: Empty state before first generation */}
          {!loading && !digest && !checkingCache && (
            <div className="pt-10 space-y-10">
              <div className="py-6 text-center space-y-4">
                <p className="text-[14px] leading-[1.75] text-[#5C5852] max-w-[46ch] mx-auto">
                  {paper.has_pdf
                    ? "将这篇论文提炼为中文结构化精读，涵盖核心问题、直觉、方法拆解、关键结论与可跳转的原文页码。"
                    : "当前尚未关联本地 PDF，可先基于摘要生成轻量中文导读，或先获取 PDF 再生成全文精读。"}
                </p>

                {errorMessage && (
                  <div className="space-y-1.5 pt-1">
                    <p className="text-[13px] text-[#8F3A2B]">{errorMessage}</p>
                    {isApiKeyMissingError(errorMessage) && (
                      <button
                        type="button"
                        onClick={onOpenSettings}
                        className="text-[13px] text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
                      >
                        前往设置配置 API Key
                      </button>
                    )}
                  </div>
                )}

                <div className="pt-1 flex flex-col items-center gap-3">
                  <button
                    type="button"
                    onClick={() => onGenerate(false)}
                    className="px-5 py-2.5 text-[13.5px] rounded-md bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] transition-colors"
                  >
                    生成文献精读
                  </button>

                  {!paper.has_pdf && (
                    <div className="flex items-center gap-3 text-[12.5px] text-[#7A756D]">
                      {paper.arxiv_id && (
                        <button
                          type="button"
                          disabled={hasPdfActionsBusy}
                          onClick={() => void handleFetchPdf()}
                          className="hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] disabled:opacity-45 transition-colors"
                        >
                          {fetchingPdf ? "正在获取 PDF…" : "从 arXiv 获取 PDF"}
                        </button>
                      )}
                      {paper.arxiv_id && <span className="text-[#DCD7CE]">·</span>}
                      <button
                        type="button"
                        disabled={hasPdfActionsBusy}
                        onClick={() => fileInputRef.current?.click()}
                        className="hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] disabled:opacity-45 transition-colors"
                      >
                        {uploadingPdf ? "上传中…" : "上传本地 PDF"}
                      </button>
                    </div>
                  )}
                </div>
              </div>

              {paper.abstract && (
                <section className="pt-8 border-t border-[#EFECE5]">
                  <h2 className="text-[12px] tracking-[0.12em] text-[#8C877E] font-medium mb-3.5">
                    原文摘要
                  </h2>
                  <p className="font-paper-serif text-[15.5px] leading-[1.85] text-[#3A3834] whitespace-pre-line">
                    {paper.abstract}
                  </p>
                </section>
              )}
            </div>
          )}

          {/* State 4: Full editorial digest body */}
          {!loading && digest && (
            <div className="pt-9 space-y-11">
              {errorMessage && (
                <div className="space-y-1">
                  <p className="text-[13px] text-[#8F3A2B]">{errorMessage}</p>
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

              {/* 1. Core Problem */}
              {digest.problem.text && (
                <section>
                  <SectionHeading index="01" title="核心问题" />
                  <p className="text-[15.5px] leading-[1.88] text-[#2A2825] whitespace-pre-line">
                    {digest.problem.text}
                    <PageAnchors
                      pages={digest.problem.pages}
                      onJumpToPage={onJumpToPage}
                    />
                  </p>
                </section>
              )}

              {/* 2. Core Intuition */}
              {digest.intuition.text && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index="02" title="核心直觉" />
                  <p className="text-[15.5px] leading-[1.88] text-[#2A2825] whitespace-pre-line">
                    {digest.intuition.text}
                    <PageAnchors
                      pages={digest.intuition.pages}
                      onJumpToPage={onJumpToPage}
                    />
                  </p>
                </section>
              )}

              {/* 3. Method Breakdown */}
              {digest.method_steps.length > 0 && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index="03" title="方法拆解" />
                  <ol className="space-y-6">
                    {digest.method_steps.map((step, idx) => (
                      <li key={idx} className="grid grid-cols-[1.75rem_1fr] gap-2 items-baseline">
                        <span className="font-paper-serif text-[15px] text-[#A39E95] tabular-nums select-none">
                          {idx + 1}.
                        </span>
                        <div className="space-y-1.5">
                          {step.title && (
                            <h3 className="text-[15.5px] font-medium leading-[1.55] text-[#1B1A18]">
                              {step.title}
                              {!step.detail && (
                                <PageAnchors
                                  pages={step.pages}
                                  onJumpToPage={onJumpToPage}
                                />
                              )}
                            </h3>
                          )}
                          {step.detail && (
                            <p className="text-[15px] leading-[1.85] text-[#35332F] whitespace-pre-line">
                              {step.detail}
                              <PageAnchors
                                pages={step.pages}
                                onJumpToPage={onJumpToPage}
                              />
                            </p>
                          )}
                        </div>
                      </li>
                    ))}
                  </ol>
                </section>
              )}

              {/* 4. Key Experimental Results & Findings */}
              {digest.key_results.length > 0 && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index="04" title="关键实验与结论" />
                  <ul className="divide-y divide-[#F0EDE6]">
                    {digest.key_results.map((item, idx) => (
                      <li key={idx} className="py-4 first:pt-0 last:pb-0 space-y-1.5">
                        {item.finding && (
                          <p className="text-[15.5px] font-medium leading-[1.65] text-[#1B1A18]">
                            {item.finding}
                            {!item.evidence && (
                              <PageAnchors
                                pages={item.pages}
                                onJumpToPage={onJumpToPage}
                              />
                            )}
                          </p>
                        )}
                        {item.evidence && (
                          <p className="text-[14.5px] leading-[1.8] text-[#55524C] whitespace-pre-line">
                            {item.evidence}
                            <PageAnchors
                              pages={item.pages}
                              onJumpToPage={onJumpToPage}
                            />
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {/* 5. Limitations & Implicit Assumptions */}
              {digest.limitations.length > 0 && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index="05" title="局限与隐含假设" />
                  <ul className="space-y-3.5">
                    {digest.limitations.map((item, idx) => (
                      <li
                        key={idx}
                        className="pl-5 relative text-[15px] leading-[1.82] text-[#35332F]"
                      >
                        <span
                          className="absolute left-0 top-[2px] text-[#B5AEA2] select-none"
                          aria-hidden="true"
                        >
                          —
                        </span>
                        <span>{item.point}</span>
                        <PageAnchors
                          pages={item.pages}
                          onJumpToPage={onJumpToPage}
                        />
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {/* 6. Prerequisites & Follow-up Questions */}
              {(hasPrerequisites || hasFollowUps) && (
                <section className="pt-9 border-t border-[#EFECE5] space-y-8">
                  <SectionHeading index="06" title="前置概念与延伸疑问" />

                  {hasPrerequisites && (
                    <div className="space-y-3">
                      <h3 className="text-[12.5px] text-[#7A756D] font-medium">
                        前置概念
                      </h3>
                      <ul className="divide-y divide-[#F0EDE6]">
                        {digest.prerequisites.map((item, idx) => {
                          const reqKey = `prereq-${idx}`;
                          const isBusy = expandingKey === reqKey;
                          const isDone = Boolean(expandedKeys[reqKey]);
                          const queryText = item.why
                            ? `前置概念「${item.concept}」：${item.why}`
                            : `前置概念：${item.concept}`;

                          return (
                            <li
                              key={reqKey}
                              className="group py-3.5 first:pt-1 flex items-start justify-between gap-4"
                            >
                              <div className="min-w-0 space-y-1">
                                <p className="text-[15px] font-medium leading-[1.6] text-[#1B1A18]">
                                  {item.concept}
                                  {!item.why && (
                                    <PageAnchors
                                      pages={item.pages}
                                      onJumpToPage={onJumpToPage}
                                    />
                                  )}
                                </p>
                                {item.why && (
                                  <p className="text-[14px] leading-[1.75] text-[#5C5852]">
                                    {item.why}
                                    <PageAnchors
                                      pages={item.pages}
                                      onJumpToPage={onJumpToPage}
                                    />
                                  </p>
                                )}
                              </div>

                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() =>
                                  void onExpandItem({
                                    key: reqKey,
                                    question: queryText,
                                    direction: "backward",
                                    quoteSnippet: item.concept,
                                  })
                                }
                                className={`shrink-0 pt-1 text-[12px] transition-opacity ${
                                  isDone
                                    ? "text-[#8C877E] opacity-100"
                                    : isBusy
                                      ? "text-[#8C877E] opacity-100"
                                      : "text-[#7A756D] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] opacity-75 group-hover:opacity-100 focus:opacity-100"
                                }`}
                              >
                                {isBusy ? "拓展中…" : isDone ? "已拓展" : "拓展文献"}
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  )}

                  {hasFollowUps && (
                    <div className="space-y-3">
                      <h3 className="text-[12.5px] text-[#7A756D] font-medium">
                        延伸疑问
                      </h3>
                      <ul className="divide-y divide-[#F0EDE6]">
                        {digest.follow_up_questions.map((item, idx) => {
                          const reqKey = `followup-${idx}`;
                          const isBusy = expandingKey === reqKey;
                          const isDone = Boolean(expandedKeys[reqKey]);
                          const dirLabel = formatQuestionDirection(item.direction);

                          return (
                            <li
                              key={reqKey}
                              className="group py-3.5 first:pt-1 flex items-start justify-between gap-4"
                            >
                              <div className="min-w-0 space-y-1">
                                <p className="text-[15px] leading-[1.72] text-[#2A2825]">
                                  {item.question}
                                </p>
                                {dirLabel && (
                                  <p className="text-[12px] text-[#9B968D]">
                                    {dirLabel}
                                  </p>
                                )}
                              </div>

                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() =>
                                  void onExpandItem({
                                    key: reqKey,
                                    question: item.question,
                                    direction: item.direction,
                                  })
                                }
                                className={`shrink-0 pt-1 text-[12px] transition-opacity ${
                                  isDone
                                    ? "text-[#8C877E] opacity-100"
                                    : isBusy
                                      ? "text-[#8C877E] opacity-100"
                                      : "text-[#7A756D] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] opacity-75 group-hover:opacity-100 focus:opacity-100"
                                }`}
                              >
                                {isBusy ? "拓展中…" : isDone ? "已拓展" : "拓展文献"}
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  )}
                </section>
              )}
            </div>
          )}
        </article>
      </div>

      {/* Text selection popover: Ask AI & Expand Literature (no Translate on Chinese digest) */}
      <SelectionPopover
        containerRef={scrollRef}
        showTranslate={false}
        onAsk={onAskSelection}
        onExpandLiterature={onExpandSelection}
      />

      {/* Quiet minimal bottom status bar */}
      <div className="h-10 shrink-0 bg-[#FAF9F6] border-t border-[#E6E2DA] px-5 flex items-center justify-between text-[12px] text-[#8C877E] select-none">
        <span>
          {isCompare
            ? "原文对照模式 · 按 Esc 收起原文"
            : "精读模式 · 划选文字可问 AI 或拓展文献"}
        </span>

        <div className="flex items-center gap-2.5">
          {!isCompleted ? (
            <>
              <span className="text-[#9B968D] hidden sm:inline">读完了？</span>
              <button
                type="button"
                onClick={() => onMarkStatus("skimmed")}
                className="text-[#6E6A63] hover:text-[#1B1A18] transition-colors"
              >
                标为略读
              </button>
              <span className="text-[#D6D2C9]">·</span>
              <button
                type="button"
                onClick={() => onMarkStatus("mastered")}
                className="text-[#1B1A18] hover:underline underline-offset-4 decoration-[#B8B2A7] transition-colors"
              >
                标为精读
              </button>
            </>
          ) : (
            <span>
              {readingStatus === "mastered" ? "已精读 · 推荐已同步" : "已略读 · 推荐已同步"}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
