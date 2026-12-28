import { useEffect, useState, type RefObject } from "react";

interface SelectionState {
  text: string;
  x: number;
  y: number;
}

interface SelectionPopoverProps {
  containerRef: RefObject<HTMLElement | null>;
  onTranslate?: (text: string) => void;
  onAsk: (text: string) => void;
  onExpandLiterature: (text: string) => void;
  showTranslate?: boolean;
}

export function SelectionPopover({
  containerRef,
  onTranslate,
  onAsk,
  onExpandLiterature,
  showTranslate = true,
}: SelectionPopoverProps) {
  const [selection, setSelection] = useState<SelectionState | null>(null);

  useEffect(() => {
    const updateFromSelection = () => {
      const container = containerRef.current;
      if (!container) return;

      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        setSelection(null);
        return;
      }

      const rawText = sel.toString().replace(/\s+/g, " ").trim();
      if (rawText.length < 2) {
        setSelection(null);
        return;
      }

      const range = sel.getRangeAt(0);
      const ancestor = range.commonAncestorContainer;
      if (!container.contains(ancestor)) {
        setSelection(null);
        return;
      }

      const rect = range.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) {
        setSelection(null);
        return;
      }

      const clampedX = Math.max(120, Math.min(window.innerWidth - 120, rect.left + rect.width / 2));
      const preferAbove = rect.top > 72;
      const y = preferAbove ? rect.top - 10 : rect.bottom + 42;

      setSelection({
        text: rawText.slice(0, 1200),
        x: clampedX,
        y,
      });
    };

    const handleMouseUp = () => {
      window.setTimeout(updateFromSelection, 10);
    };

    const handleKeyUp = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSelection(null);
        return;
      }
      if (event.shiftKey) {
        updateFromSelection();
      }
    };

    const handleScroll = () => {
      setSelection(null);
    };

    const handleMouseDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest("[data-selection-popover='true']")) {
        return;
      }
      setSelection(null);
    };

    const container = containerRef.current;
    document.addEventListener("mouseup", handleMouseUp);
    document.addEventListener("keyup", handleKeyUp);
    document.addEventListener("mousedown", handleMouseDown);
    container?.addEventListener("scroll", handleScroll, { passive: true });

    return () => {
      document.removeEventListener("mouseup", handleMouseUp);
      document.removeEventListener("keyup", handleKeyUp);
      document.removeEventListener("mousedown", handleMouseDown);
      container?.removeEventListener("scroll", handleScroll);
    };
  }, [containerRef]);

  if (!selection) {
    return null;
  }

  const clearSelection = () => {
    window.getSelection()?.removeAllRanges();
    setSelection(null);
  };

  return (
    <div
      data-selection-popover="true"
      style={{
        left: `${selection.x}px`,
        top: `${selection.y}px`,
        transform: "translate(-50%, -100%)",
      }}
      className="fixed z-50 flex items-center bg-[#1E1D1B] text-[#FAF9F6] rounded-full px-1.5 py-1 shadow-[0_8px_24px_rgba(27,26,24,0.22)] text-[12.5px] select-none"
    >
      {showTranslate && onTranslate && (
        <>
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              const text = selection.text;
              clearSelection();
              onTranslate(text);
            }}
            className="px-2.5 py-1 rounded-full hover:bg-white/12 transition-colors"
          >
            翻译
          </button>
          <span className="w-px h-3 bg-white/18" aria-hidden="true" />
        </>
      )}
      <button
        type="button"
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => {
          const text = selection.text;
          clearSelection();
          onAsk(text);
        }}
        className="px-2.5 py-1 rounded-full hover:bg-white/12 transition-colors"
      >
        问 AI
      </button>
      <span className="w-px h-3 bg-white/18" aria-hidden="true" />
      <button
        type="button"
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => {
          const text = selection.text;
          clearSelection();
          onExpandLiterature(text);
        }}
        className="px-2.5 py-1 rounded-full hover:bg-white/12 transition-colors"
      >
        拓展文献
      </button>
    </div>
  );
}
