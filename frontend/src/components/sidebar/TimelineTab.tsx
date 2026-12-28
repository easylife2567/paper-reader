import {
  formatAuthors,
  formatQuestionDirection,
  formatQuestionStatus,
  formatReadingStatus,
  formatRelationType,
  formatYearVenue,
  isReadStatus,
} from "../../lib/format";
import type { Paper, TimelineNode, TopicTimeline } from "../../types/api";
import { FavoriteButton } from "../FavoriteButton";

interface TimelineTabProps {
  timeline: TopicTimeline | null;
  loading: boolean;
  errorMessage: string | null;
  activePaperId: string;
  isTreeOpen: boolean;
  onOpenPaper: (paper: Paper) => void;
  onSetAnchor: (paper: Paper) => void;
  onToggleFavorite: (paper: Paper) => void;
  onToggleTreeView: () => void;
  onRefresh: () => void;
}

function getQuietRoleNote(node: TimelineNode, isAnchor: boolean): string | null {
  if (isAnchor) return "当前锚点";
  if (node.relation_type === "survey") return formatRelationType("survey");
  if (node.relation_type === "co_citation") return formatRelationType("co_citation");
  if (node.is_arxiv_frontier) return "前沿预印本";
  return null;
}

function getNodeDescription(node: TimelineNode, isAnchor: boolean): string {
  const reason = node.reason?.trim();
  if (reason) return reason;
  if (isAnchor) return "当前阅读锚点，脉络以此篇为中心向前后展开。";
  return `${formatRelationType(node.relation_type)}相关文献。`;
}

function TimelineItem({
  node,
  isAnchor = false,
  isActive = false,
  onOpen,
  onSetAnchor,
  onToggleFavorite,
}: {
  node: TimelineNode;
  isAnchor?: boolean;
  isActive?: boolean;
  onOpen: () => void;
  onSetAnchor: () => void;
  onToggleFavorite: () => void;
}) {
  const read = isReadStatus(node.reading_state?.status);
  const statusLabel = formatReadingStatus(node.reading_state?.status);
  const authorsText = formatAuthors(node.paper.authors, 3);
  const roleNote = getQuietRoleNote(node, isAnchor);
  const description = getNodeDescription(node, isAnchor);

  const rightStatusText = isActive && !isAnchor ? "正在看" : !isAnchor ? statusLabel : null;

  return (
    <li className="group relative pl-5 py-2.5">
      <span
        className={`absolute left-0 top-[15px] -translate-x-1/2 rounded-full transition-colors ${
          isAnchor
            ? "w-2.5 h-2.5 bg-[#1B1A18]"
            : read
              ? "w-2 h-2 bg-[#B8B2A7]"
              : "w-2 h-2 bg-[#FAF9F6] border border-[#8C877E] group-hover:border-[#1B1A18]"
        }`}
        aria-hidden="true"
      />

      <div className="flex items-start justify-between gap-2">
        <button
          type="button"
          onClick={onOpen}
          className={`text-left leading-[1.45] transition-colors ${
            isAnchor
              ? "font-paper-serif text-[14px] font-medium text-[#1B1A18]"
              : read
                ? "text-[13px] text-[#8C877E] hover:text-[#4C4943]"
                : isActive
                  ? "text-[13px] text-[#1B1A18] font-medium"
                  : "text-[13px] text-[#2A2825] hover:text-[#1B1A18]"
          }`}
        >
          {node.paper.title}
        </button>
        <div className="flex items-center gap-1 shrink-0 pt-0.5">
          {rightStatusText && (
            <span className="text-[11px] text-[#9B968D]">
              {rightStatusText}
            </span>
          )}
          <FavoriteButton
            isFavorite={Boolean(node.paper.is_favorite)}
            onToggle={onToggleFavorite}
            size="sm"
            hoverReveal={!isAnchor}
          />
        </div>
      </div>

      {authorsText && (
        <p className="mt-0.5 text-[11.5px] text-[#8C877E] truncate" title={node.paper.authors.join(", ")}>
          {authorsText}
        </p>
      )}

      <div className="mt-1 flex items-center justify-between gap-2">
        <p className="text-[11.5px] text-[#8C877E] tabular-nums">
          {formatYearVenue(node.paper)}
          {roleNote ? ` · ${roleNote}` : ""}
        </p>

        {!isAnchor && (
          <div className="opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity flex items-center gap-2 text-[11.5px] text-[#7A756D] shrink-0">
            <button
              type="button"
              onClick={onOpen}
              className="hover:text-[#1B1A18] transition-colors"
            >
              阅读
            </button>
            <button
              type="button"
              onClick={onSetAnchor}
              className="hover:text-[#1B1A18] transition-colors"
            >
              设为锚点
            </button>
          </div>
        )}
      </div>

      <p className="mt-1 text-[12px] leading-[1.55] text-[#5C5852]">
        {description}
      </p>
    </li>
  );
}

export function TimelineTab({
  timeline,
  loading,
  errorMessage,
  activePaperId,
  isTreeOpen,
  onOpenPaper,
  onSetAnchor,
  onToggleFavorite,
  onToggleTreeView,
  onRefresh,
}: TimelineTabProps) {
  if (loading && !timeline) {
    return (
      <div className="py-12 text-center text-[13px] text-[#8C877E]">
        正在加载文献脉络…
      </div>
    );
  }

  if (errorMessage && !timeline) {
    return (
      <div className="py-10 space-y-3">
        <p className="text-[13px] text-[#8F3A2B]">{errorMessage}</p>
        <button
          type="button"
          onClick={onRefresh}
          className="text-[12.5px] text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
        >
          重试
        </button>
      </div>
    );
  }

  if (!timeline || !timeline.anchor) {
    return (
      <p className="py-10 text-[13px] text-[#9B968D]">暂无脉络节点</p>
    );
  }

  const readCount =
    (timeline.status_counts?.mastered ?? 0) + (timeline.status_counts?.skimmed ?? 0);
  const totalCount =
    timeline.citation_stats?.total_papers ??
    1 + timeline.backward.length + timeline.forward.length;

  return (
    <div className="space-y-5 pb-6">
      {/* Quiet Chinese summary counts + visual tree toggle */}
      <div className="flex items-center justify-between gap-2 pb-2.5 border-b border-[#ECE9E2]">
        <span className="text-[11.5px] text-[#9B968D] tabular-nums">
          共 {totalCount} 篇 · 前置 {timeline.backward.length} · 演进 {timeline.forward.length}
          {readCount > 0 ? ` · 已读 ${readCount}` : ""}
          {loading ? " · 更新中…" : ""}
        </span>
        <button
          type="button"
          onClick={onToggleTreeView}
          className={`shrink-0 text-[12px] transition-colors ${
            isTreeOpen
              ? "text-[#1B1A18] font-medium underline underline-offset-4 decoration-[#1B1A18]"
              : "text-[#5C5852] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6]"
          }`}
        >
          {isTreeOpen ? "收起文献树" : "展开文献树"}
        </button>
      </div>

      <div className="relative pl-1.5">
        <div
          className="absolute left-[6px] top-3 bottom-3 w-px bg-[#E2DDD4]"
          aria-hidden="true"
        />

        {/* Historical prerequisites */}
        {timeline.backward.length > 0 && (
          <div className="mb-3">
            <p className="pl-5 pb-1 text-[11px] tracking-wide text-[#9B968D]">
              历史前置（{timeline.backward.length}）
            </p>
            <ul>
              {timeline.backward.map((node) => (
                <TimelineItem
                  key={`tl-b-${node.paper.id}`}
                  node={node}
                  isActive={node.paper.id === activePaperId}
                  onOpen={() => onOpenPaper(node.paper)}
                  onSetAnchor={() => onSetAnchor(node.paper)}
                  onToggleFavorite={() => onToggleFavorite(node.paper)}
                />
              ))}
            </ul>
          </div>
        )}

        {/* Current Anchor */}
        <div className="my-2">
          <ul>
            <TimelineItem
              node={timeline.anchor}
              isAnchor
              isActive={timeline.anchor.paper.id === activePaperId}
              onOpen={() => onOpenPaper(timeline.anchor!.paper)}
              onSetAnchor={() => onSetAnchor(timeline.anchor!.paper)}
              onToggleFavorite={() => onToggleFavorite(timeline.anchor!.paper)}
            />
          </ul>
        </div>

        {/* Forward advances */}
        {timeline.forward.length > 0 && (
          <div className="mt-3">
            <p className="pl-5 pb-1 text-[11px] tracking-wide text-[#9B968D]">
              前沿演进（{timeline.forward.length}）
            </p>
            <ul>
              {timeline.forward.map((node) => (
                <TimelineItem
                  key={`tl-f-${node.paper.id}`}
                  node={node}
                  isActive={node.paper.id === activePaperId}
                  onOpen={() => onOpenPaper(node.paper)}
                  onSetAnchor={() => onSetAnchor(node.paper)}
                  onToggleFavorite={() => onToggleFavorite(node.paper)}
                />
              ))}
            </ul>
          </div>
        )}
      </div>

      {timeline.backward.length === 0 && timeline.forward.length === 0 && (
        <p className="pl-6 text-[12px] text-[#A39E95]">
          当前锚点暂未关联前后引文，可尝试切换锚点或通过划选拓展文献。
        </p>
      )}

      {/* Question branches attached to anchor */}
      {timeline.question_branches.length > 0 && (
        <div className="pt-4 border-t border-[#ECE9E2] space-y-5">
          <p className="text-[11px] tracking-wide text-[#9B968D]">
            疑问拓展分支（{timeline.question_branches.length}）
          </p>
          {timeline.question_branches.map((branch) => {
            const dirLabel = formatQuestionDirection(branch.question.direction);
            const qStatusLabel =
              branch.question.status !== "open"
                ? formatQuestionStatus(branch.question.status)
                : null;
            return (
              <div key={branch.question.id}>
                <p className="text-[12px] font-medium text-[#4C4943] leading-[1.45]">
                  ↳ 疑问：{branch.question.text}
                </p>
                {(dirLabel || qStatusLabel) && (
                  <p className="mt-0.5 pl-3.5 text-[11px] text-[#9B968D]">
                    {[dirLabel, qStatusLabel].filter(Boolean).join(" · ")}
                  </p>
                )}
                {branch.nodes.length > 0 ? (
                  <ul className="mt-2 ml-1.5 pl-3.5 border-l border-[#E6E2DA] space-y-3">
                    {branch.nodes.map((node) => {
                      const read = isReadStatus(node.reading_state?.status);
                      const statusLabel = formatReadingStatus(node.reading_state?.status);
                      const authorsText = formatAuthors(node.paper.authors, 3);
                      const isActive = node.paper.id === activePaperId;
                      return (
                        <li key={`tl-q-${branch.question.id}-${node.paper.id}`} className="group">
                          <div className="flex items-start justify-between gap-2">
                            <button
                              type="button"
                              onClick={() => onOpenPaper(node.paper)}
                              className={`text-left text-[12.5px] leading-[1.45] transition-colors ${
                                read
                                  ? "text-[#8C877E] hover:text-[#4C4943]"
                                  : isActive
                                    ? "text-[#1B1A18] font-medium"
                                    : "text-[#2A2825] hover:text-[#1B1A18]"
                              }`}
                            >
                              {node.paper.title}
                            </button>
                            <div className="flex items-center gap-1 shrink-0 pt-0.5">
                              {(isActive || statusLabel) && (
                                <span className="text-[11px] text-[#9B968D]">
                                  {isActive ? "正在看" : statusLabel}
                                </span>
                              )}
                              <FavoriteButton
                                isFavorite={Boolean(node.paper.is_favorite)}
                                onToggle={() => onToggleFavorite(node.paper)}
                                size="sm"
                                hoverReveal
                              />
                            </div>
                          </div>
                          {authorsText && (
                            <p
                              className="mt-0.5 text-[11.5px] text-[#8C877E] truncate"
                              title={node.paper.authors.join(", ")}
                            >
                              {authorsText}
                            </p>
                          )}
                          <div className="mt-0.5 flex items-center justify-between gap-2 text-[11.5px] text-[#8C877E]">
                            <span className="tabular-nums">{formatYearVenue(node.paper)}</span>
                            <div className="opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity flex items-center gap-2 shrink-0">
                              <button
                                type="button"
                                onClick={() => onOpenPaper(node.paper)}
                                className="hover:text-[#1B1A18] transition-colors"
                              >
                                阅读
                              </button>
                              <button
                                type="button"
                                onClick={() => onSetAnchor(node.paper)}
                                className="hover:text-[#1B1A18] transition-colors"
                              >
                                设为锚点
                              </button>
                            </div>
                          </div>
                          <p className="mt-1 text-[12px] leading-[1.55] text-[#5C5852]">
                            {getNodeDescription(node, false)}
                          </p>
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <p className="mt-1.5 pl-4 text-[12px] text-[#A39E95]">暂无拓展节点</p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
