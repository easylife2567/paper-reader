import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
} from "react";
import {
  GlobalWorkerOptions,
  TextLayer,
  getDocument,
  type PDFDocumentProxy,
} from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

import { SelectionPopover } from "./SelectionPopover";
import type { ReadingStatus } from "../types/api";

GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface PdfReaderProps {
  paperId: string;
  pdfUrl: string;
  initialPage: number;
  jumpRequest: { page: number; seq: number } | null;
  readingStatus: ReadingStatus;
  onPageChange: (page: number) => void;
  onMarkStatus: (status: ReadingStatus) => void;
  onTranslateSelection: (text: string) => void;
  onAskSelection: (text: string) => void;
  onExpandSelection: (text: string) => void;
}

interface PdfPageCanvasProps {
  pdfDoc: PDFDocumentProxy;
  pageNumber: number;
  scale: number;
  estimatedWidth: number;
  estimatedHeight: number;
  highlighted: boolean;
  onMountElement: (pageNumber: number, el: HTMLDivElement | null) => void;
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  scale,
  estimatedWidth,
  estimatedHeight,
  highlighted,
  onMountElement,
}: PdfPageCanvasProps) {
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const textLayerRef = useRef<HTMLDivElement | null>(null);
  const [isVisible, setIsVisible] = useState(pageNumber <= 3);
  const [dims, setDims] = useState<{ width: number; height: number }>({
    width: Math.round(estimatedWidth * scale),
    height: Math.round(estimatedHeight * scale),
  });

  useEffect(() => {
    setDims({
      width: Math.round(estimatedWidth * scale),
      height: Math.round(estimatedHeight * scale),
    });
  }, [estimatedWidth, estimatedHeight, scale]);

  useEffect(() => {
    const el = wrapperRef.current;
    onMountElement(pageNumber, el);
    return () => onMountElement(pageNumber, null);
  }, [pageNumber, onMountElement]);

  useEffect(() => {
    const el = wrapperRef.current;
    if (!el) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setIsVisible(true);
        }
      },
      { rootMargin: "700px 0px" },
    );

    observer.observe(el);
    return () => observer.disconnect();
  }, [pageNumber]);

  useEffect(() => {
    if (!isVisible) return;

    let cancelled = false;
    let renderTask: { cancel: () => void; promise: Promise<void> } | null = null;
    let textLayerInstance: TextLayer | null = null;

    const renderPage = async () => {
      try {
        const page = await pdfDoc.getPage(pageNumber);
        if (cancelled) return;

        const viewport = page.getViewport({ scale });
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const cssWidth = Math.floor(viewport.width);
        const cssHeight = Math.floor(viewport.height);

        setDims((prev) =>
          prev.width === cssWidth && prev.height === cssHeight
            ? prev
            : { width: cssWidth, height: cssHeight },
        );

        const canvas = canvasRef.current;
        if (!canvas || cancelled) return;

        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${cssWidth}px`;
        canvas.style.height = `${cssHeight}px`;

        const ctx = canvas.getContext("2d");
        if (!ctx || cancelled) return;

        renderTask = page.render({
          canvas,
          canvasContext: ctx,
          viewport,
          transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined,
        });
        await renderTask.promise;
        if (cancelled) return;

        const textContainer = textLayerRef.current;
        if (textContainer) {
          textContainer.innerHTML = "";
          const textContent = await page.getTextContent();
          if (cancelled) return;

          textLayerInstance = new TextLayer({
            textContentSource: textContent,
            container: textContainer,
            viewport,
          });
          await textLayerInstance.render();
        }
      } catch (err) {
        if (cancelled) return;
        const name = err instanceof Error ? err.name : "";
        if (name !== "RenderingCancelledException") {
          console.error(`Failed to render page ${pageNumber}:`, err);
        }
      }
    };

    void renderPage();

    return () => {
      cancelled = true;
      renderTask?.cancel();
      textLayerInstance?.cancel();
    };
  }, [pdfDoc, pageNumber, scale, isVisible]);

  const layerStyle = {
    "--total-scale-factor": scale,
    "--scale-factor": scale,
  } as CSSProperties;

  return (
    <div
      ref={wrapperRef}
      data-page-number={pageNumber}
      style={{ width: `${dims.width}px`, height: `${dims.height}px` }}
      className={`relative mx-auto bg-white shadow-[0_1px_4px_rgba(27,26,24,0.06)] transition-shadow duration-500 ${
        highlighted ? "ring-2 ring-[#8C7B60]/50" : "ring-1 ring-[#E6E2DA]/80"
      }`}
    >
      <canvas ref={canvasRef} className="block" />
      <div ref={textLayerRef} style={layerStyle} className="textLayer" />
    </div>
  );
}

const MIN_SCALE = 0.65;
const MAX_SCALE = 2.2;
const SCALE_STEP = 0.15;

export function PdfReader({
  paperId,
  pdfUrl,
  initialPage,
  jumpRequest,
  readingStatus,
  onPageChange,
  onMarkStatus,
  onTranslateSelection,
  onAskSelection,
  onExpandSelection,
}: PdfReaderProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const pageElementsRef = useRef<Map<number, HTMLDivElement>>(new Map());
  const restoredForPaperRef = useRef<string | null>(null);

  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState(0);
  const [baseSize, setBaseSize] = useState<{ width: number; height: number }>({
    width: 612,
    height: 792,
  });
  const [scale, setScale] = useState(1.15);
  const [currentPage, setCurrentPage] = useState(Math.max(1, initialPage));
  const [pageInput, setPageInput] = useState(String(Math.max(1, initialPage)));
  const [highlightedPage, setHighlightedPage] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const registerPageElement = useCallback(
    (pageNumber: number, el: HTMLDivElement | null) => {
      if (el) {
        pageElementsRef.current.set(pageNumber, el);
      } else {
        pageElementsRef.current.delete(pageNumber);
      }
    },
    [],
  );

  // Load PDF document when paperId/pdfUrl changes
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setErrorMessage(null);
    setPdfDoc(null);
    setNumPages(0);
    restoredForPaperRef.current = null;
    const safeStart = Math.max(1, initialPage);
    setCurrentPage(safeStart);
    setPageInput(String(safeStart));

    const loadingTask = getDocument({ url: pdfUrl, withCredentials: true });

    loadingTask.promise
      .then(async (doc) => {
        if (cancelled) {
          void doc.destroy();
          return;
        }
        const firstPage = await doc.getPage(1);
        if (cancelled) {
          void doc.destroy();
          return;
        }
        const vp = firstPage.getViewport({ scale: 1 });
        setBaseSize({ width: vp.width, height: vp.height });

        // Fit comfortably inside container width on first load (works in both full and 45% compare panes)
        const containerWidth = scrollRef.current?.clientWidth ?? 640;
        const targetWidth = Math.max(320, Math.min(820, containerWidth - 56));
        const fitScale = Math.max(
          MIN_SCALE,
          Math.min(1.5, Number((targetWidth / vp.width).toFixed(2))),
        );
        setScale(fitScale);
        setNumPages(doc.numPages);
        setPdfDoc(doc);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setLoading(false);
        setErrorMessage(
          err instanceof Error ? `PDF 加载失败：${err.message}` : "PDF 加载失败",
        );
      });

    return () => {
      cancelled = true;
      void loadingTask.destroy();
    };
    // Only reload when paperId or pdfUrl changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paperId, pdfUrl]);

  // Cleanup previous PDF document on unmount / change
  useEffect(() => {
    return () => {
      if (pdfDoc) {
        void pdfDoc.destroy();
      }
    };
  }, [pdfDoc]);

  const scrollToPage = useCallback(
    (targetPage: number, highlight = false) => {
      if (numPages <= 0) return;
      const clamped = Math.max(1, Math.min(numPages, targetPage));
      const doScroll = () => {
        const el = pageElementsRef.current.get(clamped);
        if (el) {
          el.scrollIntoView({ behavior: "smooth", block: "start" });
          return true;
        }
        return false;
      };
      if (!doScroll()) {
        window.requestAnimationFrame(() => {
          doScroll();
        });
      }
      setCurrentPage(clamped);
      setPageInput(String(clamped));
      if (highlight) {
        setHighlightedPage(clamped);
        window.setTimeout(() => {
          setHighlightedPage((prev) => (prev === clamped ? null : prev));
        }, 1600);
      }
    },
    [numPages],
  );

  // Restore saved last_page once document & placeholders are ready
  useEffect(() => {
    if (!pdfDoc || numPages <= 0) return;
    if (restoredForPaperRef.current === paperId) return;
    restoredForPaperRef.current = paperId;

    const target = Math.max(1, Math.min(numPages, initialPage));
    if (target > 1) {
      window.requestAnimationFrame(() => {
        const el = pageElementsRef.current.get(target);
        if (el) {
          el.scrollIntoView({ behavior: "auto", block: "start" });
        }
      });
    }
  }, [pdfDoc, numPages, paperId, initialPage]);

  // Handle external page jump requests (e.g. clicking [p.4] in Ask AI)
  useEffect(() => {
    if (!jumpRequest || numPages <= 0) return;
    scrollToPage(jumpRequest.page, true);
  }, [jumpRequest, numPages, scrollToPage]);

  // Track current visible page on scroll
  useEffect(() => {
    const container = scrollRef.current;
    if (!container || numPages <= 0) return;

    let rafId: number | null = null;
    const computeCurrentPage = () => {
      rafId = null;
      const containerRect = container.getBoundingClientRect();
      const probeY = containerRect.top + containerRect.height * 0.28;

      let bestPage = currentPage;
      let bestDistance = Number.POSITIVE_INFINITY;

      pageElementsRef.current.forEach((el, pageNum) => {
        const rect = el.getBoundingClientRect();
        if (rect.top <= probeY && rect.bottom >= probeY) {
          bestPage = pageNum;
          bestDistance = 0;
        } else if (bestDistance > 0) {
          const dist = Math.min(Math.abs(rect.top - probeY), Math.abs(rect.bottom - probeY));
          if (dist < bestDistance) {
            bestDistance = dist;
            bestPage = pageNum;
          }
        }
      });

      setCurrentPage((prev) => {
        if (prev !== bestPage) {
          setPageInput(String(bestPage));
          return bestPage;
        }
        return prev;
      });
    };

    const handleScroll = () => {
      if (rafId === null) {
        rafId = window.requestAnimationFrame(computeCurrentPage);
      }
    };

    container.addEventListener("scroll", handleScroll, { passive: true });
    return () => {
      container.removeEventListener("scroll", handleScroll);
      if (rafId !== null) window.cancelAnimationFrame(rafId);
    };
  }, [numPages, currentPage]);

  // Debounced sync of currentPage back to parent / backend
  useEffect(() => {
    if (!pdfDoc || numPages <= 0) return;
    const timer = window.setTimeout(() => {
      onPageChange(currentPage);
    }, 700);
    return () => window.clearTimeout(timer);
  }, [currentPage, pdfDoc, numPages, onPageChange]);

  const handlePageSubmit = (event: FormEvent) => {
    event.preventDefault();
    const parsed = Number.parseInt(pageInput.trim(), 10);
    if (!Number.isNaN(parsed)) {
      scrollToPage(parsed, false);
    } else {
      setPageInput(String(currentPage));
    }
  };

  const adjustScale = (delta: number) => {
    setScale((prev) => {
      const next = Math.max(MIN_SCALE, Math.min(MAX_SCALE, Number((prev + delta).toFixed(2))));
      return next;
    });
  };

  const isCompleted = readingStatus === "mastered" || readingStatus === "skimmed";

  return (
    <div className="flex flex-col h-full min-h-0 bg-[#F3F1EC] relative">
      <div
        ref={scrollRef}
        className="flex-1 min-h-0 overflow-y-auto px-6 py-7 space-y-5"
      >
        {loading && (
          <div className="h-full flex items-center justify-center text-[13.5px] text-[#8C877E]">
            正在准备论文页面…
          </div>
        )}

        {!loading && errorMessage && (
          <div className="h-full flex items-center justify-center">
            <p className="text-[13.5px] text-[#8F3A2B]">{errorMessage}</p>
          </div>
        )}

        {!loading &&
          !errorMessage &&
          pdfDoc &&
          Array.from({ length: numPages }, (_, idx) => idx + 1).map((pageNumber) => (
            <PdfPageCanvas
              key={`${paperId}-${pageNumber}`}
              pdfDoc={pdfDoc}
              pageNumber={pageNumber}
              scale={scale}
              estimatedWidth={baseSize.width}
              estimatedHeight={baseSize.height}
              highlighted={highlightedPage === pageNumber}
              onMountElement={registerPageElement}
            />
          ))}
      </div>

      <SelectionPopover
        containerRef={scrollRef}
        onTranslate={onTranslateSelection}
        onAsk={onAskSelection}
        onExpandLiterature={onExpandSelection}
      />

      {/* Quiet minimal bottom bar */}
      <div className="h-10 shrink-0 bg-[#FAF9F6] border-t border-[#E6E2DA] px-4 flex items-center justify-between text-[12.5px] text-[#6E6A63] select-none">
        <div className="flex items-center gap-3">
          <form onSubmit={handlePageSubmit} className="flex items-center gap-1.5 tabular-nums">
            <span className="text-[#8C877E]">p.</span>
            <input
              type="text"
              inputMode="numeric"
              value={pageInput}
              onChange={(e) => setPageInput(e.target.value)}
              onBlur={() => setPageInput(String(currentPage))}
              aria-label="当前页码"
              className="w-9 text-center bg-transparent border-b border-transparent focus:border-[#B5AFA4] text-[#1B1A18] outline-none py-0.5"
            />
            <span className="text-[#A39E95]">/ {numPages || "–"}</span>
          </form>

          <span className="h-3 w-px bg-[#E0DCD3]" aria-hidden="true" />

          <div className="flex items-center gap-1 tabular-nums">
            <button
              type="button"
              onClick={() => adjustScale(-SCALE_STEP)}
              className="w-6 h-6 rounded hover:bg-[#EFECE5] hover:text-[#1B1A18] transition-colors flex items-center justify-center"
              title="缩小"
              aria-label="缩小"
            >
              −
            </button>
            <span className="w-11 text-center text-[#5C5852]">
              {Math.round(scale * 100)}%
            </span>
            <button
              type="button"
              onClick={() => adjustScale(SCALE_STEP)}
              className="w-6 h-6 rounded hover:bg-[#EFECE5] hover:text-[#1B1A18] transition-colors flex items-center justify-center"
              title="放大"
              aria-label="放大"
            >
              +
            </button>
          </div>
        </div>

        {/* Quiet completion settlement strip */}
        <div className="flex items-center gap-2.5 text-[12px]">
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
            <span className="text-[#9B968D]">
              {readingStatus === "mastered" ? "已精读 · 推荐已同步" : "已略读 · 推荐已同步"}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
