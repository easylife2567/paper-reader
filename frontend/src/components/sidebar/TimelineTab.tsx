import { formatYearVenue, isReadStatus } from "../../lib/format";
import type { Paper, TimelineNode, TopicTimeline } from "../../types/api";

interface TimelineTabProps {
  timeline: TopicTimeline | null;
  loading: boolean;
  errorMessage: string | null;
  activePaperId: string;
  onOpenPaper: (paper: Paper) => void;
  onSetAnchor: (paper: Paper) => void;
  onRefresh: () => void;
}

function TimelineItem({
  node,
  isAnchor = false,
  isActive = false,
  onOpen,
  onSetAnchor,
}: {
  node: TimelineNode;
  isAnchor?: boolean;
  isActive?: boolean;
  onOpen: () => void;
  onSetAnchor: () => void;
}) {
  const read = isReadStatus(node.reading_state?.status);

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
        {read && !isAnchor && (
          <span className="text-[11px] text-[#A39E95] shrink-0 pt-0.5">✓</span>
        )}
      </div>

      <div className="mt-1 flex items-center justify-between gap-2">
        <p className="text-[11.5px] text-[#8C877E] tabular-nums">
          {formatYearVenue(node.paper)}
          {isAnchor ? " · 当前锚点" : ""}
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
    </li>
  );
}

export function TimelineTab({
  timeline,
  loading,
  errorMessage,
  activePaperId,
  onOpenPaper,
  onSetAnchor,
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

  return (
    <div className="space-y-6 pb-6">
      <div className="relative pl-1.5">
        <div
          className="absolute left-[6px] top-3 bottom-3 w-px bg-[#E2DDD4]"
          aria-hidden="true"
        />

        {/* Historical prerequisites */}
        {timeline.backward.length > 0 && (
          <div className="mb-3">
            <p className="pl-5 pb-1 text-[11px] tracking-wide text-[#9B968D]">
              历史前置
            </p>
            <ul>
              {timeline.backward.map((node) => (
                <TimelineItem
                  key={`tl-b-${node.paper.id}`}
                  node={node}
                  isActive={node.paper.id === activePaperId}
                  onOpen={() => onOpenPaper(node.paper)}
                  onSetAnchor={() => onSetAnchor(node.paper)}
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
            />
          </ul>
        </div>

        {/* Forward advances */}
        {timeline.forward.length > 0 && (
          <div className="mt-3">
            <p className="pl-5 pb-1 text-[11px] tracking-wide text-[#9B968D]">
              前沿演进
            </p>
            <ul>
              {timeline.forward.map((node) => (
                <TimelineItem
                  key={`tl-f-${node.paper.id}`}
                  node={node}
                  isActive={node.paper.id === activePaperId}
                  onOpen={() => onOpenPaper(node.paper)}
                  onSetAnchor={() => onSetAnchor(node.paper)}
                />
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* Question branches attached to anchor */}
      {timeline.question_branches.length > 0 && (
        <div className="pt-4 border-t border-[#ECE9E2] space-y-5">
          {timeline.question_branches.map((branch) => (
            <div key={branch.question.id}>
              <p className="text-[12px] font-medium text-[#4C4943] leading-[1.45]">
                ↳ 疑问：{branch.question.text}
              </p>
              {branch.nodes.length > 0 ? (
                <ul className="mt-1.5 ml-1.5 pl-3.5 border-l border-[#E6E2DA] space-y-2.5">
                  {branch.nodes.map((node) => {
                    const read = isReadStatus(node.reading_state?.status);
                    return (
                      <li key={`tl-q-${branch.question.id}-${node.paper.id}`} className="group">
                        <button
                          type="button"
                          onClick={() => onOpenPaper(node.paper)}
                          className={`text-left text-[12.5px] leading-[1.45] transition-colors ${
                            read
                              ? "text-[#8C877E] hover:text-[#4C4943]"
                              : "text-[#2A2825] hover:text-[#1B1A18]"
                          }`}
                        >
                          {node.paper.title}
                        </button>
                        <div className="mt-0.5 flex items-center justify-between gap-2 text-[11.5px] text-[#8C877E]">
                          <span className="tabular-nums">{formatYearVenue(node.paper)}</span>
                          <button
                            type="button"
                            onClick={() => onSetAnchor(node.paper)}
                            className="opacity-0 group-hover:opacity-100 hover:text-[#1B1A18] transition-opacity"
                          >
                            设为锚点
                          </button>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className="mt-1.5 pl-4 text-[12px] text-[#A39E95]">暂无拓展节点</p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
