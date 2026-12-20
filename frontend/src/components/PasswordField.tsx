import React, { useState } from "react";
import { Eye, EyeOff } from "lucide-react";

interface PasswordFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  minLength?: number;
  required?: boolean;
  labelRight?: React.ReactNode;
}

export const PasswordField: React.FC<PasswordFieldProps> = ({
  label,
  value,
  onChange,
  placeholder,
  minLength,
  required = true,
  labelRight,
}) => {
  const [visible, setVisible] = useState(false);

  return (
    <div>
      {labelRight ? (
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <label className="field-label">{label}</label>
          {labelRight}
        </div>
      ) : (
        <label className="field-label">{label}</label>
      )}
      <div style={{ position: "relative" }}>
        <input
          className="input"
          type={visible ? "text" : "password"}
          required={required}
          minLength={minLength}
          placeholder={placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          style={{ paddingRight: 40 }}
        />
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          aria-label={visible ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
          style={{
            position: "absolute",
            right: 8,
            top: "50%",
            transform: "translateY(-50%)",
            background: "transparent",
            border: "none",
            padding: 4,
            display: "grid",
            placeItems: "center",
            cursor: "pointer",
            color: "var(--text-muted)",
            borderRadius: 6,
          }}
        >
          {visible ? <EyeOff size={16} /> : <Eye size={16} />}
        </button>
      </div>
    </div>
  );
};
