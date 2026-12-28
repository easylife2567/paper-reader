import { useRef, useState } from "react";

import { formatAuthors, formatYearVenue } from "../lib/format";
import { SelectionPopover } from "./SelectionPopover";
import type { Paper, ReadingStatus } from "../types/api";

interface AbstractPaperViewProps {
  paper: Paper;
  readingStatus: ReadingStatus;
  onFetchArxivPdf: () => Promise<void>;
  onUploadPdf: (file: File) => Promise<void>;
  onMarkStatus: (status: ReadingStatus) => void;
  onTranslateSelection: (text: string) => void;
  onAskSelection: (text: string) => void;
  onExpandSelection: (text: string) => void;
}

export function AbstractPaperView({
  paper,
  readingStatus,
  onFetchArxivPdf,
  onUploadPdf,
  onMarkStatus,
  onTranslateSelection,
  onAskSelection,
  onExpandSelection,
}: AbstractPaperViewProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [fetching, setFetching] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const handleFetch = async () => {
    setErrorMessage(null);
    setFetching(true);
    try {
      await onFetchArxivPdf();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "获取 PDF 失败");
    } finally {
      setFetching(false);
    }
  };

  const handleFileChange = async (file: File | null) => {
    if (!file) return;
    setErrorMessage(null);
    setUploading(true);
    try {
      await onUploadPdf(file);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "上传 PDF 失败");
    } finally {
      setUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const isCompleted = readingStatus === "mastered" || readingStatus === "skimmed";

  return (
    <div className="flex flex-col h-full min-h-0 bg-[#FAF9F6] relative">
      <div ref={scrollRef} className="flex-1 min-h-0 overflow-y-auto px-8 py-14">
        <article className="max-w-[660px] mx-auto">
          <p className="text-[12.5px] text-[#8C877E] tabular-nums">
            {formatYearVenue(paper)}
            {paper.arxiv_id ? ` · arXiv:${paper.arxiv_id}` : ""}
          </p>

          <h2 className="mt-3 font-paper-serif text-[27px] leading-[1.35] font-medium text-[#1B1A18]">
            {paper.title}
          </h2>

          {paper.authors.length > 0 && (
            <p className="mt-3 text-[13.5px] leading-relaxed text-[#6E6A63]">
              {formatAuthors(paper.authors, 8)}
            </p>
          )}

          {/* Quiet PDF actions */}
          <div className="mt-7 pb-8 border-b border-[#ECE9E2] flex flex-wrap items-center gap-3">
            {paper.arxiv_id && (
              <button
                type="button"
                disabled={fetching || uploading}
                onClick={handleFetch}
                className="px-3.5 py-1.5 text-[13px] rounded-md bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] disabled:opacity-45 transition-opacity"
              >
                {fetching ? "正在获取 PDF…" : "从 arXiv 获取 PDF"}
              </button>
            )}

            <input
              ref={fileInputRef}
              type="file"
              accept="application/pdf,.pdf"
              className="hidden"
              onChange={(e) => void handleFileChange(e.target.files?.[0] ?? null)}
            />
            <button
              type="button"
              disabled={fetching || uploading}
              onClick={() => fileInputRef.current?.click()}
              className="px-3.5 py-1.5 text-[13px] rounded-md border border-[#DCD7CE] text-[#3A3834] hover:border-[#ABA59B] hover:text-[#1B1A18] disabled:opacity-45 transition-colors bg-white"
            >
              {uploading ? "上传中…" : "上传本地 PDF"}
            </button>

            {errorMessage && (
              <p className="w-full text-[13px] text-[#8F3A2B] mt-1">{errorMessage}</p>
            )}
          </div>

          <section className="pt-8">
            <h3 className="text-[12px] tracking-wider text-[#8C877E] uppercase">Abstract</h3>
            {paper.abstract ? (
              <p className="mt-3.5 font-paper-serif text-[16.5px] leading-[1.82] text-[#2A2825] whitespace-pre-line">
                {paper.abstract}
              </p>
            ) : (
              <p className="mt-3.5 text-[14px] text-[#9B968D]">
                暂无摘要信息。可获取或上传 PDF 以阅读全文。
              </p>
            )}
          </section>
        </article>
      </div>

      <SelectionPopover
        containerRef={scrollRef}
        onTranslate={onTranslateSelection}
        onAsk={onAskSelection}
        onExpandLiterature={onExpandSelection}
      />

      <div className="h-10 shrink-0 bg-[#FAF9F6] border-t border-[#E6E2DA] px-4 flex items-center justify-between text-[12px] text-[#8C877E] select-none">
        <span>摘要阅读模式 · 划选文字可翻译、提问或拓展文献</span>
        <div className="flex items-center gap-2.5">
          {!isCompleted ? (
            <>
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
            <span>{readingStatus === "mastered" ? "已精读" : "已略读"}</span>
          )}
        </div>
      </div>
    </div>
  );
}
