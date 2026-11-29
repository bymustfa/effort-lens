import { useId, useState, type ReactNode } from "react";

/** A labelled form row with optional help text under the control. */
export function Field({
  label,
  help,
  children,
}: {
  label: string;
  help?: string;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1 text-sm">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      {children(id)}
      {help ? <p className="text-xs text-muted">{help}</p> : null}
    </div>
  );
}

/**
 * A number input that keeps what the user typed while it is not a number yet
 * (empty, "-", "1.") and reports only valid numbers.
 */
export function NumberField({
  id,
  value,
  onChange,
  step = "any",
  min,
}: {
  id: string;
  value: number;
  onChange: (value: number) => void;
  step?: string;
  min?: number;
}) {
  const [text, setText] = useState(String(value));

  // When the value changes from outside (e.g. "discard"), show it, unless the
  // text already means the same number.
  const [seen, setSeen] = useState(value);
  if (value !== seen) {
    setSeen(value);
    if (text.trim() === "" || Number(text) !== value) setText(String(value));
  }

  return (
    <input
      id={id}
      className="input w-full"
      type="number"
      inputMode="decimal"
      step={step}
      min={min}
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        const parsed = Number(event.target.value);
        if (event.target.value.trim() !== "" && Number.isFinite(parsed)) onChange(parsed);
      }}
    />
  );
}
