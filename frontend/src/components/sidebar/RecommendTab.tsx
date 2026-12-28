import { useState } from "react";

import { formatReadingStatus, formatYearVenue, isReadStatus } from "../../lib/format";
import type {
  FeedbackAction,
  Paper,
  QuestionBranch,
  ReadingStatus,
  RecommendationItem,
  TopicRecommendations,
} from "../../types/api";
import { FavoriteButton } from "../FavoriteButton";

interface RecommendTabProps {
  recommendations: TopicRecommendations | null;
  loading: boolean;
  errorMessage: string | null;
  activePaperId: string;
  readingStatusMap: Record<string, ReadingStatus>;
  busyPaperId: string | null;
  onOpenPaper: (paper: Paper, item?: RecommendationItem) => void;
  onSetAnchor: (paper: Paper) => void;
  onToggleFavorite: (paper: Paper) => void;
  onFeedback: (item: RecommendationItem, action: FeedbackAction) => void;
  onDismissQuestion: (questionId: string) => void;
  onRefresh: () => void;
}

interface RecommendationCardProps {
  item: RecommendationItem;
  isReadingNow: boolean;
  status?: ReadingStatus;
  busy: boolean;
  selected: boolean;
  onSelect: () => void;
  onOpen: () => void;
  onSetAnchor: () => void;
  onToggleFavorite: () => void;
  onFeedback: (action: FeedbackAction) => void;
}

function RecommendationCard({
  item,
  isReadingNow,
  status,
  busy,
  selected,
  onSelect,
  onOpen,
  onSetAnchor,
  onToggleFavorite,
  onFeedback,
}: RecommendationCardProps) {
  const read = isReadStatus(status);
  const statusLabel = formatReadingStatus(status);

  return (
    <li
      onClick={onSelect}
      className={`group py-3.5 px-1 transition-colors cursor-pointer ${
        busy ? "opacity-45 pointer-events-none" : ""
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onOpen();
          }}
          className={`text-left text-[13.5px] leading-[1.45] transition-colors ${
            read
              ? "text-[#8C877E] hover:text-[#4C4943]"
              : isReadingNow
                ? "text-[#1B1A18] font-medium"
                : "text-[#1B1A18] hover:text-[#4C4943]"
          }`}
        >
          {item.paper.title}
        </button>
        <div className="flex items-center gap-1 shrink-0 pt-0.5">
          {read && statusLabel && (
            <span className="text-[11px] text-[#A39E95]">
              {statusLabel}
            </span>
          )}
          <FavoriteButton
            isFavorite={Boolean(item.paper.is_favorite)}
            onToggle={onToggleFavorite}
            size="sm"
            hoverReveal={!selected}
          />
        </div>
      </div>

      <p className="mt-1 text-[12px] text-[#8C877E] tabular-nums">
        {formatYearVenue(item.paper)}
        {!read && statusLabel && status !== "reading" ? ` · ${statusLabel}` : ""}
        {isReadingNow ? " · 正在看" : ""}
      </p>

      <p className="mt-1.5 text-[12.5px] leading-[1.55] text-[#5C5852]">
        {item.reason}
      </p>

      {/* Progressive disclosure: actions appear quietly on hover or selection */}
      <div
        className={`mt-2.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-[#7A756D] transition-opacity ${
          selected ? "opacity-100" : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"
        }`}
      >
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onOpen();
          }}
          className="text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7C2B8]"
        >
          阅读
        </button>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onSetAnchor();
          }}
          className="hover:text-[#1B1A18] transition-colors"
        >
          设为锚点
        </button>
        <span className="text-[#DCD7CE]">·</span>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onFeedback("to_read");
          }}
          className="hover:text-[#1B1A18] transition-colors"
        >
          想读
        </button>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onFeedback("already_read");
          }}
          className="hover:text-[#1B1A18] transition-colors"
        >
          已读
        </button>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onFeedback("too_hard");
          }}
          className="hover:text-[#1B1A18] transition-colors"
        >
          太难
        </button>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onFeedback("skip");
          }}
          className="hover:text-[#1B1A18] transition-colors"
        >
          跳过
        </button>
      </div>
    </li>
  );
}

export function RecommendTab({
  recommendations,
  loading,
  errorMessage,
  activePaperId,
  readingStatusMap,
  busyPaperId,
  onOpenPaper,
  onSetAnchor,
  onToggleFavorite,
  onFeedback,
  onDismissQuestion,
  onRefresh,
}: RecommendTabProps) {
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  if (loading && !recommendations) {
    return (
      <div className="py-12 text-center text-[13px] text-[#8C877E]">
        正在整理下一步推荐…
      </div>
    );
  }

  if (errorMessage && !recommendations) {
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

  const backward = recommendations?.backward ?? [];
  const forward = recommendations?.forward ?? [];
  const branches: QuestionBranch[] = recommendations?.question_branches ?? [];

  return (
    <div className="space-y-7 pb-6">
      {errorMessage && (
        <p className="text-[12.5px] text-[#8F3A2B]">{errorMessage}</p>
      )}

      {/* Backward prerequisites */}
      <section>
        <div className="flex items-baseline justify-between pb-2 border-b border-[#ECE9E2]">
          <h3 className="text-[12px] font-medium tracking-wide text-[#5C5852]">
            ← 往前回溯
          </h3>
          {loading && <span className="text-[11px] text-[#A39E95]">更新中…</span>}
        </div>

        {backward.length > 0 ? (
          <ul className="divide-y divide-[#F0EDE6]">
            {backward.map((item) => {
              const key = `b-${item.paper.id}`;
              return (
                <RecommendationCard
                  key={key}
                  item={item}
                  isReadingNow={item.paper.id === activePaperId}
                  status={readingStatusMap[item.paper.id]}
                  busy={busyPaperId === item.paper.id}
                  selected={selectedKey === key}
                  onSelect={() => setSelectedKey((prev) => (prev === key ? null : key))}
                  onOpen={() => onOpenPaper(item.paper, item)}
                  onSetAnchor={() => onSetAnchor(item.paper)}
                  onToggleFavorite={() => onToggleFavorite(item.paper)}
                  onFeedback={(action) => onFeedback(item, action)}
                />
              );
            })}
          </ul>
        ) : (
          <p className="py-4 text-[12.5px] text-[#A39E95]">暂无往回前置推荐</p>
        )}
      </section>

      {/* Forward advances */}
      <section>
        <div className="flex items-baseline justify-between pb-2 border-b border-[#ECE9E2]">
          <h3 className="text-[12px] font-medium tracking-wide text-[#5C5852]">
            往后演进 →
          </h3>
        </div>

        {forward.length > 0 ? (
          <ul className="divide-y divide-[#F0EDE6]">
            {forward.map((item) => {
              const key = `f-${item.paper.id}`;
              return (
                <RecommendationCard
                  key={key}
                  item={item}
                  isReadingNow={item.paper.id === activePaperId}
                  status={readingStatusMap[item.paper.id]}
                  busy={busyPaperId === item.paper.id}
                  selected={selectedKey === key}
                  onSelect={() => setSelectedKey((prev) => (prev === key ? null : key))}
                  onOpen={() => onOpenPaper(item.paper, item)}
                  onSetAnchor={() => onSetAnchor(item.paper)}
                  onToggleFavorite={() => onToggleFavorite(item.paper)}
                  onFeedback={(action) => onFeedback(item, action)}
                />
              );
            })}
          </ul>
        ) : (
          <p className="py-4 text-[12.5px] text-[#A39E95]">暂无往后演进推荐</p>
        )}
      </section>

      {/* Question branches */}
      {branches.map((branch) => (
        <section key={branch.question.id}>
          <div className="flex items-start justify-between gap-2 pb-2 border-b border-[#ECE9E2]">
            <h3 className="text-[12px] font-medium leading-[1.45] text-[#4C4943]">
              ↳ 疑问：{branch.question.text}
            </h3>
            <button
              type="button"
              onClick={() => onDismissQuestion(branch.question.id)}
              className="text-[11.5px] text-[#A39E95] hover:text-[#1B1A18] shrink-0 transition-colors"
              title="收起该疑问分支"
            >
              关闭
            </button>
          </div>

          {branch.recommendations.length > 0 ? (
            <ul className="divide-y divide-[#F0EDE6]">
              {branch.recommendations.map((item) => {
                const key = `q-${branch.question.id}-${item.paper.id}`;
                return (
                  <RecommendationCard
                    key={key}
                    item={item}
                    isReadingNow={item.paper.id === activePaperId}
                    status={readingStatusMap[item.paper.id]}
                    busy={busyPaperId === item.paper.id}
                    selected={selectedKey === key}
                    onSelect={() => setSelectedKey((prev) => (prev === key ? null : key))}
                    onOpen={() => onOpenPaper(item.paper, item)}
                    onSetAnchor={() => onSetAnchor(item.paper)}
                    onToggleFavorite={() => onToggleFavorite(item.paper)}
                    onFeedback={(action) => onFeedback(item, action)}
                  />
                );
              })}
            </ul>
          ) : (
            <p className="py-4 text-[12.5px] text-[#A39E95]">暂未检索到对应拓展文献</p>
          )}
        </section>
      ))}
    </div>
  );
}
