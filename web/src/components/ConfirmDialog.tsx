import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

/**
 * A modal confirmation. With `typeToConfirm`, the confirm button stays off
 * until the user types that exact word (used for switching to live mode).
 */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  danger = false,
  typeToConfirm,
  busy = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  children?: ReactNode;
  confirmLabel?: string;
  danger?: boolean;
  typeToConfirm?: string;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDialogElement>(null);
  const [typed, setTyped] = useState("");

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      setTyped("");
      dialog.showModal?.();
      if (!dialog.showModal) dialog.setAttribute("open", "");
    } else if (!open && dialog.open) {
      dialog.close?.();
      if (!dialog.close) dialog.removeAttribute("open");
    }
  }, [open]);

  const ready = !busy && (typeToConfirm === undefined || typed === typeToConfirm);

  return (
    <dialog
      ref={ref}
      aria-labelledby="confirm-title"
      className="card m-auto w-full max-w-md p-0 backdrop:bg-black/40"
      onCancel={(event) => {
        event.preventDefault();
        onCancel();
      }}
    >
      <form
        method="dialog"
        className="p-5"
        onSubmit={(event) => {
          event.preventDefault();
          if (ready) onConfirm();
        }}
      >
        <h2 id="confirm-title" className="text-lg font-semibold">
          {title}
        </h2>
        <div className="mt-2 text-sm text-muted">{children}</div>
        {typeToConfirm !== undefined ? (
          <label className="mt-4 block text-sm">
            {t("confirm.typeToConfirm", { word: typeToConfirm })}
            <input
              className="input mt-1 w-full"
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
              autoComplete="off"
            />
          </label>
        ) : null}
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" className="btn" onClick={onCancel}>
            {t("actions.cancel")}
          </button>
          <button
            type="submit"
            className={danger ? "btn btn-danger" : "btn btn-primary"}
            disabled={!ready}
          >
            {confirmLabel ?? t("actions.confirm")}
          </button>
        </div>
      </form>
    </dialog>
  );
}
