import { useRef, useState, type DragEvent, type FormEvent } from "react";

interface SeedDropZoneProps {
  onSubmit: (payload: {
    file: File | null;
    identifier: string;
    goal: string;
  }) => Promise<void>;
  isSubmitting: boolean;
  errorMessage: string | null;
}

export function SeedDropZone({
  onSubmit,
  isSubmitting,
  errorMessage,
}: SeedDropZoneProps) {
  const [file, setFile] = useState<File | null>(null);
  const [identifier, setIdentifier] = useState("");
  const [goal, setGoal] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const canSubmit = !isSubmitting && (file !== null || identifier.trim().length > 0);

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (!isDragging) {
      setIsDragging(true);
    }
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
    const dropped = event.dataTransfer.files?.[0];
    if (dropped && (dropped.type === "application/pdf" || dropped.name.toLowerCase().endsWith(".pdf"))) {
      setFile(dropped);
    }
  };

  const handleFormSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!canSubmit) {
      return;
    }
    await onSubmit({
      file,
      identifier: identifier.trim(),
      goal: goal.trim(),
    });
  };

  return (
    <main className="min-h-screen flex flex-col items-center justify-center px-6 py-16">
      <div className="w-full max-w-[520px]">
        <div className="mb-8 text-center">
          <span className="font-paper-serif text-[17px] tracking-wide text-[#5C5852]">
            PaperReader
          </span>
        </div>

        <form
          onSubmit={handleFormSubmit}
          className="bg-white border border-[#E5E2DC] rounded-xl transition-colors"
        >
          <div
            role="button"
            tabIndex={0}
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            className={`px-6 py-9 text-center cursor-pointer transition-colors rounded-t-xl ${
              isDragging ? "bg-[#F4F1EA]" : "hover:bg-[#FCFBF8]"
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept="application/pdf,.pdf"
              className="hidden"
              onChange={(e) => {
                const picked = e.target.files?.[0] ?? null;
                setFile(picked);
              }}
            />

            {file ? (
              <div className="flex items-center justify-between gap-3 text-left">
                <div className="min-w-0">
                  <p className="text-[14px] text-[#1B1A18] truncate">{file.name}</p>
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setFile(null);
                    if (fileInputRef.current) {
                      fileInputRef.current.value = "";
                    }
                  }}
                  className="text-[13px] text-[#7A756D] hover:text-[#1B1A18] px-1.5 py-0.5 shrink-0"
                  aria-label="移除 PDF"
                >
                  移除
                </button>
              </div>
            ) : (
              <p className="text-[14px] text-[#5C5852]">
                拖入 PDF，或<span className="text-[#1B1A18] underline underline-offset-4 decoration-[#CFCBC3] ml-1">选择文件</span>
              </p>
            )}
          </div>

          <div className="border-t border-[#ECE9E2] px-6 py-4">
            <input
              type="text"
              value={identifier}
              onChange={(e) => setIdentifier(e.target.value)}
              placeholder="粘贴 arXiv ID、链接或 DOI"
              disabled={isSubmitting}
              className="w-full text-[14px] text-[#1B1A18] placeholder:text-[#A39E95] bg-transparent outline-none"
            />
          </div>

          <div className="border-t border-[#ECE9E2] px-6 py-4">
            <input
              type="text"
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="想弄懂什么（可选）"
              disabled={isSubmitting}
              className="w-full text-[14px] text-[#1B1A18] placeholder:text-[#A39E95] bg-transparent outline-none"
            />
          </div>

          <div className="border-t border-[#ECE9E2] px-6 py-3.5 flex items-center justify-between gap-4">
            <div className="min-w-0 flex-1">
              {errorMessage && (
                <p className="text-[13px] text-[#8F3A2B] truncate" title={errorMessage}>
                  {errorMessage}
                </p>
              )}
            </div>

            <button
              type="submit"
              disabled={!canSubmit}
              className="px-4 py-1.5 text-[13px] rounded-md bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] disabled:opacity-35 disabled:cursor-not-allowed transition-opacity shrink-0"
            >
              {isSubmitting ? "导入中…" : "进入阅读"}
            </button>
          </div>
        </form>
      </div>
    </main>
  );
}
