import type { SVGProps } from "react";

/** Small 16px stroke icons (currentColor). Decorative: pair them with a text label or an aria-label on the button. */
function Icon({ children, className = "size-4", ...p }: SVGProps<SVGSVGElement>) {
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
      {children}
    </svg>
  );
}

type P = SVGProps<SVGSVGElement>;

export const ChatIcon = (p: P) => <Icon {...p}><path d="M3 3h10a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H8.5L5 13.5V11H3a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z" /></Icon>;
export const PlusIcon = (p: P) => <Icon {...p}><path d="M8 3v10M3 8h10" /></Icon>;
export const PencilIcon = (p: P) => <Icon {...p}><path d="M10.5 3l2.5 2.5L6 12.5 3 13l.5-3z" /></Icon>;
export const TrashIcon = (p: P) => <Icon {...p}><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.5 8.5h6l.5-8.5M7 7v4M9 7v4" /></Icon>;
export const ArrowUpIcon = (p: P) => <Icon {...p}><path d="M8 13V3M3.5 7.5L8 3l4.5 4.5" /></Icon>;
export const ArrowDownIcon = (p: P) => <Icon {...p}><path d="M8 3v10M3.5 8.5L8 13l4.5-4.5" /></Icon>;
export const ChevronIcon = (p: P) => <Icon {...p}><path d="M6 3.5L10.5 8 6 12.5" /></Icon>;
export const CloseIcon = (p: P) => <Icon {...p}><path d="M4 4l8 8M12 4l-8 8" /></Icon>;
export const CheckIcon = (p: P) => <Icon {...p}><path d="M3.5 8.5l3 3 6-7" /></Icon>;
export const AlertIcon = (p: P) => <Icon {...p}><path d="M8 2.5l6 10.5H2zM8 7v3M8 11.5v.1" /></Icon>;
export const StopIcon = (p: P) => <Icon {...p}><rect x="4" y="4" width="8" height="8" rx="1.5" fill="currentColor" stroke="none" /></Icon>;

/** Indeterminate spinner. Reduced-motion users get a static ring (see globals.css). */
export function Spinner({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" aria-hidden="true" focusable="false" className={`animate-spin ${className}`}>
      <circle cx="8" cy="8" r="6" opacity="0.25" />
      <path d="M14 8a6 6 0 0 0-6-6" />
    </svg>
  );
}
