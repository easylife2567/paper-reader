import { useRef, useState } from "react";

import {
  formatAuthors,
  formatQuestionDirection,
  formatYearVenue,
  isApiKeyMissingError,
} from "../lib/format";
import type {
  DigestFigure,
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
  onJumpToFigure?: (
    page: number,
    bbox?: [number, number, number, number],
    pageWidth?: number,
    pageHeight?: number,
  ) => void;
  onToggleCompare: () => void;
  onFetchArxivPdf: () => Promise<void>;
  onUploadPdf: (file: File) => Promise<void>;
  onExpandItem: (req: DigestExpandRequest) => Promise<void>;
  onMarkStatus: (status: ReadingStatus) => void;
  onAskSelection: (text: string) => void;
  onExpandSelection: (text: string) => void;
  onOpenSettings: () => void;
}

function formatFigureLabelZh(label: string, fallbackIdx: number): string {
  const match = label.match(/(\d+)/);
  if (match?.[1]) {
    return `图 ${match[1]}`;
  }
  return label.trim() || `图 ${fallbackIdx + 1}`;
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
          className="font-sans text-[11.5px] leading-none tabular-nums text-[#8C7B60] hover:text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7BFA9] transition-colors cursor-pointer"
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
    <h2 className="flex items-baseline gap-2.5 text-[12px] tracking-[0.12em] text-[#8C877E] font-medium mb-5 select-none">
      <span className="font-paper-serif text-[13px] text-[#B5AEA2] tabular-nums">
        {index}
      </span>
      <span className="font-paper-serif text-[13.5px] tracking-[0.06em] text-[#6E6A63]">
        {title}
      </span>
    </h2>
  );
}

function EditorialFigureCard({
  figure,
  index,
  onJump,
}: {
  figure: DigestFigure;
  index: number;
  onJump: (figure: DigestFigure) => void;
}) {
  const [imageFailed, setImageFailed] = useState(false);
  if (imageFailed || !figure.url) return null;

  const zhLabel = formatFigureLabelZh(figure.label, index);

  return (
    <figure className="mt-7 mb-2 space-y-3">
      <div
        role="button"
        tabIndex={0}
        onClick={() => onJump(figure)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onJump(figure);
          }
        }}
        title={`点击对照原文第 ${figure.page} 页并定位该图`}
        className="group relative bg-[#F5F3EE]/80 border border-[#E6E2DA] hover:border-[#CFC8BB] rounded-[4px] p-3 sm:p-4 transition-colors cursor-pointer"
      >
        <img
          src={figure.url}
          alt={figure.caption || `${zhLabel}（第 ${figure.page} 页）`}
          loading="lazy"
          onError={() => setImageFailed(true)}
          className="block mx-auto max-h-[440px] w-auto max-w-full object-contain bg-white rounded-[2px]"
        />
      </div>

      <figcaption className="space-y-1.5 px-0.5">
        <div className="flex flex-wrap items-baseline justify-between gap-2 text-[12.5px] text-[#8C877E]">
          <span className="font-paper-serif tracking-[0.02em] text-[#6E6A63]">
            {zhLabel} · 第 {figure.page} 页
          </span>
          <button
            type="button"
            onClick={() => onJump(figure)}
            className="text-[12px] text-[#8C7B60] hover:text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7BFA9] transition-colors cursor-pointer select-none"
          >
            对照原文 [p.{figure.page}]
          </button>
        </div>

        {figure.explanation && (
          <p className="font-paper-serif text-[14.5px] leading-[1.82] font-normal text-[#383632] whitespace-pre-line">
            {figure.explanation}
          </p>
        )}

        {figure.focus && (
          <p className="font-paper-serif text-[13.5px] leading-[1.78] font-normal text-[#6E6A63]">
            <span className="text-[#8C7B60]">看图重点：</span>
            {figure.focus}
          </p>
        )}
      </figcaption>
    </figure>
  );
}

function InlineFigureList({
  figures,
  onJump,
}: {
  figures: DigestFigure[];
  onJump: (figure: DigestFigure) => void;
}) {
  if (!figures.length) return null;
  return (
    <div className="space-y-6">
      {figures.map((fig, idx) => (
        <EditorialFigureCard
          key={fig.id || `${fig.page}-${idx}`}
          figure={fig}
          index={idx}
          onJump={onJump}
        />
      ))}
    </div>
  );
}

function DigestSkeleton() {
  return (
    <div className="pt-8 space-y-9 animate-pulse" aria-live="polite">
      <p className="font-paper-serif text-[14px] text-[#8C877E]">
        正在深度精读论文，提炼核心创新、实验设计与原文核心插图…
      </p>

      <div className="border-l-2 border-[#E2DDD2] pl-5 space-y-2.5 py-1">
        <div className="h-4 w-5/6 rounded bg-[#ECE8DF]" />
        <div className="h-4 w-3/4 rounded bg-[#ECE8DF]" />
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
  onJumpToFigure,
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

  const handleFigureJump = (figure: DigestFigure) => {
    const validBbox: [number, number, number, number] | undefined =
      Array.isArray(figure.bbox) && figure.bbox.length === 4
        ? [figure.bbox[0], figure.bbox[1], figure.bbox[2], figure.bbox[3]]
        : undefined;
    if (onJumpToFigure) {
      onJumpToFigure(
        figure.page,
        validBbox,
        figure.page_width || undefined,
        figure.page_height || undefined,
      );
    } else {
      onJumpToPage(figure.page);
    }
  };

  const isCompleted = readingStatus === "mastered" || readingStatus === "skimmed";
  const isCompare = layoutMode === "compare";
  const hasPdfActionsBusy = fetchingPdf || uploadingPdf;

  const innovations = digest?.innovations ?? [];
  const expDesign = digest?.experiment_design ?? null;
  const hasExperimentDesign = Boolean(
    expDesign &&
      (expDesign.datasets ||
        expDesign.baselines ||
        expDesign.metrics ||
        expDesign.setup ||
        expDesign.ablation_note),
  );
  const takeaways = digest?.takeaways ?? null;
  const hasTakeaways = Boolean(takeaways && (takeaways.text || takeaways.next_focus));
  const allFigures = digest?.figures ?? [];
  const hasInnovations = innovations.length > 0;
  const hasIntuition = Boolean(digest?.intuition?.text);
  const hasProblem = Boolean(digest?.problem?.text);
  const hasMethodSteps = Boolean(digest?.method_steps?.length);
  const hasKeyResults = Boolean(digest?.key_results?.length);
  const hasLimitations = Boolean(digest?.limitations?.length);
  const hasPrerequisites = Boolean(digest?.prerequisites?.length);
  const hasFollowUps = Boolean(digest?.follow_up_questions?.length);

  // Legacy compact cache indicator (no innovations, no experiment_design, no figures)
  const isLegacyCompactCache = Boolean(
    digest && !hasInnovations && !hasExperimentDesign && allFigures.length === 0,
  );

  // Group extracted figures into the most relevant editorial sections, with lossless fallback
  const problemFigures = allFigures.filter((f) => f.section === "problem");
  const methodFigures = allFigures.filter((f) => f.section === "method");
  const resultsFigures = allFigures.filter((f) => f.section === "results");
  const placedIds = new Set<string>();

  const takeFigures = (list: DigestFigure[]): DigestFigure[] => {
    const out: DigestFigure[] = [];
    for (const f of list) {
      if (!placedIds.has(f.id)) {
        placedIds.add(f.id);
        out.push(f);
      }
    }
    return out;
  };

  const figuresAfterProblem = hasProblem ? takeFigures(problemFigures) : [];
  const figuresAfterInnovations =
    !hasProblem && (hasInnovations || hasIntuition) ? takeFigures(problemFigures) : [];
  const figuresAfterMethod = hasMethodSteps ? takeFigures(methodFigures) : [];
  const figuresAfterResults = hasKeyResults
    ? takeFigures([
        ...resultsFigures,
        ...allFigures.filter((f) => !placedIds.has(f.id)),
      ])
    : [];
  const remainingFigures = allFigures.filter((f) => !placedIds.has(f.id));

  // Sequential section numbering without gaps
  let sectionCounter = 0;
  const nextSectionIndex = () => {
    sectionCounter += 1;
    return String(sectionCounter).padStart(2, "0");
  };

  const problemIdx = hasProblem ? nextSectionIndex() : null;
  const innovationIdx = hasInnovations || hasIntuition ? nextSectionIndex() : null;
  const methodIdx = hasMethodSteps ? nextSectionIndex() : null;
  const expIdx = hasExperimentDesign ? nextSectionIndex() : null;
  const resultsIdx = hasKeyResults ? nextSectionIndex() : null;
  const fallbackFigsIdx = !hasKeyResults && remainingFigures.length > 0 ? nextSectionIndex() : null;
  const limitationsIdx = hasLimitations ? nextSectionIndex() : null;
  const takeawaysIdx = hasTakeaways ? nextSectionIndex() : null;
  const prereqIdx = hasPrerequisites ? nextSectionIndex() : null;
  const followupIdx = hasFollowUps ? nextSectionIndex() : null;

  const experimentRows = expDesign
    ? [
        { label: "数据集", value: expDesign.datasets },
        { label: "对比基线", value: expDesign.baselines },
        { label: "评估指标", value: expDesign.metrics },
        { label: "实验设置", value: expDesign.setup },
        { label: "消融设计", value: expDesign.ablation_note },
      ].filter((row) => Boolean(row.value))
    : [];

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
        <article className="max-w-[70ch] mx-auto pb-20">
          {/* Editorial masthead: Year/Venue + Serif Title + Authors */}
          <header className="pb-7 border-b border-[#ECE9E2]">
            <p className="text-[12.5px] text-[#8C877E] tabular-nums tracking-[0.01em]">
              {formatYearVenue(paper)}
              {paper.arxiv_id ? ` · arXiv:${paper.arxiv_id}` : ""}
            </p>

            <h1
              className={`mt-2.5 font-paper-serif font-medium text-[#1B1A18] tracking-[-0.01em] ${
                isCompare
                  ? "text-[22px] sm:text-[25px] leading-[1.32]"
                  : "text-[25px] sm:text-[30px] leading-[1.3]"
              }`}
            >
              {paper.title}
            </h1>

            {paper.authors.length > 0 && (
              <p className="mt-3 font-paper-serif text-[13.5px] leading-relaxed text-[#6E6A63]">
                {formatAuthors(paper.authors, 10)}
              </p>
            )}

            {/* Standfirst / Core conclusion in unified serif */}
            {digest && digest.one_liner && !loading && (
              <p className="mt-7 pl-5 border-l-2 border-[#C7BFA9] font-paper-serif font-normal text-[16.5px] sm:text-[17px] leading-[1.82] text-[#1B1A18] whitespace-pre-line">
                {digest.one_liner}
              </p>
            )}

            {/* Quiet meta/action line when digest exists */}
            {digest && !loading && (
              <div className="mt-6 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-[12.5px] text-[#8C877E]">
                <span>
                  {digest.source === "full_text"
                    ? "全文中文精读 · 点击插图或页码对照原文"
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
                      重新生成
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

            {/* Quiet upgrade hint for legacy compact cached digests */}
            {isLegacyCompactCache && !loading && (
              <p className="mt-4 pt-3.5 border-t border-[#F0EDE6] font-paper-serif text-[13.5px] leading-[1.7] text-[#8C7B60]">
                当前为早期精简版，点击
                <button
                  type="button"
                  onClick={() => onGenerate(true)}
                  className="mx-0.5 text-[#1B1A18] underline underline-offset-4 decoration-[#C7BFA9] hover:text-[#5C5852] transition-colors cursor-pointer"
                >
                  「重新生成」
                </button>
                获取完整实验细节与核心插图。
              </p>
            )}

            {pdfActionError && (
              <p className="mt-3 text-[12.5px] text-[#8F3A2B]">{pdfActionError}</p>
            )}
          </header>

          {/* State 1: Generating skeleton */}
          {loading && <DigestSkeleton />}

          {/* State 2: Quiet read-only cache check */}
          {!loading && !digest && checkingCache && (
            <div className="py-16 text-center font-paper-serif text-[14px] text-[#9B968D]">
              正在读取已缓存精读…
            </div>
          )}

          {/* State 3: Empty state before first generation */}
          {!loading && !digest && !checkingCache && (
            <div className="pt-10 space-y-10">
              <div className="py-6 text-center space-y-4">
                <p className="font-paper-serif text-[15px] leading-[1.82] text-[#5C5852] max-w-[48ch] mx-auto">
                  {paper.has_pdf
                    ? "将这篇论文整理为深度中文精读，拆解核心创新、方法细节、实验设计与论文关键插图，并与原文页码联动。"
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
                  <h2 className="font-paper-serif text-[13px] tracking-[0.08em] text-[#8C877E] font-medium mb-3.5">
                    原文摘要
                  </h2>
                  <p className="font-paper-serif text-[15.5px] leading-[1.85] font-normal text-[#3A3834] whitespace-pre-line">
                    {paper.abstract}
                  </p>
                </section>
              )}
            </div>
          )}

          {/* State 4: Full editorial serif digest body */}
          {!loading && digest && (
            <div className="pt-10 space-y-11 font-paper-serif text-[15.5px] leading-[1.85] font-normal text-[#2A2825]">
              {errorMessage && (
                <div className="font-sans space-y-1">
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

              {/* Core Problem */}
              {hasProblem && problemIdx && (
                <section>
                  <SectionHeading index={problemIdx} title="核心问题" />
                  <p className="whitespace-pre-line">
                    {digest.problem.text}
                    <PageAnchors
                      pages={digest.problem.pages}
                      onJumpToPage={onJumpToPage}
                    />
                  </p>
                  <InlineFigureList
                    figures={figuresAfterProblem}
                    onJump={handleFigureJump}
                  />
                </section>
              )}

              {/* Innovations & Design Motivation (falls back gracefully to legacy intuition) */}
              {(hasInnovations || hasIntuition) && innovationIdx && (
                <section className={problemIdx ? "pt-9 border-t border-[#EFECE5]" : ""}>
                  <SectionHeading
                    index={innovationIdx}
                    title={hasInnovations ? "创新与动机" : "核心直觉"}
                  />

                  {hasIntuition && (
                    <p
                      className={`whitespace-pre-line ${
                        hasInnovations ? "mb-6 text-[#3A3834]" : ""
                      }`}
                    >
                      {digest.intuition.text}
                      <PageAnchors
                        pages={digest.intuition.pages}
                        onJumpToPage={onJumpToPage}
                      />
                    </p>
                  )}

                  {hasInnovations && (
                    <ol className="space-y-6">
                      {innovations.map((item, idx) => (
                        <li
                          key={idx}
                          className="grid grid-cols-[1.6rem_1fr] gap-2 items-baseline"
                        >
                          <span className="text-[14.5px] text-[#A39E95] tabular-nums select-none">
                            {idx + 1}.
                          </span>
                          <div className="space-y-2">
                            {item.title && (
                              <h3 className="text-[16px] font-medium leading-[1.55] text-[#1B1A18]">
                                {item.title}
                                {!item.detail && !item.vs_prior && (
                                  <PageAnchors
                                    pages={item.pages}
                                    onJumpToPage={onJumpToPage}
                                  />
                                )}
                              </h3>
                            )}
                            {item.detail && (
                              <p className="text-[15.5px] leading-[1.85] text-[#2A2825] whitespace-pre-line">
                                {item.detail}
                                {!item.vs_prior && (
                                  <PageAnchors
                                    pages={item.pages}
                                    onJumpToPage={onJumpToPage}
                                  />
                                )}
                              </p>
                            )}
                            {item.vs_prior && (
                              <p className="pl-3.5 border-l border-[#DDD7CB] text-[14.5px] leading-[1.82] text-[#55524C] whitespace-pre-line">
                                <span className="text-[#8C7B60]">对比旧方案：</span>
                                {item.vs_prior}
                                <PageAnchors
                                  pages={item.pages}
                                  onJumpToPage={onJumpToPage}
                                />
                              </p>
                            )}
                          </div>
                        </li>
                      ))}
                    </ol>
                  )}

                  <InlineFigureList
                    figures={figuresAfterInnovations}
                    onJump={handleFigureJump}
                  />
                </section>
              )}

              {/* Method Breakdown */}
              {hasMethodSteps && methodIdx && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index={methodIdx} title="方法拆解" />
                  <ol className="space-y-6">
                    {digest.method_steps.map((step, idx) => (
                      <li
                        key={idx}
                        className="grid grid-cols-[1.6rem_1fr] gap-2 items-baseline"
                      >
                        <span className="text-[14.5px] text-[#A39E95] tabular-nums select-none">
                          {idx + 1}.
                        </span>
                        <div className="space-y-1.5">
                          {step.title && (
                            <h3 className="text-[16px] font-medium leading-[1.55] text-[#1B1A18]">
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
                            <p className="text-[15.5px] leading-[1.85] text-[#302E2A] whitespace-pre-line">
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
                  <InlineFigureList
                    figures={figuresAfterMethod}
                    onJump={handleFigureJump}
                  />
                </section>
              )}

              {/* Experiment Design */}
              {hasExperimentDesign && expDesign && expIdx && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <div className="flex items-baseline justify-between gap-2">
                    <SectionHeading index={expIdx} title="实验设计" />
                    {expDesign.pages.length > 0 && (
                      <PageAnchors
                        pages={expDesign.pages}
                        onJumpToPage={onJumpToPage}
                      />
                    )}
                  </div>

                  <dl className="divide-y divide-[#F0EDE6]">
                    {experimentRows.map((row) => (
                      <div
                        key={row.label}
                        className="py-3.5 first:pt-0 last:pb-0 grid grid-cols-1 sm:grid-cols-[5.5rem_1fr] gap-y-1 sm:gap-x-5 items-baseline"
                      >
                        <dt className="text-[13.5px] text-[#7A756D] tracking-[0.04em]">
                          {row.label}
                        </dt>
                        <dd className="text-[15px] leading-[1.84] text-[#2A2825] whitespace-pre-line">
                          {row.value}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </section>
              )}

              {/* Key Results */}
              {hasKeyResults && resultsIdx && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index={resultsIdx} title="主要结果" />
                  <ul className="divide-y divide-[#F0EDE6]">
                    {digest.key_results.map((item, idx) => (
                      <li key={idx} className="py-4 first:pt-0 last:pb-0 space-y-1.5">
                        {item.finding && (
                          <p className="text-[16px] font-medium leading-[1.65] text-[#1B1A18]">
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
                          <p className="text-[15px] leading-[1.84] text-[#45423D] whitespace-pre-line">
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
                  <InlineFigureList
                    figures={figuresAfterResults}
                    onJump={handleFigureJump}
                  />
                </section>
              )}

              {/* Fallback figures section if no key_results section existed */}
              {fallbackFigsIdx && remainingFigures.length > 0 && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index={fallbackFigsIdx} title="核心插图" />
                  <InlineFigureList
                    figures={remainingFigures}
                    onJump={handleFigureJump}
                  />
                </section>
              )}

              {/* Limitations & Boundaries */}
              {hasLimitations && limitationsIdx && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index={limitationsIdx} title="局限与边界" />
                  <ul className="space-y-3.5">
                    {digest.limitations.map((item, idx) => (
                      <li
                        key={idx}
                        className="pl-5 relative text-[15.5px] leading-[1.84] text-[#35332F]"
                      >
                        <span
                          className="absolute left-0 top-[2px] text-[#B5AEA2] select-none"
                          aria-hidden="true"
                        >
                          ·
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

              {/* Takeaways & Next Focus */}
              {hasTakeaways && takeaways && takeawaysIdx && (
                <section className="pt-9 border-t border-[#EFECE5] space-y-4">
                  <SectionHeading index={takeawaysIdx} title="启发与后续" />
                  {takeaways.text && (
                    <p className="whitespace-pre-line text-[#2A2825]">
                      {takeaways.text}
                    </p>
                  )}
                  {takeaways.next_focus && (
                    <p className="pl-4 border-l-2 border-[#D8D1C4] text-[15px] leading-[1.84] text-[#4A4741] whitespace-pre-line">
                      <span className="text-[#8C7B60]">值得继续追问：</span>
                      {takeaways.next_focus}
                    </p>
                  )}
                </section>
              )}

              {/* Prerequisites */}
              {hasPrerequisites && prereqIdx && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index={prereqIdx} title="前置概念" />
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
                          className="group py-3.5 first:pt-0 last:pb-0 flex items-start justify-between gap-4"
                        >
                          <div className="min-w-0 space-y-1">
                            <p className="text-[15.5px] font-medium leading-[1.6] text-[#1B1A18]">
                              {item.concept}
                              {!item.why && (
                                <PageAnchors
                                  pages={item.pages}
                                  onJumpToPage={onJumpToPage}
                                />
                              )}
                            </p>
                            {item.why && (
                              <p className="text-[14.5px] leading-[1.8] text-[#55524C]">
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
                            className={`font-sans shrink-0 pt-1 text-[12px] transition-opacity ${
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
                </section>
              )}

              {/* Follow-up Questions */}
              {hasFollowUps && followupIdx && (
                <section className="pt-9 border-t border-[#EFECE5]">
                  <SectionHeading index={followupIdx} title="延伸疑问" />
                  <ul className="divide-y divide-[#F0EDE6]">
                    {digest.follow_up_questions.map((item, idx) => {
                      const reqKey = `followup-${idx}`;
                      const isBusy = expandingKey === reqKey;
                      const isDone = Boolean(expandedKeys[reqKey]);
                      const dirLabel = formatQuestionDirection(item.direction);

                      return (
                        <li
                          key={reqKey}
                          className="group py-3.5 first:pt-0 last:pb-0 flex items-start justify-between gap-4"
                        >
                          <div className="min-w-0 space-y-1">
                            <p className="text-[15.5px] leading-[1.78] text-[#2A2825]">
                              {item.question}
                            </p>
                            {dirLabel && (
                              <p className="font-sans text-[12px] text-[#9B968D]">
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
                            className={`font-sans shrink-0 pt-1 text-[12px] transition-opacity ${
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
              {readingStatus === "mastered" ? "已精读 · 文献树已同步" : "已略读 · 文献树已同步"}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
