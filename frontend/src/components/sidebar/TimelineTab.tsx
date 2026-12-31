import { useEffect, useMemo, useState } from "react";

import {
  formatQuestionDirection,
  formatReadingStatus,
  formatYearVenue,
  isReadStatus,
  isSecondaryTier,
} from "../../lib/format";
import type {
  Paper,
  ResearchQuestion,
  TopicTree,
  TopicTreeNode,
} from "../../types/api";
import { FavoriteButton } from "../FavoriteButton";

const MAX_LOCAL_NEIGHBORS = 3;

interface TimelineTabProps {
  tree: TopicTree | null;
  loading: boolean;
  errorMessage: string | null;
  activePaperId: string;
  busyPaperId: string | null;
  favoriteOverrides: Record<
    string,
    { is_favorite: boolean; favorited_at: string | null }
  >;
  onOpenPaper: (paper: Paper) => void;
  onSetAnchor: (paper: Paper) => Promise<void>;
  onExpandNode: (paper: Paper, direction: "backward" | "forward") => Promise<void>;
  onHideNode: (paper: Paper) => Promise<void>;
  onDismissQuestion: (questionId: string) => void;
  onToggleFavorite: (paper: Paper) => void;
  onOpenTreeView: () => void;
  onRefresh: () => void;
}

function resolveFavorite(
  paper: Paper,
  overrides: Record<string, { is_favorite: boolean; favorited_at: string | null }>,
): boolean {
  const ov = overrides[paper.id];
  return ov ? ov.is_favorite : Boolean(paper.is_favorite);
}

function getQuietReason(node: TopicTreeNode, fallbackDirection: "backward" | "forward" | "question"): string {
  const text = node.reason?.trim();
  if (text) return text;
  if (fallbackDirection === "backward") return "支撑当前研究的前置基础文献。";
  if (fallbackDirection === "forward") return "延续当前思路的后续演进文献。";
  return "围绕阅读疑问拓展出的相关文献。";
}

function sortLocalNeighbors(nodes: TopicTreeNode[]): TopicTreeNode[] {
  return [...nodes].sort((a, b) => {
    const aRead = isReadStatus(a.reading_status) ? 1 : 0;
    const bRead = isReadStatus(b.reading_status) ? 1 : 0;
    if (aRead !== bRead) return aRead - bRead;
    const ya = a.paper.year ?? 0;
    const yb = b.paper.year ?? 0;
    return yb - ya;
  });
}

function MiniNeighborRow({
  node,
  direction,
  isCurrentAnchor,
  isActivePaper,
  isBusy,
  isFavorite,
  muted = false,
  onOpen,
  onSetAnchor,
  onToggleFavorite,
  onHide,
}: {
  node: TopicTreeNode;
  direction: "backward" | "forward" | "question";
  isCurrentAnchor: boolean;
  isActivePaper: boolean;
  isBusy: boolean;
  isFavorite: boolean;
  muted?: boolean;
  onOpen: () => void;
  onSetAnchor: () => void;
  onToggleFavorite: () => void;
  onHide?: () => void;
}) {
  const read = isReadStatus(node.reading_status);
  const statusLabel = formatReadingStatus(node.reading_status);
  const tierHint =
    muted && node.tier_reason?.trim() ? ` · ${node.tier_reason.trim()}` : "";
  const canHide =
    Boolean(onHide) &&
    (node.node_role === "candidate" || node.node_role === "question_leaf");

  return (
    <li className="group py-2.5 first:pt-1 last:pb-1">
      <div className="flex items-start justify-between gap-2">
        <button
          type="button"
          onClick={onOpen}
          className={`text-left text-[13px] leading-[1.42] transition-colors ${
            read
              ? "text-[#8C877E] hover:text-[#4C4943]"
              : isActivePaper
                ? "text-[#1B1A18] font-medium"
                : muted
                  ? "text-[#5C5852] hover:text-[#1B1A18]"
                  : "text-[#2A2825] hover:text-[#1B1A18]"
          }`}
        >
          {node.paper.title}
        </button>

        <div className="flex items-center gap-1 shrink-0 pt-0.5">
          {(isActivePaper || statusLabel) && (
            <span className="text-[11px] text-[#9B968D]">
              {isActivePaper ? "正在看" : statusLabel}
            </span>
          )}
          <FavoriteButton
            isFavorite={isFavorite}
            onToggle={onToggleFavorite}
            size="sm"
            hoverReveal
          />
        </div>
      </div>

      <div className="mt-1 flex items-center justify-between gap-2">
        <span className="text-[11.5px] text-[#8C877E] tabular-nums truncate">
          {formatYearVenue(node.paper)}
          {node.node_role === "history_anchor" ? " · 历史锚点" : ""}
          {tierHint}
        </span>

        <div
          className={`flex items-center gap-2 text-[11.5px] text-[#7A756D] shrink-0 transition-opacity ${
            isBusy
              ? "opacity-100"
              : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"
          }`}
        >
          {isBusy ? (
            <span>更新中…</span>
          ) : (
            <>
              <button
                type="button"
                onClick={onOpen}
                className="text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7C2B8]"
              >
                精读
              </button>
              {!isCurrentAnchor && (
                <button
                  type="button"
                  onClick={onSetAnchor}
                  className="hover:text-[#1B1A18] transition-colors"
                >
                  换锚
                </button>
              )}
              {canHide && onHide && (
                <button
                  type="button"
                  onClick={onHide}
                  className="text-[#9B968D] hover:text-[#8F3A2B] transition-colors"
                >
                  跳过
                </button>
              )}
            </>
          )}
        </div>
      </div>

      <p className="mt-1 text-[12px] leading-[1.52] text-[#5C5852] line-clamp-2">
        {getQuietReason(node, direction)}
      </p>
    </li>
  );
}

export function TimelineTab({
  tree,
  loading,
  errorMessage,
  activePaperId,
  busyPaperId,
  favoriteOverrides,
  onOpenPaper,
  onSetAnchor,
  onExpandNode,
  onHideNode,
  onDismissQuestion,
  onToggleFavorite,
  onOpenTreeView,
  onRefresh,
}: TimelineTabProps) {
  const [showSecondaryBackward, setShowSecondaryBackward] = useState(false);
  const [showSecondaryForward, setShowSecondaryForward] = useState(false);

  // Reset secondary drawers to collapsed when switching focus paper or topic
  useEffect(() => {
    setShowSecondaryBackward(false);
    setShowSecondaryForward(false);
  }, [activePaperId, tree?.topic.id]);

  const localContext = useMemo(() => {
    if (!tree) return null;
    const activeNodes = tree.nodes.filter((n) => n.status === "active");
    const nodeById = new Map(activeNodes.map((n) => [n.paper_id, n]));

    const anchorNode = tree.current_anchor_id
      ? nodeById.get(tree.current_anchor_id) ?? null
      : null;
    const activeNode = nodeById.get(activePaperId) ?? null;
    const focusNode = activeNode ?? anchorNode ?? activeNodes[0] ?? null;
    if (!focusNode) return null;

    const focusId = focusNode.paper_id;
    const backwardMap = new Map<string, TopicTreeNode>();
    const forwardMap = new Map<string, TopicTreeNode>();

    for (const edge of tree.edges) {
      if (edge.relation_type === "question_branch") continue;
      if (edge.source_paper_id === focusId) {
        const target = nodeById.get(edge.target_paper_id);
        if (!target || target.paper_id === focusId) continue;
        if (edge.relation_type === "forward_advance") {
          forwardMap.set(target.paper_id, target);
        } else {
          backwardMap.set(target.paper_id, target);
        }
      } else if (edge.target_paper_id === focusId) {
        const source = nodeById.get(edge.source_paper_id);
        if (!source || source.paper_id === focusId) continue;
        if (edge.relation_type === "forward_advance") {
          backwardMap.set(source.paper_id, source);
        } else {
          forwardMap.set(source.paper_id, source);
        }
      }
    }

    // Supplement with discovered_from_paper_id when edges are sparse
    for (const n of activeNodes) {
      if (n.paper_id === focusId || n.node_role === "question_leaf") continue;
      if (n.discovered_from_paper_id === focusId) {
        if (n.direction === "backward" && !backwardMap.has(n.paper_id)) {
          backwardMap.set(n.paper_id, n);
        } else if (n.direction === "forward" && !forwardMap.has(n.paper_id)) {
          forwardMap.set(n.paper_id, n);
        }
      }
    }

    // Prevent same node appearing in both lists
    for (const id of backwardMap.keys()) {
      forwardMap.delete(id);
    }

    const allBackward = sortLocalNeighbors(Array.from(backwardMap.values()));
    const allForward = sortLocalNeighbors(Array.from(forwardMap.values()));

    const primaryBackward = allBackward.filter(
      (n) => !isSecondaryTier(n.recommendation_tier),
    );
    const secondaryBackward = allBackward.filter((n) =>
      isSecondaryTier(n.recommendation_tier),
    );
    const primaryForward = allForward.filter(
      (n) => !isSecondaryTier(n.recommendation_tier),
    );
    const secondaryForward = allForward.filter((n) =>
      isSecondaryTier(n.recommendation_tier),
    );

    // Question branches: open questions attached to focus paper first, then rest of topic
    const questionBranches: Array<{
      question: ResearchQuestion;
      nodes: TopicTreeNode[];
    }> = [];

    const openQuestions = tree.questions.filter((q) => q.status !== "dismissed");
    const sortedQuestions = [...openQuestions].sort((a, b) => {
      const aMatch = a.anchor_paper_id === focusId ? 0 : 1;
      const bMatch = b.anchor_paper_id === focusId ? 0 : 1;
      return aMatch - bMatch;
    });

    for (const q of sortedQuestions) {
      const qNodeMap = new Map<string, TopicTreeNode>();
      for (const n of activeNodes) {
        if (n.question_id === q.id && n.paper_id !== focusId) {
          qNodeMap.set(n.paper_id, n);
        }
      }
      for (const e of tree.edges) {
        if (e.question_id === q.id) {
          const target = nodeById.get(e.target_paper_id);
          if (target && target.paper_id !== focusId) {
            qNodeMap.set(target.paper_id, target);
          }
        }
      }
      questionBranches.push({
        question: q,
        nodes: Array.from(qNodeMap.values()).slice(0, MAX_LOCAL_NEIGHBORS),
      });
    }

    return {
      focusNode,
      anchorNode,
      backward: primaryBackward.slice(0, MAX_LOCAL_NEIGHBORS),
      totalPrimaryBackward: primaryBackward.length,
      secondaryBackward,
      totalBackward: allBackward.length,
      forward: primaryForward.slice(0, MAX_LOCAL_NEIGHBORS),
      totalPrimaryForward: primaryForward.length,
      secondaryForward,
      totalForward: allForward.length,
      questionBranches,
    };
  }, [tree, activePaperId]);

  if (loading && !tree) {
    return (
      <div className="py-12 text-center text-[13px] text-[#8C877E]">
        正在加载局部脉络…
      </div>
    );
  }

  if (errorMessage && !tree) {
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

  if (!tree || !localContext) {
    return <p className="py-10 text-[13px] text-[#9B968D]">暂无脉络节点</p>;
  }

  const {
    focusNode,
    anchorNode,
    backward,
    totalPrimaryBackward,
    secondaryBackward,
    totalBackward,
    forward,
    totalPrimaryForward,
    secondaryForward,
    totalForward,
    questionBranches,
  } = localContext;

  const anchorTotal =
    (tree.current_anchor_id ? 1 : 0) + tree.stats.history_anchor_count;
  const focusIsAnchor = focusNode.paper_id === tree.current_anchor_id;
  const isExpandingFocus = busyPaperId === focusNode.paper_id;

  return (
    <div className="space-y-5 pb-8">
      {/* Quiet prominent primary entry to the full-canvas persistent literature tree */}
      <button
        type="button"
        onClick={onOpenTreeView}
        className="group w-full text-left bg-[#F4F1EA] hover:bg-[#EFECE4] border border-[#E2DDD4] hover:border-[#CFC9BE] rounded-lg px-3.5 py-3 transition-colors"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-[13.5px] font-medium text-[#1B1A18]">
            打开持久文献树{" "}
            <span
              aria-hidden="true"
              className="inline-block transition-transform group-hover:translate-x-0.5"
            >
              →
            </span>
          </span>
          {loading && (
            <span className="text-[11px] text-[#8C877E]">同步中…</span>
          )}
        </div>
        <p className="mt-1 text-[11.5px] text-[#7A756D] tabular-nums">
          共 {tree.stats.total_nodes} 篇 · {anchorTotal} 个锚点
          {tree.stats.candidate_count > 0
            ? ` · ${tree.stats.candidate_count} 篇待看`
            : ""}
        </p>
      </button>

      {/* Quiet local focus indicator */}
      <div className="flex items-center justify-between gap-2 text-[11.5px] text-[#8C877E] pb-2 border-b border-[#ECE9E2]">
        <span className="truncate">
          {focusIsAnchor
            ? "当前锚点周边脉络"
            : `当前节点周边 · 锚点：${anchorNode?.paper.title ?? "已设定"}`}
        </span>
        {!focusIsAnchor && (
          <button
            type="button"
            disabled={isExpandingFocus}
            onClick={() => void onSetAnchor(focusNode.paper)}
            className="shrink-0 text-[#4C4943] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] disabled:opacity-40"
          >
            设为锚点
          </button>
        )}
      </div>

      {/* ← 前置 */}
      <section aria-label="前置脉络">
        <div className="flex items-center justify-between gap-2 mb-1.5">
          <h3 className="text-[11.5px] tracking-wide text-[#8C877E]">
            ← 前置{totalBackward > 0 ? `（${totalBackward}）` : ""}
          </h3>
          {!focusNode.root_reached ? (
            <button
              type="button"
              disabled={isExpandingFocus}
              onClick={() => void onExpandNode(focusNode.paper, "backward")}
              className="text-[11.5px] text-[#7A756D] hover:text-[#1B1A18] transition-colors disabled:opacity-40"
            >
              {isExpandingFocus ? "生长中…" : "继续溯源"}
            </button>
          ) : (
            <span className="text-[11px] text-[#A39E95]">已达根基</span>
          )}
        </div>

        {backward.length > 0 ? (
          <>
            <ul className="divide-y divide-[#F0EDE6]">
              {backward.map((node) => (
                <MiniNeighborRow
                  key={`mini-b-${node.paper_id}`}
                  node={node}
                  direction="backward"
                  isCurrentAnchor={node.paper_id === tree.current_anchor_id}
                  isActivePaper={node.paper_id === activePaperId}
                  isBusy={busyPaperId === node.paper_id}
                  isFavorite={resolveFavorite(node.paper, favoriteOverrides)}
                  onOpen={() => onOpenPaper(node.paper)}
                  onSetAnchor={() => void onSetAnchor(node.paper)}
                  onToggleFavorite={() => onToggleFavorite(node.paper)}
                  onHide={() => void onHideNode(node.paper)}
                />
              ))}
            </ul>
            {totalPrimaryBackward > MAX_LOCAL_NEIGHBORS && (
              <button
                type="button"
                onClick={onOpenTreeView}
                className="mt-1.5 text-[11.5px] text-[#7A756D] hover:text-[#1B1A18] transition-colors"
              >
                还有 {totalPrimaryBackward - MAX_LOCAL_NEIGHBORS} 篇主线前置，在文献树中查看 →
              </button>
            )}
          </>
        ) : secondaryBackward.length === 0 ? (
          <p className="py-2 text-[12px] text-[#A39E95]">
            {focusNode.root_reached
              ? "已达根基，暂无更早相关文献。"
              : "暂未展开前置文献，可点击「继续溯源」按需生长。"}
          </p>
        ) : null}

        {secondaryBackward.length > 0 && (
          <div className="mt-2.5 pt-2 border-t border-[#F2EFE8]">
            <button
              type="button"
              onClick={() => setShowSecondaryBackward((v) => !v)}
              className="flex items-center gap-1 text-[11.5px] text-[#8C877E] hover:text-[#4C4943] transition-colors"
            >
              <span>前置组件 / 拓展参考（{secondaryBackward.length}）</span>
              <span aria-hidden="true">{showSecondaryBackward ? "▾" : "▸"}</span>
            </button>
            {showSecondaryBackward && (
              <ul className="mt-1.5 pl-2.5 border-l border-[#ECE8E0] divide-y divide-[#F2EFE8]">
                {secondaryBackward.map((node) => (
                  <MiniNeighborRow
                    key={`mini-b-sec-${node.paper_id}`}
                    node={node}
                    direction="backward"
                    muted
                    isCurrentAnchor={node.paper_id === tree.current_anchor_id}
                    isActivePaper={node.paper_id === activePaperId}
                    isBusy={busyPaperId === node.paper_id}
                    isFavorite={resolveFavorite(node.paper, favoriteOverrides)}
                    onOpen={() => onOpenPaper(node.paper)}
                    onSetAnchor={() => void onSetAnchor(node.paper)}
                    onToggleFavorite={() => onToggleFavorite(node.paper)}
                    onHide={() => void onHideNode(node.paper)}
                  />
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      {/* → 演进 */}
      <section aria-label="演进脉络" className="pt-3 border-t border-[#ECE9E2]">
        <div className="flex items-center justify-between gap-2 mb-1.5">
          <h3 className="text-[11.5px] tracking-wide text-[#8C877E]">
            → 演进{totalForward > 0 ? `（${totalForward}）` : ""}
          </h3>
          {!focusNode.frontier_reached ? (
            <button
              type="button"
              disabled={isExpandingFocus}
              onClick={() => void onExpandNode(focusNode.paper, "forward")}
              className="text-[11.5px] text-[#7A756D] hover:text-[#1B1A18] transition-colors disabled:opacity-40"
            >
              {isExpandingFocus ? "生长中…" : "继续演进"}
            </button>
          ) : (
            <span className="text-[11px] text-[#A39E95]">暂无更新</span>
          )}
        </div>

        {forward.length > 0 ? (
          <>
            <ul className="divide-y divide-[#F0EDE6]">
              {forward.map((node) => (
                <MiniNeighborRow
                  key={`mini-f-${node.paper_id}`}
                  node={node}
                  direction="forward"
                  isCurrentAnchor={node.paper_id === tree.current_anchor_id}
                  isActivePaper={node.paper_id === activePaperId}
                  isBusy={busyPaperId === node.paper_id}
                  isFavorite={resolveFavorite(node.paper, favoriteOverrides)}
                  onOpen={() => onOpenPaper(node.paper)}
                  onSetAnchor={() => void onSetAnchor(node.paper)}
                  onToggleFavorite={() => onToggleFavorite(node.paper)}
                  onHide={() => void onHideNode(node.paper)}
                />
              ))}
            </ul>
            {totalPrimaryForward > MAX_LOCAL_NEIGHBORS && (
              <button
                type="button"
                onClick={onOpenTreeView}
                className="mt-1.5 text-[11.5px] text-[#7A756D] hover:text-[#1B1A18] transition-colors"
              >
                还有 {totalPrimaryForward - MAX_LOCAL_NEIGHBORS} 篇主线演进，在文献树中查看 →
              </button>
            )}
          </>
        ) : secondaryForward.length === 0 ? (
          <p className="py-2 text-[12px] text-[#A39E95]">
            {focusNode.frontier_reached
              ? "已达前沿，暂无更新相关文献。"
              : "暂未展开演进文献，可点击「继续演进」按需生长。"}
          </p>
        ) : null}

        {secondaryForward.length > 0 && (
          <div className="mt-2.5 pt-2 border-t border-[#F2EFE8]">
            <button
              type="button"
              onClick={() => setShowSecondaryForward((v) => !v)}
              className="flex items-center gap-1 text-[11.5px] text-[#8C877E] hover:text-[#4C4943] transition-colors"
            >
              <span>前置组件 / 拓展参考（{secondaryForward.length}）</span>
              <span aria-hidden="true">{showSecondaryForward ? "▾" : "▸"}</span>
            </button>
            {showSecondaryForward && (
              <ul className="mt-1.5 pl-2.5 border-l border-[#ECE8E0] divide-y divide-[#F2EFE8]">
                {secondaryForward.map((node) => (
                  <MiniNeighborRow
                    key={`mini-f-sec-${node.paper_id}`}
                    node={node}
                    direction="forward"
                    muted
                    isCurrentAnchor={node.paper_id === tree.current_anchor_id}
                    isActivePaper={node.paper_id === activePaperId}
                    isBusy={busyPaperId === node.paper_id}
                    isFavorite={resolveFavorite(node.paper, favoriteOverrides)}
                    onOpen={() => onOpenPaper(node.paper)}
                    onSetAnchor={() => void onSetAnchor(node.paper)}
                    onToggleFavorite={() => onToggleFavorite(node.paper)}
                    onHide={() => void onHideNode(node.paper)}
                  />
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      {/* 疑问分支 */}
      {questionBranches.length > 0 && (
        <section
          aria-label="疑问分支"
          className="pt-4 border-t border-[#ECE9E2] space-y-4"
        >
          <h3 className="text-[11.5px] tracking-wide text-[#8C877E]">
            疑问分支（{questionBranches.length}）
          </h3>

          {questionBranches.map(({ question, nodes }) => {
            const dirLabel = formatQuestionDirection(question.direction);
            return (
              <div key={question.id} className="space-y-1.5">
                <div className="flex items-start justify-between gap-2">
                  <p className="text-[12px] font-medium text-[#4C4943] leading-[1.45]">
                    ↳ {question.text}
                  </p>
                  <button
                    type="button"
                    onClick={() => onDismissQuestion(question.id)}
                    className="shrink-0 text-[11px] text-[#A39E95] hover:text-[#5C5852] transition-colors"
                    title="关闭该疑问分支"
                  >
                    关闭
                  </button>
                </div>
                {dirLabel && (
                  <p className="pl-3.5 text-[11px] text-[#9B968D]">{dirLabel}</p>
                )}

                {nodes.length > 0 ? (
                  <ul className="ml-1.5 pl-3.5 border-l border-[#E6E2DA] divide-y divide-[#F2EFE8]">
                    {nodes.map((node) => (
                      <MiniNeighborRow
                        key={`mini-q-${question.id}-${node.paper_id}`}
                        node={node}
                        direction="question"
                        isCurrentAnchor={node.paper_id === tree.current_anchor_id}
                        isActivePaper={node.paper_id === activePaperId}
                        isBusy={busyPaperId === node.paper_id}
                        isFavorite={resolveFavorite(node.paper, favoriteOverrides)}
                        onOpen={() => onOpenPaper(node.paper)}
                        onSetAnchor={() => void onSetAnchor(node.paper)}
                        onToggleFavorite={() => onToggleFavorite(node.paper)}
                        onHide={() => void onHideNode(node.paper)}
                      />
                    ))}
                  </ul>
                ) : (
                  <p className="pl-3.5 text-[12px] text-[#A39E95]">
                    暂未匹配到新的疑问支线文献
                  </p>
                )}
              </div>
            );
          })}
        </section>
      )}
    </div>
  );
}
