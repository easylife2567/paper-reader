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
import type { PdfHighlightTarget, ReadingStatus } from "../types/api";

GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface PdfReaderProps {
  paperId: string;
  pdfUrl: string;
  initialPage: number;
  jumpRequest: { page: number; seq: number } | null;
  highlightTarget?: PdfHighlightTarget | null;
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
  highlightBox: PdfHighlightTarget | null;
  onMountElement: (pageNumber: number, el: HTMLDivElement | null) => void;
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  scale,
  estimatedWidth,
  estimatedHeight,
  highlighted,
  highlightBox,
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

  // Force immediate rendering when a jump/highlight targets this page
  useEffect(() => {
    if (highlighted || highlightBox) {
      setIsVisible(true);
    }
  }, [highlighted, highlightBox]);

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

  let highlightBoxStyle: CSSProperties | null = null;
  if (highlightBox?.bbox && highlightBox.bbox.length === 4) {
    const [x0, y0, x1, y1] = highlightBox.bbox;
    const sx =
      highlightBox.pageWidth && highlightBox.pageWidth > 0
        ? dims.width / highlightBox.pageWidth
        : scale;
    const sy =
      highlightBox.pageHeight && highlightBox.pageHeight > 0
        ? dims.height / highlightBox.pageHeight
        : scale;
    const pad = 4;
    const left = Math.max(0, x0 * sx - pad);
    const top = Math.max(0, y0 * sy - pad);
    const width = Math.max(12, Math.min(dims.width - left, (x1 - x0) * sx + pad * 2));
    const height = Math.max(12, Math.min(dims.height - top, (y1 - y0) * sy + pad * 2));
    highlightBoxStyle = {
      left: `${left}px`,
      top: `${top}px`,
      width: `${width}px`,
      height: `${height}px`,
    };
  }

  return (
    <div
      ref={wrapperRef}
      data-page-number={pageNumber}
      style={{ width: `${dims.width}px`, height: `${dims.height}px` }}
      className={`relative mx-auto bg-white shadow-[0_1px_4px_rgba(27,26,24,0.06)] transition-shadow duration-500 ${
        highlighted && !highlightBoxStyle
          ? "ring-2 ring-[#8C7B60]/50"
          : "ring-1 ring-[#E6E2DA]/80"
      }`}
    >
      <canvas ref={canvasRef} className="block" />
      <div ref={textLayerRef} style={layerStyle} className="textLayer" />
      {highlightBox && highlightBoxStyle && (
        <div
          key={highlightBox.nonce}
          style={highlightBoxStyle}
          aria-hidden="true"
          className="pdf-figure-highlight-box pointer-events-none absolute z-[4] rounded-[3px] border-2 border-[#8C7B60]/85 bg-[#C7BFA9]/18"
        />
      )}
    </div>
  );
}

const MIN_SCALE = 0.65;
const MAX_SCALE = 2.2;
const SCALE_STEP = 0.15;
const HIGHLIGHT_DURATION_MS = 1850;

export function PdfReader({
  paperId,
  pdfUrl,
  initialPage,
  jumpRequest,
  highlightTarget = null,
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
  const highlightTimerRef = useRef<number | null>(null);
  const lastHighlightNonceRef = useRef<number | null>(null);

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
  const [activeHighlight, setActiveHighlight] = useState<PdfHighlightTarget | null>(null);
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

  useEffect(() => {
    return () => {
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
      }
    };
  }, []);

  // Load PDF document when paperId/pdfUrl changes
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setErrorMessage(null);
    setPdfDoc(null);
    setNumPages(0);
    setActiveHighlight(null);
    setHighlightedPage(null);
    restoredForPaperRef.current = null;
    lastHighlightNonceRef.current = null;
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

  const clearHighlightLater = useCallback((pageNum: number, nonce?: number) => {
    if (highlightTimerRef.current !== null) {
      window.clearTimeout(highlightTimerRef.current);
    }
    highlightTimerRef.current = window.setTimeout(() => {
      setHighlightedPage((prev) => (prev === pageNum ? null : prev));
      if (nonce !== undefined) {
        setActiveHighlight((prev) => (prev?.nonce === nonce ? null : prev));
      } else {
        setActiveHighlight(null);
      }
      highlightTimerRef.current = null;
    }, HIGHLIGHT_DURATION_MS);
  }, []);

  const scrollToTarget = useCallback(
    (
      targetPage: number,
      options?: {
        highlight?: boolean;
        target?: PdfHighlightTarget;
      },
    ) => {
      if (numPages <= 0) return;
      const clamped = Math.max(1, Math.min(numPages, targetPage));
      const target = options?.target;

      const doScroll = () => {
        const el = pageElementsRef.current.get(clamped);
        const container = scrollRef.current;
        if (!el || !container) return false;

        if (target?.bbox && target.bbox.length === 4) {
          const refH =
            target.pageHeight && target.pageHeight > 0
              ? target.pageHeight
              : baseSize.height;
          const yRatio = refH > 0 ? Math.max(0, Math.min(1, target.bbox[1] / refH)) : 0;
          const pageRect = el.getBoundingClientRect();
          const containerRect = container.getBoundingClientRect();
          const offsetWithinPage = yRatio * el.clientHeight;
          const desiredTop =
            container.scrollTop +
            (pageRect.top - containerRect.top) +
            offsetWithinPage -
            Math.max(36, container.clientHeight * 0.16);
          container.scrollTo({
            top: Math.max(0, desiredTop),
            behavior: "smooth",
          });
          return true;
        }

        el.scrollIntoView({ behavior: "smooth", block: "start" });
        return true;
      };

      if (!doScroll()) {
        window.requestAnimationFrame(() => {
          doScroll();
        });
      }

      setCurrentPage(clamped);
      setPageInput(String(clamped));

      if (target) {
        const clampedTarget: PdfHighlightTarget = { ...target, page: clamped };
        setHighlightedPage(clamped);
        setActiveHighlight(clampedTarget.bbox?.length === 4 ? clampedTarget : null);
        clearHighlightLater(clamped, clampedTarget.nonce);
      } else if (options?.highlight) {
        setActiveHighlight(null);
        setHighlightedPage(clamped);
        clearHighlightLater(clamped);
      }
    },
    [numPages, baseSize.height, clearHighlightLater],
  );

  // Restore saved last_page once document & placeholders are ready (skip if highlightTarget is taking over)
  useEffect(() => {
    if (!pdfDoc || numPages <= 0) return;
    if (restoredForPaperRef.current === paperId) return;
    restoredForPaperRef.current = paperId;

    if (highlightTarget) return;

    const target = Math.max(1, Math.min(numPages, initialPage));
    if (target > 1) {
      window.requestAnimationFrame(() => {
        const el = pageElementsRef.current.get(target);
        if (el) {
          el.scrollIntoView({ behavior: "auto", block: "start" });
        }
      });
    }
  }, [pdfDoc, numPages, paperId, initialPage, highlightTarget]);

  // Handle external highlightTarget (page + optional bbox pulse)
  useEffect(() => {
    if (!highlightTarget || numPages <= 0) return;
    if (lastHighlightNonceRef.current === highlightTarget.nonce) return;
    lastHighlightNonceRef.current = highlightTarget.nonce;
    scrollToTarget(highlightTarget.page, { highlight: true, target: highlightTarget });
  }, [highlightTarget, numPages, scrollToTarget]);

  // Handle legacy jumpRequest (plain page jump without bbox)
  useEffect(() => {
    if (!jumpRequest || numPages <= 0) return;
    scrollToTarget(jumpRequest.page, { highlight: true });
  }, [jumpRequest, numPages, scrollToTarget]);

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
      scrollToTarget(parsed, { highlight: false });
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
              highlightBox={
                activeHighlight && activeHighlight.page === pageNumber
                  ? activeHighlight
                  : null
              }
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
              {readingStatus === "mastered" ? "已精读 · 文献树已同步" : "已略读 · 文献树已同步"}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
