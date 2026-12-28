import type { Paper, ReadingStatus } from "../types/api";

export const READING_STATUS_OPTIONS: Array<{
  value: ReadingStatus;
  label: string;
}> = [
  { value: "to_read", label: "想读" },
  { value: "reading", label: "在读" },
  { value: "skimmed", label: "略读" },
  { value: "mastered", label: "精读" },
  { value: "deferred", label: "暂难" },
];

export function formatYearVenue(paper: Pick<Paper, "year" | "venue">): string {
  const parts: string[] = [];
  if (paper.year) {
    parts.push(String(paper.year));
  }
  if (paper.venue) {
    parts.push(paper.venue);
  }
  return parts.join(" · ") || "未知出处";
}

export function formatAuthors(authors: string[], max = 5): string {
  if (!authors.length) return "";
  if (authors.length <= max) return authors.join(", ");
  return `${authors.slice(0, max).join(", ")} 等`;
}

export function isReadStatus(status?: ReadingStatus | null): boolean {
  return status === "mastered" || status === "skimmed";
}

export function buildQuestionTextFromSelection(snippet: string): string {
  const compact = snippet.replace(/\s+/g, " ").trim();
  if (compact.length <= 72) {
    return compact;
  }
  return `${compact.slice(0, 71).trim()}…`;
}

export function isApiKeyMissingError(message: string): boolean {
  return message.includes("API Key") || message.includes("API key");
}
