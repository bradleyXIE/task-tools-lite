import type { SVGProps } from "react";

/** Same 16px stroke style as `icons.tsx`: a window with a side column. Decorative: pair it with a text label. */
export function SidePanelIcon({ className = "size-4", ...p }: SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      className={className}
      {...p}
    >
      <rect x="2" y="3" width="12" height="10" rx="1.5" />
      <path d="M10 3v10" />
    </svg>
  );
}
