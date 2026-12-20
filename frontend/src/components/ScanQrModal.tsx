import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import jsQR from "jsqr";
import { Camera, QrCode, Upload, X } from "lucide-react";
import { apiRequest } from "../services/api";
import type { MerchantPaymentLinkLookup } from "../types";

interface ScanQrModalProps {
  open: boolean;
  onClose: () => void;
}

export const ScanQrModal: React.FC<ScanQrModalProps> = ({ open, onClose }) => {
  const navigate = useNavigate();
  const [rawInput, setRawInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [cameraActive, setCameraActive] = useState(false);
  const [previewLink, setPreviewLink] = useState<MerchantPaymentLinkLookup | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const rafRef = useRef<number | null>(null);

  const stopCamera = () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) track.stop();
      streamRef.current = null;
    }
    setCameraActive(false);
  };

  useEffect(() => {
    if (!open) {
      stopCamera();
      setError(null);
      setPreviewLink(null);
    }
    return stopCamera;
  }, [open]);

  if (!open) return null;

  const handleDecodedValue = async (decoded: string) => {
    const clean = decoded.trim();
    if (!clean) return;
    setRawInput(clean);
    setError(null);
    setPreviewLink(null);

    try {
      // Handle HTTP URL checkout links like https://host/merchants?pay=MPL-... or /send?to=...
      if (/^https?:\/\//i.test(clean)) {
        const u = new URL(clean);
        const payRef = u.searchParams.get("pay");
        if (payRef) {
          await resolveAndRouteMerchantLink(payRef);
          return;
        }
        const toParam = u.searchParams.get("to");
        if (toParam) {
          stopCamera();
          onClose();
          navigate(`/send?${u.searchParams.toString()}`);
          return;
        }
      }

      if (clean.toLowerCase().startsWith("nxpay://pay?")) {
        const params = new URLSearchParams(clean.slice("nxpay://pay?".length));
        const ref = params.get("ref");
        const mc = params.get("mc");
        const am = params.get("am");
        const cu = params.get("cu");
        if (ref) {
          await resolveAndRouteMerchantLink(ref);
          return;
        }
        if (mc) {
          stopCamera();
          onClose();
          const qs = new URLSearchParams({ mc });
          if (cu) qs.set("cu", cu);
          if (am) qs.set("am", am);
          navigate(`/merchants?${qs.toString()}`);
          return;
        }
      }

      if (clean.toLowerCase().startsWith("nxpay://user?")) {
        const queryStr = clean.slice("nxpay://user?".length);
        stopCamera();
        onClose();
        navigate(`/send?${queryStr}`);
        return;
      }

      if (clean.toUpperCase().startsWith("MPL-")) {
        await resolveAndRouteMerchantLink(clean);
        return;
      }

      if (clean.toUpperCase().startsWith("MRC-")) {
        stopCamera();
        onClose();
        navigate(`/merchants?mc=${encodeURIComponent(clean.toUpperCase())}`);
        return;
      }

      // Otherwise treat as @handle, phone, email, or wallet ref
      stopCamera();
      onClose();
      navigate(`/send?to=${encodeURIComponent(clean)}`);
    } catch (e2) {
      setError(e2 instanceof Error ? e2.message : "Could not parse QR code payload.");
    }
  };

  const resolveAndRouteMerchantLink = async (ref: string) => {
    try {
      const lookup = await apiRequest<MerchantPaymentLinkLookup>(
        `/merchants/payment-links/${encodeURIComponent(ref.trim().toUpperCase())}`
      );
      setPreviewLink(lookup);
      stopCamera();
    } catch {
      setError(`Merchant payment link '${ref}' was not found or expired.`);
    }
  };

  const startCameraScan = async () => {
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia) {
      setError("Live camera access is unavailable in this browser. Upload a QR PNG or paste a payload below.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      streamRef.current = stream;
      setCameraActive(true);
      window.setTimeout(() => {
        if (!videoRef.current) return;
        videoRef.current.srcObject = stream;
        void videoRef.current.play();
        const canvas = document.createElement("canvas");
        const scanTick = () => {
          const vid = videoRef.current;
          if (!vid || !streamRef.current) return;
          if (vid.readyState === vid.HAVE_ENOUGH_DATA && vid.videoWidth > 0) {
            canvas.width = vid.videoWidth;
            canvas.height = vid.videoHeight;
            const ctx = canvas.getContext("2d");
            if (ctx) {
              ctx.drawImage(vid, 0, 0, canvas.width, canvas.height);
              const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
              const decoded = jsQR(imgData.data, canvas.width, canvas.height);
              if (decoded?.data) {
                void handleDecodedValue(decoded.data);
                return;
              }
            }
          }
          rafRef.current = requestAnimationFrame(scanTick);
        };
        rafRef.current = requestAnimationFrame(scanTick);
      }, 60);
    } catch {
      setError("Camera permission denied or no camera device connected. Upload a QR image PNG or paste below.");
    }
  };

  const handleImageUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    setError(null);
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        const canvas = document.createElement("canvas");
        canvas.width = img.width;
        canvas.height = img.height;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        ctx.drawImage(img, 0, 0);
        const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
        const decoded = jsQR(imgData.data, canvas.width, canvas.height);
        if (decoded?.data) {
          void handleDecodedValue(decoded.data);
        } else {
          setError("No readable QR code detected inside the uploaded image.");
        }
      };
      img.onerror = () => setError("Selected file is not a valid image.");
      img.src = String(reader.result);
    };
    reader.readAsDataURL(file);
  };

  return (
    <div className="modal-backdrop">
      <div className="modal-card" style={{ maxWidth: 480 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <QrCode size={20} color="#2563eb" />
            <div>
              <h3 style={{ margin: 0, fontSize: 17 }}>Scan &amp; Pay</h3>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Scan any NexaPay merchant QR, personal QR, or enter `@handle` / code
              </div>
            </div>
          </div>
          <button type="button" className="btn btn-secondary" style={{ padding: 6 }} onClick={onClose} aria-label="Close Scan QR">
            <X size={16} />
          </button>
        </div>

        {error && <div className="alert alert-error">{error}</div>}

        {cameraActive && (
          <div className="surface-inset" style={{ padding: 10, marginBottom: 12, textAlign: "center" }}>
            <video ref={videoRef} muted playsInline style={{ width: "100%", maxHeight: 220, borderRadius: 10, background: "#000" }} />
            <button type="button" className="btn btn-secondary" style={{ marginTop: 8, fontSize: 12 }} onClick={stopCamera}>
              Stop Camera
            </button>
          </div>
        )}

        <div style={{ display: "flex", gap: 10, marginBottom: 14, flexWrap: "wrap" }}>
          <button type="button" className="btn btn-secondary" style={{ flex: 1 }} onClick={startCameraScan}>
            <Camera size={15} /> Scan with Camera
          </button>
          <label className="btn btn-secondary" style={{ flex: 1, cursor: "pointer" }}>
            <Upload size={15} /> Upload QR Image
            <input type="file" accept="image/*" style={{ display: "none" }} onChange={handleImageUpload} />
          </label>
        </div>

        {previewLink && (
          <div className="surface-inset" style={{ padding: 14, marginBottom: 14, borderColor: "var(--border-accent)", background: "#eff6ff" }}>
            <div style={{ fontWeight: 700, fontSize: 15 }}>{previewLink.business_name}</div>
            <div className="mono" style={{ fontSize: 12, color: "var(--text-secondary)", margin: "4px 0 8px" }}>
              {previewLink.reference} · {previewLink.merchant_code} · {previewLink.amount_formatted || "Open amount"}
            </div>
            <button
              type="button"
              className="btn btn-primary"
              style={{ width: "100%" }}
              onClick={() => {
                onClose();
                navigate(`/merchants?pay=${encodeURIComponent(previewLink.reference)}`);
              }}
            >
              Continue to Merchant Checkout
            </button>
          </div>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleDecodedValue(rawInput);
          }}
          style={{ display: "flex", flexDirection: "column", gap: 10 }}
        >
          <label className="field-label">Or Paste QR Link / Invoice Code / @Handle</label>
          <div style={{ display: "flex", gap: 8 }}>
            <input
              className="input mono"
              placeholder="nxpay://..., MPL-NEXORACAFE, @diya"
              value={rawInput}
              onChange={(e) => setRawInput(e.target.value)}
            />
            <button type="submit" className="btn btn-primary">Go</button>
          </div>
        </form>

        <div style={{ marginTop: 12, display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
          <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>Try sample QR:</span>
          <button
            type="button"
            className="btn btn-secondary"
            style={{ padding: "3px 9px", fontSize: 11.5 }}
            onClick={() => void handleDecodedValue("MPL-NEXORACAFE")}
          >
            MPL-NEXORACAFE
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            style={{ padding: "3px 9px", fontSize: 11.5 }}
            onClick={() => void handleDecodedValue("@diya")}
          >
            @diya
          </button>
        </div>
      </div>
    </div>
  );
};
