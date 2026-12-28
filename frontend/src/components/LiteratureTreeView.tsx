import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
} from "react";

import { getPaperNeighbors } from "../lib/api";
import {
  formatAuthors,
  formatReadingStatus,
  formatRelationType,
  formatYearVenue,
  isReadStatus,
} from "../lib/format";
import type {
  Paper,
  PaperNeighborNode,
  ReadingStatus,
  TimelineNode,
  TopicTimeline,
} from "../types/api";
import { FavoriteButton } from "./FavoriteButton";

const ANCHOR_W = 276;
const ANCHOR_H = 122;
const NODE_W = 248;
const NODE_H = 112;
const QUESTION_LABEL_W = 248;
const QUESTION_LABEL_H = 54;
const GAP_X = 96;
const GAP_Y = 22;
const BRANCH_GAP_X = 36;
const CANVAS_PAD = 180;

const MIN_SCALE = 0.45;
const MAX_SCALE = 1.55;

type TreeSide = "anchor" | "backward" | "forward" | "question";

interface TreeNodeModel {
  key: string;
  paper: Paper;
  side: TreeSide;
  depth: number;
  relationType: string;
  relationLabel: string;
  reason: string;
  readingStatus: ReadingStatus | null;
  isFavorite: boolean;
  isArxivFrontier?: boolean;
  canExpand: boolean;
  children: TreeNodeModel[];
}

interface PositionedNode {
  model: TreeNodeModel;
  x: number; // top-left x in canvas coordinates
  y: number; // top-left y in canvas coordinates
  w: number;
  h: number;
}

interface PositionedQuestionHeader {
  key: string;
  text: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

interface TreeEdge {
  key: string;
  fromKey: string;
  toKey: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  orientation: "horizontal" | "vertical";
  dashed?: boolean;
}

interface LiteratureTreeViewProps {
  timeline: TopicTimeline | null;
  topicId: string;
  activePaperId: string;
  favoriteOverrides: Record<string, { is_favorite: boolean; favorited_at: string | null }>;
  onOpenPaper: (paper: Paper) => void;
  onSetAnchor: (paper: Paper) => void;
  onToggleFavorite: (paper: Paper) => void;
  onBackToReader: () => void;
}

function resolveFavorite(
  paper: Paper,
  overrides: Record<string, { is_favorite: boolean; favorited_at: string | null }>,
): boolean {
  const ov = overrides[paper.id];
  return ov ? ov.is_favorite : Boolean(paper.is_favorite);
}

function getQuietRelationLabel(node: TimelineNode, side: TreeSide): string {
  if (side === "anchor") return "当前锚点";
  if (node.is_arxiv_frontier) return "前沿预印本";
  return formatRelationType(node.relation_type);
}

function getQuietReason(node: TimelineNode, side: TreeSide): string {
  const cleaned = node.reason?.trim();
  if (cleaned) return cleaned;
  if (side === "anchor") return "当前阅读锚点，以此篇为中心向前后展开引文分支。";
  return `${formatRelationType(node.relation_type)}相关文献。`;
}

function sortByYearAsc<T extends { paper: Paper }>(list: T[]): T[] {
  return [...list].sort((a, b) => {
    const ya = a.paper.year ?? 9999;
    const yb = b.paper.year ?? 9999;
    if (ya !== yb) return ya - yb;
    return (b.paper.citation_count ?? 0) - (a.paper.citation_count ?? 0);
  });
}

function clampScale(val: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, Number(val.toFixed(2))));
}

export function LiteratureTreeView({
  timeline,
  topicId,
  activePaperId,
  favoriteOverrides,
  onOpenPaper,
  onSetAnchor,
  onToggleFavorite,
  onBackToReader,
}: LiteratureTreeViewProps) {
  const viewportRef = useRef<HTMLDivElement>(null);

  // Lazy-expanded children keyed by `${side}:${paperId}`
  const [expandedMap, setExpandedMap] = useState<Record<string, PaperNeighborNode[]>>({});
  const [loadingKeys, setLoadingKeys] = useState<Record<string, boolean>>({});
  const [emptyHintKeys, setEmptyHintKeys] = useState<Record<string, boolean>>({});
  const [expandError, setExpandError] = useState<string | null>(null);

  // Hovered or selected node for bottom-left quiet inspector
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  // Pan & zoom state
  const [scale, setScale] = useState(0.95);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const dragOriginRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    originX: number;
    originY: number;
  } | null>(null);

  const anchorId = timeline?.anchor?.paper.id ?? null;

  // Reset expansions whenever anchor changes
  useEffect(() => {
    setExpandedMap({});
    setLoadingKeys({});
    setEmptyHintKeys({});
    setExpandError(null);
    setHoveredKey(null);
    setSelectedKey(null);
  }, [anchorId, topicId]);

  // Build logical tree + deterministic non-overlapping coordinates
  const layout = useMemo(() => {
    if (!timeline || !timeline.anchor) return null;

    const usedPaperIds = new Set<string>([timeline.anchor.paper.id]);

    const buildBranchNode = (
      base: {
        paper: Paper;
        relationType: string;
        relationLabel: string;
        reason: string;
        readingStatus: ReadingStatus | null;
        isArxivFrontier?: boolean;
      },
      side: "backward" | "forward",
      depth: number,
    ): TreeNodeModel => {
      const nodeKey = `${side}:${base.paper.id}`;
      const rawChildren = expandedMap[nodeKey] ?? [];
      const childModels: TreeNodeModel[] = [];

      if (depth < 4 && rawChildren.length > 0) {
        const sortedChildren = sortByYearAsc(rawChildren);
        for (const child of sortedChildren) {
          if (usedPaperIds.has(child.paper.id)) continue;
          usedPaperIds.add(child.paper.id);
          childModels.push(
            buildBranchNode(
              {
                paper: child.paper,
                relationType: child.relation_type,
                relationLabel: child.relation_label,
                reason: child.reason,
                readingStatus: child.reading_status,
              },
              side,
              depth + 1,
            ),
          );
        }
      }

      return {
        key: nodeKey,
        paper: base.paper,
        side,
        depth,
        relationType: base.relationType,
        relationLabel: base.relationLabel,
        reason: base.reason,
        readingStatus: base.readingStatus,
        isFavorite: resolveFavorite(base.paper, favoriteOverrides),
        isArxivFrontier: base.isArxivFrontier,
        canExpand: depth < 4,
        children: childModels,
      };
    };

    const backwardLevel1: TreeNodeModel[] = [];
    for (const node of sortByYearAsc(timeline.backward)) {
      if (usedPaperIds.has(node.paper.id)) continue;
      usedPaperIds.add(node.paper.id);
      backwardLevel1.push(
        buildBranchNode(
          {
            paper: node.paper,
            relationType: node.relation_type,
            relationLabel: getQuietRelationLabel(node, "backward"),
            reason: getQuietReason(node, "backward"),
            readingStatus: node.reading_state?.status ?? null,
            isArxivFrontier: node.is_arxiv_frontier,
          },
          "backward",
          1,
        ),
      );
    }

    const forwardLevel1: TreeNodeModel[] = [];
    for (const node of sortByYearAsc(timeline.forward)) {
      if (usedPaperIds.has(node.paper.id)) continue;
      usedPaperIds.add(node.paper.id);
      forwardLevel1.push(
        buildBranchNode(
          {
            paper: node.paper,
            relationType: node.relation_type,
            relationLabel: getQuietRelationLabel(node, "forward"),
            reason: getQuietReason(node, "forward"),
            readingStatus: node.reading_state?.status ?? null,
            isArxivFrontier: node.is_arxiv_frontier,
          },
          "forward",
          1,
        ),
      );
    }

    const anchorModel: TreeNodeModel = {
      key: `anchor:${timeline.anchor.paper.id}`,
      paper: timeline.anchor.paper,
      side: "anchor",
      depth: 0,
      relationType: "anchor",
      relationLabel: "当前锚点",
      reason: getQuietReason(timeline.anchor, "anchor"),
      readingStatus: timeline.anchor.reading_state?.status ?? null,
      isFavorite: resolveFavorite(timeline.anchor.paper, favoriteOverrides),
      canExpand: false,
      children: [],
    };

    // Measure subtree vertical span
    const spanMap = new Map<string, number>();
    const measureSpan = (node: TreeNodeModel): number => {
      if (node.children.length === 0) {
        spanMap.set(node.key, NODE_H);
        return NODE_H;
      }
      const totalChildren =
        node.children.reduce((acc, child) => acc + measureSpan(child), 0) +
        GAP_Y * (node.children.length - 1);
      const span = Math.max(NODE_H, totalChildren);
      spanMap.set(node.key, span);
      return span;
    };

    for (const n of backwardLevel1) measureSpan(n);
    for (const n of forwardLevel1) measureSpan(n);

    // Coordinates relative to anchor center (0, 0)
    const rawNodes: PositionedNode[] = [
      {
        model: anchorModel,
        x: -ANCHOR_W / 2,
        y: -ANCHOR_H / 2,
        w: ANCHOR_W,
        h: ANCHOR_H,
      },
    ];
    const rawEdges: TreeEdge[] = [];
    const rawQuestionHeaders: PositionedQuestionHeader[] = [];

    const placeSideTree = (
      nodes: TreeNodeModel[],
      side: "backward" | "forward",
      parentKey: string,
      parentEdgeX: number,
      parentCenterY: number,
      depth: number,
    ) => {
      if (nodes.length === 0) return;

      const totalSpan =
        nodes.reduce((acc, n) => acc + (spanMap.get(n.key) ?? NODE_H), 0) +
        GAP_Y * (nodes.length - 1);

      let cursorY = parentCenterY - totalSpan / 2;

      const centerX =
        side === "backward"
          ? -(ANCHOR_W / 2 + GAP_X + (depth - 1) * (NODE_W + GAP_X) + NODE_W / 2)
          : ANCHOR_W / 2 + GAP_X + (depth - 1) * (NODE_W + GAP_X) + NODE_W / 2;

      for (const node of nodes) {
        const span = spanMap.get(node.key) ?? NODE_H;
        const nodeCenterY = cursorY + span / 2;
        const topLeftX = centerX - NODE_W / 2;
        const topLeftY = nodeCenterY - NODE_H / 2;

        rawNodes.push({
          model: node,
          x: topLeftX,
          y: topLeftY,
          w: NODE_W,
          h: NODE_H,
        });

        const childConnectX = side === "backward" ? topLeftX + NODE_W : topLeftX;
        rawEdges.push({
          key: `edge:${parentKey}->${node.key}`,
          fromKey: parentKey,
          toKey: node.key,
          x1: parentEdgeX,
          y1: parentCenterY,
          x2: childConnectX,
          y2: nodeCenterY,
          orientation: "horizontal",
        });

        if (node.children.length > 0) {
          const nextParentEdgeX = side === "backward" ? topLeftX : topLeftX + NODE_W;
          placeSideTree(
            node.children,
            side,
            node.key,
            nextParentEdgeX,
            nodeCenterY,
            depth + 1,
          );
        }

        cursorY += span + GAP_Y;
      }
    };

    placeSideTree(backwardLevel1, "backward", anchorModel.key, -ANCHOR_W / 2, 0, 1);
    placeSideTree(forwardLevel1, "forward", anchorModel.key, ANCHOR_W / 2, 0, 1);

    // Compute horizontal bounds and lowest y before placing question branches below anchor
    let minYBeforeQuestions = -ANCHOR_H / 2;
    let maxYBeforeQuestions = ANCHOR_H / 2;
    for (const rn of rawNodes) {
      minYBeforeQuestions = Math.min(minYBeforeQuestions, rn.y);
      maxYBeforeQuestions = Math.max(maxYBeforeQuestions, rn.y + rn.h);
    }

    // Place question branches gracefully beneath the main horizontal tree
    const validBranches = timeline.question_branches.filter((b) => b.nodes.length > 0);
    if (validBranches.length > 0) {
      const qStartY = Math.max(ANCHOR_H / 2 + 78, maxYBeforeQuestions + 46);
      const totalQWidth =
        validBranches.length * QUESTION_LABEL_W +
        (validBranches.length - 1) * BRANCH_GAP_X;
      let cursorX = -totalQWidth / 2;

      for (const branch of validBranches) {
        const headerKey = `qhead:${branch.question.id}`;
        const headerX = cursorX;
        const headerY = qStartY;
        const headerCenterX = headerX + QUESTION_LABEL_W / 2;

        rawQuestionHeaders.push({
          key: headerKey,
          text: branch.question.text,
          x: headerX,
          y: headerY,
          w: QUESTION_LABEL_W,
          h: QUESTION_LABEL_H,
        });

        rawEdges.push({
          key: `edge:${anchorModel.key}->${headerKey}`,
          fromKey: anchorModel.key,
          toKey: headerKey,
          x1: 0,
          y1: ANCHOR_H / 2,
          x2: headerCenterX,
          y2: headerY,
          orientation: "vertical",
          dashed: true,
        });

        let nodeY = headerY + QUESTION_LABEL_H + 26;
        let prevKey = headerKey;
        let prevBottomY = headerY + QUESTION_LABEL_H;

        for (const qNode of branch.nodes) {
          const modelKey = `question:${branch.question.id}:${qNode.paper.id}`;
          const qModel: TreeNodeModel = {
            key: modelKey,
            paper: qNode.paper,
            side: "question",
            depth: 1,
            relationType: "question_branch",
            relationLabel: "疑问拓展",
            reason: getQuietReason(qNode, "question"),
            readingStatus: qNode.reading_state?.status ?? null,
            isFavorite: resolveFavorite(qNode.paper, favoriteOverrides),
            isArxivFrontier: qNode.is_arxiv_frontier,
            canExpand: false,
            children: [],
          };

          rawNodes.push({
            model: qModel,
            x: headerX,
            y: nodeY,
            w: NODE_W,
            h: NODE_H,
          });

          rawEdges.push({
            key: `edge:${prevKey}->${modelKey}`,
            fromKey: prevKey,
            toKey: modelKey,
            x1: headerCenterX,
            y1: prevBottomY,
            x2: headerCenterX,
            y2: nodeY,
            orientation: "vertical",
            dashed: true,
          });

          prevKey = modelKey;
          prevBottomY = nodeY + NODE_H;
          nodeY += NODE_H + 18;
        }

        cursorX += QUESTION_LABEL_W + BRANCH_GAP_X;
      }
    }

    // Shift everything into positive canvas space with generous padding
    let minX = -ANCHOR_W / 2;
    let maxX = ANCHOR_W / 2;
    let minY = minYBeforeQuestions;
    let maxY = maxYBeforeQuestions;

    for (const rn of rawNodes) {
      minX = Math.min(minX, rn.x);
      maxX = Math.max(maxX, rn.x + rn.w);
      minY = Math.min(minY, rn.y);
      maxY = Math.max(maxY, rn.y + rn.h);
    }
    for (const qh of rawQuestionHeaders) {
      minX = Math.min(minX, qh.x);
      maxX = Math.max(maxX, qh.x + qh.w);
      minY = Math.min(minY, qh.y);
      maxY = Math.max(maxY, qh.y + qh.h);
    }

    const shiftX = -minX + CANVAS_PAD;
    const shiftY = -minY + CANVAS_PAD;
    const canvasWidth = maxX - minX + CANVAS_PAD * 2;
    const canvasHeight = maxY - minY + CANVAS_PAD * 2;

    const nodes = rawNodes.map((n) => ({
      ...n,
      x: n.x + shiftX,
      y: n.y + shiftY,
    }));
    const edges = rawEdges.map((e) => ({
      ...e,
      x1: e.x1 + shiftX,
      y1: e.y1 + shiftY,
      x2: e.x2 + shiftX,
      y2: e.y2 + shiftY,
    }));
    const questionHeaders = rawQuestionHeaders.map((qh) => ({
      ...qh,
      x: qh.x + shiftX,
      y: qh.y + shiftY,
    }));

    const anchorCenterX = shiftX;
    const anchorCenterY = shiftY;

    const leftHeadingPos =
      backwardLevel1.length > 0
        ? {
            x: shiftX - (ANCHOR_W / 2 + GAP_X + NODE_W),
            y: minYBeforeQuestions + shiftY - 34,
          }
        : null;
    const rightHeadingPos =
      forwardLevel1.length > 0
        ? {
            x: shiftX + (ANCHOR_W / 2 + GAP_X),
            y: minYBeforeQuestions + shiftY - 34,
          }
        : null;

    return {
      nodes,
      edges,
      questionHeaders,
      canvasWidth,
      canvasHeight,
      anchorCenterX,
      anchorCenterY,
      leftHeadingPos,
      rightHeadingPos,
      nodeByKey: new Map(nodes.map((n) => [n.model.key, n])),
    };
  }, [timeline, expandedMap, favoriteOverrides]);

  const centerOnAnchor = useCallback(
    (targetScale = 0.92) => {
      if (!layout || !viewportRef.current) return;
      const rect = viewportRef.current.getBoundingClientRect();
      const nextScale = clampScale(targetScale);
      setScale(nextScale);
      setOffset({
        x: Math.round(rect.width / 2 - layout.anchorCenterX * nextScale),
        y: Math.round(rect.height * 0.44 - layout.anchorCenterY * nextScale),
      });
    },
    [layout],
  );

  // Center viewport once when anchor changes or layout first mounts
  const centeredAnchorRef = useRef<string | null>(null);
  useEffect(() => {
    if (!layout || !anchorId) return;
    if (centeredAnchorRef.current === anchorId) return;
    centeredAnchorRef.current = anchorId;
    centerOnAnchor(0.92);
  }, [layout, anchorId, centerOnAnchor]);

  const handleZoomBy = (delta: number) => {
    const viewport = viewportRef.current;
    if (!viewport) {
      setScale((prev) => clampScale(prev + delta));
      return;
    }
    const rect = viewport.getBoundingClientRect();
    const cx = rect.width / 2;
    const cy = rect.height / 2;

    setScale((prevScale) => {
      const nextScale = clampScale(prevScale + delta);
      if (nextScale === prevScale) return prevScale;
      const ratio = nextScale / prevScale;
      setOffset((prevOffset) => ({
        x: Math.round(cx - (cx - prevOffset.x) * ratio),
        y: Math.round(cy - (cy - prevOffset.y) * ratio),
      }));
      return nextScale;
    });
  };

  const handleWheel = (e: ReactWheelEvent<HTMLDivElement>) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      const delta = e.deltaY < 0 ? 0.08 : -0.08;
      handleZoomBy(delta);
      return;
    }
    // Natural pan on scroll / two-finger trackpad gesture
    setOffset((prev) => ({
      x: prev.x - e.deltaX,
      y: prev.y - e.deltaY,
    }));
  };

  const handlePointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    if (target.closest("button") || target.closest("[data-tree-card='true']")) {
      return;
    }
    e.currentTarget.setPointerCapture(e.pointerId);
    dragOriginRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      originX: offset.x,
      originY: offset.y,
    };
    setIsDragging(true);
  };

  const handlePointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragOriginRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    setOffset({
      x: drag.originX + (e.clientX - drag.startX),
      y: drag.originY + (e.clientY - drag.startY),
    });
  };

  const handlePointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragOriginRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    dragOriginRef.current = null;
    setIsDragging(false);
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
  };

  const handleToggleExpand = async (node: TreeNodeModel) => {
    if (node.side !== "backward" && node.side !== "forward") return;
    setExpandError(null);

    // Collapse if already expanded
    if (expandedMap[node.key]) {
      setExpandedMap((prev) => {
        const next = { ...prev };
        delete next[node.key];
        return next;
      });
      return;
    }

    setLoadingKeys((prev) => ({ ...prev, [node.key]: true }));
    try {
      const res = await getPaperNeighbors(node.paper.id, {
        limit: 4,
        topicId,
      });
      const directional = node.side === "backward" ? res.backward : res.forward;

      // Collect currently visible paper IDs to prevent cycles/duplicates
      const existingIds = new Set<string>();
      layout?.nodes.forEach((pn) => existingIds.add(pn.model.paper.id));
      const fresh = directional.filter((item) => !existingIds.has(item.paper.id));

      if (fresh.length === 0) {
        setEmptyHintKeys((prev) => ({ ...prev, [node.key]: true }));
      } else {
        setEmptyHintKeys((prev) => {
          const next = { ...prev };
          delete next[node.key];
          return next;
        });
        setExpandedMap((prev) => ({ ...prev, [node.key]: fresh }));
      }
    } catch (err) {
      setExpandError(err instanceof Error ? err.message : "展开关联文献失败");
    } finally {
      setLoadingKeys((prev) => {
        const next = { ...prev };
        delete next[node.key];
        return next;
      });
    }
  };

  if (!timeline || !timeline.anchor || !layout) {
    return (
      <div className="h-full flex flex-col items-center justify-center bg-[#FAF9F6] gap-3 text-[#8C877E]">
        <p className="text-[13.5px]">当前课题暂无可展示的文献树</p>
        <button
          type="button"
          onClick={onBackToReader}
          className="text-[12.5px] text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
        >
          返回阅读
        </button>
      </div>
    );
  }

  const inspectedKey = hoveredKey ?? selectedKey;
  const inspectedNode = inspectedKey ? layout.nodeByKey.get(inspectedKey)?.model ?? null : null;

  return (
    <div className="relative h-full w-full overflow-hidden flex flex-col bg-[#F7F5F0]">
      {/* Quiet top toolbar */}
      <div className="h-11 shrink-0 bg-[#FAF9F6]/95 border-b border-[#E6E2DA] px-4 flex items-center justify-between gap-4 select-none z-20">
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={onBackToReader}
            className="inline-flex items-center gap-1 text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] transition-colors shrink-0"
          >
            <span aria-hidden="true">←</span>
            <span>返回阅读</span>
          </button>
          <span className="h-3.5 w-px bg-[#E0DCD3] shrink-0" aria-hidden="true" />
          <span className="text-[13px] font-medium text-[#1B1A18] shrink-0">
            双向文献树
          </span>
          <span className="text-[12px] text-[#8C877E] truncate hidden md:inline">
            {timeline.topic.name}
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {expandError && (
            <span className="text-[12px] text-[#8F3A2B] mr-1">{expandError}</span>
          )}
          <div className="inline-flex items-center border border-[#E2DDD4] rounded-md bg-[#FAF9F6] text-[12px] text-[#5C5852]">
            <button
              type="button"
              onClick={() => handleZoomBy(-0.12)}
              className="px-2 py-1 hover:text-[#1B1A18] hover:bg-[#F0EDE6] transition-colors rounded-l-md"
              title="缩小"
              aria-label="缩小"
            >
              −
            </button>
            <span className="px-2 py-1 tabular-nums text-[11.5px] text-[#7A756D] border-x border-[#ECE9E2] min-w-[46px] text-center">
              {Math.round(scale * 100)}%
            </span>
            <button
              type="button"
              onClick={() => handleZoomBy(0.12)}
              className="px-2 py-1 hover:text-[#1B1A18] hover:bg-[#F0EDE6] transition-colors"
              title="放大"
              aria-label="放大"
            >
              +
            </button>
            <button
              type="button"
              onClick={() => centerOnAnchor(0.92)}
              className="px-2.5 py-1 border-l border-[#ECE9E2] hover:text-[#1B1A18] hover:bg-[#F0EDE6] transition-colors rounded-r-md"
              title="重置视图居中"
            >
              重置
            </button>
          </div>
        </div>
      </div>

      {/* Interactive pan & zoom canvas */}
      <div
        ref={viewportRef}
        onWheel={handleWheel}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onClick={() => setSelectedKey(null)}
        className={`relative flex-1 min-h-0 overflow-hidden select-none ${
          isDragging ? "cursor-grabbing" : "cursor-grab"
        }`}
        style={{
          backgroundImage:
            "radial-gradient(rgba(140, 135, 126, 0.16) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
      >
        <div
          style={{
            width: layout.canvasWidth,
            height: layout.canvasHeight,
            transform: `translate(${offset.x}px, ${offset.y}px) scale(${scale})`,
            transformOrigin: "0 0",
          }}
          className="relative will-change-transform"
        >
          {/* Quiet directional labels */}
          {layout.leftHeadingPos && (
            <div
              style={{
                left: layout.leftHeadingPos.x,
                top: layout.leftHeadingPos.y,
                width: NODE_W,
              }}
              className="absolute text-right text-[11.5px] tracking-wide text-[#8C877E] pointer-events-none"
            >
              ← 往前回溯
            </div>
          )}
          {layout.rightHeadingPos && (
            <div
              style={{
                left: layout.rightHeadingPos.x,
                top: layout.rightHeadingPos.y,
                width: NODE_W,
              }}
              className="absolute text-left text-[11.5px] tracking-wide text-[#8C877E] pointer-events-none"
            >
              往后演进 →
            </div>
          )}

          {/* Pure SVG Bezier edges */}
          <svg
            width={layout.canvasWidth}
            height={layout.canvasHeight}
            className="absolute inset-0 pointer-events-none overflow-visible"
          >
            {layout.edges.map((edge) => {
              const highlighted =
                inspectedKey !== null &&
                (edge.fromKey === inspectedKey || edge.toKey === inspectedKey);

              let pathD: string;
              if (edge.orientation === "horizontal") {
                const mx = (edge.x1 + edge.x2) / 2;
                pathD = `M ${edge.x1} ${edge.y1} C ${mx} ${edge.y1}, ${mx} ${edge.y2}, ${edge.x2} ${edge.y2}`;
              } else {
                const my = (edge.y1 + edge.y2) / 2;
                pathD = `M ${edge.x1} ${edge.y1} C ${edge.x1} ${my}, ${edge.x2} ${my}, ${edge.x2} ${edge.y2}`;
              }

              return (
                <path
                  key={edge.key}
                  d={pathD}
                  fill="none"
                  stroke={highlighted ? "#7A756D" : "#D4CFC6"}
                  strokeWidth={highlighted ? 1.75 : 1.25}
                  strokeDasharray={edge.dashed ? "4 4" : undefined}
                  className="transition-colors duration-150"
                />
              );
            })}
          </svg>

          {/* Question branch labels */}
          {layout.questionHeaders.map((qh) => (
            <div
              key={qh.key}
              style={{
                left: qh.x,
                top: qh.y,
                width: qh.w,
                height: qh.h,
              }}
              data-tree-card="true"
              className="absolute rounded-lg border border-dashed border-[#D6D1C7] bg-[#FAF9F6] px-3 py-2 flex flex-col justify-center"
              title={qh.text}
            >
              <span className="text-[10.5px] text-[#9B968D]">↳ 疑问分支</span>
              <p className="text-[12px] text-[#3A3733] font-medium truncate">
                {qh.text}
              </p>
            </div>
          ))}

          {/* Positioned paper node cards */}
          {layout.nodes.map((pn) => {
            const { model } = pn;
            const isAnchor = model.side === "anchor";
            const isReadingNow = model.paper.id === activePaperId;
            const read = isReadStatus(model.readingStatus);
            const statusText = formatReadingStatus(model.readingStatus);
            const isExpanded = Boolean(expandedMap[model.key]);
            const isLoading = Boolean(loadingKeys[model.key]);
            const hasNoMore = Boolean(emptyHintKeys[model.key]);
            const isSelected = selectedKey === model.key;

            return (
              <div
                key={model.key}
                data-tree-card="true"
                style={{
                  left: pn.x,
                  top: pn.y,
                  width: pn.w,
                  height: pn.h,
                }}
                onMouseEnter={() => setHoveredKey(model.key)}
                onMouseLeave={() =>
                  setHoveredKey((prev) => (prev === model.key ? null : prev))
                }
                onClick={(e) => {
                  e.stopPropagation();
                  setSelectedKey((prev) => (prev === model.key ? null : model.key));
                }}
                className={`group absolute rounded-lg px-3.5 py-2.5 flex flex-col justify-between transition-all cursor-pointer ${
                  isAnchor
                    ? "bg-white border-[1.5px] border-[#1B1A18] shadow-[0_8px_24px_rgba(27,26,24,0.07)]"
                    : isSelected
                      ? "bg-white border border-[#8C877E] shadow-[0_6px_18px_rgba(27,26,24,0.06)]"
                      : "bg-[#FFFDF9] border border-[#E4DFD6] hover:border-[#B8B2A7] shadow-[0_2px_8px_rgba(27,26,24,0.03)]"
                }`}
              >
                {/* Header: relation label + status + favorite */}
                <div className="flex items-center justify-between gap-2 min-w-0">
                  <span
                    className={`text-[11px] truncate ${
                      isAnchor ? "text-[#1B1A18] font-medium" : "text-[#8C877E]"
                    }`}
                  >
                    {model.relationLabel}
                    {isReadingNow && !isAnchor ? " · 正在看" : ""}
                    {!isReadingNow && statusText && !isAnchor ? ` · ${statusText}` : ""}
                  </span>

                  <FavoriteButton
                    isFavorite={model.isFavorite}
                    onToggle={() => onToggleFavorite(model.paper)}
                    size="sm"
                    hoverReveal={!isAnchor && !isSelected}
                  />
                </div>

                {/* Paper title (up to 2 lines, English preserved) */}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpenPaper(model.paper);
                  }}
                  title={model.paper.title}
                  className={`text-left leading-[1.35] line-clamp-2 transition-colors ${
                    isAnchor
                      ? "font-paper-serif text-[13.5px] font-medium text-[#1B1A18]"
                      : read
                        ? "font-paper-serif text-[12.5px] text-[#7A756D] hover:text-[#1B1A18]"
                        : "font-paper-serif text-[12.5px] font-medium text-[#1B1A18] hover:text-[#000000]"
                  }`}
                >
                  {model.paper.title}
                </button>

                {/* Footer: year/venue + progressive actions */}
                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <span className="text-[11px] text-[#8C877E] truncate tabular-nums">
                    {formatYearVenue(model.paper)}
                  </span>

                  <div
                    className={`flex items-center gap-2 text-[11px] text-[#6E6A63] shrink-0 transition-opacity ${
                      isSelected || isLoading || isExpanded
                        ? "opacity-100"
                        : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenPaper(model.paper);
                      }}
                      className="text-[#1B1A18] hover:underline underline-offset-4 decoration-[#C7C2B8]"
                    >
                      阅读
                    </button>
                    {!isAnchor && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSetAnchor(model.paper);
                        }}
                        className="hover:text-[#1B1A18] transition-colors"
                      >
                        设为锚点
                      </button>
                    )}
                    {model.canExpand && (
                      <button
                        type="button"
                        disabled={isLoading}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleToggleExpand(model);
                        }}
                        className="hover:text-[#1B1A18] transition-colors disabled:opacity-50"
                      >
                        {isLoading
                          ? "展开中…"
                          : isExpanded
                            ? "收起"
                            : hasNoMore
                              ? "无更多"
                              : "展开"}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Quiet bottom-left hover/selection detail bar */}
        <div className="pointer-events-none absolute left-4 bottom-4 right-4 flex items-end justify-between gap-4 z-10">
          {inspectedNode ? (
            <div className="pointer-events-auto max-w-[460px] bg-[#FAF9F6]/95 backdrop-blur-sm border border-[#E2DDD4] rounded-lg px-4 py-3 shadow-[0_6px_20px_rgba(27,26,24,0.06)]">
              <div className="flex items-center justify-between gap-3 text-[11.5px] text-[#8C877E]">
                <span>
                  {inspectedNode.relationLabel}
                  {inspectedNode.readingStatus
                    ? ` · ${formatReadingStatus(inspectedNode.readingStatus)}`
                    : ""}
                </span>
                <span className="tabular-nums">{formatYearVenue(inspectedNode.paper)}</span>
              </div>
              <p className="mt-1 font-paper-serif text-[13.5px] font-medium text-[#1B1A18] leading-snug">
                {inspectedNode.paper.title}
              </p>
              {inspectedNode.paper.authors.length > 0 && (
                <p className="mt-0.5 text-[11.5px] text-[#8C877E] truncate">
                  {formatAuthors(inspectedNode.paper.authors, 4)}
                </p>
              )}
              <p className="mt-1.5 text-[12px] leading-[1.55] text-[#5C5852]">
                {inspectedNode.reason}
              </p>
            </div>
          ) : (
            <div className="text-[11.5px] text-[#9B968D] bg-[#FAF9F6]/85 px-3 py-1.5 rounded-md border border-[#ECE9E2]">
              拖拽画布平移 · 悬停卡片查看关系说明 · 点击「展开」懒加载前后分支
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
