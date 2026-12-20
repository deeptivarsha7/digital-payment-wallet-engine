import React, { useId } from "react";

interface NexoraLogoProps {
  size?: number;
  darkSurface?: boolean;
  showWordmark?: boolean;
  subtitle?: string;
}

export const NexoraLogo: React.FC<NexoraLogoProps> = ({
  size = 40,
  darkSurface = false,
  showWordmark = true,
  subtitle = "A smarter payment experience.",
}) => {
  const uid = useId().replace(/:/g, "");
  const bgId = `nx-bg-${uid}`;
  const ribbonId = `nx-rib-${uid}`;
  const goldId = `nx-gold-${uid}`;

  return (
    <div style={{ display: "inline-flex", alignItems: "center", gap: 11 }}>
      <svg
        width={size}
        height={size}
        viewBox="0 0 48 48"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-label="NexaPay logo mark"
        style={{
          flexShrink: 0,
          filter: "drop-shadow(0 6px 14px rgba(37, 99, 235, 0.28))",
        }}
      >
        <defs>
          <linearGradient id={bgId} x1="4" y1="4" x2="44" y2="44" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#0B1324" />
            <stop offset="55%" stopColor="#16284C" />
            <stop offset="100%" stopColor="#1D4ED8" />
          </linearGradient>
          <linearGradient id={ribbonId} x1="12" y1="12" x2="36" y2="36" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#FFFFFF" />
            <stop offset="100%" stopColor="#BFDBFE" />
          </linearGradient>
          <linearGradient id={goldId} x1="15" y1="14" x2="34" y2="34" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#FDE68A" />
            <stop offset="55%" stopColor="#F59E0B" />
            <stop offset="100%" stopColor="#38BDF8" />
          </linearGradient>
        </defs>

        {/* Rounded architectural seal */}
        <rect x="2" y="2" width="44" height="44" rx="13" fill={`url(#${bgId})`} />
        <rect
          x="2.75"
          y="2.75"
          width="42.5"
          height="42.5"
          rx="12.25"
          stroke="rgba(255,255,255,0.22)"
          strokeWidth="1.5"
        />

        {/* Subtle geometric vault arc */}
        <path
          d="M9 24C9 15.7157 15.7157 9 24 9"
          stroke="rgba(147, 197, 253, 0.28)"
          strokeWidth="1.5"
          strokeLinecap="round"
        />
        <path
          d="M39 24C39 32.2843 32.2843 39 24 39"
          stroke="rgba(251, 191, 36, 0.28)"
          strokeWidth="1.5"
          strokeLinecap="round"
        />

        {/* Left Ledger Pillar (Ascending Debit Wing) */}
        <path
          d="M14.5 34.5V15.8C14.5 14.3 15.7 13.2 17.1 13.5C17.8 13.6 18.4 14 18.9 14.6L21.5 18.1V34.5C21.5 35.6 20.6 36.5 19.5 36.5H16.5C15.4 36.5 14.5 35.6 14.5 34.5Z"
          fill={`url(#${ribbonId})`}
        />

        {/* Right Ledger Pillar (Descending Credit Wing) */}
        <path
          d="M33.5 13.5V32.2C33.5 33.7 32.3 34.8 30.9 34.5C30.2 34.4 29.6 34 29.1 33.4L26.5 29.9V13.5C26.5 12.4 27.4 11.5 28.5 11.5H31.5C32.6 11.5 33.5 12.4 33.5 13.5Z"
          fill={`url(#${ribbonId})`}
          opacity="0.92"
        />

        {/* Interlocking Golden-Sapphire Balance Bridge */}
        <path
          d="M15.4 15.4C16.2 14.2 17.9 14.1 18.9 15.3L32.6 32.6C33.6 33.8 31.8 35.3 30.6 34.1L16 17.5C15.1 16.5 14.8 16.2 15.4 15.4Z"
          fill={`url(#${goldId})`}
        />

        {/* Precision Equilibrium Node */}
        <circle cx="24" cy="24" r="2.3" fill="#0B1324" stroke="#FDE68A" strokeWidth="1.4" />
      </svg>

      {showWordmark && (
        <div>
          <div
            style={{
              display: "flex",
              alignItems: "baseline",
              gap: 2,
            }}
          >
            <span
              style={{
                fontWeight: 800,
                fontSize: size >= 40 ? 20 : 17,
                letterSpacing: "-0.03em",
                color: darkSurface ? "#ffffff" : "var(--text-primary)",
              }}
            >
              Nexa
            </span>
            <span
              style={{
                fontWeight: 800,
                fontSize: size >= 40 ? 20 : 17,
                letterSpacing: "-0.03em",
                color: darkSurface ? "#60a5fa" : "#2563eb",
              }}
            >
              Pay
            </span>
          </div>
          {subtitle && (
            <div
              style={{
                fontSize: 11,
                fontWeight: 500,
                color: darkSurface ? "#94a3b8" : "var(--text-muted)",
                marginTop: 1,
              }}
            >
              {subtitle}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
