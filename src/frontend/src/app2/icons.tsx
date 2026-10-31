// /app2's line icons: 18 px, stroke in currentColor.
import type { ReactNode } from "react";

function Icon({ children, size = 18 }: { children: ReactNode; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

/** A panel with its sidebar: folds (or opens) the pane on that side. */
export const IconFold = ({ side }: { side: "left" | "right" }) => (
  <Icon>
    <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
    <path d={side === "left" ? "M9.5 4.5v15" : "M14.5 4.5v15"} />
  </Icon>
);

export const IconChats = () => (
  <Icon>
    <path d="M5 6.5h14M5 12h14M5 17.5h9" />
  </Icon>
);

export const IconResults = () => (
  <Icon>
    <circle cx="6" cy="7" r="1.6" />
    <circle cx="6" cy="12" r="1.6" />
    <circle cx="6" cy="17" r="1.6" />
    <path d="M10.5 7H19M10.5 12H19M10.5 17H16" />
  </Icon>
);

export const IconNew = () => (
  <Icon>
    <path d="M12 5v14M5 12h14" />
  </Icon>
);

/** The account wheel. */
export const IconWheel = () => (
  <Icon>
    <circle cx="12" cy="12" r="3" />
    <path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M5.5 18.5l1.7-1.7M16.8 7.2l1.7-1.7" />
  </Icon>
);

/** Four corners pointing out: fit everything into view. */
export const IconFit = () => (
  <Icon size={16}>
    <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />
  </Icon>
);
