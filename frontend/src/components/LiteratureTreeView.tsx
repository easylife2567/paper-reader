import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
} from "react";

import { getTopicTree } from "../lib/api";
import {
  formatAuthors,
  formatReadingStatus,
  formatRelationType,
  formatTreeNodeRole,
  formatYearVenue,
  isReadStatus,
} from "../lib/format";
import type {
  Paper,
  TopicTree,
  TopicTreeEdge,
  TopicTreeNode,
  TreeNodeRole,
} from "../types/api";
import { FavoriteButton } from "./FavoriteButton";

const ANCHOR_W = 272;
const ANCHOR_H = 114;
const CANDIDATE_W = 260;
const CANDIDATE_H = 104;
const QUESTION_W = 252;
const QUESTION_H = 98;

const COL_STRIDE = 356;
const GAP_Y = 24;
const CANVAS_PAD_X = 240;
const CANVAS_PAD_Y = 180;

const MIN_SCALE = 0.4;
const MAX_SCALE = 1.6;

interface PositionedNode {
  node: TopicTreeNode;
  colIdx: number;
  x: number;
  y: number;
  w: number;
  h: number;
  cx: number;
  cy: number;
}

interface YearColumnMeta {
  colIdx: number;
  key: string;
  label: string;
  year: number | null;
  centerX: number;
  nodeCount: number;
}

interface PositionedEdge {
  key: string;
  fromId: string;
  toId: string;
  relationType: string;
  reason: string | null;
  pathD: string;
  dashed: boolean;
  isMainSpine: boolean;
  isQuestion: boolean;
}

interface LiteratureTreeViewProps {
  tree: TopicTree | null;
  loading: boolean;
  errorMessage: string | null;
  activePaperId: string | null;
  busyPaperId: string | null;
  busyActionLabel?: string | null;
  highlightedPaperIds: string[];
  favoriteOverrides: Record<
    string,
    { is_favorite: boolean; favorited_at: string | null }
  >;
  onOpenPaper: (paper: Paper) => void;
  onSetAnchor: (paper: Paper) => Promise<void>;
  onExpandNode: (paper: Paper, direction: "backward" | "forward") => Promise<void>;
  onHideNode: (paper: Paper) => Promise<void>;
  onRestoreNode: (paperId: string) => Promise<void>;
  onToggleFavorite: (paper: Paper) => void;
  onRefreshTree: () => void;
  onBackToHome: () => void;
  onBackToReader: () => void;
  canBackToReader: boolean;
}

function clampScale(val: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, Number(val.toFixed(2))));
}

function resolveFavorite(
  paper: Paper,
  overrides: Record<string, { is_favorite: boolean; favorited_at: string | null }>,
): boolean {
  const ov = overrides[paper.id];
  return ov ? ov.is_favorite : Boolean(paper.is_favorite);
}

function getNodeDimensions(role: TreeNodeRole): { w: number; h: number } {
  if (role === "current_anchor" || role === "history_anchor") {
    return { w: ANCHOR_W, h: ANCHOR_H };
  }
  if (role === "question_leaf") {
    return { w: QUESTION_W, h: QUESTION_H };
  }
  return { w: CANDIDATE_W, h: CANDIDATE_H };
}

function getRolePriority(role: TreeNodeRole): number {
  switch (role) {
    case "current_anchor":
      return 0;
    case "history_anchor":
      return 1;
    case "candidate":
      return 2;
    case "question_leaf":
      return 3;
    default:
      return 4;
  }
}

function getNodeQuietReason(node: TopicTreeNode): string {
  const reason = node.reason?.trim();
  if (reason) return reason;
  if (node.node_role === "current_anchor") {
    return "当前聚焦锚点，可向左侧溯源基础文献或向右侧追踪后续演进。";
  }
  if (node.node_role === "history_anchor") {
    return "曾设为锚点的历史脉络节点，其关联分支已被永久保留。";
  }
  if (node.node_role === "question_leaf") {
    return "由阅读疑问生长出的定向拓展文献。";
  }
  if (node.direction === "backward") return "当前脉络的前置基础文献候选。";
  if (node.direction === "forward") return "当前脉络的后续演进文献候选。";
  return "与当前研究方向相关的精选候选文献。";
}

export function LiteratureTreeView({
  tree,
  loading,
  errorMessage,
  activePaperId,
  busyPaperId,
  busyActionLabel,
  highlightedPaperIds,
  favoriteOverrides,
  onOpenPaper,
  onSetAnchor,
  onExpandNode,
  onHideNode,
  onRestoreNode,
  onToggleFavorite,
  onRefreshTree,
  onBackToHome,
  onBackToReader,
  canBackToReader,
}: LiteratureTreeViewProps) {
  const viewportRef = useRef<HTMLDivElement>(null);

  const [collapseUnreadBranches, setCollapseUnreadBranches] = useState(false);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  // Hidden nodes recovery popover
  const [hiddenDrawerOpen, setHiddenDrawerOpen] = useState(false);
  const [hiddenNodes, setHiddenNodes] = useState<TopicTreeNode[]>([]);
  const [hiddenLoading, setHiddenLoading] = useState(false);
  const [restoringPaperId, setRestoringPaperId] = useState<string | null>(null);

  // Pan & zoom state
  const [scale, setScale] = useState(0.92);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const dragOriginRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    originX: number;
    originY: number;
  } | null>(null);

  const topicId = tree?.topic.id ?? null;
  const currentAnchorId = tree?.current_anchor_id ?? null;
  const highlightedSet = useMemo(
    () => new Set(highlightedPaperIds),
    [highlightedPaperIds],
  );

  // Close hidden drawer when topic changes or hidden count drops to 0
  useEffect(() => {
    setHiddenDrawerOpen(false);
    setHiddenNodes([]);
    setHoveredId(null);
    setSelectedId(null);
  }, [topicId]);

  useEffect(() => {
    if (!tree || tree.hidden_count === 0) {
      setHiddenDrawerOpen(false);
      setHiddenNodes([]);
    }
  }, [tree]);

  const loadHiddenNodes = useCallback(async () => {
    if (!topicId) return;
    setHiddenLoading(true);
    try {
      const fullTree = await getTopicTree(topicId, true);
      setHiddenNodes(fullTree.nodes.filter((n) => n.status === "hidden"));
    } catch {
      setHiddenNodes([]);
    } finally {
      setHiddenLoading(false);
    }
  }, [topicId]);

  const handleToggleHiddenDrawer = () => {
    setHiddenDrawerOpen((prev) => {
      const next = !prev;
      if (next) {
        void loadHiddenNodes();
      }
      return next;
    });
  };

  const handleRestoreClick = async (paperId: string) => {
    setRestoringPaperId(paperId);
    try {
      await onRestoreNode(paperId);
      setHiddenNodes((prev) => prev.filter((n) => n.paper_id !== paperId));
    } finally {
      setRestoringPaperId(null);
    }
  };

  const questionMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const q of tree?.questions ?? []) {
      map.set(q.id, q.text);
    }
    return map;
  }, [tree?.questions]);

  // Compute visible nodes (with optional collapse of unread peripheral branches)
  const { visibleNodes, collapsedCount } = useMemo(() => {
    if (!tree) return { visibleNodes: [] as TopicTreeNode[], collapsedCount: 0 };
    const activeNodes = tree.nodes.filter((n) => n.status === "active");
    if (!collapseUnreadBranches) {
      return { visibleNodes: activeNodes, collapsedCount: 0 };
    }

    const directAnchorNeighborIds = new Set<string>();
    if (currentAnchorId) {
      directAnchorNeighborIds.add(currentAnchorId);
      for (const edge of tree.edges) {
        if (edge.source_paper_id === currentAnchorId) {
          directAnchorNeighborIds.add(edge.target_paper_id);
        } else if (edge.target_paper_id === currentAnchorId) {
          directAnchorNeighborIds.add(edge.source_paper_id);
        }
      }
      for (const node of activeNodes) {
        if (node.discovered_from_paper_id === currentAnchorId) {
          directAnchorNeighborIds.add(node.paper_id);
        }
      }
    }

    const kept = activeNodes.filter((n) => {
      if (n.node_role === "current_anchor" || n.node_role === "history_anchor") {
        return true;
      }
      if (n.paper_id === activePaperId) return true;
      if (highlightedSet.has(n.paper_id)) return true;
      if (
        n.reading_status === "mastered" ||
        n.reading_status === "skimmed" ||
        n.reading_status === "reading"
      ) {
        return true;
      }
      if (directAnchorNeighborIds.has(n.paper_id)) return true;
      return false;
    });

    return {
      visibleNodes: kept,
      collapsedCount: Math.max(0, activeNodes.length - kept.length),
    };
  }, [
    tree,
    collapseUnreadBranches,
    currentAnchorId,
    activePaperId,
    highlightedSet,
  ]);

  // Year-column layered DAG layout with barycenter crossing reduction
  const layout = useMemo(() => {
    if (!tree || visibleNodes.length === 0) return null;

    const visibleIdSet = new Set(visibleNodes.map((n) => n.paper_id));
    const nodeMap = new Map(visibleNodes.map((n) => [n.paper_id, n]));

    // Build visible edges & undirected adjacency for barycenter crossing minimization
    const activeEdges: TopicTreeEdge[] = tree.edges.filter(
      (e) =>
        visibleIdSet.has(e.source_paper_id) &&
        visibleIdSet.has(e.target_paper_id) &&
        e.source_paper_id !== e.target_paper_id,
    );

    const neighborsMap = new Map<string, Set<string>>();
    for (const n of visibleNodes) {
      neighborsMap.set(n.paper_id, new Set());
    }
    for (const e of activeEdges) {
      neighborsMap.get(e.source_paper_id)?.add(e.target_paper_id);
      neighborsMap.get(e.target_paper_id)?.add(e.source_paper_id);
    }
    for (const n of visibleNodes) {
      if (
        n.discovered_from_paper_id &&
        visibleIdSet.has(n.discovered_from_paper_id) &&
        n.discovered_from_paper_id !== n.paper_id
      ) {
        neighborsMap.get(n.paper_id)?.add(n.discovered_from_paper_id);
        neighborsMap.get(n.discovered_from_paper_id)?.add(n.paper_id);
      }
    }

    // 1. Group nodes into year columns (ascending left -> right)
    const numericYearsSet = new Set<number>();
    let hasUnknownYear = false;
    for (const n of visibleNodes) {
      if (typeof n.paper.year === "number" && Number.isFinite(n.paper.year)) {
        numericYearsSet.add(n.paper.year);
      } else {
        hasUnknownYear = true;
      }
    }

    const sortedYears = Array.from(numericYearsSet).sort((a, b) => a - b);
    const columnDefs: Array<{ key: string; label: string; year: number | null }> =
      sortedYears.map((yr) => ({
        key: String(yr),
        label: String(yr),
        year: yr,
      }));

    if (hasUnknownYear) {
      const anchorYear = currentAnchorId
        ? nodeMap.get(currentAnchorId)?.paper.year ?? null
        : null;
      let insertIdx = columnDefs.length;
      if (anchorYear !== null) {
        const anchorColIdx = sortedYears.indexOf(anchorYear);
        if (anchorColIdx >= 0) {
          insertIdx = anchorColIdx + 1;
        }
      } else if (columnDefs.length > 0) {
        insertIdx = Math.ceil(columnDefs.length / 2);
      }
      columnDefs.splice(insertIdx, 0, {
        key: "unknown",
        label: "未标年份",
        year: null,
      });
    }

    const colIndexByKey = new Map(columnDefs.map((c, idx) => [c.key, idx]));
    const columns: TopicTreeNode[][] = columnDefs.map(() => []);
    const colOfPaper = new Map<string, number>();

    for (const n of visibleNodes) {
      const key =
        typeof n.paper.year === "number" && Number.isFinite(n.paper.year)
          ? String(n.paper.year)
          : "unknown";
      const idx = colIndexByKey.get(key) ?? 0;
      columns[idx].push(n);
      colOfPaper.set(n.paper_id, idx);
    }

    // Initial deterministic sort per column: anchors centered, others by priority + title
    const centerBiasSort = (list: TopicTreeNode[]): TopicTreeNode[] => {
      const sorted = [...list].sort((a, b) => {
        const pa = getRolePriority(a.node_role);
        const pb = getRolePriority(b.node_role);
        if (pa !== pb) return pa - pb;
        return a.paper.title.localeCompare(b.paper.title);
      });
      // Place highest-priority items (anchors) toward the vertical center of the column
      const centered: TopicTreeNode[] = [];
      let placeTop = false;
      for (const item of sorted) {
        if (centered.length === 0) {
          centered.push(item);
        } else if (placeTop) {
          centered.unshift(item);
        } else {
          centered.push(item);
        }
        placeTop = !placeTop;
      }
      return centered;
    };

    for (let i = 0; i < columns.length; i++) {
      columns[i] = centerBiasSort(columns[i]);
    }

    // 2. Barycenter sweeping from anchor column outward (2 passes) to reduce edge crossings
    const yOrderMap = new Map<string, number>();
    const assignColumnY = (colIdx: number, preferNeighborCenter: boolean) => {
      const list = columns[colIdx];
      if (list.length === 0) return;

      const dims = list.map((n) => getNodeDimensions(n.node_role));
      const totalH =
        dims.reduce((acc, d) => acc + d.h, 0) + GAP_Y * Math.max(0, list.length - 1);

      let centerShift = 0;
      if (preferNeighborCenter) {
        const neighborYs: number[] = [];
        for (const n of list) {
          const nbs = neighborsMap.get(n.paper_id);
          if (!nbs) continue;
          for (const nbId of nbs) {
            if (colOfPaper.get(nbId) !== colIdx && yOrderMap.has(nbId)) {
              neighborYs.push(yOrderMap.get(nbId)!);
            }
          }
        }
        if (neighborYs.length > 0) {
          const avg =
            neighborYs.reduce((sum, v) => sum + v, 0) / neighborYs.length;
          // Mildly pull sparse columns toward their neighbors while staying near spine
          centerShift = Math.max(-220, Math.min(220, avg * 0.65));
        }
      }

      let cursorY = centerShift - totalH / 2;
      for (let i = 0; i < list.length; i++) {
        const cy = cursorY + dims[i].h / 2;
        yOrderMap.set(list[i].paper_id, cy);
        cursorY += dims[i].h + GAP_Y;
      }
    };

    const anchorColIdx =
      currentAnchorId && colOfPaper.has(currentAnchorId)
        ? colOfPaper.get(currentAnchorId)!
        : Math.floor(columns.length / 2);

    // Seed initial Y positions for all columns
    for (let i = 0; i < columns.length; i++) {
      assignColumnY(i, false);
    }

    const reorderColumnByBarycenter = (colIdx: number, refSide: "left" | "right" | "both") => {
      const list = columns[colIdx];
      if (list.length <= 1) return;

      const scored = list.map((node, origIdx) => {
        const nbs = neighborsMap.get(node.paper_id);
        const ys: number[] = [];
        if (nbs) {
          for (const nbId of nbs) {
            const nbCol = colOfPaper.get(nbId);
            if (nbCol === undefined || nbCol === colIdx) continue;
            if (refSide === "left" && nbCol >= colIdx) continue;
            if (refSide === "right" && nbCol <= colIdx) continue;
            const nbY = yOrderMap.get(nbId);
            if (nbY !== undefined) ys.push(nbY);
          }
        }
        const bary =
          ys.length > 0
            ? ys.reduce((a, b) => a + b, 0) / ys.length
            : (yOrderMap.get(node.paper_id) ?? 0);
        return { node, bary, origIdx };
      });

      scored.sort((a, b) => {
        if (Math.abs(a.bary - b.bary) > 4) return a.bary - b.bary;
        const pa = getRolePriority(a.node.node_role);
        const pb = getRolePriority(b.node.node_role);
        if (pa !== pb) return pa - pb;
        return a.origIdx - b.origIdx;
      });
      columns[colIdx] = scored.map((s) => s.node);
    };

    for (let pass = 0; pass < 2; pass++) {
      for (let c = anchorColIdx - 1; c >= 0; c--) {
        reorderColumnByBarycenter(c, "right");
        assignColumnY(c, true);
      }
      for (let c = anchorColIdx + 1; c < columns.length; c++) {
        reorderColumnByBarycenter(c, "left");
        assignColumnY(c, true);
      }
      reorderColumnByBarycenter(anchorColIdx, "both");
      assignColumnY(anchorColIdx, false);
    }

    // 3. Final coordinates in raw space (colIdx * COL_STRIDE, yOrderMap)
    const rawNodes: PositionedNode[] = [];
    for (let colIdx = 0; colIdx < columns.length; colIdx++) {
      const colCenterX = colIdx * COL_STRIDE;
      for (const node of columns[colIdx]) {
        const { w, h } = getNodeDimensions(node.node_role);
        const cy = yOrderMap.get(node.paper_id) ?? 0;
        rawNodes.push({
          node,
          colIdx,
          x: colCenterX - w / 2,
          y: cy - h / 2,
          w,
          h,
          cx: colCenterX,
          cy,
        });
      }
    }

    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const rn of rawNodes) {
      minX = Math.min(minX, rn.x);
      maxX = Math.max(maxX, rn.x + rn.w);
      minY = Math.min(minY, rn.y);
      maxY = Math.max(maxY, rn.y + rn.h);
    }

    const shiftX = -minX + CANVAS_PAD_X;
    const shiftY = -minY + CANVAS_PAD_Y;
    const canvasWidth = maxX - minX + CANVAS_PAD_X * 2;
    const canvasHeight = maxY - minY + CANVAS_PAD_Y * 2;

    const positionedNodes: PositionedNode[] = rawNodes.map((rn) => ({
      ...rn,
      x: rn.x + shiftX,
      y: rn.y + shiftY,
      cx: rn.cx + shiftX,
      cy: rn.cy + shiftY,
    }));

    const posById = new Map(positionedNodes.map((pn) => [pn.node.paper_id, pn]));

    const yearColumns: YearColumnMeta[] = columnDefs.map((def, idx) => ({
      colIdx: idx,
      key: def.key,
      label: def.label,
      year: def.year,
      centerX: idx * COL_STRIDE + shiftX,
      nodeCount: columns[idx].length,
    }));

    // 4. Build deduplicated smooth SVG Bezier edges
    const seenEdgePairs = new Set<string>();
    const positionedEdges: PositionedEdge[] = [];

    const addVisualEdge = (
      fromId: string,
      toId: string,
      relationType: string,
      reason: string | null,
    ) => {
      const a = posById.get(fromId);
      const b = posById.get(toId);
      if (!a || !b) return;

      const pairKey = fromId < toId ? `${fromId}|${toId}` : `${toId}|${fromId}`;
      if (seenEdgePairs.has(pairKey)) return;
      seenEdgePairs.add(pairKey);

      const isQuestion =
        relationType === "question_branch" ||
        a.node.node_role === "question_leaf" ||
        b.node.node_role === "question_leaf";
      const bothAnchors =
        (a.node.node_role === "current_anchor" ||
          a.node.node_role === "history_anchor") &&
        (b.node.node_role === "current_anchor" ||
          b.node.node_role === "history_anchor");
      const dashed =
        isQuestion ||
        (!bothAnchors &&
          (a.node.node_role === "candidate" || b.node.node_role === "candidate"));

      let pathD: string;
      if (a.colIdx === b.colIdx) {
        // Same-year column arc: curve smoothly along right or left outer side
        const top = a.cy <= b.cy ? a : b;
        const bottom = a.cy <= b.cy ? b : a;
        const useRight = a.colIdx >= anchorColIdx;
        const x1 = useRight ? top.x + top.w : top.x;
        const x2 = useRight ? bottom.x + bottom.w : bottom.x;
        const arcOffset = useRight ? 42 : -42;
        const cx = (useRight ? Math.max(x1, x2) : Math.min(x1, x2)) + arcOffset;
        pathD = `M ${x1} ${top.cy} C ${cx} ${top.cy}, ${cx} ${bottom.cy}, ${x2} ${bottom.cy}`;
      } else {
        const left = a.colIdx < b.colIdx ? a : b;
        const right = a.colIdx < b.colIdx ? b : a;
        const x1 = left.x + left.w;
        const y1 = left.cy;
        const x2 = right.x;
        const y2 = right.cy;
        const colSpan = right.colIdx - left.colIdx;
        if (colSpan === 1) {
          const mx = (x1 + x2) / 2;
          pathD = `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`;
        } else {
          // Multi-column span: gently arch slightly away from center line to avoid passing over middle cards
          const midY = (y1 + y2) / 2;
          const arch = midY <= shiftY ? -42 : 42;
          const c1x = x1 + (x2 - x1) * 0.32;
          const c2x = x1 + (x2 - x1) * 0.68;
          pathD = `M ${x1} ${y1} C ${c1x} ${y1 + arch}, ${c2x} ${y2 + arch}, ${x2} ${y2}`;
        }
      }

      positionedEdges.push({
        key: `edge:${pairKey}`,
        fromId,
        toId,
        relationType,
        reason,
        pathD,
        dashed,
        isMainSpine: bothAnchors,
        isQuestion,
      });
    };

    for (const e of activeEdges) {
      addVisualEdge(e.source_paper_id, e.target_paper_id, e.relation_type, e.reason);
    }
    // Fallback for any node with discovered_from_paper_id lacking an explicit edge
    for (const n of visibleNodes) {
      if (n.discovered_from_paper_id && visibleIdSet.has(n.discovered_from_paper_id)) {
        addVisualEdge(
          n.discovered_from_paper_id,
          n.paper_id,
          n.direction === "question"
            ? "question_branch"
            : n.direction === "forward"
              ? "forward_advance"
              : "backward_prereq",
          n.reason,
        );
      }
    }

    const currentAnchorPos = currentAnchorId ? posById.get(currentAnchorId) ?? null : null;

    return {
      nodes: positionedNodes,
      edges: positionedEdges,
      yearColumns,
      posById,
      canvasWidth,
      canvasHeight,
      contentBounds: {
        minX: CANVAS_PAD_X,
        maxX: canvasWidth - CANVAS_PAD_X,
        minY: CANVAS_PAD_Y,
        maxY: canvasHeight - CANVAS_PAD_Y,
      },
      anchorCenterX: currentAnchorPos?.cx ?? canvasWidth / 2,
      anchorCenterY: currentAnchorPos?.cy ?? canvasHeight / 2,
    };
  }, [tree, visibleNodes, currentAnchorId]);

  const focusAnchor = useCallback(
    (targetScale?: number) => {
      if (!layout || !viewportRef.current) return;
      const rect = viewportRef.current.getBoundingClientRect();
      const nextScale = clampScale(targetScale ?? 0.92);
      setScale(nextScale);
      setOffset({
        x: Math.round(rect.width / 2 - layout.anchorCenterX * nextScale),
        y: Math.round(rect.height * 0.46 - layout.anchorCenterY * nextScale),
      });
    },
    [layout],
  );

  const fitEntireTree = useCallback(() => {
    if (!layout || !viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    const contentW = Math.max(
      320,
      layout.contentBounds.maxX - layout.contentBounds.minX + 120,
    );
    const contentH = Math.max(
      240,
      layout.contentBounds.maxY - layout.contentBounds.minY + 120,
    );
    const availW = Math.max(320, rect.width - 72);
    const availH = Math.max(240, rect.height - 96);
    const fitScale = clampScale(Math.min(0.96, availW / contentW, availH / contentH));
    const centerX = (layout.contentBounds.minX + layout.contentBounds.maxX) / 2;
    const centerY = (layout.contentBounds.minY + layout.contentBounds.maxY) / 2;
    setScale(fitScale);
    setOffset({
      x: Math.round(rect.width / 2 - centerX * fitScale),
      y: Math.round(rect.height * 0.48 - centerY * fitScale),
    });
  }, [layout]);

  const focusColumn = useCallback(
    (colCenterX: number) => {
      if (!viewportRef.current) return;
      const rect = viewportRef.current.getBoundingClientRect();
      setOffset((prev) => ({
        x: Math.round(rect.width / 2 - colCenterX * scale),
        y: prev.y,
      }));
    },
    [scale],
  );

  // Auto-fit once per topic load
  const initializedTopicRef = useRef<string | null>(null);
  useEffect(() => {
    if (!layout || !topicId) return;
    if (initializedTopicRef.current === topicId) return;
    initializedTopicRef.current = topicId;
    if (layout.nodes.length <= 12) {
      fitEntireTree();
    } else {
      focusAnchor(0.9);
    }
  }, [layout, topicId, fitEntireTree, focusAnchor]);

  const handleZoomBy = (delta: number, focalClient?: { x: number; y: number }) => {
    const viewport = viewportRef.current;
    if (!viewport) {
      setScale((prev) => clampScale(prev + delta));
      return;
    }
    const rect = viewport.getBoundingClientRect();
    const cx = focalClient ? focalClient.x - rect.left : rect.width / 2;
    const cy = focalClient ? focalClient.y - rect.top : rect.height / 2;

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
      handleZoomBy(delta, { x: e.clientX, y: e.clientY });
      return;
    }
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

  if (loading && !tree) {
    return (
      <div className="h-screen w-screen flex flex-col items-center justify-center bg-[#FAF9F6] gap-3 text-[#8C877E]">
        <p className="font-paper-serif text-[14px]">正在展开持久文献树…</p>
      </div>
    );
  }

  if (errorMessage && !tree) {
    return (
      <div className="h-screen w-screen flex flex-col items-center justify-center bg-[#FAF9F6] gap-4 text-[#5C5852]">
        <p className="text-[13.5px] text-[#8F3A2B]">{errorMessage}</p>
        <div className="flex items-center gap-4 text-[13px]">
          <button
            type="button"
            onClick={onRefreshTree}
            className="text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
          >
            重试
          </button>
          <button
            type="button"
            onClick={onBackToHome}
            className="text-[#7A756D] hover:text-[#1B1A18]"
          >
            返回书房
          </button>
        </div>
      </div>
    );
  }

  if (!tree || !layout) {
    return (
      <div className="h-screen w-screen flex flex-col items-center justify-center bg-[#FAF9F6] gap-3 text-[#8C877E]">
        <p className="text-[13.5px]">当前方向暂无可展示的持久文献树</p>
        <div className="flex items-center gap-4 text-[12.5px]">
          <button
            type="button"
            onClick={onBackToHome}
            className="text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
          >
            返回书房
          </button>
          {canBackToReader && (
            <button
              type="button"
              onClick={onBackToReader}
              className="text-[#5C5852] hover:text-[#1B1A18]"
            >
              回到精读
            </button>
          )}
        </div>
      </div>
    );
  }

  const inspectedId = hoveredId ?? selectedId;
  const inspectedPos = inspectedId ? layout.posById.get(inspectedId) ?? null : null;
  const inspectedNode = inspectedPos?.node ?? null;
  const inspectedQuestion =
    inspectedNode?.question_id ? questionMap.get(inspectedNode.question_id) ?? null : null;

  // Summarize connected edge relation label for the inspected node
  const inspectedEdgeNote = (() => {
    if (!inspectedId || !layout) return null;
    const connected = layout.edges.find(
      (e) => e.toId === inspectedId || e.fromId === inspectedId,
    );
    if (!connected) return null;
    const rel = formatRelationType(connected.relationType);
    return connected.reason?.trim() ? `${rel} · ${connected.reason.trim()}` : rel;
  })();

  const totalNodes = tree.stats.total_nodes;
  const historyAnchorCount = tree.stats.history_anchor_count;
  const pendingCount = tree.stats.candidate_count;

  return (
    <div className="relative h-screen w-screen overflow-hidden flex flex-col bg-[#F7F5F0] text-[#1B1A18]">
      {/* Quiet full-width single-row top bar */}
      <header className="h-12 shrink-0 bg-[#FAF9F6]/95 border-b border-[#E6E2DA] px-4 flex items-center justify-between gap-4 select-none z-30">
        <div className="flex items-center gap-2.5 min-w-0">
          <button
            type="button"
            onClick={onBackToHome}
            className="font-paper-serif text-[14px] text-[#4C4943] hover:text-[#1B1A18] transition-colors shrink-0"
            title="返回书房主页"
          >
            PaperReader
          </button>

          <span className="h-3.5 w-px bg-[#E0DCD3] shrink-0" aria-hidden="true" />

          <button
            type="button"
            onClick={onBackToHome}
            className="px-2 py-1 text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors shrink-0"
          >
            返回书房
          </button>

          {canBackToReader && (
            <button
              type="button"
              onClick={onBackToReader}
              className="px-2 py-1 text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors shrink-0"
            >
              回到精读
            </button>
          )}

          <span className="h-3.5 w-px bg-[#E0DCD3] shrink-0" aria-hidden="true" />

          <span
            className="font-paper-serif text-[14px] font-medium text-[#1B1A18] truncate max-w-[260px]"
            title={tree.topic.name}
          >
            {tree.topic.name}
          </span>

          <span className="text-[12px] text-[#8C877E] tabular-nums hidden lg:inline shrink-0">
            共 {totalNodes} 篇 · 历史锚点 {historyAnchorCount} · 待看 {pendingCount}
            {loading ? " · 同步中…" : ""}
          </span>
        </div>

        {/* Right quiet controls */}
        <div className="flex items-center gap-2 shrink-0">
          {errorMessage && (
            <span className="text-[12px] text-[#8F3A2B] mr-1 max-w-[220px] truncate">
              {errorMessage}
            </span>
          )}

          <button
            type="button"
            onClick={() => setCollapseUnreadBranches((v) => !v)}
            className={`px-2.5 py-1 text-[12px] rounded-md border transition-colors ${
              collapseUnreadBranches
                ? "bg-[#EFECE5] border-[#CFC9BE] text-[#1B1A18] font-medium"
                : "bg-transparent border-transparent text-[#6E6A63] hover:text-[#1B1A18] hover:bg-[#F2EFE8]"
            }`}
            title="收起非当前锚点下未读的悬空旁支，聚焦主干"
          >
            {collapseUnreadBranches
              ? `已折叠未读旁支${collapsedCount > 0 ? ` (${collapsedCount})` : ""}`
              : "折叠未读旁支"}
          </button>

          {tree.hidden_count > 0 && (
            <div className="relative">
              <button
                type="button"
                onClick={handleToggleHiddenDrawer}
                className={`px-2.5 py-1 text-[12px] rounded-md transition-colors ${
                  hiddenDrawerOpen
                    ? "bg-[#EFECE5] text-[#1B1A18]"
                    : "text-[#8C877E] hover:text-[#1B1A18] hover:bg-[#F2EFE8]"
                }`}
              >
                已隐藏 {tree.hidden_count} 篇
              </button>

              {hiddenDrawerOpen && (
                <div className="absolute right-0 top-full mt-2 w-80 max-h-80 overflow-y-auto bg-[#FAF9F6] border border-[#E2DDD4] rounded-lg shadow-[0_12px_32px_rgba(27,26,24,0.1)] p-3 z-40">
                  <div className="flex items-center justify-between pb-2 mb-2 border-b border-[#ECE8E0]">
                    <span className="text-[12px] font-medium text-[#1B1A18]">
                      已隐藏的候选文献（{tree.hidden_count}）
                    </span>
                    <button
                      type="button"
                      onClick={() => setHiddenDrawerOpen(false)}
                      className="text-[13px] text-[#8C877E] hover:text-[#1B1A18] px-1"
                      aria-label="关闭"
                    >
                      ×
                    </button>
                  </div>
                  {hiddenLoading ? (
                    <p className="py-4 text-center text-[12px] text-[#8C877E]">
                      正在读取已隐藏列表…
                    </p>
                  ) : hiddenNodes.length === 0 ? (
                    <p className="py-4 text-center text-[12px] text-[#9B968D]">
                      暂无已隐藏文献
                    </p>
                  ) : (
                    <ul className="divide-y divide-[#EFECE5]">
                      {hiddenNodes.map((hn) => (
                        <li
                          key={hn.paper_id}
                          className="py-2.5 first:pt-0.5 last:pb-0.5 flex items-start justify-between gap-2.5"
                        >
                          <div className="min-w-0">
                            <p className="font-paper-serif text-[12.5px] leading-snug text-[#2A2825] line-clamp-2">
                              {hn.paper.title}
                            </p>
                            <p className="mt-0.5 text-[11px] text-[#8C877E] tabular-nums">
                              {formatYearVenue(hn.paper)}
                            </p>
                          </div>
                          <button
                            type="button"
                            disabled={restoringPaperId === hn.paper_id}
                            onClick={() => void handleRestoreClick(hn.paper_id)}
                            className="shrink-0 text-[12px] text-[#4C4943] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] disabled:opacity-40"
                          >
                            {restoringPaperId === hn.paper_id ? "恢复中…" : "恢复"}
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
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
              onClick={fitEntireTree}
              className="px-2.5 py-1 border-l border-[#ECE9E2] hover:text-[#1B1A18] hover:bg-[#F0EDE6] transition-colors"
              title="缩放以完整查看整棵文献树"
            >
              适配全图
            </button>
            <button
              type="button"
              onClick={() => focusAnchor(0.92)}
              className="px-2.5 py-1 border-l border-[#ECE9E2] hover:text-[#1B1A18] hover:bg-[#F0EDE6] transition-colors rounded-r-md"
              title="定位至当前锚点论文"
            >
              定位当前锚点
            </button>
          </div>
        </div>
      </header>

      {/* Quiet synced year ruler bar */}
      <div className="relative h-8 shrink-0 bg-[#FAF9F6]/95 border-b border-[#ECE8E0] overflow-hidden select-none z-20">
        {/* Synced column ticks */}
        <div className="absolute inset-0">
          {layout.yearColumns.map((col) => {
            const screenX = col.centerX * scale + offset.x;
            return (
              <button
                key={col.key}
                type="button"
                onClick={() => focusColumn(col.centerX)}
                style={{ left: `${screenX}px` }}
                className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 px-2 py-0.5 text-[11.5px] tabular-nums text-[#7A756D] hover:text-[#1B1A18] transition-colors whitespace-nowrap"
                title={`定位至 ${col.label} 年份列（${col.nodeCount} 篇）`}
              >
                {col.label}
              </button>
            );
          })}
        </div>

        {/* Left / right quiet axis anchors */}
        <div className="pointer-events-none absolute left-0 top-0 bottom-0 px-4 flex items-center bg-gradient-to-r from-[#FAF9F6] via-[#FAF9F6]/90 to-transparent text-[11px] tracking-wide text-[#9B968D]">
          ← 历史根基
        </div>
        <div className="pointer-events-none absolute right-0 top-0 bottom-0 px-4 flex items-center bg-gradient-to-l from-[#FAF9F6] via-[#FAF9F6]/90 to-transparent text-[11px] tracking-wide text-[#9B968D]">
          前沿叶节点 →
        </div>
      </div>

      {/* Interactive pan & zoom DAG canvas */}
      <div
        ref={viewportRef}
        onWheel={handleWheel}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onClick={() => {
          setSelectedId(null);
          setHiddenDrawerOpen(false);
        }}
        className={`relative flex-1 min-h-0 overflow-hidden select-none ${
          isDragging ? "cursor-grabbing" : "cursor-grab"
        }`}
        style={{
          backgroundImage:
            "radial-gradient(rgba(140, 135, 126, 0.14) 1px, transparent 1px)",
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
          {/* Subtle vertical year column guide hairlines */}
          {layout.yearColumns.map((col) => (
            <div
              key={`guide-${col.key}`}
              style={{ left: col.centerX, top: 0, height: layout.canvasHeight }}
              className="absolute w-px bg-[#ECE8E0]/65 pointer-events-none"
              aria-hidden="true"
            />
          ))}

          {/* Pure SVG Bezier edges */}
          <svg
            width={layout.canvasWidth}
            height={layout.canvasHeight}
            className="absolute inset-0 pointer-events-none overflow-visible"
          >
            {layout.edges.map((edge) => {
              const highlighted =
                inspectedId !== null &&
                (edge.fromId === inspectedId || edge.toId === inspectedId);

              const stroke = highlighted
                ? "#5C5852"
                : edge.isMainSpine
                  ? "#A9A297"
                  : edge.isQuestion
                    ? "#CFCAC0"
                    : "#D5D0C6";
              const strokeWidth = highlighted
                ? 1.9
                : edge.isMainSpine
                  ? 1.65
                  : 1.2;

              return (
                <path
                  key={edge.key}
                  d={edge.pathD}
                  fill="none"
                  stroke={stroke}
                  strokeWidth={strokeWidth}
                  strokeDasharray={
                    edge.isQuestion
                      ? "3 4"
                      : edge.dashed
                        ? "5 4"
                        : undefined
                  }
                  className="transition-colors duration-150"
                />
              );
            })}
          </svg>

          {/* Positioned paper node cards */}
          {layout.nodes.map((pn) => {
            const { node } = pn;
            const role = node.node_role;
            const isCurrentAnchor = role === "current_anchor";
            const isHistoryAnchor = role === "history_anchor";
            const isCandidate = role === "candidate";
            const isQuestionLeaf = role === "question_leaf";
            const isReadingNow = node.paper_id === activePaperId;
            const isSelected = selectedId === node.paper_id;
            const isBusy = busyPaperId === node.paper_id;
            const isNewlyGrown = highlightedSet.has(node.paper_id);
            const read = isReadStatus(node.reading_status);
            const statusText = formatReadingStatus(node.reading_status);
            const fav = resolveFavorite(node.paper, favoriteOverrides);
            const questionText = node.question_id
              ? questionMap.get(node.question_id) ?? null
              : null;

            const showActions = isSelected || isBusy;

            // Role-driven visual morphology (let shape & stroke speak, zero colorful tag walls)
            let cardSurfaceClass = "";
            if (isCurrentAnchor) {
              cardSurfaceClass =
                "bg-[#F3EFE6] border-2 border-[#1B1A18] shadow-[0_8px_24px_rgba(27,26,24,0.09)]";
            } else if (isHistoryAnchor) {
              cardSurfaceClass = isSelected
                ? "bg-[#FFFDF9] border border-[#4C4943] shadow-[0_6px_18px_rgba(27,26,24,0.08)]"
                : "bg-[#FFFDF9] border border-[#8C877E] hover:border-[#4C4943] shadow-[0_2px_10px_rgba(27,26,24,0.04)]";
            } else if (isQuestionLeaf) {
              cardSurfaceClass = isSelected
                ? "bg-[#FFFDF9] border border-dashed border-[#7A756D] shadow-[0_4px_14px_rgba(27,26,24,0.06)]"
                : "bg-[#FAF9F6]/85 border border-dashed border-[#D6D1C7] hover:bg-[#FFFDF9] hover:border-[#9B968D]";
            } else {
              // candidate
              cardSurfaceClass = isSelected
                ? "bg-white border border-dashed border-[#5C5852] shadow-[0_6px_16px_rgba(27,26,24,0.06)]"
                : "bg-[#FAF9F6]/95 border border-dashed border-[#C7C2B8] hover:bg-white hover:border-[#8C877E]";
            }

            return (
              <div
                key={node.paper_id}
                data-tree-card="true"
                style={{
                  left: pn.x,
                  top: pn.y,
                  width: pn.w,
                  height: pn.h,
                }}
                onMouseEnter={() => setHoveredId(node.paper_id)}
                onMouseLeave={() =>
                  setHoveredId((prev) => (prev === node.paper_id ? null : prev))
                }
                onClick={(e) => {
                  e.stopPropagation();
                  setSelectedId((prev) =>
                    prev === node.paper_id ? null : node.paper_id,
                  );
                }}
                className={`group absolute rounded-lg px-3.5 py-2.5 flex flex-col justify-between transition-all cursor-pointer ${cardSurfaceClass} ${
                  isNewlyGrown ? "ring-2 ring-[#8C7B60]/45 ring-offset-2 ring-offset-[#F7F5F0]" : ""
                }`}
              >
                {/* Quiet left endpoint pill: root_reached */}
                {node.root_reached && (
                  <span
                    title="已达根基：暂无更早相关文献"
                    className="pointer-events-auto absolute -left-2 top-1/2 -translate-x-full -translate-y-1/2 px-1.5 py-0.5 rounded-full bg-[#F4F1EA] border border-[#E0DBD1] text-[10px] leading-none text-[#8C877E] whitespace-nowrap"
                  >
                    根基
                  </span>
                )}

                {/* Quiet right endpoint pill: frontier_reached */}
                {node.frontier_reached && (
                  <span
                    title="已达前沿：暂无更新相关文献"
                    className="pointer-events-auto absolute -right-2 top-1/2 translate-x-full -translate-y-1/2 px-1.5 py-0.5 rounded-full bg-[#F4F1EA] border border-[#E0DBD1] text-[10px] leading-none text-[#8C877E] whitespace-nowrap"
                  >
                    前沿
                  </span>
                )}

                {/* Title row + quiet FavoriteButton */}
                <div className="flex items-start justify-between gap-2 min-w-0">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenPaper(node.paper);
                    }}
                    title={node.paper.title}
                    className={`text-left leading-[1.35] line-clamp-2 transition-colors ${
                      isCurrentAnchor
                        ? "font-paper-serif text-[13.5px] font-medium text-[#1B1A18]"
                        : isHistoryAnchor
                          ? "font-paper-serif text-[13px] font-medium text-[#1B1A18]"
                          : isQuestionLeaf
                            ? "font-paper-serif text-[12px] text-[#3A3733] hover:text-[#1B1A18]"
                            : read
                              ? "font-paper-serif text-[12.5px] text-[#7A756D] hover:text-[#1B1A18]"
                              : "font-paper-serif text-[12.5px] font-medium text-[#2A2825] hover:text-[#1B1A18]"
                    }`}
                  >
                    {node.paper.title}
                  </button>

                  <div className="shrink-0 pt-0.5">
                    <FavoriteButton
                      isFavorite={fav}
                      onToggle={() => onToggleFavorite(node.paper)}
                      size="sm"
                      hoverReveal={!isCurrentAnchor && !isSelected}
                    />
                  </div>
                </div>

                {/* Question source whisper for question_leaf */}
                {isQuestionLeaf && questionText && (
                  <p
                    className="text-[10.5px] text-[#8C877E] truncate"
                    title={`来源疑问：${questionText}`}
                  >
                    ↳ {questionText}
                  </p>
                )}

                {/* Bottom row: quiet meta by default, progressive action bar on hover/select */}
                <div className="relative h-5 flex items-center justify-between gap-2 overflow-hidden">
                  {/* Default meta */}
                  <div
                    className={`flex items-center justify-between w-full gap-2 text-[11px] text-[#8C877E] transition-opacity duration-150 ${
                      showActions
                        ? "opacity-0 pointer-events-none"
                        : "group-hover:opacity-0 group-focus-within:opacity-0"
                    }`}
                  >
                    <span className="truncate tabular-nums">
                      {formatYearVenue(node.paper)}
                    </span>
                    <span className="shrink-0 text-[10.5px] text-[#9B968D]">
                      {isReadingNow
                        ? "正在看"
                        : statusText
                          ? statusText
                          : isCurrentAnchor
                            ? "当前锚点"
                            : isHistoryAnchor
                              ? "历史锚点"
                              : null}
                    </span>
                  </div>

                  {/* Quiet progressive action row revealed on hover / select */}
                  <div
                    className={`absolute inset-0 flex items-center justify-between gap-1 text-[11px] transition-opacity duration-150 ${
                      showActions
                        ? "opacity-100 pointer-events-auto"
                        : "opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto group-focus-within:opacity-100 group-focus-within:pointer-events-auto"
                    }`}
                  >
                    {isBusy ? (
                      <span className="text-[11px] text-[#7A756D]">
                        {busyActionLabel || "生长中…"}
                      </span>
                    ) : (
                      <>
                        <div className="flex items-center gap-1.5 min-w-0">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onOpenPaper(node.paper);
                            }}
                            className="text-[#1B1A18] font-medium hover:underline underline-offset-4 decoration-[#B8B2A7] shrink-0"
                          >
                            精读
                          </button>

                          {!isCurrentAnchor && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                void onSetAnchor(node.paper);
                              }}
                              className="text-[#5C5852] hover:text-[#1B1A18] transition-colors shrink-0"
                            >
                              设为锚点
                            </button>
                          )}

                          <button
                            type="button"
                            disabled={node.root_reached}
                            onClick={(e) => {
                              e.stopPropagation();
                              void onExpandNode(node.paper, "backward");
                            }}
                            title={
                              node.root_reached
                                ? "已达根基，暂无更早相关文献"
                                : "围绕此篇向左溯源前置文献"
                            }
                            className="text-[#6E6A63] hover:text-[#1B1A18] disabled:text-[#B8B2A7] disabled:cursor-default transition-colors shrink-0"
                          >
                            {node.root_reached ? "已达根基" : "← 溯源"}
                          </button>

                          <button
                            type="button"
                            disabled={node.frontier_reached}
                            onClick={(e) => {
                              e.stopPropagation();
                              void onExpandNode(node.paper, "forward");
                            }}
                            title={
                              node.frontier_reached
                                ? "暂无更新相关文献"
                                : "围绕此篇向右追踪演进文献"
                            }
                            className="text-[#6E6A63] hover:text-[#1B1A18] disabled:text-[#B8B2A7] disabled:cursor-default transition-colors shrink-0"
                          >
                            {node.frontier_reached ? "暂无更新" : "→ 演进"}
                          </button>
                        </div>

                        {(isCandidate || isQuestionLeaf) && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              void onHideNode(node.paper);
                            }}
                            title="从树中隐藏该候选并尝试补位"
                            className="text-[#9B968D] hover:text-[#8F3A2B] transition-colors shrink-0"
                          >
                            跳过
                          </button>
                        )}
                      </>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Quiet bottom floating detail bar / minimal legend */}
        <div className="pointer-events-none absolute left-4 bottom-4 right-4 flex items-end justify-between gap-4 z-10">
          {inspectedNode ? (
            <div className="pointer-events-auto max-w-[500px] bg-[#FAF9F6]/96 backdrop-blur-sm border border-[#E2DDD4] rounded-lg px-4 py-3 shadow-[0_8px_24px_rgba(27,26,24,0.07)]">
              <div className="flex items-center justify-between gap-3 text-[11.5px] text-[#8C877E]">
                <span>
                  {formatTreeNodeRole(inspectedNode.node_role)}
                  {inspectedNode.reading_status
                    ? ` · ${formatReadingStatus(inspectedNode.reading_status)}`
                    : ""}
                  {inspectedNode.has_digest ? " · 已生成精读" : ""}
                </span>
                <span className="tabular-nums shrink-0">
                  {formatYearVenue(inspectedNode.paper)}
                </span>
              </div>

              <p className="mt-1 font-paper-serif text-[13.5px] font-medium text-[#1B1A18] leading-snug">
                {inspectedNode.paper.title}
              </p>

              {inspectedNode.paper.authors.length > 0 && (
                <p className="mt-0.5 text-[11.5px] text-[#8C877E] truncate">
                  {formatAuthors(inspectedNode.paper.authors, 4)}
                </p>
              )}

              {inspectedQuestion && (
                <p className="mt-1.5 text-[11.5px] text-[#6E6A63]">
                  来源疑问：{inspectedQuestion}
                </p>
              )}

              <p className="mt-1.5 text-[12px] leading-[1.58] text-[#5C5852]">
                {getNodeQuietReason(inspectedNode)}
              </p>

              {inspectedEdgeNote && (
                <p className="mt-1 text-[11px] text-[#9B968D] truncate">
                  脉络关联：{inspectedEdgeNote}
                </p>
              )}
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11.5px] text-[#8C877E] bg-[#FAF9F6]/90 px-3.5 py-2 rounded-md border border-[#ECE8E0]">
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-3 h-2.5 rounded-[2px] bg-[#F3EFE6] border-[1.5px] border-[#1B1A18]" />
                <span>当前锚点</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-3 h-2.5 rounded-[2px] bg-[#FFFDF9] border border-[#8C877E]" />
                <span>历史锚点</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-3 h-2.5 rounded-[2px] bg-[#FAF9F6] border border-dashed border-[#B8B2A7]" />
                <span>推荐候选</span>
              </span>
              <span className="text-[#D4CFC6]" aria-hidden="true">
                ·
              </span>
              <span className="text-[#9B968D]">
                拖拽画布平移，Ctrl/⌘ + 滚轮缩放，悬停节点可精读、换锚或双向生长
              </span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
