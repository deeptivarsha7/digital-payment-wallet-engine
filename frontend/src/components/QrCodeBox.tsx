import React, { useEffect, useState } from "react";
import { Download } from "lucide-react";
import QRCode from "qrcode";

interface QrCodeBoxProps {
  value: string;
  size?: number;
  caption?: string;
  allowDownload?: boolean;
  downloadName?: string;
}

export const QrCodeBox: React.FC<QrCodeBoxProps> = ({
  value,
  size = 160,
  caption,
  allowDownload = false,
  downloadName = "nexapay-qr.png",
}) => {
  const [dataUrl, setDataUrl] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    QRCode.toDataURL(value, {
      width: size * 2,
      margin: 2,
      errorCorrectionLevel: "M",
      color: { dark: "#120f24", light: "#ffffff" },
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
          boxShadow: "0 10px 24px -10px rgba(14, 11, 24, 0.24)",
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
      {allowDownload && dataUrl && (
        <a
          href={dataUrl}
          download={downloadName}
          className="btn btn-secondary"
          style={{ padding: "4px 10px", fontSize: 11.5 }}
        >
          <Download size={12} /> Save PNG
        </a>
      )}
    </div>
  );
};
