import React, { useEffect, useState } from "react";
import QRCode from "qrcode";

interface QrCodeBoxProps {
  value: string;
  size?: number;
  caption?: string;
}

export const QrCodeBox: React.FC<QrCodeBoxProps> = ({ value, size = 160, caption }) => {
  const [dataUrl, setDataUrl] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    QRCode.toDataURL(value, {
      width: size * 2,
      margin: 2,
      errorCorrectionLevel: "M",
      color: { dark: "#09101f", light: "#ffffff" },
    })
      .then((url: string) => {
        if (active) setDataUrl(url);
      })
      .catch(() => {
        if (active) setDataUrl(null);
      });
    return () => {
      active = false;
    };
  }, [value, size]);

  return (
    <div style={{ display: "inline-flex", flexDirection: "column", alignItems: "center", gap: 6 }}>
      <div
        style={{
          width: size,
          height: size,
          padding: 8,
          borderRadius: 14,
          background: "#ffffff",
          border: "1px solid var(--border-strong)",
          display: "grid",
          placeItems: "center",
          boxShadow: "0 10px 24px -10px rgba(9, 16, 31, 0.22)",
        }}
      >
        {dataUrl ? (
          <img
            src={dataUrl}
            alt={caption || "QR Code"}
            width={size - 16}
            height={size - 16}
            style={{ display: "block", borderRadius: 6 }}
          />
        ) : (
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Generating QR...</span>
        )}
      </div>
      {caption && (
        <span style={{ fontSize: 11, color: "var(--text-muted)", fontWeight: 600 }}>{caption}</span>
      )}
    </div>
  );
};
