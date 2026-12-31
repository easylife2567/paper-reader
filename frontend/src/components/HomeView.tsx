import { useRef, useState, type DragEvent, type FormEvent } from "react";

import {
  formatAuthors,
  formatReadingStatus,
  formatYearVenue,
  isSecondaryTier,
} from "../lib/format";
import type {
  HomeOverview,
  HomeSuggestionItem,
  HomeTopicItem,
  Paper,
} from "../types/api";

interface HomeViewProps {
  home: HomeOverview | null;
  loading: boolean;
  displayName?: string | null;
  isImportingSeed: boolean;
  seedError: string | null;
  onImportSeed: (payload: {
    file: File | null;
    identifier: string;
    goal: string;
  }) => Promise<void>;
  onOpenPaper: (topicId: string, paper: Paper) => void;
  onOpenTopic: (topicId: string) => void;
  onOpenTopicTree: (topicId: string) => void;
  onOpenLibrary: () => void;
  onOpenSettings: () => void;
  onRefreshHome: () => void;
}

function getTimeGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 6) return "夜深了";
  if (hour < 11) return "早上好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
}

function formatSuggestionDirection(direction?: string | null): string {
  if (direction === "backward") return "前置回溯";
  if (direction === "forward") return "前沿延伸";
  if (direction === "question") return "疑问拓展";
  return "关联脉络";
}

function getInitialGlyph(displayName?: string | null): string {
  const cleaned = (displayName ?? "").trim();
  if (!cleaned) return "读";
  return Array.from(cleaned)[0]?.toUpperCase() || "读";
}

export function HomeView({
  home,
  loading,
  displayName,
  isImportingSeed,
  seedError,
  onImportSeed,
  onOpenPaper,
  onOpenTopic,
  onOpenTopicTree,
  onOpenLibrary,
  onOpenSettings,
  onRefreshHome,
}: HomeViewProps) {
  const [file, setFile] = useState<File | null>(null);
  const [identifier, setIdentifier] = useState("");
  const [goal, setGoal] = useState("");
  const [showGoalRow, setShowGoalRow] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const canSubmit = !isImportingSeed && (file !== null || identifier.trim().length > 0);
  const greetingPrefix = getTimeGreeting();
  const trimmedName = (displayName ?? "").trim();
  const hero = home?.continue_reading ?? null;
  const recentPapers = home?.recent_papers ?? [];
  const suggestions = home?.next_suggestions ?? [];
  const topics = home?.topics ?? [];
  const libraryCounts = home?.library_counts ?? { favorites: 0, all: 0 };

  const hasWorkspaceContent = Boolean(hero) || topics.length > 0;
  const greetingLine = trimmedName
    ? hasWorkspaceContent
      ? `${greetingPrefix}，${trimmedName}，继续你的研究脉络`
      : `${greetingPrefix}，${trimmedName}，放入一篇论文开始梳理`
    : hasWorkspaceContent
      ? `${greetingPrefix}，继续你的研究脉络`
      : `${greetingPrefix}，放入一篇论文开始梳理`;

  const handleDragOver = (event: DragEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!isDragging) setIsDragging(true);
  };

  const handleDragLeave = (event: DragEvent<HTMLFormElement>) => {
    event.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (event: DragEvent<HTMLFormElement>) => {
    event.preventDefault();
    setIsDragging(false);
    const dropped = event.dataTransfer.files?.[0];
    if (
      dropped &&
      (dropped.type === "application/pdf" ||
        dropped.name.toLowerCase().endsWith(".pdf"))
    ) {
      setFile(dropped);
      setShowGoalRow(true);
    }
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!canSubmit) return;
    try {
      await onImportSeed({
        file,
        identifier: identifier.trim(),
        goal: goal.trim(),
      });
      setFile(null);
      setIdentifier("");
      setGoal("");
      setShowGoalRow(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    } catch {
      // 错误信息已通过 seedError 展示
    }
  };

  const renderSuggestionItem = (item: HomeSuggestionItem) => {
    const metaParts: string[] = [];
    const yv = formatYearVenue({ year: item.year ?? item.paper.year, venue: item.venue ?? item.paper.venue });
    if (yv) metaParts.push(yv);
    metaParts.push(formatSuggestionDirection(item.direction));
    if (isSecondaryTier(item.recommendation_tier)) {
      metaParts.push(item.tier_reason?.trim() || "拓展参考");
    }
    if (item.topic_name && topics.length > 1) {
      metaParts.push(item.topic_name);
    }

    return (
      <li key={`${item.topic_id}-${item.paper.id}`} className="py-4 first:pt-0 last:pb-0">
        <button
          type="button"
          onClick={() => onOpenPaper(item.topic_id, item.paper)}
          className="group w-full text-left block"
        >
          <p className="font-paper-serif text-[15.5px] leading-snug text-[#1B1A18] group-hover:text-[#5C5852] transition-colors">
            {item.paper.title}
          </p>
          <p className="mt-1.5 text-[12px] text-[#8C877E] tabular-nums">
            {metaParts.join(" · ")}
          </p>
          <p className="mt-1.5 text-[13px] leading-relaxed text-[#5C5852]">
            {item.reason}
          </p>
        </button>
      </li>
    );
  };

  const renderTopicItem = (topic: HomeTopicItem) => (
    <li key={topic.id} className="py-3.5 first:pt-0 last:pb-0">
      <div className="flex items-baseline justify-between gap-3">
        <button
          type="button"
          onClick={() => onOpenTopic(topic.id)}
          className="font-paper-serif text-[15.5px] text-[#1B1A18] hover:text-[#5C5852] transition-colors truncate text-left"
          title={`继续阅读方向：${topic.name}`}
        >
          {topic.name}
        </button>
        <button
          type="button"
          onClick={() => onOpenTopicTree(topic.id)}
          className="group inline-flex items-center gap-1 text-[12px] text-[#7A756D] hover:text-[#1B1A18] transition-colors shrink-0 tabular-nums"
          title={`打开「${topic.name}」的持久文献树`}
        >
          <span>{topic.tree_node_count} 篇 · 文献树</span>
          <span
            aria-hidden="true"
            className="inline-block transition-transform group-hover:translate-x-0.5"
          >
            →
          </span>
        </button>
      </div>
      {topic.goal && (
        <p className="mt-1 text-[12.5px] text-[#7A756D] truncate">
          {topic.goal}
        </p>
      )}
      <p className="mt-1.5 text-[12px] text-[#8C877E] tabular-nums">
        精读 {topic.mastered_count} · 待看 {topic.to_read_count} · 疑问{" "}
        {topic.open_question_count}
      </p>
    </li>
  );

  return (
    <div className="h-screen w-screen overflow-y-auto bg-[#FAF9F6] text-[#1B1A18] flex flex-col">
      {/* 单行顶栏 */}
      <header className="h-12 shrink-0 bg-[#FAF9F6] border-b border-[#E6E2DA] px-5 flex items-center justify-between select-none sticky top-0 z-20">
        <button
          type="button"
          onClick={onRefreshHome}
          className="font-paper-serif text-[15px] tracking-wide text-[#1B1A18] hover:text-[#5C5852] transition-colors"
          title="回到书房顶部"
        >
          PaperReader
        </button>

        <nav className="flex items-center gap-3 text-[12.5px] text-[#5C5852]">
          <button
            type="button"
            onClick={onOpenLibrary}
            className="px-2 py-1 rounded-md hover:text-[#1B1A18] hover:bg-[#F2EFE8] transition-colors"
          >
            文献库
          </button>
          <span className="text-[#D4CFC6]" aria-hidden="true">
            ·
          </span>
          <button
            type="button"
            onClick={onOpenSettings}
            className="px-2 py-1 rounded-md hover:text-[#1B1A18] hover:bg-[#F2EFE8] transition-colors"
          >
            设置
          </button>
          <span className="text-[#D4CFC6]" aria-hidden="true">
            ·
          </span>
          <button
            type="button"
            onClick={onOpenSettings}
            title={trimmedName ? `${trimmedName} · 档案与设置` : "档案与设置"}
            aria-label="档案与设置"
            className="w-7 h-7 rounded-full bg-[#EFECE5] text-[#4C4943] text-[12px] font-paper-serif flex items-center justify-center hover:bg-[#E6E2DA] hover:text-[#1B1A18] transition-colors"
          >
            {getInitialGlyph(displayName)}
          </button>
        </nav>
      </header>

      {/* 书房主内容区 */}
      <main
        className={`flex-1 w-full max-w-[820px] mx-auto px-6 ${
          !loading && !hasWorkspaceContent
            ? "flex flex-col justify-center py-16"
            : "pt-12 pb-20"
        }`}
      >
        {/* 问候 + 快速投入（合二为一） */}
        <section aria-label="快速开始">
          <h1 className="font-paper-serif text-[24px] leading-snug font-normal text-[#1B1A18] tracking-[-0.01em]">
            {greetingLine}
          </h1>

          <form
            onSubmit={handleSubmit}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            className={`mt-5 bg-white border rounded-xl transition-colors ${
              isDragging
                ? "border-[#8C877E] bg-[#F7F4ED]"
                : "border-[#E5E2DC] focus-within:border-[#C7C2B8]"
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
                if (picked) setShowGoalRow(true);
              }}
            />

            {/* 单行投放输入 */}
            <div className="flex items-center gap-2.5 px-4 py-2.5">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={isImportingSeed}
                className="shrink-0 text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] px-2 py-1 rounded-md hover:bg-[#F5F2EB] transition-colors disabled:opacity-40"
                title="选择本地 PDF 文件"
              >
                {file ? "更换 PDF" : "选择 PDF"}
              </button>

              <span className="h-4 w-px bg-[#ECE8E0] shrink-0" aria-hidden="true" />

              {file ? (
                <div className="flex items-center gap-2 min-w-0 flex-1">
                  <span className="text-[13.5px] text-[#1B1A18] truncate" title={file.name}>
                    {file.name}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setFile(null);
                      if (fileInputRef.current) fileInputRef.current.value = "";
                    }}
                    className="text-[12px] text-[#8C877E] hover:text-[#1B1A18] shrink-0"
                  >
                    移除
                  </button>
                </div>
              ) : (
                <input
                  type="text"
                  value={identifier}
                  onFocus={() => setShowGoalRow(true)}
                  onChange={(e) => {
                    setIdentifier(e.target.value);
                    if (e.target.value.trim()) setShowGoalRow(true);
                  }}
                  placeholder="拖入 PDF，或粘贴 arXiv ID / 链接 / DOI 开启新精读"
                  disabled={isImportingSeed}
                  className="w-full min-w-0 text-[14px] text-[#1B1A18] placeholder:text-[#A39E95] bg-transparent outline-none py-1"
                />
              )}

              <button
                type="submit"
                disabled={!canSubmit}
                className="shrink-0 px-3.5 py-1.5 text-[13px] rounded-md bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] disabled:opacity-30 disabled:cursor-not-allowed transition-opacity"
              >
                {isImportingSeed ? "导入中…" : "开始精读"}
              </button>
            </div>

            {/* 可选一句话研究意图 */}
            {(showGoalRow || goal.trim().length > 0) && (
              <div className="border-t border-[#F0EDE6] px-4 py-2.5 flex items-center gap-3">
                <span className="text-[12px] text-[#8C877E] shrink-0">研究意图</span>
                <input
                  type="text"
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder="可选一句话：想弄懂什么，或为此新建独立方向"
                  disabled={isImportingSeed}
                  className="w-full text-[13px] text-[#4C4943] placeholder:text-[#B0ABA2] bg-transparent outline-none"
                />
              </div>
            )}
          </form>

          {seedError && (
            <p className="mt-2.5 text-[13px] text-[#8F3A2B]">{seedError}</p>
          )}
        </section>

        {/* 加载中极简占位 */}
        {loading && !home && (
          <div className="mt-14 text-[13px] text-[#8C877E] font-paper-serif">
            正在整理书房脉络…
          </div>
        )}

        {/* 主角卡：继续阅读 */}
        {hero && (
          <section className="mt-12" aria-label="继续阅读">
            <div className="flex items-baseline justify-between mb-3">
              <h2 className="text-[12px] tracking-[0.08em] text-[#8C877E]">
                继续阅读
              </h2>
              {hero.topic_name && (
                <span className="text-[12px] text-[#8C877E] truncate max-w-[320px]">
                  方向：{hero.topic_name}
                </span>
              )}
            </div>

            <article className="bg-white border border-[#E6E2DA] rounded-xl px-7 py-6">
              <h3 className="font-paper-serif text-[20px] leading-snug font-medium text-[#1B1A18]">
                {hero.paper.title}
              </h3>

              <p className="mt-2.5 text-[13px] text-[#7A756D] leading-relaxed">
                {[
                  formatAuthors(hero.paper.authors, 4),
                  formatYearVenue(hero.paper),
                  formatReadingStatus(hero.reading_status) ?? "在读",
                  hero.has_digest ? "已生成精读" : "尚未生成精读",
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>

              {hero.one_liner && (
                <blockquote className="mt-4 pl-4 border-l-2 border-[#D4CFC6] text-[14.5px] leading-relaxed text-[#3F3C37] font-paper-serif">
                  {hero.one_liner}
                </blockquote>
              )}

              <div className="mt-6 flex items-center justify-between gap-4">
                <div className="flex items-center gap-4">
                  <button
                    type="button"
                    onClick={() => onOpenPaper(hero.topic_id, hero.paper)}
                    className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-md bg-[#1B1A18] text-[#FAF9F6] text-[13px] hover:bg-[#33312D] transition-colors"
                  >
                    <span>继续精读</span>
                    <span aria-hidden="true">→</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenTopicTree(hero.topic_id)}
                    className="text-[12.5px] text-[#6E6A63] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] transition-colors"
                  >
                    打开文献树
                  </button>
                </div>

                {hero.last_page > 1 && (
                  <span className="text-[12px] text-[#8C877E] tabular-nums">
                    上次读至第 {hero.last_page} 页
                  </span>
                )}
              </div>
            </article>

            {recentPapers.length > 0 && (
              <div className="mt-3.5 px-1 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[12.5px] text-[#8C877E]">
                <span className="shrink-0">近期打开</span>
                {recentPapers.map((item) => (
                  <button
                    key={`${item.topic_id}-${item.paper.id}`}
                    type="button"
                    onClick={() => onOpenPaper(item.topic_id, item.paper)}
                    className="text-[#5C5852] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#DFDBD2] hover:decoration-[#8C877E] transition-colors truncate max-w-[300px]"
                    title={item.paper.title}
                  >
                    {item.paper.title}
                  </button>
                ))}
              </div>
            )}
          </section>
        )}

        {/* 双列安静底栏：下一步建议 + 我的方向 */}
        {hasWorkspaceContent && (
          <section className="mt-12 pt-10 border-t border-[#E6E2DA] grid grid-cols-1 md:grid-cols-2 gap-10">
            {/* 左列：下一步建议 */}
            <div>
              <h2 className="text-[12px] tracking-[0.08em] text-[#8C877E] mb-4">
                下一步建议
              </h2>

              {suggestions.length > 0 ? (
                <ul className="divide-y divide-[#EFECE5]">
                  {suggestions.map(renderSuggestionItem)}
                </ul>
              ) : (
                <p className="text-[13.5px] leading-relaxed text-[#8C877E]">
                  当前脉络下暂无新的待读建议，可进入课题继续向外生长文献树。
                </p>
              )}
            </div>

            {/* 右列：我的方向 */}
            <div className="flex flex-col">
              <h2 className="text-[12px] tracking-[0.08em] text-[#8C877E] mb-4">
                我的方向
              </h2>

              {topics.length > 0 ? (
                <ul className="divide-y divide-[#EFECE5]">
                  {topics.map(renderTopicItem)}
                </ul>
              ) : (
                <p className="text-[13.5px] leading-relaxed text-[#8C877E]">
                  尚无已建立的研究方向。
                </p>
              )}

              <div className="mt-6 pt-4 border-t border-[#EFECE5]">
                <button
                  type="button"
                  onClick={onOpenLibrary}
                  className="group w-full flex items-center justify-between gap-3 text-[13px] text-[#5C5852] hover:text-[#1B1A18] transition-colors"
                >
                  <span>
                    查看已收藏与全部文献库{" "}
                    <span aria-hidden="true" className="inline-block transition-transform group-hover:translate-x-0.5">
                      →
                    </span>
                  </span>
                  <span className="text-[12px] text-[#8C877E] tabular-nums shrink-0">
                    收藏 {libraryCounts.favorites} · 全部 {libraryCounts.all}
                  </span>
                </button>
              </div>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
