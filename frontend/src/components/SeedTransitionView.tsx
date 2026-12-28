import type { Paper, SeedImportResult } from "../types/api";

interface SeedTransitionViewProps {
  result: SeedImportResult;
  onReset: () => void;
}

function formatYearVenue(paper: Paper): string {
  const parts: string[] = [];
  if (paper.year) {
    parts.push(String(paper.year));
  }
  if (paper.venue) {
    parts.push(paper.venue);
  }
  return parts.join(" · ") || "未知出处";
}

function formatAuthors(authors: string[]): string {
  if (authors.length === 0) {
    return "";
  }
  if (authors.length <= 4) {
    return authors.join(", ");
  }
  return `${authors.slice(0, 4).join(", ")} 等`;
}

export function SeedTransitionView({ result, onReset }: SeedTransitionViewProps) {
  const { seed_paper: seed, citation_stats: stats, topic, backward_papers, forward_papers, warnings } =
    result;

  const backwardPreview = backward_papers.slice(0, 5);
  const forwardPreview = forward_papers.slice(0, 5);

  return (
    <div className="min-h-screen flex flex-col">
      <header className="w-full max-w-[820px] mx-auto px-6 pt-8 pb-4 flex items-center justify-between">
        <span className="font-paper-serif text-[15px] text-[#5C5852]">PaperReader</span>
        <button
          type="button"
          onClick={onReset}
          className="text-[13px] text-[#6E6A63] hover:text-[#1B1A18] transition-colors"
        >
          返回重新导入
        </button>
      </header>

      <main className="w-full max-w-[820px] mx-auto px-6 py-12 flex-1">
        <section className="pb-10 border-b border-[#E5E2DC]">
          <h1 className="font-paper-serif text-[26px] leading-[1.35] font-medium text-[#1B1A18]">
            {seed.title}
          </h1>

          <p className="mt-3 text-[14px] text-[#6E6A63]">{formatYearVenue(seed)}</p>

          {seed.authors.length > 0 && (
            <p className="mt-1.5 text-[13px] text-[#8A857C]">{formatAuthors(seed.authors)}</p>
          )}

          {topic.goal && (
            <p className="mt-5 pl-3.5 border-l border-[#D6D2C9] text-[14px] text-[#4C4943]">
              {topic.goal}
            </p>
          )}

          {warnings.length > 0 && (
            <p className="mt-4 text-[13px] text-[#8A6D46]">{warnings[0]}</p>
          )}
        </section>

        <section className="pt-10 grid grid-cols-1 md:grid-cols-2 gap-12">
          <div>
            <div className="flex items-baseline justify-between pb-3 border-b border-[#ECE9E2]">
              <h2 className="text-[13px] font-medium tracking-wide text-[#5C5852]">往前回溯</h2>
              <span className="text-[13px] tabular-nums text-[#8A857C]">
                {stats.backward_count} 篇
              </span>
            </div>

            {backwardPreview.length > 0 ? (
              <ul className="divide-y divide-[#F0EDE6]">
                {backwardPreview.map((paper) => (
                  <li key={paper.id} className="py-3.5">
                    <p className="text-[14px] leading-[1.45] text-[#1B1A18]">{paper.title}</p>
                    <p className="mt-1 text-[12px] text-[#8A857C]">{formatYearVenue(paper)}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="py-5 text-[13px] text-[#A39E95]">暂无往回引用记录</p>
            )}
          </div>

          <div>
            <div className="flex items-baseline justify-between pb-3 border-b border-[#ECE9E2]">
              <h2 className="text-[13px] font-medium tracking-wide text-[#5C5852]">往后演进</h2>
              <span className="text-[13px] tabular-nums text-[#8A857C]">
                {stats.forward_count} 篇
              </span>
            </div>

            {forwardPreview.length > 0 ? (
              <ul className="divide-y divide-[#F0EDE6]">
                {forwardPreview.map((paper) => (
                  <li key={paper.id} className="py-3.5">
                    <p className="text-[14px] leading-[1.45] text-[#1B1A18]">{paper.title}</p>
                    <p className="mt-1 text-[12px] text-[#8A857C]">{formatYearVenue(paper)}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="py-5 text-[13px] text-[#A39E95]">暂无往后被引记录</p>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
