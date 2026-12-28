import type { MouseEvent } from "react";

interface FavoriteButtonProps {
  isFavorite: boolean;
  onToggle: () => void;
  size?: "sm" | "md";
  /** When true, fades in only on parent group-hover/focus unless already favorited */
  hoverReveal?: boolean;
  className?: string;
}

export function FavoriteButton({
  isFavorite,
  onToggle,
  size = "sm",
  hoverReveal = false,
  className = "",
}: FavoriteButtonProps) {
  const iconClass = size === "md" ? "w-4 h-4" : "w-3.5 h-3.5";
  const padClass = size === "md" ? "p-1.5" : "p-1";

  const visibilityClass =
    hoverReveal && !isFavorite
      ? "opacity-0 group-hover:opacity-100 focus:opacity-100"
      : "opacity-100";

  const colorClass = isFavorite
    ? "text-[#8A6534] hover:text-[#6E4F26]"
    : "text-[#9B968D] hover:text-[#1B1A18]";

  const handleClick = (e: MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    onToggle();
  };

  return (
    <button
      type="button"
      onClick={handleClick}
      aria-label={isFavorite ? "取消收藏" : "收藏论文"}
      aria-pressed={isFavorite}
      title={isFavorite ? "取消收藏" : "收藏论文"}
      className={`inline-flex items-center justify-center rounded-md hover:bg-[#F2EFE8] transition-all shrink-0 ${padClass} ${colorClass} ${visibilityClass} ${className}`}
    >
      <svg
        className={iconClass}
        viewBox="0 0 16 16"
        fill={isFavorite ? "currentColor" : "none"}
        stroke="currentColor"
        strokeWidth="1.35"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M4.25 2.5h7.5a.75.75 0 0 1 .75.75v10.5L8 10.95l-4.5 2.8V3.25a.75.75 0 0 1 .75-.75Z" />
      </svg>
    </button>
  );
}
