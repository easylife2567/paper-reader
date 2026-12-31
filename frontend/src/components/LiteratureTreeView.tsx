import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";

import { getTopicTree, translateTopicTreeTitles } from "../lib/api";
import {
  formatAuthors,
  formatBilingualText,
  formatEdgeRelationBilingual,
  formatReadingStatusBilingual,
  formatTierReasonBilingual,
  formatTreeNodeRoleBilingual,
  formatYearVenue,
  isReadStatus,
  isSecondaryTier,
  TREE_DIRECTION_BILINGUAL,
  TREE_ENDPOINT_BILINGUAL,
  type BilingualLabel,
} from "../lib/format";
import type {
  Paper,
  TopicTree,
  TopicTreeEdge,
  TopicTreeNode,
  TreeNodeRole,
} from "../types/api";
import { FavoriteButton } from "./FavoriteButton";

const ANCHOR_W = 268;
const ANCHOR_H = 114;
const CANDIDATE_W = 256;
const CANDIDATE_H = 104;
const QUESTION_W = 248;
const QUESTION_H = 98;

const COL_STRIDE = 424;
const GAP_Y = 28;
const CANVAS_PAD_X = 280;
const CANVAS_PAD_Y = 220;

const MIN_SCALE = 0.35;
const MAX_SCALE = 1.75;
const DRAG_THRESHOLD_PX = 5;

const UPSTREAM_COLOR = "#8C5A3C";
const DOWNSTREAM_COLOR = "#3C5E73";
const SPINE_COLOR = "#746D63";
const DEFAULT_EDGE_COLOR = "#A49D92";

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
  centerY: number;
  minY: number;
  maxY: number;
  nodeCount: number;
}

export interface WorldBounds {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
}

export interface ViewportSize {
  width: number;
  height: number;
}

/**
 * Pure clamping function that keeps the visible literature tree within comfortable
 * viewport margins so users can never pan or scroll the canvas into empty void.
 */
export function clampViewportOffset(
  offset: { x: number; y: number },
  scale: number,
  bounds: WorldBounds,
  viewportSize: ViewportSize,
): { x: number; y: number } {
  const vw = viewportSize.width;
  const vh = viewportSize.height;
  if (vw <= 0 || vh <= 0 || scale <= 0) {
    return { x: Math.round(offset.x), y: Math.round(offset.y) };
  }

  const contentW = Math.max(0, bounds.maxX - bounds.minX) * scale;
  const contentH = Math.max(0, bounds.maxY - bounds.minY) * scale;

  // Comfortable safe margin so edge cards can always be comfortably centered/inspected,
  // while guaranteeing meaningful tree content remains visible inside the viewport.
  const padX = Math.min(180, Math.max(36, Math.round(vw * 0.16)));
  const padTop = Math.min(110, Math.max(28, Math.round(vh * 0.12)));
  const padBottom = Math.min(190, Math.max(48, Math.round(vh * 0.22)));

  let minOffsetX: number;
  let maxOffsetX: number;
  if (contentW + padX * 2 >= vw) {
    minOffsetX = vw - padX - bounds.maxX * scale;
    maxOffsetX = padX - bounds.minX * scale;
  } else {
    minOffsetX = padX - bounds.minX * scale;
    maxOffsetX = vw - padX - bounds.maxX * scale;
  }

  let minOffsetY: number;
  let maxOffsetY: number;
  if (contentH + padTop + padBottom >= vh) {
    minOffsetY = vh - padBottom - bounds.maxY * scale;
    maxOffsetY = padTop - bounds.minY * scale;
  } else {
    minOffsetY = padTop - bounds.minY * scale;
    maxOffsetY = vh - padBottom - bounds.maxY * scale;
  }

  const loX = Math.min(minOffsetX, maxOffsetX);
  const hiX = Math.max(minOffsetX, maxOffsetX);
  const loY = Math.min(minOffsetY, maxOffsetY);
  const hiY = Math.max(minOffsetY, maxOffsetY);

  const clampedX = Math.min(Math.max(offset.x, loX), hiX);
  const clampedY = Math.min(Math.max(offset.y, loY), hiY);
  return {
    x: Math.round(clampedX),
    y: Math.round(clampedY),
  };
}

interface PositionedEdge {
  key: string;
  /** Earlier / prerequisite / origin node (arrow tail) */
  fromId: string;
  /** Later / citing / derived node (arrow head) */
  toId: string;
  relationType: string;
  relationBilingual: BilingualLabel;
  reason: string | null;
  pathD: string;
  labelX: number;
  labelY: number;
  dashed: boolean;
  isMainSpine: boolean;
  isQuestion: boolean;
  isSecondary: boolean;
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
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, Number(val.toFixed(3))));
}

function resolveFavorite(
  paper: Paper,
  overrides: Record<string, { is_favorite: boolean; favorited_at: string | null }>,
): boolean {
  const ov = overrides[paper.id];
  return ov ? ov.is_favorite : Boolean(paper.is_favorite);
}

function needsZhTitleTranslation(title?: string | null): boolean {
  const cleaned = (title ?? "").trim();
  if (!cleaned) return false;
  const enWords = cleaned.match(/[A-Za-z]{2,}/g)?.length ?? 0;
  if (enWords === 0) return false;
  const zhChars = cleaned.match(/[\u4e00-\u9fff]/g)?.length ?? 0;
  if (zhChars >= 4 && zhChars >= enWords * 2) return false;
  return true;
}

function resolveNodeTitleZh(
  node: TopicTreeNode,
  overrides: Record<string, string>,
): string | null {
  const candidate = (
    overrides[node.paper_id] ??
    node.title_zh ??
    node.paper.title_zh ??
    ""
  ).trim();
  if (!candidate) return null;
  if (candidate.toLowerCase() === node.paper.title.trim().toLowerCase()) {
    return null;
  }
  return candidate;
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

function getEdgeRelationPriority(relationType: string): number {
  switch (relationType) {
    case "survey":
      return 5;
    case "question_branch":
      return 4;
    case "backward_prereq":
    case "forward_advance":
      return 3;
    case "co_citation":
      return 2;
    default:
      return 1;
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

/**
 * Resolve backend edge (source=explorer, target=discovered) into canonical
 * chronological evolution flow (fromId=earlier/prerequisite -> toId=later/citing).
 */
function resolveChronologicalFlow(
  sourceId: string,
  targetId: string,
  relationType: string,
  nodeMap: Map<string, TopicTreeNode>,
): { fromId: string; toId: string } {
  if (
    relationType === "backward_prereq" ||
    relationType === "backward" ||
    relationType === "survey" ||
    relationType === "co_citation"
  ) {
    // Explorer (source) cites/builds on prerequisite (target) => target -> source
    return { fromId: targetId, toId: sourceId };
  }
  if (relationType === "forward_advance" || relationType === "forward") {
    // Follow-up (target) cites/improves on explorer (source) => source -> target
    return { fromId: sourceId, toId: targetId };
  }
  if (relationType === "question_branch") {
    const sy = nodeMap.get(sourceId)?.paper.year ?? null;
    const ty = nodeMap.get(targetId)?.paper.year ?? null;
    if (sy !== null && ty !== null && ty < sy) {
      return { fromId: targetId, toId: sourceId };
    }
    return { fromId: sourceId, toId: targetId };
  }
  const sy = nodeMap.get(sourceId)?.paper.year ?? null;
  const ty = nodeMap.get(targetId)?.paper.year ?? null;
  if (sy !== null && ty !== null && ty < sy) {
    return { fromId: targetId, toId: sourceId };
  }
  return { fromId: sourceId, toId: targetId };
}

function cubicMidpoint(
  x1: number,
  y1: number,
  c1x: number,
  c1y: number,
  c2x: number,
  c2y: number,
  x2: number,
  y2: number,
): { x: number; y: number } {
  return {
    x: 0.125 * x1 + 0.375 * c1x + 0.375 * c2x + 0.125 * x2,
    y: 0.125 * y1 + 0.375 * c1y + 0.375 * c2y + 0.125 * y2,
  };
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

  const [primaryOnly, setPrimaryOnly] = useState(false);
  const [collapseUnreadBranches, setCollapseUnreadBranches] = useState(false);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [titleZhOverrides, setTitleZhOverrides] = useState<Record<string, string>>({});
  const titleZhOverridesRef = useRef(titleZhOverrides);
  titleZhOverridesRef.current = titleZhOverrides;
  const requestedTitleKeysRef = useRef<Set<string>>(new Set());
  const inFlightTitleKeysRef = useRef<Set<string>>(new Set());

  // Hidden nodes recovery popover
  const [hiddenDrawerOpen, setHiddenDrawerOpen] = useState(false);
  const [hiddenNodes, setHiddenNodes] = useState<TopicTreeNode[]>([]);
  const [hiddenLoading, setHiddenLoading] = useState(false);
  const [restoringPaperId, setRestoringPaperId] = useState<string | null>(null);

  // Pan & zoom state (with refs for smooth native non-passive wheel & anchor compensation)
  const [scale, setScale] = useState(0.9);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const [smoothTransition, setSmoothTransition] = useState(false);

  const scaleRef = useRef(scale);
  const offsetRef = useRef(offset);
  scaleRef.current = scale;
  offsetRef.current = offset;

  const smoothTimerRef = useRef<number | null>(null);
  const triggerSmoothViewport = useCallback(() => {
    if (smoothTimerRef.current !== null) {
      window.clearTimeout(smoothTimerRef.current);
    }
    setSmoothTransition(true);
    smoothTimerRef.current = window.setTimeout(() => {
      setSmoothTransition(false);
      smoothTimerRef.current = null;
    }, 260);
  }, []);

  useEffect(() => {
    return () => {
      if (smoothTimerRef.current !== null) {
        window.clearTimeout(smoothTimerRef.current);
      }
    };
  }, []);

  const dragOriginRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    originX: number;
    originY: number;
    hasDragged: boolean;
    captured: boolean;
  } | null>(null);
  const suppressClickRef = useRef(false);

  const topicId = tree?.topic.id ?? null;
  const activeTopicIdRef = useRef<string | null>(topicId);
  activeTopicIdRef.current = topicId;
  const currentAnchorId = tree?.current_anchor_id ?? null;
  const highlightedSet = useMemo(
    () => new Set(highlightedPaperIds),
    [highlightedPaperIds],
  );

  // Reset per-topic UI state
  useEffect(() => {
    setHiddenDrawerOpen(false);
    setHiddenNodes([]);
    setHoveredId(null);
    setSelectedId(null);
    setTitleZhOverrides({});
  }, [topicId]);

  // Silently batch-translate missing English paper titles in the background without moving viewport
  useEffect(() => {
    if (!tree || !topicId) return;
    const currentOverrides = titleZhOverridesRef.current;
    const pendingIds: string[] = [];
    for (const node of tree.nodes) {
      if (node.status !== "active") continue;
      const existingZh = resolveNodeTitleZh(node, currentOverrides);
      if (existingZh) continue;
      if (!needsZhTitleTranslation(node.paper.title)) continue;
      const key = `${topicId}:${node.paper_id}`;
      if (
        requestedTitleKeysRef.current.has(key) ||
        inFlightTitleKeysRef.current.has(key)
      ) {
        continue;
      }
      pendingIds.push(node.paper_id);
    }

    if (pendingIds.length === 0) return;

    const batchKeys = pendingIds.map((pid) => `${topicId}:${pid}`);
    for (const key of batchKeys) {
      inFlightTitleKeysRef.current.add(key);
    }

    const requestTopicId = topicId;
    void translateTopicTreeTitles(requestTopicId, pendingIds)
      .then((res) => {
        for (const key of batchKeys) {
          inFlightTitleKeysRef.current.delete(key);
          requestedTitleKeysRef.current.add(key);
        }
        if (activeTopicIdRef.current !== requestTopicId) return;
        const incoming = res.translations ?? {};
        if (Object.keys(incoming).length > 0) {
          setTitleZhOverrides((prev) => ({ ...prev, ...incoming }));
        }
      })
      .catch(() => {
        for (const key of batchKeys) {
          inFlightTitleKeysRef.current.delete(key);
          requestedTitleKeysRef.current.add(key);
        }
      });
  }, [tree, topicId]);

  useEffect(() => {
    if (!tree || tree.hidden_count === 0) {
      setHiddenDrawerOpen(false);
      setHiddenNodes([]);
    }
  }, [tree]);

  // Press Escape to unlock selected node and close hidden drawer
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const activeEl = document.activeElement as HTMLElement | null;
      if (
        activeEl &&
        (activeEl.tagName === "INPUT" ||
          activeEl.tagName === "TEXTAREA" ||
          activeEl.isContentEditable)
      ) {
        return;
      }
      setSelectedId(null);
      setHiddenDrawerOpen(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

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

  // Compute visible nodes (with optional primary-only focus and collapse of unread peripheral branches)
  const { visibleNodes, collapsedCount, hiddenSecondaryCount } = useMemo(() => {
    if (!tree) {
      return {
        visibleNodes: [] as TopicTreeNode[],
        collapsedCount: 0,
        hiddenSecondaryCount: 0,
      };
    }
    const activeNodes = tree.nodes.filter((n) => n.status === "active");

    let filteredNodes = activeNodes;
    let secondaryHidden = 0;
    if (primaryOnly) {
      filteredNodes = activeNodes.filter((n) => {
        if (!isSecondaryTier(n.recommendation_tier)) return true;
        if (n.node_role === "current_anchor" || n.node_role === "history_anchor") {
          return true;
        }
        if (n.paper_id === activePaperId) return true;
        if (
          n.reading_status === "mastered" ||
          n.reading_status === "skimmed" ||
          n.reading_status === "reading"
        ) {
          return true;
        }
        secondaryHidden += 1;
        return false;
      });
    }

    if (!collapseUnreadBranches) {
      return {
        visibleNodes: filteredNodes,
        collapsedCount: 0,
        hiddenSecondaryCount: secondaryHidden,
      };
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
      for (const node of filteredNodes) {
        if (node.discovered_from_paper_id === currentAnchorId) {
          directAnchorNeighborIds.add(node.paper_id);
        }
      }
    }

    const kept = filteredNodes.filter((n) => {
      if (n.node_role === "current_anchor" || n.node_role === "history_anchor") {
        return true;
      }
      if (n.paper_id === activePaperId) return true;
      if (n.paper_id === selectedId) return true;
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
      collapsedCount: Math.max(0, filteredNodes.length - kept.length),
      hiddenSecondaryCount: secondaryHidden,
    };
  }, [
    tree,
    primaryOnly,
    collapseUnreadBranches,
    currentAnchorId,
    activePaperId,
    selectedId,
    highlightedSet,
  ]);

  // Clear locked selection if the selected secondary node was just filtered out
  useEffect(() => {
    if (!selectedId) return;
    if (!visibleNodes.some((n) => n.paper_id === selectedId)) {
      setSelectedId(null);
    }
  }, [selectedId, visibleNodes]);

  // Year-column layered DAG layout with directed chronological flow & corridor routing
  const layout = useMemo(() => {
    if (!tree || visibleNodes.length === 0) return null;

    const visibleIdSet = new Set(visibleNodes.map((n) => n.paper_id));
    const nodeMap = new Map(visibleNodes.map((n) => [n.paper_id, n]));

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

    const centerBiasSort = (list: TopicTreeNode[]): TopicTreeNode[] => {
      const sorted = [...list].sort((a, b) => {
        const pa = getRolePriority(a.node_role);
        const pb = getRolePriority(b.node_role);
        if (pa !== pb) return pa - pb;
        return a.paper.title.localeCompare(b.paper.title);
      });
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

    // 2. Barycenter sweeping (2 passes) to reduce edge crossings
    const yOrderMap = new Map<string, number>();
    const assignColumnY = (colIdx: number, preferNeighborCenter: boolean) => {
      const list = columns[colIdx];
      if (list.length === 0) return;

      const dims = list.map((n) => getNodeDimensions(n.node_role));
      const totalH =
        dims.reduce((acc, d) => acc + d.h, 0) +
        GAP_Y * Math.max(0, list.length - 1);

      let centerShift = 0;
      if (preferNeighborCenter) {
        const neighborYs: number[] = [];
        for (const n of list) {
          const nbs = neighborsMap.get(n.paper_id);
          if (!nbs) continue;
          for (const nbId of nbs) {
            const nbCol = colOfPaper.get(nbId);
            if (
              nbCol !== undefined &&
              Math.abs(nbCol - colIdx) === 1 &&
              yOrderMap.has(nbId)
            ) {
              neighborYs.push(yOrderMap.get(nbId)!);
            }
          }
        }
        if (neighborYs.length > 0) {
          const avg =
            neighborYs.reduce((sum, v) => sum + v, 0) / neighborYs.length;
          centerShift = Math.max(-160, Math.min(160, avg * 0.5));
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

    for (let i = 0; i < columns.length; i++) {
      assignColumnY(i, false);
    }

    const reorderColumnByBarycenter = (
      colIdx: number,
      refSide: "left" | "right" | "both",
    ) => {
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

    // 3. Final coordinates in raw space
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

    const positionedNodes: PositionedNode[] = rawNodes.map((rn) => ({
      ...rn,
      x: rn.x + shiftX,
      y: rn.y + shiftY,
      cx: rn.cx + shiftX,
      cy: rn.cy + shiftY,
    }));

    const posById = new Map(positionedNodes.map((pn) => [pn.node.paper_id, pn]));
    const nodesByCol: PositionedNode[][] = columnDefs.map(() => []);
    for (const pn of positionedNodes) {
      nodesByCol[pn.colIdx].push(pn);
    }

    const yearColumns: YearColumnMeta[] = columnDefs.map((def, idx) => {
      const list = nodesByCol[idx];
      let cMinY = Infinity;
      let cMaxY = -Infinity;
      for (const pn of list) {
        cMinY = Math.min(cMinY, pn.y);
        cMaxY = Math.max(cMaxY, pn.y + pn.h);
      }
      if (!Number.isFinite(cMinY)) {
        cMinY = CANVAS_PAD_Y;
        cMaxY = CANVAS_PAD_Y + ANCHOR_H;
      }
      return {
        colIdx: idx,
        key: def.key,
        label: def.label,
        year: def.year,
        centerX: idx * COL_STRIDE + shiftX,
        centerY: (cMinY + cMaxY) / 2,
        minY: cMinY,
        maxY: cMaxY,
        nodeCount: list.length,
      };
    });

    // 4. Directed deduplication preserving canonical chronological flow (fromId -> toId)
    const directedEdgesMap = new Map<
      string,
      { fromId: string; toId: string; relationType: string; reason: string | null }
    >();

    const registerDirectedEdge = (
      sourceId: string,
      targetId: string,
      relationType: string,
      reason: string | null,
    ) => {
      if (sourceId === targetId) return;
      if (!posById.has(sourceId) || !posById.has(targetId)) return;

      const { fromId, toId } = resolveChronologicalFlow(
        sourceId,
        targetId,
        relationType,
        nodeMap,
      );
      const dirKey = `${fromId}->${toId}`;
      const existing = directedEdgesMap.get(dirKey);
      if (!existing) {
        directedEdgesMap.set(dirKey, { fromId, toId, relationType, reason });
        return;
      }
      if (
        getEdgeRelationPriority(relationType) >
        getEdgeRelationPriority(existing.relationType)
      ) {
        directedEdgesMap.set(dirKey, {
          fromId,
          toId,
          relationType,
          reason: reason || existing.reason,
        });
      } else if (!existing.reason && reason) {
        directedEdgesMap.set(dirKey, { ...existing, reason });
      }
    };

    for (const e of activeEdges) {
      registerDirectedEdge(
        e.source_paper_id,
        e.target_paper_id,
        e.relation_type,
        e.reason,
      );
    }
    for (const n of visibleNodes) {
      if (
        n.discovered_from_paper_id &&
        visibleIdSet.has(n.discovered_from_paper_id)
      ) {
        registerDirectedEdge(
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

    // 5. Route edges with smart collision-avoiding corridors & staggered same-column arcs
    const sameColLaneCounters = new Map<string, number>();
    let topCorridorLane = 0;
    let bottomCorridorLane = 0;
    let extraMinY = minY + shiftY;
    let extraMaxY = maxY + shiftY;

    type EdgeGeometry =
      | {
          kind: "cubic";
          x1: number;
          y1: number;
          c1x: number;
          c1y: number;
          c2x: number;
          c2y: number;
          x2: number;
          y2: number;
          labelX: number;
          labelY: number;
        }
      | {
          kind: "corridor";
          x1: number;
          y1: number;
          shoulder: number;
          p1x: number;
          p2x: number;
          corridorY: number;
          x2: number;
          y2: number;
          labelX: number;
          labelY: number;
        };

    interface DraftEdge {
      key: string;
      fromId: string;
      toId: string;
      relationType: string;
      relationBilingual: BilingualLabel;
      reason: string | null;
      geom: EdgeGeometry;
      dashed: boolean;
      isMainSpine: boolean;
      isQuestion: boolean;
      isSecondary: boolean;
    }

    const draftEdges: DraftEdge[] = [];

    const segmentHitsMiddleCards = (
      startCol: number,
      endCol: number,
      x1: number,
      y1: number,
      x2: number,
      y2: number,
    ): boolean => {
      const lo = Math.min(startCol, endCol);
      const hi = Math.max(startCol, endCol);
      const pad = 16;
      for (let c = lo + 1; c < hi; c++) {
        for (const pn of nodesByCol[c]) {
          const t = (pn.cx - x1) / (x2 - x1 || 1);
          const yAtCol = y1 + (y2 - y1) * t;
          if (yAtCol >= pn.y - pad && yAtCol <= pn.y + pn.h + pad) {
            return true;
          }
        }
      }
      return false;
    };

    // Sort edges deterministically so corridor lane assignment is stable
    const sortedDirectedEdges = Array.from(directedEdgesMap.values()).sort(
      (a, b) => {
        const pa = posById.get(a.fromId)!;
        const pb = posById.get(b.fromId)!;
        if (pa.colIdx !== pb.colIdx) return pa.colIdx - pb.colIdx;
        if (pa.cy !== pb.cy) return pa.cy - pb.cy;
        return a.toId.localeCompare(b.toId);
      },
    );

    for (const edge of sortedDirectedEdges) {
      const fromPos = posById.get(edge.fromId)!;
      const toPos = posById.get(edge.toId)!;
      const hasReverseEdge = directedEdgesMap.has(`${edge.toId}->${edge.fromId}`);
      const mutualOffsetY = hasReverseEdge
        ? edge.fromId < edge.toId
          ? -11
          : 11
        : 0;

      const isQuestion =
        edge.relationType === "question_branch" ||
        fromPos.node.node_role === "question_leaf" ||
        toPos.node.node_role === "question_leaf";
      const bothAnchors =
        (fromPos.node.node_role === "current_anchor" ||
          fromPos.node.node_role === "history_anchor") &&
        (toPos.node.node_role === "current_anchor" ||
          toPos.node.node_role === "history_anchor");
      const fromIsSecondaryCandidate =
        (fromPos.node.node_role === "candidate" ||
          fromPos.node.node_role === "question_leaf") &&
        isSecondaryTier(fromPos.node.recommendation_tier);
      const toIsSecondaryCandidate =
        (toPos.node.node_role === "candidate" ||
          toPos.node.node_role === "question_leaf") &&
        isSecondaryTier(toPos.node.recommendation_tier);
      const isSecondary =
        !bothAnchors && (fromIsSecondaryCandidate || toIsSecondaryCandidate);
      const dashed =
        isQuestion ||
        edge.relationType === "co_citation" ||
        (!bothAnchors &&
          (fromPos.node.node_role === "candidate" ||
            toPos.node.node_role === "candidate"));

      let geom: EdgeGeometry;

      if (fromPos.colIdx === toPos.colIdx) {
        // Same-column edge: stagger outer arcs by lane so multiple edges never overlap
        const useRight = fromPos.colIdx >= anchorColIdx;
        const laneKey = `${fromPos.colIdx}:${useRight ? "R" : "L"}`;
        const laneIdx = sameColLaneCounters.get(laneKey) ?? 0;
        sameColLaneCounters.set(laneKey, laneIdx + 1);

        const baseX1 = useRight ? fromPos.x + fromPos.w : fromPos.x;
        const baseX2 = useRight ? toPos.x + toPos.w : toPos.x;
        const x1 = baseX1;
        const y1 = fromPos.cy + mutualOffsetY;
        const x2 = useRight ? baseX2 + 5 : baseX2 - 5;
        const y2 = toPos.cy + mutualOffsetY;
        const arcOut = (useRight ? 1 : -1) * (34 + laneIdx * 22);
        const cx = (useRight ? Math.max(x1, x2) : Math.min(x1, x2)) + arcOut;

        const mid = cubicMidpoint(x1, y1, cx, y1, cx, y2, x2, y2);
        geom = {
          kind: "cubic",
          x1,
          y1,
          c1x: cx,
          c1y: y1,
          c2x: cx,
          c2y: y2,
          x2,
          y2,
          labelX: mid.x,
          labelY: mid.y,
        };
      } else {
        const goesRight = fromPos.colIdx < toPos.colIdx;
        const x1 = goesRight ? fromPos.x + fromPos.w : fromPos.x;
        const y1 = fromPos.cy + mutualOffsetY;
        const x2 = goesRight ? toPos.x - 5 : toPos.x + toPos.w + 5;
        const y2 = toPos.cy + mutualOffsetY;
        const colSpan = Math.abs(toPos.colIdx - fromPos.colIdx);

        if (
          colSpan === 1 ||
          !segmentHitsMiddleCards(fromPos.colIdx, toPos.colIdx, x1, y1, x2, y2)
        ) {
          const mx = (x1 + x2) / 2;
          const mid = cubicMidpoint(x1, y1, mx, y1, mx, y2, x2, y2);
          geom = {
            kind: "cubic",
            x1,
            y1,
            c1x: mx,
            c1y: y1,
            c2x: mx,
            c2y: y2,
            x2,
            y2,
            labelX: mid.x,
            labelY: mid.y,
          };
        } else {
          // Multi-column collision avoidance: route cleanly through top or bottom corridor
          const lo = Math.min(fromPos.colIdx, toPos.colIdx);
          const hi = Math.max(fromPos.colIdx, toPos.colIdx);
          let spanMinY = Math.min(fromPos.y, toPos.y);
          let spanMaxY = Math.max(fromPos.y + fromPos.h, toPos.y + toPos.h);
          for (let c = lo + 1; c < hi; c++) {
            spanMinY = Math.min(spanMinY, yearColumns[c].minY);
            spanMaxY = Math.max(spanMaxY, yearColumns[c].maxY);
          }

          const avgY = (y1 + y2) / 2;
          const distTop = Math.abs(avgY - spanMinY);
          const distBottom = Math.abs(spanMaxY - avgY);
          const useTop = distTop <= distBottom;

          let corridorY: number;
          if (useTop) {
            corridorY = spanMinY - 42 - topCorridorLane * 24;
            topCorridorLane += 1;
            extraMinY = Math.min(extraMinY, corridorY - 28);
          } else {
            corridorY = spanMaxY + 42 + bottomCorridorLane * 24;
            bottomCorridorLane += 1;
            extraMaxY = Math.max(extraMaxY, corridorY + 28);
          }

          const dirSign = goesRight ? 1 : -1;
          const shoulder = 54 * dirSign;
          const p1x = x1 + shoulder;
          const p2x = x2 - shoulder;

          geom = {
            kind: "corridor",
            x1,
            y1,
            shoulder,
            p1x,
            p2x,
            corridorY,
            x2,
            y2,
            labelX: (p1x + p2x) / 2,
            labelY: corridorY,
          };
        }
      }

      draftEdges.push({
        key: `edge:${edge.fromId}->${edge.toId}`,
        fromId: edge.fromId,
        toId: edge.toId,
        relationType: edge.relationType,
        relationBilingual: formatEdgeRelationBilingual(edge.relationType),
        reason: edge.reason,
        geom,
        dashed,
        isMainSpine: bothAnchors,
        isQuestion,
        isSecondary,
      });
    }

    // Expand canvas vertically if corridors extended beyond initial padding, then build exact SVG paths
    const topOverflow = Math.max(0, 64 - extraMinY);
    const canvasWidth = maxX - minX + CANVAS_PAD_X * 2;
    const canvasHeight =
      Math.max(maxY - minY + CANVAS_PAD_Y * 2, extraMaxY + 80) + topOverflow;

    const finalNodes =
      topOverflow > 0
        ? positionedNodes.map((pn) => ({
            ...pn,
            y: pn.y + topOverflow,
            cy: pn.cy + topOverflow,
          }))
        : positionedNodes;
    const finalColumns =
      topOverflow > 0
        ? yearColumns.map((col) => ({
            ...col,
            centerY: col.centerY + topOverflow,
            minY: col.minY + topOverflow,
            maxY: col.maxY + topOverflow,
          }))
        : yearColumns;
    const finalEdges: PositionedEdge[] = draftEdges.map((de) => {
      const dy = topOverflow;
      const g = de.geom;
      const pathD =
        g.kind === "cubic"
          ? `M ${g.x1} ${g.y1 + dy} C ${g.c1x} ${g.c1y + dy}, ${g.c2x} ${g.c2y + dy}, ${g.x2} ${g.y2 + dy}`
          : [
              `M ${g.x1} ${g.y1 + dy}`,
              `C ${g.x1 + g.shoulder * 0.72} ${g.y1 + dy}, ${g.p1x - g.shoulder * 0.25} ${g.corridorY + dy}, ${g.p1x} ${g.corridorY + dy}`,
              `L ${g.p2x} ${g.corridorY + dy}`,
              `C ${g.p2x + g.shoulder * 0.25} ${g.corridorY + dy}, ${g.x2 - g.shoulder * 0.72} ${g.y2 + dy}, ${g.x2} ${g.y2 + dy}`,
            ].join(" ");
      return {
        key: de.key,
        fromId: de.fromId,
        toId: de.toId,
        relationType: de.relationType,
        relationBilingual: de.relationBilingual,
        reason: de.reason,
        pathD,
        labelX: g.labelX,
        labelY: g.labelY + dy,
        dashed: de.dashed,
        isMainSpine: de.isMainSpine,
        isQuestion: de.isQuestion,
        isSecondary: de.isSecondary,
      };
    });

    const finalPosById = new Map(finalNodes.map((pn) => [pn.node.paper_id, pn]));
    const currentAnchorPos = currentAnchorId
      ? finalPosById.get(currentAnchorId) ?? null
      : null;

    let contentMinX = Infinity;
    let contentMaxX = -Infinity;
    let contentMinY = Infinity;
    let contentMaxY = -Infinity;
    for (const pn of finalNodes) {
      contentMinX = Math.min(contentMinX, pn.x);
      contentMaxX = Math.max(contentMaxX, pn.x + pn.w);
      contentMinY = Math.min(contentMinY, pn.y);
      contentMaxY = Math.max(contentMaxY, pn.y + pn.h);
    }

    return {
      nodes: finalNodes,
      edges: finalEdges,
      yearColumns: finalColumns,
      posById: finalPosById,
      canvasWidth,
      canvasHeight,
      contentBounds: {
        minX: Number.isFinite(contentMinX) ? contentMinX : CANVAS_PAD_X,
        maxX: Number.isFinite(contentMaxX) ? contentMaxX : canvasWidth - CANVAS_PAD_X,
        minY: Math.min(contentMinY, extraMinY + topOverflow),
        maxY: Math.max(contentMaxY, extraMaxY + topOverflow),
      },
      anchorCenterX: currentAnchorPos?.cx ?? canvasWidth / 2,
      anchorCenterY: currentAnchorPos?.cy ?? canvasHeight / 2,
    };
  }, [tree, visibleNodes, currentAnchorId]);

  const contentBoundsRef = useRef<WorldBounds | null>(null);
  contentBoundsRef.current = layout?.contentBounds ?? null;

  const clampOffsetForViewport = useCallback(
    (
      rawOffset: { x: number; y: number },
      targetScale: number,
      explicitBounds?: WorldBounds | null,
    ): { x: number; y: number } => {
      const bounds = explicitBounds ?? contentBoundsRef.current;
      const viewport = viewportRef.current;
      if (!bounds || !viewport) {
        return { x: Math.round(rawOffset.x), y: Math.round(rawOffset.y) };
      }
      const rect = viewport.getBoundingClientRect();
      return clampViewportOffset(rawOffset, targetScale, bounds, {
        width: rect.width,
        height: rect.height,
      });
    },
    [],
  );

  const commitViewport = useCallback(
    (
      rawOffset: { x: number; y: number },
      targetScale?: number,
      explicitBounds?: WorldBounds | null,
    ) => {
      const nextScale =
        targetScale !== undefined ? clampScale(targetScale) : scaleRef.current;
      const clamped = clampOffsetForViewport(rawOffset, nextScale, explicitBounds);
      scaleRef.current = nextScale;
      offsetRef.current = clamped;
      setScale(nextScale);
      setOffset(clamped);
    },
    [clampOffsetForViewport],
  );

  // Re-clamp viewport whenever the container resizes
  useEffect(() => {
    const el = viewportRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      const bounds = contentBoundsRef.current;
      if (!bounds) return;
      const clamped = clampOffsetForViewport(
        offsetRef.current,
        scaleRef.current,
        bounds,
      );
      if (clamped.x !== offsetRef.current.x || clamped.y !== offsetRef.current.y) {
        offsetRef.current = clamped;
        setOffset(clamped);
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [clampOffsetForViewport, layout !== null]);

  const focusNodeById = useCallback(
    (paperId: string, opts?: { targetScale?: number; select?: boolean }) => {
      if (!layout || !viewportRef.current) return;
      const targetPos = layout.posById.get(paperId);
      if (!targetPos) return;
      const rect = viewportRef.current.getBoundingClientRect();
      const nextScale = clampScale(
        opts?.targetScale ?? Math.max(scaleRef.current, 0.85),
      );
      triggerSmoothViewport();
      commitViewport(
        {
          x: Math.round(rect.width / 2 - targetPos.cx * nextScale),
          y: Math.round(rect.height * 0.44 - targetPos.cy * nextScale),
        },
        nextScale,
        layout.contentBounds,
      );
      if (opts?.select) {
        setSelectedId(paperId);
      }
    },
    [layout, triggerSmoothViewport, commitViewport],
  );

  const focusAnchor = useCallback(
    (targetScale?: number) => {
      if (!layout || !viewportRef.current) return;
      const rect = viewportRef.current.getBoundingClientRect();
      const nextScale = clampScale(targetScale ?? 0.9);
      triggerSmoothViewport();
      commitViewport(
        {
          x: Math.round(rect.width / 2 - layout.anchorCenterX * nextScale),
          y: Math.round(rect.height * 0.45 - layout.anchorCenterY * nextScale),
        },
        nextScale,
        layout.contentBounds,
      );
    },
    [layout, triggerSmoothViewport, commitViewport],
  );

  const fitEntireTree = useCallback(() => {
    if (!layout || !viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    const contentW = Math.max(
      360,
      layout.contentBounds.maxX - layout.contentBounds.minX + 120,
    );
    const contentH = Math.max(
      260,
      layout.contentBounds.maxY - layout.contentBounds.minY + 120,
    );
    const availW = Math.max(320, rect.width - 72);
    const availH = Math.max(240, rect.height - 110);
    const fitScale = clampScale(
      Math.min(0.95, availW / contentW, availH / contentH),
    );
    const centerX = (layout.contentBounds.minX + layout.contentBounds.maxX) / 2;
    const centerY = (layout.contentBounds.minY + layout.contentBounds.maxY) / 2;
    triggerSmoothViewport();
    commitViewport(
      {
        x: Math.round(rect.width / 2 - centerX * fitScale),
        y: Math.round(rect.height * 0.47 - centerY * fitScale),
      },
      fitScale,
      layout.contentBounds,
    );
  }, [layout, triggerSmoothViewport, commitViewport]);

  const focusColumn = useCallback(
    (col: YearColumnMeta) => {
      if (!viewportRef.current || !layout) return;
      const rect = viewportRef.current.getBoundingClientRect();
      const curScale = scaleRef.current;
      triggerSmoothViewport();
      commitViewport(
        {
          x: Math.round(rect.width / 2 - col.centerX * curScale),
          y: Math.round(rect.height * 0.45 - col.centerY * curScale),
        },
        curScale,
        layout.contentBounds,
      );
    },
    [layout, triggerSmoothViewport, commitViewport],
  );

  // Auto-fit once per topic load + compensate viewport offset when tree reflows (e.g. new earlier column added)
  const initializedTopicRef = useRef<string | null>(null);
  const prevRefAnchorRef = useRef<{
    topicId: string;
    paperId: string;
    cx: number;
    cy: number;
  } | null>(null);

  useLayoutEffect(() => {
    if (!layout || !topicId) return;

    const refPaperId =
      (selectedId && layout.posById.has(selectedId) ? selectedId : null) ??
      (currentAnchorId && layout.posById.has(currentAnchorId)
        ? currentAnchorId
        : null) ??
      layout.nodes[0]?.node.paper_id ??
      null;
    const refPos = refPaperId ? layout.posById.get(refPaperId) ?? null : null;

    if (initializedTopicRef.current !== topicId) {
      initializedTopicRef.current = topicId;
      if (layout.nodes.length <= 10) {
        fitEntireTree();
      } else {
        focusAnchor(0.88);
      }
      if (refPaperId && refPos) {
        prevRefAnchorRef.current = {
          topicId,
          paperId: refPaperId,
          cx: refPos.cx,
          cy: refPos.cy,
        };
      }
      return;
    }

    const prev = prevRefAnchorRef.current;
    const curScale = scaleRef.current;
    let nextRaw = offsetRef.current;
    if (prev && prev.topicId === topicId) {
      const trackedPos = layout.posById.get(prev.paperId);
      if (trackedPos) {
        const dx = trackedPos.cx - prev.cx;
        const dy = trackedPos.cy - prev.cy;
        if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) {
          nextRaw = {
            x: Math.round(offsetRef.current.x - dx * curScale),
            y: Math.round(offsetRef.current.y - dy * curScale),
          };
        }
      }
    }

    const clamped = clampOffsetForViewport(nextRaw, curScale, layout.contentBounds);
    if (clamped.x !== offsetRef.current.x || clamped.y !== offsetRef.current.y) {
      offsetRef.current = clamped;
      setOffset(clamped);
    }

    if (refPaperId && refPos) {
      prevRefAnchorRef.current = {
        topicId,
        paperId: refPaperId,
        cx: refPos.cx,
        cy: refPos.cy,
      };
    }
  }, [
    layout,
    topicId,
    selectedId,
    currentAnchorId,
    fitEntireTree,
    focusAnchor,
    clampOffsetForViewport,
  ]);

  const zoomAtClientPoint = useCallback(
    (nextScaleRaw: number, focalClient?: { x: number; y: number }) => {
      const viewport = viewportRef.current;
      const prevScale = scaleRef.current;
      const nextScale = clampScale(nextScaleRaw);
      if (Math.abs(nextScale - prevScale) < 0.0005) return;

      if (!viewport) {
        scaleRef.current = nextScale;
        setScale(nextScale);
        return;
      }

      const rect = viewport.getBoundingClientRect();
      const cx = focalClient ? focalClient.x - rect.left : rect.width / 2;
      const cy = focalClient ? focalClient.y - rect.top : rect.height / 2;
      const ratio = nextScale / prevScale;
      const prevOffset = offsetRef.current;
      const rawNextOffset = {
        x: Math.round(cx - (cx - prevOffset.x) * ratio),
        y: Math.round(cy - (cy - prevOffset.y) * ratio),
      };

      commitViewport(rawNextOffset, nextScale);
    },
    [commitViewport],
  );

  const handleZoomStep = (delta: number) => {
    triggerSmoothViewport();
    zoomAtClientPoint(scaleRef.current + delta);
  };

  // Native non-passive wheel listener: cursor-centered zoom + clamped horizontal trackpad swipe
  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;

    const handleNativeWheel = (event: WheelEvent) => {
      const targetEl = event.target as HTMLElement | null;
      if (targetEl?.closest("[data-floating-panel='true']")) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();

      let deltaX = event.deltaX;
      let deltaY = event.deltaY;
      if (event.deltaMode === 1) {
        deltaX *= 28;
        deltaY *= 28;
      } else if (event.deltaMode === 2) {
        deltaX *= 320;
        deltaY *= 320;
      }

      // Dedicated horizontal two-finger swipe: clamped pan without triggering browser Back/Forward
      if (
        !event.ctrlKey &&
        !event.metaKey &&
        Math.abs(deltaX) > Math.abs(deltaY) &&
        Math.abs(deltaX) > 1
      ) {
        setSmoothTransition(false);
        const clamped = clampOffsetForViewport(
          {
            x: offsetRef.current.x - deltaX,
            y: offsetRef.current.y,
          },
          scaleRef.current,
        );
        if (
          clamped.x !== offsetRef.current.x ||
          clamped.y !== offsetRef.current.y
        ) {
          offsetRef.current = clamped;
          setOffset(clamped);
        }
        return;
      }

      if (Math.abs(deltaY) < 0.01) return;

      // Smooth exponential zoom around cursor; slightly sharper for pinch (ctrlKey)
      const clampedDelta = Math.max(-180, Math.min(180, deltaY));
      const sensitivity = event.ctrlKey || event.metaKey ? 0.0065 : 0.0018;
      const factor = Math.exp(-clampedDelta * sensitivity);

      setSmoothTransition(false);
      zoomAtClientPoint(scaleRef.current * factor, {
        x: event.clientX,
        y: event.clientY,
      });
    };

    el.addEventListener("wheel", handleNativeWheel, { passive: false });
    return () => {
      el.removeEventListener("wheel", handleNativeWheel);
    };
  }, [zoomAtClientPoint, clampOffsetForViewport, layout !== null]);

  // Pointer drag pan with movement threshold (>5px); never clears selection on drag release
  const handlePointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    const target = e.target as HTMLElement;
    if (target.closest("button") || target.closest("[data-floating-panel='true']")) {
      return;
    }
    setSmoothTransition(false);
    dragOriginRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      originX: offsetRef.current.x,
      originY: offsetRef.current.y,
      hasDragged: false,
      captured: false,
    };
  };

  const handlePointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragOriginRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;

    const dx = e.clientX - drag.startX;
    const dy = e.clientY - drag.startY;
    if (!drag.hasDragged) {
      if (Math.hypot(dx, dy) <= DRAG_THRESHOLD_PX) return;
      drag.hasDragged = true;
      setIsDragging(true);
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.captured = true;
      } catch {
        // ignore
      }
    }

    const nextOffset = clampOffsetForViewport(
      {
        x: drag.originX + dx,
        y: drag.originY + dy,
      },
      scaleRef.current,
    );
    offsetRef.current = nextOffset;
    setOffset(nextOffset);
  };

  const finishPointerDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragOriginRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    const didDrag = drag.hasDragged;
    const wasCaptured = drag.captured;
    dragOriginRef.current = null;
    if (didDrag) {
      setIsDragging(false);
      suppressClickRef.current = true;
      window.setTimeout(() => {
        suppressClickRef.current = false;
      }, 0);
    }
    if (wasCaptured) {
      try {
        e.currentTarget.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
  };

  // Focus priority: locked selectedId always takes precedence over hoveredId
  const activeFocusId = selectedId ?? hoveredId;

  const focusRelations = useMemo(() => {
    const upstreamEdges: PositionedEdge[] = [];
    const downstreamEdges: PositionedEdge[] = [];
    const upstreamNodeIds = new Set<string>();
    const downstreamNodeIds = new Set<string>();

    if (!activeFocusId || !layout) {
      return {
        upstreamEdges,
        downstreamEdges,
        upstreamNodeIds,
        downstreamNodeIds,
        connectedNodeIds: new Set<string>(),
      };
    }

    for (const edge of layout.edges) {
      if (edge.toId === activeFocusId) {
        upstreamEdges.push(edge);
        upstreamNodeIds.add(edge.fromId);
      }
      if (edge.fromId === activeFocusId) {
        downstreamEdges.push(edge);
        downstreamNodeIds.add(edge.toId);
      }
    }

    const connectedNodeIds = new Set<string>([
      activeFocusId,
      ...upstreamNodeIds,
      ...downstreamNodeIds,
    ]);

    return {
      upstreamEdges,
      downstreamEdges,
      upstreamNodeIds,
      downstreamNodeIds,
      connectedNodeIds,
    };
  }, [activeFocusId, layout]);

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

  const inspectedPos = activeFocusId
    ? layout.posById.get(activeFocusId) ?? null
    : null;
  const inspectedNode = inspectedPos?.node ?? null;
  const inspectedQuestion = inspectedNode?.question_id
    ? questionMap.get(inspectedNode.question_id) ?? null
    : null;
  const hasFocus = activeFocusId !== null && inspectedNode !== null;

  const totalNodes = tree.stats.total_nodes;
  const historyAnchorCount = tree.stats.history_anchor_count;
  const pendingCount = tree.stats.candidate_count;

  const focusedEdgesForLabels = hasFocus
    ? [
        ...focusRelations.upstreamEdges.map((edge) => ({
          edge,
          kind: "upstream" as const,
        })),
        ...focusRelations.downstreamEdges.map((edge) => ({
          edge,
          kind: "downstream" as const,
        })),
      ]
    : [];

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
            onClick={() => setPrimaryOnly((v) => !v)}
            className={`px-2.5 py-1 text-[12px] rounded-md border transition-colors ${
              primaryOnly
                ? "bg-[#EFECE5] border-[#CFC9BE] text-[#1B1A18] font-medium"
                : "bg-transparent border-transparent text-[#6E6A63] hover:text-[#1B1A18] hover:bg-[#F2EFE8]"
            }`}
            title="隐藏未读的次要前置组件与跨领域方法，专注研究主线"
          >
            {primaryOnly
              ? `仅看主线${hiddenSecondaryCount > 0 ? ` (已藏 ${hiddenSecondaryCount})` : ""}`
              : "仅看主线"}
          </button>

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
                <div
                  data-floating-panel="true"
                  className="absolute right-0 top-full mt-2 w-80 max-h-80 overflow-y-auto bg-[#FAF9F6] border border-[#E2DDD4] rounded-lg shadow-[0_12px_32px_rgba(27,26,24,0.1)] p-3 z-40"
                >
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
              onClick={() => handleZoomStep(-0.14)}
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
              onClick={() => handleZoomStep(0.14)}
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
              onClick={() => focusAnchor(0.9)}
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
        <div className="absolute inset-0">
          {layout.yearColumns.map((col) => {
            const screenX = col.centerX * scale + offset.x;
            return (
              <button
                key={col.key}
                type="button"
                onClick={() => focusColumn(col)}
                style={{ left: `${screenX}px` }}
                className={`absolute top-1/2 -translate-x-1/2 -translate-y-1/2 px-2 py-0.5 text-[11.5px] tabular-nums text-[#7A756D] hover:text-[#1B1A18] whitespace-nowrap ${
                  smoothTransition
                    ? "transition-[left,color] duration-200 ease-out"
                    : "transition-colors"
                }`}
                title={`定位至 ${col.label} 年份列（${col.nodeCount} 篇）`}
              >
                {col.label}
              </button>
            );
          })}
        </div>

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
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={finishPointerDrag}
        onPointerCancel={finishPointerDrag}
        onClick={() => {
          if (suppressClickRef.current) return;
          setSelectedId(null);
          setHiddenDrawerOpen(false);
        }}
        className={`relative flex-1 min-h-0 overflow-hidden select-none touch-none overscroll-none ${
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
          className={`relative will-change-transform ${
            smoothTransition ? "transition-transform duration-200 ease-out" : ""
          }`}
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

          {/* Pure SVG directed Bezier edges with refined markers */}
          <svg
            width={layout.canvasWidth}
            height={layout.canvasHeight}
            className="absolute inset-0 pointer-events-none overflow-visible"
          >
            <defs>
              <marker
                id="tree-arrow-default"
                viewBox="0 0 8 8"
                refX="6.5"
                refY="4"
                markerWidth="6.5"
                markerHeight="6.5"
                markerUnits="userSpaceOnUse"
                orient="auto"
              >
                <path d="M 0.5 1.2 L 7.2 4 L 0.5 6.8 z" fill={DEFAULT_EDGE_COLOR} />
              </marker>
              <marker
                id="tree-arrow-spine"
                viewBox="0 0 8 8"
                refX="6.5"
                refY="4"
                markerWidth="7"
                markerHeight="7"
                markerUnits="userSpaceOnUse"
                orient="auto"
              >
                <path d="M 0.5 1.2 L 7.2 4 L 0.5 6.8 z" fill={SPINE_COLOR} />
              </marker>
              <marker
                id="tree-arrow-upstream"
                viewBox="0 0 8 8"
                refX="6.5"
                refY="4"
                markerWidth="7.5"
                markerHeight="7.5"
                markerUnits="userSpaceOnUse"
                orient="auto"
              >
                <path d="M 0.5 1.1 L 7.4 4 L 0.5 6.9 z" fill={UPSTREAM_COLOR} />
              </marker>
              <marker
                id="tree-arrow-downstream"
                viewBox="0 0 8 8"
                refX="6.5"
                refY="4"
                markerWidth="7.5"
                markerHeight="7.5"
                markerUnits="userSpaceOnUse"
                orient="auto"
              >
                <path d="M 0.5 1.1 L 7.4 4 L 0.5 6.9 z" fill={DOWNSTREAM_COLOR} />
              </marker>
            </defs>

            {layout.edges.map((edge) => {
              const isUpstream = hasFocus && edge.toId === activeFocusId;
              const isDownstream = hasFocus && edge.fromId === activeFocusId;
              const isFocusedEdge = isUpstream || isDownstream;

              const stroke = isUpstream
                ? UPSTREAM_COLOR
                : isDownstream
                  ? DOWNSTREAM_COLOR
                  : edge.isMainSpine
                    ? SPINE_COLOR
                    : DEFAULT_EDGE_COLOR;

              const strokeWidth = isFocusedEdge
                ? 2.1
                : edge.isMainSpine
                  ? 1.7
                  : edge.isSecondary
                    ? 1.15
                    : 1.35;

              const markerEnd = isUpstream
                ? "url(#tree-arrow-upstream)"
                : isDownstream
                  ? "url(#tree-arrow-downstream)"
                  : edge.isMainSpine
                    ? "url(#tree-arrow-spine)"
                    : "url(#tree-arrow-default)";

              const edgeOpacity = hasFocus
                ? isFocusedEdge
                  ? 1
                  : 0.16
                : edge.isSecondary
                  ? 0.55
                  : 0.92;

              return (
                <path
                  key={edge.key}
                  d={edge.pathD}
                  fill="none"
                  stroke={stroke}
                  strokeWidth={strokeWidth}
                  strokeOpacity={edgeOpacity}
                  strokeDasharray={
                    edge.isSecondary
                      ? "2 4"
                      : edge.isQuestion
                        ? "3.5 4"
                        : edge.dashed
                          ? "5.5 4"
                          : undefined
                  }
                  markerEnd={markerEnd}
                  className="transition-[stroke,stroke-opacity,stroke-width] duration-200"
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
            const isSecondaryCandidate =
              (isCandidate || isQuestionLeaf) &&
              isSecondaryTier(node.recommendation_tier);
            const tierReasonBilingual = formatTierReasonBilingual(
              node.tier_reason,
              node.recommendation_tier,
            );
            const isReadingNow = node.paper_id === activePaperId;
            const isSelected = selectedId === node.paper_id;
            const isHovered = hoveredId === node.paper_id;
            const isBusy = busyPaperId === node.paper_id;
            const isNewlyGrown = highlightedSet.has(node.paper_id);
            const read = isReadStatus(node.reading_status);
            const statusBilingual = formatReadingStatusBilingual(node.reading_status);
            const roleBilingual = formatTreeNodeRoleBilingual(role);
            const titleZh = resolveNodeTitleZh(node, titleZhOverrides);
            const showBilingualOnHover = Boolean(titleZh && isHovered);
            const primaryDisplayTitle = titleZh ?? node.paper.title;
            const titleTooltip = titleZh
              ? `${titleZh}\n${node.paper.title}（单击锁定关系，双击进入精读）`
              : `${node.paper.title}（单击锁定关系，双击进入精读）`;
            const fav = resolveFavorite(node.paper, favoriteOverrides);
            const questionText = node.question_id
              ? questionMap.get(node.question_id) ?? null
              : null;

            const isFocusedCenter = hasFocus && node.paper_id === activeFocusId;
            const isUpstreamNeighbor =
              hasFocus && focusRelations.upstreamNodeIds.has(node.paper_id);
            const isDownstreamNeighbor =
              hasFocus && focusRelations.downstreamNodeIds.has(node.paper_id);
            const isDimmed =
              hasFocus && !focusRelations.connectedNodeIds.has(node.paper_id);

            const showActions = isSelected || isBusy;

            // Role-driven paper surface morphology
            let cardSurfaceClass = "";
            if (isCurrentAnchor) {
              cardSurfaceClass =
                "bg-[#F3EFE6] border-2 border-[#1B1A18] shadow-[0_8px_24px_rgba(27,26,24,0.09)]";
            } else if (isHistoryAnchor) {
              cardSurfaceClass = isSelected
                ? "bg-[#FFFDF9] border-[1.5px] border-[#1B1A18] shadow-[0_8px_20px_rgba(27,26,24,0.09)]"
                : "bg-[#FFFDF9] border border-[#8C877E] hover:border-[#4C4943] shadow-[0_2px_10px_rgba(27,26,24,0.04)]";
            } else if (isSecondaryCandidate) {
              cardSurfaceClass = isSelected
                ? "bg-[#F9F7F2] border-[1.5px] border-dotted border-[#7A756D] shadow-[0_6px_16px_rgba(27,26,24,0.06)]"
                : "bg-[#F4F2EC]/80 border border-dotted border-[#D4CFC6] hover:bg-[#FAF9F6] hover:border-[#9B968D]";
            } else if (isQuestionLeaf) {
              cardSurfaceClass = isSelected
                ? "bg-[#FFFDF9] border-[1.5px] border-dashed border-[#4C4943] shadow-[0_6px_16px_rgba(27,26,24,0.08)]"
                : "bg-[#FAF9F6]/90 border border-dashed border-[#C7C2B8] hover:bg-[#FFFDF9] hover:border-[#8C877E]";
            } else {
              cardSurfaceClass = isSelected
                ? "bg-white border-[1.5px] border-dashed border-[#1B1A18] shadow-[0_6px_18px_rgba(27,26,24,0.08)]"
                : "bg-[#FAF9F6]/95 border border-dashed border-[#BFB9AE] hover:bg-white hover:border-[#7A756D]";
            }

            // Quiet directional ring when highlighted as upstream/downstream neighbor
            let relationRingClass = "";
            if (isNewlyGrown) {
              relationRingClass =
                "ring-2 ring-[#8C7B60]/50 ring-offset-2 ring-offset-[#F7F5F0]";
            } else if (isFocusedCenter && !isCurrentAnchor) {
              relationRingClass =
                "ring-2 ring-[#1B1A18]/20 ring-offset-2 ring-offset-[#F7F5F0]";
            } else if (isUpstreamNeighbor) {
              relationRingClass =
                "ring-1 ring-[#8C5A3C]/55 ring-offset-1 ring-offset-[#F7F5F0]";
            } else if (isDownstreamNeighbor) {
              relationRingClass =
                "ring-1 ring-[#3C5E73]/55 ring-offset-1 ring-offset-[#F7F5F0]";
            }

            return (
              <div
                key={node.paper_id}
                data-tree-card="true"
                style={{
                  left: pn.x,
                  top: pn.y,
                  width: pn.w,
                  height: showBilingualOnHover ? "auto" : pn.h,
                  minHeight: pn.h,
                  zIndex: showBilingualOnHover ? 30 : isSelected ? 20 : undefined,
                  opacity: isDimmed
                    ? isHovered
                      ? 0.65
                      : 0.22
                    : isSecondaryCandidate
                      ? isSelected ||
                        isHovered ||
                        isFocusedCenter ||
                        isUpstreamNeighbor ||
                        isDownstreamNeighbor
                        ? 1
                        : 0.78
                      : 1,
                }}
                onMouseEnter={() => setHoveredId(node.paper_id)}
                onMouseLeave={() =>
                  setHoveredId((prev) => (prev === node.paper_id ? null : prev))
                }
                onClick={(e) => {
                  e.stopPropagation();
                  if (suppressClickRef.current) return;
                  setSelectedId((prev) =>
                    prev === node.paper_id ? null : node.paper_id,
                  );
                }}
                onDoubleClick={(e) => {
                  e.stopPropagation();
                  onOpenPaper(node.paper);
                }}
                className={`group absolute rounded-lg px-3.5 py-2.5 flex flex-col justify-between transition-[opacity,border-color,box-shadow,background-color] duration-200 cursor-pointer ${
                  showBilingualOnHover
                    ? "gap-2 shadow-[0_10px_28px_rgba(27,26,24,0.12)]"
                    : ""
                } ${cardSurfaceClass} ${relationRingClass}`}
              >
                {/* Quiet tucked bilingual endpoint badges along top edge so channels remain unobstructed */}
                {node.root_reached && (
                  <span
                    title="已达根基 · Root：暂无更早相关文献"
                    className="pointer-events-auto absolute -top-2.5 left-3 px-1.5 py-[2px] rounded-full bg-[#F4F1EA] border border-[#DDD7CC] text-[9.5px] leading-none text-[#7A756D] whitespace-nowrap"
                  >
                    ← {TREE_ENDPOINT_BILINGUAL.root.zh}
                    <span className="ml-0.5 text-[8.5px] text-[#9E988E]">
                      · {TREE_ENDPOINT_BILINGUAL.root.en}
                    </span>
                  </span>
                )}
                {node.frontier_reached && (
                  <span
                    title="已达前沿 · Frontier：暂无更新相关文献"
                    className="pointer-events-auto absolute -top-2.5 right-3 px-1.5 py-[2px] rounded-full bg-[#F4F1EA] border border-[#DDD7CC] text-[9.5px] leading-none text-[#7A756D] whitespace-nowrap"
                  >
                    {TREE_ENDPOINT_BILINGUAL.frontier.zh}
                    <span className="ml-0.5 text-[8.5px] text-[#9E988E]">
                      · {TREE_ENDPOINT_BILINGUAL.frontier.en}
                    </span>{" "}
                    →
                  </span>
                )}

                {/* Title row + quiet FavoriteButton (default Chinese title; hover shows Chinese + English together) */}
                <div className="flex items-start justify-between gap-2 min-w-0">
                  <div className="min-w-0 flex-1" title={titleTooltip}>
                    <div
                      className={`text-left leading-[1.35] line-clamp-2 transition-colors ${
                        isCurrentAnchor
                          ? "font-paper-serif text-[13.5px] font-medium text-[#1B1A18]"
                          : isHistoryAnchor
                            ? "font-paper-serif text-[13px] font-medium text-[#1B1A18]"
                            : isSecondaryCandidate
                              ? read
                                ? "font-paper-serif text-[12px] font-normal text-[#8C877E]"
                                : "font-paper-serif text-[12px] font-normal text-[#5C5852]"
                              : isQuestionLeaf
                                ? "font-paper-serif text-[12px] text-[#3A3733]"
                                : read
                                  ? "font-paper-serif text-[12.5px] text-[#7A756D]"
                                  : "font-paper-serif text-[12.5px] font-medium text-[#2A2825]"
                      }`}
                    >
                      {primaryDisplayTitle}
                    </div>
                    {showBilingualOnHover && (
                      <p className="mt-1 text-left text-[10.5px] leading-[1.35] font-normal text-[#7A756D] line-clamp-2">
                        {node.paper.title}
                      </p>
                    )}
                  </div>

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

                {/* Bottom row: quiet meta by default, progressive action bar on hover / select */}
                <div className="relative h-5 flex items-center justify-between gap-2 overflow-hidden">
                  <div
                    className={`flex items-center justify-between w-full gap-2 text-[11px] text-[#8C877E] transition-opacity duration-150 ${
                      showActions
                        ? "opacity-0 pointer-events-none"
                        : "group-hover:opacity-0 group-focus-within:opacity-0"
                    }`}
                  >
                    <span className="truncate tabular-nums min-w-0">
                      {formatYearVenue(node.paper)}
                    </span>
                    {(() => {
                      const badge: BilingualLabel | null = isUpstreamNeighbor
                        ? TREE_DIRECTION_BILINGUAL.upstream
                        : isDownstreamNeighbor
                          ? TREE_DIRECTION_BILINGUAL.downstream
                          : isReadingNow
                            ? { zh: "在读", en: "Reading" }
                            : statusBilingual
                              ? statusBilingual
                              : isSecondaryCandidate && tierReasonBilingual
                                ? tierReasonBilingual
                                : roleBilingual;
                      if (!badge) return null;
                      const badgeTone = isUpstreamNeighbor
                        ? "text-[#8C5A3C]"
                        : isDownstreamNeighbor
                          ? "text-[#3C5E73]"
                          : "text-[#8C877E]";
                      const badgeEn = badge.compactEn ?? badge.en;
                      return (
                        <span
                          className={`shrink-0 max-w-[132px] truncate text-[10px] ${badgeTone}`}
                          title={formatBilingualText(badge)}
                        >
                          {badge.zh}
                          <span className="text-[9px] opacity-75"> · {badgeEn}</span>
                        </span>
                      );
                    })()}
                  </div>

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

          {/* Floating quiet bilingual relation chips on focused edge midpoints */}
          {focusedEdgesForLabels.map(({ edge, kind }) => {
            const compactEn =
              edge.relationBilingual.compactEn ?? edge.relationBilingual.en;
            return (
              <div
                key={`chip-${edge.key}-${kind}`}
                style={{ left: edge.labelX, top: edge.labelY }}
                className={`pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 px-2 py-[2px] rounded-full text-[10px] leading-tight whitespace-nowrap bg-[#FAF9F6]/96 border shadow-[0_2px_8px_rgba(27,26,24,0.06)] ${
                  kind === "upstream"
                    ? "text-[#8C5A3C] border-[#D9C6B8]"
                    : "text-[#3C5E73] border-[#BDD0DC]"
                }`}
              >
                <span>{edge.relationBilingual.zh}</span>
                <span className="ml-1 text-[9px] opacity-75">· {compactEn}</span>
              </div>
            );
          })}
        </div>

        {/* Bottom-left detail inspector (with clickable 承接自 / 演进至 dual lists) or minimal legend */}
        <div className="pointer-events-none absolute left-4 bottom-4 right-4 flex items-end justify-between gap-4 z-10">
          {inspectedNode ? (
            <div
              data-floating-panel="true"
              onClick={(e) => e.stopPropagation()}
              className="pointer-events-auto w-full max-w-[540px] max-h-[46vh] overflow-y-auto bg-[#FAF9F6]/97 backdrop-blur-sm border border-[#E0DBD1] rounded-lg px-4 py-3 shadow-[0_10px_28px_rgba(27,26,24,0.09)]"
            >
              <div className="flex items-center justify-between gap-3 text-[11.5px] text-[#8C877E]">
                <div className="flex items-center gap-2 min-w-0 truncate">
                  {(() => {
                    const roleBi = formatTreeNodeRoleBilingual(inspectedNode.node_role);
                    const statusBi = formatReadingStatusBilingual(
                      inspectedNode.reading_status,
                    );
                    const inspectedIsSecondary =
                      (inspectedNode.node_role === "candidate" ||
                        inspectedNode.node_role === "question_leaf") &&
                      isSecondaryTier(inspectedNode.recommendation_tier);
                    const inspectedTierBi = formatTierReasonBilingual(
                      inspectedNode.tier_reason,
                      inspectedNode.recommendation_tier,
                    );
                    return (
                      <span className="truncate">
                        {inspectedIsSecondary ? (
                          <>
                            <span className="text-[#5C5852]">
                              次要推荐 · {inspectedTierBi?.zh ?? "拓展参考"}
                            </span>
                            <span className="text-[10.5px] text-[#9E988E]">
                              {" "}
                              · {inspectedTierBi?.compactEn ?? inspectedTierBi?.en ?? "Secondary"}
                            </span>
                          </>
                        ) : (
                          <>
                            <span className="text-[#5C5852]">{roleBi.zh}</span>
                            <span className="text-[10.5px] text-[#9E988E]">
                              {" "}
                              · {roleBi.en}
                            </span>
                          </>
                        )}
                        {statusBi && (
                          <>
                            <span className="mx-1.5 text-[#D4CFC6]">/</span>
                            <span className="text-[#5C5852]">{statusBi.zh}</span>
                            <span className="text-[10.5px] text-[#9E988E]">
                              {" "}
                              · {statusBi.en}
                            </span>
                          </>
                        )}
                        {inspectedNode.has_digest ? " · 已生成精读" : ""}
                      </span>
                    );
                  })()}
                  {selectedId === inspectedNode.paper_id && (
                    <span className="shrink-0 text-[10.5px] text-[#6E6A63] bg-[#EFECE5] px-1.5 py-[1px] rounded">
                      已锁定 · Esc 取消
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-2.5 shrink-0">
                  <span className="tabular-nums">
                    {formatYearVenue(inspectedNode.paper)}
                  </span>
                  <button
                    type="button"
                    onClick={() => onOpenPaper(inspectedNode.paper)}
                    className="text-[11.5px] text-[#1B1A18] font-medium hover:underline underline-offset-4 decoration-[#B8B2A7]"
                  >
                    精读 →
                  </button>
                </div>
              </div>

              {(() => {
                const inspectedTitleZh = resolveNodeTitleZh(
                  inspectedNode,
                  titleZhOverrides,
                );
                return (
                  <>
                    <p className="mt-1 font-paper-serif text-[13.5px] font-medium text-[#1B1A18] leading-snug select-text">
                      {inspectedTitleZh ?? inspectedNode.paper.title}
                    </p>
                    {inspectedTitleZh && (
                      <p className="mt-0.5 text-[11.5px] leading-snug text-[#7A756D] select-text">
                        {inspectedNode.paper.title}
                      </p>
                    )}
                  </>
                );
              })()}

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

              <p className="mt-1.5 text-[12px] leading-[1.55] text-[#5C5852]">
                {getNodeQuietReason(inspectedNode)}
              </p>

              {/* Upstream (承接自) & Downstream (演进至) dual relation lists */}
              {(focusRelations.upstreamEdges.length > 0 ||
                focusRelations.downstreamEdges.length > 0) && (
                <div className="mt-3 pt-2.5 border-t border-[#ECE8E0] grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {/* 承接自 · Upstream */}
                  <div className="min-w-0">
                    <p
                      className="text-[11px] font-medium mb-1.5"
                      style={{ color: UPSTREAM_COLOR }}
                    >
                      ← {TREE_DIRECTION_BILINGUAL.upstream.zh}
                      <span className="text-[10px] font-normal opacity-80">
                        {" "}
                        · {TREE_DIRECTION_BILINGUAL.upstream.en}
                      </span>
                      <span className="ml-1 text-[10.5px] font-normal opacity-80 tabular-nums">
                        （{focusRelations.upstreamEdges.length} 篇）
                      </span>
                    </p>
                    {focusRelations.upstreamEdges.length > 0 ? (
                      <ul className="space-y-1">
                        {focusRelations.upstreamEdges.map((edge) => {
                          const targetNode = layout.posById.get(edge.fromId)?.node;
                          if (!targetNode) return null;
                          const targetZh = resolveNodeTitleZh(
                            targetNode,
                            titleZhOverrides,
                          );
                          return (
                            <li key={`up-${edge.key}`}>
                              <button
                                type="button"
                                onClick={() =>
                                  focusNodeById(targetNode.paper_id, { select: true })
                                }
                                className="group w-full text-left rounded px-1.5 py-1 -mx-1.5 hover:bg-[#F2EFE8] transition-colors"
                                title={`点击定位并选中：${targetNode.paper.title}`}
                              >
                                <p className="text-[11.5px] text-[#2A2825] group-hover:text-[#1B1A18] leading-snug line-clamp-1 font-paper-serif">
                                  {targetZh ?? targetNode.paper.title}
                                </p>
                                <p className="text-[10.5px] text-[#8C877E] tabular-nums truncate">
                                  {targetNode.paper.year ?? "未知年份"} ·{" "}
                                  <span style={{ color: UPSTREAM_COLOR }}>
                                    {edge.relationBilingual.zh}
                                    <span className="text-[9.5px] opacity-80">
                                      {" "}
                                      · {edge.relationBilingual.en}
                                    </span>
                                  </span>
                                </p>
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    ) : (
                      <p className="text-[11px] text-[#A39E95]">暂无上游关联</p>
                    )}
                  </div>

                  {/* 演进至 · Downstream */}
                  <div className="min-w-0">
                    <p
                      className="text-[11px] font-medium mb-1.5"
                      style={{ color: DOWNSTREAM_COLOR }}
                    >
                      → {TREE_DIRECTION_BILINGUAL.downstream.zh}
                      <span className="text-[10px] font-normal opacity-80">
                        {" "}
                        · {TREE_DIRECTION_BILINGUAL.downstream.en}
                      </span>
                      <span className="ml-1 text-[10.5px] font-normal opacity-80 tabular-nums">
                        （{focusRelations.downstreamEdges.length} 篇）
                      </span>
                    </p>
                    {focusRelations.downstreamEdges.length > 0 ? (
                      <ul className="space-y-1">
                        {focusRelations.downstreamEdges.map((edge) => {
                          const targetNode = layout.posById.get(edge.toId)?.node;
                          if (!targetNode) return null;
                          const targetZh = resolveNodeTitleZh(
                            targetNode,
                            titleZhOverrides,
                          );
                          return (
                            <li key={`down-${edge.key}`}>
                              <button
                                type="button"
                                onClick={() =>
                                  focusNodeById(targetNode.paper_id, { select: true })
                                }
                                className="group w-full text-left rounded px-1.5 py-1 -mx-1.5 hover:bg-[#F2EFE8] transition-colors"
                                title={`点击定位并选中：${targetNode.paper.title}`}
                              >
                                <p className="text-[11.5px] text-[#2A2825] group-hover:text-[#1B1A18] leading-snug line-clamp-1 font-paper-serif">
                                  {targetZh ?? targetNode.paper.title}
                                </p>
                                <p className="text-[10.5px] text-[#8C877E] tabular-nums truncate">
                                  {targetNode.paper.year ?? "未知年份"} ·{" "}
                                  <span style={{ color: DOWNSTREAM_COLOR }}>
                                    {edge.relationBilingual.zh}
                                    <span className="text-[9.5px] opacity-80">
                                      {" "}
                                      · {edge.relationBilingual.en}
                                    </span>
                                  </span>
                                </p>
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    ) : (
                      <p className="text-[11px] text-[#A39E95]">暂无下游关联</p>
                    )}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[11.5px] text-[#7A756D] bg-[#FAF9F6]/94 px-3.5 py-2 rounded-md border border-[#E4DFD6] shadow-[0_2px_10px_rgba(27,26,24,0.03)]">
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-3 h-2.5 rounded-[2px] bg-[#F3EFE6] border-[1.5px] border-[#1B1A18]" />
                <span>
                  当前锚点
                  <span className="text-[10px] text-[#9E988E]"> · Anchor</span>
                </span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-3 h-2.5 rounded-[2px] bg-[#FFFDF9] border border-[#8C877E]" />
                <span>
                  历史锚点
                  <span className="text-[10px] text-[#9E988E]"> · History</span>
                </span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-3 h-2.5 rounded-[2px] bg-[#FAF9F6] border border-dashed border-[#A49D92]" />
                <span>
                  待看
                  <span className="text-[10px] text-[#9E988E]"> · Candidate</span>
                </span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block w-3 h-2.5 rounded-[2px] bg-[#F4F2EC] border border-dotted border-[#C7C2B8] opacity-80" />
                <span>
                  次要推荐
                  <span className="text-[10px] text-[#9E988E]"> · Secondary</span>
                </span>
              </span>
              <span className="text-[#D4CFC6]" aria-hidden="true">
                ·
              </span>
              <span className="text-[#5C5852]">
                箭头 A → B 表示 B 引用 / 演进自 A
              </span>
              <span className="text-[#D4CFC6]" aria-hidden="true">
                ·
              </span>
              <span className="text-[#8C877E]">
                滚轮缩放 · 拖拽平移 · 单击锁定关系 · 双击精读
              </span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
